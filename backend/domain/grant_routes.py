"""Administer grants that allow one board's sparse trials to borrow neighbor readings."""

from fastapi import APIRouter, Depends

from core.access import allow
from core.db import transaction
from domain import access_grants
from domain.contracts import GrantInput

router = APIRouter(tags=["邻栏借阅授权"])


@router.post("/board-access-grants", status_code=201)
def grant(body: GrantInput, actor=Depends(allow("admin"))):
    with transaction() as conn:
        return access_grants.register_grant(conn, body, actor["username"])


@router.get("/street-boards/{code}/access-grants")
def grants(code: str, _actor=Depends(allow())):
    with transaction() as conn:
        conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        return {"grants": access_grants.list_grants(conn, code)}


@router.post("/board-access-grants/{grant_id}/revoke", status_code=200)
def revoke(grant_id: int, actor=Depends(allow("admin"))):
    with transaction() as conn:
        return access_grants.revoke_grant(conn, grant_id, actor["username"])
