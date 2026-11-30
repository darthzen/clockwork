from fastapi import Request

from clockwork import auth, runtime
from clockwork.auth import Principal
from clockwork.errors import ApiError


def get_principal(request: Request) -> Principal:
    header = request.headers.get("authorization", "")
    if header:
        return auth.principal_from_header(runtime.get_store(), header)
    cookie = request.cookies.get("cwk_session")
    if cookie:
        return auth.principal_from_token(runtime.get_store(), cookie)
    raise ApiError("unauthenticated", "A valid token is required.")
