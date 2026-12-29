"""Typed, validated schemas for read-only GitHub investigation results."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class GitHubCommitSummary(BaseModel):
    """Summary metadata for a repository commit."""

    model_config = ConfigDict(extra="forbid")

    sha: str
    message: str
    author: str | None = None
    authored_at: datetime | None = None
    html_url: str | None = None


class GitHubFileDiff(BaseModel):
    """Bounded, redacted file diff returned from commit details."""

    model_config = ConfigDict(extra="forbid")

    filename: str
    status: str
    additions: int = Field(ge=0)
    deletions: int = Field(ge=0)
    changes: int = Field(ge=0)
    patch: str | None = None
    patch_truncated: bool = False


class GitHubCommitDetail(BaseModel):
    """Commit metadata paired with bounded file diffs."""

    model_config = ConfigDict(extra="forbid")

    sha: str
    message: str
    author: str | None = None
    authored_at: datetime | None = None
    html_url: str | None = None
    files: list[GitHubFileDiff] = Field(default_factory=list)
    total_additions: int = Field(default=0, ge=0)
    total_deletions: int = Field(default=0, ge=0)
    truncated: bool = False


class GitHubWorkflowRun(BaseModel):
    """Metadata for a GitHub Actions workflow run."""

    model_config = ConfigDict(extra="forbid")

    run_id: int
    name: str | None = None
    status: str | None = None
    conclusion: str | None = None
    head_sha: str | None = None
    head_branch: str | None = None
    event: str | None = None
    html_url: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class GitHubWorkflowJob(BaseModel):
    """Metadata for a single job within a GitHub Actions workflow run."""

    model_config = ConfigDict(extra="forbid")

    job_id: int
    name: str
    status: str | None = None
    conclusion: str | None = None
    failed_steps: list[str] = Field(default_factory=list)
    failed_log_excerpt: str | None = None
    log_warning: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None


class GitHubWorkflowDetail(BaseModel):
    """Workflow run details paired with job and failed-step summaries."""

    model_config = ConfigDict(extra="forbid")

    run: GitHubWorkflowRun
    jobs: list[GitHubWorkflowJob] = Field(default_factory=list)


class GitHubFileContent(BaseModel):
    """Redacted, size-bounded contents of a repository file."""

    model_config = ConfigDict(extra="forbid")

    path: str
    ref: str | None = None
    size: int = Field(ge=0)
    content: str
    truncated: bool = False


class GitHubInvestigationSnapshot(BaseModel):
    """Combined read-only evidence snapshot gathered for an incident repository."""

    model_config = ConfigDict(extra="forbid")

    repo: str
    recent_commits: list[GitHubCommitSummary] = Field(default_factory=list)
    commit_detail: GitHubCommitDetail | None = None
    failed_runs: list[GitHubWorkflowRun] = Field(default_factory=list)
    workflow_detail: GitHubWorkflowDetail | None = None
    file_content: GitHubFileContent | None = None
    warnings: list[str] = Field(default_factory=list)
