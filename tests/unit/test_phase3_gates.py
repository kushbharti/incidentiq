"""Regression tests for Phase 3 dual-evidence, refutation, and citation gates."""

from __future__ import annotations

from incidentiq.agents.budgets import InvestigationBudget
from incidentiq.agents.nodes.ledger import (
    derive_hypothesis_verdict,
    find_shared_file_and_hunk,
    is_file_absent_in_changes,
    make_decide_node,
    make_update_ledger_node,
    target_file_matches_diff_quote,
)
from incidentiq.agents.nodes.report import make_draft_report_node
from incidentiq.agents.state import (
    EvidenceEvaluationOutput,
    EvidenceItem,
    HypothesisItem,
    ReportDraftOutput,
    SameCauseOutput,
    ToolResultPayload,
)
from incidentiq.prompts.hypotheses import FOLLOWUP_SYSTEM_PROMPT
from incidentiq.schemas.incidents import ParsedIncident

_CALC_FAILURE_LINES = [
    "tests/test_app.py::test_calculate_endpoint_discount FAILED",
    "E   AssertionError: assert 110.0 == 90.0",
    "E    +  where 110.0 = calculate_total(100.0, 1, 10.0)",
]
_CALC_DIFF_HUNKS = [
    "file: src/shop/service.py (modified, +1/-1)\n"
    "@@ -10,3 +10,3 @@ def calculate_total(price, qty, discount):\n"
    "-    return round(subtotal - discount, 2)\n"
    "+    return round(subtotal + discount, 2)"
]
_CALC_CHANGED_FILES = ["src/shop/service.py"]


def test_h1_wrongly_refuted_without_verifiable_evidence_becomes_inconclusive() -> None:
    """When evaluator sets falsifier_observed='yes' with no quote or absent file, do NOT refute."""
    status, is_sup, is_ref, proof_ok, note = derive_hypothesis_verdict(
        falsifier_observed="yes",
        direct_proof_observed=False,
        supporting_log_quote=None,
        refuting_quote=None,
        refuted_absent_file=None,
        tool_output='{"conclusion": "failure"}',
        ci_failure_lines=_CALC_FAILURE_LINES,
        ci_diff_hunks=_CALC_DIFF_HUNKS,
        ci_changed_files=_CALC_CHANGED_FILES,
    )
    assert (status, is_sup, is_ref, proof_ok) == ("inconclusive", False, False, False)
    assert note is not None and "refutation rejected" in note.lower()


def test_fabricated_refuting_quote_becomes_inconclusive() -> None:
    status, is_sup, is_ref, proof_ok, note = derive_hypothesis_verdict(
        falsifier_observed="yes",
        direct_proof_observed=False,
        supporting_log_quote=None,
        refuting_quote="this contradicting line was invented by the LLM",
        tool_output="actual tool output without that line",
        ci_failure_lines=_CALC_FAILURE_LINES,
        ci_diff_hunks=_CALC_DIFF_HUNKS,
        ci_changed_files=_CALC_CHANGED_FILES,
    )
    assert (status, is_sup, is_ref, proof_ok) == ("inconclusive", False, False, False)
    assert note is not None


def test_absence_claim_verified_against_changed_files() -> None:
    assert is_file_absent_in_changes("pyproject.toml", _CALC_CHANGED_FILES) is True
    assert is_file_absent_in_changes("src/shop/service.py", _CALC_CHANGED_FILES) is False
    assert is_file_absent_in_changes("service.py", _CALC_CHANGED_FILES) is False
    assert is_file_absent_in_changes("pyproject.toml", []) is False

    # True absence claim -> refuted
    status, is_sup, is_ref, _, _ = derive_hypothesis_verdict(
        falsifier_observed="yes",
        direct_proof_observed=False,
        supporting_log_quote=None,
        refuted_absent_file="pyproject.toml",
        tool_output="changed files: src/shop/service.py",
        ci_changed_files=_CALC_CHANGED_FILES,
    )
    assert (status, is_sup, is_ref) == ("refuted", False, True)

    # False absence claim (file WAS actually modified) -> inconclusive
    status2, is_sup2, is_ref2, _, note2 = derive_hypothesis_verdict(
        falsifier_observed="yes",
        direct_proof_observed=False,
        supporting_log_quote=None,
        refuted_absent_file="src/shop/service.py",
        tool_output="changed files: src/shop/service.py",
        ci_changed_files=_CALC_CHANGED_FILES,
    )
    assert (status2, is_sup2, is_ref2) == ("inconclusive", False, False)
    assert note2 is not None


def test_related_ci_log_and_diff_supports_hypothesis() -> None:
    status, is_sup, is_ref, proof_ok, note = derive_hypothesis_verdict(
        falsifier_observed="no",
        direct_proof_observed=True,
        supporting_log_quote="E   AssertionError: assert 110.0 == 90.0",
        supporting_diff_quote="+    return round(subtotal + discount, 2)",
        tool_output="\n".join(_CALC_DIFF_HUNKS),
        target_file="src/shop/service.py",
        ci_failure_lines=_CALC_FAILURE_LINES,
        ci_diff_hunks=_CALC_DIFF_HUNKS,
        ci_changed_files=_CALC_CHANGED_FILES,
    )
    assert (status, is_sup, is_ref, proof_ok, note) == ("supported", True, False, True, None)


def test_related_dependency_ci_log_and_diff_supports_hypothesis() -> None:
    dep_logs = ["ERROR: No matching distribution found for fastapi==999.999.999"]
    dep_hunks = [
        "file: pyproject.toml (modified, +1/-1)\n"
        "@@ -4,3 +4,3 @@ dependencies = [\n"
        '-    "fastapi>=0.110",\n'
        '+    "fastapi==999.999.999",'
    ]
    status, is_sup, is_ref, proof_ok, note = derive_hypothesis_verdict(
        falsifier_observed="no",
        direct_proof_observed=True,
        supporting_log_quote="ERROR: No matching distribution found for fastapi==999.999.999",
        supporting_diff_quote='+    "fastapi==999.999.999",',
        tool_output=dep_hunks[0],
        target_file="pyproject.toml",
        ci_failure_lines=dep_logs,
        ci_diff_hunks=dep_hunks,
        ci_changed_files=["pyproject.toml"],
    )
    assert (status, is_sup, is_ref, proof_ok, note) == ("supported", True, False, True, None)


def test_unrelated_log_and_diff_must_not_be_supported() -> None:
    unrelated_logs = [
        "tests/test_auth.py::test_login_token FAILED",
        "E   KeyError: 'refresh_token'",
    ]
    unrelated_hunks = [
        "file: src/math/rounding.py (modified, +1/-1)\n"
        "@@ -2,3 +2,3 @@ def round_currency(amount):\n"
        "-    return round(amount, 2)\n"
        "+    return round(amount, 3)"
    ]
    status, is_sup, is_ref, proof_ok, note = derive_hypothesis_verdict(
        falsifier_observed="no",
        direct_proof_observed=True,
        supporting_log_quote="E   KeyError: 'refresh_token'",
        supporting_diff_quote="+    return round(amount, 3)",
        tool_output=unrelated_hunks[0],
        target_file="src/math/rounding.py",
        ci_failure_lines=unrelated_logs,
        ci_diff_hunks=unrelated_hunks,
        ci_changed_files=["src/math/rounding.py"],
    )
    assert (status, is_sup, is_ref, proof_ok) == ("inconclusive", False, False, False)
    assert note is not None and "no related" in note.lower()


def test_generic_stem_does_not_falsely_link_unrelated_log_and_diff() -> None:
    """Mentioning 'service' in a log must NOT link to an unrelated change in src/app/service.py."""
    logs = ["E   RuntimeError: payment service unreachable during handshake"]
    hunks = [
        "file: src/app/service.py (modified, +1/-1)\n"
        "@@ -40,3 +40,3 @@ def format_banner(title):\n"
        '-    return f"[{title}]"\n'
        '+    return f"<{title}>"'
    ]
    status, is_sup, _, proof_ok, _ = derive_hypothesis_verdict(
        falsifier_observed="no",
        direct_proof_observed=True,
        supporting_log_quote="E   RuntimeError: payment service unreachable during handshake",
        supporting_diff_quote='+    return f"<{title}>"',
        tool_output=hunks[0],
        ci_failure_lines=logs,
        ci_diff_hunks=hunks,
        ci_changed_files=["src/app/service.py"],
    )
    assert (status, is_sup, proof_ok) == ("inconclusive", False, False)


def test_ci_support_missing_either_quote_is_rejected() -> None:
    status, is_sup, _, proof_ok, _ = derive_hypothesis_verdict(
        falsifier_observed="no",
        direct_proof_observed=True,
        supporting_log_quote="E   AssertionError: assert 110.0 == 90.0",
        supporting_diff_quote=None,
        tool_output="\n".join(_CALC_DIFF_HUNKS),
        ci_failure_lines=_CALC_FAILURE_LINES,
        ci_diff_hunks=_CALC_DIFF_HUNKS,
        ci_changed_files=_CALC_CHANGED_FILES,
    )
    assert (status, is_sup, proof_ok) == ("inconclusive", False, False)


async def test_update_ledger_passes_ci_context_on_every_hypothesis() -> None:
    captured_prompts: list[str] = []

    class _StubLLM:
        async def generate_structured(
            self, *, system_prompt: str, user_prompt: str, response_model: object
        ) -> tuple[EvidenceEvaluationOutput, int]:
            captured_prompts.append(user_prompt)
            return (
                EvidenceEvaluationOutput(
                    falsifier_observed="no",
                    direct_proof_observed=True,
                    supporting_log_quote="E   AssertionError: assert 110.0 == 90.0",
                    supporting_diff_quote="+    return round(subtotal + discount, 2)",
                    summary="calculate_total added discount instead of subtracting.",
                ),
                35,
            )

    node = make_update_ledger_node(_StubLLM())  # type: ignore[arg-type]
    h1 = HypothesisItem(
        id="H1",
        rank=1,
        claim="calculate_total inverted the discount sign",
        falsifier="Diff of src/shop/service.py does not alter calculate_total",
        target_file="src/shop/service.py",
        suggested_tool="github_commit_diff",
        status="open",
    )
    out = await node(
        {
            "parsed": ParsedIncident(
                service="shop",
                repo="org/shop",
                commit_sha="dc555e574160be2ba7ecbd3d675ad651f818bc50",
                error_category="ci_error",
                error_message="CI failed",
                parse_status="parsed",
            ),
            "hypotheses": [h1],
            "evidence_log": [],
            "ci_failure_lines": _CALC_FAILURE_LINES,
            "ci_diff_hunks": _CALC_DIFF_HUNKS,
            "ci_changed_files": _CALC_CHANGED_FILES,
            "last_tool_result": ToolResultPayload(
                hypothesis_id="H1",
                tool_name="github_commit_diff",
                source="github",
                artifact="github:org/shop@dc555e574160",
                ok=True,
                content="metadata-only tool output",
            ),
        }
    )
    assert out["hypotheses"][0].status == "supported"
    ev = out["evidence_log"][0]
    assert ev.verified_log_quote == "E   AssertionError: assert 110.0 == 90.0"
    assert ev.verified_diff_quote == "+    return round(subtotal + discount, 2)"
    prompt = captured_prompts[0]
    assert "assert 110.0 == 90.0" in prompt
    assert "subtotal + discount" in prompt
    assert "src/shop/service.py" in prompt


async def test_report_guarantees_sha_file_symbol_and_both_quotes() -> None:
    class _SparseReportLLM:
        async def generate_structured(
            self, *, system_prompt: str, user_prompt: str, response_model: object
        ) -> tuple[ReportDraftOutput, int]:
            return (
                ReportDraftOutput(
                    summary="The CI run failed due to a math bug.",
                    proposed_root_cause="Inverted sign in discount calculation.",
                    timeline=["CI failed"],
                    suggested_next_step="Fix the operator and add a regression check.",
                    limitations=[],
                ),
                40,
            )

    sha = "dc555e574160be2ba7ecbd3d675ad651f818bc50"
    ev = EvidenceItem(
        id="E1",
        source="github",
        artifact="github:org/shop@dc555e574160",
        summary="Matched failure log and diff hunk.",
        supports=["H1"],
        verified_log_quote="E   AssertionError: assert 110.0 == 90.0",
        verified_diff_quote="+    return round(subtotal + discount, 2)",
    )
    h1 = HypothesisItem(
        id="H1",
        rank=1,
        claim="Inverted sign in calculate_total",
        falsifier="Diff does not change calculate_total",
        status="supported",
        supporting_evidence_ids=["E1"],
    )
    node = make_draft_report_node(_SparseReportLLM())  # type: ignore[arg-type]
    out = await node(
        {
            "commit_sha": sha,
            "ci_changed_files": _CALC_CHANGED_FILES,
            "ci_failure_lines": _CALC_FAILURE_LINES,
            "ci_diff_hunks": _CALC_DIFF_HUNKS,
            "hypotheses": [h1],
            "evidence_log": [ev],
        }
    )
    report = out["report_draft"]
    assert report.outcome == "completed"
    for target_text in (report.summary, report.proposed_root_cause):
        assert target_text is not None
        assert sha in target_text
        assert "src/shop/service.py" in target_text
        assert "calculate_total" in target_text
        assert "E   AssertionError: assert 110.0 == 90.0" in target_text
        assert "+    return round(subtotal + discount, 2)" in target_text


def test_wrong_file_claim_cannot_reuse_another_files_diff_hunk() -> None:
    """A hypothesis blaming tests/test_app.py must NOT be supported by a service.py diff hunk."""
    status, is_sup, is_ref, proof_ok, note = derive_hypothesis_verdict(
        falsifier_observed="no",
        direct_proof_observed=True,
        supporting_log_quote="E   AssertionError: assert 110.0 == 90.0",
        supporting_diff_quote="+    return round(subtotal + discount, 2)",
        tool_output="\n".join(_CALC_DIFF_HUNKS),
        claim="The test failures are due to incorrect test expectations in 'tests/test_app.py'.",
        target_file="src/shop/service.py",
        ci_failure_lines=_CALC_FAILURE_LINES,
        ci_diff_hunks=_CALC_DIFF_HUNKS,
        ci_changed_files=_CALC_CHANGED_FILES,
    )
    assert (status, is_sup, is_ref, proof_ok) == ("inconclusive", False, False, False)
    assert note is not None and "different file" in note.lower()

    # Claim naming the actual changed file still passes.
    ok_status, ok_sup, _, ok_proof, ok_note = derive_hypothesis_verdict(
        falsifier_observed="no",
        direct_proof_observed=True,
        supporting_log_quote="E   AssertionError: assert 110.0 == 90.0",
        supporting_diff_quote="+    return round(subtotal + discount, 2)",
        tool_output="\n".join(_CALC_DIFF_HUNKS),
        claim="Change in 'src/shop/service.py' broke calculate_total.",
        target_file="src/shop/service.py",
        ci_failure_lines=_CALC_FAILURE_LINES,
        ci_diff_hunks=_CALC_DIFF_HUNKS,
        ci_changed_files=_CALC_CHANGED_FILES,
    )
    assert (ok_status, ok_sup, ok_proof, ok_note) == ("supported", True, True, None)


def test_target_file_must_be_in_changed_files_and_match_diff_quote() -> None:
    ok_none, err_none = target_file_matches_diff_quote(
        target_file="none",
        diff_quote="+    return round(subtotal + discount, 2)",
        ci_changed_files=_CALC_CHANGED_FILES,
        ci_diff_hunks=_CALC_DIFF_HUNKS,
    )
    assert ok_none is False and err_none is not None

    ok_missing, _ = target_file_matches_diff_quote(
        target_file="tests/test_app.py",
        diff_quote="+    return round(subtotal + discount, 2)",
        ci_changed_files=_CALC_CHANGED_FILES,
        ci_diff_hunks=_CALC_DIFF_HUNKS,
    )
    assert ok_missing is False

    two_hunks = [
        *_CALC_DIFF_HUNKS,
        "file: README.md (modified, +1/-0)\n@@ -1,1 +1,2 @@\n+# Note",
    ]
    ok_wrong_hunk, _ = target_file_matches_diff_quote(
        target_file="README.md",
        diff_quote="+    return round(subtotal + discount, 2)",
        ci_changed_files=["src/shop/service.py", "README.md"],
        ci_diff_hunks=two_hunks,
    )
    assert ok_wrong_hunk is False

    ok_exact, err_exact = target_file_matches_diff_quote(
        target_file="src/shop/service.py",
        diff_quote="+    return round(subtotal + discount, 2)",
        ci_changed_files=["src/shop/service.py", "README.md"],
        ci_diff_hunks=two_hunks,
    )
    assert (ok_exact, err_exact) == (True, None)


async def test_decide_checks_same_cause_for_shared_file_and_hunk() -> None:
    h1 = HypothesisItem(
        id="H1",
        rank=1,
        claim="calculate_total added discount instead of subtracting",
        falsifier="Diff does not touch calculate_total",
        target_file="src/shop/service.py",
        status="supported",
        supporting_evidence_ids=["E1"],
    )
    h2 = HypothesisItem(
        id="H2",
        rank=2,
        claim="Inverted discount formula caused calculate_total assertion failure",
        falsifier="Diff leaves discount subtraction intact",
        target_file="src/shop/service.py",
        status="supported",
        supporting_evidence_ids=["E2"],
    )
    e1 = EvidenceItem(
        id="E1",
        source="github",
        artifact="github:org/shop@sha",
        summary="matched",
        supports=["H1"],
        verified_log_quote="E   assert 110.0 == 90.0",
        verified_diff_quote="+    return round(subtotal + discount, 2)",
    )
    e2 = EvidenceItem(
        id="E2",
        source="github",
        artifact="github:org/shop@sha",
        summary="matched",
        supports=["H2"],
        verified_log_quote="E   assert 125.0 == 75.0",
        verified_diff_quote="+    return round(subtotal + discount, 2)",
    )
    assert find_shared_file_and_hunk([h1, h2], [e1, e2], _CALC_DIFF_HUNKS, _CALC_CHANGED_FILES)

    class _SameLLM:
        def __init__(self, same: bool) -> None:
            self._same = same

        async def generate_structured(
            self, *, system_prompt: str, user_prompt: str, response_model: object
        ) -> tuple[SameCauseOutput, int]:
            return SameCauseOutput(same_cause=self._same, reason="Checked both claims."), 15

    # Same cause -> collapses to H1 (completed)
    merged = await make_decide_node(InvestigationBudget(), llm=_SameLLM(True))(  # type: ignore[arg-type]
        {
            "hypotheses": [h1, h2],
            "evidence_log": [e1, e2],
            "ci_diff_hunks": _CALC_DIFF_HUNKS,
            "ci_changed_files": _CALC_CHANGED_FILES,
        }
    )
    assert merged["outcome"] == "completed"
    assert merged["same_cause_winner_id"] == "H1"

    # Distinct causes -> stays conservative tie (inconclusive)
    distinct = await make_decide_node(InvestigationBudget(), llm=_SameLLM(False))(  # type: ignore[arg-type]
        {
            "hypotheses": [h1, h2],
            "evidence_log": [e1, e2],
            "ci_diff_hunks": _CALC_DIFF_HUNKS,
            "ci_changed_files": _CALC_CHANGED_FILES,
        }
    )
    assert distinct["outcome"] == "inconclusive"
    assert distinct["confidence"] == "low"


async def test_report_notes_unchanged_tests_assumption() -> None:
    class _StubReportLLM:
        async def generate_structured(
            self, *, system_prompt: str, user_prompt: str, response_model: object
        ) -> tuple[ReportDraftOutput, int]:
            return (
                ReportDraftOutput(
                    summary="Root cause confirmed in service.py.",
                    proposed_root_cause="Discount sign inverted in calculate_total.",
                    timeline=["CI failed"],
                    suggested_next_step="Revert sign change.",
                    limitations=[],
                ),
                20,
            )

    ev = EvidenceItem(
        id="E1",
        source="github",
        artifact="github:org/shop@abc1234",
        summary="matched",
        supports=["H1"],
        verified_log_quote="E   AssertionError: assert 110.0 == 90.0",
        verified_diff_quote="+    return round(subtotal + discount, 2)",
    )
    h1 = HypothesisItem(
        id="H1",
        rank=1,
        claim="Inverted discount sign in calculate_total",
        falsifier="Diff untouched",
        target_file="src/shop/service.py",
        status="supported",
        supporting_evidence_ids=["E1"],
    )
    node = make_draft_report_node(_StubReportLLM())  # type: ignore[arg-type]
    out_unchanged = await node(
        {
            "commit_sha": "abc1234567890",
            "ci_changed_files": ["src/shop/service.py"],
            "ci_failure_lines": _CALC_FAILURE_LINES,
            "ci_diff_hunks": _CALC_DIFF_HUNKS,
            "hypotheses": [h1],
            "evidence_log": [ev],
        }
    )
    assert any(
        "intended behavior" in lim.lower() for lim in out_unchanged["report_draft"].limitations
    )
    assert "intended behavior" in out_unchanged["report_draft"].summary.lower()

    out_with_tests = await node(
        {
            "commit_sha": "abc1234567890",
            "ci_changed_files": ["src/shop/service.py", "tests/test_app.py"],
            "ci_failure_lines": _CALC_FAILURE_LINES,
            "ci_diff_hunks": _CALC_DIFF_HUNKS,
            "hypotheses": [h1],
            "evidence_log": [ev],
        }
    )
    assert not any(
        "intended behavior" in lim.lower() for lim in out_with_tests["report_draft"].limitations
    )


def test_followup_prompt_requires_declarative_falsifiers_and_target_file() -> None:
    assert "target_file" in FOLLOWUP_SYSTEM_PROMPT
    assert "DECLARATIVE" in FOLLOWUP_SYSTEM_PROMPT
    assert "Check if" in FOLLOWUP_SYSTEM_PROMPT


def test_report_draft_output_ignores_harmless_extra_llm_fields() -> None:
    parsed = ReportDraftOutput.model_validate(
        {
            "summary": "Confirmed root cause.",
            "proposed_root_cause": "Bad sign in calculate_total",
            "timeline": ["CI failed"],
            "suggested_next_step": "Fix operator.",
            "limitations": [],
            "evidence": ["extra key sometimes emitted by function_calling"],
        }
    )
    assert parsed.summary == "Confirmed root cause."


def test_e1_failure_line_related_to_target_diff_cannot_refute() -> None:
    """A failure line related to target_file's diff hunk cannot refute that hypothesis."""
    env_logs = [
        "tests/test_settings.py::test_load_webhook_secret FAILED",
        "E   KeyError: 'WEBHOOK_SIGNING_SECRET'",
    ]
    env_hunks = [
        "file: src/app/settings.py (modified, +1/-1)\n"
        "@@ -12,4 +12,4 @@ def get_webhook_secret() -> str:\n"
        '-    return os.environ["PAYMENT_WEBHOOK_SECRET"]\n'
        '+    return os.environ["WEBHOOK_SIGNING_SECRET"]'
    ]
    status, is_sup, is_ref, proof_ok, note = derive_hypothesis_verdict(
        falsifier_observed="yes",
        direct_proof_observed=False,
        supporting_log_quote=None,
        refuting_quote="E   KeyError: 'WEBHOOK_SIGNING_SECRET'",
        tool_output="\n".join(env_logs),
        target_file="src/app/settings.py",
        ci_failure_lines=env_logs,
        ci_diff_hunks=env_hunks,
        ci_changed_files=["src/app/settings.py"],
    )
    assert (status, is_sup, is_ref, proof_ok) == ("inconclusive", False, False, False)
    assert note is not None and "cannot refute" in note.lower()

    # The modified diff line itself also cannot refute its own target_file hypothesis.
    status2, _, is_ref2, _, _ = derive_hypothesis_verdict(
        falsifier_observed="yes",
        direct_proof_observed=False,
        supporting_log_quote=None,
        refuting_quote='+    return os.environ["WEBHOOK_SIGNING_SECRET"]',
        tool_output=env_hunks[0],
        target_file="src/app/settings.py",
        ci_failure_lines=env_logs,
        ci_diff_hunks=env_hunks,
        ci_changed_files=["src/app/settings.py"],
    )
    assert (status2, is_ref2) == ("inconclusive", False)


async def test_llm_api_errors_402_429_timeout_end_as_failed_with_reason() -> None:
    """HTTP 402, 429, and timeout errors must end as outcome='failed', never 'inconclusive'."""
    import httpx

    from incidentiq.agents.graph import build_investigation_graph
    from incidentiq.agents.tools import ReadOnlyToolExecutor
    from incidentiq.integrations.github.client import GitHubClient

    sha = "abc1234567890"

    def gh_handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/actions/runs/55"):
            return httpx.Response(
                200,
                json={"id": 55, "name": "CI", "conclusion": "failure", "head_sha": sha},
            )
        if path.endswith("/actions/runs/55/jobs"):
            return httpx.Response(
                200,
                json={"jobs": [{"id": 550, "name": "test", "conclusion": "failure"}]},
            )
        if path.endswith("/actions/jobs/550/logs"):
            return httpx.Response(200, text="E   AssertionError: assert 1 == 2\n")
        if path.endswith(f"/commits/{sha}"):
            return httpx.Response(
                200,
                json={
                    "sha": sha,
                    "commit": {"message": "change"},
                    "files": [
                        {
                            "filename": "src/a.py",
                            "status": "modified",
                            "patch": "-return 2\n+return 1",
                        }
                    ],
                },
            )
        return httpx.Response(404)

    for label, exc in (
        (
            "402",
            httpx.HTTPStatusError(
                "402 Payment Required",
                request=httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions"),
                response=httpx.Response(402),
            ),
        ),
        (
            "429",
            httpx.HTTPStatusError(
                "429 Too Many Requests",
                request=httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions"),
                response=httpx.Response(429),
            ),
        ),
        ("timeout", httpx.ReadTimeout("timed out after 60s")),
    ):

        class _FailingLLM:
            def __init__(self, error: Exception) -> None:
                self._error = error

            async def generate_structured(
                self, *, system_prompt: str, user_prompt: str, response_model: object
            ) -> tuple[object, int]:
                raise self._error

        graph = build_investigation_graph(
            llm=_FailingLLM(exc),  # type: ignore[arg-type]
            tool_executor=ReadOnlyToolExecutor(
                github_client=GitHubClient(transport=httpx.MockTransport(gh_handler))
            ),
        )
        state = await graph.ainvoke(
            {
                "incident_id": f"err-{label}",
                "investigation_id": f"err-{label}",
                "service": "acme/api",
                "repo": "acme/api",
                "commit_sha": sha,
                "run_id": "55",
                "raw_log": "workflow=CI\nconclusion=failure\nrun_id=55",
                "fallback_error_message": "CI failed",
            }
        )
        assert state["outcome"] == "failed", f"{label} should fail, got {state['outcome']}"
        assert state["confidence"] == "none"
        report = state["report_draft"]
        assert report is not None
        assert report.outcome == "failed"
        assert report.proposed_root_cause is None
        assert label in report.summary or "timed out" in report.summary.lower()


async def test_update_ledger_llm_error_sets_error_info_and_fails_report() -> None:
    """When update_ledger hits an LLM API error, decide & draft_report end as 'failed'."""
    h1 = HypothesisItem(
        id="H1",
        rank=1,
        claim="Change in src/shop/service.py broke calculate_total",
        falsifier="Diff did not alter calculate_total",
        target_file="src/shop/service.py",
        suggested_tool="github_commit_diff",
        status="open",
    )

    class _ErrLLM:
        async def generate_structured(
            self, *, system_prompt: str, user_prompt: str, response_model: object
        ) -> tuple[EvidenceEvaluationOutput, int]:
            raise RuntimeError("429 Too Many Requests")

    upd = await make_update_ledger_node(_ErrLLM())(  # type: ignore[arg-type]
        {
            "hypotheses": [h1],
            "evidence_log": [],
            "last_tool_result": ToolResultPayload(
                hypothesis_id="H1",
                tool_name="github_commit_diff",
                source="github",
                artifact="github:org/shop@abc1234",
                ok=True,
                content="diff text",
            ),
        }
    )
    assert "429 Too Many Requests" in upd["error_info"]

    dec = await make_decide_node(InvestigationBudget())(
        {
            "hypotheses": upd["hypotheses"],
            "evidence_log": [],
            "error_info": upd["error_info"],
        }
    )
    assert dec["outcome"] == "failed"
    assert dec["needs_followup"] is False

    rep = await make_draft_report_node(_ErrLLM())(  # type: ignore[arg-type]
        {
            "hypotheses": upd["hypotheses"],
            "evidence_log": [
                EvidenceItem(id="E1", source="github", artifact="logs", summary="pre-fetched")
            ],
            "error_info": upd["error_info"],
        }
    )
    assert rep["outcome"] == "failed"
    assert rep["report_draft"].outcome == "failed"
    assert "429 Too Many Requests" in rep["report_draft"].summary
