#!/usr/bin/env python
"""Phase 3: Semantic Quality Validation (uses project modules)."""
import json, sys
from pathlib import Path
from collections import Counter, defaultdict

ROOT = Path("C:/Users/Joud/.freebuff/worktrees/43ba33d1/29b6d5a89eae89f939f21df0d5a2a834432a3a0a4c24cf2f")
V2 = ROOT / "data" / "experiments" / "ar_fa_translation_2026-12" / "NIM_AR_REVIEW_2026_01_V2"
OUT = ROOT / "docs" / "audits" / "v2_final_readiness"
sys.path.insert(0, str(ROOT))

from app.ai.persian_lint import lint_persian_output, detect_arabic_residue
from app.ai.persian_text import measure as measure_ortho, looks_arabic
from app.ai.number_check import check_numbers

t1_lines = [json.loads(l) for l in open(V2/"TRACK1_DATASET.jsonl",encoding="utf-8") if l.strip()]
t2_lines = [json.loads(l) for l in open(V2/"TRACK2_DATASET.jsonl",encoding="utf-8") if l.strip()]

findings = []
def F(level,msg,ev=None):
    findings.append({"level":level,"msg":msg,"evidence":ev})

# Run on clean records + track2 (baseline translations)
records_to_check = [r for r in t1_lines if r["variant_type"]=="clean"] + t2_lines
F("INFO","Records checked for semantic quality", len(records_to_check))

# 1. Number check
number_statuses = Counter()
number_blocking = 0
number_unmatched_total = 0
number_details = []
for r in records_to_check:
    trans = r["translation_fa"]
    src = r["source_ar"]
    res = check_numbers(headline=trans.get("headline_fa",""), summary=trans.get("summary_fa",""),
                        source_title=src.get("title",""), source_body=src.get("body",""), mode="log")
    number_statuses[res["status"]] += 1
    if res["blocking"]:
        number_blocking += 1
    number_unmatched_total += len(res["unmatched"])
    number_details.append({"record_id":r["record_id"],"status":res["status"],"blocking":res["blocking"],
                          "checked":res["numbers_checked"],"matched":res["matched"],
                          "unmatched":res["unmatched"],"reason_codes":res["reason_codes"]})
F("INFO","Number check statuses (clean+track2)", dict(number_statuses))
F("INFO","Number check blocking count", number_blocking)
F("INFO","Number check total unmatched", number_unmatched_total)

# 2. Persian orthography metrics
ortho_stats = {"arabic_only_letters_gt0":0, "persian_specific_zero":0}
ortho_details = []
for r in records_to_check:
    trans = r["translation_fa"]
    h = trans.get("headline_fa","")
    s = trans.get("summary_fa","")
    mh = measure_ortho(h); ms = measure_ortho(s)
    if mh.arabic_only > 0 or ms.arabic_only > 0:
        ortho_stats["arabic_only_letters_gt0"] += 1
    if mh.persian_specific == 0 and ms.persian_specific == 0:
        ortho_stats["persian_specific_zero"] += 1
    ortho_details.append({"record_id":r["record_id"],"headline":mh.as_dict(),"summary":ms.as_dict()})
F("INFO","Orthography: records with arabic-only letters (>0)", ortho_stats["arabic_only_letters_gt0"])
F("INFO","Orthography: records with zero persian-specific letters", ortho_stats["persian_specific_zero"])

# 3. looks_arabic (field-level) — should be False for clean translations
arabic_field_count = 0
for r in records_to_check:
    trans = r["translation_fa"]
    for field in ["headline_fa","summary_fa"]:
        if looks_arabic(trans.get(field,"")):
            arabic_field_count += 1
            F("WARN", f"looks_arabic True for {field}", r["record_id"])
F("INFO","Fields flagged looks_arabic (clean+track2)", arabic_field_count)

# 4. detect_arabic_residue (untranslated Arabic) — should be none/block
residue_levels = Counter()
residue_blocking = 0
for r in records_to_check:
    trans = r["translation_fa"]
    res = detect_arabic_residue(trans.get("headline_fa",""), trans.get("summary_fa",""))
    residue_levels[res["level"]] += 1
    if res["blocking"]:
        residue_blocking += 1
        F("WARN", "Arabic residue blocking", {"record":r["record_id"],"signals":res["signals"]})
F("INFO","Arabic residue levels (clean+track2)", dict(residue_levels))
F("INFO","Arabic residue blocking count", residue_blocking)

# 5. persian_lint suspect words
suspect_total = 0
suspect_words_counter = Counter()
for r in records_to_check:
    trans = r["translation_fa"]
    lint = lint_persian_output(trans.get("headline_fa",""), trans.get("summary_fa",""))
    for fnd in lint["findings"]:
        suspect_total += fnd["count"]
        suspect_words_counter[fnd["word"]] += fnd["count"]
    if lint["official_titles"]:
        F("WARN", "Stale office title", {"record":r["record_id"],"titles":lint["official_titles"]})
F("INFO","Suspect words total occurrences (clean+track2)", suspect_total)
F("INFO","Top suspect words", dict(suspect_words_counter.most_common(10)))

# 6. Empty/null structured fields
empty_struct = 0
for r in records_to_check:
    trans = r["translation_fa"]
    for k in ["categories","countries","actors"]:
        if k in trans and (trans[k] is None or (isinstance(trans[k],list) and len(trans[k])==0)):
            empty_struct += 1
F("INFO","Empty structured fields (clean+track2)", empty_struct)

# Write
import json as _j
with open(OUT/"phase3_findings.json","w",encoding="utf-8") as f:
    _j.dump({"findings":findings,"number_details":number_details,"ortho_details":ortho_details}, f, indent=2, ensure_ascii=False)
print("TOTAL FINDINGS:", len(findings))
print("FAILS:", sum(1 for f in findings if f["level"]=="FAIL"))
print("WARNS:", sum(1 for f in findings if f["level"]=="WARN"))
for f in findings:
    if f["level"] in ("FAIL","WARN"):
        print("  ", f["level"], ":", f["msg"], f.get("evidence"))