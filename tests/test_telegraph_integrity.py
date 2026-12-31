"""Immutable Telegraph payload and hash contracts, plus client outcome classes."""

from __future__ import annotations

import json
import logging

import httpx
import pytest

from app.reports import telegraph_client as tc
from app.reports.telegraph_client import TelegraphClient, TelegraphError, build_content
from app.reports.telegraph_content_hash import (
    MAX_CONTENT_BYTES,
    ContentTooLargeError,
    PreparedContent,
    canonical_content_hash,
    prepare_telegraph_content,
)


def _nodes() -> list[dict]:
    return [
        {"tag": "p", "children": ["یک"]},
        {"tag": "p", "children": ["دو"]},
    ]


def _assert_sha256(value: str) -> None:
    assert value.startswith("sha256:")
    assert len(value) == len("sha256:") + 64
    assert all(ch in "0123456789abcdef" for ch in value.removeprefix("sha256:"))


def test_prepared_hash_is_stable_and_uses_exact_wire_json():
    prepared = prepare_telegraph_content(_nodes())
    assert isinstance(prepared, PreparedContent)
    assert prepared.wire_json == json.dumps(_nodes(), ensure_ascii=False)
    assert prepared.size == len(prepared.wire_json.encode("utf-8"))
    _assert_sha256(prepared.content_hash)
    assert prepared.content_hash == canonical_content_hash(_nodes())


def test_content_change_changes_hash():
    first = prepare_telegraph_content(_nodes())
    second = prepare_telegraph_content(
        [{"tag": "p", "children": ["یک"]}, {"tag": "p", "children": ["سه"]}]
    )
    assert first.content_hash != second.content_hash


def test_key_order_is_invariant():
    first = prepare_telegraph_content([{"tag": "p", "children": ["یک"]}])
    second = prepare_telegraph_content([{"children": ["یک"], "tag": "p"}])
    assert first.content_hash == second.content_hash
    assert first.wire_json != second.wire_json


def _snapshot(prepared: PreparedContent) -> tuple[str, str, int, list[dict]]:
    return (
        prepared.wire_json,
        prepared.content_hash,
        prepared.size,
        prepared.to_nodes(),
    )


def _assert_consistent(prepared: PreparedContent) -> None:
    nodes = prepared.to_nodes()
    assert json.dumps(nodes, ensure_ascii=False) == prepared.wire_json
    assert canonical_content_hash(nodes) == prepared.content_hash
    assert prepared.size == len(prepared.wire_json.encode("utf-8"))
    _assert_sha256(prepared.content_hash)


def _expect_blocked(prepared: PreparedContent, operation) -> None:
    before = _snapshot(prepared)
    with pytest.raises((TypeError, AttributeError)):
        operation()
    assert _snapshot(prepared) == before
    _assert_consistent(prepared)


def test_empty_nodes_are_filtered_once():
    prepared = prepare_telegraph_content([None, {}, {"tag": "p", "children": ["یک"]}])
    expected = [{"tag": "p", "children": ["یک"]}]
    assert prepared.to_nodes() == expected
    assert prepared.wire_json == json.dumps(expected, ensure_ascii=False)


def test_direct_constructor_filters_empty_nodes_like_factory():
    nodes = [None, {}, {"tag": "p", "children": ["یک"]}]
    direct = PreparedContent(wire_json=json.dumps(nodes, ensure_ascii=False))
    factory = prepare_telegraph_content(nodes)
    expected = [{"tag": "p", "children": ["یک"]}]

    assert direct.wire_json == factory.wire_json == json.dumps(expected, ensure_ascii=False)
    assert direct.to_nodes() == factory.to_nodes() == expected
    assert direct.content_hash == factory.content_hash == canonical_content_hash(expected)
    assert direct.size == factory.size == len(direct.wire_json.encode("utf-8"))
    _assert_consistent(direct)


def test_direct_constructor_empty_object_becomes_canonical_empty_list():
    prepared = PreparedContent(wire_json="[{}]")

    assert prepared.wire_json == "[]"
    assert prepared.to_nodes() == []
    assert prepared.content_hash == canonical_content_hash([])
    assert prepared.size == 2
    _assert_consistent(prepared)


@pytest.mark.parametrize(
    ("nodes", "wire_json"),
    [
        ([None], "[null]"),
        ([{}], "[{}]"),
    ],
)
def test_constructor_and_factory_filter_only_allowed_empty_nodes(nodes, wire_json):
    direct = PreparedContent(wire_json=wire_json)
    factory = prepare_telegraph_content(nodes)

    assert direct.wire_json == factory.wire_json == "[]"
    assert direct.to_nodes() == factory.to_nodes() == []
    assert direct.content_hash == factory.content_hash == canonical_content_hash([])
    assert direct.size == factory.size == 2
    _assert_consistent(direct)
    _assert_consistent(factory)


def test_direct_constructor_rejects_non_dict_nodes():
    for wire_json in (
        "[0]",
        "[false]",
        '[""]',
        "[[]]",
        '[1, null, "x"]',
        '[{"tag": "p"}, 1]',
    ):
        with pytest.raises(TypeError, match="JSON objects"):
            PreparedContent(wire_json=wire_json)


def test_factory_and_hash_reject_non_dict_nodes():
    for nodes in (
        [0],
        [False],
        [""],
        [[]],
        [1, None, "x"],
        [{"tag": "p"}, 1],
    ):
        with pytest.raises(TypeError, match="JSON objects"):
            prepare_telegraph_content(nodes)
        with pytest.raises(TypeError, match="JSON objects"):
            canonical_content_hash(nodes)


@pytest.mark.parametrize(
    "wire_json",
    [
        '[{"x": NaN}]',
        '[{"x": Infinity}]',
        '[{"x": -Infinity}]',
    ],
)
def test_direct_constructor_rejects_non_finite_json_numbers(wire_json):
    with pytest.raises(ValueError, match="non-finite"):
        PreparedContent(wire_json=wire_json)


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_factory_and_hash_reject_non_finite_numbers(value):
    with pytest.raises(ValueError):
        prepare_telegraph_content([{"x": value}])
    with pytest.raises(ValueError):
        canonical_content_hash([{"x": value}])


def test_exact_wire_limit_is_accepted_and_one_more_byte_is_rejected():
    base_nodes = [{"tag": "p", "children": [""]}]
    base_size = len(json.dumps(base_nodes, ensure_ascii=False).encode("utf-8"))

    exact_nodes = [{"tag": "p", "children": ["x" * (MAX_CONTENT_BYTES - base_size)]}]
    exact_wire = json.dumps(exact_nodes, ensure_ascii=False)
    assert len(exact_wire.encode("utf-8")) == MAX_CONTENT_BYTES

    direct = PreparedContent(wire_json=exact_wire)
    factory = prepare_telegraph_content(exact_nodes)
    assert direct.wire_json == factory.wire_json == exact_wire
    assert direct.size == factory.size == MAX_CONTENT_BYTES
    assert direct.content_hash == factory.content_hash == canonical_content_hash(exact_nodes)
    _assert_consistent(direct)
    _assert_consistent(factory)

    over_nodes = [{"tag": "p", "children": ["x" * (MAX_CONTENT_BYTES + 1 - base_size)]}]
    over_wire = json.dumps(over_nodes, ensure_ascii=False)
    assert len(over_wire.encode("utf-8")) == MAX_CONTENT_BYTES + 1

    for build in (
        lambda: PreparedContent(wire_json=over_wire),
        lambda: prepare_telegraph_content(over_nodes),
    ):
        with pytest.raises(ContentTooLargeError) as excinfo:
            build()
        assert excinfo.value.size == MAX_CONTENT_BYTES + 1
        assert excinfo.value.limit == MAX_CONTENT_BYTES


def test_direct_constructor_rejects_oversized_content():
    wire_json = json.dumps(_nodes(), ensure_ascii=False)
    oversized = "[" + json.dumps({"tag": "p", "children": ["x" * MAX_CONTENT_BYTES]}) + "]"

    for limit in (MAX_CONTENT_BYTES, MAX_CONTENT_BYTES * 10):
        with pytest.raises(ContentTooLargeError) as excinfo:
            PreparedContent(wire_json=oversized, max_bytes=limit)
        assert excinfo.value.size == len(oversized.encode("utf-8"))
        assert excinfo.value.size > MAX_CONTENT_BYTES
        assert excinfo.value.limit == MAX_CONTENT_BYTES

    # A normal page still passes the same direct constructor.
    assert PreparedContent(wire_json=wire_json).wire_json == wire_json


def test_direct_constructor_counts_utf8_bytes_not_characters():
    wire_json = json.dumps(
        [{"tag": "p", "children": ["خ" * 33000]}], ensure_ascii=False
    )
    byte_size = len(wire_json.encode("utf-8"))
    assert len(wire_json) < MAX_CONTENT_BYTES
    assert byte_size > MAX_CONTENT_BYTES

    with pytest.raises(ContentTooLargeError) as excinfo:
        PreparedContent(wire_json=wire_json)
    assert excinfo.value.size == byte_size
    assert excinfo.value.limit == MAX_CONTENT_BYTES


def test_factory_counts_utf8_bytes_not_characters():
    nodes = [{"tag": "p", "children": ["خ" * 33000]}]
    wire_json = json.dumps(nodes, ensure_ascii=False)
    assert len(wire_json) < MAX_CONTENT_BYTES
    assert len(wire_json.encode("utf-8")) > MAX_CONTENT_BYTES
    with pytest.raises(ContentTooLargeError) as excinfo:
        prepare_telegraph_content(nodes)
    assert excinfo.value.size == len(wire_json.encode("utf-8"))
    assert excinfo.value.limit == MAX_CONTENT_BYTES


def test_prepared_snapshot_survives_input_mutation():
    nodes = _nodes()
    prepared = prepare_telegraph_content(nodes)
    before = _snapshot(prepared)
    nodes[0]["children"][0] = "تغییر"
    nodes.append({"tag": "p", "children": ["تازه"]})
    assert _snapshot(prepared) == before
    _assert_consistent(prepared)


def test_prepared_cannot_be_reinitialized():
    prepared = prepare_telegraph_content(_nodes())
    before = _snapshot(prepared)
    replacement = json.dumps([{"tag": "p", "children": ["MUTATED"]}], ensure_ascii=False)
    with pytest.raises(TypeError, match="reinitialized"):
        prepared.__init__(wire_json=replacement)
    assert _snapshot(prepared) == before
    _assert_consistent(prepared)


def test_read_only_attributes_cannot_be_changed_or_deleted():
    prepared = prepare_telegraph_content(_nodes())
    operations = [
        lambda: setattr(prepared, "wire_json", "[]"),
        lambda: setattr(prepared, "content_hash", "sha256:" + "0" * 64),
        lambda: setattr(prepared, "size", 0),
        lambda: setattr(prepared, "_wire_json", "[]"),
        lambda: setattr(prepared, "extra", "x"),
        lambda: delattr(prepared, "wire_json"),
        lambda: delattr(prepared, "_wire_json"),
        lambda: delattr(prepared, "extra"),
    ]
    for operation in operations:
        _expect_blocked(prepared, operation)


def test_direct_base_class_calls_cannot_mutate_prepared():
    prepared = prepare_telegraph_content(_nodes())
    operations = [
        lambda: list.append(prepared, {"tag": "p", "children": ["x"]}),
        lambda: list.extend(prepared, [{"tag": "p"}]),
        lambda: list.__init__(prepared, [{"tag": "p"}]),
        lambda: list.__setitem__(prepared, slice(None), []),
        lambda: dict.update(prepared, {"tag": "p"}),
        lambda: dict.__init__(prepared, {"tag": "p"}),
        lambda: dict.__setitem__(prepared, "tag", "p"),
    ]
    for operation in operations:
        _expect_blocked(prepared, operation)


def test_to_nodes_returns_independent_deep_copies():
    original = [
        {
            "tag": "p",
            "attrs": {"class": "lead"},
            "children": ["یک", {"tag": "strong", "children": ["دو"]}],
        }
    ]
    prepared = prepare_telegraph_content(original)
    before = _snapshot(prepared)
    first = prepared.to_nodes()
    second = prepared.to_nodes()
    assert first == second == original
    assert first is not second
    assert first[0] is not second[0]
    assert first[0]["attrs"] is not second[0]["attrs"]
    assert first[0]["children"] is not second[0]["children"]
    assert first[0]["children"][1]["children"] is not second[0]["children"][1]["children"]
    first[0]["attrs"]["class"] = "changed"
    first[0]["children"][0] = "MUTATED"
    first[0]["children"][1]["children"].append("INJECTED")
    first.append({"tag": "p", "children": ["extra"]})
    assert second == original
    assert _snapshot(prepared) == before
    _assert_consistent(prepared)


def test_tuple_and_list_inputs_have_same_wire_and_hash_and_safe_copies():
    list_nodes = [
        {
            "tag": "p",
            "attrs": {"class": "lead"},
            "children": [
                "یک",
                {
                    "tag": "a",
                    "attrs": {"href": "https://example.test"},
                    "children": ["سه", ["چهار"]],
                },
            ],
        }
    ]
    inner = ["چهار"]
    tuple_nodes = [
        {
            "tag": "p",
            "attrs": {"class": "lead"},
            "children": (
                "یک",
                {
                    "tag": "a",
                    "attrs": {"href": "https://example.test"},
                    "children": ("سه", inner),
                },
            ),
        }
    ]
    list_prepared = prepare_telegraph_content(list_nodes)
    tuple_prepared = prepare_telegraph_content(tuple_nodes)
    assert list_prepared.wire_json == tuple_prepared.wire_json == json.dumps(
        list_nodes, ensure_ascii=False
    )
    assert list_prepared.content_hash == tuple_prepared.content_hash == canonical_content_hash(list_nodes)
    assert tuple_prepared.size == len(tuple_prepared.wire_json.encode("utf-8"))
    assert tuple_prepared.to_nodes() == list_nodes
    inner.append("چهار")
    tuple_nodes[0]["children"][1]["attrs"]["href"] = "https://changed.test"
    copy = tuple_prepared.to_nodes()
    copy[0]["children"][1]["children"][1].append("تغییر")
    assert tuple_prepared.to_nodes() == list_nodes
    _assert_consistent(list_prepared)
    _assert_consistent(tuple_prepared)


def test_build_content_accepts_prepared_and_plain_list():
    prepared = prepare_telegraph_content(_nodes())
    assert build_content(prepared) == prepared.wire_json
    assert build_content(_nodes()) == prepared.wire_json


def test_size_limit_uses_wire_utf8_bytes():
    with pytest.raises(ContentTooLargeError):
        prepare_telegraph_content(_nodes(), max_bytes=5)


class _Response:
    def __init__(self, status_code=200, body=None, json_error=False):
        self.status_code = status_code
        self._body = body
        self._json_error = json_error

    def raise_for_status(self):
        if self.status_code >= 400:
            request = httpx.Request("POST", "https://api.telegra.ph/test")
            raise httpx.HTTPStatusError("status", request=request, response=self)

    def json(self):
        if self._json_error:
            raise ValueError("bad json")
        return self._body


class _FakeAsyncClient:
    response = _Response()
    error = None

    def __init__(self, *args, **kwargs):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def post(self, url, json=None):  # noqa: A002
        if self.error is not None:
            raise self.error
        return self.response


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("exc", "category", "remote_outcome", "retryable"),
    [
        (httpx.ReadTimeout("slow"), "timeout", "unknown", True),
        (httpx.ConnectError("refused"), "connection", "unknown", True),
    ],
)
async def test_call_classifies_transport_errors_conservatively(monkeypatch, exc, category, remote_outcome, retryable):
    _FakeAsyncClient.error = exc
    monkeypatch.setattr(tc.httpx, "AsyncClient", _FakeAsyncClient)
    client = TelegraphClient(access_token="token")
    with pytest.raises(TelegraphError) as excinfo:
        await client._call("createPage")
    assert excinfo.value.category == category
    assert excinfo.value.remote_outcome == remote_outcome
    assert excinfo.value.retryable is retryable
    _FakeAsyncClient.error = None


@pytest.mark.asyncio
async def test_call_classifies_http_and_api_errors_as_unknown(monkeypatch):
    monkeypatch.setattr(tc.httpx, "AsyncClient", _FakeAsyncClient)
    client = TelegraphClient(access_token="token")

    for status in (400, 500):
        _FakeAsyncClient.response = _Response(status_code=status, body={})
        with pytest.raises(TelegraphError) as excinfo:
            await client._call("createPage")
        assert excinfo.value.category == "http_status"
        assert excinfo.value.status_code == status
        assert excinfo.value.remote_outcome == "unknown"

    _FakeAsyncClient.response = _Response(body={"ok": False, "error": "bad"})
    with pytest.raises(TelegraphError) as excinfo:
        await client._call("createPage")
    assert excinfo.value.category == "api_rejected"
    assert excinfo.value.remote_outcome == "unknown"

    _FakeAsyncClient.response = _Response(json_error=True)
    with pytest.raises(TelegraphError) as excinfo:
        await client._call("createPage")
    assert excinfo.value.category == "invalid_json"
    assert excinfo.value.remote_outcome == "unknown"

    _FakeAsyncClient.response = _Response(status_code=500, body={})
    with pytest.raises(TelegraphError) as excinfo:
        await client._call("getPage")
    assert excinfo.value.remote_outcome == "not_applicable"


@pytest.mark.asyncio
async def test_call_returns_result_on_valid_success(monkeypatch):
    _FakeAsyncClient.error = None
    _FakeAsyncClient.response = _Response(
        status_code=200, body={"ok": True, "result": {"path": "p1"}}
    )
    monkeypatch.setattr(tc.httpx, "AsyncClient", _FakeAsyncClient)
    client = TelegraphClient(access_token="token")
    assert await client._call("createPage") == {"path": "p1"}


@pytest.mark.asyncio
async def test_create_and_edit_accept_plain_list_compatibility(monkeypatch):
    client = TelegraphClient(access_token="token")
    calls = []

    async def fake_call(method, **params):
        calls.append((method, params))
        return {"path": "p1", "url": "https://telegra.ph/p1", "title": "t"}

    monkeypatch.setattr(client, "_call", fake_call)
    nodes = [None, {"tag": "p", "children": ["x"]}]
    expected = json.dumps([{"tag": "p", "children": ["x"]}], ensure_ascii=False)

    created = await client.create_page(title="t", content=nodes)
    assert calls[-1][1]["content"] == expected
    assert created.remote_outcome == "confirmed_created"

    updated = await client.edit_page(path="p1", title="t", content=nodes)
    assert calls[-1][1]["content"] == expected
    assert updated.remote_outcome == "confirmed_updated"


@pytest.mark.asyncio
async def test_create_page_requires_raw_path_and_sends_prepared_wire(monkeypatch):
    client = TelegraphClient(access_token="token")
    captured = []

    async def fake_call(method, **params):
        captured.append(params)
        return {"url": "https://telegra.ph/no-path"}

    monkeypatch.setattr(client, "_call", fake_call)
    prepared = prepare_telegraph_content(_nodes())
    with pytest.raises(TelegraphError) as excinfo:
        await client.create_page(title="t", content=prepared)
    assert excinfo.value.remote_outcome == "unknown"
    assert captured[0]["content"] == prepared.wire_json

    async def fake_call_ok(method, **params):
        captured.append(params)
        return {"path": "p1", "url": "https://telegra.ph/p1", "title": "t"}

    monkeypatch.setattr(client, "_call", fake_call_ok)
    page = await client.create_page(title="t", content=prepared)
    assert page.path == "p1"
    assert page.remote_outcome == "confirmed_created"
    assert captured[-1]["content"] == prepared.wire_json


@pytest.mark.asyncio
async def test_edit_page_requires_actual_evidence_not_fallback_title(monkeypatch):
    client = TelegraphClient(access_token="token")

    async def empty_result(method, **params):
        return {}

    monkeypatch.setattr(client, "_call", empty_result)
    with pytest.raises(TelegraphError) as excinfo:
        await client.edit_page(path="p1", title="t", content=_nodes())
    assert excinfo.value.remote_outcome == "unknown"

    async def wrong_path(method, **params):
        return {"path": "p2", "title": "t"}

    monkeypatch.setattr(client, "_call", wrong_path)
    with pytest.raises(TelegraphError) as excinfo:
        await client.edit_page(path="p1", title="t", content=_nodes())
    assert excinfo.value.remote_outcome == "unknown"

    captured = []

    async def title_only(method, **params):
        captured.append(params)
        return {"title": "t"}

    monkeypatch.setattr(client, "_call", title_only)
    prepared = prepare_telegraph_content(_nodes())
    page = await client.edit_page(path="p1", title="t", content=prepared)
    assert page.path == "p1"
    assert page.remote_outcome == "confirmed_updated"
    assert captured[-1]["content"] == prepared.wire_json


@pytest.mark.asyncio
async def test_create_and_edit_send_exact_wire_and_ignore_mutated_copies(monkeypatch):
    client = TelegraphClient(access_token="token")
    calls = []

    async def fake_call(method, **params):
        calls.append((method, params))
        return {"path": "p1", "url": "https://telegra.ph/p1", "title": "t"}

    monkeypatch.setattr(client, "_call", fake_call)
    prepared = prepare_telegraph_content(_nodes())
    inspection = prepared.to_nodes()
    inspection[0]["children"][0] = "MUTATED"
    inspection.append({"tag": "p", "children": ["INJECTED"]})
    before = _snapshot(prepared)

    def forbid_to_nodes(_self):
        raise AssertionError("send path must not call to_nodes()")

    monkeypatch.setattr(PreparedContent, "to_nodes", forbid_to_nodes)
    created = await client.create_page(title="t", content=prepared)
    updated = await client.edit_page(path="p1", title="t", content=prepared)

    assert created.remote_outcome == "confirmed_created"
    assert updated.remote_outcome == "confirmed_updated"
    assert [method for method, _params in calls] == ["createPage", "editPage"]
    assert calls[0][1]["content"] == prepared.wire_json
    assert calls[1][1]["content"] == prepared.wire_json
    assert (prepared.wire_json, prepared.content_hash, prepared.size) == before[:3]


@pytest.mark.asyncio
async def test_create_account_unknown_blocks_retry_and_does_not_log_token(monkeypatch, caplog):
    client = TelegraphClient(access_token="")
    calls = []

    async def unknown(method, **params):
        calls.append(method)
        raise TelegraphError("ambiguous", remote_outcome="unknown", method=method)

    monkeypatch.setattr(client, "_call", unknown)
    with pytest.raises(TelegraphError) as excinfo:
        await client.create_account()
    assert excinfo.value.remote_outcome == "unknown"
    with pytest.raises(TelegraphError):
        await client.create_account()
    with pytest.raises(TelegraphError):
        await client.ensure_token()
    assert calls == ["createAccount"]

    # Success must never put the token into logs.
    client2 = TelegraphClient(access_token="")
    async def ok(method, **params):
        return {"access_token": "secret-token-value"}
    monkeypatch.setattr(client2, "_call", ok)
    with caplog.at_level(logging.WARNING, logger="app.reports.telegraph_client"):
        token = await client2.create_account()
    assert token == "secret-token-value"
    assert "secret-token-value" not in caplog.text


@pytest.mark.asyncio
async def test_create_account_missing_token_is_unknown_and_sets_guard(monkeypatch):
    client = TelegraphClient(access_token="")
    calls = []

    async def no_token(method, **params):
        calls.append(method)
        return {"short_name": "x"}

    monkeypatch.setattr(client, "_call", no_token)
    with pytest.raises(TelegraphError) as excinfo:
        await client.create_account()
    assert excinfo.value.remote_outcome == "unknown"
    with pytest.raises(TelegraphError):
        await client.ensure_token()
    assert calls == ["createAccount"]
