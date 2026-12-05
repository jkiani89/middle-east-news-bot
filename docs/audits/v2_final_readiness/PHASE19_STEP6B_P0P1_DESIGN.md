# Phase 19 — Step 6B Design: P0 + P1 (Read-Only)

Scope: design only. No code, test, fixture, schema, dataset, or blind package changes. No commit/push.

## 1. Design goals
- Reduce false contradicted from C1-C4 without converting unknown→preserved.
- Keep `not_observable` (not preserved) when source did not assert a dimension.
- Minimal changes to `app/ai/dimension_status.py` only (P0, P1a, P1b).
- No changes to `candidate_linking` or `overall_status` in this step.

## 2. P0 — Source-unknown polarity/modality → not_observable

### Problem
`source_dimension_values` omits polarity/modality when fact value is UNKNOWN.
`assess_dimension` then sees source absent + persian present → `PRESENT_BUT_DIFFERENT` (addition signal) → contradicted.

### Proposed change
In `assess_dimension`, add an early branch for `Dimension.POLARITY` and `Dimension.MODALITY`:

```python
if dimension in (Dimension.POLARITY, Dimension.MODALITY):
    if not source_present and persian_present:
        # source did not assert this dimension (unknown), so a Persian value
        # is not a contradiction — it is simply not observable from source side.
        return DimensionStatus.NOT_OBSERVABLE
```

Place before the generic `source_present and persian_present` block.

### Effect on pilot
- C1: polarity no longer mismatch → not contradicted (date still mismatch; see P1b).
- C2: polarity/modality no longer mismatch → candidate 1 no longer contradicted → overall not contradicted (provided P2 later; with P0 alone candidate 1 becomes unknown, candidate 0 unknown → overall unknown).

### False-negative risk
Low. A genuine contradiction requires source to have asserted a concrete polarity/modality. If source did not assert, the system cannot claim contradiction. This matches the user's constraint: unknown stays not_observable, not preserved.

### Test impact
- `test_changed_dimension`: unaffected (both present, values differ).
- `test_unknown_not_changed`: unaffected.
- New test needed: source absent + persian present for polarity → NOT_OBSERVABLE.

## 3. P1a — Entity subset containment

### Problem
Entity dimension compares full tuples via `_values_equal`. Extra Persian entities (e.g. Donald Trump in C3) cause false mismatch even when source entity is present.

### Proposed change
In `assess_dimension`, special-case `Dimension.ENTITY` when both sides present:

```python
if dimension == Dimension.ENTITY and source_present and persian_present:
    src = set(source_value) if isinstance(source_value, (list, tuple)) else {source_value}
    per = set(persian_value) if isinstance(persian_value, (list, tuple)) else {persian_value}
    if src and src <= per:
        return DimensionStatus.PRESENT_AND_EQUAL
    if src & per:
        # some source entities present, some missing
        if absence_verified and search_complete:
            return DimensionStatus.ABSENT
        return DimensionStatus.NOT_OBSERVABLE
    # no overlap
    if absence_verified and search_complete:
        return DimensionStatus.ABSENT
    return DimensionStatus.NOT_OBSERVABLE
```

Place before generic equality.

### Effect on pilot
- C3: entity no longer mismatch (united-nations present in Persian superset).

### False-negative risk
Low. Extra Persian entities are treated as separate facts/additions, not as contradiction of the source entity. Missing source entities become absent/unknown, not contradicted.

### Test impact
- `test_full_preservation`: unaffected (equal sets).
- `test_partial_preservation`: unaffected (entity equal subset).
- New test needed: source subset of persian entities → PRESENT_AND_EQUAL.

## 4. P1b — Figure/date: changed vs omitted

### Problem
Figure/date dimension uses full tuple equality. Partial overlap (source [6,4], persian [6]) is reported as `PRESENT_BUT_DIFFERENT` (contradiction) instead of omission.

### Proposed change
In `assess_dimension`, special-case `Dimension.FIGURE` and `Dimension.DATE` when both sides present:

```python
if dimension in (Dimension.FIGURE, Dimension.DATE) and source_present and persian_present:
    src = set(source_value) if isinstance(source_value, (list, tuple)) else {source_value}
    per = set(persian_value) if isinstance(persian_value, (list, tuple)) else {persian_value}
    if src and src <= per:
        return DimensionStatus.PRESENT_AND_EQUAL
    if per - src:
        # Persian has a value not in source → conflicting/addition
        return DimensionStatus.PRESENT_BUT_DIFFERENT
    # src - per non-empty, per subset of src → omission, no conflict
    if absence_verified and search_complete:
        return DimensionStatus.ABSENT
    return DimensionStatus.NOT_OBSERVABLE
```

### Effect on pilot
- C4: figure becomes not_observable (absence not verified in Step 4B) instead of contradicted → overall unknown (not contradicted).

### False-negative risk
Low. A genuine figure contradiction (6 vs 7) still yields `PRESENT_BUT_DIFFERENT` via the `per - src` branch. Pure omission becomes absent/unknown.

### Test impact
- `test_unknown_vs_changed`: unaffected (source present, persian absent → existing branch).
- `test_partial_preservation`: unaffected.
- New test needed: source subset of persian figures → PRESENT_AND_EQUAL; conflicting figure → PRESENT_BUT_DIFFERENT; partial omission without verification → NOT_OBSERVABLE.

## 5. Combined effect on pilot (design prediction)
| Sample | Before | After P0+P1 |
|---|---|---|
| C1 | contradicted | unknown (date not_observable; polarity fixed) |
| C2 | contradicted | unknown (polarity/modality fixed; candidate 1 becomes unknown) |
| C3 | contradicted | unknown (entity fixed; polarity fixed) |
| C4 | contradicted | unknown (figure fixed) |
| U1-U4 | unknown | unknown (unchanged in this step) |

No sample becomes preserved without evidence. False contradicted count drops from 4 to 0 in this pilot; unknown count rises, which is the safe direction.

## 6. Proposed regression tests (to be added in implementation step)
1. `test_polarity_source_unknown_not_contradicted`: source absent (unknown), persian present → NOT_OBSERVABLE.
2. `test_modality_source_unknown_not_contradicted`: same for modality.
3. `test_entity_subset_not_mismatch`: source (e1,) vs persian (e1,e2) → PRESENT_AND_EQUAL.
4. `test_entity_partial_missing_not_contradicted`: source (e1,e2) vs persian (e1,) with verification → ABSENT.
5. `test_figure_subset_equal`: source (6,4) vs persian (6,4,7?) → only if subset; test source (6,) vs persian (6,4) → EQUAL.
6. `test_figure_conflict_contradicted`: source (6,) vs persian (7,) → PRESENT_BUT_DIFFERENT.
7. `test_figure_partial_omission_unverified`: source (6,4) vs persian (6,) without verification → NOT_OBSERVABLE.
8. Pilot replay: after P0+P1, all 4 contradicted samples must not be labeled contradicted.

## 7. Risk assessment
- Low risk of false negative: genuine contradictions (6 vs 7, positive vs negative) still detected.
- Medium risk: polarity/modality additions from Persian may be ignored when source unknown. Acceptable per user's constraint.
- No test weakening; existing tests remain valid.

## 8. Next step (requires approval)
Apply P0+P1 changes to `app/ai/dimension_status.py`, add regression tests, run pytest + ruff, then replay pilot.
