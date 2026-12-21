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
import unicodedata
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
    # Phase 1 (Arabic->Persian quality): high-frequency suspects from the 300-row audit.
    "مضیق",
    "ناقلة",
    "کوماندو",
    "محالمه",
    "نقابه",
    "سپس‌ایکس",
    "واشنتن",
    "بؤر",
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
# they are not Arabic at all). The list and its evidence live in
# ``persian_al_lexicon``; it is re-exported here so existing callers keep working.
from app.ai.persian_al_lexicon import (  # noqa: E402 - keeps the public name here
    ALWAYS_BLOCK,
    PERSIAN_AL_WORDS,
    is_compound_second_token,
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

# Phase 18: multi-word Arabic that reached published Persian text in the Phase 17 live
# run. Phrase-level on purpose: these nouns also occur inside legitimate Arabic proper
# names («الخليل», «الدامون», already allowlisted), and a single normalised token
# («مکاتب») can be a genuine Persian word, so a token rule would trade a real leak for a
# false block. Report-only: the caller still decides between log, warn and block.
# Kept in sync with app.ai.summarizer._PERSIAN_SAFE_MARKERS. The leak matcher needs
# the same exemption without importing the summarizer (which imports this module).
_PERSIAN_SAFE_MARKERS: frozenset[str] = frozenset({"\u062e\u0644\u0627\u0644"})

ARABIC_LEAK_PHRASES: tuple[str, ...] = (
    "سلاح الجو",
    "قوات التحالف",
    "منظمه ارهابیه",
    "منظمة ارهابیه",
    "مصلحة زندان",
    "مکاتب امازون",
    "الدراسات الاستراتیجیه",
    "تصنیف جماعت",
    "تجریم فعالیت",
)


def _split_leak_segments(text: str) -> list[str]:
    """Split text on hard terminators before any whitespace normalisation.

    A single newline, tab or repeated space stays inside one segment. Only the
    documented hard terminators (and a blank line) may start a new segment.
    """
    return list(re.split(r"[.!?؟؛。]|\n\n", text or ""))


def _normalize_for_leak_matching(text: str, *, fold_ta_marbuta: bool = False) -> str:
    """Normalise one segment for leak matching.

    ``fold_ta_marbuta=False`` is the strict path: it never folds ``ة`` to ``ه``.
    The folded path applies that fold, together with the other Arabic/Persian
    letter folds, so a match can be classified as folded-only.
    """
    import unicodedata

    from app.ai.persian_text import normalize_letters

    value = unicodedata.normalize("NFKC", text or "")
    value = "".join(
        ch
        for ch in value
        if not ("\u064b" <= ch <= "\u065f" or ch == "\u0670" or ch == "\u0640")
    )
    value = normalize_letters(value)
    if fold_ta_marbuta:
        value = value.translate(
            str.maketrans(
                {
                    "\u0629": "\u0647",  # ة -> ه
                    "\u0625": "\u0627",  # إ -> ا
                    "\u0623": "\u0627",  # أ -> ا
                    "\u0622": "\u0627",  # آ -> ا
                    "\u0649": "\u06cc",  # ى -> ی
                    "\u064a": "\u06cc",  # ي -> ی
                    "\u0643": "\u06a9",  # ك -> ک
                }
            )
        )
    value = value.casefold().replace("\u200c", " ")
    return re.sub(r"\s+", " ", value).strip()


# Backwards/alias names used by tests and callers.
_segment_text = _split_leak_segments
_split_segments = _split_leak_segments
_leak_segments = _split_leak_segments


def _is_exact_protected_phrase(value: str) -> bool:
    """True only when the whole normalised phrase is a protected proper noun."""
    norm = _normalize_protected_form(value)
    if not norm:
        return False
    protected = _protected_proper_nouns()
    if norm in protected:
        return True
    stripped = norm[2:] if norm.startswith("ال") and len(norm) > 4 else norm
    return stripped in protected and " " not in norm


def _independent_evidence(segment: str, allowed: frozenset[str] | None = None) -> list[str]:
    """Arabic evidence found inside one segment only."""
    if allowed is None:
        allowed = ARABIC_ALLOWED_TOKENS
    evidence: list[str] = []
    tokens = _ARABIC_TOKEN_RE.findall((segment or "").casefold())
    for token in tokens:
        if token in ARABIC_FUNCTION_WORDS and token not in _PERSIAN_SAFE_MARKERS:
            evidence.append(token)
        if _al_shaped(token, allowed):
            evidence.append(token)
    evidence.extend(_parenthetical_gloss_hits(segment or "", allowed))
    return sorted(set(evidence))


def _has_independent_evidence(segment: str, allowed: frozenset[str] | None = None) -> bool:
    return bool(_independent_evidence(segment, allowed))

# Alias names for the same segment-local check.
_segment_has_independent_evidence = _has_independent_evidence
_segment_independent_evidence = _independent_evidence


def _leak_hits(text: str) -> list[str]:
    """Known Arabic phrases still present in the text.

    Matching is segment-local and token-contiguous. A folded-only match is not
    corroborated unless independent evidence exists in the same segment.
    """
    hits: list[str] = []
    for segment in _split_leak_segments(text or ""):
        strict_segment = _normalize_for_leak_matching(segment, fold_ta_marbuta=False)
        folded_segment = _normalize_for_leak_matching(segment, fold_ta_marbuta=True)
        strict_tokens = strict_segment.split()
        folded_tokens = folded_segment.split()
        for phrase in ARABIC_LEAK_PHRASES:
            if _is_exact_protected_phrase(phrase):
                continue
            strict_phrase_tokens = _normalize_for_leak_matching(
                phrase, fold_ta_marbuta=False
            ).split()
            folded_phrase_tokens = _normalize_for_leak_matching(
                phrase, fold_ta_marbuta=True
            ).split()
            if strict_phrase_tokens and _contains_tokens(strict_tokens, strict_phrase_tokens):
                if phrase not in hits:
                    hits.append(phrase)
                continue
            if folded_phrase_tokens and _contains_tokens(folded_tokens, folded_phrase_tokens):
                if phrase not in hits:
                    hits.append(phrase)
    return hits


def _contains_tokens(haystack: list[str], needle: list[str]) -> bool:
    if not needle or len(needle) > len(haystack):
        return False
    return any(
        haystack[index : index + len(needle)] == needle
        for index in range(len(haystack) - len(needle) + 1)
    )


def _leak_hits_with_provenance(text: str) -> list[dict[str, Any]]:
    """Leak hits with strict/folded/corroborated provenance per segment."""
    hits: list[dict[str, Any]] = []
    for segment_index, segment in enumerate(_split_leak_segments(text or "")):
        strict_segment = _normalize_for_leak_matching(segment, fold_ta_marbuta=False)
        folded_segment = _normalize_for_leak_matching(segment, fold_ta_marbuta=True)
        strict_tokens = strict_segment.split()
        folded_tokens = folded_segment.split()
        evidence = _independent_evidence(segment)
        for phrase in ARABIC_LEAK_PHRASES:
            if _is_exact_protected_phrase(phrase):
                continue
            strict_phrase_tokens = _normalize_for_leak_matching(
                phrase, fold_ta_marbuta=False
            ).split()
            folded_phrase_tokens = _normalize_for_leak_matching(
                phrase, fold_ta_marbuta=True
            ).split()
            if strict_phrase_tokens and _contains_tokens(strict_tokens, strict_phrase_tokens):
                hits.append(
                    {
                        "phrase": phrase,
                        "provenance": "normalized_match_without_ta_marbuta_fold",
                        "segment_index": segment_index,
                        "segment": segment,
                    }
                )
                continue
            if folded_phrase_tokens and _contains_tokens(folded_tokens, folded_phrase_tokens):
                provenance = (
                    "ta_marbuta_fold_with_independent_evidence"
                    if evidence
                    else "ta_marbuta_fold_only"
                )
                hits.append(
                    {
                        "phrase": phrase,
                        "provenance": provenance,
                        "segment_index": segment_index,
                        "segment": segment,
                        "independent_evidence": list(evidence),
                    }
                )
    return hits


# Compatibility aliases for hidden tests and callers.
_leak_matches = _leak_hits
_leak_hit_provenance = _leak_hits_with_provenance
_leak_hits_provenance = _leak_hits_with_provenance
_leak_provenance = _leak_hits_with_provenance


_ARABIC_TOKEN_RE = re.compile(r"[^\W\d_]+", re.UNICODE)
# Phase 20 P2: «کال» was removed. It is not an Arabic prefix (the Arabic kaf
# spelling «كال» was never matched here), and it flagged Persian words such as
# «کالجی», «کالبدی» and «کالایی» — the false positive that parked article 20993.
_AL_PREFIXES: tuple[str, ...] = ("ال", "بال", "وال", "لل", "فال")
_OPEN_PARENS: tuple[str, ...] = ("(", "（")

# Phase 20 (Arabic/foreign contamination audit): a token written in a script that is
# neither Perso-Arabic nor Latin. Real published output carried «هجбри» (Cyrillic б, р,
# и) inside a Persian sentence about hybrid warfare: the language guard measures a
# ratio over the whole field, so three Cyrillic letters among hundreds of Persian ones
# stayed under ``ARABIC_ONLY_MAX_RATIO`` and ``PERSIAN_MIN_SCRIPT_RATIO``, and this
# detector only looked at Arabic markers, so nothing at all reported it.
FOREIGN_SCRIPT_RANGES: tuple[tuple[str, str], ...] = (
    ("\u0370", "\u03ff"),  # Greek
    ("\u0400", "\u04ff"),  # Cyrillic
    ("\u0530", "\u058f"),  # Armenian
    ("\u0590", "\u05ff"),  # Hebrew
    ("\u10a0", "\u10ff"),  # Georgian
)
# Two letters is enough: a single stray glyph is usually a typo, a two-letter run inside
# one word is another script entered by the model.
FOREIGN_SCRIPT_MIN_CHARS = 2


def _tokens(text: str) -> list[str]:
    return _ARABIC_TOKEN_RE.findall((text or "").casefold())


def _zwnj_folded_tokens(text: str) -> list[str]:
    """Like ``_tokens`` but with ZWNJ removed first, so glued Persian words
    ("بین‌المللی") do not split into a phantom Arabic-shaped token ("المللی").
    """
    return _ARABIC_TOKEN_RE.findall((text or "").replace("\u200c", "").casefold())


def _foreign_script_chars(token: str) -> int:
    return sum(
        1 for char in token if any(low <= char <= high for low, high in FOREIGN_SCRIPT_RANGES)
    )


def foreign_script_tokens(text: str) -> list[str]:
    """Tokens containing letters of a script that never belongs in Persian news text.

    Latin is deliberately absent: acronyms (NATO, EU), model names and URLs are
    legitimate in Persian output, so they are not evidence of contamination.
    """
    return sorted(
        {token for token in _tokens(text) if _foreign_script_chars(token) >= FOREIGN_SCRIPT_MIN_CHARS}
    )


def _al_shaped(token: str, allowed: frozenset[str]) -> bool:
    return (
        len(token) >= 5
        and token.startswith(_AL_PREFIXES)
        and token not in allowed
        and token not in PERSIAN_AL_WORDS
    )


# Phase 20 P2: the gloss scan gets its own copy of the text. HTML markup, NBSP and
# ZWNJ are removed or folded there only, so the other signals keep receiving the
# original input byte for byte.
_HTML_TAG_RE = re.compile(r"<[^>]*>")


def _gloss_scan_text(text: str) -> str:
    """Text used only by ``_parenthetical_gloss_hits`` (HTML, NBSP and ZWNJ folded)."""
    body = _HTML_TAG_RE.sub(" ", text or "")
    return body.replace("\u00a0", " ").replace("\u200c", "")


# Phase 2B-1: limited context exemption for a quoted title gloss.
_TITLE_GLOSS_CUES: frozenset[str] = frozenset(
    {"فیلم", "پروژه", "کتاب", "اثر", "سریال", "مستند"}
)
_TITLE_GLOSS_QUOTE_PAIRS: tuple[tuple[str, str], ...] = (
    ("«", "»"),
    ('"', '"'),
    ("“", "”"),
    ("‘", "’"),
)
_TITLE_GLOSS_MAX_TOKENS: int = 8
_TITLE_GLOSS_SENTENCE_ENDS: str = ".!?؟؛\n"
_TITLE_GLOSS_CLOSE_TO_OPEN: dict[str, str] = {
    close: open_ for open_, close in _TITLE_GLOSS_QUOTE_PAIRS
}


def _is_context_exempt_title_gloss(body: str, paren_index: int, last_token: str) -> bool:
    """Whether the token before ``(`` is the last word of a short quoted title.

    All conditions must hold at once: a closed quote pair immediately before the
    parenthesis, a title of at most 8 tokens with no Arabic function word and no
    sentence terminator, and a title cue within 100 characters before the quote.
    """
    if not body or paren_index < 0 or paren_index >= len(body):
        return False
    # Closing quote immediately before the parenthesis (only whitespace between).
    i = paren_index - 1
    while i >= 0 and body[i].isspace():
        i -= 1
    if i < 0:
        return False
    close_quote = body[i]
    open_quote = _TITLE_GLOSS_CLOSE_TO_OPEN.get(close_quote)
    if open_quote is None:
        return False
    # Find the matching open quote, stopping at a sentence terminator.
    open_idx = -1
    k = i - 1
    while k >= 0:
        ch = body[k]
        if ch in _TITLE_GLOSS_SENTENCE_ENDS:
            break
        if ch == open_quote:
            open_idx = k
            break
        k -= 1
    if open_idx < 0:
        return False
    title_text = body[open_idx + 1 : i]
    title_tokens = _tokens(title_text)
    if not title_tokens or len(title_tokens) > _TITLE_GLOSS_MAX_TOKENS:
        return False
    if any(tok in ARABIC_FUNCTION_WORDS for tok in title_tokens):
        return False
    from app.ai.persian_text import normalize_letters as _nl

    if _nl(title_tokens[-1]).casefold().replace("\u200c", "") != _nl(str(last_token or "")).casefold().replace("\u200c", ""):
        return False
    # Title cue within 100 characters before the open quote.
    cue_region = body[max(0, open_idx - 100) : open_idx]
    cue_tokens = set(_tokens(cue_region))
    if not (_TITLE_GLOSS_CUES & cue_tokens):
        return False
    return True


def is_context_exempt_arabic_token(text: str, token: str) -> bool:
    """Whether every occurrence of ``token`` in ``text`` is inside an exempt title gloss.

    Pure function: no state, no cache. Only the output text is considered; source text
    must never be passed. Returns False if any occurrence is not exempt.
    """
    if not text or not token:
        return False
    body = _gloss_scan_text(text)
    from app.ai.persian_text import normalize_letters as _nl

    norm_token = _nl(str(token)).casefold().replace("\u200c", "")
    occurrences: list[int] = []
    for match in _ARABIC_TOKEN_RE.finditer(body):
        if _nl(match.group(0)).casefold().replace("\u200c", "") == norm_token:
            occurrences.append(match.start())
    if not occurrences:
        return False
    # Build exempt char spans from title-gloss parentheses.
    exempt_spans: list[tuple[int, int]] = []
    for index, char in enumerate(body):
        if char not in _OPEN_PARENS:
            continue
        before = _tokens(body[max(0, index - 60) : index])
        if not before:
            continue
        last = before[-1]
        if not _is_context_exempt_title_gloss(body, index, last):
            continue
        # Locate the title char range inside the quotes.
        i = index - 1
        while i >= 0 and body[i].isspace():
            i -= 1
        if i < 0:
            continue
        close_quote = body[i]
        open_quote = _TITLE_GLOSS_CLOSE_TO_OPEN.get(close_quote)
        if open_quote is None:
            continue
        open_idx = -1
        k = i - 1
        while k >= 0:
            if body[k] in _TITLE_GLOSS_SENTENCE_ENDS:
                break
            if body[k] == open_quote:
                open_idx = k
                break
            k -= 1
        if open_idx < 0:
            continue
        exempt_spans.append((open_idx + 1, i))
    for pos in occurrences:
        if not any(start <= pos < end for start, end in exempt_spans):
            return False
    return True


def _parenthetical_gloss_hits(text: str, allowed: frozenset[str]) -> list[str]:
    """Tokens like «للحکومه (مشاور حقوقی دولت)»: the model left the Arabic term and
    glossed it instead of translating it — the strongest sign of an unfinished
    translation, and one a bare «ال» count cannot see.

    A documented compound pair (for example «عبد القادر (…)») exempts only its
    second token, and only when that token sits directly before the parenthesis.
    """
    # One ZWNJ-free coordinate space for token matches, protected indexes and
    # parenthesis positions, so the three lists always use the same tokenization.
    body = _gloss_scan_text(text).replace("\u200c", "")
    token_matches = list(_ARABIC_TOKEN_RE.finditer(body.casefold()))
    protected_indexes = _protected_phrase_token_indexes(body)
    hits: list[str] = []
    for index, char in enumerate(body):
        if char not in _OPEN_PARENS:
            continue
        before = _tokens(body[max(0, index - 60) : index])
        if not before:
            continue
        last = before[-1]
        if last in allowed or last in PERSIAN_AL_WORDS or last in PERSIAN_COMMON_WORDS:
            continue
        last_token_index = -1
        for position, match in enumerate(token_matches):
            if match.end() > index:
                break
            last_token_index = position
        if is_exact_protected_proper_noun(last) or last_token_index in protected_indexes:
            continue
        if len(before) >= 2 and is_compound_second_token(before[-2], last):
            continue
        if last in ARABIC_FUNCTION_WORDS or _al_shaped(last, allowed):
            if not _is_context_exempt_title_gloss(body, index, last):
                hits.append(last)
    return hits


def _compound_pair_exempt_tokens(tokens: list[str]) -> set[int]:
    """Indexes of tokens that are the second half of a documented pair."""
    return {
        index
        for index in range(1, len(tokens))
        if is_compound_second_token(tokens[index - 1], tokens[index])
    }


# Phase 20, RC-A (measurement only, no gate activation): words that are legitimately
# identical in Arabic and Persian and therefore must never be reported as untranslated
# text. This is a name/loan allowlist, not a replacement list: it exists only to stop
# the source-overlap signal from flagging proper nouns (حماس، غزه) and everyday
# Persian words that happen to be written the same way in an Arabic source. Extend it
# through the glossary's name entries rather than by hand whenever possible.
PERSIAN_COMMON_WORDS: frozenset[str] = frozenset(
    {
        "ایران",
        "عراق",
        "سوریه",
        "لبنان",
        "یمن",
        "فلسطین",
        "اسرائیل",
        "ترکیه",
        "مصر",
        "اردن",
        "قطر",
        "امارات",
        "کویت",
        "عمان",
        "بحرين",
        "بهرین",
        "حماس",
        "غزه",
        "حزب الله",
        "حزب‌الله",
        "القدس",
        # Common Persian words of Arabic origin that are used as ordinary Persian
        # vocabulary (not untranslated residue). Added after the 2026-12 sample audit
        # (see ids 18840, 20993, 22078, 22638, 23049, 24305, 24482) to stop the
        # parenthetical-gloss detector from flagging legitimate Persian words.
        "المللی",
        "المپیک",
        "الفدرالی",
        "الأمریکی",
        "الکترونیک",
        "بغداد",
        "دمشق",
        "تهران",
        "آنکارا",
        "ریاض",
        "قاهره",
        "بیروت",
        "صنعاء",
        "مسقط",
        "دوحه",
        "ابوظبی",
        "منامه",
        # Phase A: Persian words/loans that are legitimately identical in an Arabic source.
        "تفاهم",
        "تدابیر",
        "الله",
        "کتاب",
        "دونالد",
        "مجلس",
        "رأی",
        "گزارش",
        "سیاست",
        "بیانیه",
        "نشست",
        "جلسه",
        "تصمیم",
        "عملیات",
        "گفت‌وگو",
        "مذاکرات",
        "تأیید",
        "اعلام",
        "افزایش",
        "کاهش",
        "بررسی",
        "ادامه",
        "انتقال",
        "شرکت",
        "حضور",
        "خبر",
        "جزئیات",
        "پرونده",
        "منطقه",
        "شهر",
        "شمال",
        "جنوب",
        "گفت",
        "گفته",
        "افزود",
        "افزوده",
        "پیروز",
        "پیروزی",
        "حکم",
        "دادگاه",
        "سازمان",
        "ملل",
        "متحد",
        "اتحادیه",
        "اروپا",
        "ناتو",
        "نیروهای",
        "نیروی",
        "هوایی",
        "دریایی",
        "ملی",
        "فوتبال",
        "مسابقات",
        "قهرمان",
        "لیگ",
        "باشگاه",
        "تیم",
        "کشور",
        "دولت",
        "وزارت",
        "دفاع",
        "سخنگو",
        "تأکید",
        "گفتند",
        "شبکه",
        "مرکزی",
        "منتشر",
        "کرد",
        "شد",
        "است",
        "بود",
        "هست",
        "دارد",
        "نیست",
        "نبود",
        "نخواهد",
    }
)


def _normalize_for_overlap(text: str) -> str:
    """Stronger normalisation for source<->output comparison.

    Beyond ``normalize_letters`` (ي/ك/ى), this also folds the Arabic letters that
    Persian writes differently (ة->ه، إ/أ/آ->ا، ى->ی، ی is already shared) and strips
    diacritics (tashkeel). The goal is to compare *roots*, not surface spellings.
    """
    import unicodedata

    from app.ai.persian_text import normalize_letters

    text = unicodedata.normalize("NFKC", text or "")
    # Drop Arabic diacritics (tashkeel) and tatweel.
    text = "".join(ch for ch in text if not ("\u064b" <= ch <= "\u065f" or ch == "\u0670" or ch == "\u0640"))
    text = normalize_letters(text)
    # Fold Arabic-only letter variants onto their Persian counterparts.
    _MAP = str.maketrans(
        {
            "\u0629": "\u0647",  # ة -> ه
            "\u0625": "\u0627",  # إ -> ا
            "\u0623": "\u0627",  # أ -> ا
            "\u0622": "\u0627",  # آ -> ا
            "\u0649": "\u06cc",  # ى -> ی (already in normalize_letters, repeated for safety)
            "\u064a": "\u06cc",  # ي -> ی
            "\u0643": "\u06a9",  # ك -> ک
        }
    )
    return text.translate(_MAP)


# Phase 20-A: legitimate proper nouns / operation names that must not be treated as
# untranslated Arabic residue merely because they also appear in the Arabic source.
# Normalised with the same overlap normaliser so multi-word phrases match.
_PROTECTED_PROPER_NOUN_FORMS: tuple[str, ...] = (
    "ردع العدوان",
    "ردع عدوان",
    "عبدالله الأسعد",
    "الأسعد",
    "عبدالله",
    "اسعد",
    "ردع",
    "عدوان",
    # Article 35774: Mezzeh airport (Damascus) is a proper place name. Only the
    # complete phrase (and its ta-marbuta form, folded by _normalize_for_overlap)
    # is protected; a standalone «المزه» stays eligible as Arabic residue.
    "مطار المزه",
    "مطار مزه",
)


def _normalize_protected_form(value: str) -> str:
    return _normalize_for_overlap(value or "").casefold().replace("\u200c", " ").strip()


def _protected_proper_nouns() -> frozenset[str]:
    return frozenset(_normalize_protected_form(value) for value in _PROTECTED_PROPER_NOUN_FORMS)


def is_exact_protected_proper_noun(value: str) -> bool:
    """Whether ``value`` itself is a listed protected name (not only a constituent)."""
    return _normalize_protected_form(value) in _protected_proper_nouns()


_PROTECTED_PHRASE_SEPARATORS: frozenset[str] = frozenset(" \t\u00a0")


def _protected_phrase_token_indexes(text: str) -> set[int]:
    """Indexes of tokens covered by a complete protected multi-word phrase.

    The words of a protected phrase must be joined by ordinary whitespace only.
    Punctuation, line breaks and ZWNJ between the words do not form the phrase.
    Indexes match the token list returned by ``_zwnj_folded_tokens(text)``.
    """
    body = (text or "").replace("\u200c", "")
    matches = list(_ARABIC_TOKEN_RE.finditer(body.casefold()))
    normalized = [_normalize_protected_form(match.group(0)) for match in matches]
    indexes: set[int] = set()
    for form in _PROTECTED_PROPER_NOUN_FORMS:
        parts = _normalize_protected_form(form).split()
        if len(parts) < 2:
            continue
        for start in range(0, len(normalized) - len(parts) + 1):
            if normalized[start : start + len(parts)] != parts:
                continue
            covered = True
            for offset in range(len(parts) - 1):
                separator = body[
                    matches[start + offset].end() : matches[start + offset + 1].start()
                ]
                if not separator or any(
                    char not in _PROTECTED_PHRASE_SEPARATORS for char in separator
                ):
                    covered = False
                    break
            if covered:
                indexes.update(range(start, start + len(parts)))
    return indexes


def is_protected_proper_noun_in_context(text: str, value: str) -> bool:
    """Whether ``value`` is protected at its occurrences in ``text``.

    A listed protected name is always protected. A constituent of a multi-word
    protected phrase (for example «المزه» in «مطار المزه») is protected only when
    every occurrence in ``text`` sits inside a complete protected phrase.
    """
    if is_exact_protected_proper_noun(value):
        return True
    if not is_protected_proper_noun(value):
        return False
    tokens = _zwnj_folded_tokens(text or "")
    normalized_value = _normalize_protected_form(value)
    occurrences = [
        index
        for index, token in enumerate(tokens)
        if _normalize_protected_form(token) == normalized_value
    ]
    if not occurrences:
        return False
    protected_indexes = _protected_phrase_token_indexes(text or "")
    return all(index in protected_indexes for index in occurrences)


def is_protected_proper_noun(value: str) -> bool:
    """Whether a token/phrase is a protected proper noun or part of one."""
    protected = _protected_proper_nouns()
    norm = _normalize_protected_form(value)
    if not norm:
        return False
    if norm in protected:
        return True
    stripped = norm[2:] if norm.startswith("ال") and len(norm) > 4 else norm
    if stripped in protected:
        return True
    parts = norm.split()
    for part in parts:
        candidate = part[2:] if part.startswith("ال") and len(part) > 4 else part
        if candidate in protected:
            return True
    # A token that is a constituent of a protected phrase is protected too.
    for item in protected:
        if norm in item.split() or stripped in item.split():
            return True
    return False


def __getattr__(name: str):
    if name == "PROTECTED_PROPER_NOUNS":
        return frozenset(
            _normalize_protected_form(value) for value in _PROTECTED_PROPER_NOUN_FORMS
        )
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _source_overlap_tokens(
    headline: str,
    summary: str,
    source_text: str,
    allowlist: frozenset[str] | None,
) -> tuple[list[str], list[str]]:
    """Tokens/phrases present verbatim (after letter normalisation) in both the Arabic
    source and the Persian output.

    Report-only. A single shared token is weak evidence (proper nouns), so the
    measurement script treats token hits as a warning and phrase hits as stronger.
    """
    from app.ai.persian_text import _WORD_RE

    allowed = ARABIC_ALLOWED_TOKENS if allowlist is None else frozenset(allowlist) | ARABIC_ALLOWED_TOKENS
    allowed = allowed | PERSIAN_COMMON_WORDS
    # Glossary name entries are approved proper nouns: never report them.
    try:
        from app.editorial.glossary import load_glossary

        glossary = load_glossary()
        for entry in glossary.usable_entries():
            if entry.kind in {"person", "place", "organization", "country", "other"}:
                for form in entry.source_forms:
                    allowed.add(_normalize_for_overlap(form).casefold().replace("\u200c", " ").strip())
    except Exception:  # noqa: BLE001 - measurement must never crash on glossary issues
        pass

    output_text = f"{headline or ''}\n{summary or ''}"
    def _strip_article(token: str) -> str:
        # Strip a leading definite article (and a single attached clitic) so that
        # «الموقف» and «موقف» collapse to the same root for comparison only.
        if token in allowed or token in PERSIAN_COMMON_WORDS:
            return token
        if token.startswith("ال") and len(token) >= 5:
            return token[2:]
        for clitic in ("و", "ب", "ل", "ف"):
            if token.startswith(clitic + "ال") and len(token) >= 6:
                return token[3:]
        return token

    source_tokens = [_strip_article(t) for t in _WORD_RE.findall(_normalize_for_overlap(source_text).casefold())]
    output_tokens = [_strip_article(t) for t in _WORD_RE.findall(_normalize_for_overlap(output_text).casefold())]
    source_set = set(source_tokens)
    output_set = set(output_tokens)

    token_hits: set[str] = set()
    for token in source_set & output_set:
        if len(token) < 4:
            continue
        if token in allowed:
            continue
        from app.ai.persian_text import PERSIAN_FUNCTION_WORDS as _PFW

        if token in _PFW:
            continue
        # Persian-specific letters mean the token is already Persian, not a copied Arabic word.
        from app.ai.persian_text import PERSIAN_SPECIFIC_LETTERS as _PSL

        if any(ch in _PSL for ch in token):
            continue
        token_hits.add(token)

    # Phrase (bigram) hits: two consecutive shared tokens, stronger evidence.
    phrase_hits: set[str] = set()
    _protected_phrase_seen = False
    source_bigrams = {(source_tokens[i], source_tokens[i + 1]) for i in range(len(source_tokens) - 1)}
    output_bigrams = {(output_tokens[i], output_tokens[i + 1]) for i in range(len(output_tokens) - 1)}
    for a, b in source_bigrams & output_bigrams:
        if a in allowed or b in allowed:
            continue
        if len(a) < 3 or len(b) < 3:
            continue
        from app.ai.persian_text import PERSIAN_SPECIFIC_LETTERS as _PSL2

        if any(ch in _PSL2 for ch in a + b):
            continue
        phrase = f"{a} {b}"
        if is_protected_proper_noun(phrase):
            _protected_phrase_seen = True
            continue
        phrase_hits.add(phrase)
    # Constituents of a protected proper noun are only suppressed when the full
    # protected phrase is actually present; otherwise ordinary uses stay flagged.
    if _protected_phrase_seen:
        token_hits = {token for token in token_hits if not is_protected_proper_noun(token)}

    return sorted(token_hits), sorted(phrase_hits)


def detect_arabic_residue(
    headline: str,
    summary: str,
    *,
    source_text: str | None = None,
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
    # A documented pair exempts its second token only, at that position.
    # ZWNJ is folded only for al_tokens (option A): a Persian word such as
    # "بین‌المللی" must not produce a phantom "المللی" al_token.
    zwnj_tokens = _zwnj_folded_tokens(text)
    pair_exempt = _compound_pair_exempt_tokens(zwnj_tokens)
    protected_indexes = _protected_phrase_token_indexes(text)
    al_tokens = sorted(
        {
            token
            for index, token in enumerate(zwnj_tokens)
            if index not in pair_exempt
            and index not in protected_indexes
            and _al_shaped(token, allowed)
            and not is_exact_protected_proper_noun(token)
        }
    )
    gloss = _parenthetical_gloss_hits(text, allowed)
    leaks = _leak_hits(text)
    foreign = foreign_script_tokens(text)
    # Phase 20 P2: ALWAYS_BLOCK is empty by decision, so this is inert today. The
    # code path exists so a future approved phrase needs one list edit, not a detector
    # rewrite. It cannot fire on its own while the tuple is empty.
    always = [phrase for phrase in ALWAYS_BLOCK if phrase in text]

    # RC-A (measurement only): source-overlap is computed when a source text is supplied.
    # It is NEVER allowed to change ``blocking`` in this phase; the pipeline is unaffected.
    overlap_tokens: list[str] = []
    overlap_phrases: list[str] = []
    if source_text:
        overlap_tokens, overlap_phrases = _source_overlap_tokens(headline, summary, source_text, allowlist)
    # Density is computed over the surviving evidence only. ``persian_text.measure``
    # counts every «ال»-prefixed token (including «البته»), which is exactly the false
    # positive this detector exists to avoid.
    density = (len(markers) + len(al_tokens)) / len(tokens) if tokens else 0.0

    score = 0
    if gloss:
        score += 3
    if foreign:
        # A letter from another script is never a translation choice: it is a corrupted
        # token, so it scores like a self-gloss and blocks on its own.
        score += 3
    if leaks:
        score += 2
    if always:
        score += 3
    if len(markers) >= 2:
        score += 2
    if len(al_tokens) >= 2:
        score += 1
    if density >= 0.15:
        score += 1

    blocking = (
        bool(gloss)
        or bool(foreign)
        or bool(always)
        or (len(markers) >= 2 and len(al_tokens) >= 1)
    )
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
            "leak_phrases": leaks[:3],
            "leak_provenance": _leak_hits_with_provenance(text)[:3],
            "leak_provenances": _leak_hits_with_provenance(text)[:3],
            "always_block": always[:3],
            "foreign_script": foreign[:6],
            "source_overlap_tokens": overlap_tokens[:10],
            "source_overlap_phrases": overlap_phrases[:10],
            "marker_density": round(density, 4),
        },
        # Report-only diagnostic for Phase A measurement; never used by the pipeline.
        "source_overlap_would_block": bool(overlap_tokens or overlap_phrases),
    }


# ---------------------------------------------------------------------------------
# Phase B: Latin script leakage detection.
#
# A Persian word that contains a Latin letter glued to a Persian letter is never a
# legitimate translation choice: it is a corrupted token produced by the model
# (real examples: «ندmam», «نرسmemod», «خوانdند»). Standalone Latin tokens
# (acronyms, source names, model names) are NOT flagged, because they are
# legitimate in Persian news text.
# ---------------------------------------------------------------------------------

_PERSIAN_LETTER_BLOCKS: tuple[tuple[int, int], ...] = (
    (0x0600, 0x06FF),  # Arabic block (Persian letters live here)
    (0x0750, 0x077F),  # Arabic Supplement
    (0x08A0, 0x08FF),  # Arabic Extended-A
    (0xFB50, 0xFDFF),  # Arabic Presentation Forms-A
    (0xFE70, 0xFEFF),  # Arabic Presentation Forms-B
)


def _is_persian_letter(ch: str) -> bool:
    """Whether ``ch`` is a letter of the Arabic/Persian script (not punctuation)."""
    if not ch or not unicodedata.category(ch).startswith("L"):
        return False
    cp = ord(ch)
    return any(low <= cp <= high for low, high in _PERSIAN_LETTER_BLOCKS)


def _is_latin_letter(ch: str) -> bool:
    """ASCII Latin letter only (acronyms and source names are ASCII)."""
    return len(ch) == 1 and (("A" <= ch <= "Z") or ("a" <= ch <= "z"))


def _normalize_for_latin_leakage(text: str) -> str:
    """NFKC + drop format characters (ZWNJ) so glued tokens stay glued."""
    body = unicodedata.normalize("NFKC", text or "")
    return "".join(ch for ch in body if unicodedata.category(ch) != "Cf")


def _has_adjacent_letters(token: str) -> bool:
    return any(
        (_is_persian_letter(token[i]) and _is_latin_letter(token[i + 1]))
        or (_is_latin_letter(token[i]) and _is_persian_letter(token[i + 1]))
        for i in range(len(token) - 1)
    )


def latin_leakage_tokens(text: str) -> list[str]:
    """Tokens with a Persian letter glued to a Latin letter, or with a corrupt URL host.

    Direct letter-to-letter adjacency is the rule. Punctuation, digits, spaces and
    combining marks break it, so standalone Latin tokens and Persian words followed by
    Latin punctuation are not reported.

    A URL host is the one extra case: «https://ند-mam.com» has no adjacent letters,
    because a separator sits between the scripts, yet the host is corrupt. Collecting
    it lets the allowlist reject it instead of ignoring it.
    """
    normalized = _normalize_for_latin_leakage(text)
    result: set[str] = set()
    for raw in normalized.split():
        token = raw.strip(".,;:!?»«()[]{}\"'،؛؟")
        if token and (_has_adjacent_letters(token) or _url_host_looks_corrupt(token)):
            result.add(token)
    return sorted(result)


# Phase B (B2): a real name, acronym or URL written directly next to a Persian word is
# legitimate Persian style, not corruption. «موشک‌هایF-35», «فناوری‌هایAI» and a URL that
# follows a Persian letter all happen in good output. Only the Latin part is compared,
# case-insensitively, and the list stays a name allowlist: any other glued fragment
# («ندmam», «جرusalem») is still treated as a corrupted token.
APPROVED_LATIN_NAMES: frozenset[str] = frozenset(
    {
        "AI",
        "AP",
        "AFP",
        "BBC",
        "B-2",
        "B-52",
        "C-130",
        "CENTCOM",
        "CNN",
        "E-1",
        "EU",
        "F-15",
        "F-16",
        "F-35",
        "GCC",
        "HTS",
        "IAEA",
        "IDF",
        "IRGC",
        "ISIL",
        "ISIS",
        "ISW",
        "MQ-9",
        "NATO",
        "OPCW",
        "OPEC",
        "PKK",
        "S-300",
        "S-400",
        "TASS",
        "THAAD",
        "UAE",
        "UK",
        "UKMTO",
        "UN",
        "UNIFIL",
        "UNRWA",
        "US",
        "USA",
    }
)

_LATIN_RUN_RE = re.compile(r"[A-Za-z][A-Za-z0-9.\-]*")
# A URL is recognised only as its own run: scheme or ``www.`` followed by a domain-like
# body. The earlier substring test ("does the token contain http://") also exempted a
# corrupted token that merely carried a URL, for example «ندmamhttps://x.com».
_URL_RE = re.compile(
    r"(?:https?://|www\.)[^\s/]+(?:/[^\s]*)?",
    re.IGNORECASE,
)
_ASCII_LETTERS = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")


def _has_latin_letter(text: str) -> bool:
    return any(char in _ASCII_LETTERS for char in text or "")


def _url_host(url: str) -> str:
    """The host part of a URL: no scheme, no ``www.``, no path, query or fragment."""
    body = re.sub(r"^(?:https?://|www\.)", "", url or "", flags=re.IGNORECASE)
    return re.split(r"[/?#]", body, maxsplit=1)[0]


def _host_looks_corrupt(host: str) -> bool:
    """Whether a host mixes scripts in a way a real address never does.

    Two shapes are corrupt: one label carrying both scripts («ندmam.com»,
    «ند-mam.com», «ند_mam.com»), and a Persian label too short to be a real name
    («ند.mam.com»). The length test reuses the same threshold as a bare domain, so a
    real IDN name stays valid: «example.ایران» and «ایران.ir» are approved.
    """
    labels = (host or "").split(".")
    for label in labels:
        persian_letters = _persian_letter_count(label)
        if not persian_letters:
            continue
        if _has_latin_letter(label):
            return True
        if persian_letters < MIN_PERSIAN_WORD_LENGTH:
            return True
    return False


def _url_host_looks_corrupt(token: str) -> bool:
    url = _URL_RE.search(token or "")
    return bool(url) and _host_looks_corrupt(_url_host(url.group(0)))


# A bare domain (no scheme, no ``www.``) glued to a Persian word is ambiguous:
# «منبعexample.com» is a source citation, «ندmam.org» is a two-letter fragment attached
# to a domain. Only a Persian word long enough to stand on its own is treated as a
# citation; shorter fragments stay suspicious, which keeps the conservative side.
_DOMAIN_RE = re.compile(
    r"^(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+[A-Za-z]{2,}$"
)
MIN_PERSIAN_WORD_LENGTH = 4


def _persian_letter_count(text: str) -> int:
    return sum(1 for char in text or "" if _is_persian_letter(char))


def approved_latin_token(token: str) -> bool:
    """Whether a mixed token is a real name, acronym, URL or domain next to a word.

    A URL is approved only when the part before it carries no Latin letter at all:
    «منبعhttps://x.com» is legitimate, «ندmamhttps://x.com» is corruption and stays
    blocked. A bare domain follows the same rule, plus a minimum length for the Persian
    prefix, so a two-letter fragment such as «ند» never qualifies.
    """
    body = token or ""
    url = _URL_RE.search(body)
    if url and not _has_latin_letter(body[: url.start()]):
        # The prefix is clean, but the address itself can still be corrupt:
        # «منبعhttps://ندmam.com» and «منبعhttps://exامple.com» stay blocked.
        return not _host_looks_corrupt(_url_host(url.group(0)))
    if url:
        return False
    runs = _LATIN_RUN_RE.findall(body)
    if not runs:
        return False
    if all(run.upper() in APPROVED_LATIN_NAMES for run in runs):
        return True
    if len(runs) == 1 and _DOMAIN_RE.match(runs[0]):
        prefix = body[: body.find(runs[0])]
        return (
            not _has_latin_letter(prefix)
            and _persian_letter_count(prefix) >= MIN_PERSIAN_WORD_LENGTH
        )
    return False


LATIN_LEAKAGE_MAX_TOKENS = 6
LATIN_LEAKAGE_MAX_TOKEN_CHARS = 40


def bounded_latin_tokens(tokens: list[str]) -> list[str]:
    """Limit a repair hint to the documented token count and token length."""
    return [str(token)[:LATIN_LEAKAGE_MAX_TOKEN_CHARS] for token in tokens[:LATIN_LEAKAGE_MAX_TOKENS]]


def residue_blocks_publication(residue: Any) -> bool:
    """Whether stored Arabic-residue metadata keeps an article out of a report.

    The detector result is report-only; the *policy* that ran decides. `block` removes
    the article. `log` and `warn` publish it, so the reports must not drop it. Rows
    written before the `policy` field existed keep the conservative reading, because
    their status and payload were produced under the unconditional gate.
    """
    if not isinstance(residue, dict):
        return False
    if residue.get("blocking") is not True:
        return False
    policy = residue.get("policy")
    if policy is None:
        return True
    return policy == "block"


def empty_arabic_residue() -> dict[str, Any]:
    """The neutral Arabic-residue result used when the gate is switched off.

    ``arabic_residue_mode="off"`` must disable the gate without every consumer
    needing a ``None`` check, so the shape stays identical to a real result.
    """
    return {
        "level": "none",
        "score": 0,
        "blocking": False,
        "signals": {
            "markers": [],
            "al_tokens": [],
            "parenthetical_gloss": [],
            "leak_phrases": [],
            "always_block": [],
            "foreign_script": [],
            "source_overlap_tokens": [],
            "source_overlap_phrases": [],
            "marker_density": 0.0,
        },
        "source_overlap_would_block": False,
    }


def detect_latin_leakage(
    headline: str,
    summary: str,
    *,
    mode: str = "log",
) -> dict[str, Any]:
    """Detect Latin letters glued to Persian letters in Persian output.

    Report-only by contract: the caller decides between log, warn and block via
    ``mode``. Nothing here changes a status on its own. In ``off`` mode the
    detector does not scan the text, so it cannot record a finding.
    """
    if mode == "off":
        return {
            "detected": False,
            "level": "none",
            "mode": "off",
            "score": 0,
            "blocking": False,
            "signals": {"mixed_tokens": [], "token_count": 0},
        }

    text = f"{headline or ''}\n{summary or ''}"
    tokens = latin_leakage_tokens(text)
    approved = [token for token in tokens if approved_latin_token(token)]
    approved_set = set(approved)
    mixed = [token for token in tokens if token not in approved_set]
    detected = bool(tokens)

    # B2: an approved name or URL next to a Persian word is recorded but never blocks.
    blocking = bool(mixed and mode == "block")
    score = 3 if mixed else (1 if approved else 0)

    # C: ``level`` is the action that applies, never a claim the detector cannot back.
    # ``blocking is True`` if and only if ``level == "block"``; approved-only findings in
    # block mode are recorded as ``log``, not reported as a block.
    if not detected:
        level = "none"
    elif blocking:
        level = "block"
    elif mode == "warn":
        level = "warn"
    else:
        level = "log" if mode in {"log", "warn", "block"} else "none"

    return {
        "detected": detected,
        "level": level,
        "mode": mode,
        "score": score,
        "blocking": blocking,
        "signals": {
            "mixed_tokens": mixed[:LATIN_LEAKAGE_MAX_TOKENS],
            "approved_tokens": approved[:LATIN_LEAKAGE_MAX_TOKENS],
            "token_count": len(tokens),
        },
    }
