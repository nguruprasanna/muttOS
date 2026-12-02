"""The shared demo server (e.g. muttos.srirayaru.com), for invited testers only.

Everything production enforces still applies: HTTPS, secure cookies, real secrets,
no fake social login, and no mock sign-in codes. Three things are relaxed so testers
can try every flow without real money or real mailboxes:

* email goes to the demo's own Mailpit inbox and never reaches real people;
* the built-in TEST payment gateway may be switched on;
* Google Drive may run in its local simulation.

The whole site sits behind a shared password at the reverse proxy (see
docs/deploy-demo.md), so strangers and search engines never reach it.
"""

from . import _flags

_flags.DEMO = True

from .prod import *  # noqa: E402,F403
from .prod import EMAIL_HOST, SOCIAL_LOGIN_MODE  # noqa: E402

if EMAIL_HOST not in ("mailpit", "localhost"):
    # A demo must never email real people (devotees, donors) from test data.
    raise RuntimeError("The demo sends email only to its own Mailpit (EMAIL_HOST=mailpit)")
if SOCIAL_LOGIN_MODE == "fake":
    raise RuntimeError("SOCIAL_LOGIN_MODE=fake would let anyone sign in as anyone")

# Mutts live under one name: https://muttos.srirayaru.com/<location>/
TENANT_HOST_ROUTING_ENABLED = False
