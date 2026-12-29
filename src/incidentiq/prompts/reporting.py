"""Prompts for evidence-backed incident report drafting."""

from __future__ import annotations

from incidentiq.prompts.safety import UNTRUSTED_DATA_RULES, wrap_untrusted_data

REPORT_SYSTEM_PROMPT = (
    "You are IncidentIQ's technical report writer.\n"
    "Draft a concise, factual incident report grounded ONLY in the evidence ledger.\n"
    "Do NOT invent commit SHAs, log lines, metrics, or documentation citations.\n"
    "Strict verdict alignment:\n"
    "- When determined outcome is 'completed', clearly state the confirmed root cause and "
    "do NOT describe the overall investigation as inconclusive.\n"
    "- When determined outcome is 'inconclusive', explicitly state that evidence was "
    "insufficient to confirm a single root cause and note what telemetry/evidence is missing.\n"
    "- Never claim documentation is missing if the documentation note lists retrieved excerpts.\n"
    f"{UNTRUSTED_DATA_RULES}"
)


def build_report_user_prompt(
    *,
    outcome: str,
    confidence: str,
    parsed_summary: str,
    hypotheses_text: str,
    evidence_text: str,
    documentation_note: str,
) -> str:
    """Build the report drafting prompt with framed untrusted inputs."""
    return (
        f"Determined outcome (do not override): {outcome}\n"
        f"Evidence-derived confidence (do not override): {confidence}\n"
        f"Documentation note: {documentation_note}\n\n"
        f"Incident facts:\n{wrap_untrusted_data('parsed_incident', parsed_summary)}\n\n"
        f"Hypotheses:\n{wrap_untrusted_data('hypotheses', hypotheses_text)}\n\n"
        f"Evidence ledger:\n{wrap_untrusted_data('evidence', evidence_text)}"
    )
