from fastapi import APIRouter

from clockwork import runtime
from clockwork.errors import ApiError

router = APIRouter()


@router.get("/healthz")
def healthz() -> dict:
    return {"status": "ok"}


@router.get("/readyz")
def readyz() -> dict:
    store = runtime.get_store()
    if store is None:
        raise ApiError("not_ready", "Not ready.")
    if not store.ping():
        raise ApiError("not_ready", "Not ready.")
    return {"status": "ready"}
