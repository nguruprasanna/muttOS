"""A local stand-in for Google OAuth + Drive v3, served through an httpx transport.

Used by tests and by GOOGLE_DRIVE_MODE="fake" for local development, so the REAL
client/backend code runs without a Google account. State lives in a directory, so the
web process and Celery workers see the same "Drive". Refused in production.

Supports: authorization codes with PKCE verification, refresh/revoke, Drive files
list/create/get/media/patch/delete, multipart + resumable uploads, about (quota).
Fault injection: revoke everything, storage quota exceeded, fail the next N calls.
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs

import httpx
from django.conf import settings

_LOCK = threading.Lock()
QUOTA_LIMIT = 15 * 1024**3


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _error(status: int, reason: str) -> httpx.Response:
    return httpx.Response(
        status, json={"error": {"code": status, "message": reason, "errors": [{"reason": reason}]}}
    )


class FakeGoogle:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self.blobs = self.root / "blobs"
        self.blobs.mkdir(parents=True, exist_ok=True)
        self.state_file = self.root / "state.json"

    @classmethod
    def from_settings(cls) -> FakeGoogle:
        if settings.GOOGLE_DRIVE_MODE != "fake":
            raise RuntimeError("FakeGoogle is only available in GOOGLE_DRIVE_MODE=fake")
        return cls(Path(settings.GOOGLE_DRIVE_FAKE_ROOT))

    # --- persistent state -------------------------------------------------------------

    def _load(self) -> dict[str, Any]:
        if not self.state_file.exists():
            return {
                "codes": {},
                "grants": {},
                "access": {},
                "files": {},
                "uploads": {},
                "flags": {"quota_exceeded": False, "fail_next": []},
            }
        return dict(json.loads(self.state_file.read_text()))

    def _save(self, state: dict[str, Any]) -> None:
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state))
        tmp.replace(self.state_file)

    def _mutate(self, fn: Any) -> Any:
        with _LOCK:
            state = self._load()
            result = fn(state)
            self._save(state)
            return result

    # --- controls used by the fake consent page and by tests ---------------------------

    def issue_code(self, *, code_challenge: str, scope: str, email: str, redirect_uri: str) -> str:
        code = "fake-code-" + secrets.token_urlsafe(16)
        self._mutate(
            lambda s: s["codes"].__setitem__(
                code,
                {
                    "challenge": code_challenge,
                    "scope": scope,
                    "email": email,
                    "redirect_uri": redirect_uri,
                    "client_id": settings.GOOGLE_OAUTH_CLIENT_ID,
                },
            )
        )
        return code

    def revoke_all(self) -> None:
        def fn(s: dict[str, Any]) -> None:
            for grant in s["grants"].values():
                grant["revoked"] = True

        self._mutate(fn)

    def set_quota_exceeded(self, value: bool) -> None:
        self._mutate(lambda s: s["flags"].__setitem__("quota_exceeded", value))

    def fail_next(self, count: int, status: int = 429, reason: str = "rateLimitExceeded") -> None:
        self._mutate(lambda s: s["flags"]["fail_next"].extend([[status, reason]] * count))

    def files(self) -> dict[str, Any]:
        return dict(self._load()["files"])

    def content(self, file_id: str) -> bytes:
        return (self.blobs / file_id).read_bytes()

    def calls_remaining_failures(self) -> int:
        return len(self._load()["flags"]["fail_next"])

    # --- transport ------------------------------------------------------------------------

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        with _LOCK:
            state = self._load()
            response = self._route(state, request)
            self._save(state)
            return response

    def _route(self, s: dict[str, Any], request: httpx.Request) -> httpx.Response:
        host, path = request.url.host, request.url.path
        if host == "oauth2.googleapis.com" and path == "/token":
            return self._token(s, parse_qs(request.content.decode()))
        if host == "oauth2.googleapis.com" and path == "/revoke":
            token = parse_qs(request.content.decode()).get("token", [""])[0]
            for grant_id, grant in s["grants"].items():
                if token in (grant_id, *grant.get("access", [])):
                    grant["revoked"] = True
            return httpx.Response(200, json={})
        if host != "www.googleapis.com":
            return httpx.Response(404)

        auth = request.headers.get("Authorization", "")
        access = s["access"].get(auth.removeprefix("Bearer "))
        if access is None or access["exp"] < time.time() or s["grants"][access["grant"]]["revoked"]:
            return _error(401, "authError")
        if s["flags"]["fail_next"]:
            status, reason = s["flags"]["fail_next"].pop(0)
            return _error(int(status), str(reason))
        grant = s["grants"][access["grant"]]
        files = s["files"]
        query = parse_qs(request.url.query.decode())

        if path == "/drive/v3/about":
            used = sum(int(f.get("size", 0)) for f in files.values())
            return httpx.Response(
                200,
                json={
                    "user": {"emailAddress": grant["email"]},
                    "storageQuota": {"limit": str(QUOTA_LIMIT), "usage": str(used)},
                },
            )
        if path == "/drive/v3/files" and request.method == "GET":
            return self._list(files, query.get("q", [""])[0], grant)
        if path == "/drive/v3/files" and request.method == "POST":
            meta = json.loads(request.content or b"{}")
            return self._create(s, grant, meta, None)
        if path == "/upload/drive/v3/files" and request.method == "POST":
            upload_type = query.get("uploadType", [""])[0]
            if upload_type == "multipart":
                meta, body = self._parse_multipart(request)
                return self._create(s, grant, meta, body)
            if upload_type == "resumable":
                upload_id = uuid.uuid4().hex
                s["uploads"][upload_id] = json.loads(request.content or b"{}")
                location = f"https://www.googleapis.com/upload/drive/v3/files?uploadType=resumable&upload_id={upload_id}"
                return httpx.Response(200, headers={"Location": location})
        if path == "/upload/drive/v3/files" and request.method == "PUT":
            meta = s["uploads"].pop(query.get("upload_id", [""])[0], None)
            if meta is None:
                return _error(404, "notFound")
            return self._create(s, grant, meta, request.content)

        match = re.fullmatch(r"/drive/v3/files/([\w-]+)", path)
        if match:
            file_id = match.group(1)
            record = files.get(file_id)
            if record is None or record["owner"] != grant["email"]:
                return _error(404, "notFound")
            if request.method == "GET":
                if query.get("alt") == ["media"]:
                    return httpx.Response(200, content=(self.blobs / file_id).read_bytes())
                return httpx.Response(200, json=record)
            if request.method == "PATCH":
                body = json.loads(request.content or b"{}")
                if "trashed" in body:
                    record["trashed"] = bool(body["trashed"])
                add = query.get("addParents", [""])[0]
                remove = query.get("removeParents", [""])[0]
                if add:
                    if add not in files:
                        return _error(404, "notFound")
                    record["parents"] = [p for p in record["parents"] if p != remove] + [add]
                return httpx.Response(200, json=record)
            if request.method == "DELETE":
                files.pop(file_id)
                (self.blobs / file_id).unlink(missing_ok=True)
                return httpx.Response(204)
        return httpx.Response(404)

    def _token(self, s: dict[str, Any], form: dict[str, list[str]]) -> httpx.Response:
        def field(name: str) -> str:
            return form.get(name, [""])[0]

        if (
            field("client_id") != settings.GOOGLE_OAUTH_CLIENT_ID
            or field("client_secret") != settings.GOOGLE_OAUTH_CLIENT_SECRET
        ):
            return httpx.Response(401, json={"error": "invalid_client"})
        if field("grant_type") == "authorization_code":
            code = s["codes"].pop(field("code"), None)  # single use
            if code is None or code["redirect_uri"] != field("redirect_uri"):
                return httpx.Response(400, json={"error": "invalid_grant"})
            verifier_hash = _b64(hashlib.sha256(field("code_verifier").encode()).digest())
            if verifier_hash != code["challenge"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            refresh = "fake-rt-" + secrets.token_urlsafe(24)
            s["grants"][refresh] = {
                "email": code["email"],
                "scope": code["scope"],
                "revoked": False,
                "access": [],
            }
            access = self._new_access(s, refresh)
            id_token = ".".join(
                [
                    _b64(b'{"alg":"none"}'),
                    _b64(json.dumps({"email": code["email"]}).encode()),
                    "sig",
                ]
            )
            return httpx.Response(
                200,
                json={
                    "access_token": access,
                    "expires_in": 3599,
                    "refresh_token": refresh,
                    "scope": code["scope"],
                    "token_type": "Bearer",
                    "id_token": id_token,
                },
            )
        if field("grant_type") == "refresh_token":
            grant = s["grants"].get(field("refresh_token"))
            if grant is None or grant["revoked"]:
                return httpx.Response(400, json={"error": "invalid_grant"})
            return httpx.Response(
                200,
                json={
                    "access_token": self._new_access(s, field("refresh_token")),
                    "expires_in": 3599,
                    "scope": grant["scope"],
                    "token_type": "Bearer",
                },
            )
        return httpx.Response(400, json={"error": "unsupported_grant_type"})

    @staticmethod
    def _new_access(s: dict[str, Any], refresh: str) -> str:
        token = "fake-at-" + secrets.token_urlsafe(24)
        s["access"][token] = {"grant": refresh, "exp": time.time() + 3599}
        s["grants"][refresh]["access"].append(token)
        return token

    def _list(self, files: dict[str, Any], q: str, grant: dict[str, Any]) -> httpx.Response:
        name = re.search(r"name = '((?:[^'\\]|\\.)*)'", q)
        parent = re.search(r"'([\w-]+)' in parents", q)
        mime = re.search(r"mimeType = '([^']+)'", q)
        result = [
            f
            for f in files.values()
            if f["owner"] == grant["email"]
            and not f["trashed"]
            and (not name or f["name"] == name.group(1).replace("\\'", "'").replace("\\\\", "\\"))
            and (not parent or parent.group(1) in f["parents"])
            and (not mime or f["mimeType"] == mime.group(1))
        ]
        return httpx.Response(200, json={"files": result})

    def _create(
        self, s: dict[str, Any], grant: dict[str, Any], meta: dict[str, Any], body: bytes | None
    ) -> httpx.Response:
        if body is not None and s["flags"]["quota_exceeded"]:
            return _error(403, "storageQuotaExceeded")
        for parent in meta.get("parents", []):
            if parent not in s["files"]:
                return _error(404, "notFound")
        file_id = "fake-" + uuid.uuid4().hex
        record = {
            "id": file_id,
            "name": meta.get("name", "untitled"),
            "mimeType": meta.get("mimeType", "application/octet-stream"),
            "parents": meta.get("parents", []),
            "trashed": False,
            "appProperties": meta.get("appProperties", {}),
            "size": str(len(body)) if body is not None else "0",
            "owner": grant["email"],
        }
        if body is not None:
            (self.blobs / file_id).write_bytes(body)
        s["files"][file_id] = record
        return httpx.Response(200, json=record)

    @staticmethod
    def _parse_multipart(request: httpx.Request) -> tuple[dict[str, Any], bytes]:
        boundary = request.headers["Content-Type"].split("boundary=", 1)[1].strip('"')
        parts = request.content.split(f"--{boundary}".encode())
        payloads = []
        for part in parts:
            if b"\r\n\r\n" not in part:
                continue
            _headers, body = part.split(b"\r\n\r\n", 1)
            payloads.append(body.removesuffix(b"\r\n"))
        return json.loads(payloads[0]), payloads[1]
