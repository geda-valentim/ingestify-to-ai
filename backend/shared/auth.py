from datetime import datetime, timedelta
from typing import Optional, Tuple
from jose import JWTError, jwt
import bcrypt
from fastapi import Depends, HTTPException, Header, Request
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials, APIKeyHeader
from shared.i18n import api_error
from sqlalchemy.orm import Session
import secrets
import hashlib

from shared import api_key_scope
from shared.config import get_settings
from shared.database import get_db
from shared.models import User, APIKey

settings = get_settings()

# Security schemes for Swagger UI
bearer_scheme = HTTPBearer(auto_error=False)
api_key_scheme = APIKeyHeader(name="X-API-Key", auto_error=False)


# ============================================
# Password Hashing
# ============================================

def hash_password(password: str) -> str:
    """Hash a password using bcrypt"""
    salt = bcrypt.gensalt()
    hashed = bcrypt.hashpw(password.encode('utf-8'), salt)
    return hashed.decode('utf-8')


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against its hash"""
    return bcrypt.checkpw(plain_password.encode('utf-8'), hashed_password.encode('utf-8'))


# ============================================
# JWT Token Functions
# ============================================

JWT_SECRET_MIN_LENGTH = 32

# Placeholders that shipped as defaults in earlier versions; tokens signed
# with them can be forged by anyone who has read the source code.
_KNOWN_INSECURE_JWT_SECRETS = {
    "your-secret-key-change-in-production-min-32-chars",
}


def validate_jwt_secret(secret: str) -> None:
    """Raise RuntimeError if the JWT secret is missing, a known placeholder or too short."""
    if not secret:
        raise RuntimeError(
            "JWT_SECRET_KEY is not set. Generate one with `openssl rand -hex 32`."
        )
    if secret in _KNOWN_INSECURE_JWT_SECRETS:
        raise RuntimeError(
            "JWT_SECRET_KEY is set to a publicly known placeholder. "
            "Generate a new one with `openssl rand -hex 32`."
        )
    if len(secret) < JWT_SECRET_MIN_LENGTH:
        raise RuntimeError(
            f"JWT_SECRET_KEY must be at least {JWT_SECRET_MIN_LENGTH} characters long."
        )


def _get_jwt_secret() -> str:
    validate_jwt_secret(settings.jwt_secret_key)
    return settings.jwt_secret_key


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    """
    Create JWT access token

    Args:
        data: Dict with user data (usually {"sub": user.id})
        expires_delta: Optional expiration time delta

    Returns:
        JWT token string
    """
    to_encode = data.copy()

    if expires_delta:
        expire = datetime.utcnow() + expires_delta
    else:
        expire = datetime.utcnow() + timedelta(minutes=settings.jwt_expiration_minutes)

    to_encode.update({"exp": expire})
    encoded_jwt = jwt.encode(to_encode, _get_jwt_secret(), algorithm=settings.jwt_algorithm)

    return encoded_jwt


def verify_token(token: str) -> Optional[str]:
    """
    Verify JWT token and extract user_id

    Args:
        token: JWT token string

    Returns:
        user_id if valid, None otherwise
    """
    try:
        payload = jwt.decode(token, _get_jwt_secret(), algorithms=[settings.jwt_algorithm])
        user_id: str = payload.get("sub")
        if user_id is None:
            return None
        return user_id
    except JWTError:
        return None


# ============================================
# API Key Functions
# ============================================

def generate_api_key() -> str:
    """
    Generate a new API key

    Returns:
        API key string in format: doc2md_sk_<random>
    """
    random_part = secrets.token_urlsafe(32)
    return f"doc2md_sk_{random_part}"


def hash_api_key(api_key: str) -> str:
    """
    Hash an API key using SHA-256

    Args:
        api_key: Plain API key string

    Returns:
        Hashed API key
    """
    return hashlib.sha256(api_key.encode()).hexdigest()


def verify_api_key(plain_key: str, hashed_key: str) -> bool:
    """
    Verify an API key against its hash

    Args:
        plain_key: Plain API key
        hashed_key: Hashed API key from database

    Returns:
        True if matches, False otherwise
    """
    return hash_api_key(plain_key) == hashed_key


# ============================================
# User Authentication
# ============================================

def authenticate_user(db: Session, username: str, password: str) -> Optional[User]:
    """
    Authenticate user with username and password

    Args:
        db: Database session
        username: Username or email
        password: Plain password

    Returns:
        User object if authenticated, None otherwise
    """
    # Try to find by username first
    user = db.query(User).filter(User.username == username).first()

    # If not found, try email
    if not user:
        user = db.query(User).filter(User.email == username).first()

    if not user:
        return None

    if not verify_password(password, user.hashed_password):
        return None

    return user


def authenticate_api_key(db: Session, api_key: str) -> Optional[Tuple[APIKey, Optional[str]]]:
    """
    The active, unexpired APIKey row for a plain key and its scope (None = no scope),
    touching last_used_at. None when the key is not valid.

    The scope comes with the row on purpose: whoever authenticates a key must carry its
    scope along (`request.state.api_key_scope`), or a scoped key would act as its owner.
    """
    key_hash = hash_api_key(api_key)

    # Both stored forms (shared/api_key_scope.py). A scoped row wins over a plain one,
    # even when it is inactive: that secret was never meant to be a full key.
    api_key_obj = db.query(APIKey).filter(
        APIKey.key_hash.in_([key_hash, api_key_scope.scoped_hash(key_hash)])
    ).order_by(APIKey.key_hash.desc(), APIKey.is_active.desc()).first()

    if not api_key_obj or not api_key_obj.is_active:
        return None

    # Check if key has expired
    if api_key_obj.expires_at and api_key_obj.expires_at < datetime.utcnow():
        return None

    usable, scope = api_key_scope.stored_scope(db, api_key_obj)
    if not usable:
        return None

    # Update last_used_at
    api_key_obj.last_used_at = datetime.utcnow()
    db.commit()

    return api_key_obj, scope


# ============================================
# FastAPI Dependencies
# ============================================

def get_current_user(
    request: Request,
    bearer_token: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    api_key: Optional[str] = Depends(api_key_scheme),
    db: Session = Depends(get_db)
) -> User:
    """
    Get current authenticated user from JWT token or API key

    This dependency tries authentication in this order:
    1. Authorization header with Bearer token (JWT)
    2. X-API-Key header with API key

    `request.state.api_key` is the APIKey row on the API-key path and None on
    the JWT path. A request with both headers is a JWT request: the key's
    bound project (spec 0004) is NOT applied to it.
    `request.state.api_key_scope` is that key's scope, None when it has none (spec 0028).

    Args:
        bearer_token: Bearer token from Authorization header
        api_key: API key from X-API-Key header
        db: Database session

    Returns:
        User object

    Raises:
        HTTPException 401: If authentication fails
    """
    credentials_exception = api_error(401, "NOT_AUTHENTICATED", headers={"WWW-Authenticate": "Bearer"})

    request.state.api_key = None
    request.state.api_key_scope = None

    # Try JWT first
    if bearer_token:
        token = bearer_token.credentials
        user_id = verify_token(token)

        if user_id is None:
            raise credentials_exception

        user = db.query(User).filter(User.id == user_id).first()

        if user is None:
            raise credentials_exception

        return user

    # Try API Key
    if api_key:
        authenticated = authenticate_api_key(db, api_key)
        user = authenticated[0].user if authenticated else None

        if user is None:
            raise credentials_exception

        request.state.api_key, request.state.api_key_scope = authenticated
        return user

    # No auth provided
    raise credentials_exception


async def get_current_active_user(
    current_user: User = Depends(get_current_user)
) -> User:
    """
    Get current active user (checks is_active flag)

    Args:
        current_user: User from get_current_user dependency

    Returns:
        User object

    Raises:
        HTTPException 400: If user is inactive
    """
    if not current_user.is_active:
        raise api_error(400, "USER_INACTIVE")

    return current_user


def get_optional_user(
    request: Request,
    bearer_token: Optional[HTTPAuthorizationCredentials] = Depends(bearer_scheme),
    api_key: Optional[str] = Depends(api_key_scheme),
    db: Session = Depends(get_db)
) -> Optional[User]:
    """
    Get current user if authenticated, None otherwise.
    Useful for endpoints that can work with or without authentication.

    Args:
        bearer_token: Bearer token from Authorization header
        api_key: API key from X-API-Key header
        db: Database session

    Returns:
        User object or None
    """
    try:
        return get_current_user(request, bearer_token, api_key, db)
    except HTTPException:
        return None
