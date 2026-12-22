# P2.16 — Candidate C Final Architecture Decision

## 1. Executive Decision

**Candidate C (Trust Anchor / Backup Ledger — Staging Restore & Activation) is BLOCKED.**

The architecture has sound design elements and partial practical proof, but multiple essential conditions for approval are not met: database-enforced fencing is designed but not implemented or tested; drain and quiescence are designed but not end-to-end proven; dependency validator coverage has known gaps; and several Aiven role/ownership capabilities remain unproven. The decision follows directly from the evidence across P2.1–P2.15.

## 2. Evidence Baseline

Reports reviewed (all present in `docs/audits/`):

| Phase | Topic | Overall Status |
|---|---|---|
| P2.1–P2.4 | Restore fencing, protected restore, staging restore, activation safety | BLOCKED |
| P2.5–P2.9 | Transaction timeline, lock timeline, drop/lock queue, quiescence & fencing | PASS WITH CONDITIONS (crash recovery PASS; fencing application-dependent) |
| P2.10 | SQL transformation | PASS WITH CONDITIONS |
| P2.11 | Dependency migration | PASS WITH CONDITIONS |
| P2.12 | Dependency inventory validator | BLOCKED (incomplete coverage) |
| P2.12.1 | Function rename semantics | BLOCKED (text-based refs break) |
| P2.12.2 | Validator coverage | PASS WITH CONDITIONS (6/6 synthetic cases) |
| P2.12.3 | Aiven compatibility | BLOCKED (role mgmt unverified) |
| P2.12.4 | Activation safety & data loss | BLOCKED (drain, fencing, ownership) |
| P2.13 | Practical blocker resolution | BLOCKED (3 blockers unresolved) |
| P2.14 | Aiven read-only role proof | PASS WITH CONDITIONS |
| P2.15 | Aiven mutating proof (role/ownership) | PASS WITH CONDITIONS (3 tests passed, cleanup clean) |

Baseline commit: `d602ea45a1022cebc824a8d8ec6408e056b5ace2` (P2.15 report). All referenced reports exist and were reviewed.

## 3. Drain & Quiescence Assessment

| Capability | Status | Evidence |
|---|---|---|
| Admission block (ALLOW_CONNECTIONS false) | VERIFIED (PG docs) | P2.13 §3.1 |
| Application-level write cessation | REQUIRED (not DB-enforceable alone) | P2.13 §3.1 |
| pg_terminate_backend / pg_cancel_backend | VERIFIED (with privilege constraints) | P2.12.4 §3, P2.13 §3.1 |
| Drain verification (multi-criteria) | DESIGNED, not implemented or tested | P2.13 §3.1 |
| Prepared transaction resolution | VERIFIED (PG docs) | P2.12.4 §3, P2.13 §3.1 |
| Aiven-specific draining mechanism | NOT DOCUMENTED | P2.12.3 §4, P2.13 §3.3 |
| End-to-end drain proof | NOT PERFORMED | — |

**Assessment:** Drain is achievable in principle with application cooperation and multi-criteria verification. However, it is not end-to-end proven. The database cannot enforce write cessation alone; if the application does not implement write gating, drain fails. No Aiven-specific draining mechanism exists. Status: **PASS WITH CONDITIONS** (design sound, not proven).

## 4. Fencing Assessment

| Capability | Status | Evidence |
|---|---|---|
| Generation table + token design | DESIGNED, not implemented | P2.13 §4.1 |
| SELECT ... FOR UPDATE row locking | VERIFIED (PG 18 docs) | P2.13 §4.1 |
| Atomic validation + write (same transaction) | VERIFIED (PG 18 docs) | P2.13 §4.2 |
| Generation change serialization | VERIFIED (row lock blocks) | P2.13 §4.3 |
| All write paths covered | REQUIRES ENFORCEMENT (not done) | P2.13 §4.2 |
| Role-based bypass prevention | REQUIRES PRIVILEGE MANAGEMENT (not done) | P2.13 §4.2 |
| RLS as fencing | INSUFFICIENT (race condition) | P2.13 §4.4, P2.14 (BYPASSRLS) |
| Triggers without row lock | INSUFFICIENT | P2.13 §4.4 |
| Advisory locks | INSUFFICIENT (not system-enforced) | P2.9 §10, P2.13 §4.4 |
| Fencing implementation & testing | NOT PERFORMED | — |

**Assessment:** The database-enforced fencing design is sound on paper. However, it is not implemented, not tested, and requires revocation of direct write privileges on all protected tables. RLS, triggers without row locks, and advisory locks are insufficient alone. avnadmin has BYPASSRLS, so RLS cannot be relied upon. Status: **PASS WITH CONDITIONS** (design verified; implementation unproven).

## 5. Restore SQL & Dependency Safety

| Capability | Status | Evidence |
|---|---|---|
| Catalog-visible dependencies | COVERED by validator | P2.12.2 |
| SQL-standard body functions (BEGIN ATOMIC) | Survive rename (OID-based) | P2.12.1 |
| SQL string-body functions | Break on rename (text-based) | P2.12.1 |
| PL/pgSQL functions | Break on rename (text-based) | P2.12.1 |
| Dynamic SQL / constructed names | NOT DETECTABLE (false negatives) | P2.12, P2.12.2 |
| Views, rules, policies | OID-based (auto-follow rename) | P2.11 |
| Cross-schema dependencies | Text-based (may break) | P2.11 |
| Fail-Closed Validator | Catches unresolved deps; blocks activation | P2.12, P2.12.2 |
| Validator coverage completeness | INCOMPLETE (dynamic SQL, constructed names, stored names) | P2.12, P2.12.2 |

**Assessment:** The validator correctly blocks on unresolved dependencies (Fail-Closed). However, its coverage has known gaps: dynamic SQL, runtime-constructed identifiers, and stored names cannot be fully detected. Unresolved dependencies could cause unsafe activation if coverage gaps are exploited. The validator is a safety net but not a complete guarantee. Status: **PASS WITH CONDITIONS** (validator works for known cases; coverage gaps remain).

## 6. Activation & Data Loss Prevention

| Scenario | Risk | Status | Evidence |
|---|---|---|---|
| Rename with active transaction | Rename blocks on ACCESS EXCLUSIVE | Manageable (lock_timeout) | P2.12.4 §6 |
| Write after incomplete drain | In-flight writes fail or block | Mitigation defined, not tested | P2.12.4 §6 (D2) |
| Connection drop during activation | Transaction rolls back or commits | Manageable (idempotent writes) | P2.12.4 §6 (D3) |
| Rollback during rename | Rename undone (PG transactional DDL) | Protected | P2.12.4 §6 (D4) |
| Crash before/after commit | WAL recovery; rollback if pre-commit | Protected | P2.12.4 §6 (D5) |
| Uncertain commit result | Ambiguous state | Requires re-query | P2.12.4 §6 (D6) |
| Premature DROP of old generation | Data loss after commit; not rollback-reversible; PITR may recover | BLOCKER: no confirmed transfer gate | P2.12.4 §6 (D7) |

**Assessment:** Transactional DDL protects against crash/rollback. The primary data loss risk is premature DROP (D7) and incomplete drain (D2). The DROP gate (confirm transfer before DROP) is a design requirement but not implemented or tested. Status: **PASS WITH CONDITIONS** (risks identified; mitigations not implemented).

## 7. Aiven Role & Ownership Assessment

| Capability | Status | Evidence |
|---|---|---|
| avnadmin CREATEROLE, CREATEDB, BYPASSRLS | VERIFIED | P2.14 §3, P2.15 Test A |
| createrole_self_grant = inherit,set | VERIFIED | P2.14 §4, P2.15 Test A |
| CREATE WITH GRANT OPTION (DB + schema) | VERIFIED | P2.14 §5 |
| avnadmin member of pg_database_owner | VERIFIED | P2.14 §3 |
| SET ROLE to created role (actual) | VERIFIED (P2.15) | P2.15 Test B |
| ALTER TABLE OWNER TO (actual) | VERIFIED (P2.15) | P2.15 Test C |
| CREATE ROLE (actual) | VERIFIED (P2.15) | P2.15 Test A |
| Cleanup (role/schema/table/grants) | CLEAN (P2.15) | P2.15 §7-8 |
| ALTER SCHEMA OWNER TO | NOT TESTED | — |
| REASSIGN OWNED | NOT TESTED | — |
| Full ownership chain (restore→staging→outbox) | NOT TESTED | — |
| aiven_extras installation | NOT TESTED | — |
| max_prepared_transactions = 0 | VERIFIED (disabled) | P2.14 §6 |
| max_connections = 20 (small plan) | VERIFIED | P2.14 §6 |
| avnadmin BYPASSRLS | VERIFIED (RLS insufficient alone) | P2.14 §6 |

**Assessment:** P2.15 provides strong practical proof that role creation, SET ROLE, and ALTER TABLE OWNER TO work on this Aiven instance. However, ALTER SCHEMA OWNER TO, REASSIGN OWNED, and the full ownership chain were not tested. The BYPASSRLS capability means RLS alone cannot be used for fencing. max_prepared_transactions=0 means 2PC is disabled by default. Status: **PASS WITH CONDITIONS** (key capabilities proven; full chain unproven).

## 8. Consolidated Decision Matrix

| Area | Evidence Source | Status | Blocking Reason | Required Condition |
|---|---|---|---|---|
| Drain & Quiescence | P2.9, P2.12.4, P2.13 | PASS WITH CONDITIONS | Not end-to-end proven; requires application cooperation; no Aiven-specific draining mechanism | Implement and test full drain sequence on non-production |
| Database-Enforced Fencing | P2.9, P2.12.4, P2.13 | PASS WITH CONDITIONS | Design not implemented or tested; direct write privileges not revoked | Implement generation table + fenced write path; revoke direct writes; test concurrent rejection |
| Restore SQL & Dependency Safety | P2.10, P2.11, P2.12, P2.12.1, P2.12.2 | PASS WITH CONDITIONS | Validator coverage gaps (dynamic SQL, constructed names, stored names) | Extend validator coverage; Fail-Closed must remain default |
| Activation & Data Loss Prevention | P2.4, P2.12.4 | PASS WITH CONDITIONS | Premature DROP not rollback-reversible; no confirmed transfer gate; drain not proven | Implement DROP gate (confirm transfer); test drain; document PITR recovery |
| Aiven Role & Ownership | P2.12.3, P2.14, P2.15 | PASS WITH CONDITIONS | ALTER SCHEMA OWNER TO not tested; REASSIGN OWNED not tested; full chain not tested; max_prepared_transactions=0 | Test remaining ownership operations; configure 2PC if needed |
| Recovery & Crash Safety | P2.9 | PASS | Crash recovery (WAL) proven; prepared transactions persist and require resolution procedure | Document prepared transaction resolution procedure |
| Candidate C Overall | All phases | **BLOCKED** | Multiple essential conditions not met | See §10 |

## 9. Remaining Blockers

1. **Fencing is not implemented.** The design is sound but no code exists. Direct write privileges are not revoked. All write paths do not use the fenced interface. This is the most critical safety gap.

2. **Drain is not end-to-end proven.** The sequence is designed and individual components are verified, but the full drain (admission block → write cessation → session handling → verification) has not been executed or tested.

3. **Validator coverage has known gaps.** Dynamic SQL, runtime-constructed identifiers, and stored names cannot be fully detected. The Fail-Closed validator blocks on unresolved deps, but gaps could allow unsafe activation if exploited.

4. **Premature DROP is not rollback-reversible.** A committed DROP cannot be undone by transaction rollback. Backup/WAL PITR may recover but requires separate restore effort. No confirmed transfer gate exists.

5. **Aiven role/ownership partially unproven.** ALTER SCHEMA OWNER TO, REASSIGN OWNED, and the full ownership chain (restore→staging→outbox) were not tested. max_prepared_transactions=0 means 2PC is disabled by default.

6. **Application dependency.** Fencing and advisory locks depend on application cooperation. PostgreSQL alone cannot stop a non-cooperating worker without terminate or revoke.

## 10. Conditions for Approval (Not Met)

For Candidate C to be approved, ALL of the following must hold:

| # | Condition | Met? |
|---|---|---|
| 1 | No unresolved blocker for data loss prevention | No — premature DROP and incomplete drain remain |
| 2 | All write paths under mandatory fencing | No — fencing not implemented |
| 3 | Drain and quiescence provable | No — not end-to-end tested |
| 4 | Unresolved dependencies don't cause unsafe activation | Partially — Fail-Closed blocks, but coverage gaps exist |
| 5 | Recovery and crash behavior reliable | Yes — WAL recovery proven; prepared tx resolution needed |
| 6 | Aiven constraints compatible with required operations | Partially — key ops proven, full chain unproven |

Conditions 1, 2, 3, and 6 are not fully met. Therefore, Candidate C cannot be approved.

## 11. Final Architecture Decision

**BLOCKED**

Candidate C is not approved. The architecture has merit and partial proof, but essential safety conditions are unmet:

- Database-enforced fencing is designed but not implemented or tested.
- Drain and quiescence are designed but not end-to-end proven.
- Dependency validator coverage has known gaps that could allow unsafe activation.
- Premature DROP is not rollback-reversible and has no confirmed transfer gate.
- Aiven role/ownership capabilities are partially proven (table ownership transfer works; schema ownership transfer and full chain unproven).
- Application-level cooperation is required for fencing and drain, and cannot be guaranteed for non-cooperating workers.

The decision is not REJECTED because the design has sound elements and partial practical proof. It is not APPROVED WITH CONDITIONS because the unmet conditions are fundamental (implementation not done, not merely configuration). Candidate C remains BLOCKED until the conditions in §10 are fully met.

## 12. Scope & Limitations

1. This phase is read-only. No connections, tests, or changes were made to any environment.
2. All findings are based on existing reports (P2.1–P2.15). No new research or testing was performed.
3. The decision is based on documented evidence, not implementation experience.
4. No merge or deploy was performed.
5. V9.3, V8.4, Outbox, and Phase A remain untouched.
6. Pre-existing untracked files were not modified.

## 13. Publication

Only `docs/audits/phase_b1_p2_16_candidate_c_final_architecture_decision.md` is committed on branch `review/phase-b1-p2-16-final-architecture-decision`. Merge and deploy are not performed.

🤖 Generated with Freebuff
Co-Authored-By: Freebuff <noreply@freebuff.com>
EOF
echo "written"