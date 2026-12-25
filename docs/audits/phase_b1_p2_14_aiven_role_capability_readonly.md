# P2.14 — Aiven Non-Production Role Capability Proof (Read-Only)

## 1. Executive Summary

This phase performs a read-only verification of role and ownership capabilities on a non-production Aiven PostgreSQL 18.7 instance. The goal is to determine whether Candidate C's role separation and ownership transfer model is feasible under Aiven's managed constraints, without executing any mutating statements.

Key findings:
- The connected managed role (`avnadmin`) is not a superuser but has `CREATEROLE`, `CREATEDB`, and `BYPASSRLS`.
- `avnadmin` is a member of `pg_database_owner`, giving it `CREATE` on the `public` schema with grant option.
- `avnadmin` has `CREATE WITH GRANT OPTION` on both the database and the `public` schema.
- `createrole_self_grant` is set to `inherit,set` on this instance, meaning roles created by `avnadmin` automatically grant `SET ROLE` capability to `avnadmin`.
- All 14 application tables are owned by `avnadmin`.
- `aiven_extras` is available but not installed.
- `max_prepared_transactions = 0` (prepared transactions disabled).
- `max_connections = 20` (small plan).

Conclusion: The read-only evidence strongly supports that the Candidate C ownership transfer chain (`restore_login → staging_owner → outbox_owner`) is feasible on this Aiven instance, provided roles are created by `avnadmin` and privileges are explicitly granted. However, no mutating test was performed. Status: **PASS WITH CONDITIONS**.

Candidate C remains **BLOCKED** pending mutating proof.

## 2. Environment Identity

| Property | Value | Evidence |
|---|---|---|
| PostgreSQL version | 18.7 | `SELECT version()` |
| Database | defaultdb | `current_database()` |
| Connected role (DDL URL) | avnadmin | `current_user` / `session_user` |
| Connected role (audit URL) | audit_ro | `current_user` / `session_user` |
| avnadmin is superuser | No (rolsuper = false) | `pg_roles.rolsuper` |
| avnadmin createdb | Yes | `pg_roles.rolcreatedb` |
| avnadmin createrole | Yes | `pg_roles.rolcreaterole` |
| avnadmin bypassrls | Yes | `pg_roles.rolbypassrls` |
| avnadmin canlogin | Yes | `pg_roles.rolcanlogin` |
| transaction_read_only (DDL) | off | `current_setting('transaction_read_only')` |
| max_connections | 20 | `SHOW max_connections` |
| max_prepared_transactions | 0 | `SHOW max_prepared_transactions` |
| idle_in_transaction_session_timeout | 86400000 ms (24h) | `pg_settings` |
| lock_timeout | 0 | `pg_settings` |
| statement_timeout | 0 | `pg_settings` |
| createrole_self_grant | inherit,set | `SHOW createrole_self_grant` |
| aiven_extras extension | Available (v1.1.23), not installed | `pg_available_extensions` |
| Installed extensions | plpgsql 1.0 | `pg_extension` |
| Prepared transactions | 0 | `pg_prepared_xacts` |
| Application tables | 14, all owned by avnadmin | `pg_tables` |
| Custom schemas | None (only public + system) | `pg_namespace` |

Aiven-identifying characteristics observed: `_aiven` superuser role, `avnadmin` managed role, `avnadmin_group`, `avnadmin_managed`, `aiven_extras` available extension, `pg_database_owner` ownership of `public` schema. This is a managed Aiven PostgreSQL instance.

Note: Two connection URLs were available (`AUDIT_DATABASE_URL` as `audit_ro`, `AUDIT_DDL_DATABASE_URL` as `avnadmin`). All catalog queries below were run via the `avnadmin` connection unless noted. No mutating statements were executed.

## 3. Role and Membership Inventory

### 3.1 Roles (26 total)

| Role | Superuser | Createdb | Createrole | Bypassrls | Canlogin | Notes |
|---|---|---|---|---|---|---|
| _aiven | Yes | No | No | No | Yes | Aiven internal superuser |
| postgres | Yes | Yes | Yes | Yes | Yes | Aiven internal superuser |
| avnadmin | No | Yes | Yes | Yes | Yes | Managed admin role |
| avnadmin_group | No | No | No | No | No | Group role |
| audit_ro | No | No | No | No | Yes | Read-only audit role |
| _avnadmin_managed | No | No | No | No | No | Aiven managed group |
| _avnadmin_auditing | No | No | No | No | No | Aiven auditing group |
| _avnadmin_monitor | No | No | No | No | Yes | Aiven monitoring role |
| _aiven_repl | No | No | No | No | Yes | Replication role |
| _aiven_rewind | No | No | No | No | Yes | Rewind role |
| pg_* (14 roles) | No | No | No | No | No | PostgreSQL predefined roles |

### 3.2 Membership chain

```
avnadmin
├── audit_ro (admin=t, inherit=t, set=t)
├── avnadmin_group (admin=t, inherit=t, set=t)
│   └── _avnadmin_managed (admin=f, inherit=t, set=t)
│       ├── _avnadmin_auditing (admin=f, inherit=t, set=t)
│       ├── pg_create_subscription (admin=t, inherit=t, set=t)
│       ├── pg_read_all_stats (admin=t, inherit=t, set=t)
│       ├── pg_signal_autovacuum_worker (admin=t, inherit=t, set=t)
│       ├── pg_signal_backend (admin=f, inherit=t, set=t)
│       └── pg_stat_scan_tables (admin=f, inherit=t, set=t)
├── (implicit) pg_database_owner (member=t, usage=t) [via database ownership]
```

`_avnadmin_monitor` → `pg_monitor`, `pg_use_reserved_connections`.

`pg_monitor` → `pg_read_all_settings`, `pg_read_all_stats`, `pg_stat_scan_tables`.

### 3.3 Key observations

- No Candidate C roles exist yet (`restore_login`, `staging_owner`, `outbox_owner` are absent). [VERIFIED via `pg_roles`]
- `avnadmin` is the only role with `CREATEROLE` among non-superuser roles. [VERIFIED]
- `audit_ro` has no memberships and no CREATE privileges; it is strictly read-only. [VERIFIED]
- `avnadmin` is a member of `pg_database_owner` (implicit, via database ownership), granting it `CREATE` on `public` schema. [VERIFIED via `pg_has_role`]

## 4. SET ROLE Feasibility

### 4.1 Evidence

| Finding | Status | Source |
|---|---|---|
| `avnadmin` has `CREATEROLE` | VERIFIED | `pg_roles.rolcreaterole = true` |
| `createrole_self_grant = inherit,set` | VERIFIED | `SHOW createrole_self_grant` (source: configuration file) |
| PG 18: creator gets ADMIN OPTION on created role (SET=FALSE, INHERIT=FALSE by default) | VERIFIED | PostgreSQL 18 Role Attributes docs |
| PG 18: with `createrole_self_grant = inherit,set`, creator automatically gets SET and INHERIT on created roles | VERIFIED | PostgreSQL 18 runtime config docs |
| `avnadmin` is member of `audit_ro` with `set_option = true` | VERIFIED | `pg_auth_members` |
| `avnadmin` is member of `avnadmin_group` with `set_option = true` | VERIFIED | `pg_auth_members` |
| Actual `SET ROLE` execution by `avnadmin` | NOT TESTED | Restricted by phase scope |

### 4.2 Assessment

On this Aiven instance, `createrole_self_grant` is set to `inherit,set`. This means when `avnadmin` creates a new role (e.g., `restore_login`, `staging_owner`, `outbox_owner`), `avnadmin` will automatically be granted membership in that role with both `INHERIT` and `SET` options. Therefore, `avnadmin` will be able to `SET ROLE` to any role it creates.

This is a critical finding: it confirms that the ownership transfer chain is feasible on this Aiven instance, because `avnadmin` can:
1. Create the Candidate C roles (CREATEROLE capability).
2. SET ROLE to those roles (via createrole_self_grant).
3. Perform ALTER OWNER TO operations as the new owner.

However, this was inferred from the setting value and PostgreSQL documentation, not from actual `SET ROLE` execution. Status: **INFERRED** (strong evidence, not tested).

## 5. Ownership Transfer Feasibility

### 5.1 Current ownership state

| Object type | Owner | Count |
|---|---|---|
| Tables (public schema) | avnadmin | 14 |
| Schemas (public) | pg_database_owner | 1 |
| Schemas (system) | postgres | 3 |
| Functions | postgres (system only) | 3413 |
| Database (defaultdb) | avnadmin | 1 |

### 5.2 Privilege requirements for ALTER ... OWNER TO

PostgreSQL 18 requires for `ALTER ... OWNER TO`:
- The executing role must be the current owner (or inherit ownership privileges).
- The executing role must be able to `SET ROLE` to the new owning role.
- For `ALTER TABLE ... OWNER TO`: the new owning role must have `CREATE` privilege on the schema containing the table.
- For `ALTER SCHEMA ... OWNER TO`: the new owning role must have `CREATE` privilege on the database.

### 5.3 Evidence for avnadmin's capability

| Requirement | Evidence | Status |
|---|---|---|
| avnadmin owns all 14 application tables | `pg_tables.tableowner = avnadmin` | VERIFIED |
| avnadmin can SET ROLE to created roles | `createrole_self_grant = inherit,set` + PG 18 docs | INFERRED (not tested) |
| avnadmin has CREATE on public schema | `has_schema_privilege('avnadmin','public','CREATE') = true` | VERIFIED |
| avnadmin has CREATE WITH GRANT OPTION on public schema | `has_schema_privilege(...,'CREATE WITH GRANT OPTION') = true` | VERIFIED |
| avnadmin has CREATE on defaultdb | `has_database_privilege('avnadmin','defaultdb','CREATE') = true` | VERIFIED |
| avnadmin has CREATE WITH GRANT OPTION on defaultdb | `has_database_privilege(...,'CREATE WITH GRANT OPTION') = true` | VERIFIED |
| avnadmin is member of pg_database_owner | `pg_has_role('avnadmin','pg_database_owner','member') = true` | VERIFIED |
| Actual ALTER TABLE OWNER TO execution | Not performed | UNTESTED |
| Actual ALTER SCHEMA OWNER TO execution | Not performed | UNTESTED |

### 5.4 Practical ownership transfer design for this Aiven instance

Given the verified capabilities, the following design is feasible:

1. **Create roles**: `avnadmin` creates `restore_login`, `staging_owner`, `outbox_owner` (CREATEROLE verified).
2. **Grant SET ROLE**: Automatic via `createrole_self_grant = inherit,set` (verified setting).
3. **Grant CREATE privileges**:
   - `GRANT CREATE ON SCHEMA public TO staging_owner, outbox_owner` (avnadmin has grant option — verified).
   - `GRANT CREATE ON DATABASE defaultdb TO staging_owner, outbox_owner` (avnadmin has grant option — verified).
   - For new schemas (staging, outbox): avnadmin creates them and owns them; can grant CREATE on those schemas to other roles.
4. **Restore with --no-owner**: All restored objects owned by `restore_login` (or `avnadmin` if restore runs as avnadmin).
5. **Transfer ownership**: `ALTER TABLE ... OWNER TO staging_owner` / `ALTER SCHEMA ... OWNER TO outbox_owner` (avnadmin is current owner + can SET ROLE + new owner has CREATE).
6. **Avoid REASSIGN OWNED**: Scope too broad (all objects in DB + shared objects). Per-object `ALTER OWNER TO` is safer and feasible.

### 5.5 REASSIGN OWNED assessment

- `REASSIGN OWNED BY old_role TO new_role` requires privileges for corresponding ownership changes.
- On this instance, avnadmin can perform the equivalent per-object transfers, so `REASSIGN OWNED` is likely available but not recommended (scope risk).
- Status: INFERRED (not tested).

## 6. Aiven Restrictions

| Restriction | Evidence | Impact on Candidate C |
|---|---|---|
| No superuser access | `avnadmin.rolsuper = false`; `_aiven`/`postgres` are internal superusers | avnadmin cannot bypass all permission checks; but has sufficient privileges for Candidate C |
| max_connections = 20 | `SHOW max_connections` | Small connection pool; drain coordination must be efficient |
| max_prepared_transactions = 0 | `SHOW max_prepared_transactions` | Prepared transactions disabled; 2PC not available. Simplifies drain but limits transactional patterns |
| aiven_extras not installed | `pg_extension` shows only plpgsql | `claim_public_schema_ownership` and other Aiven helper functions not available unless extension is created (mutating action) |
| idle_in_transaction_session_timeout = 24h | `pg_settings` | Not a useful drain safeguard by default; application-level timeout needed |
| avnadmin has BYPASSRLS | `pg_roles.rolbypassrls = true` | avnadmin can bypass RLS policies; relevant for fencing (RLS alone is insufficient) |
| No custom schemas exist | `pg_namespace` shows only public + system | Candidate C schemas (staging, outbox) must be created; avnadmin has CREATE on database |

## 7. VERIFIED / INFERRED / UNVERIFIED Matrix

### VERIFIED (direct read-only evidence)

| Item | Evidence |
|---|---|
| PostgreSQL 18.7 on Aiven | `SELECT version()` |
| avnadmin is not superuser | `pg_roles.rolsuper = false` |
| avnadmin has CREATEROLE | `pg_roles.rolcreaterole = true` |
| avnadmin has CREATEDB | `pg_roles.rolcreatedb = true` |
| avnadmin has BYPASSRLS | `pg_roles.rolbypassrls = true` |
| avnadmin owns defaultdb | `pg_database.datdba` |
| avnadmin owns all 14 application tables | `pg_tables.tableowner` |
| avnadmin has CREATE on defaultdb | `has_database_privilege` |
| avnadmin has CREATE WITH GRANT OPTION on defaultdb | `has_database_privilege(...WITH GRANT OPTION)` |
| avnadmin has CREATE on public schema | `has_schema_privilege` |
| avnadmin has CREATE WITH GRANT OPTION on public schema | `has_schema_privilege(...WITH GRANT OPTION)` |
| avnadmin is member of pg_database_owner | `pg_has_role` |
| createrole_self_grant = inherit,set | `SHOW createrole_self_grant` |
| avnadmin is member of audit_ro (set=t) | `pg_auth_members` |
| avnadmin is member of avnadmin_group (set=t) | `pg_auth_members` |
| audit_ro is read-only (no CREATE, no memberships) | `has_*_privilege`, `pg_auth_members` |
| max_prepared_transactions = 0 | `SHOW max_prepared_transactions` |
| max_connections = 20 | `SHOW max_connections` |
| aiven_extras available but not installed | `pg_available_extensions` / `pg_extension` |
| No prepared transactions | `pg_prepared_xacts` (count = 0) |
| No custom roles for Candidate C | `pg_roles` (no restore_login/staging_owner/outbox_owner) |
| No custom schemas | `pg_namespace` |

### INFERRED (from docs + observed state, not tested)

| Item | Basis |
|---|---|
| avnadmin can SET ROLE to roles it creates | `createrole_self_grant = inherit,set` + PG 18 docs |
| avnadmin can create Candidate C roles | `rolcreaterole = true` + PG 18 docs |
| avnadmin can grant CREATE to new roles | grant option verified + PG 18 GRANT docs |
| ALTER TABLE OWNER TO is feasible | All prerequisites observed (ownership + SET ROLE + CREATE grant) |
| ALTER SCHEMA OWNER TO is feasible | All prerequisites observed (ownership + SET ROLE + CREATE grant) |
| REASSIGN OWNED is likely available | PG 18 docs + avnadmin's privilege level |
| aiven_extras can be installed by avnadmin | Aiven docs + extension availability |

### UNVERIFIED / UNTESTED

| Item | Reason |
|---|---|
| Actual SET ROLE execution | Not performed (phase restriction) |
| Actual ALTER TABLE OWNER TO execution | Not performed (phase restriction) |
| Actual ALTER SCHEMA OWNER TO execution | Not performed (phase restriction) |
| Actual REASSIGN OWNED execution | Not performed (phase restriction) |
| Actual role creation | Not performed (phase restriction) |
| Actual GRANT execution | Not performed (phase restriction) |
| End-to-end ownership transfer chain | Requires mutating tests |
| aiven_extras installation and function behavior | Not installed; not tested |

## 8. Required Mutating Tests for Next Stage

The following tests require separate authorization and a non-production environment. Each is designed but not executed.

### Test A: Create Role and Verify Membership Grant

- **Goal**: Verify avnadmin can create a role and receives SET + INHERIT automatically.
- **Role**: avnadmin (connected via DDL URL).
- **Objects**: New test role (e.g., `test_staging_owner`).
- **Commands**:
  - `CREATE ROLE test_staging_owner NOLOGIN;`
  - `SELECT rolname, ... FROM pg_auth_members WHERE member = (SELECT oid FROM pg_roles WHERE rolname='avnadmin') AND roleid = (SELECT oid FROM pg_roles WHERE rolname='test_staging_owner');`
- **Expected**: Membership row with `set_option = true`, `inherit_option = true`.
- **Cleanup**: `DROP ROLE test_staging_owner;`
- **Risk**: Low. Role creation is reversible. No data changes.
- **Authorization needed**: Explicit approval for role creation in non-production.

### Test B: Execute SET ROLE

- **Goal**: Verify avnadmin can actually SET ROLE to a created role.
- **Role**: avnadmin.
- **Prerequisite**: Test A completed (role created with SET option).
- **Commands**:
  - `SET ROLE test_staging_owner;`
  - `SELECT current_user, session_user;`
  - `RESET ROLE;`
- **Expected**: `current_user` changes to `test_staging_owner` without error.
- **Cleanup**: `RESET ROLE;` (automatic on session end).
- **Risk**: Low. Session-local only; no data changes.
- **Authorization needed**: Explicit approval.

### Test C: Execute ALTER TABLE OWNER TO

- **Goal**: Verify ownership transfer of a table between avnadmin-created roles.
- **Role**: avnadmin.
- **Prerequisite**: Test A (role created), plus `GRANT CREATE ON SCHEMA public TO test_staging_owner`.
- **Objects**: A test table (e.g., `test_ownership_table`) or use an existing disposable table.
- **Commands**:
  - `CREATE TABLE test_ownership_table (id int);` (or use existing)
  - `GRANT CREATE ON SCHEMA public TO test_staging_owner;`
  - `ALTER TABLE test_ownership_table OWNER TO test_staging_owner;`
  - Verify: `SELECT tableowner FROM pg_tables WHERE tablename='test_ownership_table';`
- **Expected**: Table owner changes to `test_staging_owner`.
- **Cleanup**: `DROP TABLE test_ownership_table;` then `DROP ROLE test_staging_owner;`
- **Risk**: Low-Medium. Table creation/deletion is reversible. Must ensure no production data is affected.
- **Authorization needed**: Explicit approval for DDL in non-production.

### Test D: Execute ALTER SCHEMA OWNER TO

- **Goal**: Verify ownership transfer of a schema.
- **Role**: avnadmin.
- **Prerequisite**: Test A, plus `GRANT CREATE ON DATABASE defaultdb TO test_staging_owner`.
- **Objects**: A test schema.
- **Commands**:
  - `CREATE SCHEMA test_ownership_schema;`
  - `GRANT CREATE ON DATABASE defaultdb TO test_staging_owner;`
  - `ALTER SCHEMA test_ownership_schema OWNER TO test_staging_owner;`
  - Verify: `SELECT nspname, pg_get_userbyid(nspowner) FROM pg_namespace WHERE nspname='test_ownership_schema';`
- **Expected**: Schema owner changes to `test_staging_owner`.
- **Cleanup**: `DROP SCHEMA test_ownership_schema;` then `DROP ROLE test_staging_owner;`
- **Risk**: Low-Medium. Schema creation/deletion is reversible.
- **Authorization needed**: Explicit approval for DDL in non-production.

### Test E: Execute REASSIGN OWNED

- **Goal**: Verify REASSIGN OWNED works on Aiven for avnadmin-created roles.
- **Role**: avnadmin.
- **Prerequisite**: Test A, plus objects owned by test role.
- **Commands**:
  - Create test role and test table owned by it.
  - `REASSIGN OWNED BY test_staging_owner TO test_outbox_owner;`
  - Verify ownership change.
- **Expected**: All objects owned by test_staging_owner transfer to test_outbox_owner.
- **Cleanup**: Drop all test objects and roles.
- **Risk**: Medium. REASSIGN OWNED affects all objects in the database owned by the role. Must be scoped to test objects only.
- **Authorization needed**: Explicit approval.

### Additional tests recommended

- **Test F**: Verify `aiven_extras` can be installed by avnadmin (`CREATE EXTENSION aiven_extras`).
- **Test G**: Verify `claim_public_schema_ownership()` behavior.
- **Test H**: End-to-end drain test on non-production (admission block → session termination → verification).
- **Test I**: Fencing implementation test (generation table + concurrent write rejection).

## 9. Final Decision

**PASS WITH CONDITIONS**

Read-only evidence strongly supports that the Candidate C ownership transfer chain is feasible on this Aiven instance:
- `avnadmin` has the necessary role management privileges (CREATEROLE, CREATEDB).
- `createrole_self_grant = inherit,set` enables SET ROLE to created roles.
- `avnadmin` has CREATE WITH GRANT OPTION on both the database and public schema.
- All application objects are owned by `avnadmin`, making it the natural starting owner.
- A practical design exists (create roles → grant privileges → restore with --no-owner → per-object ALTER OWNER TO).

However, the actual execution of SET ROLE, ALTER OWNER TO, REASSIGN OWNED, and role creation has not been tested. These mutating tests are required for final proof. Candidate C remains **BLOCKED** until at least Test B (SET ROLE) and Test C (ALTER TABLE OWNER TO) are successfully executed on a non-production instance.

The single most important unverified step is whether `avnadmin` can actually execute `SET ROLE` to a role it created. While the `createrole_self_grant` setting and PostgreSQL 18 documentation strongly indicate this is possible, it has not been tested.

## 10. Sources and Limitations

### Principal references

PostgreSQL 18:
- Role Attributes: https://www.postgresql.org/docs/18/role-attributes.html
- SET ROLE: https://www.postgresql.org/docs/18/sql-set-role.html
- GRANT: https://www.postgresql.org/docs/18/sql-grant.html
- ALTER TABLE: https://www.postgresql.org/docs/18/sql-altertable.html
- ALTER SCHEMA: https://www.postgresql.org/docs/18/sql-alterschema.html
- REASSIGN OWNED: https://www.postgresql.org/docs/18/sql-reassign-owned.html
- Runtime Configuration (createrole_self_grant): https://www.postgresql.org/docs/18/runtime-config-client.html
- PostgreSQL 16 release notes (role management changes): https://www.postgresql.org/docs/16/release-16.html

Aiven:
- DBA-type tasks: https://aiven.io/docs/products/postgresql/concepts/dba-tasks-pg
- Claim public schema ownership: https://aiven.io/docs/products/postgresql/howto/claim-public-schema-ownership
- Migrate with pg_dump/pg_restore: https://aiven.io/docs/products/postgresql/howto/migrate-pg-dump-restore
- aiven-extras repository: https://github.com/aiven/aiven-extras

### Limitations

1. No mutating statements were executed. All findings are read-only observations and documentation-based inferences.
2. The instance is a non-production Aiven service but contains application data (14 tables). No changes were made.
3. SET ROLE, ALTER OWNER TO, REASSIGN OWNED, and role creation were not tested.
4. aiven_extras is not installed; its functions were not tested.
5. The report does not include connection strings, passwords, or any secrets.
6. Findings apply to this specific Aiven instance (PostgreSQL 18.7, small plan). Other Aiven plans or PostgreSQL versions may differ.
7. The `audit_ro` role's visibility was verified but its exact privilege set was not exhaustively enumerated.

## 11. Publication

Only `docs/audits/phase_b1_p2_14_aiven_role_capability_readonly.md` is committed on branch `review/phase-b1-p2-14-aiven-role-readonly`. Merge and deploy are not performed.

🤖 Generated with Freebuff
Co-Authored-By: Freebuff <noreply@freebuff.com>
EOF
echo "written"