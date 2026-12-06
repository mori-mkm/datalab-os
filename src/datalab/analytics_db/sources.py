"""Server-side source registry (contract §1). A run's source never changes; no fallback between sources.

The browser and any model only ever send a source id; DSN, role and profile are resolved here.
"""

from __future__ import annotations

from datalab.analytics_db.executor import COMMERCE_PROFILE, PROFILE, AnalyticsDbError
from datalab.analytics_db.uc_engine import UC_PROFILE
from datalab.config import Settings

SOURCES: dict[str, dict] = {
    "pg_fixture": {"label": "PostgreSQL fixture (v0.4, SP)", "status": "available", "engine": "rules-v1",
                   "setting": "analytics_dsn", "profile": PROFILE},
    "pg_commerce": {"label": "PostgreSQL commerce (semântico)", "status": "available", "engine": "semantic-v1",
                    "setting": "commerce_dsn", "profile": COMMERCE_PROFILE},
    # status is computed by `status()`: available iff UC endpoint and runtime token are set (contract C2)
    "uc_commerce": {"label": "Unity Catalog commerce (v0.6)", "status": "reserved", "engine": "unity-catalog",
                    "setting": None, "profile": UC_PROFILE},
}
DEFAULT = "pg_fixture"


def _uc_configured(settings: Settings) -> bool:
    return bool(getattr(settings, "uc_endpoint", None) and getattr(settings, "uc_token", None))


def configured(settings: Settings, sid: str) -> bool:
    if sid == "uc_commerce":
        return _uc_configured(settings)
    setting = SOURCES[sid]["setting"]
    return bool(setting and getattr(settings, setting) is not None)


def status(settings: Settings, sid: str) -> str:
    """Registry status of a known source; `uc_commerce` is reserved until UC endpoint and token are set."""
    if sid == "uc_commerce":
        return "available" if _uc_configured(settings) else "reserved"
    return SOURCES[sid]["status"]


def public(settings: Settings) -> list[dict]:
    """Public view: never DSN, host, role, token or password."""
    return [{"id": sid, "label": s["label"], "status": status(settings, sid), "engine": s["engine"],
             "configured": configured(settings, sid)} for sid, s in SOURCES.items()]


def dsn(settings: Settings, source: str) -> str:
    """The runtime DSN of an available source; `not_configured` when missing (never another source's DSN)."""
    secret = getattr(settings, SOURCES[source]["setting"])
    if secret is None:
        raise AnalyticsDbError("not_configured", f"source {source} is not configured")
    return secret.get_secret_value()
