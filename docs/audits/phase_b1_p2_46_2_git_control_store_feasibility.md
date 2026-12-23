# P2.46.2 — Git Control Store Practical Feasibility Assessment

Status: Read-only feasibility assessment. No implementation, branch-rule change, database connection, Worker run, Restore, or external publication was performed.

Date: 2026-12-23

## 1. Executive decision

**FEASIBLE WITH CONDITIONS**

GitHub can serve as the durable control store for the Publication Safety Gate, but not in the repository's current configuration. The repository is public, a set of branch rules can be created on public repositories, and Actions already default to read-only workflow permissions. Documented Contents API behavior supports conditional single-file updates with a blob SHA and 409 conflicts.

The decisive gaps are configuration, not a Git-store impossibility:
- No `publication-control` branch or ruleset exists yet.
- There is only one repository collaborator (admin), so separation of duties (restorer distinct from approver) cannot currently be enforced.
- Local/manual workers have no verified read-only GitHub credential; the existing `GH_TOKEN` is broad (`repo`, `workflow` scopes with admin repository permission).
- Commits are not signed or verified; commit signing is not enforced.
- Per-side-effect read volume and failure behavior are not implemented or measured yet.

## 2. Verified Git baseline

| Item | Observed |
|---|---|
| Source branch | `review/phase-b1-p2-30-safe-test-mode` |
| Expected source HEAD | `bb8a6fde3a1fb7702f067036aeccc36d24f364b6` |
| P2.46.1 commit present | Yes: `1c75b99a2efd422b0a1117f7f66a4b65ba6e0f14` |
| P2.46.1 file at commit | `docs/audits/phase_b1_p2_46_1_publication_safety_gate_corrections.md`, 156 lines |
| Report branch | `review/phase-b1-p2-46-2-git-control-feasibility` |
| Parent commit | `1c75b99a2efd422b0a1117f7f66a4b65ba6e0f14` |
| Changed file scope | Only `docs/audits/phase_b1_p2_46_1_publication_safety_gate_corrections.md` is used as design input; only the new P2.46.2 report is added on the report branch |
| Untracked workspace files | Pre-existing `b1test/`, `pg18/`, `pg18-install/`, `phase_a_evidence.patch` untouched |

The P2.46.1 design report was used as the authoritative design input. No discrepancy was found.

## 3. Findings matrix

| Area | Result | Summary |
|---|---|---|
| A — Branch protection | **PASS** | Repository is public and the inspected token has admin permission; rulesets endpoint is readable. However, zero rulesets and no branch protection exist today; `publication-control` does not exist. Rules must be created and verified before implementation. |
| B — Read-only Worker/Actions access | **UNVERIFIED** | Actions default workflow permission is `read` and repo-scoped workflow `contents: read` is available. Local/manual read-only access is not verified; the existing token is broad with `repo, workflow` scopes and admin permission. |
| C — Operator/Approver write and concurrency | **BLOCKED** (current access state) | Contents API conditional update with blob `sha` and 409 conflict is documented. Actual single-file updates are atomic. But there is only one collaborator with admin rights, so separation of duties cannot be enforced; commits are unsigned (`verified=false`, reason `unsigned`); no signing or review rule exists. |
| D — API rate limits and availability | **PASS** | Documented limits support the expected low read volume: 5,000 requests/hour for authenticated users and 1,000 requests/hour per repository for `GITHUB_TOKEN`. Actual production read volume is unmeasured. Fail-closed behavior on outages/rate limits is a design requirement, not implemented yet. |

## 4. Detailed evidence

### A — Branch protection and repository shape

| ID | Result | Finding and exact evidence | Source | Proves | Remains unproven |
|---|---|---|---|---|---|
| A1 | PASS | Repository API: `private=false`, `visibility=public`, `default_branch=main`, `archived=false`, owner type `User`. Inspected token repository permissions: `admin=true, maintain=true, push=true, triage=true, pull=true`; OAuth scopes: `repo, workflow`. Rulesets list endpoint returns HTTP 200 with `ruleset_count: 0`. | Actual GET `/repos/jkiani89/middle-east-news-bot`, `/repos/.../rulesets` on 2026-12-23 | The repository is public and the inspected identity can manage repository rules. | Whether another admin/owner identity exists and what rules will be created. |
| A2 | PASS (absence verified) | `GET /repos/.../branches/main/protection` → 404 "Branch not protected". `GET /repos/.../rules/branches/main` → 200 with count 0. `GET /repos/.../branches/publication-control` → 404 "Branch not found". | Actual read-only API probes | No protection rule, no ruleset, and no control branch currently exist. | Nothing; absence is directly inspected. |
| A3 | UNVERIFIED | Ruleset capability: GitHub documentation says rulesets are available in public repositories with GitHub Free. Documented rules can restrict who can push, block force pushes, and block deletion. No rule was created or tested because writes are prohibited. | GitHub Docs: "Available rules for rulesets"; "About rulesets" | Ruleset feature is available on public repositories by plan documentation. | Actual behavior of force-push deletion prevention, admin bypass configuration, and the current repository after a rule is created. |
| A4 | PASS | `GET /repos/.../actions/permissions` → `enabled=true`, `allowed_actions=all`. `GET /repos/.../actions/permissions/workflow` → `default_workflow_permissions=read`, `can_approve_pull_request_reviews=false`. Workflow files: `cron.yml` and `daily_card_test.yml` have no `permissions:` block, so they inherit the repository default read; `audit-export-270.yml` declares `contents: read`; `restore-drill.yml` job declares `contents: read`; `keepalive.yml` declares `contents: write` and `actions: write` and uses `GITHUB_TOKEN`. | Actual repository settings API and workflow files at the report parent | Default Actions permissions are read-only, and read-only scope can be declared per workflow. The keepalive workflow is broader than read-only. | Whether repository default will remain read; explicit `contents: read` is not yet set on publication workflows. |
| A5 | PASS | The control branch can be an orphan branch containing only `gate-state.json`, independent of `main` and application branches. The repository is public, so the control document is readable by anyone; it must contain no secrets. | Design structure plus repository visibility evidence | No merge/deploy of the application can modify an independent control branch by default. | Whether branch/signing rules will be configured; public visibility of gate metadata. |
| A6 | UNVERIFIED | Contents API updates are direct commits. If a ruleset requires pull requests and approvals, a direct Contents API update is blocked. Updating through a PR with review is compatible in principle, but the exact review/bypass configuration was not tested. | GitHub Docs: Contents API; ruleset docs | Rules and update workflow interact and must be chosen together. | Which update path (PR review or designated bypass identity) works in this repository. |

### B — Worker and Actions read-only access

| ID | Result | Finding and exact evidence | Source | Proves | Remains unproven |
|---|---|---|---|---|---|
| B1 | PASS | Actions provides built-in `GITHUB_TOKEN`. Repository default workflow permission is `read`; workflow files can restrict further with `permissions: { contents: read }` (see `audit-export-270.yml`). | Repo settings API; workflow files; GitHub Docs "Automatic token authentication" | Publication workflows can read `gate-state.json` with a read-only token and no write permission. | Whether all publication workflows will receive explicit `contents: read`; currently cron/daily card rely on default. |
| B2 | UNVERIFIED | Only one local token was available in this environment: classic OAuth scopes `repo, workflow` with admin/push repository permission. No dedicated read-only fine-grained token or GitHub App credential was found or verified. | Actual token scope headers and repository permissions (values not displayed) | Existing local token is over-privileged for a read-only worker and cannot be treated as least privilege. | Availability of a read-only local credential; creating one is outside this phase. |
| B3 | BLOCKED (current state) | Using the existing broad `GH_TOKEN` for local/manual workers would expose write capability. No read-only credential was verified for local or manually started Worker processes. | Local token metadata only; no secret values inspected or printed | Access separation for local/manual processes is not achieved today. | Whether a fine-grained read-only PAT or read-only GitHub App installation token can be issued and stored by the owner. |

### C — Operator/Approver write access and conditional updates

| ID | Result | Finding and exact evidence | Source | Proves | Remains unproven |
|---|---|---|---|---|---|
| C1 | PASS (documented) | Contents API "Create or update file contents": `sha` is required when updating an existing file; response codes include `409 Conflict`; classic tokens need `repo` scope. The docs warn parallel create/update/delete requests conflict and must be serial. | GitHub Docs: REST API endpoints for repository contents | Stale-SHA updates are rejected as conflicts by documented behavior; operators must serialize updates. | Live conflict behavior in this repository was not tested because writes are prohibited. |
| C2 | PASS (documented) | One Contents API update creates one commit containing the complete `gate-state.json`; status/incident/approval/review items in the single file change atomically at commit level. | GitHub Docs: Contents API | Single-file state transitions are atomic from a reader's point of view. | No live write test; protection rules for non-API pushes are not configured. |
| C3 | PASS | Inspected P2.46.1 commit: author login `codebuff-team`, committer login `codebuff-team`, author/committer date `2026-12-23T21:30:15Z`. GitHub API records commit identity and time. | Actual GET `/repos/.../commits/1c75b99a2efd422b0a1117f7f66a4b65ba6e0f14` | Commit author/committer metadata and timestamps are recorded. | Trustworthiness of identity if tokens are shared; metadata is attribution, not proof of a person. |
| C4 | PASS (unsigned verified) | Commit verification: `verified=false`, `reason=unsigned`, `has_signature=false`, `has_payload=false`. No ruleset requires signed commits (`ruleset_count=0`). | Actual GitHub commit API and rulesets API | Commits are not cryptographically signed and no signing enforcement exists. A normal commit must not be described as signed. | Whether signing will be configured and verified; no claim of signed approval is valid now. |
| C5 | BLOCKED (current state) | Collaborators listing: `collaborator_count=1`, `role_names=[admin]`, `admin_count=1`. No PR review rule exists. The same identity can close and open the Gate; a distinct release approver cannot be enforced today. | Actual GET `/repos/.../collaborators?per_page=100`; ruleset/rules probes | With one admin identity, separation of duties between Restore operator and release approver is not enforceable. | Whether a second trusted identity can be added and PR review rules configured. |

### D — API rate limits, read freshness, and availability

| ID | Result | Finding and exact evidence | Source | Proves | Remains unproven |
|---|---|---|---|---|---|
| D1 | PASS (documented and observed) | Authenticated REST primary limit: 5,000 requests/hour. `GITHUB_TOKEN` in Actions: 1,000 requests/hour per repository. Unauthenticated: 60/hour. Observed `/rate_limit`: core limit 5000, remaining 4969. | GitHub Docs "Rate limits for the REST API"; actual `/rate_limit` response | Primary quotas are sufficient for the current expected low-volume read model. | Actual production read count; Actions `GITHUB_TOKEN` quota is shared across all workflows in the repository. |
| D2 | PASS (documented) | Secondary limits include no more than 100 concurrent requests, no more than 900 points/minute for REST endpoints, and no more than 80 content-generating requests/minute or 500/hour. Most REST GET counts as 1 point. Rate-limit responses are 403 or 429; clients must honor `retry-after` and `x-ratelimit-reset`. | GitHub Docs "Rate limits for the REST API" | Fresh GET reads consume low quota compared with creates. Writes are much rarer. | Secondary limits are undocumented in some cases and change without notice; no testing was done. |
| D3 | UNVERIFIED | No production measurement exists. Estimate from code: immediate publish max 5 per run; daily card 1–2 destinations; flag alert 1; admin alert up to a few per run with cooldown; slot briefing around two slots/day, each with several chunks plus admin report; daily report occasional. With one fresh GET before each external call, expected volume is likely well below a few hundred reads per hour, but this is an estimate only. | Code paths from P2.45/P2.46 plus this session; GitHub limits above | The design is plausible under documented quotas. | Actual per-run/per-hour call counts, chunk counts, and peak concurrency. |
| D4 | PASS (requirement) | On read failure, timeout, 403/429, non-200, malformed JSON, or schema/incident mismatch, the worker must treat the gate as CLOSED. No cached OPEN is allowed. Rate-limit headers exist and must be respected. | P2.46.1 design; GitHub Docs on rate limit headers and errors | Fail-closed behavior can be implemented using documented signals. | Implementation and test proof; no code was changed. |
| D5 | UNVERIFIED | GitHub availability during an incident is not guaranteed by this assessment. Actions workers run on GitHub infrastructure; if GitHub is unavailable, workflows may not start and local workers cannot read the control file, so effective state is CLOSED. | Design reasoning; no outage test | Fail-closed direction is consistent. | Actual outage behavior and recovery time; no SLA claim is made. |
| D6 | PASS (with B2 gap) | GitHub Actions and any long-running worker that can reach `api.github.com` over HTTPS read the same branch file. With a fresh read per side effect, no local cache can return an old OPEN. | P2.46.1 design; repository access evidence | Shared current state is technically possible from both process types. | End-to-end implementation and local read credential. |

## 5. Security and operational risks

1. **Single collaborator blocks separation of duties (material).** Only one admin identity exists. The Gate can be closed and opened by the same person. This is a process/access gap that rules alone cannot fix without a second identity.
2. **No signing or review enforcement.** P2.46.1's approval is currently an unsigned commit. Commit author metadata is attribution only. Do not treat it as cryptographic proof unless signing is enabled and verified.
3. **Local worker credential is over-privileged.** The existing token can write the repository. It must not be used as the Worker's gate-read credential. A read-only credential is required and unverified.
4. **No branch or ruleset exists.** Until a ruleset blocks force pushes, deletion, and unauthorized direct pushes, an operator or token could rewrite or delete the control branch history.
5. **Fresh-read quota and availability.** Every external call now depends on GitHub API availability and quota. `GITHUB_TOKEN` is limited to 1,000 requests/hour per repository and is shared across workflows. A 403/429/outage or malformed document must always produce CLOSED.
6. **Conditional update path must match protection rules.** Direct Contents API writes conflict with a PR-review rule unless a supported bypass/review path is chosen and tested. Concurrent operator writes rely on SHA conflict handling and operator retry after re-read.
7. **TOCTOU remains.** A fresh read cannot cancel an already-sent Telegram/Telegraph request. Stop-and-wait before Restore remains mandatory.
8. **Public repository.** Gate state, incident IDs, and review metadata on a public branch are world-readable. They must never contain message contents, tokens, or secrets.
9. **History rollback.** Git history is not immutable at the server level if an admin rewrites or deletes the branch. Branch protection must block force pushes/deletion; admin bypass policy must be explicit.

## 6. Minimum conditions before implementation

1. Create the `publication-control` branch and configure a ruleset that blocks deletion, blocks force pushes, restricts direct pushes to the designated operator/approver path, and documents admin bypass policy. Verify the actual rule behavior before use.
2. Establish a second trusted identity for release approval, distinct from the Restore/closure actor, and configure a review path or explicit approval procedure that enforces that separation. Do not rely on the same admin account for both roles.
3. Provide a dedicated read-only credential for local/manual Workers (fine-grained token or GitHub App with contents read only). Add explicit `permissions: contents: read` to `cron.yml` and `daily_card_test.yml`; do not give publication workflows write permission; never reuse the broad local token.
4. Decide whether commit signing is required. If yes, enable and verify signature enforcement and sign approval commits. If no, treat the control history as unsigned audit metadata, not cryptographic proof.
5. Validate the conditional single-document update (stale SHA → 409, concurrent update reconciliation) in a safe non-production test before relying on it.
6. Implement the Gate module with: fresh read before every external side effect; no cached OPEN; fail-closed on any read error/rate-limit/malformed or mismatched state; incident/epoch-bound approval; unresolved-item blocking; durable audit fields in the single control document.
7. Keep the operational stop-and-wait before Restore and the full close → stop → backup → restore → verify → reconcile → review → approve → open sequence.

## 7. Final decision

- Git Control Store viability: **FEASIBLE WITH CONDITIONS** (GitHub is viable after the conditions above).
- Actual repository settings changed: **No**.
- Implementation authorized: **No**.
- Restore authorized: **No**.
- Candidate C status: **BLOCKED**.
