import hmac
import os
from typing import List, Optional

from fastapi import Header, HTTPException, status

DEFAULT_CORS_ORIGINS = [
    "http://localhost:3000",
    "http://localhost:8000",
    "http://127.0.0.1:3000",
    "http://127.0.0.1:8000",
]


def get_cors_origins() -> List[str]:
    raw = os.getenv("CORS_ALLOW_ORIGINS", "").strip()
    if not raw:
        return DEFAULT_CORS_ORIGINS
    return [origin.strip() for origin in raw.split(",") if origin.strip()]


def is_auth_enforced() -> bool:
    return bool(os.getenv("SOVEREIGN_API_KEY", "").strip())


def verify_api_key(x_api_key: Optional[str] = Header(default=None, alias="X-API-Key")) -> None:
    """
    Server-side API key guard for operator and intake endpoints.
    When SOVEREIGN_API_KEY is set, every protected request must include a matching X-API-Key header.
    """
    configured_key = os.getenv("SOVEREIGN_API_KEY", "").strip()
    if not configured_key:
        return

    if not x_api_key or not hmac.compare_digest(x_api_key, configured_key):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing X-API-Key header.",
        )
