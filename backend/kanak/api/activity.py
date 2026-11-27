from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import activity
from ..db import get_session
from ..models import Activity

router = APIRouter(tags=["activity"])


@router.get("/activity")
def list_activity(limit: int = 50, offset: int = 0, s: Session = Depends(get_session)):
    total = s.scalar(select(func.count()).select_from(Activity))
    rows = s.scalars(select(Activity).order_by(Activity.id.desc()).limit(min(limit, 200)).offset(offset))
    return {"total": total, "items": [activity.out(a) for a in rows]}


@router.post("/activity/{aid}/undo")
def undo(aid: int, s: Session = Depends(get_session)):
    act = s.get(Activity, aid)
    if not act:
        raise HTTPException(404, "Not found")
    try:
        activity.undo(s, act)
    except activity.UndoError as e:
        raise HTTPException(409, str(e)) from None
    return activity.out(act)
