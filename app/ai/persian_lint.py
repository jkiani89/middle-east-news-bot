"""Log-only watchlist for Arabic-flavoured words in Persian output (Phase Y-8).

The language guard rejects Arabic *orthography* (``ي ك ة ى``), but a word written
with Persian letters and lifted straight from Arabic vocabulary passes it — real
bulletins contained «مسرح عملیات», «مظله امنیتی», «تقویضی بر توافق» and
«تجهیزات پوششی». This module only counts those words and reports them in
``ai_payload['persian_lint']``; it never blocks an article, changes a status or
spends a model call. A week of findings is the evidence needed before the main
editorial prompt is touched.
"""

from __future__ import annotations

import re
from typing import Any

# Words observed in real bulletins that a copy editor would rewrite.
SUSPECT_WORDS: tuple[str, ...] = (
    "مسرح",
    "مظله",
    "تقویض",
    "انتقای",
    "سریال",
    "تهجیر",
    "سیاده",
    "رئیس حکومت",
    "شهید",
    "شهدا",
    # Phase C: Arabic place names / vocabulary seen in the 2026-11-21 export. The
    # deterministic replacements in ``glossary.canonicalize_approved_names`` already
    # rewrite these; the watchlist measures how often the model still writes them.
    "طهران",
    "واشنطن",
    "مجزره",
    "تصدید",
    "بحریه",
    "استعوا",
    "مسسیر",
    "اکشافات",
)

QUOTE_PATTERN = re.compile(r'[«"“\'](.*?)[»"”\']', re.DOTALL)

# Phase D: stale office titles for a serving president. Persian output called Trump
# «رئیس‌جمهور پیشین», «منتخب» and «رئیس‌جمهور» in three consecutive stories. Log-only,
# like the vocabulary watchlist: the prompt states the rule, this measures violations.
STALE_OFFICE_TITLES: tuple[str, ...] = (
    "رئیس‌جمهور پیشین",
    "رئیس جمهور پیشین",
    "رئیس‌جمهور منتخب",
    "رئیس جمهور منتخب",
)


def _stale_title_findings(headline: str, summary: str) -> list[dict[str, str]]:
    """Report a stale Trump title only when the text actually mentions Trump."""
    text = f"{headline or ''}\n{summary or ''}"
    if "ترامپ" not in text:
        return []
    return [
        {"actor": "دونالد ترامپ", "phrase": phrase}
        for phrase in STALE_OFFICE_TITLES
        if phrase in text
    ]


def _find_locations(word: str, headline: str, summary: str) -> list[str]:
    """Detect whether a watchlist word occurs in headline, quote, or general narrative."""
    locations: list[str] = []
    clean_h = headline or ""
    clean_s = summary or ""

    # 1. Check headline
    if word in clean_h:
        locations.append("headline")

    # 2. Check quotes across summary and headline
    quotes = QUOTE_PATTERN.findall(clean_h) + QUOTE_PATTERN.findall(clean_s)
    in_quote = any(word in q for q in quotes)
    if in_quote:
        locations.append("quote")

    # 3. Check narrative (summary body outside explicit quotes)
    summary_sans_quotes = QUOTE_PATTERN.sub(" ", clean_s)
    if word in summary_sans_quotes:
        locations.append("narrative")

    return locations


def lint_persian_output(headline: str, summary: str) -> dict[str, Any]:
    """Count watchlist words in Persian output and report locations; report only, never block."""
    haystack = f"{headline or ''}\n{summary or ''}"
    findings = []
    for word in SUSPECT_WORDS:
        if word in haystack:
            count = haystack.count(word)
            locs = _find_locations(word, headline, summary)
            findings.append({
                "word": word,
                "count": count,
                "locations": locs,
            })

    return {
        "mode": "log",
        "blocking": False,
        "watchlist": list(SUSPECT_WORDS),
        "findings": findings,
        "official_titles": _stale_title_findings(headline, summary),
    }


# ---------------------------------------------------------------------------------
# Phase P1: untranslated-Arabic detection.
#
# The language guard in ``summarizer`` only rejects Arabic *orthography* (``ي ك ة ى``),
# so a fully Arabic sentence written with Persian letters passes it (real output:
# «المستشاره القانونیه للحکومه (مشاور حقوقی دولت)»). A bare «ال» prefix is equally
# useless as evidence: «الجزیره» is the outlet's own name and الاهلی/الهلال/النصر are
# clubs. The detector below combines independent signals and blocks only on the two
# high-precision ones (a parenthetical self-gloss, or Arabic function words together
# with Arabic-shaped tokens).
# ---------------------------------------------------------------------------------

# Arabic-prefixed words that are correct Persian usage, not untranslated text.
ARABIC_ALLOWED_TOKENS: frozenset[str] = frozenset(
    {
        "الجزیره",
        "الجزیره‌نت",
        "الاهلی",
        "الهلال",
        "النصر",
        "الاتحاد",
        "الشباب",
    }
)

# Persian words that merely start with the letters «ال» (the inverse false positive:
# they are not Arabic at all).
PERSIAN_AL_WORDS: frozenset[str] = frozenset(
    {"البته", "التماس", "التزام", "الزام", "الگو", "الگوی", "الحاق"}
)

# Unambiguous Arabic function words written with Persian letters (how they appear
# after normalisation). «علی» (a name) and «بین» (a Persian word) are deliberately
# excluded so a personal name is never evidence of untranslated text.
ARABIC_FUNCTION_WORDS: frozenset[str] = frozenset(
    {
        "فی",
        "التی",
        "الذی",
        "الذین",
        "هذا",
        "هذه",
        "ذلك",
        "لکن",
        "خلال",
        "وقال",
        "واکد",
        "اعلن",
        "اضاف",
        "اوضح",
        "بحسب",
    }
)

_ARABIC_TOKEN_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
_AL_PREFIXES: tuple[str, ...] = ("ال", "بال", "وال", "لل", "فال", "کال")
_OPEN_PARENS: tuple[str, ...] = ("(", "（")


def _tokens(text: str) -> list[str]:
    return _ARABIC_TOKEN_RE.findall((text or "").casefold())


def _al_shaped(token: str, allowed: frozenset[str]) -> bool:
    return (
        len(token) >= 5
        and token.startswith(_AL_PREFIXES)
        and token not in allowed
        and token not in PERSIAN_AL_WORDS
    )


def _parenthetical_gloss_hits(text: str, allowed: frozenset[str]) -> list[str]:
    """Tokens like «للحکومه (مشاور حقوقی دولت)»: the model left the Arabic term and
    glossed it instead of translating it — the strongest sign of an unfinished
    translation, and one a bare «ال» count cannot see."""
    body = text or ""
    hits: list[str] = []
    for index, char in enumerate(body):
        if char not in _OPEN_PARENS:
            continue
        before = _tokens(body[max(0, index - 60) : index])
        if not before:
            continue
        last = before[-1]
        if last in allowed or last in PERSIAN_AL_WORDS:
            continue
        if last in ARABIC_FUNCTION_WORDS or _al_shaped(last, allowed):
            hits.append(last)
    return hits


def detect_arabic_residue(
    headline: str,
    summary: str,
    *,
    allowlist: frozenset[str] | None = None,
) -> dict[str, Any]:
    """Score how much untranslated Arabic survived in the Persian output.

    Report-only by contract: the caller decides between log, warn and block. Nothing
    here changes a status, and the score never blocks on «ال» alone.
    """
    allowed = ARABIC_ALLOWED_TOKENS if allowlist is None else frozenset(allowlist) | ARABIC_ALLOWED_TOKENS
    text = f"{headline or ''}\n{summary or ''}"
    tokens = _tokens(text)

    markers = sorted({token for token in tokens if token in ARABIC_FUNCTION_WORDS})
    al_tokens = sorted({token for token in tokens if _al_shaped(token, allowed)})
    gloss = _parenthetical_gloss_hits(text, allowed)
    # Density is computed over the surviving evidence only. ``persian_text.measure``
    # counts every «ال»-prefixed token (including «البته»), which is exactly the false
    # positive this detector exists to avoid.
    density = (len(markers) + len(al_tokens)) / len(tokens) if tokens else 0.0

    score = 0
    if gloss:
        score += 3
    if len(markers) >= 2:
        score += 2
    if len(al_tokens) >= 2:
        score += 1
    if density >= 0.15:
        score += 1

    blocking = bool(gloss) or (len(markers) >= 2 and len(al_tokens) >= 1)
    if blocking:
        level = "block"
    elif score >= 2:
        level = "warn"
    elif score == 1:
        level = "log"
    else:
        level = "none"

    return {
        "level": level,
        "score": score,
        "blocking": blocking,
        "signals": {
            "markers": markers[:6],
            "al_tokens": al_tokens[:6],
            "parenthetical_gloss": gloss[:3],
            "marker_density": round(density, 4),
        },
    }
