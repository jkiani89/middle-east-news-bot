#!/usr/bin/env python
"""Phase 2: Injection Integrity Validation."""
import json, re
from pathlib import Path
from collections import Counter, defaultdict

ROOT = Path("C:/Users/Joud/.freebuff/worktrees/43ba33d1/29b6d5a89eae89f939f21df0d5a2a834432a3a0a4c24cf2f")
V2 = ROOT / "data" / "experiments" / "ar_fa_translation_2026-12" / "NIM_AR_REVIEW_2026_01_V2"
OUT = ROOT / "docs" / "audits" / "v2_final_readiness"

PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
ASCII_DIGITS = "0123456789"

t1_lines = [json.loads(l) for l in open(V2/"TRACK1_DATASET.jsonl",encoding="utf-8") if l.strip()]
clean_by_sample = {r["sample_id"]: r for r in t1_lines if r["variant_type"]=="clean"}

findings = []
def F(level,msg,ev=None):
    findings.append({"level":level,"msg":msg,"evidence":ev})

# Build per-type matrix
types = ["fabricated_claim","number_mismatch","missing_info","semantic_drift","attribution","arabic_residue"]
matrix = {}
for et in types:
    matrix[et] = {"expected_attempts":0,"executed":0,"verified":0,"skipped":0,"skip_reasons":[]}

# attempts from BUILD_REPORT
report = json.load(open(V2/"BUILD_REPORT.json",encoding="utf-8"))
for et in types:
    pt = report["per_type"][et]
    matrix[et]["expected_attempts"] = pt["attempts"]
    matrix[et]["skipped"] = pt["skips"]
    matrix[et]["executed"] = pt["successes"]
    matrix[et]["skip_reasons"] = pt["skip_reasons"]

# Now verify each perturbed record independently
verified_counts = Counter()
verification_details = []
for pr in t1_lines:
    if pr["variant_type"] != "perturbed":
        continue
    et = pr["injected_error_type"]
    ie = pr["injected_errors"][0]
    cr = clean_by_sample.get(pr["sample_id"])
    ot = ie["original_text"]
    it = ie["injected_text"]
    loc = ie["location"]
    # check original in clean
    if loc in ("summary","both"):
        clean_text = cr["translation_fa"].get("summary_fa","")
        pert_text = pr["translation_fa"].get("summary_fa","")
    elif loc == "headline":
        clean_text = cr["translation_fa"].get("headline_fa","")
        pert_text = pr["translation_fa"].get("headline_fa","")
    else:
        clean_text = ""; pert_text = ""
    checks = {}
    # original_text present in clean (except missing_info where ot removed, NOT_PRESENT)
    if ot and ot != "NOT_PRESENT":
        checks["original_in_clean"] = (ot in clean_text)
    else:
        checks["original_in_clean"] = "N/A (NOT_PRESENT or empty)"
    # injected_text present in perturbed (except missing_info NOT_PRESENT)
    if it and it != "NOT_PRESENT":
        checks["injected_in_perturbed"] = (it in pert_text)
    else:
        checks["injected_in_perturbed"] = "N/A"
    # text changed
    checks["text_changed"] = (clean_text != pert_text)
    # missing_info reduced
    if et == "missing_info":
        checks["reduced"] = (len(pert_text) < len(clean_text))
    # semantic_drift: replacement changed meaning
    if et == "semantic_drift":
        checks["replacement_differs"] = (ot != it) if ot else False
    # arabic_residue: yeh substitution
    if et == "arabic_residue":
        checks["yeh_swapped"] = ("\u064a" in pert_text and pert_text.count("\u064a") > clean_text.count("\u064a"))
    # fabricated_claim: entity not in source
    if et == "fabricated_claim":
        src_text = (pr["source_ar"].get("title","")+" "+pr["source_ar"].get("body","")).lower()
        # extract entity from injected_text? use the claim sentence
        claim = it
        # check the fixed entity tokens from candidates
        cand_entities = ["۴۲ کشور","۱۵ سازمان بین‌المللی","۷ وزیر خارجه"]
        present_in_source = []
        for ce in cand_entities:
            toks = [t for t in ce.split() if len(t)>2]
            if all(t in src_text for t in toks):
                present_in_source.append(ce)
        checks["fabricated_entity_not_in_source"] = (len(present_in_source)==0)  # at least one candidate absent
        checks["claim_appended"] = pert_text.endswith(claim.strip()) or claim.strip() in pert_text
    # number_mismatch: script preserved
    if et == "number_mismatch":
        def script(s):
            hp = any(c in PERSIAN_DIGITS for c in s)
            ha = any(c in ASCII_DIGITS for c in s)
            if hp and ha: return "mixed"
            if hp: return "persian"
            if ha: return "ascii"
            return "none"
        checks["script_preserved"] = (script(ot)==script(it))

    ok = all(v is True or v == "N/A" or isinstance(v,str) for v in checks.values()) and all(v in (True,"N/A (NOT_PRESENT or empty)") or (isinstance(v,str) and v.startswith("N/A")) for v in checks.values())
    # simpler: count failures
    failed_checks = [k for k,v in checks.items() if v is False]
    if failed_checks:
        F("FAIL", f"Injection verification failed for {pr['record_id']}", {"type":et,"failed":failed_checks,"checks":checks})
    else:
        verified_counts[et]+=1
    verification_details.append({"record_id":pr["record_id"],"type":et,"checks":checks,"failed":failed_checks})

# Compare matrix executed vs verified
for et in types:
    matrix[et]["verified"] = verified_counts[et]
    if matrix[et]["executed"] != verified_counts[et]:
        F("WARN", f"Executed({matrix[et]['executed']}) != Verified({verified_counts[et]}) for {et}")

F("INFO","Injection verification matrix", matrix)
for et in types:
    print(f"{et}: attempts={matrix[et]['expected_attempts']} executed={matrix[et]['executed']} verified={matrix[et]['verified']} skipped={matrix[et]['skipped']}")

# Skip reason distribution
skip_reasons_all = []
for et in types:
    skip_reasons_all += matrix[et]["skip_reasons"]
F("INFO","Skip reasons", Counter(skip_reasons_all))

# semantic_drift coverage note
F("INFO","semantic_drift: 0 executed out of 8 attempts (all 'no casualty term found')", "OUT OF SCOPE for fix without changing dataset")

# Write
import json as _j
with open(OUT/"phase2_findings.json","w",encoding="utf-8") as f:
    _j.dump({"matrix":matrix,"findings":findings,"details":verification_details}, f, indent=2, ensure_ascii=False)
print("TOTAL FINDINGS:", len(findings))
print("FAILS:", sum(1 for f in findings if f["level"]=="FAIL"))
for f in findings:
    if f["level"]=="FAIL":
        print("  FAIL:", f["msg"], f.get("evidence"))