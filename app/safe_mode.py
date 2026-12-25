"""Centralized guard for the explicit safe-test Worker mode.

All side-effect boundaries consult :func:`is_worker_safe_mode` so the check stays
in one place. The helper reads the live ``settings`` object so test monkeypatches
of ``app.config.settings`` are respected.
"""


def is_worker_safe_mode() -> bool:
    from app.config import settings

    return bool(getattr(settings, "worker_safe_mode", False))
