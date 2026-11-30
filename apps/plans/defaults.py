"""Starting plans (from the blueprint's commercial model). Platform admins edit them at
/platform/plans/; these values are only used to create plans when none exist."""

from .models import GB, MB

DEFAULT_PLANS = [
    # code, name, ₹/month, server storage, largest file, video, default, order
    ("community", "Community (free)", 0, 2 * GB, 50 * MB, True, True, 1),
    ("basic", "Basic", 699, 25 * GB, 200 * MB, True, False, 2),
    ("pro", "Pro", 2499, 100 * GB, 200 * MB, True, False, 3),
]
