"""Evidence-based word lists for the Arabic-residue detector (Phase 20, P2).

Every entry in this module exists because of a real record, not because a word
"looks Arabic". The detector in ``app/ai/persian_lint.py`` reads these lists; the
lists never change a threshold, they only exempt tokens that are Persian or that
are the second half of an Arabic proper name.

Evidence base (read-only scan, 2026-12-09):

* 15,477 stored records (``articles.ai_payload`` with a non-empty ``headline_fa``).
  The same query returned 15,512 later the same day, after 35 new records arrived.
  Every count below is occurrences / records over that 15,512-record set.
* The current detector blocked 141 of them: 121 unchanged, 20 false positives.
* Persian words were flagged only through the ``کال`` prefix (``کالجی``) or by
  sitting before a parenthesis.

Rules of this file:

* A Persian word enters ``PERSIAN_AL_WORDS`` only with a record or a count.
* A compound pair enters ``AL_COMPOUND_PAIRS`` only with a real count. A pair
  exempts the *second* token only, never the head and never "the next token".
* ``ALWAYS_BLOCK`` is empty on purpose: Phase 20 P2 must not promote any ``warn``
  to ``block``. «قوات التحالف» is a separate future decision.
"""

from __future__ import annotations

from functools import lru_cache

# Persian words that merely start with the letters «ال», «بال», «وال», «لل» or
# «فال». They are not Arabic and must never be evidence of untranslated text.
# The first seven entries predate Phase 20 and are kept unchanged.
PERSIAN_AL_WORDS: frozenset[str] = frozenset(
    {
        "البته",
        "التماس",
        "التزام",
        "الزام",
        "الگو",
        "الگوی",
        "الحاق",
        # P2 evidence: article 20993 (English source) was parked on `کالجی`,
        # a Persian word (کالج + ی) that sat before a parenthesis. Records in
        # the scan: کالجی 2, کالایی 4, کالاها 51, کالاهای 40, کالبدی 0.
        "کالجی",
        "کالبدی",
        "کالایی",
        "کالاها",
        "کالاهای",
        # P2 evidence: Persian loan words and place names that were flagged as a
        # self-gloss only because they start with «ال». Each count is occurrences
        # and records in the 15,512-record scan (15,477 at scan time), and each is
        # correct Persian usage: «الجزایر» (Algeria) 216/90,
        # «المپیک» (Olympics) 66/35,
        # «الکترونیک» (electronics) 99/76, «فالکلند» (Falklands) 18/10.
        "الجزایر",
        "المپیک",
        "الکترونیک",
        "فالکلند",
    }
)

# Arabic proper names that are written as two tokens and are correct Persian
# usage. The second token alone looks like an «ال»-prefixed Arabic word, so it
# would otherwise score as residue. Each pair is documented with its count in
# the 15,512-record scan (15,477 at scan time).
AL_COMPOUND_PAIRS: tuple[tuple[str, str], ...] = (
    ("عبد", "القادر"),   # 7 records (joined «عبدالقادر»)
    ("عبد", "الله"),     # 4 records as two tokens; joined «عبدالله» 66
    ("نور", "الدین"),    # 1 record
    ("بیت", "المقدس"),   # 32 records / 51 occurrences
)

# Validator only: the head of every pair. A head never exempts a later token on
# its own, so this set is used by the import-time assertion, not by matching.
AL_COMPOUND_HEADS: frozenset[str] = frozenset(head for head, _ in AL_COMPOUND_PAIRS)

# Phrases that must always block, whatever the score says. Empty by decision
# (R-02, 2026-12-09): no phrase may be promoted from warn to block in P2.
ALWAYS_BLOCK: tuple[str, ...] = ()


def _normalize(value: str) -> str:
    """Fold Arabic letter variants so a pair matches either spelling."""
    from app.ai.persian_text import normalize_letters

    return normalize_letters(value or "").casefold().replace("\u200c", " ").strip()


@lru_cache(maxsize=1)
def _normalized_pairs() -> frozenset[tuple[str, str]]:
    return frozenset((_normalize(head), _normalize(second)) for head, second in AL_COMPOUND_PAIRS)


def is_compound_second_token(previous: str, token: str) -> bool:
    """Whether ``token`` is the second half of a documented pair after ``previous``."""
    if not previous or not token:
        return False
    return (_normalize(previous), _normalize(token)) in _normalized_pairs()


# --------------------------------------------------------------------------------
# Import-time validation. A malformed list is a bug, not a runtime surprise.
# --------------------------------------------------------------------------------
assert AL_COMPOUND_PAIRS, "AL_COMPOUND_PAIRS must not be empty"
assert AL_COMPOUND_HEADS == {head for head, _ in AL_COMPOUND_PAIRS}, (
    "AL_COMPOUND_HEADS must be exactly the set of pair heads"
)
assert all(head != second for head, second in AL_COMPOUND_PAIRS), (
    "a compound pair cannot repeat one token"
)
assert all(second for _, second in AL_COMPOUND_PAIRS), "a pair needs a second token"
assert ALWAYS_BLOCK == (), "R-02: ALWAYS_BLOCK must stay empty in Phase 20 P2"
assert all(len(word) >= 3 for word in PERSIAN_AL_WORDS), "short Persian fragments are unsafe to exempt"
