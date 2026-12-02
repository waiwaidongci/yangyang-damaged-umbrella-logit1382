from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header

from src.cache import write_allowed
from src.enums import Role
from src.errors import Problem
from src.schemas.shifts import MeasurementsInput, OrderIdsInput, ShiftInput
from src.security import current_user, require
from src.services import shifts


router = APIRouter(tags=["Shift dispatch"])

OptionalKey = Annotated[str | None, Header(alias="Idempotency-Key", min_length=1, max_length=96)]
RequiredKey = Annotated[str, Header(alias="Idempotency-Key", min_length=1, max_length=96)]


def quota(user, bucket, limit):
    if not write_allowed(f"{bucket}:{user['id']}", limit):
        raise Problem(429, "shift_limited", "Shift write quota reached.")


@router.post("/runs/{run_id}/shifts", status_code=201)
def open_shift(run_id: UUID, data: ShiftInput, key: OptionalKey = None, user=Depends(require(Role.ANALYST))):
    quota(user, "shift-open", 12)
    return shifts.open_shift(run_id, data, user["id"], key)


@router.get("/shifts/{shift_id}")
def shift_detail(shift_id: UUID, _user=Depends(current_user)):
    return shifts.detail(shift_id)


@router.post("/shifts/{shift_id}/dispatches")
def dispatch(shift_id: UUID, key: RequiredKey, user=Depends(require(Role.ANALYST))):
    quota(user, "shift-write", 30)
    return shifts.dispatch(shift_id, user["id"], key)


@router.post("/shifts/{shift_id}/returns")
def confirm_returns(shift_id: UUID, data: OrderIdsInput, key: RequiredKey, user=Depends(require(Role.ANALYST))):
    quota(user, "shift-write", 30)
    return shifts.confirm_returns(shift_id, data, user["id"], key)


@router.post("/shifts/{shift_id}/dismantles")
def confirm_dismantles(shift_id: UUID, data: OrderIdsInput, user=Depends(require(Role.ANALYST))):
    quota(user, "shift-write", 30)
    return shifts.confirm_dismantles(shift_id, data, user["id"])


@router.post("/shifts/{shift_id}/measurements")
def apply_measurements(shift_id: UUID, data: MeasurementsInput, user=Depends(require(Role.ANALYST))):
    quota(user, "shift-write", 30)
    return shifts.apply_measurements(shift_id, data, user["id"])
