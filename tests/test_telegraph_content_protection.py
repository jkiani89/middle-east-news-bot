"""Content protection for a Telegraph repair of an already delivered slot.

With ``protect_published_content=True`` every expected page is compared with the content
hash stored with it before the first write. One difference, or one online page without a
stored hash, stops the whole run with status ``content_mismatch`` and no create/edit call.
"""

from __future__ import annotations

import json
from datetime import date

import pytest

from app.reports.telegraph_client import TelegraphError, TelegraphPage
from app.reports.telegraph_report import (
    TELEGRAPH_COMPLETED,
    TELEGRAPH_CONTENT_MISMATCH,
    TELEGRAPH_PARTIAL,
    _new_row,
    publish_telegraph_report,
)

REPORT_DATE = date(2026, 12, 28)
SLOT_HOUR = 20


def _item(
    event_id: int,
    headline: str,
    *,
    topic_key: str,
    summary: str = "خلاصه تولیدشده برای این رویداد.",
) -> dict:
    return {
        "event_id": event_id,
        "topic_key": topic_key,
        "topic_fa": "ایران و آمریکا" if topic_key == "ir" else "سایر تحولات",
        "headline_fa": headline,
        "summary_fa": summary,
        "primary_source": "IRNA",
        "primary_url": f"https://irna.ir/news/{event_id}",
        "first_seen_at": "2026-12-28T17:10:00+00:00",
        "verification_status": "unconfirmed",
        "verification_status_fa": "❓ تأییدنشده (تک‌منبعی)",
        "additional_sources": [],
    }


class _Session:
    def __init__(self, row):
        self.row = row
        self.commits = 0

    async def scalar(self, _stmt):
        return self.row

    def add(self, obj):
        self.row = obj

    async def commit(self):
        self.commits += 1


class _Client:
    """Records every write attempt; never touches the network."""

    def __init__(self, fail_titles: set[str] | None = None):
        self.created: list[tuple[str, str]] = []
        self.edited: list[tuple[str, str]] = []
        self.fail_titles = fail_titles or set()
        self.create_calls = 0
        self.edit_calls = 0
        self.contents: dict[str, list[dict]] = {}
        self.unreadable: set[str] = set()

    async def ensure_token(self) -> str:
        return "token"

    async def list_pages(self, offset: int = 0, limit: int = 200):
        return []

    async def list_pages_until_end(self):
        return [], True

    async def get_page(self, path: str, return_content: bool = False):
        if path in self.unreadable or path not in self.contents:
            raise TelegraphError(f"page {path} not found")
        return {"path": path, "content": json.dumps(self.contents[path], ensure_ascii=False)}

    async def create_page(self, title, content, author_name=None, author_url=None):
        self.create_calls += 1
        if title in self.fail_titles:
            raise TelegraphError(f"create failed for {title}")
        path = f"c{len(self.created) + 1}"
        self.created.append((path, title))
        self.contents[path] = content
        return TelegraphPage(path=path, url=f"https://telegra.ph/{path}", title=title)

    async def edit_page(self, path, title, content, author_name=None, author_url=None):
        self.edit_calls += 1
        if title in self.fail_titles:
            raise TelegraphError(f"edit failed for {title}")
        self.edited.append((path, title))
        self.contents[path] = content
        return TelegraphPage(path=path, url=f"https://telegra.ph/{path}", title=title)


async def _publish(session, client, items, *, protect: bool = False, dry_run: bool = False):
    return await publish_telegraph_report(
        session,
        report_date=REPORT_DATE,
        slot_hour=SLOT_HOUR,
        client=client,
        items=items,
        metadata={"content_quality": "real"},
        protect_published_content=protect,
        dry_run=dry_run,
        persist=not dry_run,
    )


async def _stored_partial_slot(items, *, fail_second_topic: bool = False):
    """First run leaves the slot partial with every page that did get written."""
    session = _Session(_new_row(REPORT_DATE, SLOT_HOUR))
    first = _Client()
    result = await _publish(session, first, items)
    if not fail_second_topic:
        assert result["status"] == TELEGRAPH_COMPLETED
        session.row.status = TELEGRAPH_PARTIAL
    else:
        assert result["status"] == TELEGRAPH_PARTIAL
    assert session.row.index_path
    # The fake account still holds the pages it published, like the real one does.
    session.published_contents = dict(first.contents)
    return session


def _repair_client(session) -> _Client:
    client = _Client()
    client.contents.update(getattr(session, "published_contents", {}))
    return client


@pytest.mark.asyncio
async def test_equal_hashes_let_the_repair_proceed():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    stored_hash = session.row.topic_pages["ir"]["parts"][0]["content_hash"]
    assert stored_hash.startswith("sha1:")

    client = _repair_client(session)
    result = await _publish(session, client, items, protect=True)

    assert result["status"] == TELEGRAPH_COMPLETED
    assert client.create_calls == 0
    assert client.edit_calls >= 1  # the index page is rewritten


@pytest.mark.asyncio
async def test_one_different_hash_blocks_every_write():
    items = [_item(1, "خبر نخست", topic_key="ir", summary="خلاصه قدیمی")]
    session = await _stored_partial_slot(items)
    changed = [_item(1, "خبر نخست", topic_key="ir", summary="خلاصه تازه‌تر که منتشر نشده")]

    client = _repair_client(session)
    result = await _publish(session, client, changed, protect=True)

    assert result["status"] == TELEGRAPH_CONTENT_MISMATCH
    assert client.create_calls == 0
    assert client.edit_calls == 0
    assert client.created == [] and client.edited == []
    assert session.row.status == TELEGRAPH_CONTENT_MISMATCH
    assert any(f["topic"] == "ir" and "differs" in f["reason"] for f in result["failures"])


@pytest.mark.asyncio
async def test_a_page_without_a_stored_hash_stops_the_repair():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    part = session.row.topic_pages["ir"]["parts"][0]
    part.pop("content_hash", None)

    client = _repair_client(session)
    result = await _publish(session, client, items, protect=True)

    assert result["status"] == TELEGRAPH_CONTENT_MISMATCH
    assert client.create_calls == 0
    assert client.edit_calls == 0
    assert any("content hash" in f["reason"] for f in result["failures"])
    assert "manual review" in result["failures"][0]["reason"]


@pytest.mark.asyncio
async def test_a_new_topic_without_a_page_is_created_normally():
    first_items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(first_items)
    yemen_title = session.row.topic_pages["ir"].get("name_fa")

    more = first_items + [_item(2, "خبر دوم", topic_key="ye")]
    client = _repair_client(session)
    result = await _publish(session, client, more, protect=True)

    assert result["status"] == TELEGRAPH_COMPLETED
    assert len(client.created) == 1
    assert client.created[0][1] != yemen_title
    assert set(session.row.topic_pages) == {"ir", "ye"}
    assert session.row.topic_pages["ye"]["parts"][0]["content_hash"].startswith("sha1:")


@pytest.mark.asyncio
async def test_a_conflict_in_the_last_topic_is_found_before_the_first_write():
    items = [
        _item(1, "خبر نخست", topic_key="ir"),
        _item(2, "خبر دوم", topic_key="ye"),
    ]
    session = await _stored_partial_slot(items)
    changed = [
        _item(1, "خبر نخست", topic_key="ir"),
        _item(2, "خبر دوم", topic_key="ye", summary="متن دوم عوض شده"),
    ]

    client = _repair_client(session)
    result = await _publish(session, client, changed, protect=True)

    assert result["status"] == TELEGRAPH_CONTENT_MISMATCH
    assert client.create_calls == 0
    assert client.edit_calls == 0
    topics = {f["topic"] for f in result["failures"]}
    assert topics == {"ye"}
    assert [f["topic"] for f in result["failures"]] == ["ye"]


@pytest.mark.asyncio
async def test_a_lost_page_still_conflicting_topic_blocks_the_repair_of_the_missing_one():
    """One broken page stops the repair of the others too: nothing is written at all."""
    first_items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(first_items)
    session.row.topic_pages["ir"]["parts"][0]["content_hash"] = "sha1:not-the-stored-content"

    more = first_items + [_item(2, "خبر دوم", topic_key="ye")]
    client = _repair_client(session)
    result = await _publish(session, client, more, protect=True)

    assert result["status"] == TELEGRAPH_CONTENT_MISMATCH
    assert client.create_calls == 0
    assert client.edit_calls == 0


@pytest.mark.asyncio
async def test_a_normal_publish_without_the_flag_keeps_editing_in_place():
    """Same-day retries (flag off) still edit their own page; only a repair is protected."""
    items = [_item(1, "خبر نخست", topic_key="ir", summary="خلاصه اول")]
    session = await _stored_partial_slot(items)
    more = items + [_item(2, "خبر تازه", topic_key="ir")]

    client = _Client()
    result = await _publish(session, client, more, protect=False)

    assert result["status"] == TELEGRAPH_COMPLETED
    assert client.create_calls == 0
    assert client.edit_calls >= 1


@pytest.mark.asyncio
async def test_a_completed_record_with_a_changed_body_reports_the_topic_name():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    changed = [_item(1, "تیتر دیگر", topic_key="ir")]

    result = await _publish(session, _repair_client(session), changed, protect=True)

    conflict = result["failures"][0]
    assert conflict["topic"] == "ir"
    assert conflict["topic_name"]
    assert conflict["part"] == 1
    assert "summary_fa" not in str(conflict) and "primary_url" not in str(conflict)


@pytest.mark.asyncio
async def test_a_live_page_edited_outside_the_system_blocks_the_repair():
    """The live body is compared, so an outside edit is caught even with equal hashes."""
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    part = session.row.topic_pages["ir"]["parts"][0]

    client = _repair_client(session)
    client.contents[part["path"]].append(
        {"tag": "p", "children": ["متن تحریرشده بیرون از سامانه"]}
    )
    result = await _publish(session, client, items, protect=True)

    assert result["status"] == TELEGRAPH_CONTENT_MISMATCH
    assert client.create_calls == 0
    assert client.edit_calls == 0
    assert any("live Telegraph page differs" in f["reason"] for f in result["failures"])


@pytest.mark.asyncio
async def test_an_unreadable_live_page_stops_the_repair():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    part = session.row.topic_pages["ir"]["parts"][0]

    client = _repair_client(session)
    client.unreadable.add(part["path"])
    result = await _publish(session, client, items, protect=True)

    assert result["status"] == TELEGRAPH_CONTENT_MISMATCH
    assert client.create_calls == 0
    assert client.edit_calls == 0
    assert any("could not be read" in f["reason"] for f in result["failures"])


@pytest.mark.asyncio
async def test_a_live_difference_in_the_last_topic_writes_nothing_anywhere():
    items = [
        _item(1, "خبر نخست", topic_key="ir"),
        _item(2, "خبر دوم", topic_key="ye"),
    ]
    session = await _stored_partial_slot(items)
    yemen_path = session.row.topic_pages["ye"]["parts"][0]["path"]

    client = _repair_client(session)
    client.contents[yemen_path].append({"tag": "p", "children": ["افزوده دستی"]})
    result = await _publish(session, client, items, protect=True)

    assert result["status"] == TELEGRAPH_CONTENT_MISMATCH
    assert client.create_calls == 0
    assert client.edit_calls == 0
    assert {f["topic"] for f in result["failures"]} == {"ye"}


# --- dry run must inspect the real stored row ----------------------------------------


@pytest.mark.asyncio
async def test_a_dry_run_reads_the_stored_row_and_keeps_its_pages():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    stored_hash = session.row.topic_pages["ir"]["parts"][0]["content_hash"]
    commits_before = session.commits

    client = _repair_client(session)
    result = await _publish(session, client, items, protect=True, dry_run=True)

    assert result["status"] == TELEGRAPH_COMPLETED
    # The stored pages, paths and hashes were read, not replaced by an empty row.
    assert result["pages"]["ir"]["parts"][0]["content_hash"] == stored_hash
    assert result["pages"]["ir"]["parts"][0]["path"]
    assert client.create_calls == 0
    assert client.edit_calls == 0
    assert session.commits == commits_before


@pytest.mark.asyncio
async def test_a_dry_run_detects_a_live_difference_and_writes_nothing():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    path = session.row.topic_pages["ir"]["parts"][0]["path"]
    commits_before = session.commits

    client = _repair_client(session)
    client.contents[path].append({"tag": "p", "children": ["تغییر بیرونی"]})
    result = await _publish(session, client, items, protect=True, dry_run=True)

    assert result["status"] == TELEGRAPH_CONTENT_MISMATCH
    assert client.create_calls == 0
    assert client.edit_calls == 0
    assert session.commits == commits_before


@pytest.mark.asyncio
async def test_a_dry_run_without_stored_pages_is_not_a_success():
    """An empty or synthetic record is not a healthy historical slot."""
    session = _Session(_new_row(REPORT_DATE, SLOT_HOUR))
    session.row.status = TELEGRAPH_PARTIAL
    session.published_contents = {}
    commits_before = session.commits

    result = await _publish(session, _Client(), [_item(1, "خبر", topic_key="ir")], protect=True, dry_run=True)

    assert result["status"] == TELEGRAPH_CONTENT_MISMATCH
    assert any("no published page" in f["reason"] for f in result["failures"])
    assert session.commits == commits_before


# --- index protection ------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_edited_index_blocks_every_write():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    index_path = session.row.index_path

    client = _repair_client(session)
    client.contents[index_path].append({"tag": "p", "children": ["سطر افزوده به ایندکس"]})
    result = await _publish(session, client, items, protect=True)

    assert result["status"] == TELEGRAPH_CONTENT_MISMATCH
    assert client.create_calls == 0
    assert client.edit_calls == 0
    assert [f["topic"] for f in result["failures"]] == ["index"]
    assert any("index page differs" in f["reason"] for f in result["failures"])


@pytest.mark.asyncio
async def test_an_unreadable_index_stops_the_repair():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    client = _repair_client(session)
    client.unreadable.add(session.row.index_path)

    result = await _publish(session, client, items, protect=True)

    assert result["status"] == TELEGRAPH_CONTENT_MISMATCH
    assert client.edit_calls == 0
    assert any("index page could not be read" in f["reason"] for f in result["failures"])


@pytest.mark.asyncio
async def test_a_missing_index_is_created_only_after_the_preflight_passes():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    session.row.index_path = None
    session.row.index_url = None

    client = _repair_client(session)
    result = await _publish(session, client, items, protect=True)

    assert result["status"] == TELEGRAPH_COMPLETED
    assert len(client.created) == 1  # the index only; no topic page was recreated
    assert "گزارش" in client.created[0][1]


@pytest.mark.asyncio
async def test_a_conflict_in_the_last_topic_leaves_the_index_untouched():
    items = [
        _item(1, "خبر نخست", topic_key="ir"),
        _item(2, "خبر دوم", topic_key="ye"),
    ]
    session = await _stored_partial_slot(items)
    yemen_path = session.row.topic_pages["ye"]["parts"][0]["path"]
    client = _repair_client(session)
    client.contents[yemen_path].append({"tag": "p", "children": ["دستکاری"]})

    result = await _publish(session, client, items, protect=True)

    assert result["status"] == TELEGRAPH_CONTENT_MISMATCH
    assert client.create_calls == 0
    assert client.edit_calls == 0


def _add_stored_part(session, key, number, *, path, url=None, content=None, **extra):
    """Put one more online page into the stored row, as a later or older publish would."""
    session.row.topic_pages[key]["parts"].append(
        {
            "part": number,
            "path": path,
            "url": url or f"https://telegra.ph/{path}",
            "item_count": 1,
            "content_hash": "sha1:" + "0" * 40,
            **extra,
        }
    )
    if content is not None:
        session.published_contents[path] = content
    return path


async def _refused(session, items, *, dry_run=False):
    """Run a protected repair and return the result with the commit count before it."""
    before = session.commits
    client = _repair_client(session)
    result = await _publish(session, client, items, protect=True, dry_run=dry_run)
    return result, client, before


def _assert_no_write(result, client, session, before):
    assert result["status"] == TELEGRAPH_CONTENT_MISMATCH
    assert client.create_calls == 0
    assert client.edit_calls == 0
    # A refused run records nothing: no commit, so the slot keeps its stored state.
    assert session.commits == before


# --- Fix A: every stored online page is preflighted ----------------------------------


@pytest.mark.asyncio
async def test_a_stored_second_part_the_reconstruction_drops_blocks_the_repair():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    _add_stored_part(session, "ir", 2, path="cextra2", content=[{"tag": "p", "children": ["بخش دوم"]}])

    result, client, before = await _refused(session, items)

    _assert_no_write(result, client, session, before)
    assert any(f.get("part") == 2 and "no part 2" in f["reason"] for f in result["failures"])


@pytest.mark.asyncio
async def test_a_stored_page_with_an_unexpected_part_number_blocks_the_repair():
    """The page counts match, but the stored page is not the part the run would write."""
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    entry = session.row.topic_pages["ir"]
    first = entry["parts"][0]
    page = dict(first)
    page["part"] = 2
    page["path"] = "cunexpected2"
    page["url"] = "https://telegra.ph/cunexpected2"
    session.published_contents["cunexpected2"] = [{"tag": "p", "children": ["صفحه دوم"]}]
    entry["parts"] = [page]

    result, client, before = await _refused(session, items)

    _assert_no_write(result, client, session, before)
    assert any(f.get("part") == 2 for f in result["failures"])


@pytest.mark.asyncio
async def test_duplicate_stored_page_references_block_the_repair():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    first_path = session.row.topic_pages["ir"]["parts"][0]["path"]
    _add_stored_part(session, "ir", 2, path=first_path, content=[{"tag": "p", "children": ["تکراری"]}])

    result, client, before = await _refused(session, items)

    _assert_no_write(result, client, session, before)
    assert any("point at the same Telegraph page" in f["reason"] for f in result["failures"])


@pytest.mark.asyncio
async def test_an_extra_stored_page_with_unreadable_content_blocks_the_repair():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    _add_stored_part(session, "ir", 2, path="cunreadable")

    result, client, before = await _refused(session, items)

    _assert_no_write(result, client, session, before)


@pytest.mark.asyncio
async def test_an_extra_stored_page_with_a_changed_body_blocks_the_repair():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    _add_stored_part(session, "ir", 2, path="cchanged", content=[{"tag": "p", "children": ["دستکاری"]}])

    result, client, before = await _refused(session, items)

    _assert_no_write(result, client, session, before)


@pytest.mark.asyncio
async def test_a_dropped_part_without_a_content_hash_blocks_the_repair():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    _add_stored_part(session, "ir", 2, path="cnohash", content=[{"tag": "p", "children": ["بدون هش"]}])
    session.row.topic_pages["ir"]["parts"][1].pop("content_hash")

    result, client, before = await _refused(session, items)

    _assert_no_write(result, client, session, before)
    assert any("no content hash" in f["reason"] for f in result["failures"])


@pytest.mark.asyncio
async def test_a_stored_page_without_a_url_blocks_the_repair():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    session.row.topic_pages["ir"]["parts"][0]["url"] = ""

    result, client, before = await _refused(session, items)

    _assert_no_write(result, client, session, before)
    assert any("no URL" in f["reason"] for f in result["failures"])


# --- Fix B: the reconstructed index cannot omit history -------------------------------


@pytest.mark.asyncio
async def test_a_stored_topic_missing_from_the_reconstruction_blocks_the_repair():
    items = [
        _item(1, "خبر نخست", topic_key="ir"),
        _item(2, "خبر دوم", topic_key="ye"),
    ]
    session = await _stored_partial_slot(items)

    result, client, before = await _refused(session, [items[0]])

    _assert_no_write(result, client, session, before)
    assert any(
        f["topic"] == "ye" and "absent from the reconstruction" in f["reason"]
        for f in result["failures"]
    )


@pytest.mark.asyncio
async def test_a_new_topic_that_reuses_a_stored_topic_name_is_ambiguous():
    items = [
        _item(1, "خبر نخست", topic_key="ir"),
        _item(2, "خبر دوم", topic_key="ye"),
    ]
    session = await _stored_partial_slot(items)
    # A stored topic keeps the name the reconstruction gives to a brand-new topic.
    session.row.topic_pages["ye"]["name_fa"] = "سایر تحولات"

    result, client, before = await _refused(
        session, [items[0], _item(3, "خبر سوم", topic_key="xx")]
    )

    _assert_no_write(result, client, session, before)
    assert any("cannot be told apart" in f["reason"] for f in result["failures"])


@pytest.mark.asyncio
async def test_a_stored_topic_with_incomplete_page_metadata_blocks_the_repair():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)
    session.row.topic_pages["ir"]["parts"][0]["path"] = ""

    result, client, before = await _refused(session, items)

    _assert_no_write(result, client, session, before)
    assert any("no path to read it by" in f["reason"] for f in result["failures"])


@pytest.mark.asyncio
async def test_an_item_count_difference_between_stored_and_reconstructed_blocks_the_repair():
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)

    result, client, before = await _refused(
        session, items + [_item(2, "خبر تازه", topic_key="ir")]
    )

    _assert_no_write(result, client, session, before)
    assert any("stored plan has 1 item(s)" in f["reason"] for f in result["failures"])


@pytest.mark.asyncio
async def test_one_omitted_topic_blocks_the_repair_although_every_kept_page_matches():
    items = [
        _item(1, "خبر نخست", topic_key="ir"),
        _item(2, "خبر دوم", topic_key="ye"),
    ]
    session = await _stored_partial_slot(items)

    result, client, before = await _refused(session, [items[0]], dry_run=True)

    _assert_no_write(result, client, session, before)
    topics = {f["topic"] for f in result["failures"]}
    assert "ye" in topics


# --- Ordering of topics survives the addition of a new one ---------------------------


@pytest.mark.asyncio
async def test_reordering_old_topics_is_not_masked_by_a_new_topic():
    """A new topic must not hide a reordering of the topics already published."""
    items = [
        _item(1, "خبر نخست", topic_key="ir"),
        _item(2, "خبر دوم", topic_key="ye"),
    ]
    session = await _stored_partial_slot(items)

    # The published index lists the topics in the opposite order from the reconstruction,
    # as if the historical report had been reordered after publication.
    client = _repair_client(session)
    index_path = session.row.index_path
    content = client.contents[index_path]
    urls = {
        session.row.topic_pages["ir"]["url"],
        session.row.topic_pages["ye"]["url"],
    }
    topic_positions = [
        i
        for i, node in enumerate(content)
        if isinstance(node, dict) and any(url in json.dumps(node) for url in urls)
    ]
    assert len(topic_positions) == 2
    reversed_nodes = [content[i] for i in reversed(topic_positions)]
    for position, node in zip(topic_positions, reversed_nodes, strict=False):
        content[position] = node

    result, client, before = await _refused(
        session,
        items + [_item(3, "خبر سوم", topic_key="us")],
    )

    _assert_no_write(result, client, session, before)
    assert any(
        f["topic"] == "index" and "reorder history" in f["reason"]
        for f in result["failures"]
    )


@pytest.mark.asyncio
async def test_a_new_topic_keeps_the_old_topic_order():
    """Adding a topic is allowed when the published topics keep their relative order."""
    items = [
        _item(1, "خبر نخست", topic_key="ir"),
        _item(2, "خبر دوم", topic_key="ye"),
    ]
    session = await _stored_partial_slot(items)

    client = _repair_client(session)
    result = await _publish(
        session,
        client,
        items + [_item(3, "خبر سوم", topic_key="us")],
        protect=True,
    )

    assert result["status"] == TELEGRAPH_COMPLETED
    assert client.create_calls >= 1


# --- Incomplete or unknown historical index links -----------------------------------


@pytest.mark.asyncio
async def test_an_incomplete_live_index_blocks_the_repair():
    """A live index that omits a stored topic is not a trustworthy order."""
    items = [
        _item(1, "خبر نخست", topic_key="ir"),
        _item(2, "خبر دوم", topic_key="ye"),
    ]
    session = await _stored_partial_slot(items)

    client = _repair_client(session)
    index_path = session.row.index_path
    content = client.contents[index_path]
    urls = {
        session.row.topic_pages["ir"]["url"],
        session.row.topic_pages["ye"]["url"],
    }
    topic_positions = [
        i
        for i, node in enumerate(content)
        if isinstance(node, dict) and any(url in json.dumps(node) for url in urls)
    ]
    assert len(topic_positions) == 2
    # Drop one of the two topic links from the live index.
    del content[topic_positions[0]]

    result, client, before = await _refused(session, items)

    _assert_no_write(result, client, session, before)
    assert any(f["topic"] == "index" for f in result["failures"])


@pytest.mark.asyncio
async def test_an_unknown_link_in_the_live_index_blocks_the_repair():
    """An index carrying a link to an unknown page cannot be adopted as history."""
    items = [_item(1, "خبر نخست", topic_key="ir")]
    session = await _stored_partial_slot(items)

    client = _repair_client(session)
    index_path = session.row.index_path
    client.contents[index_path].append(
        {"tag": "p", "children": [{"tag": "a", "attrs": {"href": "https://telegra.ph/unknown"}, "children": ["نامشخص"]}]}
    )

    result, client, before = await _refused(session, items)

    _assert_no_write(result, client, session, before)
    assert any(f["topic"] == "index" for f in result["failures"])
