import os
import re
import ssl
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Cap for the inter-message pause in immediate Telegram publishing. A misconfigured
# (or stale) value used to stall the batch for minutes: the pause is clamped to this
# ceiling in both app/processors/pipeline.py and app/telegram/publisher.py, so a bad
# env override can never turn into a multi-minute asyncio.sleep again.
IMMEDIATE_PUBLISH_DELAY_CAP_SECONDS = 5.0


# Ceilings for the application engine (SQLAlchemy + asyncpg). Without them a query
# that waits on a lock or on a half-open connection blocks the event loop silently;
# app/ai/postgres_adapter.py sets the same pair for the rotator's psycopg adapter.
ASYNCPG_CONNECT_TIMEOUT_SECONDS = 15
ASYNCPG_COMMAND_TIMEOUT_SECONDS = 30
ASYNCPG_STATEMENT_TIMEOUT_MS = 30_000
ASYNCPG_LOCK_TIMEOUT_MS = 10_000

ASYNC_PG_SSL_MODES = frozenset({"require", "verify-ca", "verify-full"})


def _query_param(url: str, name: str) -> str | None:
    """Return the lowercase value of a query parameter, or None."""
    for key, value in parse_qsl(urlsplit(url).query, keep_blank_values=True):
        if key.lower() == name:
            return value.lower()
    return None


def _without_query_param(url: str, name: str) -> str:
    """Return the URL with every occurrence of the given query parameter removed."""
    parts = urlsplit(url)
    query = [
        (key, value)
        for key, value in parse_qsl(parts.query, keep_blank_values=True)
        if key.lower() != name
    ]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def build_asyncpg_ssl_context(
    sslmode: str | None,
    cafile: str | None = None,
) -> ssl.SSLContext | None:
    """Build the asyncpg ``ssl`` argument with libpq-compatible semantics.

    - ``require``: encrypt only, no certificate validation (libpq behaviour).
    - ``verify-ca``: validate the chain against ``cafile`` or the system roots,
      without checking the hostname.
    - ``verify-full``: validate chain and hostname.

    Supplying a CA file upgrades ``require`` to real validation, so moving to a
    verified connection later only needs ``POSTGRES_SSLROOTCERT``; no code change.
    """
    if sslmode not in ASYNC_PG_SSL_MODES:
        return None

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = sslmode == "verify-full"

    if cafile:
        context.load_verify_locations(cafile=cafile)
        context.verify_mode = ssl.CERT_REQUIRED
    elif sslmode == "require":
        context.verify_mode = ssl.CERT_NONE
    else:
        context.load_default_certs()
        context.verify_mode = ssl.CERT_REQUIRED

    return context


class Settings(BaseSettings):
    app_env: str = "development"
    # Explicit safe-test mode for controlled Worker startup against an isolated test DB.
    # When enabled, startup collection/reconciliation/sync and all publication/Telegraph
    # side effects are suppressed. Fail-closed: cannot be enabled in production.
    worker_safe_mode: bool = False
    database_url: str = "postgresql+asyncpg://newsbot:CHANGE_THIS_PASSWORD@localhost:5432/newsbot"
    postgres_sslrootcert: str = ""  # optional CA bundle path (e.g. Aiven ca.pem) to verify the DB certificate
    gemini_api_key: str = ""
    gemini_primary_model: str = "gemini-3.8-flash"
    gemini_fallback_model: str = "gemini-3.5-flash-lite"
    # Tertiary fallback: both Lite models answer 503 (high demand) at peak hours, and a
    # failure of the fallback used to end the batch. This model is tried last so a single
    # run survives the simultaneous unavailability of the two Lite models.
    gemini_tertiary_model: str = "gemini-3.8-flash"
    gemini_enable_fallback: bool = True
    gemini_key_db_path: str = "data/gemini_keys.db"  # DEPRECATED (F-1): ignored; SQLite removed, state in PostgreSQL
    gemini_log_retention_days: int = 30  # Retention days for gemini_request_log cleanup
    gemini_model: str = "gemini-3.8-flash"
    # Phase 15 (policy A): an item whose source has no body at all (title only) must not
    # be summarised and published as a full story. "flag" parks it as
    # flagged_for_review with the reason recorded, and no model call is spent; the item
    # stays in the database, so a later run can retry it once a real body exists.
    # Default "publish" keeps the existing behaviour until the rollout is approved, so
    # this change is reversible without a code revert.
    title_only_mode: str = "publish"  # "publish" | "flag"
    telegram_bot_token: str = ""
    telegram_channel_id: str = ""
    telegram_admin_chat_id: int = 0
    timezone: str = "Asia/Tehran"
    collection_interval_minutes: int = 60
    daily_report_hour: int = 8
    daily_report_minute: int = 0
    daily_card_enabled: bool = True
    daily_card_hour: int = 7
    daily_card_target: str = "admin"  # 'admin', 'channel', or 'both'
    # Briefing hours in local time (Asia/Tehran). Two slots of twelve hours each: the
    # morning bulletin covers 20:00-08:00 and the evening one 08:00-20:00, so coverage
    # stays gapless and nothing repeats.
    report_slots: str = "8,20"
    # A scheduled GitHub run can start late or be dropped entirely, so a slot stays
    # publishable for this many hours after its start instead of only during that hour.
    # Phase Y-10: six hours covers a dropped 20:00 run plus the next collection cycle,
    # and the window still closes before the following slot (clamped to 1..11).
    slot_grace_hours: int = 6
    # A slot whose run was dropped is recovered for this long (hours). Anything older is
    # logged and left alone instead of publishing a stale briefing.
    slot_recovery_lookback_hours: int = 48
    # Bound the work of one recovery pass: at most this many missed slots per run.
    max_recovery_slots_per_run: int = 4
    # The full 12-hour report is published on Telegraph; Telegram only carries a short
    # notification with the index link, so message length never truncates the report.
    # TELEGRAPH_ACCESS_TOKEN comes from https://telegra.ph/api (createAccount). Without it
    # a throwaway account is created per run and a warning asks the operator to persist one.
    telegraph_enabled: bool = True
    telegraph_access_token: str = ""
    telegraph_author_name: str = "پایش تحولات خاورمیانه"
    telegraph_author_url: str = ""
    telegraph_short_name: str = "middle_east_news"
    telegraph_api_base: str = "https://api.telegra.ph"
    telegraph_timeout_seconds: float = 20.0
    # Publication Operation Ledger owner resolution: both values must be set before
    # resolve_operation or confirm_verified_publication can run. Missing values fail
    # closed. The token is never logged or stored in the ledger.
    publication_owner_id: str = ""
    publication_owner_token: str = ""
    # Phase Y-9: an article older than this (publication time, else collection time)
    # is not worth an AI call. It is stored as 'expired' so dedup never re-inserts it.
    article_max_age_hours: int = 24
    # A failed article gets a separate retry window measured from `collected_at`.
    # The publication age can close before the next hourly run, which left 125 rows
    # stuck as `failed` with unused attempts. 48h recovers the recent ones without
    # pulling the multi-week tail back into the queue. 0 is a deliberate off switch;
    # a negative value has no meaning and is rejected at startup.
    failed_retry_window_hours: int = 48
    # Ceiling per run. Kept at 35 so one cycle (full-text fetch + one model call per
    # article at ai_processing_concurrency) finishes well inside 15-20 minutes and can
    # never overlap the next hourly run.
    max_articles_per_batch: int = 35
    ai_max_attempts: int = 3  # attempts per article before a transient failure is final
    ai_max_consecutive_failures: int = 5  # stop a batch after this many transient AI errors in a row
    ai_request_timeout_seconds: int = 45  # hard ceiling for a single model call (SDK retries can hang for minutes)
    # The network half of a batch (full-text fetch + one model call per article) runs in
    # parallel because it is pure I/O wait. Four keeps a 45-article batch inside the
    # hourly window while staying far below the ~30 RPM Lite ceiling (~48 calls/hour).
    ai_processing_concurrency: int = 4
    # Phase A: atomic Article processing claim lease. The lease is renewed by a
    # lightweight heartbeat every lease/3 while an article is in flight, because one
    # analysis can include a multi-model timeout chain and language repair that run much
    # longer than a short fixed lease. If the process stops, the lease expires and a later
    # run can reclaim the article; fencing generation prevents the old worker from
    # finalizing after takeover.
    article_claim_lease_seconds: int = 300
    # A publisher that takes longer than this loses its turn for full-text extraction; the
    # stored RSS summary is analysed instead, so one slow site cannot hold a batch slot.
    article_body_fetch_timeout_seconds: float = 15.0
    # A perspective matrix sends up to max_perspective_articles excerpts in one prompt and
    # is structurally slower than single-article analysis, so it gets its own ceiling
    # instead of the 30-second analysis one that timed out in production.
    ai_perspectives_timeout_seconds: int = 75
    ai_perspectives_retries: int = 1  # at most one extra attempt, and only after a timeout
    immediate_publish_enabled: bool = True
    immediate_publish_only_new_events: bool = True
    immediate_publish_max_per_run: int = 5
    immediate_publish_min_importance: int = 4
    # Phase Y-1: deterministic check that numbers in the Persian output are grounded in
    # the text the model actually saw. "log" records findings in ai_payload only;
    # "flag" parks the article for review instead of publishing it.
    number_check_mode: Literal["off", "log", "flag"] = "log"
    # Phase P1: untranslated-Arabic gate over Persian output. The modes now match the
    # Latin gate exactly: "off" disables the gate and its ai_payload key, "log" only
    # records, "warn" records and logs a warning, "block" parks the article as
    # `arabic_residue_blocked`. The default is "block" because that is what production
    # did in practice since Phase 20-A2 (the gate parked regardless of this setting), so
    # this value preserves the current publishing behaviour; "log" and "warn" are now
    # real, opt-in modes instead of dead settings.
    arabic_residue_mode: Literal["off", "log", "warn", "block"] = "block"
    # Phase B: Latin script leakage gate over Persian output. "log" records the score
    # in ai_payload only, "warn" raises it into the quality report, "block" parks the
    # article as `latin_leakage_blocked`. Default is "log" so publishing behaviour is
    # unchanged until the block rate has been measured on real data.
    latin_leakage_mode: Literal["off", "log", "warn", "block"] = "log"
    # Phase 19 (3f): source-to-translation fact coverage (diagnostic only).
    # Default off: no change to publishing behaviour until explicitly enabled.
    fact_status_enabled: bool = False
    # Phase Z: at most one admin alert per run about the articles parked for review.
    flag_alert_enabled: bool = True
    flag_alert_max_per_run: int = 5
    immediate_publish_delay_seconds: float = 5.0
    immediate_publish_dry_run: bool = False
    min_importance: int = 2
    max_daily_report_items: int = 15  # hard cap on distinct events in one daily bulletin (Phase R-3)
    # Ignore events ingested before the Phase N/R cleanliness date (YYYY-MM-DD, empty disables it).
    daily_report_min_created_at: str = "2026-11-13"
    # Narrative matrix (Phase T-2): compare the camps that covered one event instead of
    # publishing a single voice. One model call per event, only once a second camp joins.
    perspectives_enabled: bool = True
    max_perspective_articles: int = 5
    perspective_excerpt_chars: int = 1800
    # Matrices missing for events that two camps already cover are rebuilt while the
    # briefing is generated, bounded so one briefing cannot spend the whole quota.
    max_perspective_backfill_per_briefing: int = 3
    min_summary_len_for_full_text: int = 800
    require_full_text_for_ai: bool = True
    # Phase Y-13: Event integrity, liveblog limits, perspective gating, bulletin section caps
    liveblog_max_importance: int = 3
    perspective_min_shared_actors: int = 1
    bulletin_section1_max: int = 12
    bulletin_require_regional: bool = True
    show_silent_parties: bool = False

    @model_validator(mode="after")
    def _reject_safe_mode_in_production(self) -> "Settings":  # noqa: UP037 - Python 3.12 needs the quoted reference
        """Fail closed: safe-test mode must never run in production."""
        if self.worker_safe_mode and str(self.app_env).strip().lower() == "production":
            raise ValueError("worker_safe_mode cannot be enabled when APP_ENV is production")
        return self

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore"
    )

    @field_validator("slot_grace_hours")
    @classmethod
    def _clamp_slot_grace_hours(cls, value: int) -> int:
        """Keep the catch-up window inside a single slot.

        Zero or a negative value would mean "no window at all" (the old behaviour that
        lost bulletins), and a value above 11 hours would let one slot's window run into
        the next slot and publish the wrong bulletin.
        """
        return min(max(int(value), 1), 11)

    @field_validator("immediate_publish_delay_seconds")
    @classmethod
    def _clamp_immediate_publish_delay_seconds(cls, value: float) -> float:
        """Cap the inter-message pause so a bad env override cannot stall the batch.

        The pause paces Telegram sends to avoid FloodWait, but a multi-minute value
        (misconfigured IMMEDIATE_PUBLISH_DELAY_SECONDS) turned into a silent
        multi-minute asyncio.sleep before every immediate post. Clamp to the ceiling;
        a negative value means "no pause".
        """
        return min(max(float(value), 0.0), IMMEDIATE_PUBLISH_DELAY_CAP_SECONDS)

    @field_validator("ai_perspectives_retries")
    @classmethod
    def _clamp_perspectives_retries(cls, value: int) -> int:
        """At most one extra attempt: a second retry only doubles latency."""
        return min(max(int(value), 0), 1)

    @field_validator("failed_retry_window_hours")
    @classmethod
    def _reject_negative_retry_window(cls, value: int) -> int:
        """Zero turns retry off on purpose; a negative window has no meaning."""
        if int(value) < 0:
            raise ValueError("failed_retry_window_hours must be >= 0")
        return int(value)

    @field_validator("article_claim_lease_seconds")
    @classmethod
    def _require_positive_claim_lease(cls, value: int) -> int:
        """A non-positive lease would expire before any worker could own the article."""
        if int(value) < 1:
            raise ValueError("article_claim_lease_seconds must be >= 1")
        return int(value)

    @field_validator("database_url", mode="before")
    @classmethod
    def fix_database_url(cls, v: str) -> str:
        if not isinstance(v, str):
            return v
        # فقط پیشوند postgres:// را اصلاح می‌کنیم
        if v.startswith("postgres://"):
            v = v.replace("postgres://", "postgresql+asyncpg://", 1)
        elif v.startswith("postgresql://"):
            v = v.replace("postgresql://", "postgresql+asyncpg://", 1)

        # تغییر sslmode حذف شد تا psycopg و asyncpg هر دو بتوانند از آن استفاده کنند
        return v

    @property
    def database_url_for_asyncpg(self) -> str:
        """DSN for SQLAlchemy's asyncpg driver.

        asyncpg does not understand the libpq-style ``sslmode`` query argument
        and raises ``TypeError: connect() got an unexpected keyword argument
        'sslmode'``. It is stripped here and translated into
        ``asyncpg_connect_args`` instead, while the original ``database_url``
        stays intact for psycopg (the gemini-api-rotator adapter).
        """
        url = _without_query_param(self.database_url, "sslmode")
        return _without_query_param(url, "sslrootcert")

    @property
    def asyncpg_connect_args(self) -> dict[str, object]:
        """asyncpg connect options: TLS plus the query ceilings of the app engine.

        ``connect_timeout`` only covers establishing the connection. A COMMIT that
        waits on a row lock, or a read on a half-open TCP connection to Aiven, used
        to wait forever with no log line at all: run #247 showed 265 seconds between
        two logs while the loop sat in ``selectors.select`` with every thread idle.
        ``command_timeout`` is asyncpg's client-side ceiling per statement, and the
        server-side ``statement_timeout``/``lock_timeout`` make PostgreSQL abort the
        statement itself (the same pair the rotator adapter sets for psycopg).
        """
        sslmode = _query_param(self.database_url, "sslmode")
        cafile = self.postgres_sslrootcert or _query_param(self.database_url, "sslrootcert")
        context = build_asyncpg_ssl_context(sslmode, cafile)
        args: dict[str, object] = {
            "timeout": ASYNCPG_CONNECT_TIMEOUT_SECONDS,
            "command_timeout": ASYNCPG_COMMAND_TIMEOUT_SECONDS,
            "server_settings": {
                "statement_timeout": str(ASYNCPG_STATEMENT_TIMEOUT_MS),
                "lock_timeout": str(ASYNCPG_LOCK_TIMEOUT_MS),
            },
        }
        if context is not None:
            args["ssl"] = context
        return args

    def get_gemini_keys(self) -> list[str]:
        """Extract all configured Gemini API keys from environment and settings."""
        keys = []
        # Check numbered keys: GEMINI_KEY_1, GEMINI_KEY_2, ...
        for env_k, env_v in sorted(os.environ.items()):
            if re.match(r"^GEMINI_KEY_\d+$", env_k) and env_v:
                for item in env_v.split(","):
                    val = item.strip()
                    if val and val not in ("AIza...", "YOUR_GEMINI_API_KEY") and val not in keys:
                        keys.append(val)

        # Check GEMINI_API_KEY (supports single key or comma-separated keys: key1, key2, ...)
        if self.gemini_api_key:
            for item in self.gemini_api_key.split(","):
                val = item.strip()
                if val and val not in ("AIza...", "YOUR_GEMINI_API_KEY") and val not in keys:
                    keys.append(val)

        return keys

    def validate_runtime(self) -> list[str]:
        missing = []
        if not self.get_gemini_keys():
            missing.append("GEMINI_API_KEY")
        if not self.telegram_bot_token or "YOUR_TELEGRAM_BOT_TOKEN" in self.telegram_bot_token:
            missing.append("TELEGRAM_BOT_TOKEN")
        if not self.telegram_channel_id or self.telegram_channel_id == "-1001234567890":
            missing.append("TELEGRAM_CHANNEL_ID")
        if not self.telegram_admin_chat_id:
            missing.append("TELEGRAM_ADMIN_CHAT_ID")
        return missing

settings = Settings()
