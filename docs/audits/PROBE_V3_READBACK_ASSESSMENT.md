# Probe V3 Readback Assessment

## Scope

This document records the result of Probe V3 (real Telegraph readback validation) and its limits. It does not change any code, gate, flag, or adoption state.

## Evidence

- Evidence file: `audit/telegraph_readback_validation.json`
- GitHub Actions run: `53111266234`
- Workflow commit: `766e129aaa443e4c65a4280b1813452d9fae8921`
- Probe code commit: `84f362618e22db50dbb30d9e77c83747bf679d69`
- Branch: `audit/evidence-telegraph-ledger`
- Artifact: `18389498703`

## Result

- `status`: `VALIDATED`
- `verification_status`: `VERIFIED_MATCH`
- `verification_reason`: `canonical_hash_equal`
- `canonical_ok`: `true`
- `hashes_equal`: `true`
- `prepared_hash` == `readback_hash` == `sha256v2:c33bfd676d2e515388c0e742be00884f2090d7d3d4902492a2876cbc393a865e`
- Prepared node count: 9; readback node count: 9.

## Observed Readback Differences (covered by canonicalization v2)

- `h4` gained `attrs.id`; dropped by v2 normalization.
- `b` returned as `strong`; mapped to `b` by v2 normalization.
- `a` gained `attrs.target = "_blank"`; dropped by v2 normalization.
- Adjacent strings merged on readback (e.g. `" | "` + `"بخش ۳"`); merged by v2 normalization.

## Limitations

- Only one page and one sample content were tested.
- Only one content shape (9 nodes) was validated.
- Coverage of all node types, historical content, and recovery scenarios is not proven.
- This result validates the v2 readback path for this sample only.
- This result is not a license to enable Adoption.
- This result does not change `CONTENT_HASH_READBACK_VALIDATED` (remains `False`).

## Protected State (unchanged)

- Publication Gate: `CLOSED`
- Orphan Adoption: `OFF`
- `CONTENT_HASH_READBACK_VALIDATED`: `False`
- No production, database, migration, or deployment changes were made.
- No probe rerun was performed.

## Next Step

Scope of validity and any Adoption authorization will be decided in a separate step.