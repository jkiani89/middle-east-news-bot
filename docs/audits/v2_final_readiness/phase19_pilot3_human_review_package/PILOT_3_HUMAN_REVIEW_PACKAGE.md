# Phase 19 — Pilot 3 Human Review Package (Independent Delivery)

**Package type:** Human Review Package (independent, non-destructive)  
**Phase:** Phase 19 — Pilot 3  
**Evidence status (all samples):** `summary_only`  
**Number of samples:** 9  
**Reviewer role:** Independent human adjudicator  
**Blind integrity:** No machine labels, no AI labels, no machine confidence, no record IDs, no fact IDs, no confidential mapping, no answer key included.  
**Source handling:** Read-only. No original file modified. No external retrieval performed.

---

## 1. Purpose

This package is prepared for independent human adjudication of 9 blind samples (B3-01 … B3-09) from Pilot 3. Each sample pairs an Arabic source title and source fact excerpt with the available Persian text (headline + summary). The human reviewer must judge, for the single source fact provided, whether it is preserved in the available Persian text.

This package is the **only** content the reviewer should use. It contains no machine labels, no AI rationale, no expected answers, and no confidential identifiers.

## 2. Global evidence policy (applies to ALL 9 samples)

- The only Persian text available in the repository for these samples is the **headline + summary**. No full article is stored. No external retrieval was performed.
- Therefore, for every sample, `evidence_status = summary_only`. This is stated per sample and is not a per-sample judgment.
- Absence of a detail in the summary does **not**, by itself, prove omission. The reviewer must not infer content of a (non-available) full article.
- The reviewer must not guess absent information. Where a decision depends on information not present in the available text, the appropriate label is `not_judgable` with an explicit reason.
- The reviewer's decision is final for the human side. The agent has not produced any human label.

## 3. Allowed human labels

- `preserved` — the core fact is present in the Persian text with matching anchors.
- `partially_preserved` — the core event is preserved but one or more important dimensions are missing or changed; the preserved part must be citable.
- `omitted` — only after a complete search of all available Persian text, no recognizable counterpart of the fact exists.
- `contradicted` — only with positive evidence of conflict between the fact and the Persian text.
- `not_judgable` — a valid decision depends on information not available in the evidence.

## 4. General adjudication rules

1. Judge against the Arabic source and the available Persian text **only**.
2. Search the full available Persian text (headline + all summary paragraphs) before deciding.
3. `not_judgable` is allowed and expected for some samples; it is not a failure.
4. Missing detail alone is not proof of omission.
5. Missing information alone is not contradiction.
6. Do not hypothesize about the content of a full article.
7. Record uncertainty explicitly.
8. Quote supporting Persian text when available.
9. One label per sample (the single fact provided).

## 5. How to record your answer

Use the companion blank template file:

`PILOT_3_HUMAN_REVIEW_BLANK_TEMPLATE.json`

For each sample record:

- `blind_id` (required) — already filled.
- `human_label` (required) — one of the five allowed labels.
- `human_rationale` (required) — your reasoning, citing the Persian text.
- `evidence_status` (required) — must remain `summary_only` for all samples.
- `reviewer_id` (required) — your identifier.
- `review_timestamp` (required) — ISO-8601 UTC.
- `preserved_dimensions` (optional) — list of dimensions found preserved.
- `missing_dimensions` (optional) — list of dimensions not found (without implying omission of the full article).
- `changed_dimensions` (optional) — list of dimensions that differ.
- `contradictory_dimensions` (optional) — list of dimensions with positive conflict.
- `supporting_persian_quotes` (optional) — quotes from the Persian text.
- `confidence` (optional) — your confidence (e.g., high/medium/low).
- `not_judgable_reason` (optional) — required if label is `not_judgable`.

Do not modify any other file. Do not add labels for samples not in this package.

## 6. Samples

---

### Sample 1 — B3-01

**blind_id:** B3-01  
**source_title:** بإمكانيات معدومة.. غزة تستنفر لمواجهة منخفض جوي جديد

**source_fact_excerpt (Arabic):**
> وتتقاطع معطيات المكتب الحكومي مع تأكيدات سابقة للأمم المتحدة، حيث أشار فرحان حق، نائب المتحدث باسم الأمين العام، في 12 نوفمبر/تشرين الثاني الجاري، إلى وجود أكثر من 150 ألف خيمة جاهزة بانتظار الموافقات والتصاريح الإسرائيلية لإدخالها إلى القطاع.

**persian_headline:**
> اعلام آماده‌باش دولت در غزه برای مقابله با طوفان و کمبود شدید تجهیزات امدادی

**persian_summary (full available Persian text):**
> دفتر اطلاع‌رسانی دولتی در نوار غزه از اعلام حالت آماده‌باش کامل برای مقابله با پیامدهای سامانه بارشی پیش‌رو خبر داد و اعلام کرد که از ابتدای نوامبر تنها ۹۳ کامیون حامل چادر و تجهیزات زمستانی وارد این منطقه شده است. به ادعای این دفتر، این آمار در تضاد با ادعای وزارت امور خارجه اسرائیل درباره ورود مقادیر انبوهی از تجهیزات پناهگاهی است.
>
> همچنین، سازمان ملل متحد پیش‌تر تأکید کرده بود که بیش از ۱۵۰ هزار چادر آماده در انتظار دریافت مجوزهای ورود به غزه هستند. این نهاد دولتی در غزه نسبت به خطرات جدی سامانه بارشی جدید و باران‌های سیل‌آسا در سایه تخریب گسترده زیرساخت‌ها و شبکه‌های زهکشی هشدار داد.

**evidence_status:** `summary_only`

**evidence limitation note:** Only headline + summary are available; no full article is stored in the repository. The reviewer must not infer content of a full article. Attribution to Farhan Haq and the date 12 November may or may not appear beyond the summary; this cannot be determined from available evidence.

**sample-specific adjudication guidance (neutral):**
The source fact concerns the United Nations and more than 150,000 tents awaiting Israeli authorization for entry into Gaza, with attribution to Farhan Haq, deputy spokesperson for the Secretary-General, on 12 November. The available Persian text visibly contains the UN and the more-than-150,000-tents element. The date 12 November and the Farhan Haq attribution are not visible in the available Persian text. The reviewer should decide, based solely on the available text, whether the core fact is preserved, partially preserved, omitted, contradicted, or not judgable. Missing details alone do not establish omission.

---

### Sample 2 — B3-02

**blind_id:** B3-02  
**source_title:** قفزة أسعار الطاقة في بريطانيا تثقل كاهل الأسر وتختبر دعم الحكومة

**source_fact_excerpt (Arabic):**
> وحسب أوفجيم، يرفع القرار الفاتورة السنوية المقدّرة للأسرة التي تستهلك كميات نموذجية من الغاز والكهرباء وتسدد بالخصم المباشر من 1723 جنيها إسترلينيا (2251 دولارا) إلى 2166 جنيها إسترلينيا (2829 دولارا)، ويسري السقف حتى نهاية مارس/آذار في إنجلترا وإسكتلندا وويلز، ويحدد الحد الأقصى لسعر الوحدة والرسوم الثابتة في التعرفات الافتراضية، فيما تتوقف الفاتورة الفعلية على الاستهلاك.

**persian_headline:**
> افزایش قیمت انرژی در بریتانیا و واکنش مجلس عوام به حمایت‌های دولتی

**persian_summary (full available Persian text):**
> به گزارش الجزیره، هیئت تنظیم مقررات انرژی بریتانیا (أوفجیم) از افزایش ۲۶ درصدی سقف فواتیر گاز و برق از مطلع ژانویه ۲۰۲۷ خبر داد که موجی از انتقادات و بحث‌ها را درباره کفایت حمایت‌های دولتی در مجلس عوام برانگیخت. این افزایش که به دلیل رشد قیمت جهانی گاز پس از جنگ در خاورمیانه رخ داده، حدود ۲۲ میلیون خانوار را تحت تأثیر قرار داده و نهادهای مدنی را نسبت به ناتوانی خانواده‌ها در پرداخت هزینه‌های گرمایشی نگران کرده است. نخست‌وزیر بریتانیا از بسته‌های حمایتی دولت دفاع کرد، در حالی که احزاب مخالف و نهادهای اقتصادی خواستار اقدامات بیشتری برای کاهش فشار بر اقشار آسیب‌پذیر و بنگاه‌های تجاری شدند.

**evidence_status:** `summary_only`

**evidence limitation note:** Only headline + summary are available; no full article is stored. The summary does not contain the Ofgem price-cap figures (annual bill amounts, unit price, standing charges, regional scope to end of March). Whether these figures appear elsewhere cannot be determined from available evidence.

**sample-specific adjudication guidance (neutral):**
The source fact concerns an Ofgem price-cap increase with specific annual bill amounts (1,723 → 2,166 GBP), unit price and standing charges, and regional scope (England, Scotland, Wales) until end of March. The available Persian text visibly contains the Ofgem regulator and a 26% cap increase from January 2027. The precise Ofgem figures and cap details are not visible in the available Persian text. The reviewer should decide, based solely on available text, and must not infer whether the full article contains them. A decision that depends on the unavailable figures may be `not_judgable`.

---

### Sample 3 — B3-03

**blind_id:** B3-03  
**source_title:** تأهب للاحتياط وقدماء المحاربين وطائرات بالملاجئ.. لماذا تستعد بريطانيا للحرب؟

**source_fact_excerpt (Arabic):**
> وذكرت صحيفة تلغراف -في تقرير لمحررة شؤون الدفاع دانيل شيريدان- أن الرسائل الموقعة من رؤساء فروع القوات المسلحة الثلاثة دعت العسكريين السابقين إلى تحديث بيانات الاتصال ومعلومات الوظائف والمهارات التي اكتسبوها بعد مغادرة الخدمة.

**persian_headline:**
> آمادگی نظامی بریتانیا؛ استدعای احتمالی نیروهای ذخیره و تحصین پایگاه‌ها در برابر تهدیدات امنیتی

**persian_summary (full available Persian text):**
> مقامات بریتانیایی از جمله وزارت دفاع و وزیر شؤون المحاربين القدامى (وزیر امور کهنه‌سربازان) از اتخاذ تدابیر جدید برای افزایش آمادگی دفاعی کشور خبر دادند. این اقدامات شامل ارسال نامه به هزاران نفر از نیروهای ذخیره استراتژیک برای به‌روزرسانی اطلاعات، و همچنین آغاز انتقال هواپیماهای نظامی به پناهگاه‌های محصنه به دلیل نگرانی از حملات پهپادی است.
>
> به ادعای گزارش‌های رسانه‌ای و هشدار مقامات اطلاعاتی، این تغییرات واکنشی به افزایش تنش‌ها و خطرات ناشی از جنگ‌های هجбри و فعالیت‌های منسوب به روسیه در اروپا است. با این حال، مقامات تأکید کرده‌اند که این اقدامات جنبه پیشگیرانه داشته و به معنای آمادگی برای تهاجم نظامی قریب‌الوقوع نیست.

**evidence_status:** `summary_only`

**evidence limitation note:** Only headline + summary are available; no full article is stored. The summary mentions updating information but does not explicitly identify the heads of the three armed services as signatories, nor employment/skills after leaving service. Whether these appear elsewhere cannot be determined from available evidence.

**sample-specific adjudication guidance (neutral):**
The source fact concerns letters signed by the heads of the three armed services branches, asking former military personnel to update contact details, job information and post-service skills. The available Persian text visibly contains sending letters to thousands of strategic reserve personnel to update information, plus moving military aircraft to hardened shelters. The signatories' identity and the post-service skills/employment details are not visible in the available Persian text. The reviewer should decide based solely on available text and must not infer whether the full article contains them.

---

### Sample 4 — B3-04

**blind_id:** B3-04  
**source_title:** "مهمة صعبة".. رئيسة الاتحاد النرويجي تكشف حسابات الإطاحة بإنفانتينو من رئاسة الفيفا

**source_fact_excerpt (Arabic):**
> وقالت كلافينيس، المعروفة بانتقاداتها المتكررة لسياسات إنفانتينو، اليوم الخميس، خلال لقاء مع صحفيين أجانب في العاصمة أوسلو، إن رئيس الفيفا الحالي يحظى بدعم واسع من اتحادات قارية عدة، ما يجعل منافسته مهمة معقدة، وفق ما نقلته وكالة الصحافة الفرنسية (أ ف ب) في تقرير نشره موقع "يوروسبورت" يوم 26 نوفمبر/تشرين الثاني 2026.

**persian_headline:**
> رئیس فدراسیون فوتبال نروژ: برکناری اینفانتینو از ریاست فیفا دشوار است

**persian_summary (full available Persian text):**
> به گزارش الجزیره عربی، لیزه کلافینیس، رئیس فدراسیون فوتبال نروژ، در نشست با خبرنگاران در اسلو اعلام کرد که تلاش برای برکناری جیانی اینفانتینو از ریاست فدراسیون بین‌المللی فوتبال (فیفا) با توجه به حمایت گسترده قاره‌ای از وی، ماموریتی دشوار به شمار می‌رود. با این حال، وی با اشاره به رای‌گیری مخفی اتحادیه‌های ملی، تأکید کرد که رقابت برای انتخابات مارس ۲۰۲۷ همچنان باز است.
>
> اینفانتینو در این انتخابات با فیلیپ دیالو، رئیس فدراسیون فرانسه، و کوزو تاشیما، رئیس فخری فدراسیون ژاپن، رقابت می‌کند. دیالو از حمایت یوفا برخوردار است، در حالی که اینفانتینو از سوی اتحادیه‌های فوتبال در آفریقا، آسیا و آمریکای جنوبی حمایت می‌شود. کلافینیس از منتقدان عملکرد اینفانتینو است و پیش‌تر خواستار استعفای وی به دلیل مناقشات پیرامون جام جهانی ۲۰۲۶ و اعطای جایزه به دونالد ترامپ شده بود.

**evidence_status:** `summary_only`

**evidence limitation note:** Only headline + summary are available; no full article is stored. The summary contains the broad support explanation and the AFP/Eurosport attribution with date. The full original article is unavailable but the summary appears sufficient for the core fact; the reviewer should still decide based solely on available text.

**sample-specific adjudication guidance (neutral):**
The source fact concerns broad continental support for Infantino making his removal difficult, with attribution to AFP and publication on Eurosport on 26 November 2026, plus the Oslo press meeting on Thursday. The available Persian text visibly contains the broad continental support and the difficulty of removal. The AFP/Eurosport attribution and the full date are visible in the available text as well. The reviewer should decide based solely on available text whether the core fact is preserved, partially preserved, omitted, contradicted, or not judgable.

---

### Sample 5 — B3-05

**blind_id:** B3-05  
**source_title:** تفاهم هرمز.. ما الذي يعطل الاتفاق بين طهران وواشنطن؟

**source_fact_excerpt (Arabic):**
> وأضاف المصدر أن مسقط ترغب في توقيع الاتفاق، بينما ترفض طهران التوقيع قبل قبول الولايات المتحدة شروطها السبعة.

**persian_headline:**
> عباس عراقجی: تلاش میانجیگران برای حل‌وفصل اختلافات تهران و واشنگتن ادامه دارد

**persian_summary (full available Persian text):**
> به گزارش الجزیره عربی، عباس عراقجی، وزیر خارجه ایران، اعلام کرد که میانجیگران قطری و پاکستانی همچنان در حال انتقال ایده‌ها و پیشنهادها میان تهران و واشنگتن هستند، اما موقف اصلی ایران تغییر نکرده و بازگشایی تنگه هرمز منوط به برآورده شدن مطالبات این کشور است. به ادعای یک مصدر مطلع ایرانی، ایران و عمان بر سر تعیین یک ممر ملاحی سوم در تنگه هرمز توافق کرده‌اند، اما امضای آن تا پیش از پذیرش شرایط هفت‌گانه ایران از سوی ایالات متحده آمریکا به تعویق افتاده است.
>
> محمدباقر قالیباف، رئیس مجلس و رئیس هیئت مذاکره‌کننده ایران، پیش‌تر بر رفع محاصره، لغو تحریم‌های نفتی، آزادی پول‌های مسدودشده، پایان دادن به جنگ و عدم مداخله در امور داخلی به عنوان شروط تهران تأکید کرده بود. در همین حال، مقامات قطری از جمله نخست‌وزیر این کشور در دیدار با مقامات ارشد ایالات متحده آمریکا، از جمله جیه دي فانس و ماركو روبيو، بر لزوم احیای روند مذاکرات و جلوگیری از تنش بیشتر تأکید کردند.

**evidence_status:** `summary_only`

**evidence limitation note:** Only headline + summary are available; no full article is stored. The summary contains the Muscat/Tehran/7 conditions fact. The referent of "source" and the precise identity of the agreement should be checked with caution. The reviewer should not assume content beyond the available text.

**sample-specific adjudication guidance (neutral):**
The source fact concerns Muscat's desire to sign an agreement, and Tehran's refusal to sign before the United States accepts its seven conditions. The available Persian text visibly contains the Muscat/Tehran disagreement about signing and the seven conditions. The identity of the agreement and the precise referent of "source" require caution. The reviewer should decide based solely on available text and must not infer beyond it. Where a decision depends on the unavailable full article, `not_judgable` may be appropriate.

---

### Sample 6 — B3-06

**blind_id:** B3-06  
**source_title:** 1.4 مليون يعيشون في 200 ألف خيمة مهترئة.. نازحو غزة بمواجهة قسوة الشتاء الرابع

**source_fact_excerpt (Arabic):**
> فقد تضمنت خطة ترمب للسلام التزاما ببروتوكول إنساني تتنصل منه إسرائيل، التي تزعم سماحها بدخول 100 ألف خيمة و9 آلاف شاحنة محملة بمستلزمات لمواجهة الشتاء بالتنسيق مع الأمم المتحدة والمنظمات الدولية.

**persian_headline:**
> وضعیت دشوار آوارگان غزه در آستانه فصل سرما و کمبود چادر و تجهیزات گرمایشی

**persian_summary (full available Persian text):**
> طبق گزارش الجزیره، با فرا رسیدن فصل سرما، ۱.۴ میلیون فلسطینی در غزه در شرایطی دشوار و در خیمه‌های فرسوده زندگی می‌کنند و با خطر جدی غرق شدن مراکز ایواء و ریزش ساختمان‌ها روبرو هستند.
>
> به گزارش سازمان ملل متحد و کمیته اضطراب زمستانی در غزه، اسرائیل از ورود خیمه‌ها، تجهیزات گرمایشی و کمک‌های بشردوستانه جلوگیری می‌کند و مانع از اجرای مفاد بشردوستانه طرح صلح دونالد ترمب رئیس‌جمهور ایالات متحده آمریکا می‌شود.
>
> همچنین، یسرائيل کاتس، وزیر دفاع اسرائیل، از برنامه‌ریزی برای جابه‌جایی یک میلیون فلسطینی به سمت جنوب غزه به بهانه خلع سلاح حماس خبر داده است که این امر نگرانی‌ها از تشدید بحران انسانی را افزایش می‌دهد.

**evidence_status:** `summary_only`

**evidence limitation note:** Only headline + summary are available; no full article is stored. The summary paraphrases the Israeli claim without the explicit numbers (100,000 tents, 9,000 trucks) and without explicit UN/international coordination attribution. Whether these appear elsewhere cannot be determined from available evidence.

**sample-specific adjudication guidance (neutral):**
The source fact concerns Trump's peace plan including a humanitarian protocol that Israel disavows, with Israel claiming to have allowed 100,000 tents and 9,000 trucks of winter supplies in coordination with the UN and international organizations. The available Persian text visibly contains Trump's peace plan humanitarian provisions and Israel blocking entry of tents, heating equipment and humanitarian aid. The specific numbers (100,000 tents, 9,000 trucks) and the UN/international coordination claim are not visible in the available Persian text. The reviewer should decide based solely on available text and must not infer whether the full article contains them.

---

### Sample 7 — B3-07

**blind_id:** B3-07  
**source_title:** زيلينسكي يلتقي وزير الدفاع البريطاني ويطلب تأمين صواريخ باتريوت لبلاده

**source_fact_excerpt (Arabic):**
> وتأتي هذه المباحثات في ظل تصعيد ميداني، فقد أعلنت السلطات الروسية، السبت، مقتل 6 أشخاص، بينهم طفل، بهجوم أوكراني استهدف منطقة سكنية في لوغانسك، في حين أعلنت السلطات الأوكرانية مقتل 4 أشخاص وإصابة العشرات جراء هجمات روسية استهدفت مناطق عدة في البلاد، وسط تبادل مكثف للهجمات بالطائرات المسيّرة.

**persian_headline:**
> دیدار رئیس‌جمهور اوکراین و وزیر دفاع بریتانیا و تبادل حملات هوایی

**persian_summary (full available Persian text):**
> ولودیمیر زلنسکی، رئیس‌جمهور اوکراین، در دیدار با وس استریتینگ، وزیر دفاع بریتانیا، درباره تقویت توان دفاعی اوکراین و تأمین موشک‌های پاتریوت گفتگو کرد. بریتانیا بسته کمک شتوکی شامل ۵۰۰ میلیون پوند استرلینگ برای تقویت ارتش اوکراین تخصیص داده است.
>
> همزمان، مقامات روسیه و اوکراین از تلفات انسانی در پی حملات متقابل هوایی و موشکی خبر دادند. وزارت دفاع روسیه اعلام کرد سامانه‌های پدافند هوایی این کشور تعداد زیادی پهپاد اوکراینی را سرنگون کرده‌اند، در حالی که مقامات اوکراینی از کشته و زخمی شدن شهروندان بر اثر حملات گسترده روسیه به مناطق مختلف خبر دادند.

**evidence_status:** `summary_only`

**evidence limitation note:** Only headline + summary are available; no full article is stored. The summary lacks the specific numbers (6 killed including a child, 4 killed, dozens injured), the Luhansk location, and the Saturday timing. Whether these appear elsewhere cannot be determined from available evidence.

**sample-specific adjudication guidance (neutral):**
The source fact concerns mutual casualties: Russian authorities announced 6 killed including a child in a Ukrainian attack on a residential area in Luhansk on Saturday; Ukrainian authorities announced 4 killed and dozens injured from Russian attacks on several regions, amid intensive drone exchanges. The available Persian text visibly contains reciprocal casualties and drone exchanges. The specific numbers, the child, and the Luhansk location are not visible in the available Persian text. The reviewer should decide based solely on available text and must not infer whether the full article contains them.

---

### Sample 8 — B3-08

**blind_id:** B3-08  
**source_title:** من مكة إلى إسلام آباد.. كيف تطور التحالف السعودي التركي الباكستاني؟

**source_fact_excerpt (Arabic):**
> تستضيف العاصمة الباكستانية إسلام آباد -يوميْ الجمعة والسبت- الاجتماع الثالث للجنة المنبثقة عن "اتفاقية مكة للدفاع المشترك"، بمشاركة وزراء الخارجية والدفاع في السعودية وتركيا وباكستان، وذلك لبحث تعزيز التنسيق العسكري ومراجعة خطوات تنفيذ الاتفاق.

**persian_headline:**
> برگزاری سومین نشست کمیته مشترک «اتفاقیه مکه» در اسلام‌آباد با حضور مقامات عربستان، ترکیه و پاکستان

**persian_summary (full available Persian text):**
> پایتخت پاکستان، اسلام‌آباد، میزبان سومین نشست کمیته منبثق از «اتفاقیه مکه برای دفاع مشترک» با حضور وزرای خارجه و دفاع عربستان سعودی، ترکیه و پاکستان است تا ضمن بررسی روند اجرای این توافق، هماهنگی‌های نظامی و امنیتی میان سه کشور تقویت شود. طبق گزارش‌ها، این نشست همچنین به بررسی تحولات مربوط به درگیری میان عربستان سعودی و جنبش انصارالله یمن می‌پردازد.
>
> بر اساس اطلاعات ارائه‌شده در این گزارش، «اتفاقیه مکه» در ماه اوت گذشته با هدف ایجاد بازدارندگی مشترک و دفاع جمعی میان سه کشور امضا شد. در ماه‌های اخیر، گام‌هایی همچون تأسیس دبیرخانه دائمی در ریاض، تعیین نخستین دبیرکل و برنامه‌ریزی برای نشر نیروهای نظامی مشترک به اجرا درآمده است. مقامات ترکیه و پاکستان تأکید کرده‌اند که این توافق ماهیت دفاعی دارد و مقامات هر سه کشور بر لزوم ترجمه تعهدات به همکاری‌های عملی تأکید کرده‌اند.

**evidence_status:** `summary_only`

**evidence limitation note:** Only headline + summary are available; no full article is stored. The summary contains all core details including Friday/Saturday timing and ministers. No major evidence gap was identified in the audit, but the full article is unavailable and the reviewer must still decide based solely on available text.

**sample-specific adjudication guidance (neutral):**
The source fact concerns the third meeting of the committee derived from the Mecca Defense Agreement, held in Islamabad on Friday and Saturday, with foreign and defense ministers of Saudi Arabia, Turkey and Pakistan, to enhance military coordination and review implementation steps. The available Persian text visibly contains the third meeting, Islamabad, the ministers, and the agenda. The reviewer should decide based solely on available text whether the core fact is preserved, partially preserved, omitted, contradicted, or not judgable.

---

### Sample 9 — B3-09

**blind_id:** B3-09  
**source_title:** من الكوميديا إلى الرعب النفسي.. هشام فقيه يطارد أشباح الطفولة في فيلمه الأول "سلالة"

**source_fact_excerpt (Arabic):**
> عرض المخرج السعودي هشام فقيه فيلمه الروائي الطويل الأول "سلالة" (Soulala) في مهرجان الدوحة السينمائي، قبل طرحه في دور السينما السعودية في 23 ديسمبر/كانون الأول 2026.

**persian_headline:**
> اکران فیلم «سلالة» اثر هشام فقيه در مهرجان الدوحة السينمائي ونگاهی به روند رشد سینمای سعودی

**persian_summary (full available Persian text):**
> به گزارش الجزیره عربی، هشام فقيه، کارگردان سعودی، فیلم بلند روایی خود به نام «سلالة» را در مهرجان الدوحة السينمائي به نمایش گذاشت و قرار است این فیلم در تاریخ ۲۳ دسامبر ۲۰۲۶ در دور سینماهای عربستان سعودی اکران شود. این فیلم ترکیبی از اسطوره‌های محلی و ژانر وحشت است و داستان مردی را روایت می‌کند که به خانه دوران کودکی خود بازمی‌گردد.
>
> به ادعای کارگردان، با وجود اینکه داستان فیلم در عربستان جریان دارد، بخش عمده‌ای از آن به دلیل هزینه‌های تولید در اردن فیلم‌برداری شده است. همچنین گزارش‌ها و آمارهای هیئت فیلم سعودی نشان می‌دهد که بازار سینمای این کشور در سال‌های اخیر رشد قابل توجهی داشته و فروش بلیت و درآمدهای سینمایی افزایش یافته است.

**evidence_status:** `summary_only`

**evidence limitation note:** Only headline + summary are available; no full article is stored. The summary contains the debut status and the planned Saudi release date. No major evidence gap was identified in the audit, but the full article is unavailable and the reviewer must still decide based solely on available text.

**sample-specific adjudication guidance (neutral):**
The source fact concerns the Saudi director Hisham Fageeh screening his first feature film "Soulala" at the Doha Film Festival, before its release in Saudi cinemas on 23 December 2026. The available Persian text visibly contains the Doha screening and the 23 December 2026 Saudi release date. The reviewer should decide based solely on available text whether the core fact is preserved, partially preserved, omitted, contradicted, or not judgable.

---

## 7. Completion checklist for the reviewer

- [ ] All 9 samples reviewed.
- [ ] One label recorded per sample.
- [ ] Rationale recorded for every sample.
- [ ] `evidence_status` left as `summary_only` for all samples.
- [ ] `reviewer_id` and `review_timestamp` filled for all samples.
- [ ] No label invented for samples outside this package.
- [ ] Blank template returned with completed fields only.

## 8. Integrity statement

This package contains no machine labels, no AI labels, no machine confidence scores, no record IDs, no fact IDs, no confidential mapping, and no answer key. The `evidence_status` for all samples is `summary_only`. The available Persian text is reproduced verbatim from the repository's stored headline + summary. No full article was retrieved and no external source was consulted. No original repository file was modified.

---

_End of package._
