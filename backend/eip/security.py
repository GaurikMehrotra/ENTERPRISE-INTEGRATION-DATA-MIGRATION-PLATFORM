"""Password hashing (scrypt), JWT access tokens and refresh-token helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from functools import lru_cache

import jwt

from integration_core.security import FernetEncryptionProvider, derive_fernet_key

from .config import get_settings

_SCRYPT_N, _SCRYPT_R, _SCRYPT_P = 2**14, 8, 1
MIN_PASSWORD_LENGTH = 10


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(password.encode(), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P, dklen=32)
    return "scrypt${}${}${}${}${}".format(_SCRYPT_N, _SCRYPT_R, _SCRYPT_P, base64.b64encode(salt).decode(),
                                          base64.b64encode(dk).decode())


def verify_password(password: str, stored: str) -> bool:
    try:
        algo, n, r, p, salt_b64, dk_b64 = stored.split("$")
        if algo != "scrypt":
            return False
        dk = hashlib.scrypt(password.encode(), salt=base64.b64decode(salt_b64), n=int(n), r=int(r), p=int(p),
                            dklen=32)
        return hmac.compare_digest(dk, base64.b64decode(dk_b64))
    except (ValueError, TypeError):
        return False


# Constant-time-ish dummy verification for unknown users (prevents user enumeration by timing).
_DUMMY_HASH = hash_password(secrets.token_hex(8))


def dummy_verify() -> None:
    verify_password("x" * 12, _DUMMY_HASH)


def password_problems(password: str) -> list[str]:
    probs = []
    if len(password) < MIN_PASSWORD_LENGTH:
        probs.append(f"at least {MIN_PASSWORD_LENGTH} characters")
    if password.lower() == password or password.upper() == password:
        probs.append("both upper- and lower-case letters")
    if not any(c.isdigit() for c in password):
        probs.append("a digit")
    if len(password) > 256:
        probs.append("at most 256 characters")
    return probs


def create_access_token(user_id: uuid.UUID) -> tuple[str, int]:
    s = get_settings()
    exp_s = s.access_token_minutes * 60
    now = datetime.now(timezone.utc)
    token = jwt.encode({"sub": str(user_id), "iat": now, "exp": now + timedelta(seconds=exp_s), "typ": "access",
                        "jti": uuid.uuid4().hex}, s.jwt_secret.get_secret_value(), algorithm="HS256")
    return token, exp_s


def decode_access_token(token: str) -> uuid.UUID | None:
    try:
        data = jwt.decode(token, get_settings().jwt_secret.get_secret_value(), algorithms=["HS256"],
                          options={"require": ["exp", "sub", "typ"]})
    except jwt.PyJWTError:
        return None
    if data.get("typ") != "access":
        return None
    try:
        return uuid.UUID(data["sub"])
    except ValueError:
        return None


def new_refresh_token() -> tuple[str, str]:
    raw = secrets.token_urlsafe(48)
    return raw, hashlib.sha256(raw.encode()).hexdigest()


def hash_refresh_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


@lru_cache
def encryption_provider() -> FernetEncryptionProvider:
    s = get_settings()
    keys = [k.strip() for k in s.credential_keys.get_secret_value().split(",") if k.strip()]
    if not keys:
        if not s.is_dev:
            raise RuntimeError("EIP_CREDENTIAL_KEYS is required")
        # Development fallback derived from the JWT secret; documented as dev-only.
        keys = [derive_fernet_key("credentials:" + s.jwt_secret.get_secret_value())]
    return FernetEncryptionProvider(keys)
