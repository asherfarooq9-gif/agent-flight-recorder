import hmac

from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

bearer = HTTPBearer(auto_error=False, description="AFR_INGEST_KEY or AFR_READ_KEY")


def is_key(credentials: HTTPAuthorizationCredentials | None, expected: str) -> bool:
    """Compare in constant time, so response timing does not reveal the key."""
    given = credentials.credentials if credentials else ""
    return hmac.compare_digest(given.encode(), expected.encode())
