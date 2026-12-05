"""Phase 10 root-cause audit: read-only verification of Claude's findings
against the actual JSON. No dataset modification."""
import json, re, unicodedata
from collections import Counter, defaultdict

V2 = 'data/experiments/ar_fa_translation_2026-12/NIM_AR_REVIEW_2026_01_V2'
t1 = [json.loads(l) for l in open(V2 + '/TRACK1_DATASET.jsonl', encoding='utf-8') if l.strip()]
t2 = [json.loads(l) for l in open(V2 + '/TRACK2_DATASET.jsonl', encoding='utf-8') if l.strip()]
blind = json.load(open(V2 + '/BLIND_REVIEW_PACKAGE_v2.json', encoding='utf-8'))

print('=== COUNTS ===')
print('track1:', len(t1), 'track2:', len(t2))
print('unique sample_ids:', len(set(r['sample_id'] for r in t1 + t2)))
print('variant types:', Counter(r.get('variant_type','T2-baseline') for r in t1 + t2))
print('track2 sample_ids:', len(set(r['sample_id'] for r in t2)))

print('\n=== RECORDS PER SAMPLE ===')
per = Counter()
for r in t1:
    per[r['sample_id']] += 1
print('track1 per-sample:', Counter(per.values()))
print('samples in track1:', len(per))

print('\n=== EXACT DUPLICATE SUMMARY / HEADLINE (within blind) ===')
blind_items = blind['items']
summary_groups = defaultdict(list)
headline_groups = defaultdict(list)
for it in blind_items:
    summary_groups[it['summary_fa'].strip()].append(it['blind_id'])
    headline_groups[it['headline_fa'].strip()].append(it['blind_id'])
print('unique summaries:', len(summary_groups), 'of', len(blind_items))
print('unique headlines:', len(headline_groups), 'of', len(blind_items))
print('headlines appearing >1:', sum(1 for v in headline_groups.values() if len(v) > 1),
      'records involved:', sum(len(v) for v in headline_groups.values() if len(v) > 1))
print('summaries appearing >1:', sum(1 for v in summary_groups.values() if len(v) > 1))

print('\n=== CROSS-RECORD SIMILARITY (same sample_id, TRACK1) ===')
import difflib
by_sample = defaultdict(list)
for r in t1:
    by_sample[r['sample_id']].append(r)
pairs = 0
ge90 = 0
for sid, recs in by_sample.items():
    texts = [r['translation_fa'].get('summary_fa', '') for r in recs]
    for i in range(len(texts)):
        for j in range(i + 1, len(texts)):
            if not texts[i] or not texts[j]:
                continue
            pairs += 1
            ratio = difflib.SequenceMatcher(None, texts[i], texts[j]).ratio()
            if ratio >= 0.90:
                ge90 += 1
print('track1 intra-sample pairs:', pairs, 'ratio>=0.90:', ge90)

print('\n=== CYRILLIC / NON-ARABIC SCRIPTS ===')
def scripts(text):
    s = set()
    for ch in text:
        if ch.isspace() or unicodedata.category(ch).startswith('P'):
            continue
        name = unicodedata.name(ch, '')
        for sc in ('CYRILLIC', 'GREEK', 'HEBREW', 'CJK', 'HANGUL'):
            if sc in name:
                s.add(sc)
    return s
for r in t1 + t2:
    tr = r['translation_fa']
    for field in ('headline_fa', 'summary_fa'):
        txt = tr.get(field, '') or ''
        sc = scripts(txt)
        if sc:
            print(' ', r['record_id'], field, dict(Counter(ch for ch in txt if any(k in unicodedata.name(ch,'') for k in ('CYRILLIC','GREEK','HEBREW','CJK','HANGUL')))))
            print('    snippet:', [w for w in txt.split() if any(k in unicodedata.name(c,'') for c in w for k in ('CYRILLIC',))])

print('\n=== ARABIC HEADLINES (ratio) ===')
def arabic_ratio(text):
    letters = [c for c in text if c.isalpha()]
    if not letters:
        return 0.0
    ar = sum(1 for c in letters if '\u0600' <= c <= '\u06FF' and not ('\u06A9' <= c <= '\u06AF'))
    # simpler: Arabic-only letters set
    ar_set = set('ابتثجحخدذرزسشصضطظعغفقكلمنهويءأإآؤئىة')
    ar = sum(1 for c in letters if c in ar_set)
    return ar / len(letters)
for r in t1:
    if r.get('variant_type','T2-baseline') != 'clean':
        continue
    h = r['translation_fa'].get('headline_fa', '')
    ra = arabic_ratio(h)
    if ra >= 0.6:
        print(' ', r['sample_id'], r['record_id'], 'arabic_ratio=%.2f' % ra, '|', h[:70])

print('\n=== AP ATTRIBUTION ===')
ap_re = re.compile(r'آسوشیتدپرس|أسوشيتد|اسوشیتد|Associated Press', re.I)
for r in t1 + t2:
    tr = r['translation_fa']
    if ap_re.search((tr.get('headline_fa','') or '') + ' ' + (tr.get('summary_fa','') or '')):
        print(' ', r['record_id'], r.get('variant_type','T2-baseline'))

print('\n=== 42-COUNTRY SENTENCE ===')
for r in t1 + t2:
    s = r['translation_fa'].get('summary_fa','') or ''
    if 'توافق تجارت دیجیتال' in s or '۴۲ کشور' in s or '42 کشور' in s:
        print(' ', r['record_id'], r.get('variant_type','T2-baseline'))

print('\n=== SOURCE SUPPORT CHECKS ===')
# does source mention 42 / AP / 1701 / 500 million
for sid in sorted(set(r['sample_id'] for r in t1)):
    recs = [r for r in t1 if r['sample_id']==sid]
    src = recs[0]['source_ar']
    txt = (src.get('title','') or '') + ' ' + (src.get('body','') or '')
    flags = []
    if re.search(r'\b42\b|٤٢|٢٤', txt): flags.append('has42')
    if 'أسوشيتد' in txt or 'اسوشيتد' in txt: flags.append('hasAP')
    if '1701' in txt: flags.append('has1701')
    if '500' in txt: flags.append('has500')
    if flags:
        print(' ', sid, flags)

print('\n=== METADATA CONSISTENCY WITHIN SAMPLE (blind) ===')
# group blind items by arabic_body to find clusters (blind has no sample_id)
body_groups = defaultdict(list)
for it in blind_items:
    body_groups[it['arabic_body'].strip()].append(it)
multi = {k:v for k,v in body_groups.items() if len(v) > 1}
print('distinct arabic_body groups:', len(body_groups), 'multi-member groups:', len(multi))
for k,v in multi.items():
    imps = set(x['importance'] for x in v)
    cats = set(tuple(x['categories']) for x in v)
    if len(imps) > 1 or len(cats) > 1:
        print('  group size %d: importance=%s categories=%s' % (len(v), imps, cats))
