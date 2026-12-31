# Runbook عملیاتی — Publication Operation Ledger

این سند دستورالعمل عملیاتی برای تشخیص و رفع وضعیت‌های Run و Child در
`publication_operations` است. فقط کد و تست‌های موجود مبنای آن بوده‌اند.
هیچ تغییر کد، migration، schema یا زیرساختی در تدوین آن انجام نشده است.

## ۱. وضعیت قطعی پروژه

- Run Finalization: CLOSED / PASS
- Publication Gate: CLOSED
- Orphan Adoption: OFF
- Backfill: FAIL-CLOSED
- Phase C: NOT AUTHORIZED
- `publication_operations`: تنها منبع حقیقت برای عملیات انتشار

## ۲. تشخیص وضعیت

- **Run/Child**: `get_operation(operation_id)` (`publication_operations.py` ~L1145) — یک ردیف یا None.
- **scope مسدود**: `block_scope_if_pending(scope_key)` (~L1160) — قفل advisory می‌گیرد؛ در خطای DB fail-closed.
- **تفاوت status**:
  - `in_flight`: در حال اجرا
  - `unknown`: مبهم، مسدود
  - `failed`: تأیید عدم انتشار
  - `published`: موفق
- **مالکیت Child→Run**: `incident_id == run.operation_id`. تابع `begin_child_operation` مقدار `incident_id=run_operation_id` را می‌گذارد؛ `_validate_run_completion` فیلتر می‌کند `run_children = [row for row in rows if row.incident_id == run.operation_id]`.
  - `started_at` صرفاً برای ترتیب attempt (latest) است، نه مالکیت.
- **Child قدیمی یا متعلق به Run دیگر که همچنان blocker است**: `_blocking_operation` فیلتر می‌کند بر اساس `scope_key + status ∈ BLOCKING_STATUSES`، مستقل از `incident_id`. پس یک Child از Run قدیمی که هنوز `in_flight` یا `unknown` است، scope را برای Run جدید مسدود می‌کند.
  - شناسایی: `get_operation(child_id)` و بررسی `incident_id != current_run.operation_id`.

## ۳. قواعد رفع وضعیت (APIها)

| API | ورودی مجاز | شواهد (خط) | نتیجه |
|---|---|---|---|
| `resolve_operation(op_id, ...)` | status ∈ {in_flight, unknown}؛ بدون resolution قبلی؛ اگر in_flight باید stale باشد (started_at <= now − stale_after_seconds، پیش‌فرض 15min)؛ اگر in_flight + verified_non_publication، quiescence_evidence الزامی | ~L1403-1480 | verified_non_publication → failed؛ acknowledged_ambiguity / duplicate_risk_accepted → unknown (scope مسدود می‌ماند) |
| `resolve_run_operation(run_id, ...)` | status ∈ {in_flight, unknown}؛ بدون resolution قبلی؛ بدون blocker در child_scope؛ requires resolved_by, evidence, quiescence_evidence (همه non-empty) | ~L889-1013 | verified_non_publication → failed؛ else → unknown. بدون age shortcut — quiescence باید صریحاً ثابت شود. |
| `confirm_verified_publication(op_id, ...)` | status == unknown؛ بدون resolution قبلی؛ result_ref, resolved_by, evidence non-empty | ~L1522-1608 | → published؛ result_ref recorded. |
| `confirm_run_verified_publication(run_id, ...)` | status == unknown؛ بدون resolution قبلی؛ manifest revalidated (`_validate_run_completion`)؛ result_ref, resolved_by, evidence non-empty | ~L1014-1144 | → published؛ classification verified_publication. |

## ۴. Worker quiescence

- **stale (child-level)**: `resolve_operation` اجازه می‌دهد یک `in_flight` child را اگر `started_at <= now − 15min` بود resolve کند. این age-based است، نه proof توقف worker.
- **quiescence (run-level)**: `resolve_run_operation` هیچ age shortcut ندارد؛ `quiescence_evidence` صریحاً لازم است. Age/timeout به‌تنهایی proof توقف worker نیست.
- **ممنوعیت resolution**: (1) اگر HTTP request ممکن است در حال اجرا باشد، (2) اگر child blocker در child_scope وجود داشته باشد (برای run)، (3) اگر remote outcome نامشخص باشد (باید unknown بماند).

## ۵. قالب Runbook برای سناریوها

| سناریو | علائم | تشخیص | اقدام مجاز | اقدام ممنوع | شرط پایان |
|---|---|---|---|---|---|
| Run in_flight (stale) | begin/write failure | get_operation → in_flight | resolve_run_operation با quiescence_evidence | age-based fail، auto-retry | status resolved + manifest valid |
| Run unknown | ambiguous child | get_operation → unknown | resolve_run_operation یا confirm_run_verified_publication | retry خودکار | status resolved/published |
| Child in_flight (stale) | begin succeeded, write نامشخص | get_operation → in_flight | resolve_operation (stale_after_seconds) | age-based resolve بدون started_at | status failed/unknown |
| Child unknown | write ambiguous | get_operation → unknown | resolve_operation یا confirm_verified_publication | retry | status resolved/published |
| Orphan ambiguity | AmbiguousOrphanError | failures scope=orphan_ambiguous | resolve_run_operation | rewrite guessed page | status resolved |
| Old-run child blocker | ScopeBlockedError | get_operation → incident_id != current run | resolve_operation (child) ابتدا | شروع Run جدید | child resolved |

## ۶. Multi-ambiguous event_id

- `event_id` در `mark_run_incomplete` فقط `_require_non_empty` بررسی می‌شود (بدون FK/existence).
- Recovery (resolve/confirm) از `event_id` استفاده نمی‌کند؛ به status + quiescence + manifest بستگی دارد.
- نتیجه: محدودیت audit-trace است، نه blocker recovery. شدت: Low.
- هیچ تغییر کدی ضروری نیست.

## ۷. قواعد ایمنی

- Age/timeout به‌تنهایی proof توقف worker نیست.
- تا امکان HTTP در حال اجرا، resolution ممنوع.
- Unknown هرگز retry خودکار ایجاد نمی‌کند.
- اگر remote نامشخص، عملیات جدید برای همان scope آغاز نشود.
- هیچ مسیر دستی Manifest/latest-attempt validation را دور نمی‌زند.
- هیچ اقدام دستی Gate را باز یا Adoption را فعال نمی‌کند.

## ۸. مراجع

- app/publication_operations.py: `resolve_operation` (~L1403), `resolve_run_operation` (~L889), `confirm_verified_publication` (~L1522), `confirm_run_verified_publication` (~L1014), `get_operation` (~L1145), `block_scope_if_pending` (~L1160).
- app/reports/telegraph_report.py: finalization (~L2483-2512).

## ۹. وضعیت

- Publication Gate: CLOSED
- Orphan Adoption: OFF
- Phase C: NOT AUTHORIZED
- هیچ تغییر کد/migration/schema/زیرساختی در تدوین این سند انجام نشده است.
