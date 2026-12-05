"""Phase 19 — Fact schema and two-sided evidence contract (STEP 1).

This module defines the *data contract* of a Source-to-Translation Fact Coverage measure.
It contains **no** extraction, **no** candidate linking, **no** scoring and **no** I/O.
Those are later steps and must not be added here.

Immutability note: dataclasses are ``frozen=True`` to block top-level reassignment and to
make equality/hashable values. Python does not freeze nested containers, so
``fact.anchors["entities"].append(...)`` is still possible at runtime. The contract is
*immutable by convention*: producers must build a Fact once and never mutate it; consumers
must treat every Fact as read-only. Converting anchors/roles to tuples would give strict
immutability but would change the JSON-facing API and is deferred unless a consumer needs it.

Partially-preserved definition (independent of any extractor):
A source fact is ``partially_preserved`` iff (a) at least one entity anchor is located in the
Persian text, (b) every verifiable dimension that is present in BOTH sides agrees, and (c) at
least one verifiable dimension present in the source is ABSENT from the counterpart. A changed
value (not merely an absent one) is ``contradicted``, not ``partially_preserved``. Loss of an
entity anchor is never ``partially_preserved`` (it is ``omitted`` or ``unknown``).

There is deliberately no ``distorted`` status: polarity/figure change with the anchor present
is ``contradicted`` (dimension recorded in status_reason); unprovable verb/role change is
``unknown``.

Design rules enforced by this contract (see PHASE19_PLAN.md):

* A shared entity or number is *not* evidence of a preserved fact.
* Every non-``unknown`` status requires a two-sided evidence record (§3.1).
* ``omitted`` requires ``absence_verified`` + a complete ``search_coverage`` (§3.2).
* Dimensions that v1 cannot verify (event/verb, roles, cause/result, tense/order,
  inter-fact relations) default to ``unknown`` and are never implicitly \"healthy\".
* A label produced by a tool is ``machine_proposal`` and never counts as ground truth.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

# ---------------------------------------------------------------------------
# Statuses and reasons
# ---------------------------------------------------------------------------

class FactStatus(StrEnum):
    """Overall status of a source fact against the Persian translation."""

    PRESERVED = "preserved"
    PARTIALLY_PRESERVED = "partially_preserved"
    OMITTED = "omitted"
    CONTRADICTED = "contradicted"
    UNSUPPORTED_ADDITION = "unsupported_addition"

    # NOTE: there is intentionally no ``distorted`` status. A polarity/figure change with the
    # anchor still present is ``contradicted`` (dimension recorded in status_reason). A verb/role
    # change that cannot be proven is ``unknown``. Keeping an undefined status here would let
    # future consumers invent incompatible meanings.
    UNKNOWN = "unknown"


class EvidenceStatus(StrEnum):
    """Whether a Persian counterpart span was located."""

    LOCATED = "located"
    NOT_LOCATED = "not_located"
    AMBIGUOUS = "ambiguous"
    ABSENCE_VERIFIED = "absence_verified"


class Polarity(StrEnum):
    POSITIVE = "positive"
    NEGATIVE = "negative"
    UNKNOWN = "unknown"


class Modality(StrEnum):
    ASSERTED = "asserted"
    ALLEGED = "alleged"
    DENIED = "denied"
    UNCERTAIN = "uncertain"
    UNKNOWN = "unknown"


class ImportanceLevel(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNDETERMINED = "undetermined"


class ImportanceAssignedBy(StrEnum):
    PROPOSED = "proposed"
    REVIEWED = "reviewed"
    VERIFIED = "verified"


class AnnotationOrigin(StrEnum):
    HUMAN = "human"
    INJECTED = "injected"
    MACHINE_PROPOSAL = "machine_proposal"


class PersianTextScope(StrEnum):
    """How much of the Persian text is actually available for this record."""

    HEADLINE = "headline"
    SUMMARY = "summary"
    FULL_TEXT = "full_text"


class Dimension(StrEnum):
    ENTITY = "entity"
    FIGURE = "figure"
    DATE = "date"
    POLARITY = "polarity"
    MODALITY = "modality"
    ATTRIBUTION = "attribution"
    EVENT = "event"
    ROLES = "roles"
    CAUSE = "cause"
    TENSE_ORDER = "tense_order"
    RELATIONS = "relations"


# v1 can verify these; the rest default to ``unknown``.
VERIFIABLE_DIMENSIONS: frozenset[Dimension] = frozenset(
    {
        Dimension.ENTITY,
        Dimension.FIGURE,
        Dimension.DATE,
        Dimension.POLARITY,
        Dimension.MODALITY,
        Dimension.ATTRIBUTION,
    }
)

UNVERIFIABLE_DIMENSIONS: frozenset[Dimension] = frozenset(
    {
        Dimension.EVENT,
        Dimension.ROLES,
        Dimension.CAUSE,
        Dimension.TENSE_ORDER,
        Dimension.RELATIONS,
    }
)


# Canonical reason strings. A status must be accompanied by one of these (or a
# documented extension) so reports stay auditable.
UNKNOWN_REASONS: dict[Dimension, str] = {
    Dimension.EVENT: "verb_meaning_not_verifiable",
    Dimension.ROLES: "role_not_verifiable",
    Dimension.CAUSE: "cause_not_verifiable",
    Dimension.TENSE_ORDER: "tense_order_not_verifiable",
    Dimension.RELATIONS: "relations_not_verifiable",
}

STATUS_REASONS: dict[str, str] = {
    "anchor_not_located": "no Persian counterpart span located for the anchor",
    "persian_counterpart_ambiguous": "more than one plausible Persian span; status stays unknown",
    "search_scope_insufficient": "search did not cover enough text to claim absence",
    "persian_text_scope_insufficient": "fact from body tested against a headline/summary",
    "polarity_mismatch": "polarity differs between source and located counterpart",
    "figure_mismatch": "normalised figure/date differs between source and counterpart",
    "unsupported_addition_no_source_anchor": "Persian anchor has no source counterpart",
    "absence_verified": "counterpart genuinely absent within the declared search scope",
    "partial_figure_absent": "a figure present in the source is absent from the counterpart",
    "partial_date_absent": "a date present in the source is absent from the counterpart",
    "partial_modality_absent": "modality/attribution present in the source is absent from the counterpart",
    "partial_entity_absent": "entity present in the source is absent from the counterpart",
    "partial_polarity_absent": "polarity present in the source is absent from the counterpart",
    "partial_attribution_absent": "attribution present in the source is absent from the counterpart",
    "modality_mismatch": "modality/certainty differs between source and counterpart",
}


# Statuses that require a two-sided evidence record (§3.1).
EVIDENCE_REQUIRED_STATUSES: frozenset[FactStatus] = frozenset(
    {
        FactStatus.PRESERVED,
        FactStatus.PARTIALLY_PRESERVED,
        FactStatus.CONTRADICTED,
        FactStatus.OMITTED,
        FactStatus.UNSUPPORTED_ADDITION,
    }
)


# ---------------------------------------------------------------------------
# Dataclasses
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Span:
    """A located text span supporting a fact."""

    sentence_id: int
    start: int | None = None
    end: int | None = None
    text_excerpt: str = ""


@dataclass(frozen=True)
class EntityAnchor:
    glossary_id: str | None = None
    kind: str | None = None
    surface_source: str | None = None
    surface_persian: str | None = None


@dataclass(frozen=True)
class FigureAnchor:
    value: float | None = None
    unit: str | None = None
    raw: str | None = None


@dataclass(frozen=True)
class Importance:
    level: ImportanceLevel = ImportanceLevel.UNDETERMINED
    assigned_by: ImportanceAssignedBy = ImportanceAssignedBy.PROPOSED
    reason: str = ""


@dataclass(frozen=True)
class SearchCoverage:
    """Declared, auditable scope of the search for a counterpart (§3.2).

    ``persian_sentence_ids_searched`` holds the *exact* sentence ids examined, so the search
    can be replayed; a count alone is not auditable. ``expected_anchors`` are the anchors the
    fact requires to be searched for; ``searched_anchors`` are the anchors actually queried.
    """

    anchors_searched: tuple[str, ...] = ()
    expected_anchors: tuple[str, ...] = ()
    searched_anchors: tuple[str, ...] = ()
    persian_fields_searched: tuple[str, ...] = ()
    persian_sentence_ids_searched: tuple[int, ...] = ()
    persian_sentences_searched: int = 0
    complete_for_this_fact: bool = False
    reason: str = ""

    def __post_init__(self) -> None:
        if self.complete_for_this_fact:
            if not self.persian_sentence_ids_searched:
                raise ValueError(
                    "SearchCoverage.complete_for_this_fact=True requires "
                    "persian_sentence_ids_searched"
                )
            if not self.persian_fields_searched:
                raise ValueError(
                    "SearchCoverage.complete_for_this_fact=True requires "
                    "persian_fields_searched"
                )
            if not (
                self.anchors_searched
                or self.searched_anchors
                or self.expected_anchors
            ):
                raise ValueError(
                    "SearchCoverage.complete_for_this_fact=True requires at least one "
                    "anchor field (anchors_searched/searched_anchors/expected_anchors)"
                )
            if self.expected_anchors and not set(self.expected_anchors).issubset(
                set(self.searched_anchors)
            ):
                raise ValueError(
                    "searched_anchors must cover all expected_anchors when complete"
                )
        if self.persian_sentences_searched != len(self.persian_sentence_ids_searched) and self.persian_sentence_ids_searched:
            raise ValueError(
                "persian_sentences_searched must equal len(persian_sentence_ids_searched)"
            )


@dataclass(frozen=True)
class EvidenceRecord:
    """Two-sided evidence contract (§3.1, §3.2)."""

    source_evidence: Span | None = None
    persian_evidence: Span | None = None
    persian_text_scope: PersianTextScope = PersianTextScope.SUMMARY
    evidence_status: EvidenceStatus = EvidenceStatus.NOT_LOCATED
    search_coverage: SearchCoverage | None = None
    matched_dimensions: tuple[Dimension, ...] = ()
    unverified_dimensions: tuple[Dimension, ...] = ()
    status_reason: str = ""

    def __post_init__(self) -> None:
        if not set(self.matched_dimensions).issubset(VERIFIABLE_DIMENSIONS):
            raise ValueError(
                "matched_dimensions must be subset of VERIFIABLE_DIMENSIONS"
            )
        if not set(self.unverified_dimensions).issubset(UNVERIFIABLE_DIMENSIONS):
            raise ValueError(
                "unverified_dimensions must be subset of UNVERIFIABLE_DIMENSIONS"
            )
        if set(self.matched_dimensions) & set(self.unverified_dimensions):
            raise ValueError("matched_dimensions and unverified_dimensions must be disjoint")


@dataclass(frozen=True)
class Fact:
    """One atomic, checkable proposition about an event or state."""

    fact_id: str
    record_id: str
    sentence_id: int
    anchors: dict[str, Any] = field(default_factory=dict)
    polarity: Polarity = Polarity.UNKNOWN
    modality: Modality = Modality.UNKNOWN
    attribution: str | None = None
    event_type: str = "unknown"
    roles: dict[str, str | None] = field(
        default_factory=lambda: {
            "agent": None,
            "patient": None,
            "destination": None,
            "source": None,
            "cause": None,
        }
    )
    importance: Importance = field(default_factory=Importance)
    annotation_origin: AnnotationOrigin = AnnotationOrigin.MACHINE_PROPOSAL
    confidence: float = 0.0
    source_span: Span | None = None
    status: FactStatus = FactStatus.UNKNOWN
    evidence: EvidenceRecord | None = None
    notes: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.anchors, dict):
            raise TypeError("Fact.anchors must be a dict")
        if not set(self.anchors).issubset({"entities", "figures", "dates"}):
            raise ValueError(
                f"Fact.anchors keys must be subset of {{entities, figures, dates}}, "
                f"got {sorted(self.anchors)}"
            )
        if not isinstance(self.roles, dict):
            raise TypeError("Fact.roles must be a dict")
        required_roles = {"agent", "patient", "destination", "source", "cause"}
        if set(self.roles) != required_roles:
            raise ValueError(
                f"Fact.roles must have exactly {sorted(required_roles)}, got {sorted(self.roles)}"
            )


# ---------------------------------------------------------------------------
# Pure validation helpers (no I/O, no models)
# ---------------------------------------------------------------------------


def status_requires_evidence(status: FactStatus) -> bool:
    return status in EVIDENCE_REQUIRED_STATUSES


def valid_evidence_for(status: FactStatus, evidence: EvidenceRecord | None) -> bool:
    """Whether ``evidence`` satisfies the contract for ``status``.

    ``unknown`` needs no evidence. ``omitted`` needs ``absence_verified`` plus a
    complete ``search_coverage``. The other evidence-required statuses need a
    located Persian span.

    Cross-checks:
    - ``not_located`` / ``ambiguous`` evidence may only accompany ``unknown``.
    - ``absence_verified`` may only accompany ``omitted``.
    """
    if not status_requires_evidence(status):
        # unknown: evidence optional, but if present it must not claim a stronger state
        if evidence is not None and evidence.evidence_status in (
            EvidenceStatus.ABSENCE_VERIFIED,
        ):
            return False
        return True
    if evidence is None:
        return False
    if evidence.evidence_status in (EvidenceStatus.NOT_LOCATED, EvidenceStatus.AMBIGUOUS):
        return status == FactStatus.UNKNOWN
    if evidence.evidence_status == EvidenceStatus.ABSENCE_VERIFIED:
        return (
            status == FactStatus.OMITTED
            and evidence.search_coverage is not None
            and evidence.search_coverage.complete_for_this_fact
        )
    # located
    if evidence.evidence_status == EvidenceStatus.LOCATED:
        if evidence.persian_evidence is None:
            return False
        if status == FactStatus.OMITTED:
            return False
        if (
            status == FactStatus.PARTIALLY_PRESERVED
            and evidence.persian_text_scope == PersianTextScope.SUMMARY
        ):
            return False
        return True
    return False


def validate_fact(fact: Fact) -> list[str]:
    """Return a list of contract violations (empty list means valid)."""
    errors: list[str] = []
    if not fact.fact_id:
        errors.append("fact_id is required")
    if not fact.record_id:
        errors.append("record_id is required")
    if not (0.0 <= fact.confidence <= 1.0):
        errors.append("confidence must be in [0, 1]")
    if not valid_evidence_for(fact.status, fact.evidence):
        errors.append(
            f"status {fact.status.value!r} lacks valid two-sided evidence "
            f"(evidence_status={None if fact.evidence is None else fact.evidence.evidence_status.value!r})"
        )
    if fact.evidence is not None:
        if (
            fact.status
            in (
                FactStatus.CONTRADICTED,
                FactStatus.PARTIALLY_PRESERVED,
                FactStatus.UNSUPPORTED_ADDITION,
                FactStatus.OMITTED,
            )
            and not fact.evidence.status_reason.strip()
        ):
            errors.append(
                f"status {fact.status.value!r} requires a non-empty status_reason"
            )
        if (
            fact.evidence.status_reason.strip()
            and fact.evidence.status_reason not in STATUS_REASONS
        ):
            errors.append(
                f"status_reason {fact.evidence.status_reason!r} is not canonical"
            )
        if (
            fact.status == FactStatus.OMITTED
            and fact.evidence.persian_text_scope == PersianTextScope.SUMMARY
            and fact.evidence.search_coverage is not None
            and not fact.evidence.search_coverage.complete_for_this_fact
        ):
            errors.append("omitted requires complete search_coverage")
        if (
            fact.status == FactStatus.PARTIALLY_PRESERVED
            and fact.evidence.persian_text_scope == PersianTextScope.SUMMARY
        ):
            errors.append("partially_preserved requires persian_text_scope != summary")
    if fact.status == FactStatus.OMITTED and fact.evidence is None:
        errors.append("omitted requires evidence")
    # Re-validate against post-construction mutation of nested containers (frozen=True
    # does not protect dict/list contents).
    if not isinstance(fact.anchors, dict) or not set(fact.anchors).issubset(
        {"entities", "figures", "dates"}
    ):
        errors.append("anchors must be a dict with subset of {entities, figures, dates}")
    if not isinstance(fact.roles, dict) or set(fact.roles) != {
        "agent",
        "patient",
        "destination",
        "source",
        "cause",
    }:
        errors.append("roles must be a dict with exactly the five required keys")
    return errors


def is_verifiable(dimension: Dimension) -> bool:
    return dimension in VERIFIABLE_DIMENSIONS


# ---------------------------------------------------------------------------
# Reference example (documentation only; not a claim about any real record)
# ---------------------------------------------------------------------------

EXAMPLE_FACT: Fact = Fact(
    fact_id="F-example-001",
    record_id="T1-2946",
    sentence_id=1,
    anchors={
        "entities": [{"glossary_id": "example-org", "kind": "organization"}],
        "figures": [],
        "dates": [],
    },
    polarity=Polarity.POSITIVE,
    modality=Modality.ASSERTED,
    attribution=None,
    event_type="unknown",
    roles={"agent": None, "patient": None, "destination": None, "source": None, "cause": None},
    importance=Importance(
        level=ImportanceLevel.HIGH,
        assigned_by=ImportanceAssignedBy.PROPOSED,
        reason="agent omission / meaning change on a security event",
    ),
    annotation_origin=AnnotationOrigin.MACHINE_PROPOSAL,
    confidence=0.0,
    source_span=Span(sentence_id=1, start=0, end=40, text_excerpt="..."),
    status=FactStatus.UNKNOWN,
    evidence=EvidenceRecord(
        source_evidence=Span(sentence_id=1, start=0, end=40, text_excerpt="..."),
        persian_evidence=None,
        persian_text_scope=PersianTextScope.SUMMARY,
        evidence_status=EvidenceStatus.NOT_LOCATED,
        search_coverage=SearchCoverage(
            anchors_searched=("example-org",),
            persian_fields_searched=("headline_fa", "summary_fa"),
            persian_sentences_searched=4,
            complete_for_this_fact=False,
            reason="counterpart not located; scope not sufficient to claim absence",
        ),
        matched_dimensions=(),
        unverified_dimensions=(
            Dimension.EVENT,
            Dimension.ROLES,
            Dimension.CAUSE,
            Dimension.TENSE_ORDER,
            Dimension.RELATIONS,
        ),
        status_reason="anchor_not_located",
    ),
    notes=("illustrative only; not a real label",),
)
