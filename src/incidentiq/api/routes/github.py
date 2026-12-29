"""Read-only GitHub investigation endpoints."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status

from incidentiq.api.dependencies import get_github_client
from incidentiq.integrations.github.client import GitHubClient
from incidentiq.integrations.github.schemas import (
    GitHubCommitDetail,
    GitHubCommitSummary,
    GitHubWorkflowDetail,
    GitHubWorkflowRun,
)

router = APIRouter(prefix="/github", tags=["github"])


@router.get("/commits", response_model=list[GitHubCommitSummary])
async def list_commits(
    client: Annotated[GitHubClient, Depends(get_github_client)],
    repo: Annotated[str, Query(description="Repository in owner/repo format")],
    path: Annotated[str | None, Query(description="Optional repository-relative file path")] = None,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> list[GitHubCommitSummary]:
    """List recent commits for a repository."""
    try:
        return await client.list_recent_commits(repo, path=path, limit=limit)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.get("/commits/{sha}", response_model=GitHubCommitDetail)
async def get_commit(
    sha: str,
    client: Annotated[GitHubClient, Depends(get_github_client)],
    repo: Annotated[str, Query(description="Repository in owner/repo format")],
) -> GitHubCommitDetail:
    """Retrieve metadata and bounded diffs for a specific commit."""
    try:
        return await client.get_commit_detail(repo, sha)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.get("/workflows/failed", response_model=list[GitHubWorkflowRun])
async def list_failed_workflows(
    client: Annotated[GitHubClient, Depends(get_github_client)],
    repo: Annotated[str, Query(description="Repository in owner/repo format")],
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> list[GitHubWorkflowRun]:
    """List recent failed GitHub Actions workflow runs for a repository."""
    try:
        return await client.list_failed_workflow_runs(repo, limit=limit)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc


@router.get("/workflows/{run_id}", response_model=GitHubWorkflowDetail)
async def get_workflow_detail(
    run_id: int,
    client: Annotated[GitHubClient, Depends(get_github_client)],
    repo: Annotated[str, Query(description="Repository in owner/repo format")],
) -> GitHubWorkflowDetail:
    """Retrieve details and failed steps for a specific GitHub Actions workflow run."""
    try:
        return await client.get_workflow_run_detail(repo, run_id)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(exc),
        ) from exc
