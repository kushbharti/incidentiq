"""Deterministic parser for GitHub Actions, Pytest, and Python failure logs.

Extracts structured error details, normalized file paths, line numbers, timestamps,
dependency/config clues, and preserves a SHA-256 hash of the original redacted evidence.
No LLM calls are made here; untrusted log text is strictly parsed as data.
"""

from __future__ import annotations

import hashlib
import re
from datetime import datetime

from incidentiq.core.security import redact_secrets
from incidentiq.schemas.incidents import ErrorCategory, ParsedIncident, ParseStatus, StackFrame

MAX_PARSED_LINES = 2_000
MAX_STACK_FRAMES = 30
MAX_CI_ERROR_LINES = 10
MAX_ERROR_MESSAGE_CHARS = 1_000
MAX_CODE_LINE_CHARS = 300

_ANSI_ESCAPE_RE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")

_GHA_TIMESTAMP_RE = re.compile(
    r"^(?P<ts>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2}))\s+(?P<rest>.*)$"
)
_GHA_ERROR_RE = re.compile(r"^##\[error\](?P<msg>.+)$", re.IGNORECASE)

_TRACEBACK_FRAME_RE = re.compile(
    r'^\s*File\s+"(?P<file>[^"]+)",\s+line\s+(?P<line>\d+)(?:,\s+in\s+(?P<func>.+))?$'
)
_PYTEST_LOC_RE = re.compile(
    r"^(?P<file>[\w./\\-]+?\.[A-Za-z0-9]+):(?P<line>\d+)(?::\s*(?P<rest>.*))?$"
)
_PYTEST_FAILED_RE = re.compile(
    r"^FAILED\s+(?P<target>[\w./\\-]+?)(?:::(?P<test>[^\s-]+))?\s+-\s+"
    r"(?P<exc>[A-Za-z_][A-Za-z0-9_.]*):\s*(?P<msg>.+)$"
)
_PYTEST_E_LINE_RE = re.compile(r"^E\s+(?P<exc>[A-Za-z_][A-Za-z0-9_.]*):\s*(?P<msg>.+)$")

_EXCEPTION_LINE_RE = re.compile(
    r"^(?P<exc>(?:[A-Za-z_][A-Za-z0-9_]*\.)*"
    r"[A-Za-z_][A-Za-z0-9_]*(?:Error|Exception|Timeout|Failure|Exit|Interrupt|Fault))"
    r"(?::\s*(?P<msg>.*))?$"
)

_MISSING_MODULE_RE = re.compile(r"No module named ['\"](?P<pkg>[A-Za-z0-9_.-]+)['\"]")
_NO_DIST_RE = re.compile(
    r"(?:No matching distribution found for|"
    r"Could not find a version that satisfies the requirement)"
    r"\s+(?P<pkg>[A-Za-z0-9_.\[\]>=<!~-]+)",
    re.IGNORECASE,
)
_MISSING_ENV_RE = re.compile(
    r"(?:UndefinedValueError:\s*(?P<decouple_key>[A-Z][A-Z0-9_]+)\s+not found|"
    r"Environment variable ['\"]?(?P<env_key>[A-Z][A-Z0-9_]+)['\"]?"
    r"\s+(?:is\s+)?(?:not set|missing)|"
    r"KeyError:\s*['\"](?P<key_err>[A-Z][A-Z0-9_]{2,})['\"])"
)

_RUNNER_PREFIX_RE = re.compile(
    r"^(?:/home/runner/work/[^/]+/[^/]+/|/github/workspace/|[A-Za-z]:/a/[^/]+/[^/]+/)"
)

_TIMEOUT_TYPES = frozenset(
    {
        "TimeoutError",
        "ConnectionTimeout",
        "ReadTimeout",
        "ConnectTimeout",
        "ConnectionError",
        "ConnectionRefusedError",
        "ConnectionResetError",
        "BrokenPipeError",
    }
)
_SYNTAX_TYPES = frozenset({"SyntaxError", "IndentationError", "TabError"})
_DEPENDENCY_TYPES = frozenset({"ModuleNotFoundError", "ImportError"})


def _normalize_path(raw_path: str) -> str:
    """Normalize path separators and strip common GitHub Actions runner prefixes."""
    normalized = raw_path.strip().replace("\\", "/")
    normalized = _RUNNER_PREFIX_RE.sub("", normalized)
    return normalized[:500]


def _parse_iso_timestamp(raw_ts: str) -> datetime | None:
    """Parse an ISO-8601 timestamp safely, trimming excessive fractional digits."""
    cleaned = raw_ts.replace("Z", "+00:00")
    match = re.match(
        r"^(?P<base>\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?P<frac>\.\d+)?(?P<tz>.+)?$", cleaned
    )
    if not match:
        return None
    frac = match.group("frac") or ""
    if len(frac) > 7:  # Python datetime supports up to microseconds (6 digits + '.')
        frac = frac[:7]
    tz = match.group("tz") or ""
    try:
        return datetime.fromisoformat(f"{match.group('base')}{frac}{tz}")
    except ValueError:
        return None


def _clean_line(line: str) -> str:
    """Remove ANSI escape codes and unsafe control characters."""
    without_ansi = _ANSI_ESCAPE_RE.sub("", line)
    return _CONTROL_CHAR_RE.sub("", without_ansi).rstrip("\r")


def _classify_error(
    *,
    error_type: str | None,
    missing_dependency: str | None,
    missing_env_key: str | None,
    has_pytest_failure: bool,
    has_ci_error: bool,
) -> ErrorCategory:
    short_type = error_type.split(".")[-1] if error_type else None
    if short_type in _SYNTAX_TYPES:
        return "syntax_error"
    if missing_dependency or short_type in _DEPENDENCY_TYPES:
        return "dependency_error"
    if missing_env_key or short_type == "UndefinedValueError":
        return "configuration_error"
    if short_type in _TIMEOUT_TYPES:
        return "network_timeout"
    if has_pytest_failure and short_type == "AssertionError":
        return "test_failure"
    if short_type:
        return "python_exception"
    if has_pytest_failure:
        return "test_failure"
    if has_ci_error:
        return "ci_error"
    return "unknown"


def _pick_primary_frame(frames: list[StackFrame]) -> StackFrame | None:
    """Prefer the deepest non-stdlib/site-packages frame; fall back to the deepest frame."""
    if not frames:
        return None
    app_frames = [
        frame
        for frame in frames
        if "site-packages/" not in frame.file_path
        and "/lib/python" not in frame.file_path
        and not frame.file_path.startswith("<")
    ]
    return app_frames[-1] if app_frames else frames[-1]


def parse_incident_log(
    *,
    raw_log: str | None,
    service: str,
    fallback_error_message: str | None = None,
    repo: str | None = None,
    commit_sha: str | None = None,
    run_id: str | None = None,
) -> ParsedIncident:
    """Parse raw failure logs into a validated ParsedIncident while preserving evidence metadata."""
    warnings: list[str] = []
    if not raw_log or not raw_log.strip():
        message = (
            redact_secrets(fallback_error_message.strip())[:MAX_ERROR_MESSAGE_CHARS]
            if fallback_error_message and fallback_error_message.strip()
            else "No log output provided."
        )
        return ParsedIncident(
            service=service,
            repo=repo,
            commit_sha=commit_sha,
            run_id=run_id,
            error_category="unknown",
            error_message=message,
            parse_status="empty",
            warnings=["Raw log was empty or omitted."],
            raw_log_line_count=0,
            raw_log_sha256=None,
        )

    sanitized_log = redact_secrets(raw_log)
    evidence_hash = hashlib.sha256(sanitized_log.encode("utf-8")).hexdigest()
    all_lines = sanitized_log.splitlines()
    line_count = len(all_lines)
    truncated = line_count > MAX_PARSED_LINES
    if truncated:
        warnings.append(f"Log exceeded {MAX_PARSED_LINES} lines; parsed the trailing window.")
        lines = all_lines[-MAX_PARSED_LINES:]
    else:
        lines = all_lines

    timestamps: list[datetime] = []
    frames: list[StackFrame] = []
    ci_error_lines: list[str] = []
    error_type: str | None = None
    error_message: str | None = None
    missing_dependency: str | None = None
    missing_env_key: str | None = None
    has_pytest_failure = False
    pending_frame: dict[str, object] | None = None
    last_pytest_loc: tuple[str, int] | None = None
    seen_traceback = False

    for raw_line in lines:
        cleaned = _clean_line(raw_line)
        if not cleaned.strip():
            pending_frame = None
            continue

        ts_match = _GHA_TIMESTAMP_RE.match(cleaned)
        if ts_match:
            parsed_ts = _parse_iso_timestamp(ts_match.group("ts"))
            if parsed_ts is not None:
                timestamps.append(parsed_ts)
            content = ts_match.group("rest")
        else:
            content = cleaned

        stripped = content.strip()
        if "Traceback (most recent call last):" in stripped:
            seen_traceback = True

        gha_err = _GHA_ERROR_RE.match(stripped)
        if gha_err:
            msg = gha_err.group("msg").strip()[:MAX_ERROR_MESSAGE_CHARS]
            if len(ci_error_lines) < MAX_CI_ERROR_LINES and msg not in ci_error_lines:
                ci_error_lines.append(msg)
            stripped = msg

        frame_match = _TRACEBACK_FRAME_RE.match(content)
        if frame_match:
            pending_frame = {
                "file_path": _normalize_path(frame_match.group("file")),
                "line_number": int(frame_match.group("line")),
                "function_name": frame_match.group("func"),
            }
            frames.append(
                StackFrame(
                    file_path=str(pending_frame["file_path"]),
                    line_number=int(frame_match.group("line")),
                    function_name=frame_match.group("func"),
                )
            )
            continue

        if pending_frame is not None and frames:
            if not _EXCEPTION_LINE_RE.match(stripped) and stripped != "^":
                frames[-1] = frames[-1].model_copy(
                    update={"code_line": stripped[:MAX_CODE_LINE_CHARS]}
                )
                pending_frame = None
                continue
            pending_frame = None

        pytest_failed = _PYTEST_FAILED_RE.match(stripped)
        if pytest_failed:
            has_pytest_failure = True
            error_type = pytest_failed.group("exc")
            error_message = pytest_failed.group("msg").strip()[:MAX_ERROR_MESSAGE_CHARS]
            target_file = _normalize_path(pytest_failed.group("target"))
            if not frames and target_file:
                frames.append(
                    StackFrame(
                        file_path=target_file,
                        line_number=1,
                        function_name=pytest_failed.group("test"),
                    )
                )

        pytest_loc = _PYTEST_LOC_RE.match(stripped)
        if pytest_loc:
            rest = (pytest_loc.group("rest") or "").strip()
            norm_path = _normalize_path(pytest_loc.group("file"))
            line_num = int(pytest_loc.group("line"))
            if not rest:
                last_pytest_loc = (norm_path, line_num)
            elif not frames:
                loc_exc = _EXCEPTION_LINE_RE.match(rest)
                if loc_exc or "ERROR" in rest or "FAIL" in rest:
                    frames.append(StackFrame(file_path=norm_path, line_number=line_num))
                    if loc_exc:
                        error_type = loc_exc.group("exc")
                        error_message = (loc_exc.group("msg") or stripped).strip()[
                            :MAX_ERROR_MESSAGE_CHARS
                        ]

        pytest_e = _PYTEST_E_LINE_RE.match(stripped)
        if pytest_e:
            has_pytest_failure = True
            error_type = pytest_e.group("exc")
            error_message = pytest_e.group("msg").strip()[:MAX_ERROR_MESSAGE_CHARS]
            if not frames and last_pytest_loc is not None:
                frames.append(
                    StackFrame(file_path=last_pytest_loc[0], line_number=last_pytest_loc[1])
                )

        exc_match = _EXCEPTION_LINE_RE.match(stripped)
        if exc_match:
            candidate_type = exc_match.group("exc")
            candidate_msg = (exc_match.group("msg") or "").strip()
            # Prefer explicit exception lines (last one wins for chained tracebacks).
            error_type = candidate_type
            error_message = (candidate_msg or candidate_type)[:MAX_ERROR_MESSAGE_CHARS]

        mod_match = _MISSING_MODULE_RE.search(stripped)
        if mod_match and missing_dependency is None:
            missing_dependency = mod_match.group("pkg")

        dist_match = _NO_DIST_RE.search(stripped)
        if dist_match and missing_dependency is None:
            missing_dependency = dist_match.group("pkg")

        env_match = _MISSING_ENV_RE.search(stripped)
        if env_match and missing_env_key is None:
            missing_env_key = (
                env_match.group("decouple_key")
                or env_match.group("env_key")
                or env_match.group("key_err")
            )

    if len(frames) > MAX_STACK_FRAMES:
        frames = frames[-MAX_STACK_FRAMES:]
        warnings.append(f"Stack trace trimmed to the last {MAX_STACK_FRAMES} frames.")

    if seen_traceback and not error_type:
        warnings.append("Traceback header found, but no terminating exception line was detected.")

    primary_frame = _pick_primary_frame(frames)
    final_message = error_message
    if not final_message:
        if ci_error_lines:
            final_message = ci_error_lines[-1]
        elif fallback_error_message and fallback_error_message.strip():
            final_message = redact_secrets(fallback_error_message.strip())[:MAX_ERROR_MESSAGE_CHARS]
        else:
            final_message = "Unable to extract a structured error message from the provided log."
            warnings.append("No recognized error pattern matched the raw log.")

    category = _classify_error(
        error_type=error_type,
        missing_dependency=missing_dependency,
        missing_env_key=missing_env_key,
        has_pytest_failure=has_pytest_failure,
        has_ci_error=bool(ci_error_lines),
    )

    parse_status: ParseStatus
    if error_type and (primary_frame is not None or missing_dependency or missing_env_key):
        parse_status = "parsed"
    elif error_type or primary_frame is not None or ci_error_lines:
        parse_status = "partial"
    else:
        parse_status = "partial"

    first_ts = min(timestamps) if timestamps else None
    last_ts = max(timestamps) if timestamps else None

    return ParsedIncident(
        service=service,
        repo=repo,
        commit_sha=commit_sha,
        run_id=run_id,
        error_category=category,
        error_type=error_type,
        error_message=final_message,
        primary_file=primary_frame.file_path if primary_frame else None,
        primary_line=primary_frame.line_number if primary_frame else None,
        stack_frames=frames,
        missing_dependency=missing_dependency,
        missing_env_key=missing_env_key,
        first_timestamp=first_ts,
        last_timestamp=last_ts,
        ci_error_lines=ci_error_lines,
        parse_status=parse_status,
        truncated=truncated,
        warnings=warnings,
        raw_log_line_count=line_count,
        raw_log_sha256=evidence_hash,
    )
