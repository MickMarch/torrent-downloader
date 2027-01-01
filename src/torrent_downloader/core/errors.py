"""Application error codes and base exception for structured error responses."""

from enum import Enum

from fastapi import status as fastapi_status
from medialab_contracts import CommonErrorCode, MissReason


class ErrorCode(str, Enum):
    """Service error codes: the shared CommonErrorCode set plus service-specific
    codes. Shared values are sourced from CommonErrorCode so a rename there
    surfaces in the superset test."""

    UNAUTHORIZED = CommonErrorCode.UNAUTHORIZED.value
    RATE_LIMITED = CommonErrorCode.RATE_LIMITED.value
    INVALID_INPUT = CommonErrorCode.INVALID_INPUT.value
    INTERNAL_ERROR = CommonErrorCode.INTERNAL_ERROR.value
    PATH_NOT_FOUND = CommonErrorCode.PATH_NOT_FOUND.value
    PERMISSION_DENIED = CommonErrorCode.PERMISSION_DENIED.value
    QB_UNAVAILABLE = "QB_UNAVAILABLE"
    VPN_NOT_BOUND = "VPN_NOT_BOUND"
    TRANSFER_NOT_FOUND = "TRANSFER_NOT_FOUND"
    TMDB_UNAVAILABLE = "TMDB_UNAVAILABLE"
    TMDB_NOT_FOUND = "TMDB_NOT_FOUND"
    NO_CANDIDATE = "NO_CANDIDATE"
    # The source page a download points at could not be fetched (DNS, timeout,
    # non-200). The request was valid and a retry may succeed.
    SOURCE_UNREACHABLE = "SOURCE_UNREACHABLE"


class AppException(Exception):
    def __init__(self, status_code: int, code: ErrorCode, detail: str) -> None:
        self.status_code = status_code
        self.code = code
        self.detail = detail


class NoCandidateError(AppException):
    """A search that took no copy, and why."""

    def __init__(self, reason: MissReason) -> None:
        super().__init__(
            status_code=fastapi_status.HTTP_404_NOT_FOUND,
            code=ErrorCode.NO_CANDIDATE,
            detail="No release satisfies the pick rule for this scope.",
        )
        self.reason = reason
