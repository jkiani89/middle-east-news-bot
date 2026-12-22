# Phase B-1 — Local PostgreSQL 18 Backup/Restore Validation Report

Status: Local validation evidence report — not Production/Aiven approval, not implementation authorization
Repository: jkiani89/middle-east-news-bot
Branch: phase-a-atomic-article-claim
Baseline commit: a91618dcfdf73a4dabb4c37a7d679be4f309b142
Related design: docs/audits/phase_b1_outbox_schema_design_v8_4.md
Validation date: 2026-12-22
Evidence directory: docs/audits/evidence/phase_b1_local_restore/

## 1. Executive Summary

PostgreSQL 18.7 was installed in an isolated, local-only workspace cluster. A synthetic, small, predictable fixture was created. A real custom-format `pg_dump` backup was taken and read back. Three full-restore modes were tested on separate disposable databases:

- A-Clean: PASS
- A-InPlaceClean: PASS
- A-NoExtra: PASS

Post-restore inventories matched the source inventory exactly. The negative A-NoExtra preflight case correctly detected an extra object and no restore was started. Failure cases for truncated input, incompatible options, extra surviving objects, mid-restore dependency failure, permission failure, and byte modification were observed and recorded. The V8.4 file remained unchanged.

## 2. Environment

- OS: Ubuntu 24.04.5 LTS (Noble), amd64
- PostgreSQL Server: 18.7 (Ubuntu 18.7-1.pgdg24.04+5)
- psql / pg_dump / pg_restore / initdb: 18.7
- Cluster data directory during test: /workspace/chats/d725248e6facd8ede35ef395/pg18-data
- Listen address: 127.0.0.1
- Port: 55432
- Unix socket directory: cluster data directory
- max_prepared_transactions: 0
- No remote access was enabled.
- No Production or Aiven system was connected.
- Test databases were dropped after evidence collection. The cluster was stopped and its data directory was removed.
- PostgreSQL binaries and downloaded packages remain in /workspace/chats/d725248e6facd8ede35ef395/pg18 and pg18-install.

## 3. Fixture

Source database: b1_restore_source_test
Owner role: b1_owner

Fixture contents:

- Schemas: app_schema, reporting_schema
- Tables: app_schema.customers, app_schema.orders, reporting_schema.daily_summary
- Primary keys and foreign key: orders.customer_id -> customers.customer_id
- Sequence: app_schema.order_seq, last value 104
- Index: idx_orders_customer_id
- View: app_schema.active_customers
- Functions: app_schema.touch_updated_at, app_schema.customer_total(uuid)
- Trigger: orders_touch_updated_at
- Type/Enum: app_schema.order_status
- Extension: pgcrypto
- ACL: b1_worker has USAGE on app_schema, SELECT on tables/view, EXECUTE on customer_total; PUBLIC does not have EXECUTE on customer_total.

Data counts:

- customers: 3
- orders: 5
- daily_summary: 1
- order_seq last value: 104

## 4. Backup Evidence

Command:

`pg_dump -h <socket> -p 55432 -U b1_owner -Fc -f source_v1.dump b1_restore_source_test`

Observed result:

- Exit code: 0
- File size: 11519 bytes
- SHA-256: 4840ab8b2817a9ffc70049b0c09953ee4ab8874ad1af0785fb742b25659bd541

Second backup:

- File: source_v2.dump
- Exit code: 0
- SHA-256: 4840ab8b2817a9ffc70049b0c09953ee4ab8874ad1af0785fb742b25659bd541
- In this run both files were byte-identical. This is an observed result, not a general guarantee.

TOC inspection:

- Command: `pg_restore --list source_v1.dump`
- Exit code: 0
- TOC entries: 38
- Evidence file: source_toc_v1.txt

Read-back inventory:

- Evidence file: source_inventory.txt
- SHA-256: a0ef0b7f2954cdb47d68ba43c227285eba96fe234a8b64dc063687e5c9ec226b

## 5. A-Clean

Target before restore:

- Only public schema and plpgsql extension.
- No user tables, functions, types, triggers, or constraints.
- Evidence file: clean_pre_inventory.txt
- SHA-256: bd860f98ec09df916547196413e25d37784d60d62dcd5414f7dba36295f2b48f

Restore command:

`pg_restore -h <socket> -p 55432 -U <superuser> -d b1_restore_clean_test --role=b1_owner --clean --if-exists --single-transaction --exit-on-error source_v1.dump`

Observed result:

- Exit code: 0
- Post-restore inventory: clean_post_inventory.txt
- SHA-256: a0ef0b7f2954cdb47d68ba43c227285eba96fe234a8b64dc063687e5c9ec226b
- Diff against source inventory: no differences

Result: PASS

## 6. A-InPlaceClean

Target before cleanup:

- Shared object: app_schema.customers
- Incompatible object: app_schema.orders with text columns
- Extra objects: app_schema.extra_audit, app_schema.legacy_view
- Evidence file: inplace_pre_inventory.txt
- SHA-256: d34e3d8e51b068e1c5bb753a9f279045fecafaf200917a5526850f7e559c61ab

Cleanup plan executed:

- DROP VIEW IF EXISTS app_schema.legacy_view
- DROP TABLE IF EXISTS app_schema.extra_audit
- DROP TABLE IF EXISTS app_schema.orders

Cleanup result:

- Evidence file: inplace_cleanup.out
- Exit code: 0
- Evidence file: inplace_postcleanup_inventory.txt
- SHA-256: 19e5b08575e3a5801eba2a8f9193c6cc0766bd601e7370180574cee78124a868

Restore command:

`pg_restore -h <socket> -p 55432 -U <superuser> -d b1_restore_inplace_test --role=b1_owner --clean --if-exists --single-transaction --exit-on-error source_v1.dump`

Observed result:

- Exit code: 0
- Post-restore inventory: inplace_post_inventory.txt
- SHA-256: a0ef0b7f2954cdb47d68ba43c227285eba96fe234a8b64dc063687e5c9ec226b
- Diff against source inventory: no differences

Result: PASS

## 7. A-NoExtra

Target before restore:

- Only public schema and plpgsql extension.
- Evidence file: noextra_pre_inventory.txt
- SHA-256: bd860f98ec09df916547196413e25d37784d60d62dcd5414f7dba36295f2b48f

Restore command:

`pg_restore -h <socket> -p 55432 -U <superuser> -d b1_restore_noextra_test --role=b1_owner --clean --if-exists --single-transaction --exit-on-error source_v1.dump`

Observed result:

- Exit code: 0
- Post-restore inventory: noextra_post_inventory.txt
- SHA-256: a0ef0b7f2954cdb47d68ba43c227285eba96fe234a8b64dc063687e5c9ec226b
- Diff against source inventory: no differences

Result: PASS

Negative A-NoExtra preflight:

- Target contained app_schema.unexpected_extra.
- Evidence file: noextra_negative_inventory.txt
- SHA-256: b323bedfd94f3795a1d0a2e8392e82ad75ff1d6a0097a4de755498900a17dded
- The extra object was visible in the inventory.
- No restore was started.

Result: PASS (Negative)

## 8. Failure Cases

### 8.1 Truncated Backup

- File: source_truncated.dump
- SHA-256: 6116e2c52f15107948a8413eb2ac2d1b62c80b0a18f69b0721b76dec9efcefad
- Command: `pg_restore ... --single-transaction --exit-on-error source_truncated.dump`
- Observed exit code: 1
- Error: could not read from input file: end of file
- Target user tables after failure: 0
- Full stdout/stderr was observed in the terminal and was not saved as a separate file.

### 8.2 Incompatible Options

Observed in the terminal:

- `--single-transaction --jobs=2`: exit code 1; error: cannot specify both
- `--if-exists` without `--clean`: exit code 1; error: requires --clean
- `--single-transaction --create`: exit code 1; error: cannot be used together
- `--clean` without `--if-exists`: exit code 0; valid

### 8.3 Extra Object Survives `--clean`

- Target contained extra_schema.leftover.
- Restore command used `--clean --if-exists --single-transaction --exit-on-error`.
- Observed restore exit code: 0.
- After restore, extra_schema.leftover and its primary key remained in the target.
- This confirms that `--clean` does not remove objects absent from the archive.

### 8.4 Mid-Restore Failure

- Target initially contained app_schema.customers and a dependent view app_schema.customer_view.
- Restore failed while attempting `DROP TABLE IF EXISTS app_schema.customers`.
- Observed exit code: 1
- Error: cannot drop table because view app_schema.customer_view depends on it.
- After failure, the pre-existing table, index, and view remained. No restore changes were retained because the transaction rolled back.
- Full terminal output was observed but was not saved as a separate file.

### 8.5 Permission Failure

- Target database was owned by b1_owner.
- Restore as b1_worker without `--role`: exit code 1; error: permission denied for database.
- Restore as b1_worker with `--role=b1_owner`: exit code 1; error: permission denied to set role.
- Full terminal output was observed but was not saved as a separate file.

### 8.6 Byte Modification

- File: source_modified.dump
- SHA-256: f2f2d95aebe7f8fde3267c14a79f81aed30366039fdadec99f02e553ae111018
- Original SHA-256: 4840ab8b2817a9ffc70049b0c09953ee4ab8874ad1af0785fb742b25659bd541
- `pg_restore --list source_modified.dump`: exit code 0; modified_list.err is empty.
- Restore of the modified file into a disposable database: exit code 0; customer count 3; order count 5.
- This shows that pg_restore alone may not detect a one-byte change. Preflight must compare an externally stored SHA-256.

## 9. Ownership and ACL Verification

Post-restore checks on b1_restore_clean_test showed:

- app_schema owner: b1_owner
- reporting_schema owner: b1_owner
- customers owner: b1_owner
- orders owner: b1_owner
- order_seq owner: b1_owner
- daily_summary owner: b1_owner
- active_customers owner: b1_owner
- touch_updated_at owner: b1_owner
- customer_total owner: b1_owner
- customer_total security definer: true
- app_schema ACL: {b1_owner=UC/b1_owner,b1_worker=U/b1_owner}
- customer_total ACL: {b1_owner=X/b1_owner,b1_worker=X/b1_owner}
- No PUBLIC EXECUTE entry exists for customer_total.
- b1_worker has SELECT on customers.
- b1_worker has EXECUTE on customer_total.

## 10. Evidence Files

All files are under docs/audits/evidence/phase_b1_local_restore/.

| File | SHA-256 |
|---|---|
| clean_post_inventory.err | e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855 |
| clean_post_inventory.txt | a0ef0b7f2954cdb47d68ba43c227285eba96fe234a8b64dc063687e5c9ec226b |
| clean_pre_inventory.err | 0567e5855a886905e0898840828bd75eb9ee8b753825b15ab9627e1d8f78aab9 |
| clean_pre_inventory.txt | bd860f98ec09df916547196413e25d37784d60d62dcd5414f7dba36295f2b48f |
| inplace_cleanup.err | e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855 |
| inplace_cleanup.out | 15390096681d19e305595d730ec32c02013a6bbfd6f24514e76bf865bf158de2 |
| inplace_post_inventory.err | e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855 |
| inplace_post_inventory.txt | a0ef0b7f2954cdb47d68ba43c227285eba96fe234a8b64dc063687e5c9ec226b |
| inplace_postcleanup_inventory.err | 31e5e9c017bd623aa8ed90d591e22440250a1d6b016fd0dd078d1e68f6c7f005 |
| inplace_postcleanup_inventory.txt | 19e5b08575e3a5801eba2a8f9193c6cc0766bd601e7370180574cee78124a868 |
| inplace_pre_inventory.err | fccbb6aee6239d44411fcf14673807278fbc12349b9d90b73555c29e1b69355b |
| inplace_pre_inventory.txt | d34e3d8e51b068e1c5bb753a9f279045fecafaf200917a5526850f7e559c61ab |
| inventory.sql | 7b97c89581712c1a015248cea02ecac5f4f112981057787c5c0eb04a883eaf9f |
| modified_list.err | e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855 |
| noextra_negative_inventory.err | 0567e5855a886905e0898840828bd75eb9ee8b753825b15ab9627e1d8f78aab9 |
| noextra_negative_inventory.txt | b323bedfd94f3795a1d0a2e8392e82ad75ff1d6a0097a4de755498900a17dded |
| noextra_post_inventory.err | e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855 |
| noextra_post_inventory.txt | a0ef0b7f2954cdb47d68ba43c227285eba96fe234a8b64dc063687e5c9ec226b |
| noextra_pre_inventory.err | 0567e5855a886905e0898840828bd75eb9ee8b753825b15ab9627e1d8f78aab9 |
| noextra_pre_inventory.txt | bd860f98ec09df916547196413e25d37784d60d62dcd5414f7dba36295f2b48f |
| source_inventory.err | e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855 |
| source_inventory.txt | a0ef0b7f2954cdb47d68ba43c227285eba96fe234a8b64dc063687e5c9ec226b |
| source_modified.dump | f2f2d95aebe7f8fde3267c14a79f81aed30366039fdadec99f02e553ae111018 |
| source_toc_v1.txt | 5cfc996196561ea2b892a7fc0ca64fc83a5764a2da556aba80a2eb673b61e689 |
| source_truncated.dump | 6116e2c52f15107948a8413eb2ac2d1b62c80b0a18f69b0721b76dec9efcefad |
| source_v1.dump | 4840ab8b2817a9ffc70049b0c09953ee4ab8874ad1af0785fb742b25659bd541 |
| source_v2.dump | 4840ab8b2817a9ffc70049b0c09953ee4ab8874ad1af0785fb742b25659bd541 |

## 11. Cleanup Status

- All b1_* test databases were dropped.
- The PostgreSQL test cluster was stopped.
- The test data directory was removed.
- Evidence files remain under docs/audits/evidence/phase_b1_local_restore/.
- The PostgreSQL 18 binaries and downloaded packages remain in the workspace for possible future local validation.
- No Production, Aiven, application database, migration, code, or secret was changed.

## 12. Limitations and Next Steps

- This validation does not prove Aiven compatibility.
- Trust Anchor and backup ledger behavior were not implemented or tested.
- A true OS-level crash during restore was not simulated; rollback was tested through a transaction error.
- Some failure-case terminal outputs were observed but not saved as separate files. Their exit codes and results are recorded in this report.
- The next useful step is Trust Anchor / ledger verification design, followed by implementation planning for Outbox scope. Full Database Restore on Aiven remains BLOCKED / UNVERIFIED.

## 13. File Integrity Confirmation

- V8.4 SHA-256: bee54dad7c508de575068aad567b34fb8288f1ae1b17bd635c6ab45409d9cdad
- phase_a_evidence.patch SHA-256: f33464e6c9184377d82f9442f63640e4cffd08f585cd15f9709ad63031ca1c3c
- No V8.4 content was changed in this evidence publication step.