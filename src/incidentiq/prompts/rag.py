"""Prompts for corrective RAG relevance grading and query rewriting."""

from __future__ import annotations

from incidentiq.prompts.safety import UNTRUSTED_DATA_RULES, wrap_untrusted_data

RAG_GRADER_SYSTEM_PROMPT = (
    "You are IncidentIQ's retrieval relevance grader.\n"
    "Determine whether the retrieved documentation excerpts are genuinely relevant to "
    "investigating the described software incident.\n"
    "Return grade='relevant' ONLY if at least one excerpt directly addresses the error, "
    "service, dependency, or config key. Otherwise return grade='low'.\n"
    f"{UNTRUSTED_DATA_RULES}"
)

RAG_REWRITE_SYSTEM_PROMPT = (
    "You are IncidentIQ's search query rewriter.\n"
    "Rewrite the query to target exact code symbols, exception names, file names, "
    "config keys, or dependency names relevant to the incident.\n"
    "Keep it concise (under 15 words).\n"
    f"{UNTRUSTED_DATA_RULES}"
)


def build_rag_grade_prompt(*, incident_query: str, docs_text: str) -> str:
    return (
        f"Incident query:\n{wrap_untrusted_data('query', incident_query, max_chars=1_000)}\n\n"
        f"Retrieved documentation:\n{wrap_untrusted_data('docs', docs_text, max_chars=4_000)}"
    )


def build_rag_rewrite_prompt(*, previous_query: str, parsed_summary: str) -> str:
    framed = wrap_untrusted_data("parsed_incident", parsed_summary, max_chars=2_000)
    return f"Previous query: {previous_query}\n\nParsed incident:\n{framed}"
