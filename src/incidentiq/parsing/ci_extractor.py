"""Deterministic extraction of CI failure lines and diff hunks (zero LLM calls).

All inputs are treated as untrusted external data: secrets are redacted first and output
sizes are strictly bounded.
"""

from __future__ import annotations

import re

from incidentiq.core.security import redact_secrets
from incidentiq.integrations.github.schemas import GitHubFileDiff

DEFAULT_MAX_FAILURE_LINES = 80
DEFAULT_MAX_FAILURE_CHARS = 4_000
DEFAULT_MAX_DIFF_CHARS = 4_000
DEFAULT_FALLBACK_TAIL_LINES = 25

_GH_TIMESTAMP_PREFIX_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z\s?")

_FAILURE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"={3,}\s*(?:FAILURES|ERRORS|short test summary info)\s*={3,}", re.IGNORECASE),
    re.compile(r"(?:::|\s)FAILED\b"),
    re.compile(r"\bERROR\s+collecting\s+\S+"),
    re.compile(r"^E\s+(?:assert\b|\+\s+where\b|\w*(?:Error|Exception)\b)"),
    re.compile(r"Traceback \(most recent call last\):"),
    re.compile(
        r"\b(?:AssertionError|ImportError|ModuleNotFoundError|SyntaxError|"
        r"IndentationError|NameError|TypeError|ValueError|RuntimeError|"
        r"KeyError|AttributeError|ZeroDivisionError)\b"
    ),
    # Non-pytest CI / dependency / build / lint failures
    re.compile(r"\bERROR:\s+(?:No matching distribution|Could not find|ResolutionImpossible)"),
    re.compile(r"\b(?:npm ERR!|pip(?:\d+)?\s+error|uv\s+error|fatal:)\b", re.IGNORECASE),
    re.compile(r"##\[error\]"),
    re.compile(r"Process completed with exit code [1-9]\d*"),
    re.compile(r"\b(?:command not found|Permission denied)\b", re.IGNORECASE),
    re.compile(r"^\S+\.py:\d+:\d+:\s+[A-Z]\d{3,4}\b"),
)


def strip_ci_timestamp(line: str) -> str:
    """Remove leading GitHub Actions ISO-8601 UTC timestamp prefix if present."""
    return _GH_TIMESTAMP_PREFIX_RE.sub("", line)


def _is_noise_line(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return True
    lower = stripped.lower()
    return lower.startswith(
        (
            "##[group]",
            "##[endgroup]",
            "node.js 20 is deprecated",
            "post job cleanup",
            "cleaning up orphan",
        )
    )


def extract_failure_lines(
    raw_log: str,
    *,
    max_lines: int = DEFAULT_MAX_FAILURE_LINES,
    max_chars: int = DEFAULT_MAX_FAILURE_CHARS,
) -> tuple[list[str], bool]:
    """Extract redacted failure lines from a CI job log with bounded tail fallback.

    Returns ``(lines, used_fallback)`` where ``used_fallback`` is True when no known
    failure pattern matched and the bounded tail of the log was returned instead.
    """
    if not raw_log or not raw_log.strip():
        return [], False

    sanitized = redact_secrets(raw_log)
    cleaned_lines = [strip_ci_timestamp(ln.rstrip()) for ln in sanitized.splitlines()]

    hit_indices: set[int] = set()
    for idx, line in enumerate(cleaned_lines):
        if _is_noise_line(line):
            continue
        if any(pat.search(line) for pat in _FAILURE_PATTERNS):
            hit_indices.add(idx)
            # Keep minimal immediate context line after traceback/error header.
            if idx + 1 < len(cleaned_lines) and not _is_noise_line(cleaned_lines[idx + 1]):
                hit_indices.add(idx + 1)

    used_fallback = False
    if hit_indices:
        candidate_lines = [cleaned_lines[i].strip() for i in sorted(hit_indices)]
    else:
        used_fallback = True
        non_empty = [ln.strip() for ln in cleaned_lines if not _is_noise_line(ln)]
        tail_count = min(DEFAULT_FALLBACK_TAIL_LINES, max_lines)
        candidate_lines = non_empty[-tail_count:]

    selected: list[str] = []
    seen: set[str] = set()
    used_chars = 0
    for line in candidate_lines:
        if not line or line in seen:
            continue
        bounded_line = line[:400]
        projected = used_chars + len(bounded_line) + (1 if selected else 0)
        if len(selected) >= max_lines or projected > max_chars:
            break
        selected.append(bounded_line)
        seen.add(bounded_line)
        used_chars = projected

    return selected, used_fallback


def extract_diff_hunks(
    files: list[GitHubFileDiff],
    *,
    max_chars: int = DEFAULT_MAX_DIFF_CHARS,
) -> tuple[list[str], list[str], bool]:
    """Return ``(changed_files, redacted_hunks, truncated)`` from commit file diffs."""
    changed_files: list[str] = []
    hunks: list[str] = []
    used_chars = 0
    truncated = False

    for file_diff in files:
        changed_files.append(file_diff.filename)
        header = (
            f"file: {file_diff.filename} ({file_diff.status}, "
            f"+{file_diff.additions}/-{file_diff.deletions})"
        )
        patch = redact_secrets(file_diff.patch) if file_diff.patch else "(no patch text)"
        entry = f"{header}\n{patch}"
        if used_chars + len(entry) > max_chars:
            remaining = max_chars - used_chars
            if remaining > len(header) + 20:
                hunks.append(entry[:remaining])
            truncated = True
            break
        hunks.append(entry)
        used_chars += len(entry) + 1
        if file_diff.patch_truncated:
            truncated = True

    return changed_files, hunks, truncated
