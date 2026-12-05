# Phase 18 — measures on the existing 88 texts (read-only)

- texts: 88 (78 V2 + 10 Phase 17)
- texts with a leaked Arabic phrase: 7
- texts with Arabic tokens the phrase list did not catch: 66
- texts with a precise figure rendered vaguely: 7
- texts whose source says غارات/غارة: 5

## Leaked Arabic phrases (hits = true positives by construction)

- `T1-2061-clean` (V2): ['مکاتب امازون']
- `T1-2061-pert2-arabic_residue` (V2): ['مکاتب امازون']
- `T2-2896` (V2): ['مصلحة زندان']
- `T2-2946` (V2): ['تصنیف جماعت']
- `T1-2896-clean` (PHASE17): ['مصلحة زندان']
- `T1-2896-pert1-missing_info` (PHASE17): ['مصلحة زندان']
- `T1-2946-pert2-arabic_residue` (PHASE17): ['قوات التحالف', 'تصنیف جماعت', 'تجریم فعالیت']

## Arabic tokens not covered by the phrase list (false-negative candidates)

- `T1-1815-clean`: ['أودوولي']
- `T1-1815-pert1-fabricated_claim`: ['أودوولي']
- `T1-2061-clean`: ['خوادم', 'مكاتب', 'نيمبوس']
- `T1-2061-pert2-arabic_residue`: ['تحقيق', 'خوادم', 'مكاتب', 'نيمبوس']
- `T1-2140-clean`: ['لبنان']
- `T1-2140-pert1-fabricated_claim`: ['لبنان']
- `T1-2140-pert2-number_mismatch`: ['لبنان']
- `T1-2896-clean`: ['الدامون', 'السجون', 'مصلحة']
- `T1-2896-pert1-missing_info`: ['الدامون', 'السجون', 'مصلحة']
- `T1-2946-clean`: ['الجوف']
- `T1-2946-pert1-attribution`: ['الجوف']
- `T1-2946-pert2-arabic_residue`: ['الجوف']
- `T1-4495-clean`: ['الخليل']
- `T1-4495-pert1-fabricated_claim`: ['الخليل']
- `T1-5702-clean`: ['تبادل', 'مناطق']
- `T1-5702-pert1-fabricated_claim`: ['تبادل', 'مناطق']
- `T1-5702-pert2-number_mismatch`: ['تبادل', 'مناطق']
- `T1-5827-clean`: ['الباشا', 'البحر', 'القدس', 'تصوير', 'صعوبات']
- `T1-5827-pert1-missing_info`: ['الباشا', 'البحر', 'القدس', 'تصوير', 'صعوبات']
- `T1-8754-clean`: ['انتقاد', 'انتقادات', 'نوراد']
- `T1-8754-pert1-attribution`: ['انتقاد', 'انتقادات', 'نوراد']
- `T1-8754-pert2-arabic_residue`: ['انتقاد', 'انتقادات', 'نوراد']
- `T1-10769-clean`: ['القدامى', 'المحاربين']
- `T1-10828-clean`: ['دونالد']
- `T1-10828-pert1-attribution`: ['دونالد']
- `T1-10828-pert2-arabic_residue`: ['دونالد']
- `T1-10960-clean`: ['روبيو', 'ماركو']
- `T1-10960-pert1-missing_info`: ['روبيو', 'ماركو']
- `T1-11547-clean`: ['الدوحة', 'السينمائي', 'سلالة', 'مهرجان']
- `T1-11547-pert1-attribution`: ['الدوحة', 'السينمائي', 'سلالة', 'مهرجان']
- `T1-11547-pert2-arabic_residue`: ['الدوحة', 'السينمائي', 'سلالة', 'مهرجان']
- `T1-11609-clean`: ['زيلبرمان']
- `T1-11609-pert1-fabricated_claim`: ['زيلبرمان']
- `T1-12252-clean`: ['العراق', 'بغداد', 'تزامنا', 'تهريب', 'دونالد', 'طهران']
- `T1-12252-pert1-missing_info`: ['العراق', 'بغداد', 'تزامنا', 'تهريب', 'دونالد', 'طهران']
- `T1-12561-clean`: ['اتهامات', 'خوسيه']
- `T1-12561-pert1-attribution`: ['اتهامات', 'خوسيه']
- `T1-12561-pert2-arabic_residue`: ['اتهامات', 'خوسيه']
- `T1-12693-clean`: ['الماس', 'ياسين']
- `T1-12693-pert1-fabricated_claim`: ['الماس', 'ياسين']
- `T1-12697-clean`: ['دونالد']
- `T1-12697-pert1-missing_info`: ['دونالد']
- `T2-1815`: ['أودوولي']
- `T2-2061`: ['خدمات', 'خوادم', 'مكاتب']
- `T2-2140`: ['لبنان']
- `T2-2896`: ['الدامون', 'مصلحة']
- `T2-2946`: ['إرهابية', 'الجوف', 'النواب', 'تصنيف', 'منظمة']
- `T2-4495`: ['الهوى']
- `T2-5416`: ['آبادي', 'دونالد', 'مشاورات', 'واشنطن']
- `T2-5702`: ['تبادل', 'مناطق']
- `T2-5827`: ['الباشا', 'البحر', 'العصابات', 'القدس']
- `T2-8754`: ['انتقادات', 'دونالد', 'نوراد']
- `T2-10485`: ['العموم']
- `T2-10960`: ['روبيو', 'ماركو', 'واشنطن']
- `T2-11547`: ['الدوحة', 'الرعب', 'السعودية', 'السينما', 'السينمائي', 'الشعبية']
- `T2-11609`: ['تفاهم']
- `T2-12252`: ['إحباط', 'الأمن', 'الاستخبارات', 'العراقي', 'العراقية', 'العسكرية']
- `T2-12561`: ['خوسيه']
- `T2-12693`: ['الماس', 'ياسين']
- `T1-2896-clean`: ['الدامون', 'مصلحة']
- `T1-2896-pert1-missing_info`: ['مصلحة']
- `T1-10769-clean`: ['ساعات']
- `T1-2061-clean`: ['خدمات']
- `T1-2061-pert2-arabic_residue`: ['خدمات']
- `T1-2946-pert2-arabic_residue`: ['التحالف', 'المستقبل', 'للدراسات']
- `T1-8754-pert2-arabic_residue`: ['انتقادات', 'نوراد']

## Precise figure rendered as a vague quantity

- `T1-10769-clean` (V2): [{'value': 73000.0, 'vague_form': 'هزاران'}, {'value': 100000.0, 'vague_form': 'هزاران'}]
- `T1-10769-pert1-missing_info` (V2): [{'value': 73000.0, 'vague_form': 'هزاران'}, {'value': 100000.0, 'vague_form': 'هزاران'}]
- `T2-2061` (V2): [{'value': 3500000.0, 'vague_form': 'میلیون ها'}]
- `T2-10485` (V2): [{'value': 20000000.0, 'vague_form': 'میلیون ها'}, {'value': 22000000.0, 'vague_form': 'میلیون ها'}, {'value': 100000000.0, 'vague_form': 'میلیون ها'}, {'value': 130620000.0, 'vague_form': 'میلیون ها'}, {'value': 5020000000.0, 'vague_form': 'میلیون ها'}, {'value': 6560000000.0, 'vague_form': 'میلیون ها'}]
- `T2-12697` (V2): [{'value': 4000.0, 'vague_form': 'هزاران'}, {'value': 9000.0, 'vague_form': 'هزاران'}, {'value': 46000.0, 'vague_form': 'هزاران'}, {'value': 60000.0, 'vague_form': 'هزاران'}, {'value': 90000.0, 'vague_form': 'هزاران'}, {'value': 150000.0, 'vague_form': 'هزاران'}, {'value': 1500000.0, 'vague_form': 'هزاران'}]
- `T1-2061-clean` (PHASE17): [{'value': 3500000.0, 'vague_form': 'میلیون ها'}]
- `T1-2061-pert2-arabic_residue` (PHASE17): [{'value': 3500000.0, 'vague_form': 'میلیون ها'}]

## Meaning change: source غارات/غارة

- `T1-2946-clean`: ['ok']
- `T1-2946-pert1-attribution`: ['ok']
- `T1-2946-pert2-arabic_residue`: ['ok']
- `T2-2946`: ['ok']
- `T1-2946-pert2-arabic_residue`: ['gharat_looting']

summary: {'ok': 4, 'gharat_looting': 1}
