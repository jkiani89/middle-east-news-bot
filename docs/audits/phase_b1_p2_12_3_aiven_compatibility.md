# P2.12.3 — Aiven Compatibility Feasibility (Read-only / Non-Production)

## 1. Git Baseline and Commit

- Repository: `jkiani89/middle-east-news-bot`
- Branch: `review/phase-b1-p2-12-3-aiven-compat`
- Parent commit (verified before branch creation): `23ca6960d0451dd387acc924c28c8eb39a618923` (P2.12.2 report)
- Base HEAD verified: `23ca6960d0451dd387acc924c28c8eb39a618923` (matches required parent)
- Workspace status before work: untracked `b1test/`, `pg18/`, `pg18-install/`, `phase_a_evidence.patch` (pre-existing, untouched)
- No tracked files modified during this phase except the report file.
- Only allowed file created: `docs/audits/phase_b1_p2_12_3_aiven_compatibility.md`

## 2. Scope and Method

This phase evaluates whether the Candidate C architecture (Trust Anchor / Backup Ledger with schema rename, role separation, and atomic activation) can be executed on Aiven for PostgreSQL 18.x, without connecting to any Production or real Aiven environment.

Method:
- Review of official Aiven documentation for PostgreSQL (role management, connection limits, extensions, backups, prepared transactions, service rename, version lifecycle).
- Review of PostgreSQL 18 documentation for the corresponding capabilities (REASSIGN OWNED, SET ROLE, REVOKE, transaction/locking, prepared transactions, atomic DDL).
- Comparison with local PostgreSQL 18.7 behavior where applicable.
- No Aiven account or service was created. No connection to any Aiven or Production environment was made. No Role, Schema, Permission, or setting was changed in any real environment.

PostgreSQL version under evaluation on Aiven: 18.x (service creation supported from 2025-09-25 per Aiven version lifecycle). Exact patch/build not verified; must be checked in the Aiven Console for a specific service.

## 3. Capability Matrix

### 3.1 REASSIGN OWNED and ownership transfer of Schema/Object

- Aiven does not provide superuser access. The default `avnadmin` user can manage databases, create/drop users and roles, manage permissions, manage extensions, and use logical replication, but is not a superuser. [Aiven DBA tasks]
- Aiven's documentation does not specify whether `REASSIGN OWNED` or arbitrary `ALTER ... OWNER TO` operations are supported or restricted for `avnadmin`. Ordinary `GRANT`/`REVOKE` access management is documented. [Aiven DBA tasks]
- PostgreSQL requires that the executor of an ownership change be the current owner (or inherit ownership privileges) and be able to `SET ROLE` to the new owner. `REASSIGN OWNED` requires the privileges needed for the corresponding ownership changes. [PostgreSQL REASSIGN OWNED, SET ROLE, GRANT]
- The `public` schema is a special case: on a new service it is owned by the `postgres` user (available only for management). Aiven provides `aiven_extras.claim_public_schema_ownership()` for `avnadmin` to claim it. [Aiven claim public schema ownership]
- Service users are service-scoped; each service has a default `avnadmin` user. [Aiven manage service users]

Finding: Role creation is explicitly supported, but general ownership reassignment is not documented as an `avnadmin` capability. The only documented ownership-claim path is for the `public` schema via `aiven_extras`. Candidate C's architecture, which relies on separating Restore and Activation ownership, cannot assume `REASSIGN OWNED` or arbitrary owner transfer will work on Aiven without verification on a real instance.

### 3.2 Separation of Restore and Activation roles

- Aiven supports creating multiple service users (roles) via `avnadmin`. [Aiven manage service users]
- Aiven does not document whether `SET ROLE` to an arbitrary role is permitted for `avnadmin`. PostgreSQL requires a membership path with the `SET` option. [PostgreSQL SET ROLE]
- Without superuser access, `avnadmin` cannot grant itself membership to arbitrary roles unless the role owner or a superuser does so. Creating a role does not automatically grant membership to the creator in PostgreSQL (the creator becomes owner, but SET ROLE requires membership).

Finding: Role separation may be possible if roles are created and membership is granted explicitly, but this depends on whether `avnadmin` has sufficient privileges to manage role membership among non-superuser roles. This is UNVERIFIED on Aiven. The architecture's Restore/Activation role separation requires explicit testing on a real Aiven instance.

### 3.3 Role membership and SET ROLE limits

- `SET ROLE` requires a membership path with the `SET` option. [PostgreSQL SET ROLE]
- Aiven documents `avnadmin` can manage permissions (GRANT/REVOKE) but does not explicitly document role-membership grant capability (`GRANT role TO role`). [Aiven DBA tasks]
- PostgreSQL allows a role owner to grant membership in that role to others, but only if the grantor has the `ADMIN OPTION` or is a superuser.

Finding: Role membership management on Aiven is not documented. Candidate C's fencing and role-based access control may be limited. Status: UNVERIFIED.

### 3.4 REVOKE direct and PUBLIC access

- Aiven documents that `avnadmin` can manage permissions, including GRANT/REVOKE. [Aiven DBA tasks]
- PostgreSQL allows the object owner (or a role with appropriate privileges) to REVOKE access. Revoking `PUBLIC` access on objects owned by `postgres` (such as the `public` schema) requires ownership or superuser privileges.
- Aiven's `aiven_extras` extension provides superuser-like functions for specific operations (e.g., claiming `public` schema ownership), suggesting that some REVOKE operations on Aiven-managed objects may require these extension functions.

Finding: REVOKE on objects owned by `avnadmin`-created roles should work. REVOKE on Aiven-managed objects (owned by `postgres`) may require `aiven_extras` functions. Status: PARTIALLY VERIFIED (documented for `avnadmin`-owned objects, UNVERIFIED for Aiven-managed objects).

### 3.5 Transaction and lock (gate) behavior

- PostgreSQL documents that `ALTER TABLE` generally takes an `ACCESS EXCLUSIVE` lock, which conflicts with all table lock modes including ordinary reads. `ALTER TABLE ... RENAME` changes the name without modifying stored data. [PostgreSQL ALTER TABLE, explicit locking]
- PostgreSQL transactions are all-or-nothing (ACID). DDL statements are transactional in PostgreSQL and can be rolled back. [PostgreSQL transactions]
- Aiven does not document any Aiven-specific deviation from PostgreSQL transaction or locking behavior. The above is PostgreSQL's documented behavior, not an Aiven-specific guarantee.

Finding: Transaction and lock behavior on Aiven should follow PostgreSQL's documented semantics, since no Aiven-specific deviation is documented. However, this is inferred, not verified on Aiven. Candidate C's gate mechanism (advisory locks, transactional rename) should work on Aiven assuming standard PostgreSQL behavior. Status: INFERRED (not Aiven-verified).

### 3.6 max_prepared_transactions

- Aiven exposes `pg.max_prepared_transactions` with a default of 0 (prepared transactions disabled), maximum of 10,000, and requires a service restart after changing. [Aiven advanced parameters]
- PostgreSQL documents `PREPARE TRANSACTION`, `COMMIT PREPARED`, and `ROLLBACK PREPARED` as its two-phase commit mechanism. Prepared transactions retain locks; PostgreSQL advises resolving them promptly. [PostgreSQL PREPARE TRANSACTION]
- Note: `pgbouncer.max_prepared_statements` is a separate setting for protocol-level named prepared statements in connection pooling, not related to 2PC. [Aiven PgBouncer pooling]

Finding: Prepared transactions (2PC) are supported on Aiven but disabled by default. Enabling them requires a service restart and setting `pg.max_prepared_transactions > 0`. Candidate C's architecture, if it relies on prepared transactions for atomic activation, must account for this configuration step and service restart. Status: VERIFIED (setting exists and is configurable, with restart required).

### 3.7 Atomic execution of Rename and Activation

- PostgreSQL RENAME within a transaction is atomic (DDL is transactional). [PostgreSQL transactions, ALTER TABLE]
- Aiven does not document any Aiven-specific atomicity guarantee or limitation for DDL/Rename.
- Aiven service-level rename is NOT atomic: renaming a PostgreSQL service requires forking under a new name, testing, and deleting the old service. This is a service-level operation, not a database-level rename. [Aiven service rename]

Finding: Database-level `ALTER ... RENAME` should be atomic on Aiven (following PostgreSQL semantics), but this is inferred, not Aiven-verified. Service-level rename is fork-based and not atomic. Candidate C uses database-level schema/table rename, so atomicity should hold, but must be verified on a real Aiven instance. Status: INFERRED.

## 4. Additional Aiven Constraints Relevant to Candidate C

### 4.1 PostgreSQL 18 availability

- Aiven's version lifecycle lists PostgreSQL 18 with service creation supported from 2025-09-25. [Aiven version lifecycle]
- Exact patch/build version for a specific service must be checked in the Aiven Console.

### 4.2 Connection limits

- Default `max_connections` varies by plan: Developer 15, Free 20, Hobbyist 25, Startup/Business/Premium-4 100, -8 200, -16 400, -32 800, -64 and above 1,000. [Aiven connection limits]
- Aiven reserves 3 connections for management and up to 3 more for monitoring. Applications may have fewer available connections than the limit suggests. [Aiven connection limits]
- Candidate C's gate mechanism (advisory locks, fencing) must account for connection availability, especially on smaller plans.

### 4.3 Extensions

- Aiven supports a curated set of extensions, not all PostgreSQL extensions. Superuser-only and untrusted extensions generally cannot be installed. Availability varies by PostgreSQL version. [Aiven supported extensions, per-version extension list]
- `aiven_extras` extension provides some superuser-like functions (e.g., claiming `public` schema ownership). [Aiven DBA tasks]
- Candidate C must verify that any required extensions (e.g., for advisory locks, which are built-in) are available. Advisory locks are built-in PostgreSQL features and do not require extensions.

### 4.4 Backups and restore

- Aiven provides daily full backups and WAL copies every 5 minutes (or on new WAL file), enabling point-in-time recovery within the plan's retention period. [Aiven backups]
- Full backups are version-specific; logical backups support cross-version use and selected objects. [Aiven backups]
- Restoring creates a new service by forking. Aiven does not allow in-place rollback to a backup. [Aiven restore from backup]
- Candidate C's backup/restore strategy (if it relies on in-place restore) conflicts with Aiven's fork-based restore model. This is a significant architectural consideration.

### 4.5 Service rename

- Aiven does not support in-place service rename. The documented approach is: stop writes, fork under new name, reconnect and test, then delete old service. [Aiven service rename]
- Candidate C uses database-level schema/table rename (not service rename), so this limitation does not directly block the architecture. However, if the architecture requires service-level changes, fork-based migration is needed.

## 5. Summary of Findings

| Capability | Status | Notes |
|---|---|---|
| REASSIGN OWNED / ownership transfer | UNVERIFIED | Not documented for `avnadmin`; only `public` schema claim via `aiven_extras` |
| Restore/Activation role separation | UNVERIFIED | Role creation supported; membership/SET ROLE not documented |
| Role membership / SET ROLE | UNVERIFIED | Not documented for `avnadmin` |
| REVOKE direct and PUBLIC access | PARTIALLY VERIFIED | Documented for `avnadmin`-owned objects; Aiven-managed objects may need `aiven_extras` |
| Transaction and lock behavior | INFERRED | Follows PostgreSQL semantics; no Aiven-specific deviation documented |
| max_prepared_transactions | VERIFIED | Default 0 (disabled), max 10,000, requires service restart |
| Atomic Rename and Activation | INFERRED | Database-level RENAME is transactional in PostgreSQL; not Aiven-verified |
| PostgreSQL 18 availability | VERIFIED | Service creation supported from 2025-09-25 |
| Connection limits | VERIFIED | Plan-dependent; 3-6 connections reserved for management/monitoring |
| Extensions | VERIFIED (curated) | Superuser-only/untrusted generally unavailable; advisory locks are built-in |
| Backups (PITR) | VERIFIED | Daily full + WAL every 5 min; restore creates forked service |
| In-place restore | NOT SUPPORTED | Aiven restores create a new service (fork) |
| Service rename | NOT SUPPORTED (in-place) | Fork-based migration required |

## 6. Impact on Candidate C

1. **Role separation is the biggest risk.** Candidate C's architecture depends on separating Restore and Activation roles with specific ownership and permission grants. Aiven's lack of superuser access and undocumented role-membership management means this cannot be assumed to work. This must be tested on a real Aiven instance before Candidate C can advance.

2. **Ownership transfer is not documented.** If Candidate C requires `REASSIGN OWNED` or arbitrary `ALTER ... OWNER TO`, this may not work on Aiven without `aiven_extras` or superuser access.

3. **Prepared transactions require explicit configuration.** If Candidate C uses 2PC for atomic activation, `pg.max_prepared_transactions` must be set above 0 with a service restart. This is a deployment step, not a blocker.

4. **In-place restore is not available.** Aiven's fork-based restore model conflicts with any architecture assuming in-place restore. Candidate C's backup/restore strategy must account for this.

5. **Database-level rename is expected to work.** `ALTER SCHEMA ... RENAME` and `ALTER TABLE ... RENAME` are standard PostgreSQL DDL and should work on Aiven, but this is inferred, not verified.

6. **Connection limits on small plans may constrain the gate mechanism.** Advisory locks and fencing tokens require connections; small plans (Developer/Free/Hobbyist) have very few available connections.

## 7. Limitations and Unproven Items

1. No Aiven account or service was created. All findings are based on documentation review, not direct testing.
2. Aiven's documentation does not cover all aspects of role management (SET ROLE, membership grants, REASSIGN OWNED). These are explicitly UNVERIFIED.
3. Transaction, locking, and atomicity behavior on Aiven is inferred from PostgreSQL documentation, not Aiven-verified.
4. Exact PostgreSQL patch version on Aiven was not verified.
5. Extension availability for a specific PostgreSQL 18 service was not checked.
6. `aiven_extras` function availability and capabilities were not tested.
7. No performance or load testing was performed on Aiven.

## 8. Overall Decision

Candidate C remains BLOCKED.

P2.12.3 provides a documented assessment of Aiven compatibility based on official Aiven and PostgreSQL documentation. The assessment identifies that:

- Role separation and ownership transfer (critical to Candidate C) are NOT documented as supported on Aiven and must be verified on a real instance.
- Prepared transactions, connection limits, extension availability, and fork-based restore are documented constraints that must be accounted for in the architecture.
- Database-level rename and transactional DDL are expected to work (inferred from PostgreSQL semantics).

The biggest blocker is role management: without superuser access and documented role-membership capabilities, Candidate C's Restore/Activation role separation cannot be assumed to work on Aiven. This must be resolved (via direct testing on a non-production Aiven instance or via Aiven support) before Candidate C can advance.

Next recommended focus: either verify role management on a non-production Aiven instance (if an account is available), or proceed to P2.12.4 (Activation safety and data loss prevention) if Aiven role management is deferred.

## 9. Cleanup

No disposable environment was created in this phase. No clusters, databases, or files outside the repository were created. Pre-existing untracked files (`b1test/`, `pg18/`, `pg18-install/`, `phase_a_evidence.patch`) were not touched.

## 10. Publication

Only `docs/audits/phase_b1_p2_12_3_aiven_compatibility.md` is committed on branch `review/phase-b1-p2-12-3-aiven-compat`. Merge and deploy are not performed.

🤖 Generated with Freebuff
Co-Authored-By: Freebuff <noreply@freebuff.com>
EOF
echo "written"