#!/usr/bin/env python
"""Phase 6: Test Coverage & Reproducibility."""
import json, subprocess, sys, hashlib
from pathlib import Path

ROOT = Path("C:/Users/Joud/.freebuff/worktrees/43ba33d1/29b6d5a89eae89f939f21df0d5a2a834432a3a0a4c24cf2f")
V2 = ROOT / "data" / "experiments" / "ar_fa_translation_2026-12" / "NIM_AR_REVIEW_2026_01_V2"
OUT = ROOT / "docs" / "audits" / "v2_final_readiness"

findings=[]
def F(level,msg,ev=None):
    findings.append({"level":level,"msg":msg,"evidence":ev})

# 1. Run tests
r = subprocess.run([sys.executable, str(V2/"test_v2_modules.py")], capture_output=True, text=True, cwd=str(V2))
F("PASS" if r.returncode==0 else "FAIL", "test_v2_modules.py exit code", r.returncode)
# parse pass/fail from output
import re
m = re.search(r"Total: (\d+) \| Passed: (\d+) \| Failed: (\d+)", r.stdout)
if m:
    F("INFO","Unit+rollback tests", {"total":m.group(1),"passed":m.group(2),"failed":m.group(3)})

# 2. Run validator twice, compare
r1 = subprocess.run([sys.executable, str(V2/"validate_injection_v2.py"), str(V2/"TRACK1_DATASET.jsonl"), str(V2/"TRACK2_DATASET.jsonl")], capture_output=True, text=True)
r2 = subprocess.run([sys.executable, str(V2/"validate_injection_v2.py"), str(V2/"TRACK1_DATASET.jsonl"), str(V2/"TRACK2_DATASET.jsonl")], capture_output=True, text=True)
F("PASS" if r1.stdout==r2.stdout else "FAIL", "Validator reproducibility (identical output)", r1.returncode)
F("PASS" if r1.returncode==0 else "FAIL", "Validator exit code 0", r1.returncode)

# 3. Run audit_v1_integrity
r3 = subprocess.run([sys.executable, str(V2/"audit_v1_integrity.py")], capture_output=True, text=True, cwd=str(V2))
F("PASS" if r3.returncode==0 else "FAIL", "audit_v1_integrity exit code", r3.returncode)
# check status
try:
    d = json.loads(r3.stdout)
    F("INFO","v1 integrity status", d.get("status"))
except Exception as e:
    F("WARN","Could not parse audit output", str(e))

# 4. Test coverage analysis: list tested functions
import ast
src = (V2/"test_v2_modules.py").read_text(encoding="utf-8")
# find references to bd. and vi.
bd_calls = sorted(set(re.findall(r"bd\.(\w+)", src)))
vi_calls = sorted(set(re.findall(r"vi\.(\w+)", src)))
F("INFO","build_datasets_v2 functions referenced in tests", bd_calls)
F("INFO","validate_injection_v2 functions referenced in tests", vi_calls)

# all public functions in build module
import importlib.util
spec = importlib.util.spec_from_file_location("bd", V2/"build_datasets_v2.py")
bd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bd)
all_funcs = [f for f in dir(bd) if not f.startswith("__") and callable(getattr(bd,f))]
untested = [f for f in all_funcs if f not in bd_calls and f not in ("sha256_file","parse_translation","acquire_lock","release_lock","build","publish_with_rollback")]
# filter out classes/helpers not relevant
F("INFO","build module public funcs", all_funcs)
F("INFO","build module funcs not directly tested", untested)

# 5. Negative tests present?
negative_keywords = ["skip","bad","invalid","empty","missing","not in","wrong","fail","error"]
neg_count = sum(1 for kw in negative_keywords if kw.lower() in src.lower())
F("INFO","Negative-test keyword presence", neg_count)

# 6. SHA-256 check protected files unchanged (recompute)
protected = {
 "TRACK1_DATASET.jsonl": "11497cd359bd28928dcd74a815ad019f1eef631029433be9a84bf1d4461bec86",
 "TRACK2_DATASET.jsonl": "2adc3fe1c3fd2ca91505d2a6229f90be1a81c74a61cc8ba06f88798415fb93c9",
 "BLIND_REVIEW_PACKAGE_v2.json": "a8a59c5e235aae3a9b0c43fc7ed11c41ec60340cde0af977c124c978bf0c832f",
 "BUILD_REPORT.json": "9f67890808a15ad1738930b4328856161277a7bbd685f52dd164143dbed1b6af",
 "audit_v1_integrity.py": "60c589354654bf6d005e07b5742e883f1d9cba301533387722f320290ffd9542",
 "validate_injection_v2.py": "af92e8d6a01661c400bdacd514af7031a84a76ea4a6fbcf882f30fe5acb3f7f2",
 "build_datasets_v2.py": "bb5956f589a06b9a6fb26c8c88d50720ce3995b4f63989eb0e09fa5e0fc0c6fa",
 "test_v2_modules.py": "f85459948cca088a0febd4d40c6057f1ec27ffe78afcd9d7770a15915712abe8",
}
sha_ok = True
for fn, expected in protected.items():
    actual = hashlib.sha256((V2/fn).read_bytes()).hexdigest()
    if actual != expected:
        sha_ok = False
        F("FAIL", f"SHA-256 mismatch for {fn}", {"expected":expected,"actual":actual})
if sha_ok:
    F("PASS", "All protected file SHA-256 unchanged", len(protected))

import json as _j
with open(OUT/"phase6_findings.json","w",encoding="utf-8") as f:
    _j.dump(findings, f, indent=2, ensure_ascii=False)
print("TOTAL FINDINGS:", len(findings))
print("FAILS:", sum(1 for f in findings if f["level"]=="FAIL"))
for f in findings:
    if f["level"]=="FAIL":
        print("  FAIL:", f["msg"], f.get("evidence"))