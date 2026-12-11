from fastapi.responses import JSONResponse

STATUS = {
    "invalid_json": 400,
    "unauthenticated": 401, "invalid_credentials": 401,
    "forbidden": 403, "self_verification": 403, "tier_too_low": 403, "not_assignee": 403,
    "not_found": 404,
    "key_taken": 409, "email_taken": 409, "name_taken": 409, "ticket_not_open": 409,
    "project_not_active": 409, "agent_inactive": 409, "dependencies_unmet": 409,
    "dependency_cycle": 409, "run_not_running": 409, "not_in_review": 409,
    "check_not_defined": 409, "check_exists": 409, "verdict_exists": 409, "handoff_exists": 409,
    "invalid_transition": 409, "last_owner": 409,
    "validation_failed": 422,
    "internal": 500,
    "not_ready": 503,
}


class ApiError(Exception):
    def __init__(self, code: str, message: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = details


def error_response(code: str, message: str, details: dict | None = None) -> JSONResponse:
    return JSONResponse({"error": {"code": code, "message": message, "details": details}},
                        status_code=STATUS[code])
