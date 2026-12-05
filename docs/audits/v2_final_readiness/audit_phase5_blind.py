#!/usr/bin/env python
"""Phase 5: Blind Integrity & Leakage Audit."""
import json, re, hashlib
from pathlib import Path

ROOT = Path("C:/Users/Joud/.freebuff/worktrees/43ba33d1/29b6d5a89eae89f939f21df0d5a2a834432a3a0a4c24cf2f")
V2 = ROOT / "data" / "experiments" / "ar_fa_translation_2026-12" / "NIM_AR_REVIEW_2026_01_V2"
OUT = ROOT / "docs" / "audits" / "v2_final_readiness"

blind = json.load(open(V2/"BLIND_REVIEW_PACKAGE_v2.json",encoding="utf-8"))
t1 = [json.loads(l) for l in open(V2/"TRACK1_DATASET.jsonl",encoding="utf-8") if l.strip()]
t2 = [json.loads(l) for l in open(V2/"TRACK2_DATASET.jsonl",encoding="utf-8") if l.strip()]
report = json.load(open(V2/"BUILD_REPORT.json",encoding="utf-8"))

findings=[]
def F(level,msg,ev=None):
    findings.append({"level":level,"msg":msg,"evidence":ev})

# 1. Blind ID format: should be V2-<8 hex>, no sample info
import re as _re
bad_ids=[]
for item in blind["items"]:
    bid = item["blind_id"]
    if not _re.fullmatch(r"V2-[0-9a-f]{8}", bid):
        bad_ids.append(bid)
F("PASS" if not bad_ids else "FAIL", "Blind ID format (V2-xxxxxxxx)", bad_ids if bad_ids else len(blind["items"]))

# 2. No confidential filenames referenced in public files
conf_names = ["ANSWER_KEY_v2","BLIND_ID_MAPPING_v2","BUILD_REPORT_CONFIDENTIAL"]
for fname in ["BUILD_REPORT.json","TRACK1_DATASET.jsonl","TRACK2_DATASET.jsonl","BLIND_REVIEW_PACKAGE_v2.json"]:
    content = (V2/fname).read_text(encoding="utf-8")
    leaks = [cn for cn in conf_names if cn in content]
    if leaks:
        F("FAIL", f"Confidential filename in {fname}", leaks)
    else:
        F("PASS", f"No confidential filename in {fname}")

# 3. No record_id/sample_id in blind package (already checked, re-verify recursively)
def has_key(obj, keys):
    found=set()
    if isinstance(obj, dict):
        for k,v in obj.items():
            if k.lower() in [x.lower() for x in keys]:
                found.add(k)
            found |= has_key(v, keys)
    elif isinstance(obj, list):
        for i in obj:
            found |= has_key(i, keys)
    return found
leaked_keys = has_key(blind, ["record_id","sample_id","injected","ground_truth","error_type","validation_status","verification_status","event_title"])
F("PASS" if not leaked_keys else "FAIL", "Blind package leaked keys", leaked_keys if leaked_keys else None)

# 4. Check public files don't contain seeds/mappings
for fname in ["BUILD_REPORT.json","TRACK1_DATASET.jsonl","TRACK2_DATASET.jsonl"]:
    content = (V2/fname).read_text(encoding="utf-8").lower()
    for suspect in ["random_seed","shuffle_seed","blind_id","mapping"]:
        if suspect in content:
            F("WARN", f"'{suspect}' found in {fname}")
            break
    else:
        F("PASS", f"No seed/mapping keywords in {fname}")

# 5. BUILD_REPORT doesn't contain claim_triples or skip details with sensitive data
report_keys = set(report.keys())
F("INFO","BUILD_REPORT top-level keys", sorted(report_keys))
if "claim_triples" in report or "skip_details" in report:
    F("FAIL","Confidential data in public BUILD_REPORT")
else:
    F("PASS","BUILD_REPORT has no confidential sections")

# 6. Check blind package items have no description of injection types
for item in blind["items"]:
    txt = json.dumps(item, ensure_ascii=False).lower()
    for kw in ["fabricated","injected","perturbed","mismatch","drift","residue","attribution"]:
        if kw in txt:
            F("FAIL", f"Injection keyword '{kw}' in blind item", item["blind_id"])
            break

# 7. Verify no two blind items share identical (title+body) that could link
# (already covered by source consistency)

# 8. Check metadata: experiment_id consistent
F("INFO","experiment_id in blind", blind.get("experiment_id"))
F("INFO","experiment_id in report", report.get("experiment_id"))

import json as _j
with open(OUT/"phase5_findings.json","w",encoding="utf-8") as f:
    _j.dump(findings, f, indent=2, ensure_ascii=False)
print("TOTAL FINDINGS:", len(findings))
print("FAILS:", sum(1 for f in findings if f["level"]=="FAIL"))
for f in findings:
    if f["level"]=="FAIL":
        print("  FAIL:", f["msg"], f.get("evidence"))