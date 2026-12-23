# P2.46.3 — Publication Control Store Security Implementation Plan

Status: Planning and read-only verification only. No branch, collaborator, ruleset, credential, code, workflow, database, Worker, Telegram, Telegraph, or Restore action was taken.

Date: 2026-12-23

## 1. Executive decision

**READY WITH CONDITIONS**

The security plan is ready for owner review. Four items still need a direct user/owner decision before implementation:
1. Select the independent Approver identity (second GitHub account) and confirm the Operator identity.
2. Choose the update path for closing the Gate: PR approval for every control change, or an emergency-close exception with a compensating control.
3. Approve the read-only Worker credential model and create the local read-only credential.
4. Decide whether cryptographic commit signing is required.

Gate implementation is not authorized by this phase. Restore is not authorized. Candidate C remains BLOCKED.

## 2. Verified Git baseline

| Item | Observed |
|---|---|
| Reference branch | `review/phase-b1-p2-46-2-git-control-feasibility` |
| Parent / expected HEAD | `2346abe0875ad5e3ca9f0db51ccd178da37ec99b` |
| Match with expected baseline | Yes |
| P2.46.1 report read | `docs/audits/phase_b1_p2_46_1_publication_safety_gate_corrections.md` (123 non-empty lines) |
| P2.46.2 report read | `docs/audits/phase_b1_p2_46_2_git_control_store_feasibility.md` (88 non-empty lines) |
| Report branch | `review/phase-b1-p2-46-3-control-store-security-plan` |
| Parent of report branch | `2346abe0875ad5e3ca9f0db51ccd178da37ec99b` |
| Only file added by this phase | `docs/audits/phase_b1_p2_46_3_control_store_security_implementation_plan.md` |
| Untracked workspace files | Pre-existing `b1test/`, `pg18/`, `pg18-install/`, `phase_a_evidence.patch` untouched |

Verified facts from P2.46.2 that this plan relies on:
- Repository is public, owner type `User`, default branch `main`.
- Inspected token has repository admin permission; repository has exactly one collaborator with admin role.
- Rulesets count is 0; `main` is unprotected; `publication-control` does not exist.
- Actions default workflow permission is `read`; `can_approve_pull_request_reviews=false`.
- `cron.yml` and `daily_card_test.yml` have no `permissions:` block; `audit-export-270.yml` and `restore-drill.yml` use `contents: read`; `keepalive.yml` uses `contents: write` and `actions: write`.
- P2.46.1 commit `1c75b99a2efd422b0a1117f7f66a4b65ba6e0f14` is verified unsigned (`verified=false`, reason `unsigned`).
- Local `GH_TOKEN` is a classic token with `repo, workflow` scopes and admin repository permission; it is not acceptable as a Worker read credential.
- Documented limits: 5,000 requests/hour for authenticated users; 1,000 requests/hour per repository for `GITHUB_TOKEN`; secondary limits apply.

## 3. Operator/Approver access plan

Status: **USER DECISION REQUIRED** (second identity not selected).

### 3.1 Roles and minimum permissions

| Role | Minimum GitHub access | Must not have |
|---|---|---|
| Restore Operator (closes Gate, records incident/review items, prepares control PR) | Repository write access or fine-grained token with Contents write on this repository only. Must be able to push a branch and open a pull request. | Repository admin; ruleset bypass; permission to approve/merge their own release PR. |
| Independent Approver (reviews evidence, approves OPEN) | Repository write access (so the approval counts toward required reviews) or admin as owner. Must be a different GitHub account from the Operator. | Ability to bypass the review rule automatically; shared credential with Operator. |
| Worker / runtime | Contents read only (see section 4). | Any write permission; ruleset bypass; admin. |

Notes:
- GitHub repository permissions are repository-level, not branch-level. Branch-level restriction is provided by the ruleset and by not granting bypass to the Operator.
- Fine-grained tokens can be limited to this repository and specific permissions. A classic `repo` token is not required for the Operator; if a human-operated account is used, its repository role and ruleset determine branch write.
- The repository is user-owned (not an organization), so organization teams/custom roles are not currently available. A second GitHub user account is the simplest available mechanism. If the owner later moves the repository to an organization, teams can be used instead.

### 3.2 Actions that require two people

- Any change from `CLOSED` to `OPEN` for a Restore incident requires an approving review by the Approver identity, different from `incident.closed_by` and different from the author of the OPEN change.
- New Restore/incident creation, closing, reconciliation entries, and review-item decisions may be prepared by the Operator. Setting an item to `resolved` must be an explicit human action with evidence; automation may add unresolved items only.
- Closing is a safety action. See section 5.4 for the conflict between "close without approval" and strict PR approval.

### 3.3 Can separation of duties be enforced with available GitHub controls?

Supported capability (documented):
- Rulesets support requiring pull requests, required approving review count, dismissal of stale approvals on push, and requiring approval of the most recent push by someone other than the pusher.
- Approvals must come from reviewers with write or admin permission, or designated code owners/reviewers.
- A user cannot approve their own pull request.

Proposed enforcement:
- Ruleset on `publication-control` requires a PR and at least one approval, dismisses stale approvals, requires last-push approval, and does not include the Operator in the bypass list.
- Operator opens the PR; Approver reviews and approves; then the PR is merged.
- If the Operator is not an admin and is not in the bypass list, the Operator cannot merge an unapproved change to the control branch.

Constraints and limits:
- The repository owner/admin can edit or disable rulesets; GitHub controls cannot fully prevent a repository admin from abusing admin power. Only a trusted owner should hold admin, and admin actions are auditable but not blocked by this design.
- With the current single collaborator, none of this enforces a second person. A real second GitHub identity is required.
- If the second identity is a shared account or the same person's second account, separation is procedural, not identity-verified.

### 3.4 Owner information required before a second identity is added

- GitHub username of the proposed Approver and confirmation that it is controlled by a different person/authority.
- Which account is the Restore Operator (current owner account or another account).
- Whether the current admin account remains the repository owner/admin for ruleset management.
- Whether the repository will stay user-owned or move to an organization (affects teams/custom roles).
- The user's decision on section 5.4 (strict PR approval for closing vs emergency-close exception).

The Approver identity is **USER DECISION REQUIRED**. No identity was invented or invited.

## 4. Read-only Worker credential plan

Status: **READY WITH CONDITIONS** (Actions path ready; local credential must be created by the owner).

### 4.1 GitHub Actions (production Worker)

- Use the built-in `GITHUB_TOKEN`, not a personal token. Repository default is already `read`.
- Add an explicit workflow/job permission declaration: `permissions: { contents: read }` to publication workflows (`cron.yml`, `daily_card_test.yml`) and any future publication workflow. This prevents inheriting broader defaults if repository settings change later.
- Do not grant `contents: write` or `pull-requests: write` to these workflows.
- `keepalive.yml` currently has `contents: write` and `actions: write`. It is not a publication path, but it must be reviewed so it cannot write `publication-control`; the ruleset blocks writes without PR approval, and the workflow should not be used to modify control data.
- Documented limit: `GITHUB_TOKEN` = 1,000 requests/hour per repository, shared across workflows. Keep fresh-read checks lean and monitor `x-ratelimit-remaining`.

### 4.2 Local/manual Worker execution

- Use a separate fine-grained personal access token (or a read-only GitHub App installation token) belonging to a dedicated runtime identity if available.
- Restrict repository access to `jkiani89/middle-east-news-bot` only.
- Repository permission: **Contents: Read-only** (the documented permission for reading repository contents). No other repository permission is needed. Fine-grained tokens always include read-only access to all public repositories; this repository is public, and the token must not receive write permissions anywhere.
- With Contents read-only, the token cannot update/delete files through the Contents API (those endpoints require Contents write). This enforces no-write access at the API permission layer.
- Do not reuse the existing broad admin `GH_TOKEN` for Workers.
- Storage: place the token in an untracked local secret file or runtime environment injected by the operator (for example an untracked `.env.local` with restricted file permissions, or the platform's secret mechanism for the long-running process). Never put it in Git, command-line arguments, reports, or logs.
- Expiration/rotation: fine-grained tokens support an expiration date; set a short bounded lifetime (for example 90 days or less) and rotate before expiry. GitHub automatically revokes a token at expiration. Keep a documented revocation step; rotate immediately if exposed. A token pushed to a public repository is automatically revoked by GitHub.
- Failure handling: missing, expired, revoked, or rate-limited token produces a gate read failure → effective `CLOSED`. The Worker must alert the operator and must not fall back to any other token or cached `OPEN`.
- The owner must create the credential; this phase does not request, create, expose, or store any token.

### 4.3 Local read-only test

Before Gate implementation, verify in a safe non-production test that the read-only credential can:
- read `gate-state.json` from `publication-control` via HTTPS;
- not update or delete `gate-state.json` (write attempt must be refused; do the refusal test only in the authorized setup phase, not now).

## 5. Branch protection/ruleset specification

Status: **READY WITH CONDITIONS** — specification only; nothing is active.

### 5.1 Supported capability (documented)

- Branch rulesets can target a branch pattern and apply rules for deletion, non-fast-forward (force push), pull request review requirements, and signed commits (plan availability to be confirmed when configuring).
- Rulesets can require pull requests, required approving review count, dismiss stale approvals on push, and require approval of the most recent push by someone other than the pusher.
- Rulesets can restrict who can bypass rules; eligible bypass actors include admins, maintain/write roles, teams, and apps, with an option "for pull requests only".
- Repository admins/owners can change or disable rulesets; this cannot be prevented by GitHub itself.

### 5.2 Current repository configuration (verified in P2.46.2)

- Rulesets count: 0.
- `main` branch protection: none (`Branch not protected`).
- `publication-control` branch: does not exist.
- Required signed commits: not configured.
- Only one repository collaborator, admin role.
- Actions default token permission: read.

### 5.3 Proposed future configuration (not created)

Target: branch `publication-control` (orphan branch containing only `gate-state.json`; exact ref `refs/heads/publication-control`).

Minimum ruleset:
1. **Deletion**: block deletion of the branch.
2. **Non-fast-forward**: block force pushes and history rewrite.
3. **Pull request required**: changes enter only through a PR; required approving reviews = 1; dismiss stale approvals on new commits; require approval of the last push by someone other than the pusher.
4. **Required reviewer**: require the designated Approver (or Approver team if moved to an organization) via required reviewer rule or CODEOWNERS. If only branch-wide review count is used, the single JSON file means every change requires that approval.
5. **Bypass list**: do not include the Operator, Workers, or any automation token. If the Approver needs a bypass, use "for pull requests only" and document it; admin bypass remains an owner-trust limitation.
6. **Branch creation**: after the control branch is created and initialized, add a creation restriction so no other ref matching the control pattern can be created unintentionally.
7. **Signed commits (conditional)**: only if the owner chooses signing in section 6; enable and verify the rule, do not assume availability on the plan.
8. **Workers**: read-only, no bypass, no write role.

File protection:
- The control branch contains only `gate-state.json`, so branch-level PR approval protects the file from unintended modification.
- Additional validation of the JSON schema and invariants is a Worker-side read check (Gate implementation, not in this phase), not a GitHub rule.
- Never use a ruleset that allows direct Contents API updates by the Operator; that would bypass the independent approval. The normal update path is a PR from a work branch, reviewed by the Approver, merged into `publication-control`.

Recovery from invalid/malformed document:
- Readers fail closed on any malformed, unreadable, or schema-invalid document.
- Recovery is a new PR that reverts `gate-state.json` to the last verified valid commit (or writes a corrected CLOSED document), reviewed and approved by the Approver.
- Recovery never auto-opens the Gate; the corrected document must still satisfy the current incident/epoch rules.
- If GitHub is unavailable, no write or open is possible; the Gate remains effectively CLOSED.

### 5.4 Conflict between "close without approval" and strict PR protection

P2.46.1 requires the Operator to be able to close the Gate without approval. A strict ruleset that requires a PR approval for every update also blocks an unapproved emergency close. Two options require an owner decision:

| Option | Behavior | Trade-off |
|---|---|---|
| **Option 1 (recommended for strict review):** all updates, including CLOSED, go through a PR approved by the Approver | Separation of duties is technically enforced for every change | Emergency close waits for the Approver; if the Approver is unavailable, closing is delayed. The operator must have an on-call approval path. |
| **Option 2 (fast close):** allow the Operator a narrow bypass for emergency close commits | Close is immediate without approval | The bypass can technically also push OPEN without review. Enforcement of "no self-open" then depends on audit detection, post-incident review, and worker validation of approval fields, not pure GitHub controls. This weakens the separation guarantee. |

**USER DECISION REQUIRED** on Option 1 vs Option 2.

## 6. Signing and audit integrity assessment

Status: **READY WITH CONDITIONS** / signing decision **USER DECISION REQUIRED**.

### 6.1 Is cryptographic signing necessary?

- It is not required for the operational goal (preventing duplicate publication after Restore): access control, PR approval, fail-closed reads, incident/epoch binding, and unresolved-item blocking address that risk.
- It becomes necessary if the threat model requires non-repudiation or protection against a compromised GitHub account/token that can forge commit author metadata. GitHub commit author/committer fields are attribution, not cryptographic proof.
- Verified fact: the P2.46.1 commit and current normal commits are unsigned (`verified=false`, reason `unsigned`). Do not describe them as signed.
- Whether a `required_signatures` rule is available on this repository's plan is UNVERIFIED until configured; rulesets are documented as available on public repositories, but signing enforcement was not tested.

### 6.2 Do signed commits alone provide separation of duties?

No. One person with signing ability can sign both a CLOSED and an OPEN commit. Separation of duties requires a distinct identity and an independent review rule (section 5). Signing strengthens identity proof; it does not replace review.

### 6.3 Minimum audit requirements (independent of signing)

- Operator and Approver appear as distinct GitHub logins in the control history and PR reviews.
- Opening commit records `approval.incident_id`, `approval.epoch`, `approved_by` (Approver login), `approved_at`, and `evidence_ref` (PR number, review ID, evidence location).
- The approval must reference the current incident and epoch; a new incident increments the epoch and clears approval. Old approvals are rejected by Worker validation.
- PR review approval is tied to the exact PR head commit; new commits dismiss stale approval and require re-approval.
- Commit timestamps and identities are recorded by GitHub as audit metadata; they are not a trusted timestamp or signature unless signing is enabled and verified.
- If signing is chosen: enable signed-commit verification, require the ruleset rule, verify each Gate approval commit shows `verified=true`, and keep a documented signing-key recovery procedure.

## 7. Ordered implementation sequence

Smallest safe order; **these steps are not executed in this phase**.

| # | Step | Who must act |
|---|---|---|
| 1 | Select and confirm the independent Approver identity and the Operator identity | User/owner (decision) |
| 2 | Confirm access model: Option 1 vs Option 2 for closing; admin ownership; user vs organization repo; signing decision | User/owner (decision) |
| 3 | Approve the read-only Worker credential strategy (Actions `contents: read`; local fine-grained Contents read-only token) | User/owner (decision) |
| 4 | Create the orphan `publication-control` branch with the initial `gate-state.json` (CLOSED) | Owner/operator (later authorized setup) |
| 5 | Configure the ruleset from section 5 and add the second identity; verify deletion/force-push/direct-push/PR rules | Owner/admin (later setup) |
| 6 | Test Operator permissions: can prepare a PR and close/record without admin; cannot bypass review or self-approve | Operator/Approver (later test) |
| 7 | Test Approver permissions and separate review; test Worker read-only credential fails on write | Approver/owner (later test) |
| 8 | Validate control-document read and conditional update behavior in a non-production test (fresh read, malformed → CLOSED, stale SHA → 409/re-read, concurrent update handling) | Operator/owner (later test) |
| 9 | Review security evidence (rules, credential scopes, test results, audit sample) | User/owner |
| 10 | Request separate explicit authorization before Gate implementation | User |

## 8. User decisions and approvals required

1. **Approver identity:** GitHub username of the independent Approver; confirmation it is a different person/authority from the Operator.
2. **Operator identity:** current owner account or another account; who keeps repository admin.
3. **Closing update path:** Option 1 (all control changes via PR approval, including close) or Option 2 (Operator emergency-close bypass; weaker technical separation).
4. **Worker read-only credential:** approve fine-grained Contents read-only token for local/manual Workers and explicit `contents: read` for publication workflows; confirm who creates and stores it.
5. **Commit signing:** required or optional; if required, accept enabling signing verification and ruleset signature requirement.
6. **Repository ownership:** keep user-owned or move to an organization for teams/roles (not required for the minimum plan).
7. **Enablement:** explicit approval of the section 7 setup steps, and later separate authorization for Gate implementation. This plan does not authorize either.

## 9. Material risks and recovery

Invariant for all cases: no failure automatically changes `CLOSED` to `OPEN`.

| Risk | Prevention | Recovery / fail-closed behavior |
|---|---|---|
| Compromised Operator credential | Operator is not admin and not in ruleset bypass; PR requires independent approval; revoke/rotate credential immediately | Revoke token; review control-branch history; if unauthorized change occurred, Approver reverts via PR; Gate stays CLOSED |
| Compromised Approver credential | Approver is trusted owner role; restrict credential scope; monitor approvals; revoke on suspicion | Revoke credential; owner reviews and reverts any approval via PR; Gate stays CLOSED until re-verified |
| Accidental branch deletion or force push | Ruleset blocks deletion and non-fast-forward; protection applies to admins where configured; audit alert on bypass | Recreate branch from last verified commit via PR; Gate is CLOSED until valid document restored |
| Stale or conflicting control update | Contents API requires blob `sha`; 409 conflict must be handled by re-read and retry; single document commit | Operator re-reads current document, re-applies only intended changes; any uncertainty leaves Gate CLOSED |
| GitHub API outage or rate limiting | Fresh read before each side effect; honor `retry-after` and rate-limit headers; no local `OPEN` cache | Read failure/timeout/403/429 → effective CLOSED; publication stops; retry only after store recovers and document validates |
| Invalid or malformed `gate-state.json` | PR review and schema validation; atomic single-file update | Worker treats document as CLOSED; Approver merges a corrective/revert PR; no automatic open |
| Worker read credential expiration | Bounded expiration, rotation reminder, revocation procedure | Read fails → effective CLOSED; operator rotates credential; Worker never falls back to broad admin token |
| Control branch unavailable during Restore or recovery | Branch is independent of application database; ruleset protects it; recovery uses Git history | Publication stays CLOSED; Restore may proceed only with shutdown/stop controls, but Gate cannot open until control store is readable and verified |
| TOCTOU with in-flight request | Stop/cancel workflows and wait for timeout before Restore | Basis: fresh read cannot cancel an already-sent request; operational stop-and-wait remains mandatory |
| Admin changes rules or deletes branch | Trusted owner policy; admin actions auditable; alert on ruleset change | Re-apply ruleset from documented specification; review history; keep Gate CLOSED until verified |

## 10. Final readiness decision

**READY WITH CONDITIONS**

- The security implementation plan is ready for owner review; no additional feasibility audit is needed.
- Decisions requiring owner input: independent Approver identity (USER DECISION REQUIRED), Operator identity/admin ownership, Option 1 vs Option 2 for closing updates, read-only credential approval, signing requirement, and repository ownership choice.
- Repository settings changed: **No**.
- Credentials created or modified: **No**.
- Gate implementation authorized: **No**.
- Restore authorized: **No**.
- Candidate C status: **BLOCKED**.
