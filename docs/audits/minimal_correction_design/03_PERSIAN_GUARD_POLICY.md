# 03_PERSIAN_GUARD_POLICY

Scope: design only. Critical restriction: do not recommend changing `arabic_residue_mode=log` to global blocking. Do not block solely on «ال».

## 1. Current implementation (CONFIRMED)

- `app/ai/persian_lint.py::detect_arabic_residue(headline, summary, source_text=None, allowlist=None)`.
- Signals: markers (Arabic function words), al_tokens (Arabic-shaped tokens), parenthetical gloss, leak phrases, foreign script, source-overlap (report-only).
- Blocking (internal) = gloss OR foreign script OR (markers>=2 AND al_tokens>=1). Mode mapping is external (`arabic_residue_mode`).
- `ARABIC_ALLOWED_TOKENS` = {«الجزیره», «الجزیره‌نت», «الاهلی», «الهلال», «النصر», «الاتحاد», «الشباب»}.
- `PERSIAN_AL_WORDS` = {«البته», «التماس», «التزام», «الزام», «الگو», «الگوی», «الحاق»}.
- `ARABIC_FUNCTION_WORDS` includes unambiguous Arabic function words; excludes «علی» and «بین» to avoid name false positives.
- `canonicalize_approved_names` (`app/editorial/glossary.py`) applies closed replacements for approved entities only.

## 2. Field-specific policy (proposed)

| Field | Arabic acceptable? | Normalization safe | Never auto-rewrite | Warning/blocking |
|---|---|---|---|---|
| headline_fa | No ordinary Arabic prose. Proper nouns may appear in standard Persian/transliterated form. | Letter normalization (ي/ك/ة) safe. | Do not remove «ال» from all tokens. Do not rewrite names without approved canonical form. | Keep current scoring; no new blocking. |
| summary_fa | Same as headline. | Same. | Same. | Same. |
| event_title_fa | May retain transliterated names; should not contain ordinary Arabic prose. | Letter normalization safe. | Same. | Log only. |
| source attribution («به گزارش...») | Source names (e.g. «الجزیره») are legitimate. | Preserve. | Do not normalize source names away. | Never block on source name. |

## 3. Category handling

| Category | Acceptable Arabic? | Safe normalization | Never auto-rewrite | Warning/blocking |
|---|---|---|---|---|
| Ordinary Arabic vocabulary | No; must be translated. | Letter normalization only. | Do not leave untranslated. | Current detector (markers/al_tokens) appropriate. |
| Organization names | May retain standard Persian form or transliteration. | Letter normalization. | Do not strip «ال» blindly. | Log only; no blocking on name alone. |
| Personal names | May retain transliterated Arabic form. | Letter normalization. | Do not corrupt names by removing «ال». | Log only. |
| Countries/geographic names | Persian standard form. | Letter normalization. | Do not rewrite without approved canonical. | Log only. |
| Media/source names | Legitimate («الجزیره»). | Preserve. | Do not normalize away. | Never block. |
| Sports clubs | Standard Persian form («الاهلی», «الهلال»). | Preserve. | Do not strip «ال». | Never block. |
| Military/political terminology | Should be translated if ordinary; established terms may remain. | Letter normalization. | Do not invent translations. | Log/warn based on current score. |
| Mixed Arabic/Persian expressions | Depends on context; source-overlap is report-only. | Letter normalization. | Do not auto-rewrite based on overlap alone. | Report only (RC-A). |

## 4. Negative controls (must remain correct)

- «الجزیره» must not be flagged as untranslated Arabic.
- «الاهلی» must not be flagged.
- «الهلال» must not be flagged.
- Personal names with «ال» (e.g. «البرهان») must not be corrupted by blind removal.
- Organizations («قوات الدعم السريع») must not be silently accepted as translated Persian if they remain Arabic; but blocking decision must be based on multiple signals, not «ال» alone.
- Mixed expressions where Arabic token also appears in source (source-overlap) must remain report-only (RC-A) unless separately approved.

## 5. False-positive risk measurement

- Before any blocking proposal, measure false-positive rate on DS-A/DS-B/DS-C.
- Baseline metrics unavailable for false-positive rate; must be established first (see 07).
- No numerical target (e.g. <3%) should be invented without evidence.

## 6. Proposed minimal policy changes (not implemented)

- Keep `arabic_residue_mode=log`.
- Expand `ARABIC_ALLOWED_TOKENS` only with human-approved proper nouns (e.g. «البرهان» if accepted as retained form) via review, not automatic.
- Add tests for negative controls (see 05).
- Do not change blocking threshold without measurement.

## 7. Files/functions likely affected (future)

- `app/ai/persian_lint.py` (`ARABIC_ALLOWED_TOKENS`, `detect_arabic_residue`).
- `app/editorial/glossary.py` (canonicalization entries, human-approved).
- `app/ai/summarizer.py` (prompt rules).
- `app/config.py` (mode remains log).