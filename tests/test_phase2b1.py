"""Phase 2B-1: ZWNJ detection fix, limited gloss exemption, context exemption unity."""

from __future__ import annotations

from app.ai.persian_lint import detect_arabic_residue, is_context_exempt_arabic_token
from app.ai.summarizer import (
    _has_unprotected_arabic_evidence,
    _repair_field_decision,
)


def test_between_international_zwnj_not_al_token() -> None:
    r = detect_arabic_residue("بین‌المللی", "")
    assert "المللی" not in r["signals"]["al_tokens"]
    assert r["score"] == 0
    assert r["blocking"] is False


def test_jabal_al_shaykh_zwnj_not_al_token() -> None:
    r = detect_arabic_residue("جبل‌الشیخ", "")
    assert "الشیخ" not in r["signals"]["al_tokens"]
    assert r["score"] == 0


def test_jabal_al_shaykh_zwnj_gloss_not_triggered() -> None:
    r = detect_arabic_residue("دامنه‌های جبل‌الشیخ (حرمون) در جنوب سوریه", "")
    assert r["blocking"] is False
    assert r["signals"]["parenthetical_gloss"] == []
    assert r["signals"]["al_tokens"] == []


def test_quoted_film_title_gloss_not_blocking() -> None:
    text = "فیلم لبنانی-سوری-بریتانیایی «طیور الحرب» (پرندگان جنگ) در بخش مستند حاضر است."
    r = detect_arabic_residue(text, "")
    assert r["blocking"] is False
    assert r["signals"]["parenthetical_gloss"] == []
    assert r["signals"]["al_tokens"] == ["الحرب"]


def test_quoted_project_title_gloss_not_blocking() -> None:
    text = "این بخشی از پروژه «طریق التنمیه» (مسیر توسعه) است."
    r = detect_arabic_residue(text, "")
    assert r["blocking"] is False
    assert r["signals"]["parenthetical_gloss"] == []
    assert r["signals"]["al_tokens"] == ["التنمیه"]


def test_quoted_title_without_cue_still_blocks() -> None:
    r = detect_arabic_residue("«المستشاره القانونیه» (مشاور حقوقی) در دادگاه مطرح شد.", "")
    assert r["blocking"] is True
    assert "القانونیه" in r["signals"]["parenthetical_gloss"]


def test_unquoted_title_gloss_still_blocks() -> None:
    r = detect_arabic_residue("فیلم طیور الحرب (پرندگان جنگ) اکران شد.", "")
    assert r["blocking"] is True
    assert "الحرب" in r["signals"]["parenthetical_gloss"]


def test_arabic_sentence_inside_quotes_still_blocks() -> None:
    r = detect_arabic_residue("مذاکرات درباره «وقال مسؤول هذا المستشاره» ادامه دارد.", "")
    assert r["blocking"] is True
    assert r["signals"]["markers"]  # non-empty


def test_true_gloss_blocks() -> None:
    r = detect_arabic_residue("المستشاره القانونیه للحکومه (مشاور حقوقی دولت)", "")
    assert r["blocking"] is True


def test_arabic_zwnj_markers_preserved() -> None:
    r = detect_arabic_residue("وقال‌مسؤول إن الحکومه‌قررت هذا المستشاره", "")
    assert "وقال" in r["signals"]["markers"]
    assert "هذا" in r["signals"]["markers"]
    assert r["blocking"] is True


def test_standalone_al_token_not_exempted() -> None:
    for text in ("المللی", "الشیخ"):
        r = detect_arabic_residue(text, "")
        assert text in r["signals"]["al_tokens"]


def test_context_exempt_stateless() -> None:
    text = "فیلم لبنانی-سوری-بریتانیایی «طیور الحرب» (پرندگان جنگ) در بخش مستند حاضر است."
    a = is_context_exempt_arabic_token(text, "الحرب")
    b = is_context_exempt_arabic_token("المستشاره القانونیه (مشاور حقوقی)", "القانونیه")
    assert a is True
    assert b is False
    # repeat to ensure no state
    assert is_context_exempt_arabic_token(text, "الحرب") is True


def test_candidate_with_quoted_title_no_unprotected_evidence() -> None:
    candidate = "فیلم لبنانی-سوری-بریتانیایی «طیور الحرب» (پرندگان جنگ) در بخش مستند حاضر است."
    assert _has_unprotected_arabic_evidence(candidate) is False


def test_repair_accepts_candidate_with_quoted_title() -> None:
    draft = "المستشاره القانونیه (مشاور) گفت که فیلم «طیور الحرب» (پرندگان جنگ) اکران شد."
    cand = "مشاور حقوقی گفت که فیلم «طیور الحرب» (پرندگان جنگ) اکران شد."
    accepted, reason = _repair_field_decision(draft, cand, "", set())
    assert (accepted, reason) == (True, "accepted")


def test_repair_rejects_candidate_with_quoted_arabic_sentence() -> None:
    cand = "گفت که «وقال مسؤول هذا المستشاره» ادامه دارد."
    assert _has_unprotected_arabic_evidence(cand) is True
    accepted, reason = _repair_field_decision("خبر کوتاه", cand, "", set())
    assert (accepted, reason) == (False, "still_arabic")


def test_detector_and_repair_agree() -> None:
    title_candidate = "فیلم لبنانی-سوری-بریتانیایی «طیور الحرب» (پرندگان جنگ) در بخش مستند حاضر است."
    arabic_candidate = "گفت که «وقال مسؤول هذا المستشاره» ادامه دارد."
    r1 = detect_arabic_residue(title_candidate, "")
    r2 = detect_arabic_residue(arabic_candidate, "")
    assert r1["blocking"] is False
    assert _has_unprotected_arabic_evidence(title_candidate) is False
    assert r2["blocking"] is True
    assert _has_unprotected_arabic_evidence(arabic_candidate) is True


def test_mixed_gloss_exempt_title_and_real_gloss() -> None:
    """Mixed: a valid exempt title plus a real independent gloss in one text."""
    text = (
        "فیلم «طیور الحرب» (پرندگان جنگ) اکران شد "
        "و المستشاره القانونیه (مشاور حقوقی) در دادگاه حاضر شد."
    )
    r = detect_arabic_residue(text, "")
    assert r["blocking"] is True
    # The exempt title must not appear in the gloss signal.
    assert "الحرب" not in r["signals"]["parenthetical_gloss"]
    # The real gloss must still be reported.
    assert "القانونیه" in r["signals"]["parenthetical_gloss"]


def test_mixed_repeated_token_exempt_and_real() -> None:
    """Mixed: the same token once exempt (title) and once real (narrative)."""
    text = (
        "فیلم «طیور الحرب» (پرندگان جنگ) اکران شد "
        "و المستشاره درباره الحرب گفت."
    )
    # Not all occurrences are exempt, so the token is not exempt globally.
    assert is_context_exempt_arabic_token(text, "الحرب") is False
    # The real occurrence keeps the text unprotected.
    assert _has_unprotected_arabic_evidence(text) is True


def test_mixed_detector_repair_consistent() -> None:
    """Mixed: detector and repair agree; exempt title does not mask real gloss."""
    candidate = (
        "فیلم «طیور الحرب» (پرندگان جنگ) اکران شد "
        "و المستشاره (مشاور) در دادگاه حاضر شد."
    )
    r = detect_arabic_residue(candidate, "")
    assert r["blocking"] is True
    assert "الحرب" not in r["signals"]["parenthetical_gloss"]
    assert _has_unprotected_arabic_evidence(candidate) is True
    # A repair that keeps the exempt title but fixes the real gloss is accepted.
    fixed = (
        "فیلم «طیور الحرب» (پرندگان جنگ) اکران شد "
        "و مشاور حقوقی در دادگاه حاضر شد."
    )
    accepted, reason = _repair_field_decision(candidate, fixed, "", set())
    assert (accepted, reason) == (True, "accepted")
