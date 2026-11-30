import uuid
from typing import Any

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404, HttpRequest, HttpResponse
from django.shortcuts import redirect, render
from django.utils.translation import gettext as _
from django.views.decorators.http import require_http_methods, require_POST

from apps.core.uploads import validate_upload
from apps.identity.decorators import tenant_capability_required
from apps.identity.permissions import tenant_capabilities
from apps.identity.roles import Capability
from apps.integrations.services import get_account
from apps.tenants.routing import request_tenant_reverse

from . import services
from .backends.base import StorageError
from .forms import MoveForm, UploadForm
from .models import FileSource


def tenant_of(request: HttpRequest) -> Any:
    return request.tenant  # type: ignore[attr-defined]


def _back(request: HttpRequest) -> HttpResponse:
    return redirect(request_tenant_reverse(request, "tenant:files"))


@tenant_capability_required(Capability.DOCUMENT_VIEW)
@require_http_methods(["GET", "POST"])
def files_page(request: HttpRequest) -> HttpResponse:
    tenant = tenant_of(request)
    can_manage = Capability.DOCUMENT_MANAGE in tenant_capabilities(request.user, tenant)
    form = UploadForm(request.POST or None, request.FILES or None)
    if request.method == "POST":
        if not can_manage:
            raise Http404
        if form.is_valid():
            upload = form.cleaned_data["file"]
            try:
                checked = validate_upload(upload)
                services.store_file(
                    tenant=tenant,
                    folder_key=form.cleaned_data["folder"],
                    name=upload.name,
                    content=upload.read(),
                    mime_type=checked.content_type,
                    actor=request.user,
                    source=FileSource.WEB,
                )
            except ValidationError as exc:
                form.add_error("file", exc)
            except StorageError as exc:
                messages.error(request, _(exc.user_message))
                return _back(request)
            else:
                messages.success(request, _("File saved."))
                return _back(request)
    rows = [
        (
            f,
            request_tenant_reverse(request, "tenant:file_download", file_id=f.pk),
            request_tenant_reverse(request, "tenant:file_delete", file_id=f.pk),
            request_tenant_reverse(request, "tenant:file_move", file_id=f.pk),
        )
        for f in services.list_files(tenant)
    ]
    return render(
        request,
        "documents/files.html",
        {
            "form": form,
            "move_form": MoveForm(),
            "rows": rows,
            "can_manage": can_manage,
            "drive": get_account(tenant),
        },
    )


def _file(request: HttpRequest, file_id: uuid.UUID) -> Any:
    stored = services.get_file(tenant_of(request), file_id)
    if stored is None:
        raise Http404
    return stored


@tenant_capability_required(Capability.DOCUMENT_VIEW)
def file_download(request: HttpRequest, file_id: uuid.UUID) -> HttpResponse:
    stored = _file(request, file_id)
    try:
        content = services.read_file(
            tenant=tenant_of(request),
            stored=stored,
            actor=request.user,
        )
    except StorageError as exc:
        messages.error(request, _(exc.user_message))
        return _back(request)
    response = HttpResponse(content, content_type=stored.mime_type)
    response["Content-Disposition"] = f'attachment; filename="{stored.name}"'
    response["Cache-Control"] = "private, no-store"
    response["Content-Security-Policy"] = "default-src 'none'; sandbox"
    return response


@require_POST
@tenant_capability_required(Capability.DOCUMENT_MANAGE)
def file_delete(request: HttpRequest, file_id: uuid.UUID) -> HttpResponse:
    stored = _file(request, file_id)
    try:
        services.delete_file(
            tenant=tenant_of(request),
            stored=stored,
            actor=request.user,
        )
    except StorageError as exc:
        messages.error(request, _(exc.user_message))
    else:
        messages.success(request, _("File deleted."))
    return _back(request)


@require_POST
@tenant_capability_required(Capability.DOCUMENT_MANAGE)
def file_move(request: HttpRequest, file_id: uuid.UUID) -> HttpResponse:
    stored = _file(request, file_id)
    form = MoveForm(request.POST)
    if form.is_valid():
        try:
            services.move_file(
                tenant=tenant_of(request),
                stored=stored,
                folder_key=form.cleaned_data["folder"],
                actor=request.user,
            )
        except StorageError as exc:
            messages.error(request, _(exc.user_message))
        else:
            messages.success(request, _("File moved."))
    return _back(request)
