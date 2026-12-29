"""Automation rule management endpoints (mutations require approval auth when enabled)."""

from __future__ import annotations

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Response, status

from incidentiq.api.dependencies import get_rule_repo, require_approval_auth
from incidentiq.core.exceptions import NotFoundError
from incidentiq.db.repositories import AutomationRuleRepository
from incidentiq.schemas.automation import (
    AutomationRuleCreate,
    AutomationRuleRecord,
    AutomationRuleUpdate,
)

router = APIRouter(prefix="/automation-rules", tags=["automation"])


@router.get("", response_model=list[AutomationRuleRecord])
async def list_rules(
    rule_repo: Annotated[AutomationRuleRepository, Depends(get_rule_repo)],
) -> list[AutomationRuleRecord]:
    """List all configured event automation rules."""
    return rule_repo.list_all()


@router.post(
    "",
    response_model=AutomationRuleRecord,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require_approval_auth)],
)
async def create_rule(
    payload: AutomationRuleCreate,
    rule_repo: Annotated[AutomationRuleRepository, Depends(get_rule_repo)],
) -> AutomationRuleRecord:
    """Create a new event automation rule."""
    return rule_repo.create(payload)


@router.patch(
    "/{rule_id}",
    response_model=AutomationRuleRecord,
    dependencies=[Depends(require_approval_auth)],
)
async def update_rule(
    rule_id: UUID,
    payload: AutomationRuleUpdate,
    rule_repo: Annotated[AutomationRuleRepository, Depends(get_rule_repo)],
) -> AutomationRuleRecord:
    """Enable, disable, or update an automation rule."""
    updated = rule_repo.update(rule_id, payload)
    if updated is None:
        raise NotFoundError(f"Automation rule '{rule_id}' was not found.")
    return updated


@router.delete(
    "/{rule_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require_approval_auth)],
)
async def delete_rule(
    rule_id: UUID,
    rule_repo: Annotated[AutomationRuleRepository, Depends(get_rule_repo)],
) -> Response:
    """Delete an automation rule."""
    if not rule_repo.delete(rule_id):
        raise NotFoundError(f"Automation rule '{rule_id}' was not found.")
    return Response(status_code=status.HTTP_204_NO_CONTENT)
