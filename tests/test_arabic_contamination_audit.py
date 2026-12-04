"""Phase 20: sample set for the Arabic-contamination audit (read-only evidence).

The fixture in ``tests/fixtures/arabic_contamination/samples.json`` is a minimal,
independent set built from terms observed in real Persian output. It carries no Pilot 3
or V2 identifiers and no confidential data, so it can drive both this regression test
and the manual before/after comparison.

Two groups are asserted here because the pipeline's behaviour on them is settled:

* ``script_contamination`` (Cyrillic «هجбри») must be detected and block, and
* ``proper_noun`` (الجزیره، الاهلی، الهلال) must never be reported as untranslated.

The remaining entries are ``translation_required``: Arabic content words written with
Persian letters and no «ال» marker. ``test_known_gap_*`` records, rather than hides,
the measured fact that the marker-based detector cannot see them yet; that test is meant
to be replaced by a positive assertion once the source-overlap gate is approved.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.ai.persian_lint import detect_arabic_residue

FIXTURE = Path(__file__).parent / "fixtures" / "arabic_contamination" / "samples.json"


def _load() -> dict:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def _samples(classification: str) -> list[dict]:
    return [item for item in _load()["samples"] if item["classification"] == classification]


@pytest.mark.parametrize("sample", _samples("script_contamination"), ids=lambda s: s["id"])
def test_foreign_script_sample_is_detected(sample: dict) -> None:
    result = detect_arabic_residue(_load()["headline"], sample["text"])
    assert result["blocking"] is True
    assert sample["term"] in result["signals"]["foreign_script"]


@pytest.mark.parametrize("sample", _samples("proper_noun"), ids=lambda s: s["id"])
def test_proper_nouns_are_never_flagged(sample: dict) -> None:
    result = detect_arabic_residue(_load()["headline"], sample["text"])
    assert result["blocking"] is False
    assert result["level"] in {"none", "log"}


def test_known_gap_arabic_lexemes_are_not_yet_detected() -> None:
    """Measured gap, not an accepted behaviour.

    Eight of the ten audited samples are Arabic content words with no «ال» prefix and no
    Arabic function word next to them, so ``detect_arabic_residue`` scores them 0 and the
    pipeline publishes them. Only a source-to-output comparison can catch this class
    deterministically; until that gate is approved this test pins the current state so a
    future fix cannot land silently.
    """
    headline = _load()["headline"]
    samples = _samples("translation_required")
    results = {sample["id"]: detect_arabic_residue(headline, sample["text"]) for sample in samples}
    # None of them blocks. The two that carry an «ال»-prefixed token reach "warn", which
    # is below ``blocking``, so the default ``arabic_residue_mode="log"`` publishes them.
    assert [key for key, value in results.items() if value["blocking"]] == []
    assert sorted(key for key, value in results.items() if value["level"] == "warn") == [
        "lex-doha-film-festival",
        "lex-veterans-affairs",
    ]
