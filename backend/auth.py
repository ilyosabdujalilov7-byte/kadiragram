"""Authentication helpers using Python stdlib (PBKDF2-SHA256 + HMAC tokens) + Telegram OTP router."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, EmailStr

from .database import get_db

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SECRET_FILE = DATA_DIR / ".secret_key"
TOKEN_TTL_SECONDS = 60 * 60 * 24 * 365 * 10  # 10 years; inactivity does not end the session.
PBKDF2_ITERATIONS = 600_000

USER_COLUMNS = (
    "id, username, email, full_name, bio, website, avatar_url, is_verified, created_at"
)


def _load_secret() -> bytes:
    env_secret = (os.environ.get("PIXGRAM_SECRET") or os.environ.get("SESSION_SECRET") or "").strip()
    if env_secret:
        return env_secret.encode("utf-8")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if SECRET_FILE.exists():
        stored = SECRET_FILE.read_bytes().strip()
        if stored:
            return stored
    key = secrets.token_hex(32).encode("ascii")
    SECRET_FILE.write_bytes(key)
    return key


_SECRET_KEY = _load_secret()


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        algo, iter_str, salt_hex, hash_hex = stored_hash.split("$")
        if algo != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except (ValueError, TypeError):
        return False
    computed = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(computed, expected)


def _b64encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _b64decode(encoded: str) -> bytes:
    padding = "=" * (-len(encoded) % 4)
    return base64.urlsafe_b64decode(encoded + padding)


def _sign(signing_input: bytes) -> str:
    return _b64encode(hmac.new(_SECRET_KEY, signing_input, hashlib.sha256).digest())


def create_token(user_id: int, username: str) -> str:
    header = _b64encode(
        json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode("utf-8")
    )
    now = int(time.time())
    payload = _b64encode(
        json.dumps(
            {"sub": user_id, "usr": username, "iat": now, "exp": now + TOKEN_TTL_SECONDS},
            separators=(",", ":"),
        ).encode("utf-8")
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    return f"{header}.{payload}.{_sign(signing_input)}"


def decode_token(token: str) -> Optional[dict]:
    try:
        parts = token.split(".")
        if len(parts) != 3:
            return None
        header, payload, sig = parts
        expected_sig = _sign(f"{header}.{payload}".encode("ascii"))
        if not hmac.compare_digest(sig, expected_sig):
            return None
        data = json.loads(_b64decode(payload).decode("utf-8"))
        if int(data.get("exp", 0)) < int(time.time()):
            return None
        return data
    except Exception:
        return None


def create_media_token(user_id: int, media_path: str) -> str:
    payload = _b64encode(
        json.dumps(
            {"sub": user_id, "path": media_path, "exp": int(time.time()) + TOKEN_TTL_SECONDS},
            separators=(",", ":"),
        ).encode("utf-8")
    )
    return f"{payload}.{_sign(payload.encode('ascii'))}"


def get_media_token_user_id(token: Optional[str], media_path: str) -> Optional[int]:
    if not token:
        return None
    try:
        parts = token.split(".")
        if len(parts) != 2:
            return None
        payload_part, signature = parts
        if not hmac.compare_digest(signature, _sign(payload_part.encode("ascii"))):
            return None
        payload = json.loads(_b64decode(payload_part).decode("utf-8"))
        if payload.get("path") != media_path or int(payload.get("exp", 0)) < int(time.time()):
            return None
        return int(payload["sub"])
    except (ValueError, TypeError, KeyError, UnicodeDecodeError):
        return None


def _fetch_user_by_id(user_id: int) -> Optional[dict]:
    with get_db() as conn:
        row = conn.execute(
            f"SELECT {USER_COLUMNS} FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
    return dict(row) if row else None


def get_user_from_token_str(token: Optional[str]) -> Optional[dict]:
    if not token:
        return None
    payload = decode_token(token)
    if not payload or "sub" not in payload:
        return None
    try:
        user_id = int(payload["sub"])
    except (ValueError, TypeError):
        return None

    # A short managed-Postgres DNS interruption can leave every pooled
    # connection unavailable. Retry pool checkout briefly instead of letting
    # an upload sit behind the default 30-second PoolTimeout.
    for attempt in range(2):
        try:
            return _fetch_user_by_id(user_id)
        except Exception as exc:
            try:
                from psycopg import OperationalError, InterfaceError
                from psycopg_pool import PoolTimeout
                transient = isinstance(exc, (OperationalError, InterfaceError, PoolTimeout, TimeoutError))
            except ImportError:
                transient = isinstance(exc, TimeoutError)
            if not transient:
                raise
            if attempt == 0:
                time.sleep(0.5)
                continue
            raise HTTPException(
                status_code=503,
                detail="Server bazasi vaqtincha ulanmayapti. Bir necha soniyadan keyin qayta urinib ko'ring.",
            ) from exc
    return None


def get_current_user(authorization: Optional[str] = Header(default=None)) -> dict:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Avtorizatsiya talab qilinadi. Iltimos, tizimga kiring.",
        )
    token = authorization.split(" ", 1)[1].strip()
    user = get_user_from_token_str(token)
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessiya muddati tugagan yoki token noto'g'ri.",
        )
    return user


# --- Telegram OTP Router ---

router = APIRouter(prefix="/api/auth/telegram", tags=["telegram-otp"])


BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
BOT_USERNAME = os.environ.get("TELEGRAM_BOT_USERNAME", "kadiragram_uz_bot").strip()

OTP_TTL_SECONDS = 300
_OTP_STORE: dict[str, dict[str, Any]] = {}


class RequestOtpPayload(BaseModel):
    email: EmailStr
    phone: str


class VerifyOtpPayload(BaseModel):
    email: EmailStr
    phone: str
    code: str


def _normalize_phone(phone: str) -> str:
    digits = "".join(ch for ch in (phone or "") if ch.isdigit())
    return f"+{digits}" if digits else ""


def _key(email: str, phone: str) -> str:
    return f"{email.strip().lower()}|{_normalize_phone(phone)}"


def _send_telegram_message(chat_id: str | int, text: str) -> bool:
    if not BOT_TOKEN:
        return False
    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"
    data = urllib.parse.urlencode({"chat_id": str(chat_id), "text": text}).encode("utf-8")
    req = urllib.request.Request(url, data=data, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status == 200
    except (urllib.error.URLError, TimeoutError, ValueError):
        return False


@router.post("/request-otp")
def request_otp(payload: RequestOtpPayload) -> dict[str, Any]:
    phone = _normalize_phone(payload.phone)
    if len(phone) < 8:
        raise HTTPException(status_code=400, detail="Telefon raqam noto'g'ri.")

    code = f"{secrets.randbelow(900000) + 100000}"
    key = _key(payload.email, phone)
    existing = _OTP_STORE.get(key) or {}
    chat_id = existing.get("chat_id")

    _OTP_STORE[key] = {
        "code": code,
        "expires_at": time.time() + OTP_TTL_SECONDS,
        "chat_id": chat_id,
    }

    if chat_id:
        sent = _send_telegram_message(
            chat_id,
            f"Kadiragram kirish kodi: {code} (5 daqiqa amal qiladi).",
        )
        if sent:
            return {"status": "otp_sent", "message": "Kod Telegram botga yuborildi."}

    start_param = urllib.parse.quote(phone.lstrip("+"))
    return {
        "status": "link_telegram",
        "message": f"@{BOT_USERNAME} botiga kirib, raqamingizni tasdiqlang.",
        "start_link": f"https://t.me/{BOT_USERNAME}?start={start_param}",
    }


@router.post("/verify-otp")
def verify_otp(payload: VerifyOtpPayload) -> dict[str, Any]:
    key = _key(payload.email, payload.phone)
    entry = _OTP_STORE.get(key)
    if not entry:
        raise HTTPException(status_code=400, detail="OTP topilmadi, qayta yuboring.")
    if time.time() > float(entry["expires_at"]):
        _OTP_STORE.pop(key, None)
        raise HTTPException(status_code=400, detail="OTP muddati tugagan.")
    if payload.code.strip() != str(entry["code"]):
        raise HTTPException(status_code=400, detail="Kod noto'g'ri.")

    _OTP_STORE.pop(key, None)
    return {"status": "verified", "message": "Tasdiqlandi."}