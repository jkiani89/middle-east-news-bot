import logging
import re
from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock

import pytest
from sqlalchemy.dialects import postgresql

from app.ai.persian_lint import (
    bounded_latin_tokens,
    detect_latin_leakage,
    latin_leakage_tokens,
)
from app.ai.provider import MockAIProvider
from app.ai.summarizer import (
    NewsAnalysis,
    _build_language_repair_prompt,
    _needs_second_repair_attempt,
    _repair_field_decision,
    analyze_article,
)
from app.config import settings
from app.database.models import Article, Event
from app.processors.pipeline import (
    DECISION_ARABIC_RESIDUE,
    DECISION_LATIN_LEAKAGE,
    FINAL_STATUS_BLOCKED,
    FINAL_STATUS_LATIN_LEAKAGE,
    build_processing_query,
    decide_final_status,
    process_collected_articles,
)


def _canned(mixed: bool = True) -> dict:
    tail = " ندmam" if mixed else ""
    return {
        "is_relevant": True,
        "is_injection_attempt": False,
        "categories": ["DIP"],
        "event_title": "Riyadh diplomatic meeting",
        "headline_fa": (
            "نشست دیپلماتیک مقام‌های ارشد در ریاض برای بررسی امنیت منطقه‌ای"
            + tail
        ),
        "summary_fa": (
            "به گزارش منابع رسمی، وزیران امور خارجه در ریاض گردهم آمدند و "
            "درباره امنیت منطقه و ادامه گفت‌وگوها رایزنی کردند."
            + tail
        ),
        "countries": ["عربستان سعودی"],
        "actors": ["وزیران امور خارجه"],
        "location": "Riyadh",
        "importance": 4,
        "verification_status": "confirmed",
    }


def test_latin_leakage_detects_glued_tokens() -> None:
    assert latin_leakage_tokens("پاسخ ندmam.") == ["ندmam"]
    assert latin_leakage_tokens("آسیبی نرسmemod.") == ["نرسmemod"]
    assert latin_leakage_tokens("خوانdند") == ["خوانdند"]
    assert latin_leakage_tokens("جرusalem پست") == ["جرusalem"]
    assert latin_leakage_tokens("دنی دانon") == ["دانon"]
    assert latin_leakage_tokens("سعیدResponseWriter") == ["سعیدResponseWriter"]


def test_latin_leakage_ignores_standalone_latin() -> None:
    assert latin_leakage_tokens("USA NATO TASS UKMTO") == []
    assert latin_leakage_tokens("MQ-9 E-1") == []
    assert latin_leakage_tokens("ClashReport،") == []
    assert latin_leakage_tokens("جی‌دی ونس") == []


def test_latin_leakage_zwnj_is_removed() -> None:
    assert latin_leakage_tokens("سعید\u200cResponseWriter") == ["سعیدResponseWriter"]


def test_latin_leakage_boundary_cases() -> None:
    assert latin_leakage_tokens("ند mam") == []
    assert latin_leakage_tokens("ند,mam") == []
    assert latin_leakage_tokens("ند1mam") == []
    assert latin_leakage_tokens("ندMAM") == ["ندMAM"]
    assert latin_leakage_tokens("") == []


def test_detect_latin_leakage_modes() -> None:
    result = detect_latin_leakage("تیتر", "پاسخ ندmam", mode="off")
    assert result["detected"] is False
    assert result["blocking"] is False
    assert result["level"] == "none"
    assert result["signals"]["mixed_tokens"] == []

    result = detect_latin_leakage("تیتر", "پاسخ ندmam", mode="log")
    assert result["detected"] is True
    assert result["blocking"] is False
    assert result["level"] == "log"

    result = detect_latin_leakage("تیتر", "پاسخ ندmam", mode="warn")
    assert result["detected"] is True
    assert result["blocking"] is False
    assert result["level"] == "warn"

    result = detect_latin_leakage("تیتر", "پاسخ ندmam", mode="block")
    assert result["detected"] is True
    assert result["blocking"] is True
    assert result["level"] == "block"

    result = detect_latin_leakage("تیتر", "پاسخ نداده", mode="block")
    assert result["detected"] is False
    assert result["blocking"] is False


def test_bounded_latin_tokens_limits_count_and_length() -> None:
    tokens = ["ن" + "a" * 60] + [f"نx{index}" for index in range(10)]
    bounded = bounded_latin_tokens(tokens)

    assert len(bounded) == 6
    assert all(len(token) <= 40 for token in bounded)
    assert bounded_latin_tokens([]) == []


def test_repair_candidate_with_latin_is_rejected_in_block_mode() -> None:
    """B1: only block mode rejects a candidate that still carries Latin glue."""
    current = "پاسخ رسمی دولت به گزارش خبرگزاری درباره رویداد منطقه‌ای ندmam بود."
    accepted, reason = _repair_field_decision(
        current, current, "", set(), latin_leakage_mode="block"
    )
    assert accepted is False
    assert reason == "still_latin_leakage"


@pytest.mark.parametrize("mode", ["log", "warn"])
def test_repair_candidate_with_latin_is_accepted_in_report_only_modes(mode: str) -> None:
    """B1: log and warn are report-only, so a repaired field is not thrown away."""
    current = "پاسخ رسمی دولت به گزارش خبرگزاری درباره رویداد منطقه‌ای ندmam بود."
    accepted, reason = _repair_field_decision(
        current, current, "", set(), latin_leakage_mode=mode
    )
    assert accepted is True
    assert reason == "accepted"


class _SeqProvider:
    """Returns one canned payload per call, in order."""

    def __init__(self, responses: list[dict]) -> None:
        self._responses = list(responses)
        self.prompts: list[str] = []

    @property
    def model_name(self) -> str:
        return "seq-model"

    async def generate_json(self, prompt: str, system_instruction=None, **kwargs):
        self.prompts.append(prompt)
        return self._responses.pop(0)


_ARABIC_LEAKY = {
    "is_relevant": True,
    "is_injection_attempt": False,
    "categories": ["DIP"],
    "event_title": "Riyadh diplomatic meeting",
    "headline_fa": "نشست دیپلماتیک مقام‌های ارشد در ریاض",
    "summary_fa": (
        "به گزارش منابع، المستشاره القانونیه التی قال خلال الاجتماع "
        "درباره امنیت منطقه صحبت کرد."
    ),
    "countries": ["عربستان سعودی"],
    "actors": ["وزیران امور خارجه"],
    "location": "Riyadh",
    "importance": 4,
    "verification_status": "confirmed",
}

_REPAIRED_WITH_LATIN = {
    **_ARABIC_LEAKY,
    "summary_fa": (
        "به گزارش منابع، مشاور حقوقی دولت در جریان نشست درباره امنیت منطقه "
        "صحبت کرد ندmam."
    ),
}


@pytest.mark.asyncio
async def test_log_mode_publishes_when_the_repair_still_has_latin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B1: a repaired draft with Latin glue is accepted in log mode, so the article
    keeps the repair and is not parked by the Arabic gate."""
    monkeypatch.setattr(settings, "latin_leakage_mode", "log")
    provider = _SeqProvider([_ARABIC_LEAKY, _REPAIRED_WITH_LATIN])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]

    assert "ندmam" in analysis.summary_fa
    assert meta["repair_outcome"] == "accepted"
    assert meta["fields"]["summary_fa"] == "accepted"
    assert detect_latin_leakage(analysis.headline_fa, analysis.summary_fa, mode="log")[
        "blocking"
    ] is False


@pytest.mark.asyncio
async def test_block_mode_keeps_the_old_draft_when_the_repair_still_has_latin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """B1: block mode still rejects that candidate and records the field reason."""
    monkeypatch.setattr(settings, "latin_leakage_mode", "block")
    provider = _SeqProvider([_ARABIC_LEAKY, _REPAIRED_WITH_LATIN, _REPAIRED_WITH_LATIN])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]

    assert "ندmam" not in analysis.summary_fa
    assert meta["fields"]["summary_fa"] == "still_latin_leakage"


@pytest.mark.asyncio
async def test_latin_only_leak_spends_the_second_attempt(monkeypatch: pytest.MonkeyPatch) -> None:
    """B3: a Latin-only leak must reach attempt 2, not only the Arabic detector path."""
    monkeypatch.setattr(settings, "latin_leakage_mode", "block")
    provider = _SeqProvider([_canned(), _canned(), _canned(mixed=False)])

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]

    assert len(provider.prompts) == 3  # analysis + attempt 1 + attempt 2
    assert meta["attempts"] == 2
    assert meta["recovery_path"] == "fallback_repair"
    assert "ندmam" not in analysis.summary_fa


@pytest.mark.parametrize(
    ("after_blocking", "latin_blocking", "expected"),
    [
        (True, False, True),   # Arabic residue only
        (False, True, True),   # Latin leakage only
        (True, True, True),    # both
        (False, False, False),  # nothing blocking
    ],
)
def test_second_attempt_condition_covers_all_blocking_combinations(
    after_blocking: bool, latin_blocking: bool, expected: bool
) -> None:
    """B3: attempt 2 must not depend on the Arabic detector alone."""
    assert _needs_second_repair_attempt(after_blocking, latin_blocking) is expected


def test_latin_leakage_does_not_requeue_blocked_articles() -> None:
    """B4: the status is terminal, so the queue never spends a call on it again."""
    compiled = build_processing_query(10).compile(dialect=postgresql.dialect())

    assert "latin_leakage_blocked" not in compiled.params.values()
    assert "arabic_residue_blocked" not in compiled.params.values()


def test_repair_candidate_without_latin_is_accepted() -> None:
    accepted, reason = _repair_field_decision(
        "پاسخ رسمی دولت به گزارش خبرگزاری درباره رویداد منطقه‌ای ندmam بود.",
        "پاسخ رسمی دولت به گزارش خبرگزاری درباره رویداد منطقه‌ای نداد بود.",
        "",
        set(),
    )
    assert accepted is True
    assert reason == "accepted"


def test_off_mode_omits_latin_repair_hint_and_gate() -> None:
    current = "پاسخ رسمی دولت به گزارش خبرگزاری درباره رویداد منطقه‌ای ندmam بود."

    rejected, reason = _repair_field_decision(
        current, current, "", set(), latin_leakage_mode="block"
    )
    assert rejected is False
    assert reason == "still_latin_leakage"

    accepted, reason = _repair_field_decision(
        current, current, "", set(), latin_leakage_mode="off"
    )
    assert accepted is True
    assert reason == "accepted"

    analysis = NewsAnalysis.model_construct(
        is_relevant=True,
        categories=["POL"],
        event_title="Test",
        headline_fa="عنوان فارسی",
        summary_fa=current,
        countries=[],
        actors=[],
        location=None,
        importance=3,
        verification_status="unconfirmed",
        is_injection_attempt=False,
    )
    prompt = _build_language_repair_prompt(
        analysis, {"signals": {}}, "Title", "Body", latin_leakage_mode="off"
    )
    assert "mixed with Latin letters" not in prompt


def test_latin_repair_hint_applies_token_bounds() -> None:
    long_token = "ن" + "a" * 60
    tokens = " ".join([long_token] + [f"نx{index}" for index in range(10)])
    analysis = NewsAnalysis.model_construct(
        is_relevant=True,
        categories=["POL"],
        event_title="Test",
        headline_fa="عنوان فارسی",
        summary_fa=f"متن فارسی درباره رویداد {tokens}",
        countries=[],
        actors=[],
        location=None,
        importance=3,
        verification_status="unconfirmed",
        is_injection_attempt=False,
    )
    prompt = _build_language_repair_prompt(analysis, {"signals": {}}, "Title", "Body")
    hint_match = re.search(r"mixed with Latin letters \((.*?)\) that must", prompt)
    assert hint_match is not None
    hint = hint_match.group(1)

    assert "ن" + "a" * 39 in hint
    assert "a" * 40 not in hint
    assert "نx4" in hint
    assert "نx5" not in hint


def test_decide_final_status_latin_leakage() -> None:
    decision = decide_final_status(
        is_injection_attempt=False,
        editorial_exclusion=None,
        matched_topics=[object()],
        is_relevant=True,
        has_nexus=True,
        primary_actor=True,
        number_blocking=False,
        number_check_mode="log",
        residue_blocking=False,
        latin_leakage_blocking=True,
    )
    assert decision.status == FINAL_STATUS_LATIN_LEAKAGE
    assert decision.reason == DECISION_LATIN_LEAKAGE


def test_arabic_residue_wins_when_both_detectors_block() -> None:
    decision = decide_final_status(
        is_injection_attempt=False,
        editorial_exclusion=None,
        matched_topics=[object()],
        is_relevant=True,
        has_nexus=True,
        primary_actor=True,
        number_blocking=False,
        number_check_mode="log",
        residue_blocking=True,
        latin_leakage_blocking=True,
    )
    assert decision.status == FINAL_STATUS_BLOCKED
    assert decision.reason == DECISION_ARABIC_RESIDUE


@pytest.mark.asyncio
async def test_off_mode_does_not_detect_or_record(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "latin_leakage_mode", "off")
    provider = MockAIProvider(canned_response=_canned())

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]

    assert "latin_leakage" not in meta
    assert "latin_leakage_after" not in meta


@pytest.mark.asyncio
async def test_warn_mode_logs_without_blocking(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(settings, "latin_leakage_mode", "warn")
    provider = MockAIProvider(canned_response=_canned())

    with caplog.at_level(logging.WARNING, logger="app.ai.summarizer"):
        analysis = await analyze_article("Title", "Body", "Source", provider=provider)

    meta = analysis.prompt_meta["language_repair"]
    assert meta["latin_leakage"]["level"] == "warn"
    assert meta["latin_leakage"]["blocking"] is False
    assert meta["attempts"] == 0
    assert "Latin script leakage (WARN only, no publish effect)" in caplog.text


async def _run_pipeline(monkeypatch: pytest.MonkeyPatch, mode: str) -> tuple[Article, MagicMock]:
    monkeypatch.setattr(settings, "latin_leakage_mode", mode)
    article = Article(
        id=401,
        source_id=1,
        title="Diplomatic meeting in Riyadh",
        original_url="https://example.com/riyadh",
        canonical_url="https://example.com/riyadh",
        original_text="Foreign ministers met in Riyadh to discuss regional security.",
        status="collected",
    )

    session = AsyncMock()
    session.clock_value = datetime.now(UTC)
    session.add = MagicMock()
    articles = MagicMock()
    articles.all.return_value = [article]
    empty = MagicMock()
    empty.all.return_value = []
    empty.first.return_value = None
    session.scalars.side_effect = [articles, empty, empty]
    execute_mock = MagicMock()
    execute_mock.all.return_value = [(1, "Test Source")]
    session.execute.return_value = execute_mock

    provider = MockAIProvider(canned_response=_canned())
    count = await process_collected_articles(session, limit=10, provider=provider)

    assert count == 1
    assert session.commit.called
    return article, session


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["off", "log", "warn"])
async def test_pipeline_does_not_block_in_non_block_modes(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    article, _session = await _run_pipeline(monkeypatch, mode)

    assert article.status == "summarized"
    if mode == "off":
        assert "latin_leakage" not in (article.ai_payload or {})
    else:
        assert article.ai_payload["latin_leakage"]["blocking"] is False


@pytest.mark.asyncio
async def test_pipeline_blocks_persistent_latin_leakage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    article, session = await _run_pipeline(monkeypatch, "block")

    assert article.status == "latin_leakage_blocked"
    assert article.ai_payload["final_status"] == "latin_leakage_blocked"
    assert article.ai_payload["latin_leakage"]["blocking"] is True

    # Step 3: the park path gives the blocked article its own flagged event, so no
    # healthy article of another event can be dropped from the daily report with it.
    events = [
        call.args[0] for call in session.add.call_args_list if isinstance(call.args[0], Event)
    ]
    assert events, "the park path must create an event"
    assert all(event.status == "flagged" for event in events)
    assert all(event.title.startswith("[FLAGGED: LL]") for event in events)


@pytest.mark.parametrize(
    ("text", "blocking", "expected_mixed"),
    [
        ("موشک‌هایF-35 تحویل شد", False, []),
        ("فناوری‌هایAI در جنگ", False, []),
        ("منبعhttps://example.com/news", False, []),
        ("پهپاد MQ-9 و ناتو NATO", False, []),
        ("پاسخ ندmam", True, ["ندmam"]),
        ("جرusalem پست", True, ["جرusalem"]),
    ],
)
def test_block_mode_ignores_approved_latin_names_and_urls(
    text: str, blocking: bool, expected_mixed: list[str]
) -> None:
    """B2: a real name or URL next to a Persian word is recorded, never blocked."""
    result = detect_latin_leakage(text, "", mode="block")

    assert result["blocking"] is blocking
    assert result["signals"]["mixed_tokens"] == expected_mixed


def test_url_is_approved_only_when_the_prefix_has_no_latin() -> None:
    """B: a URL next to a Persian word is fine; corruption glued to a URL is not."""
    ok = detect_latin_leakage("منبعhttps://example.com/news", "", mode="block")
    assert ok["blocking"] is False
    assert ok["signals"]["approved_tokens"] == ["منبعhttps://example.com/news"]

    for corrupt in ("ندmamhttps://x.com", "ندmamwww.x.com"):
        result = detect_latin_leakage(corrupt, "", mode="block")
        assert result["blocking"] is True, corrupt
        assert result["signals"]["mixed_tokens"] == [corrupt]


def test_bare_domain_is_approved_only_after_a_real_persian_word() -> None:
    """P1: «منبعexample.com» is a citation; «ندmam.org» stays a corrupted token."""
    citation = detect_latin_leakage("منبعexample.com", "", mode="block")
    assert citation["blocking"] is False
    assert citation["signals"]["approved_tokens"] == ["منبعexample.com"]

    suspicious = detect_latin_leakage("ندmam.org", "", mode="block")
    assert suspicious["blocking"] is True
    assert suspicious["signals"]["mixed_tokens"] == ["ندmam.org"]


def test_bare_domain_with_corrupt_prefix_stays_blocked() -> None:
    result = detect_latin_leakage("ندmamexample.com", "", mode="block")

    assert result["blocking"] is True


@pytest.mark.parametrize(
    ("prefix", "blocking"),
    [
        ("ن", True),
        ("ند", True),
        ("ناب", True),
        ("منبع", False),
        ("منابع", False),
    ],
)
def test_bare_domain_threshold_is_exactly_four_persian_letters(
    prefix: str, blocking: bool
) -> None:
    """P1 boundary: 1-3 letters stay suspicious, 4 and 5 are a real citation."""
    result = detect_latin_leakage(f"{prefix}example.com", "", mode="block")

    assert result["blocking"] is blocking, prefix


def test_bare_domain_ignores_zwnj_when_counting_letters() -> None:
    """ZWNJ is not a letter: it neither counts nor breaks the approved prefix."""
    approved = detect_latin_leakage("موشک‌example.com", "", mode="block")
    assert approved["blocking"] is False

    blocked = detect_latin_leakage("بر‌example.com", "", mode="block")
    assert blocked["blocking"] is True


@pytest.mark.parametrize(
    "corrupt",
    [
        "منبعhttps://ندmam.com",
        "منبعhttps://exامple.com",
        "منبعwww.ندmam.com",
        "ندmamhttps://example.com",
        "https://ند-mam.com",
        "https://ند.mam.com",
        "https://ند_mam.com",
    ],
)
def test_url_with_a_mixed_script_host_is_blocked(corrupt: str) -> None:
    """P1: a clean prefix cannot approve a host that mixes Persian and Latin letters."""
    result = detect_latin_leakage(corrupt, "", mode="block")

    assert result["blocking"] is True, corrupt
    assert result["signals"]["mixed_tokens"] == [corrupt]


@pytest.mark.parametrize(
    "valid",
    [
        "منبعhttps://example.com",
        "منبعhttps://example.com/news?id=42&lang=fa#top",
        "منبعhttps://example.com/a?b=1",
        "منبعHTTPS://EXAMPLE.COM/A/B",
        "منبعhttps://example.ایران",
        "بر اساس گزارش https://example.com، دیروز",
    ],
)
def test_valid_urls_are_not_blocked_by_adjacent_persian_text(valid: str) -> None:
    """P1: the host rule must not turn ordinary Persian prose into a leak."""
    result = detect_latin_leakage(valid, "", mode="block")

    assert result["blocking"] is False, valid


def test_separator_inside_a_host_is_detected_without_letter_adjacency() -> None:
    """P1: `-`, `.` and `_` break letter adjacency, so the token needs the host rule."""
    for corrupt in ("https://ند-mam.com", "https://ند.mam.com", "https://ند_mam.com"):
        result = detect_latin_leakage(corrupt, "", mode="block")

        assert result["blocking"] is True, corrupt
        assert result["signals"]["mixed_tokens"] == [corrupt], corrupt


def test_separator_rule_keeps_single_script_hosts_valid() -> None:
    """The new collection rule must not touch a host whose labels are single-script."""
    for valid in (
        "https://example.com/a?b=1",
        "https://my-source.example.com/a_b?c=d",
        "https://example.ایران/a-b",
    ):
        result = detect_latin_leakage(valid, "", mode="block")

        assert result["blocking"] is False, valid


def test_real_news_urls_stay_valid() -> None:
    """False-positive guard: Persian in a path or a real IDN host is not corruption."""
    for valid in (
        "https://fa.wikipedia.org/wiki/ایران",
        "https://example.com/fa/خبر",
        "https://ایران.ir/خبر",
        "https://www.bbc.com/persian",
        "https://irna.ir/news/1234567",
    ):
        result = detect_latin_leakage(valid, "", mode="block")

        assert result["blocking"] is False, valid
        assert result["signals"]["mixed_tokens"] == [], valid


@pytest.mark.parametrize(
    ("host", "expected_blocked"),
    [
        ("https://ن.mam.com", True),
        ("https://ند.mam.com", True),
        ("https://ناب.mam.com", True),
        ("https://منبع.mam.com", False),
        ("https://منابع.mam.com", False),
        ("https://fa.ند.ir", True),
    ],
)
def test_host_label_length_threshold(host: str, expected_blocked: bool) -> None:
    """A short Persian label is corrupt; four letters or more is a real name."""
    result = detect_latin_leakage(host, "", mode="block")

    assert result["blocking"] is expected_blocked, host
    if expected_blocked:
        assert result["signals"]["mixed_tokens"] == [host], host
    else:
        assert result["signals"]["mixed_tokens"] == [], host


def test_genuine_leakage_next_to_a_valid_url_is_still_blocked() -> None:
    """The URL exemption must not hide a real mixed token elsewhere in the text."""
    result = detect_latin_leakage(
        "منبعhttps://example.com پاسخ ندmam", "", mode="block"
    )

    assert result["blocking"] is True
    assert result["signals"]["mixed_tokens"] == ["ندmam"]
    assert result["signals"]["approved_tokens"] == ["منبعhttps://example.com"]


def test_trailing_http_word_alone_is_not_a_url() -> None:
    """A bare «http» fragment is not a URL, so it stays a mixed token."""
    result = detect_latin_leakage("پاسخ ندhttp", "", mode="block")

    assert result["blocking"] is True
    assert result["signals"]["mixed_tokens"] == ["ندhttp"]


@pytest.mark.parametrize(
    ("text", "mode", "level", "blocking", "score"),
    [
        ("فناوری‌هایAI", "block", "log", False, 1),
        ("فناوری‌هایAI", "log", "log", False, 1),
        ("پاسخ ندmam", "block", "block", True, 3),
        ("پاسخ ندmam", "log", "log", False, 3),
        ("پاسخ ندmam", "warn", "warn", False, 3),
        ("پاسخ نداده", "block", "none", False, 0),
    ],
)
def test_detector_metadata_is_self_consistent(
    text: str, mode: str, level: str, blocking: bool, score: int
) -> None:
    """C: level, blocking and score describe one action and never contradict."""
    result = detect_latin_leakage(text, "", mode=mode)

    assert result["level"] == level
    assert result["blocking"] is blocking
    assert result["score"] == score
    assert (result["level"] == "block") is result["blocking"]


@pytest.mark.asyncio
async def test_block_mode_records_both_final_blocking_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """E: `final_blocking` keeps its Arabic-only meaning; Latin gets its own key."""
    monkeypatch.setattr(settings, "latin_leakage_mode", "block")
    monkeypatch.setattr(settings, "arabic_residue_mode", "log")
    provider = MockAIProvider(canned_response=_canned())

    analysis = await analyze_article("Title", "Body", "Source", provider=provider)
    meta = analysis.prompt_meta["language_repair"]

    assert meta["final_blocking"] is False  # no Arabic residue in this draft
    assert meta["final_blocking_latin"] is True


def test_approved_latin_token_is_still_recorded() -> None:
    """B2: the exempt token stays visible in the record, so the case can be audited."""
    result = detect_latin_leakage("فناوری‌هایAI در جنگ", "", mode="log")

    assert result["detected"] is True
    assert result["signals"]["approved_tokens"] == ["فناوریهایAI"]
    assert result["signals"]["mixed_tokens"] == []
    assert result["blocking"] is False
