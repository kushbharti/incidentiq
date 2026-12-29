"""Deterministic evidence-derived confidence and outcome calculation.

Confidence is computed strictly from ledger artifacts — never from LLM self-reported scores.
"""

from __future__ import annotations

from incidentiq.agents.state import (
    ConfidenceLevel,
    EvidenceItem,
    HypothesisItem,
    InvestigationOutcome,
)


def compute_outcome_and_confidence(
    hypotheses: list[HypothesisItem],
    evidence_log: list[EvidenceItem],
    *,
    budget_exhausted: bool = False,
    merged_winner_id: str | None = None,
) -> tuple[InvestigationOutcome, ConfidenceLevel, HypothesisItem | None]:
    """Derive investigation outcome, confidence level, and winning hypothesis (if any)."""
    supported = [h for h in hypotheses if h.status == "supported"]
    refuted = [h for h in hypotheses if h.status == "refuted"]

    if len(supported) == 0:
        return "inconclusive", "none", None

    # Multiple competing supported hypotheses without elimination => inconclusive unless
    # previously verified to describe the same underlying defect (merged_winner_id).
    if len(supported) > 1:
        merged_winner = (
            next((h for h in supported if h.id == merged_winner_id), None)
            if merged_winner_id
            else None
        )
        if merged_winner is not None and not merged_winner.refuting_evidence_ids:
            winner = merged_winner
        else:
            # Only declare a winner if one clearly has more corroborating artifacts and zero
            # refutes.
            ranked = sorted(
                supported,
                key=lambda h: (
                    len(h.supporting_evidence_ids) - len(h.refuting_evidence_ids),
                    -h.rank,
                ),
                reverse=True,
            )
            top, runner_up = ranked[0], ranked[1]
            top_score = len(top.supporting_evidence_ids) - len(top.refuting_evidence_ids)
            runner_score = len(runner_up.supporting_evidence_ids) - len(
                runner_up.refuting_evidence_ids
            )
            if top_score <= runner_score or top.refuting_evidence_ids:
                return "inconclusive", "low", None
            winner = top
    else:
        winner = supported[0]

    evidence_by_id = {item.id: item for item in evidence_log}
    supporting_items = [
        evidence_by_id[eid] for eid in winner.supporting_evidence_ids if eid in evidence_by_id
    ]
    # Hypothesis claimed supported with zero linked artifacts -> refuse to trust it.
    if not supporting_items:
        return "inconclusive", "none", None

    independent_sources = {item.source for item in supporting_items}
    has_contradiction = bool(winner.refuting_evidence_ids)

    if has_contradiction:
        return ("inconclusive" if budget_exhausted else "completed"), "low", winner

    if len(supporting_items) >= 2 and (len(independent_sources) >= 2 or len(refuted) >= 1):
        return "completed", "high", winner

    if len(supporting_items) >= 2 or len(refuted) >= 1:
        return "completed", "medium", winner

    return "completed", "low", winner
