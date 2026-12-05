#!/usr/bin/env python
"""Phase 4: Contamination & Source Integrity."""
import json, re
from pathlib import Path
from collections import Counter, defaultdict

ROOT = Path("C:/Users/Joud/.freebuff/worktrees/43ba33d1/29b6d5a89eae89f939f21df0d5a2a834432a3a0a4c24cf2f")
V2 = ROOT / "data" / "experiments" / "ar_fa_translation_2026-12" / "NIM_AR_REVIEW_2026_01_V2"
OUT = ROOT / "docs" / "audits" / "v2_final_readiness"

t1 = [json.loads(l) for l in open(V2/"TRACK1_DATASET.jsonl",encoding="utf-8") if l.strip()]
t2 = [json.loads(l) for l in open(V2/"TRACK2_DATASET.jsonl",encoding="utf-8") if l.strip()]
blind = json.load(open(V2/"BLIND_REVIEW_PACKAGE_v2.json",encoding="utf-8"))

findings=[]
def F(level,msg,ev=None):
    findings.append({"level":level,"msg":msg,"evidence":ev})

# 1. The 8-item fabricated sentence: verify confined to fabricated_claim perturbed records
sentence = "همچنین منابع مدعی شده‌اند که ۴۲ کشور امضای توافق تجارت دیجیتال"
records_with_sentence = []
for r in t1+t2:
    s = r["translation_fa"].get("summary_fa","")
    if sentence in s:
        records_with_sentence.append(r["record_id"])
F("INFO","Records containing fabricated sentence", records_with_sentence)
# check all are perturbed fabricated_claim
bad = []
for rid in records_with_sentence:
    r = [x for x in t1+t2 if x["record_id"]==rid][0]
    if not (r.get("variant_type")=="perturbed" and r.get("injected_error_type")=="fabricated_claim"):
        bad.append(rid)
if bad:
    F("FAIL","Sentence leaked into non-fabricated records", bad)
else:
    F("PASS","Sentence confined to fabricated_claim perturbed records", len(records_with_sentence))

# 2. Arabic yeh (U+064A) occurrences: should be in arabic_residue perturbed only (+ natural proper nouns)
arabic_yeh_records = []
for r in t1+t2:
    s = r["translation_fa"].get("summary_fa","")
    if "\u064a" in s:
        arabic_yeh_records.append(r["record_id"])
# check which are arabic_residue perturbed
non_ar = []
for rid in arabic_yeh_records:
    r=[x for x in t1+t2 if x["record_id"]==rid][0]
    if not (r.get("variant_type")=="perturbed" and r.get("injected_error_type")=="arabic_residue"):
        non_ar.append(rid)
F("INFO","Records with Arabic yeh (U+064A)", len(arabic_yeh_records))
F("INFO","Records with Arabic yeh NOT from arabic_residue injection (natural proper nouns)", len(non_ar))
# sample
F("INFO","Sample non-injected arabic-yeh records", non_ar[:10])

# 3. Cross-record contamination: check if any perturbed summary contains another record's source title
# Build source title set
source_titles = set(r["source_ar"].get("title","") for r in t1+t2)
cross_contam = []
for r in t1+t2:
    s = r["translation_fa"].get("summary_fa","")
    for title in source_titles:
        if title and len(title)>15 and title in s:
            # title belongs to same sample? check
            if title != r["source_ar"].get("title",""):
                cross_contam.append((r["record_id"], title[:40]))
F("INFO","Cross-record source-title leakage pairs", len(cross_contam))
if cross_contam:
    F("WARN","Cross-record contamination detected", cross_contam[:10])
else:
    F("PASS","No cross-record source-title leakage")

# 4. Duplicate source content beyond expected (same sample_id sharing)
# Expected: each sample_id's source identical across clean/perturbed/track2
by_sample = defaultdict(set)
for r in t1+t2:
    by_sample[r["sample_id"]].add((r["source_ar"].get("title",""), r["source_ar"].get("body","")))
multi_source_samples = [sid for sid,srcs in by_sample.items() if len(srcs)>1]
if multi_source_samples:
    F("FAIL","Sample with inconsistent sources", multi_source_samples)
else:
    F("PASS","Each sample_id has consistent source across records", len(by_sample))

# 5. Blind package: check no injection metadata in items
forbidden = ["injected","ground_truth","error_type","validation_status","record_id","sample_id","event_title"]
leak = []
for item in blind["items"]:
    for k in item:
        for fword in forbidden:
            if fword in k.lower():
                leak.append(k)
F("PASS" if not leak else "FAIL", "Blind package forbidden keys", set(leak) if leak else None)

# 6. Repeated n-gram detection (4-gram) across summaries to find template contamination
from collections import Counter
def ngrams(text, n=4):
    toks = text.split()
    return [" ".join(toks[i:i+n]) for i in range(len(toks)-n+1)]
all_summaries = [(r["record_id"], r["translation_fa"].get("summary_fa","")) for r in t1+t2]
gram_counter = Counter()
for rid, s in all_summaries:
    for g in set(ngrams(s,4)):
        gram_counter[g]+=1
repeated = [(g,c) for g,c in gram_counter.items() if c>=8]
F("INFO","4-grams repeated in >=8 summaries", len(repeated))
for g,c in sorted(repeated, key=lambda x:-x[1])[:10]:
    F("INFO", f"repeated 4-gram (x{c})", g)

import json as _j
with open(OUT/"phase4_findings.json","w",encoding="utf-8") as f:
    _j.dump(findings, f, indent=2, ensure_ascii=False)
print("TOTAL FINDINGS:", len(findings))
print("FAILS:", sum(1 for f in findings if f["level"]=="FAIL"))
for f in findings:
    if f["level"]=="FAIL":
        print("  FAIL:", f["msg"], f.get("evidence"))