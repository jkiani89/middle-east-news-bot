"""Unit tests for Telegram publishing utilities and security guardrails."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.config import settings
from app.publication_operations import STATUS_PUBLISHED, STATUS_UNKNOWN
from app.telegram.publisher import (
    MockPublishRefusedError,
    esc,
    publish_report,
    split_text,
)
from tests.publication_ledger_fake import FakePublicationLedger


def test_esc_sanitizes_html_characters():
    assert esc("Tehran & Baghdad <update>") == "Tehran &amp; Baghdad &lt;update&gt;"
    assert esc("Normal text without special characters") == "Normal text without special characters"


def test_split_text_single_chunk():
    text = "Line 1\nLine 2\nLine 3"
    chunks = split_text(text, limit=100)
    assert len(chunks) == 1
    assert chunks[0] == text


def test_split_text_multiple_chunks():
    lines = [f"News update item number {i}" for i in range(50)]
    text = "\n".join(lines)
    chunks = split_text(text, limit=150)
    assert len(chunks) > 1
    assert "".join(chunks).replace("\n", "") == text.replace("\n", "")


def test_split_text_preserves_html_tags_iss_008():
    """Verify that splitting a long text with HTML tags balances open/close tags in every chunk."""
    text = "<b>" + "x" * 5000 + "</b> <a href='https://news.un.org'>link</a>"
    chunks = split_text(text, limit=4000)
    assert len(chunks) >= 2
    for chunk in chunks:
        assert len(chunk) <= 4000
        assert chunk.count("<b>") == chunk.count("</b>")
        assert chunk.count("<a ") == chunk.count("</a>")


def test_split_text_nested_tags():
    """Verify nested tags balance correctly across chunks."""
    text = "<b>Header <i>italic section " + "word " * 2000 + "end italic</i> end bold</b>"
    chunks = split_text(text, limit=3000)
    assert len(chunks) >= 2
    for chunk in chunks:
        assert len(chunk) <= 3000
        assert chunk.count("<b>") == chunk.count("</b>")
        assert chunk.count("<i>") == chunk.count("</i>")


def test_old_split_text_would_have_failed():
    """Counterfactual proof test for ISS-008:
    Demonstrates that naive string splitting across chunks produces unbalanced HTML tags
    (which causes Telegram 400 Bad Request: can't parse entities: Tag 'b' is not closed),
    whereas the stack-based split_text safely closes tags in chunk 1 and reopens them in chunk 2.
    """
    long_section = "<b>" + "Word " * 600 + "</b>"

    # 1. Simulate naive line/character slicing across chunk boundary
    naive_chunk_1 = long_section[:2000]
    naive_chunk_2 = long_section[2000:]

    # In naive chunking, chunk 1 has <b> without </b>, chunk 2 has </b> without <b>
    assert naive_chunk_1.count("<b>") == 1
    assert naive_chunk_1.count("</b>") == 0  # FAILS: Tag 'b' is not closed!
    assert naive_chunk_2.count("<b>") == 0
    assert naive_chunk_2.count("</b>") == 1  # FAILS: Unmatched closing tag 'b'!

    # 2. In contrast, stack-aware split_text balances every chunk
    safe_chunks = split_text(long_section, limit=2000)
    assert len(safe_chunks) >= 2
    for chunk in safe_chunks:
        assert chunk.count("<b>") == chunk.count("</b>")
        assert chunk.count("<b>") > 0


# ==============================================================================
# Security Policy: Fail-Closed content_quality checks in non-test environments
# ==============================================================================

@pytest.mark.asyncio
async def test_publish_report_refuses_mock_in_development():
    """Fail-closed: content_quality='mock' in development must raise MockPublishRefusedError."""
    with patch.object(settings, "app_env", "development"):
        with pytest.raises(MockPublishRefusedError, match="content_quality is 'mock'"):
            await publish_report(
                report_date="2026-11-10",
                items=[{"headline": "Mock", "summary": "Mock"}],
                content_quality="mock",
            )


@pytest.mark.asyncio
async def test_publish_report_refuses_mixed_in_development():
    """Fail-closed: content_quality='mixed' in development must raise MockPublishRefusedError."""
    with patch.object(settings, "app_env", "development"):
        with pytest.raises(MockPublishRefusedError, match="content_quality is 'mixed'"):
            await publish_report(
                report_date="2026-11-10",
                items=[{"headline": "Mixed", "summary": "Mixed"}],
                content_quality="mixed",
            )


@pytest.mark.asyncio
async def test_publish_report_refuses_null_or_none_in_development():
    """Fail-closed: content_quality=None in development must raise MockPublishRefusedError."""
    with patch.object(settings, "app_env", "development"):
        with pytest.raises(MockPublishRefusedError, match="content_quality is 'None'"):
            await publish_report(
                report_date="2026-11-10",
                items=[{"headline": "Unknown", "summary": "Unknown"}],
                content_quality=None,
            )


@pytest.mark.asyncio
async def test_publish_report_allows_mock_in_test_environment():
    """In test environment (app_env='test'), mock reports are allowed for integration tests."""
    mock_bot = AsyncMock()
    mock_msg = MagicMock()
    mock_msg.message_id = 999
    mock_bot.send_message.return_value = mock_msg
    mock_bot.session.close = AsyncMock()

    with patch.object(settings, "app_env", "test"):
        with patch("app.telegram.publisher.Bot", return_value=mock_bot):
            sent = await publish_report(
                report_date="2026-11-10",
                items=[{"headline": "Test Item", "summary": "Test Summary", "source": "Test", "url": "http://x"}],
                content_quality="mock",
                ledger=FakePublicationLedger(),
            )
            assert len(sent) > 0
            assert mock_bot.send_message.called


@pytest.mark.asyncio
async def test_publish_report_allows_real_in_development():
    """In development environment, content_quality='real' proceeds without refusal."""
    mock_bot = AsyncMock()
    mock_msg = MagicMock()
    mock_msg.message_id = 1001
    mock_bot.send_message.return_value = mock_msg
    mock_bot.session.close = AsyncMock()

    with patch.object(settings, "app_env", "development"):
        with patch("app.telegram.publisher.Bot", return_value=mock_bot):
            sent = await publish_report(
                report_date="2026-11-10",
                items=[{"headline": "Real Headline", "summary": "Real Summary", "source": "Reuters", "url": "http://r"}],
                content_quality="real",
                ledger=FakePublicationLedger(),
            )
            assert len(sent) > 0
            assert mock_bot.send_message.called


# ==============================================================================
# Phase 7 Comprehensive Integration Tests
# ==============================================================================

@pytest.mark.asyncio
async def test_publish_report_dual_destination_real_4_calls():
    """Test real report sends 3 chunks to channel + 1 summary to admin (4 calls total)."""
    # Create exactly 3 chunks
    report_text = "\n".join([f"<b>Item {i}</b>: " + "analysis content " * 15 for i in range(36)])
    assert len(split_text(report_text, limit=3900)) == 3

    mock_bot = AsyncMock()
    msg_ids = [101, 102, 103, 104]
    mock_messages = [MagicMock(message_id=mid) for mid in msg_ids]
    mock_bot.send_message.side_effect = mock_messages
    mock_bot.session.close = AsyncMock()

    sent = await publish_report(
        report_date="2026-11-10",
        content_quality="real",
        report_text=report_text,
        bot=mock_bot,
        channel_id="@middle_east_channel",
        admin_chat_id="987654321",
        ledger=FakePublicationLedger(),
    )

    assert mock_bot.send_message.call_count == 4
    assert len(sent) == 4

    # Verify first 3 calls went to channel
    for i in range(3):
        call_kwargs = mock_bot.send_message.call_args_list[i].kwargs
        assert call_kwargs["chat_id"] == "@middle_east_channel"
        assert sent[i]["type"] == "channel"
        assert sent[i]["message_id"] == msg_ids[i]

    # Verify 4th call went to admin with channel IDs
    admin_call = mock_bot.send_message.call_args_list[3].kwargs
    assert admin_call["chat_id"] == "987654321"
    assert "گزارش وضعیت انتشار در کانال تلگرام" in admin_call["text"]
    assert "[101, 102, 103]" in admin_call["text"]
    assert sent[3]["type"] == "admin"
    assert sent[3]["message_id"] == 104


@pytest.mark.asyncio
async def test_publish_report_flood_wait_is_not_retried_and_records_unknown():
    """FloodWait is ambiguous for the Ledger: no retry, chunk 1 stays published, chunk 2 unknown."""
    from aiogram.exceptions import TelegramRetryAfter

    report_text = "\n".join([f"<b>Item {i}</b>: " + "analysis content " * 15 for i in range(36)])
    assert len(split_text(report_text, limit=3900)) == 3

    ledger = FakePublicationLedger()
    mock_bot = AsyncMock()
    retry_exc = TelegramRetryAfter(method=MagicMock(), message="Flood wait", retry_after=0.001)
    mock_bot.send_message.side_effect = [MagicMock(message_id=101), retry_exc]
    mock_bot.session.close = AsyncMock()

    with pytest.raises(TelegramRetryAfter):
        await publish_report(
            report_date="2026-11-10",
            content_quality="real",
            report_text=report_text,
            bot=mock_bot,
            channel_id="@channel",
            admin_chat_id="12345",
            base_backoff=0.001,
            ledger=ledger,
        )

    assert mock_bot.send_message.call_count == 2
    statuses = sorted(op.status for op in ledger.operations.values())
    assert statuses == [STATUS_PUBLISHED, STATUS_UNKNOWN]


@pytest.mark.asyncio
async def test_publish_report_network_error_is_not_retried():
    """TelegramNetworkError leaves the current operation unknown and stops the run."""
    from aiogram.exceptions import TelegramNetworkError

    ledger = FakePublicationLedger()
    mock_bot = AsyncMock()
    net_exc = TelegramNetworkError(method=MagicMock(), message="Connection reset by peer")
    mock_bot.send_message.side_effect = net_exc
    mock_bot.session.close = AsyncMock()

    with pytest.raises(TelegramNetworkError):
        await publish_report(
            report_date="2026-11-10",
            content_quality="real",
            report_text="<b>Single short report</b>",
            bot=mock_bot,
            channel_id="@channel",
            admin_chat_id="12345",
            base_backoff=0.001,
            ledger=ledger,
        )

    assert mock_bot.send_message.call_count == 1
    assert [op.status for op in ledger.operations.values()] == [STATUS_UNKNOWN]


@pytest.mark.asyncio
async def test_publish_report_ambiguous_failure_does_not_mark_daily_report_failed():
    """Partial delivery keeps chunk 1 published, chunk 2 unknown, and leaves DailyReport unchanged."""
    from aiogram.exceptions import TelegramNetworkError

    chunk_block = "<b>Headline</b>\n" + ("Content text " * 120) + "\n\n"
    report_text = chunk_block * 2

    mock_db_report = MagicMock()
    mock_db_report.telegram_message_ids = []
    mock_db_report.status = "generated"

    mock_session = AsyncMock()
    mock_session.scalar.return_value = mock_db_report
    ledger = FakePublicationLedger()
    mock_bot = AsyncMock()
    net_exc = TelegramNetworkError(method=MagicMock(), message="Server Down")
    mock_bot.send_message.side_effect = [MagicMock(message_id=101), net_exc]
    mock_bot.session.close = AsyncMock()

    with pytest.raises(TelegramNetworkError):
        await publish_report(
            report_date="2026-11-10",
            content_quality="real",
            report_text=report_text,
            bot=mock_bot,
            session=mock_session,
            channel_id="@channel",
            admin_chat_id="12345",
            base_backoff=0.001,
            ledger=ledger,
        )

    assert mock_bot.send_message.call_count == 2
    assert mock_db_report.status == "generated"
    assert mock_db_report.telegram_message_ids == []
    assert not mock_session.commit.called
    statuses = sorted(op.status for op in ledger.operations.values())
    assert statuses == [STATUS_PUBLISHED, STATUS_UNKNOWN]


@pytest.mark.asyncio
async def test_publish_report_dry_run_mode():
    """Test dry_run=True produces simulated delivery without network calls."""
    mock_bot = AsyncMock()

    sent = await publish_report(
        report_date="2026-11-10",
        content_quality="mock",
        report_text="<b>Sample dry run text</b>",
        bot=mock_bot,
        dry_run=True,
        channel_id="@test_channel",
        admin_chat_id="987654",
    )

    assert len(sent) == 2
    assert sent[0]["type"] == "channel"
    assert sent[1]["type"] == "admin"
    assert not mock_bot.send_message.called


@pytest.mark.asyncio
async def test_resilient_send_permanent_api_error_fails_immediately():
    """Test TelegramAPIError (e.g. 400 Bad Request) fails without retrying."""
    from aiogram.exceptions import TelegramAPIError

    from app.telegram.publisher import send_telegram_message_resilient

    mock_bot = AsyncMock()
    api_exc = TelegramAPIError(method=MagicMock(), message="Bad Request: chat not found")
    mock_bot.send_message.side_effect = api_exc

    with pytest.raises(TelegramAPIError, match="chat not found"):
        await send_telegram_message_resilient(
            bot=mock_bot,
            chat_id="@invalid_chat",
            text="hello",
            max_retries=3,
        )

    assert mock_bot.send_message.call_count == 1


# ==============================================================================
# Idempotency & Partial Resume Tests
# ==============================================================================

@pytest.mark.asyncio
async def test_publish_after_unknown_does_not_resend_published_chunk():
    """A retry after an ambiguous chunk is blocked before chunk 1 can be resent."""
    from aiogram.exceptions import TelegramNetworkError

    from app.publication_operations import ScopeBlockedError

    report_text = "\n".join([f"<b>Item {i}</b>: " + "analysis content " * 15 for i in range(36)])
    assert len(split_text(report_text, limit=3900)) == 3
    ledger = FakePublicationLedger()

    first_bot = AsyncMock()
    net_exc = TelegramNetworkError(method=MagicMock(), message="Connection reset")
    first_bot.send_message.side_effect = [MagicMock(message_id=101), net_exc]
    first_bot.session.close = AsyncMock()
    with pytest.raises(TelegramNetworkError):
        await publish_report(
            report_date="2026-11-10",
            content_quality="real",
            report_text=report_text,
            bot=first_bot,
            channel_id="@channel",
            admin_chat_id="12345",
            ledger=ledger,
        )
    assert first_bot.send_message.call_count == 2

    second_bot = AsyncMock()
    second_bot.session.close = AsyncMock()
    with pytest.raises(ScopeBlockedError):
        await publish_report(
            report_date="2026-11-10",
            content_quality="real",
            report_text=report_text,
            bot=second_bot,
            channel_id="@channel",
            admin_chat_id="12345",
            attempt=2,
            ledger=ledger,
        )
    second_bot.send_message.assert_not_called()
    published = [
        op for op in ledger.operations.values() if op.status == STATUS_PUBLISHED
    ]
    assert len(published) == 1
    assert published[0].result_ref == '{"chat_id": "@channel", "message_id": 101}'


@pytest.mark.asyncio
async def test_publish_all_operations_published_skips_all_sends():
    """When the Ledger already proves every operation published, no API call is made."""
    report_text = "\n".join([f"<b>Item {i}</b>: " + "analysis content " * 15 for i in range(36)])
    assert len(split_text(report_text, limit=3900)) == 3
    ledger = FakePublicationLedger()

    first_bot = AsyncMock()
    first_bot.send_message.side_effect = [
        MagicMock(message_id=101),
        MagicMock(message_id=102),
        MagicMock(message_id=103),
        MagicMock(message_id=104),
    ]
    first_bot.session.close = AsyncMock()
    first_sent = await publish_report(
        report_date="2026-11-10",
        content_quality="real",
        report_text=report_text,
        bot=first_bot,
        channel_id="@channel",
        admin_chat_id="12345",
        ledger=ledger,
    )
    assert first_bot.send_message.call_count == 4

    second_bot = AsyncMock()
    second_bot.session.close = AsyncMock()
    second_sent = await publish_report(
        report_date="2026-11-10",
        content_quality="real",
        report_text=report_text,
        bot=second_bot,
        channel_id="@channel",
        admin_chat_id="12345",
        attempt=2,
        ledger=ledger,
    )

    second_bot.send_message.assert_not_called()
    assert [entry["message_id"] for entry in second_sent] == [101, 102, 103, 104]
    assert [entry["message_id"] for entry in first_sent] == [101, 102, 103, 104]


@pytest.mark.asyncio
async def test_cli_production_guardrail():
    """Verify CLI in production rejects real publish unless --confirm is specified."""
    from app.telegram.publisher import _run_cli_dry_run

    with patch.object(settings, "app_env", "production"):
        with patch("sys.argv", ["publisher.py", "--date", "2026-11-10"]):
            # Missing --confirm and --dry-run -> should exit without publishing
            with patch("app.telegram.publisher.publish_report") as mock_pub:
                await _run_cli_dry_run()
                assert not mock_pub.called


# ==============================================================================
# Additional Coverage Boosters (Target >= 90%)
# ==============================================================================

def test_split_text_edge_cases():
    """Verify split_text with empty text and unbroken long strings."""
    assert split_text("") == []
    long_unbroken = "a" * 5000
    chunks = split_text(long_unbroken, limit=3900)
    assert len(chunks) == 2
    assert len(chunks[0]) <= 3900
    assert len(chunks[1]) <= 3900


@pytest.mark.asyncio
async def test_publish_report_flood_wait_is_single_attempt():
    """Verify TelegramRetryAfter is not retried and the operation stays ambiguous."""
    from aiogram.exceptions import TelegramRetryAfter

    ledger = FakePublicationLedger()
    mock_bot = AsyncMock()
    retry_exc = TelegramRetryAfter(method=MagicMock(), message="Flood", retry_after=0.001)
    mock_bot.send_message.side_effect = retry_exc

    with pytest.raises(TelegramRetryAfter):
        await publish_report(
            report_date="2026-11-10",
            content_quality="real",
            report_text="Sample text",
            bot=mock_bot,
            channel_id="@channel",
            base_backoff=0.001,
            ledger=ledger,
        )

    assert mock_bot.send_message.call_count == 1
    assert [op.status for op in ledger.operations.values()] == [STATUS_UNKNOWN]


@pytest.mark.asyncio
async def test_publish_report_successful_db_status_update():
    """Verify successful publish updates DailyReport status='published' and records published_at."""
    mock_db_report = MagicMock()
    mock_db_report.status = "generated"
    mock_db_report.telegram_message_ids = []
    mock_db_report.published_at = None

    mock_session = AsyncMock()
    mock_session.scalar.return_value = mock_db_report

    mock_bot = AsyncMock()
    mock_bot.send_message.return_value = MagicMock(message_id=555)

    await publish_report(
        report_date="2026-11-10",
        content_quality="real",
        report_text="<b>Report text</b>",
        bot=mock_bot,
        session=mock_session,
        channel_id="@channel",
        admin_chat_id="123",
        ledger=FakePublicationLedger(),
    )

    assert mock_db_report.status == "published"
    assert mock_db_report.published_at is not None
    assert mock_db_report.telegram_message_ids == [555, 555]
    assert mock_session.commit.called


@pytest.mark.asyncio
async def test_publish_report_empty_report_text():
    """Verify publish_report with no items and no DB record generates placeholder."""
    mock_bot = AsyncMock()
    mock_bot.send_message.return_value = MagicMock(message_id=777)

    with patch("app.telegram.publisher.SessionLocal", side_effect=Exception("DB offline")):
        sent = await publish_report(
            report_date="2026-11-10",
            content_quality="real",
            items=None,
            report_text=None,
            bot=mock_bot,
            channel_id="@channel",
            ledger=FakePublicationLedger(),
        )
        assert len(sent) > 0
        channel_text = mock_bot.send_message.call_args_list[0].kwargs["text"]
        assert "سه‌شنبه ۱۹ آبان ۱۴۰۵" in channel_text
        assert "2026-11-10" not in channel_text
        assert "جمادی" not in channel_text


@pytest.mark.asyncio
async def test_cli_dry_run_execution():
    """Verify _run_cli_dry_run CLI command execution."""
    from app.telegram.publisher import _run_cli_dry_run

    mock_report = MagicMock()
    mock_report.id = 1
    mock_report.status = "generated"
    mock_report.content = {"content_quality": "mock", "formatted_text": "<b>Bulletin</b>"}

    mock_session = AsyncMock()
    mock_session.scalar.return_value = mock_report

    mock_ctx = AsyncMock()
    mock_ctx.__aenter__.return_value = mock_session
    mock_ctx.__aexit__.return_value = None

    with patch("app.telegram.publisher.SessionLocal", return_value=mock_ctx):
        with patch("sys.argv", ["publisher.py", "--dry-run", "--date", "2026-11-10"]):
            await _run_cli_dry_run()

    # Also test CLI when no report found
    mock_session.scalar.return_value = None
    with patch("app.telegram.publisher.SessionLocal", return_value=mock_ctx):
        with patch("sys.argv", ["publisher.py", "--dry-run", "--date", "2026-11-10"]):
            await _run_cli_dry_run()
