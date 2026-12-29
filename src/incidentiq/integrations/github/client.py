"""Strictly read-only GitHub REST API client powered by HTTPX.

Only GET requests are issued by this client. Repository write operations are intentionally
absent and reserved for post-approval publish adapters in later phases.
"""

from __future__ import annotations

import base64
import logging
from datetime import datetime
from typing import Any

import httpx

from incidentiq.core.config import Settings
from incidentiq.core.exceptions import (
    AuthenticationError,
    AuthorizationError,
    ExternalServiceError,
    IncidentIQError,
    NotFoundError,
    RateLimitError,
)
from incidentiq.core.security import (
    redact_secrets,
    validate_commit_sha,
    validate_repo_identifier,
)
from incidentiq.integrations.github.schemas import (
    GitHubCommitDetail,
    GitHubCommitSummary,
    GitHubFileContent,
    GitHubFileDiff,
    GitHubInvestigationSnapshot,
    GitHubWorkflowDetail,
    GitHubWorkflowJob,
    GitHubWorkflowRun,
)

logger = logging.getLogger(__name__)

MAX_FILE_DIFFS = 25
MAX_FILE_CONTENT_CHARS = 32_000
MAX_JOB_LOG_DOWNLOAD_BYTES = 1_048_576
MAX_JOB_LOG_EXCERPT_CHARS = 6_000


def _validate_repo_path(path: str) -> str:
    """Validate a repository-relative file path and reject traversal attempts."""
    cleaned = path.strip().replace("\\", "/")
    if not cleaned or cleaned.startswith("/") or "\x00" in cleaned:
        raise ValueError("File path must be a non-empty relative path.")
    segments = [part for part in cleaned.split("/") if part]
    if any(part == ".." for part in segments):
        raise ValueError("File path must not contain '..' traversal segments.")
    return "/".join(segments)


def _validate_run_id(run_id: int | str) -> int:
    text = str(run_id).strip()
    if not text.isdigit() or int(text) <= 0:
        raise ValueError("Workflow run_id must be a positive integer.")
    return int(text)


def _parse_dt(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None


_FAILURE_LOG_MARKERS = (
    "=== FAILURES ===",
    "=== ERRORS ===",
    "Traceback (most recent call last):",
    "AssertionError",
    "ModuleNotFoundError",
    "ImportError",
    "SyntaxError",
    "FAILED ",
    "ERROR collecting",
    "Process completed with exit code",
)


def _extract_failure_log_excerpt(text: str, *, max_chars: int = MAX_JOB_LOG_EXCERPT_CHARS) -> str:
    """Focus the bounded excerpt on the actual failure block instead of post-job teardown noise."""
    if len(text) <= max_chars:
        return text
    lines = text.splitlines()
    first_hit: int | None = None
    for idx, line in enumerate(lines):
        if any(marker in line for marker in _FAILURE_LOG_MARKERS):
            first_hit = idx
            break
    if first_hit is None:
        return text[-max_chars:]
    start = max(0, first_hit - 12)
    chunk = "\n".join(lines[start:])
    if len(chunk) > max_chars:
        return chunk[:max_chars]
    return chunk


def _truncate_text(text: str, max_chars: int) -> tuple[str, bool]:
    if len(text) <= max_chars:
        return text, False
    return text[:max_chars], True


def _as_dict(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else []


class GitHubClient:
    """Read-only HTTPX client for inspecting commits, diffs, files, and failed workflow runs."""

    def __init__(
        self,
        *,
        base_url: str = "https://api.github.com",
        read_token: str | None = None,
        timeout_seconds: float = 10.0,
        max_response_bytes: int = 262_144,
        max_commits: int = 20,
        max_diff_chars: int = 20_000,
        allowed_repos: list[str] | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._read_token = read_token.strip() if read_token and read_token.strip() else None
        self._timeout = httpx.Timeout(timeout_seconds)
        self._max_response_bytes = max_response_bytes
        self._max_commits = max_commits
        self._max_diff_chars = max_diff_chars
        self._allowed_repos = frozenset(r.lower() for r in (allowed_repos or []) if r.strip())
        self._transport = transport

    @classmethod
    def from_settings(
        cls,
        settings: Settings,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> GitHubClient:
        """Build a GitHubClient from validated application Settings."""
        token = (
            settings.github_read_token.get_secret_value() if settings.github_read_token else None
        )
        return cls(
            base_url=settings.github_api_base_url,
            read_token=token,
            timeout_seconds=settings.github_timeout_seconds,
            max_response_bytes=settings.github_max_response_bytes,
            max_commits=settings.github_max_commits,
            max_diff_chars=settings.github_max_diff_chars,
            allowed_repos=settings.github_allowed_repos,
            transport=transport,
        )

    def _headers(self) -> dict[str, str]:
        headers = {
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
            "User-Agent": "IncidentIQ/0.1.0",
        }
        if self._read_token:
            headers["Authorization"] = f"Bearer {self._read_token}"
        return headers

    def _check_repo(self, repo: str) -> str:
        validated = validate_repo_identifier(repo)
        if self._allowed_repos and validated.lower() not in self._allowed_repos:
            raise AuthorizationError(
                f"Repository '{validated}' is not in the configured allowlist."
            )
        return validated

    def _handle_error_response(self, response: httpx.Response, *, context: str) -> None:
        status_code = response.status_code
        remaining = response.headers.get("X-RateLimit-Remaining")
        retry_after = response.headers.get("Retry-After")

        if status_code == 401:
            raise AuthenticationError("GitHub authentication failed. Verify GITHUB_READ_TOKEN.")
        if status_code == 429 or (status_code == 403 and remaining == "0"):
            details = {"retry_after": retry_after} if retry_after else {}
            raise RateLimitError(
                "GitHub API rate limit exceeded.",
                details=details,
            )
        if status_code == 403:
            body_text = response.text.lower()
            if "rate limit" in body_text:
                details = {"retry_after": retry_after} if retry_after else {}
                raise RateLimitError("GitHub API rate limit exceeded.", details=details)
            raise AuthorizationError(f"GitHub denied read access for {context}.")
        if status_code == 404:
            raise NotFoundError(f"GitHub resource not found for {context}.")
        if status_code >= 500:
            raise ExternalServiceError(
                f"GitHub API returned server error {status_code} for {context}."
            )
        if status_code >= 400:
            raise ExternalServiceError(f"GitHub API returned HTTP {status_code} for {context}.")

    async def _get_json(
        self,
        endpoint: str,
        *,
        params: dict[str, str | int] | None = None,
        context: str,
    ) -> Any:
        url = f"{self._base_url}{endpoint}"
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                headers=self._headers(),
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                response = await client.get(url, params=params)
        except httpx.TimeoutException as exc:
            logger.warning("GitHub API timeout for %s", context)
            raise ExternalServiceError(
                f"GitHub API timed out for {context}.",
                status_code=504,
                error_code="upstream_timeout",
            ) from exc
        except httpx.HTTPError as exc:
            logger.warning("GitHub API transport error for %s: %s", context, type(exc).__name__)
            raise ExternalServiceError(f"GitHub API request failed for {context}.") from exc

        if response.status_code >= 400:
            self._handle_error_response(response, context=context)

        if len(response.content) > self._max_response_bytes:
            raise ExternalServiceError(
                f"GitHub API response exceeded {self._max_response_bytes} bytes for {context}."
            )

        try:
            return response.json()
        except ValueError as exc:
            raise ExternalServiceError(
                f"GitHub API returned malformed JSON for {context}."
            ) from exc

    async def list_recent_commits(
        self,
        repo: str,
        *,
        path: str | None = None,
        since: datetime | None = None,
        limit: int = 10,
    ) -> list[GitHubCommitSummary]:
        """Retrieve recent commits for a repository (optionally filtered by file path or time)."""
        checked_repo = self._check_repo(repo)
        bounded_limit = max(1, min(limit, self._max_commits))
        params: dict[str, str | int] = {"per_page": bounded_limit}
        if path is not None:
            params["path"] = _validate_repo_path(path)
        if since is not None:
            params["since"] = since.isoformat()

        data = await self._get_json(
            f"/repos/{checked_repo}/commits",
            params=params,
            context=f"{checked_repo} commits",
        )
        if not isinstance(data, list):
            raise ExternalServiceError("Unexpected GitHub commits payload format.")

        commits: list[GitHubCommitSummary] = []
        for entry in data[:bounded_limit]:
            if not isinstance(entry, dict) or "sha" not in entry:
                continue
            commit_obj = _as_dict(entry.get("commit"))
            author_obj = _as_dict(commit_obj.get("author"))
            raw_message = str(commit_obj.get("message") or "")
            commits.append(
                GitHubCommitSummary(
                    sha=str(entry["sha"]),
                    message=redact_secrets(raw_message)[:1000],
                    author=str(author_obj["name"]) if author_obj.get("name") else None,
                    authored_at=_parse_dt(author_obj.get("date")),
                    html_url=str(entry["html_url"]) if entry.get("html_url") else None,
                )
            )
        return commits

    async def get_commit_detail(self, repo: str, sha: str) -> GitHubCommitDetail:
        """Retrieve metadata and bounded, redacted file diffs for a single commit."""
        checked_repo = self._check_repo(repo)
        checked_sha = validate_commit_sha(sha)
        data = await self._get_json(
            f"/repos/{checked_repo}/commits/{checked_sha}",
            context=f"{checked_repo} commit {checked_sha}",
        )
        if not isinstance(data, dict) or "sha" not in data:
            raise ExternalServiceError("Unexpected GitHub commit detail payload format.")

        commit_obj = _as_dict(data.get("commit"))
        author_obj = _as_dict(commit_obj.get("author"))
        stats_obj = _as_dict(data.get("stats"))
        raw_files = _as_list(data.get("files"))

        diffs: list[GitHubFileDiff] = []
        remaining_chars = self._max_diff_chars
        truncated = len(raw_files) > MAX_FILE_DIFFS

        for item in raw_files[:MAX_FILE_DIFFS]:
            if not isinstance(item, dict) or "filename" not in item:
                continue
            raw_patch = item.get("patch")
            redacted_patch: str | None = None
            patch_truncated = False
            if isinstance(raw_patch, str):
                sanitized_patch = redact_secrets(raw_patch)
                if remaining_chars <= 0:
                    redacted_patch = None
                    patch_truncated = True
                    truncated = True
                else:
                    redacted_patch, patch_truncated = _truncate_text(
                        sanitized_patch, remaining_chars
                    )
                    remaining_chars -= len(redacted_patch)
                    if patch_truncated:
                        truncated = True

            diffs.append(
                GitHubFileDiff(
                    filename=str(item["filename"]),
                    status=str(item.get("status") or "modified"),
                    additions=max(0, int(item.get("additions") or 0)),
                    deletions=max(0, int(item.get("deletions") or 0)),
                    changes=max(0, int(item.get("changes") or 0)),
                    patch=redacted_patch,
                    patch_truncated=patch_truncated,
                )
            )

        return GitHubCommitDetail(
            sha=str(data["sha"]),
            message=redact_secrets(str(commit_obj.get("message") or ""))[:2000],
            author=str(author_obj["name"]) if author_obj.get("name") else None,
            authored_at=_parse_dt(author_obj.get("date")),
            html_url=str(data["html_url"]) if data.get("html_url") else None,
            files=diffs,
            total_additions=max(0, int(stats_obj.get("additions") or 0)),
            total_deletions=max(0, int(stats_obj.get("deletions") or 0)),
            truncated=truncated,
        )

    async def list_failed_workflow_runs(
        self,
        repo: str,
        *,
        limit: int = 10,
    ) -> list[GitHubWorkflowRun]:
        """Retrieve recent failed GitHub Actions workflow runs for a repository."""
        checked_repo = self._check_repo(repo)
        bounded_limit = max(1, min(limit, self._max_commits))
        data = await self._get_json(
            f"/repos/{checked_repo}/actions/runs",
            params={"status": "failure", "per_page": bounded_limit},
            context=f"{checked_repo} failed workflow runs",
        )
        raw_runs = data.get("workflow_runs") if isinstance(data, dict) else None
        if not isinstance(raw_runs, list):
            raise ExternalServiceError("Unexpected GitHub workflow runs payload format.")

        runs: list[GitHubWorkflowRun] = []
        for entry in raw_runs[:bounded_limit]:
            if not isinstance(entry, dict) or "id" not in entry:
                continue
            runs.append(self._parse_workflow_run(entry))
        return runs

    async def get_job_logs(
        self,
        repo: str,
        job_id: int | str,
        *,
        max_chars: int = MAX_JOB_LOG_EXCERPT_CHARS,
    ) -> str:
        """Fetch bounded, secret-redacted logs for a single GitHub Actions job.

        Handles GitHub's 302 redirect safely WITHOUT forwarding Authorization credentials
        to the signed storage host, and keeps the tail where pytest tracebacks appear.
        """
        checked_repo = self._check_repo(repo)
        checked_job_id = _validate_run_id(job_id)
        url = f"{self._base_url}/repos/{checked_repo}/actions/jobs/{checked_job_id}/logs"
        context = f"{checked_repo} job {checked_job_id} logs"

        try:
            async with httpx.AsyncClient(
                timeout=self._timeout,
                headers=self._headers(),
                transport=self._transport,
                follow_redirects=False,
            ) as client:
                response = await client.get(url)
        except httpx.TimeoutException as exc:
            raise ExternalServiceError(
                f"GitHub API timed out for {context}.",
                status_code=504,
                error_code="upstream_timeout",
            ) from exc
        except httpx.HTTPError as exc:
            raise ExternalServiceError(f"GitHub API request failed for {context}.") from exc

        if response.status_code in {301, 302, 303, 307, 308}:
            location = response.headers.get("Location", "").strip()
            if not location.startswith("https://"):
                raise ExternalServiceError(
                    f"GitHub returned an unsafe redirect location for {context}."
                )
            try:
                async with httpx.AsyncClient(
                    timeout=self._timeout,
                    transport=self._transport,
                    follow_redirects=False,
                ) as storage_client:
                    response = await storage_client.get(location)
            except httpx.HTTPError as exc:
                raise ExternalServiceError(
                    f"Failed to download redirected log artifact for {context}."
                ) from exc

        if response.status_code >= 400:
            self._handle_error_response(response, context=context)

        raw_bytes = response.content
        if len(raw_bytes) > MAX_JOB_LOG_DOWNLOAD_BYTES:
            # Keep both head (install/setup failures) and tail (late test failures) bounded.
            head_cap = MAX_JOB_LOG_DOWNLOAD_BYTES // 4
            tail_cap = MAX_JOB_LOG_DOWNLOAD_BYTES - head_cap
            raw_bytes = raw_bytes[:head_cap] + b"\n...[log truncated]...\n" + raw_bytes[-tail_cap:]
        decoded = raw_bytes.decode("utf-8", errors="replace")
        redacted = redact_secrets(decoded)
        return _extract_failure_log_excerpt(redacted, max_chars=max_chars)

    async def get_workflow_run_detail(
        self,
        repo: str,
        run_id: int | str,
        *,
        include_logs: bool = True,
    ) -> GitHubWorkflowDetail:
        """Retrieve a workflow run, jobs, failed steps, and bounded failed job log excerpts."""
        checked_repo = self._check_repo(repo)
        checked_run_id = _validate_run_id(run_id)

        run_data = await self._get_json(
            f"/repos/{checked_repo}/actions/runs/{checked_run_id}",
            context=f"{checked_repo} workflow run {checked_run_id}",
        )
        if not isinstance(run_data, dict) or "id" not in run_data:
            raise ExternalServiceError("Unexpected GitHub workflow run payload format.")

        jobs_data = await self._get_json(
            f"/repos/{checked_repo}/actions/runs/{checked_run_id}/jobs",
            params={"per_page": 50},
            context=f"{checked_repo} workflow run {checked_run_id} jobs",
        )
        raw_jobs = jobs_data.get("jobs") if isinstance(jobs_data, dict) else None
        jobs: list[GitHubWorkflowJob] = []
        if isinstance(raw_jobs, list):
            for entry in raw_jobs:
                if not isinstance(entry, dict) or "id" not in entry:
                    continue
                job_id = int(entry["id"])
                conclusion = str(entry["conclusion"]) if entry.get("conclusion") else None
                raw_steps = _as_list(entry.get("steps"))
                failed_steps = [
                    str(step.get("name") or "unnamed-step")
                    for step in raw_steps
                    if isinstance(step, dict) and step.get("conclusion") == "failure"
                ]
                failed_log_excerpt: str | None = None
                log_warning: str | None = None
                if include_logs and conclusion == "failure":
                    try:
                        failed_log_excerpt = await self.get_job_logs(checked_repo, job_id)
                    except IncidentIQError as exc:
                        log_warning = exc.message

                jobs.append(
                    GitHubWorkflowJob(
                        job_id=job_id,
                        name=str(entry.get("name") or "unnamed-job"),
                        status=str(entry["status"]) if entry.get("status") else None,
                        conclusion=conclusion,
                        failed_steps=failed_steps,
                        failed_log_excerpt=failed_log_excerpt,
                        log_warning=log_warning,
                        started_at=_parse_dt(entry.get("started_at")),
                        completed_at=_parse_dt(entry.get("completed_at")),
                    )
                )

        return GitHubWorkflowDetail(run=self._parse_workflow_run(run_data), jobs=jobs)

    async def get_file_content(
        self,
        repo: str,
        path: str,
        *,
        ref: str | None = None,
    ) -> GitHubFileContent:
        """Read a single repository file (base64-decoded, bounded, and secret-redacted)."""
        checked_repo = self._check_repo(repo)
        checked_path = _validate_repo_path(path)
        params: dict[str, str | int] = {}
        if ref is not None and ref.strip():
            params["ref"] = ref.strip()

        data = await self._get_json(
            f"/repos/{checked_repo}/contents/{checked_path}",
            params=params or None,
            context=f"{checked_repo} file {checked_path}",
        )
        if not isinstance(data, dict) or data.get("type") != "file":
            raise ExternalServiceError(f"GitHub path '{checked_path}' is not a regular file.")

        encoded = data.get("content")
        encoding = data.get("encoding")
        if not isinstance(encoded, str) or encoding != "base64":
            raise ExternalServiceError(
                f"GitHub file '{checked_path}' did not return base64 content."
            )

        try:
            decoded_bytes = base64.b64decode(encoded)
            decoded_text = decoded_bytes.decode("utf-8", errors="replace")
        except ValueError as exc:
            raise ExternalServiceError(f"Failed to decode GitHub file '{checked_path}'.") from exc

        redacted = redact_secrets(decoded_text)
        bounded, truncated = _truncate_text(redacted, MAX_FILE_CONTENT_CHARS)
        return GitHubFileContent(
            path=checked_path,
            ref=ref.strip() if ref else None,
            size=max(0, int(data.get("size") or len(decoded_bytes))),
            content=bounded,
            truncated=truncated,
        )

    async def investigate_incident_repo(
        self,
        repo: str,
        *,
        commit_sha: str | None = None,
        run_id: int | str | None = None,
        file_path: str | None = None,
        commit_limit: int = 5,
    ) -> GitHubInvestigationSnapshot:
        """Gather a best-effort read-only evidence snapshot for a repository incident."""
        checked_repo = self._check_repo(repo)
        snapshot = GitHubInvestigationSnapshot(repo=checked_repo)

        try:
            snapshot.recent_commits = await self.list_recent_commits(
                checked_repo,
                path=file_path,
                limit=commit_limit,
            )
        except IncidentIQError as exc:
            snapshot.warnings.append(f"Could not list recent commits: {exc.message}")

        try:
            snapshot.failed_runs = await self.list_failed_workflow_runs(
                checked_repo,
                limit=commit_limit,
            )
        except IncidentIQError as exc:
            snapshot.warnings.append(f"Could not list failed workflow runs: {exc.message}")

        if commit_sha:
            try:
                snapshot.commit_detail = await self.get_commit_detail(checked_repo, commit_sha)
            except IncidentIQError as exc:
                snapshot.warnings.append(f"Could not retrieve commit '{commit_sha}': {exc.message}")

        if run_id is not None:
            try:
                snapshot.workflow_detail = await self.get_workflow_run_detail(checked_repo, run_id)
            except IncidentIQError as exc:
                snapshot.warnings.append(
                    f"Could not retrieve workflow run '{run_id}': {exc.message}"
                )

        if file_path:
            try:
                snapshot.file_content = await self.get_file_content(
                    checked_repo,
                    file_path,
                    ref=commit_sha,
                )
            except IncidentIQError as exc:
                snapshot.warnings.append(f"Could not read file '{file_path}': {exc.message}")

        return snapshot

    @staticmethod
    def _parse_workflow_run(entry: dict[str, Any]) -> GitHubWorkflowRun:
        return GitHubWorkflowRun(
            run_id=int(entry["id"]),
            name=str(entry["name"]) if entry.get("name") else None,
            status=str(entry["status"]) if entry.get("status") else None,
            conclusion=str(entry["conclusion"]) if entry.get("conclusion") else None,
            head_sha=str(entry["head_sha"]) if entry.get("head_sha") else None,
            head_branch=str(entry["head_branch"]) if entry.get("head_branch") else None,
            event=str(entry["event"]) if entry.get("event") else None,
            html_url=str(entry["html_url"]) if entry.get("html_url") else None,
            created_at=_parse_dt(entry.get("created_at")),
            updated_at=_parse_dt(entry.get("updated_at")),
        )
