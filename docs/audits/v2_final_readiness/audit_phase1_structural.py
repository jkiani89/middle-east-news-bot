#!/usr/bin/env python
"""Phase 1: Comprehensive structural validation of Dataset V2."""
import json, re, unicodedata, hashlib, sys
from pathlib import Path
from collections import Counter, defaultdict

ROOT = Path("C:/Users/Joud/.freebuff/worktrees/43ba33d1/29b6d5a89eae89f939f21df0d5a2a834432a3a0a4c24cf2f")
V2 = ROOT / "data" / "experiments" / "ar_fa_translation_2026-12" / "NIM_AR_REVIEW_2026_01_V2"
OUT = ROOT / "docs" / "audits" / "v2_final_readiness"

PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"
ASCII_DIGITS = "0123456789"

def load_jsonl(path):
    recs = []
    with open(path, encoding="utf-8") as f:
        for i, line in enumerate(f, 1):
            line = line.rstrip("\n")
            if not line.strip():
                continue
            recs.append((i, json.loads(line)))
    return recs

t1 = load_jsonl(V2 / "TRACK1_DATASET.jsonl")
t2 = load_jsonl(V2 / "TRACK2_DATASET.jsonl")
blind = json.load(open(V2 / "BLIND_REVIEW_PACKAGE_v2.json", encoding="utf-8"))
report = json.load(open(V2 / "BUILD_REPORT.json", encoding="utf-8"))

findings = []
def F(level, msg, evidence=None):
    findings.append({"level": level, "msg": msg, "evidence": evidence})

# 1. JSON validity
F("INFO", "JSON parse: all lines parsed OK", f"T1={len(t1)} T2={len(t2)}")

# 2. Counts
clean = [r for _, r in t1 if r.get("variant_type") == "clean"]
pert = [r for _, r in t1 if r.get("variant_type") == "perturbed"]
F("INFO", "Counts", {"track1_clean": len(clean), "track1_perturbed": len(pert), "track2": len(t2), "total": len(t1)+len(t2)})

# 3. Unique record IDs
ids = [r["record_id"] for _, r in t1] + [r["record_id"] for _, r in t2]
dupes = [x for x in set(ids) if ids.count(x) > 1]
if dupes:
    F("FAIL", "Duplicate record_ids", dupes)
else:
    F("PASS", "All record_ids unique", len(ids))

# 4. Required fields
req1 = ["record_id","track","sample_id","variant_type","base_translation_run","baseline_status","source_ar","translation_fa","injected_errors","ground_truth_has_injected_error"]
req2 = ["record_id","track","sample_id","base_translation_run","baseline_status","source_ar","translation_fa","injected_errors","ground_truth_has_injected_error"]
for ln, r in t1:
    missing = [f for f in (req2 if r.get("track")=="track2" else req1) if f not in r]
    if missing:
        F("FAIL", f"Missing fields {missing}", r.get("record_id"))
for ln, r in t2:
    missing = [f for f in req2 if f not in r]
    if missing:
        F("FAIL", f"Missing fields {missing}", r.get("record_id"))

# 5. Empty title/summary
for ln, r in t1 + t2:
    src = r.get("source_ar", {})
    trans = r.get("translation_fa", {})
    if not (src.get("title") or "").strip():
        F("FAIL", "Empty source title", r["record_id"])
    if not (src.get("body") or "").strip():
        F("FAIL", "Empty source body", r["record_id"])
    if not (trans.get("headline_fa") or "").strip():
        F("FAIL", "Empty headline_fa", r["record_id"])
    if not (trans.get("summary_fa") or "").strip():
        F("FAIL", "Empty summary_fa", r["record_id"])

# 6. Encoding check (UTF-8 already read; check for replacement char)
for ln, r in t1 + t2:
    for field in ["source_ar","translation_fa"]:
        txt = json.dumps(r.get(field, {}), ensure_ascii=False)
        if "\ufffd" in txt:
            F("FAIL", "Replacement char found", r["record_id"])

# 7. Unicode normalization (NFC)
for ln, r in t1 + t2:
    trans = r.get("translation_fa", {})
    for k in ["headline_fa","summary_fa"]:
        v = trans.get(k, "")
        if v != unicodedata.normalize("NFC", v):
            F("WARN", f"Non-NFC text in {k}", r["record_id"])

# 8. ZWNJ check (half-space U+200C) - count usage
zwnj_count = 0
for ln, r in t1 + t2:
    trans = r.get("translation_fa", {})
    for k in ["headline_fa","summary_fa"]:
        zwnj_count += trans.get(k, "").count("\u200c")
F("INFO", "ZWNJ (U+200C) occurrences", zwnj_count)

# 9. Arabic vs Persian yeh check (count Arabic yeh U+064A in summaries)
arabic_yeh = 0
for ln, r in t1 + t2:
    trans = r.get("translation_fa", {})
    s = trans.get("summary_fa", "")
    arabic_yeh += s.count("\u064a")
F("INFO", "Arabic yeh (U+064A) occurrences (injected residue)", arabic_yeh)

# 10. Exact duplicate summaries
summaries = [r["translation_fa"].get("summary_fa","") for _, r in t1 + t2]
dup_summary = [s for s in set(summaries) if summaries.count(s) > 1]
if dup_summary:
    F("WARN", "Duplicate summaries found", len(dup_summary))
else:
    F("PASS", "No exact duplicate summaries")

# 11. Exact duplicate source (title+body)
sources = [(r["source_ar"].get("title",""), r["source_ar"].get("body","")) for _, r in t1 + t2]
dup_src = [s for s in set(sources) if sources.count(s) > 1]
F("INFO", "Duplicate source (title+body) occurrences", len(dup_src))

# 12. Near-duplicate titles (Jaccard)
def jaccard(a, b):
    sa, sb = set(a.split()), set(b.split())
    if not sa or not sb: return 0
    return len(sa & sb) / len(sa | sb)
titles = [r["source_ar"].get("title","") for _, r in t1]
near = 0
for i in range(len(titles)):
    for j in range(i+1, len(titles)):
        if jaccard(titles[i], titles[j]) > 0.85:
            near += 1
F("INFO", "Near-duplicate source titles (>0.85 jaccard)", near)

# 13. Structural relationships: perturbed -> clean counterpart
clean_by_sample = {r["sample_id"]: r for _, r in t1 if r.get("variant_type")=="clean"}
missing_counterpart = []
for _, pr in t1:
    if pr.get("variant_type") == "perturbed":
        if pr["sample_id"] not in clean_by_sample:
            missing_counterpart.append(pr["record_id"])
if missing_counterpart:
    F("FAIL", "Perturbed without clean counterpart", missing_counterpart)
else:
    F("PASS", "All perturbed have clean counterpart")

# 14. Track2 gt flag / injected_errors
for ln, r in t2:
    if r.get("ground_truth_has_injected_error") is not None:
        F("FAIL", "Track2 gt flag not null", r["record_id"])
    if r.get("injected_errors") != []:
        F("FAIL", "Track2 injected_errors not empty", r["record_id"])
    if r.get("track") != "track2":
        F("FAIL", "Track2 track field wrong", r["record_id"])

# 15. Blind package
items = blind["items"]
blind_ids = [i["blind_id"] for i in items]
if len(set(blind_ids)) != len(blind_ids):
    F("FAIL", "Blind IDs not unique")
else:
    F("PASS", "Blind IDs unique", len(blind_ids))
if len(items) != len(t1)+len(t2):
    F("FAIL", "Blind package count mismatch", len(items))
else:
    F("PASS", "Blind package count matches records", len(items))

# forbidden keys in blind package
forbidden = ["injected","ground_truth","error_type","validation_status","verification_status","record_id","event_title","sample_id"]
def check_forbidden(obj, path=""):
    bad = []
    if isinstance(obj, dict):
        for k,v in obj.items():
            for f in forbidden:
                if f in k.lower():
                    bad.append((k,path))
            bad += check_forbidden(v, f"{path}.{k}")
    elif isinstance(obj, list):
        for i,item in enumerate(obj):
            bad += check_forbidden(item, f"{path}[{i}]")
    return bad
bf = check_forbidden(blind)
if bf:
    F("FAIL", "Forbidden keys in blind package", bf)
else:
    F("PASS", "No forbidden keys in blind package")

# 16. Error type distribution
dist = Counter(r.get("injected_error_type") for _, r in t1 if r.get("variant_type")=="perturbed")
F("INFO", "Error type distribution (perturbed)", dict(dist))

# 17. Validation summary check
vs = report["validation_summary"]
F("INFO", "Validation summary from BUILD_REPORT", vs)

# 18. Field contradictions: perturbed injected_errors type vs injected_error_type
for ln, r in t1:
    if r.get("variant_type") == "perturbed":
        ies = r.get("injected_errors", [])
        if len(ies) != 1:
            F("FAIL", f"perturbed has {len(ies)} errors", r["record_id"])
        if ies and ies[0].get("type") != r.get("injected_error_type"):
            F("FAIL", "type mismatch", r["record_id"])
        if r.get("ground_truth_has_injected_error") is not True:
            F("FAIL", "perturbed gt flag not True", r["record_id"])
for ln, r in t1:
    if r.get("variant_type") == "clean":
        if r.get("injected_errors") != []:
            F("FAIL", "clean has injected_errors", r["record_id"])
        if r.get("ground_truth_has_injected_error") is not False:
            F("FAIL", "clean gt flag not False", r["record_id"])

# write findings
import json as _j
with open(OUT / "phase1_findings.json", "w", encoding="utf-8") as f:
    _j.dump(findings, f, indent=2, ensure_ascii=False)
print(json.dumps(findings, indent=2, ensure_ascii=False)[:4000])
print("TOTAL FINDINGS:", len(findings))
fails = [f for f in findings if f["level"]=="FAIL"]
print("FAILS:", len(fails))
for f in fails:
    print("  FAIL:", f["msg"], f.get("evidence"))