"""Phase 19 — Deterministic Fact Extractor (STEP 3f).

No I/O, no API calls, no LLM, no scoring. Extracts ``Fact`` objects from a text
using only deterministic sources: glossary entities, ``extract_numbers`` figures,
coverage_check date regexes, and small polarity/modality lexicons. Unknown values
stay ``UNKNOWN``; nothing is guessed.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from typing import Any

from app.ai.coverage_check import (
    _DATE_WORD_RE,
    _DATE_WORDS,
    _NUMERIC_DATE_RE,
    extract_numbers,
)
from app.ai.facts import (
    Fact,
    FactStatus,
    Modality,
    Polarity,
    Span,
)
from app.editorial.glossary import Glossary, load_glossary, match_entries

FACT_CAP = 50

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?؟!])\s+|\n+")


def _split_sentences(text: str) -> list[str]:
    if not text:
        return []
    parts = _SENTENCE_SPLIT_RE.split(text)
    out: list[str] = []
    for p in parts:
        s = " ".join(p.split())
        if s:
            out.append(s)
    return out


_POSITIVE_WORDS = frozenset({"گفت", "اعلام", "تأیید", "تأکید", "حمایت", "تشدید", "حمله", "کشته", "زخمی"})
_NEGATIVE_WORDS = frozenset({"انکار", "رد", "تکذیب", "نفی", "مخالفت"})

_MODALITY_LEXICON: dict[str, Modality] = {
    "ادعا": Modality.ALLEGED,
    "ادعای": Modality.ALLEGED,
    "گفته": Modality.ALLEGED,
    "تکذیب": Modality.DENIED,
    "انکار": Modality.DENIED,
    "احتمال": Modality.UNCERTAIN,
    "احتمالا": Modality.UNCERTAIN,
    "احتمالاً": Modality.UNCERTAIN,
}


def _polarity(sentence: str) -> Polarity:
    for w in _NEGATIVE_WORDS:
        if w in sentence:
            return Polarity.NEGATIVE
    for w in _POSITIVE_WORDS:
        if w in sentence:
            return Polarity.POSITIVE
    return Polarity.UNKNOWN


def _modality(sentence: str) -> Modality:
    for token, mod in _MODALITY_LEXICON.items():
        if token in sentence:
            return mod
    return Modality.UNKNOWN


@dataclass(frozen=True)
class FactExtractionReport:
    source_scope: str
    sentences_total: int
    facts_extracted: int
    facts_truncated: int
    truncated: bool
    skipped_reasons: tuple[str, ...]
    extractor_version: str = "3f-v1"


def _entity_anchors(sentence: str, glossary: Glossary) -> list[dict[str, Any]]:
    entries = match_entries(glossary, sentence, limit=20, kinds=None)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for e in entries:
        if e.id in seen:
            continue
        seen.add(e.id)
        out.append(
            {
                "glossary_id": e.id,
                "kind": e.kind,
                "surface_source": None,
                "surface_persian": e.canonical_fa,
            }
        )
    return out


def _figure_anchors(sentence: str) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    seen: set[float] = set()
    for value, _raw, _unit in extract_numbers(sentence):
        if value in seen:
            continue
        seen.add(value)
        if 1900 <= value <= 2100 and value == int(value):
            continue
        out.append({"value": value, "unit": None, "raw": str(value)})
    return out


def _date_anchors(sentence: str) -> list[str]:
    out: list[str] = []
    seen: set[str] = set()
    norm = unicodedata.normalize("NFKC", sentence)
    for m in _DATE_WORD_RE.finditer(norm):
        label = _DATE_WORDS.get(m.group(0), m.group(0))
        if label not in seen:
            seen.add(label)
            out.append(label)
    for m in _NUMERIC_DATE_RE.finditer(norm):
        label = m.group(1)
        if label not in seen:
            seen.add(label)
            out.append(label)
    return out


def extract_facts(
    text: str,
    *,
    record_id: str,
    source_scope: str,
    glossary: Glossary | None = None,
) -> tuple[tuple[Fact, ...], FactExtractionReport]:
    """Extract facts from ``text`` for one source scope."""
    if glossary is None:
        glossary = load_glossary()

    sentences = _split_sentences(text or "")
    skipped: list[str] = []
    facts: list[Fact] = []
    truncated_count = 0
    cap_reached = False

    for idx, sentence in enumerate(sentences, start=1):
        entities = _entity_anchors(sentence, glossary)
        figures = _figure_anchors(sentence)
        dates = _date_anchors(sentence)

        if not entities and not figures and not dates:
            skipped.append("no_anchors")
            continue

        if cap_reached:
            truncated_count += 1
            continue

        anchors: dict[str, Any] = {}
        if entities:
            anchors["entities"] = entities
        if figures:
            anchors["figures"] = figures
        if dates:
            anchors["dates"] = dates

        fact = Fact(
            fact_id=f"{record_id}:s{idx}:f{len(facts) + 1}",
            record_id=record_id,
            sentence_id=idx,
            anchors=anchors,
            polarity=_polarity(sentence),
            modality=_modality(sentence),
            attribution=None,
            source_span=Span(sentence_id=idx, text_excerpt=sentence),
            status=FactStatus.UNKNOWN,
        )
        facts.append(fact)
        if len(facts) >= FACT_CAP:
            cap_reached = True

    facts_tuple = tuple(facts[:FACT_CAP])
    report = FactExtractionReport(
        source_scope=source_scope,
        sentences_total=len(sentences),
        facts_extracted=len(facts_tuple),
        facts_truncated=truncated_count,
        truncated=truncated_count > 0,
        skipped_reasons=tuple(skipped),
    )
    # fix truncated flag: true only if cap reached and there were more anchor sentences
    report = FactExtractionReport(
        source_scope=source_scope,
        sentences_total=len(sentences),
        facts_extracted=len(facts_tuple),
        facts_truncated=truncated_count,
        truncated=truncated_count > 0,
        skipped_reasons=tuple(skipped),
    )
    return facts_tuple, report
