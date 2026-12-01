import os
import hmac
import logging
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
import firebase_admin
from firebase_admin import auth, credentials
from config import config

from typing import Optional

# Setup Logging
logger = logging.getLogger("Auth")

# Security Scheme
security = HTTPBearer(auto_error=False)

# Initialize Firebase Admin
_firebase_ready = False
try:
    cred_path = config.FIREBASE_CREDENTIALS
    if cred_path and os.path.exists(cred_path):
        cred = credentials.Certificate(cred_path)
        firebase_admin.initialize_app(cred)
        _firebase_ready = True
        logger.info(f"Firebase Admin Initialized with Credentials File: {cred_path}")
    elif cred_path and cred_path.startswith('{'):
        import json
        cred_dict = json.loads(cred_path)
        cred = credentials.Certificate(cred_dict)
        firebase_admin.initialize_app(cred)
        _firebase_ready = True
        logger.info("Firebase Admin Initialized with JSON String")
    else:
        try:
            firebase_admin.get_app()
            _firebase_ready = True
        except ValueError:
            if config.ENV == "LIVE":
                logger.warning("⚠️ Firebase Credentials not configured in LIVE mode. Remote unauthenticated requests will be REJECTED (401).")
            else:
                logger.info("Firebase Admin NOT initialized (Development/Mock Mode)")
except Exception as e:
    logger.error(f"Firebase Admin Init Error: {e}")

from user_context import set_user_context

def _is_direct_loopback(request: Request) -> bool:
    """
    Returns True ONLY for direct local requests (127.0.0.1 / ::1) with no proxy forwarding headers.
    Prevents tunneled/remote callers (Cloudflare/Nginx/public internet) from impersonating localhost.
    """
    if request is None:
        return False
    for hdr in ("x-forwarded-for", "cf-connecting-ip", "x-real-ip", "forwarded"):
        if request.headers.get(hdr):
            return False
    client_host = request.client.host if request.client else ""
    return client_host in ("127.0.0.1", "::1", "localhost")

async def get_current_user(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(security)
):
    """
    Fail-closed authentication for LIVE mode:
    1. Accepts valid Firebase ID token (when Firebase Admin is configured).
    2. Accepts TRADEVERSE_API_SECRET Bearer token (if env var is configured).
    3. Permits direct non-proxied loopback requests (local desktop UI / localhost CLI)
       when TRADEVERSE_ALLOW_LOCAL_OPERATOR is enabled (default true).
    4. Rejects all other remote/unauthenticated requests in LIVE mode with HTTP 401.
    """
    api_secret = os.getenv("TRADEVERSE_API_SECRET", "").strip()
    token = credentials.credentials.strip() if (credentials and credentials.credentials) else ""

    # 1. Static Operator API Secret check (timing-safe)
    if api_secret and token and hmac.compare_digest(token, api_secret):
        user_data = {
            "uid": "operator-api-key",
            "email": config.OWNER_EMAIL,
            "name": "API Key Operator",
            "is_owner": True,
        }
        set_user_context(user_data["uid"])
        return user_data

    # 2. Firebase ID Token verification
    if token and token != "mock-token-123" and _firebase_ready:
        try:
            decoded_token = auth.verify_id_token(token)
            set_user_context(decoded_token.get("uid", "firebase-user"))
            return decoded_token
        except Exception as e:
            logger.warning(f"Rejected invalid Firebase bearer token: {e}")
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Invalid or expired authentication token."
            )

    # 3. Direct loopback local desktop operator (strictly non-proxied localhost)
    allow_local = os.getenv("TRADEVERSE_ALLOW_LOCAL_OPERATOR", "true").lower() in ("true", "1", "yes")
    if allow_local and _is_direct_loopback(request):
        user_data = {
            "uid": "operator-001",
            "email": config.OWNER_EMAIL or "Hari@tradeverse.ai",
            "name": "Local Operator",
            "is_local_operator": True,
        }
        set_user_context(user_data["uid"])
        return user_data

    # 4. In MOCK mode only, permit local dev fallback
    if str(getattr(config, "ENV", "LIVE")).upper() == "MOCK":
        user_data = {"uid": "mock-dev", "email": config.OWNER_EMAIL or "Hari@tradeverse.ai", "name": "Mock Dev"}
        set_user_context(user_data["uid"])
        return user_data

    # 5. Fail closed for remote/external requests in LIVE mode
    logger.warning(
        f"🚫 Blocked unauthenticated LIVE request from {request.client.host if request.client else 'unknown'} "
        f"to {request.url.path}"
    )
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required for LIVE Tradeverse API."
    )

async def verify_owner(user: dict = Depends(get_current_user)):
    """
    Strictly verifies that the authenticated caller is the configured OWNER_EMAIL or local loopback operator.
    """
    owner_email = (config.OWNER_EMAIL or "").strip().lower()
    caller_email = (user.get("email") or "").strip().lower()
    if user.get("is_owner") or user.get("is_local_operator") or (owner_email and caller_email == owner_email):
        return user
    raise HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="Owner privileges required for this operation."
    )
