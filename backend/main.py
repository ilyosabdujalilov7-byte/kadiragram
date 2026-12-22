"""Kadiragram — social network backend (FastAPI + WebSocket + SQLite)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import io
import json
import os
import random
import re
import secrets
import sqlite3
import urllib.request
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps, UnidentifiedImageError
from pydantic import BaseModel

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from .auth import (
    create_media_token,
    create_token,
    get_current_user,
    get_media_token_user_id,
    get_user_from_token_str,
    hash_password,
    verify_password,
)
from .database import BASE_DIR, UPLOADS_DIR, get_db, init_db, utc_now_iso
from .mailer import send_otp_email
from .models import (
    AccountLinkRequest,
    CommentCreateRequest,
    DirectMessageCreateRequest,
    LoginRequest,
    ProfileUpdateRequest,
    normalize_filter,
)
from .seed import seed_if_empty, seed_reels_if_empty

FRONTEND_DIR = BASE_DIR / "frontend"
MAX_IMAGE_BYTES = 12 * 1024 * 1024  # 12 MB
MAX_VIDEO_BYTES = 45 * 1024 * 1024  # 45 MB
ALLOWED_VIDEO_EXTS = {".mp4", ".webm", ".mov", ".m4v"}

OTP_STORE: dict[str, dict[str, Any]] = {}
OTP_TTL_SECONDS = 300  # 5 daqiqa
MAX_OTP_ATTEMPTS = 5

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_BOT_USERNAME = os.getenv("TELEGRAM_BOT_USERNAME", "").strip().lstrip("@")


class OtpVerifyRequest(BaseModel):
    email: str
    code: str


class TelegramRequestOtpIn(BaseModel):
    email: str
    phone: str


class TelegramVerifyOtpIn(BaseModel):
    phone: str
    code: str


def _hash_otp(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _normalize_phone(phone: str) -> str:
    digits = re.sub(r"\D", "", phone or "")
    if len(digits) == 9:
        digits = "998" + digits
    return f"+{digits}" if len(digits) >= 10 else ""


def _build_telegram_start_link(link_token: str) -> str:
    if not TELEGRAM_BOT_USERNAME or not link_token:
        return ""
    return f"https://t.me/{TELEGRAM_BOT_USERNAME}?start=auth_{link_token}"


def _send_telegram_message(chat_id: int, text: str) -> bool:
    if not TELEGRAM_BOT_TOKEN or not chat_id:
        return False
    url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
    payload = {"chat_id": chat_id, "text": text}
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            return resp.status == 200
    except Exception:
        return False


def _ensure_telegram_columns() -> None:
    """Safely adds Telegram/phone OTP columns to SQLite users table if missing."""
    columns = {
        "phone": "TEXT",
        "telegram_chat_id": "INTEGER",
        "telegram_link_token": "TEXT",
        "otp_code_hash": "TEXT",
        "otp_expires_at": "TEXT",
        "otp_attempts": "INTEGER DEFAULT 0",
    }
    with get_db() as conn:
        existing = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
        for col, col_type in columns.items():
            if col not in existing:
                conn.execute(f"ALTER TABLE users ADD COLUMN {col} {col_type}")
        conn.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS idx_users_phone_unique ON users(phone) WHERE phone IS NOT NULL AND phone != ''"
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_users_tg_token ON users(telegram_link_token)"
        )


def _issue_telegram_otp(conn: sqlite3.Connection, user_id: int) -> str:
    code = f"{random.randint(0, 999999):06d}"
    expires_at = (datetime.now(timezone.utc) + timedelta(seconds=OTP_TTL_SECONDS)).isoformat()
    conn.execute(
        """
        UPDATE users
        SET otp_code_hash = ?, otp_expires_at = ?, otp_attempts = 0
        WHERE id = ?
        """,
        (_hash_otp(code), expires_at, user_id),
    )
    return code


class ConnectionManager:
    """Tracks live WebSocket connections per user for real-time feed & notification sync."""

    def __init__(self) -> None:
        self._connections: dict[int, set[WebSocket]] = {}
        self._lock = asyncio.Lock()

    async def connect(self, user_id: int, websocket: WebSocket) -> None:
        await websocket.accept()
        async with self._lock:
            self._connections.setdefault(user_id, set()).add(websocket)
        await self.broadcast({"type": "presence", "online_user_ids": self.online_user_ids()})

    async def disconnect(self, user_id: int, websocket: WebSocket) -> None:
        async with self._lock:
            sockets = self._connections.get(user_id)
            if sockets:
                sockets.discard(websocket)
                if not sockets:
                    self._connections.pop(user_id, None)
        await self.broadcast({"type": "presence", "online_user_ids": self.online_user_ids()})

    def online_user_ids(self) -> list[int]:
        return list(self._connections.keys())

    async def send_to_user(self, user_id: int, payload: dict[str, Any]) -> None:
        async with self._lock:
            targets = list(self._connections.get(user_id, set()))
        dead: list[WebSocket] = []
        for ws in targets:
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        if dead:
            async with self._lock:
                sockets = self._connections.get(user_id)
                if sockets:
                    for ws in dead:
                        sockets.discard(ws)
                    if not sockets:
                        self._connections.pop(user_id, None)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        async with self._lock:
            all_pairs = [(uid, ws) for uid, sockets in self._connections.items() for ws in sockets]
        dead: list[tuple[int, WebSocket]] = []
        for uid, ws in all_pairs:
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append((uid, ws))
        if dead:
            async with self._lock:
                for uid, ws in dead:
                    sockets = self._connections.get(uid)
                    if sockets:
                        sockets.discard(ws)
                        if not sockets:
                            self._connections.pop(uid, None)


ws_manager = ConnectionManager()


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    _ensure_telegram_columns()
    seed_if_empty()
    seed_reels_if_empty()
    yield


app = FastAPI(title="Kadiragram API", version="2.0.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


def _save_uploaded_image(file: UploadFile, subdir: str, max_dim: int = 1440, square_crop: bool = False) -> str:
    content_type = (file.content_type or "").lower()
    if not content_type.startswith("image/"):
        raise HTTPException(status_code=400, detail="Faqat rasm fayllarini yuklash mumkin (JPG, PNG, WebP).")
    raw = file.file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Fayl bo'sh.")
    if len(raw) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=400, detail="Rasm hajmi 12 MB dan oshmasligi kerak.")
    try:
        img = Image.open(io.BytesIO(raw))
        img = ImageOps.exif_transpose(img)
        if img.mode in ("RGBA", "LA", "P"):
            background = Image.new("RGB", img.size, (255, 255, 255))
            if img.mode == "P":
                img = img.convert("RGBA")
            background.paste(img, mask=img.split()[-1] if "A" in img.mode else None)
            img = background
        elif img.mode != "RGB":
            img = img.convert("RGB")
        if square_crop:
            img = ImageOps.fit(img, (max_dim, max_dim), method=Image.Resampling.LANCZOS)
        else:
            img.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
    except UnidentifiedImageError:
        raise HTTPException(status_code=400, detail="Yuklangan fayl haqiqiy rasm emas.")
    except Exception:
        raise HTTPException(status_code=400, detail="Rasmni qayta ishlashda xatolik yuz berdi.")

    dest_dir = UPLOADS_DIR / subdir
    dest_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}.jpg"
    img.save(str(dest_dir / filename), format="JPEG", quality=88, optimize=True)
    return f"/uploads/{subdir}/{filename}"


def _save_uploaded_video(file: UploadFile, subdir: str) -> str:
    extension = Path(file.filename or "").suffix.lower()
    if extension not in ALLOWED_VIDEO_EXTS:
        raise HTTPException(status_code=400, detail="Video formati MP4, WebM, MOV yoki M4V bo'lishi kerak.")
    raw = file.file.read()
    if not raw:
        raise HTTPException(status_code=400, detail="Video fayl bo'sh.")
    if len(raw) > MAX_VIDEO_BYTES:
        raise HTTPException(status_code=400, detail="Video hajmi 45 MB dan oshmasligi kerak.")

    dest_dir = UPLOADS_DIR / subdir
    dest_dir.mkdir(parents=True, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{extension}"
    (dest_dir / filename).write_bytes(raw)
    return f"/uploads/{subdir}/{filename}"


def _save_uploaded_media(file: UploadFile, subdir: str, max_dim: int) -> tuple[str, str]:
    content_type = (file.content_type or "").lower()
    extension = Path(file.filename or "").suffix.lower()
    if content_type.startswith("video/") or extension in ALLOWED_VIDEO_EXTS:
        return _save_uploaded_video(file, subdir), "video"
    return _save_uploaded_image(file, subdir, max_dim=max_dim), "image"


def _media_type_from_path(path: str) -> str:
    return "video" if Path(path.split("?", 1)[0]).suffix.lower() in ALLOWED_VIDEO_EXTS else "image"


def _serialize_user_stats(conn: sqlite3.Connection, user_id: int, viewer_id: int) -> Optional[dict[str, Any]]:
    row = conn.execute(
        """
        SELECT
            u.id, u.username, u.full_name, u.bio, u.website, u.avatar_url, u.is_verified, u.created_at,
            u.is_private, u.phone,
            (SELECT COUNT(*) FROM posts WHERE user_id = u.id) AS posts_count,
            (SELECT COUNT(*) FROM reels WHERE user_id = u.id) AS reels_count,
            (SELECT COUNT(*) FROM follows WHERE following_id = u.id) AS followers_count,
            (SELECT COUNT(*) FROM follows WHERE follower_id = u.id) AS following_count,
            EXISTS(SELECT 1 FROM follows WHERE follower_id = ? AND following_id = u.id) AS is_following,
            EXISTS(SELECT 1 FROM follow_requests WHERE requester_id = ? AND target_id = u.id) AS follow_request_pending
        FROM users u
        WHERE u.id = ?
        """,
        (viewer_id, viewer_id, user_id),
    ).fetchone()
    if not row:
        return None
    data = dict(row)
    data["is_following"] = bool(data["is_following"])
    data["is_private"] = bool(data["is_private"])
    data["follow_request_pending"] = bool(data["follow_request_pending"])
    data["is_verified"] = bool(data["is_verified"])
    data["is_online"] = data["id"] in ws_manager.online_user_ids()
    return data


def _can_view_user_content(conn: sqlite3.Connection, owner_id: int, viewer_id: int) -> bool:
    if owner_id == viewer_id:
        return True
    row = conn.execute(
        """
        SELECT u.is_private,
               EXISTS(SELECT 1 FROM follows f WHERE f.follower_id = ? AND f.following_id = u.id) AS is_following
        FROM users u WHERE u.id = ?
        """,
        (viewer_id, owner_id),
    ).fetchone()
    return bool(row and (not row["is_private"] or row["is_following"]))


def _require_user_content_access(conn: sqlite3.Connection, owner_id: int, viewer_id: int) -> None:
    if not _can_view_user_content(conn, owner_id, viewer_id):
        raise HTTPException(status_code=403, detail="Bu akkaunt yopiq. Kontentni ko'rish uchun obuna so'rovi yuboring.")


def _media_url_for_viewer(path: str, viewer_id: int) -> str:
    token = create_media_token(viewer_id, path)
    return f"{path}?media_token={token}"


def _fetch_post_dict(conn: sqlite3.Connection, post_id: int, viewer_id: int, preview_comments: int = 2) -> Optional[dict[str, Any]]:
    row = conn.execute(
        """
        SELECT
            p.id, p.user_id, p.image_url, p.caption, p.location, p.filter_name, p.created_at,
            u.username, u.full_name, u.avatar_url, u.is_verified,
            (SELECT COUNT(*) FROM likes WHERE post_id = p.id) AS likes_count,
            (SELECT COUNT(*) FROM comments WHERE post_id = p.id) AS comments_count,
            EXISTS(SELECT 1 FROM likes WHERE post_id = p.id AND user_id = ?) AS is_liked,
            EXISTS(SELECT 1 FROM bookmarks WHERE post_id = p.id AND user_id = ?) AS is_bookmarked,
            EXISTS(SELECT 1 FROM follows WHERE follower_id = ? AND following_id = p.user_id) AS is_following_author
        FROM posts p
        JOIN users u ON u.id = p.user_id
        WHERE p.id = ?
        """,
        (viewer_id, viewer_id, viewer_id, post_id),
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["media_type"] = _media_type_from_path(item["image_url"])
    item["image_url"] = _media_url_for_viewer(item["image_url"], viewer_id)
    item["is_liked"] = bool(item["is_liked"])
    item["is_bookmarked"] = bool(item["is_bookmarked"])
    item["is_following_author"] = bool(item["is_following_author"])
    item["is_verified"] = bool(item["is_verified"])
    item["author_online"] = item["user_id"] in ws_manager.online_user_ids()

    if preview_comments > 0:
        comments = conn.execute(
            """
            SELECT c.id, c.post_id, c.user_id, c.body, c.created_at,
                   u.username, u.full_name, u.avatar_url, u.is_verified
            FROM comments c
            JOIN users u ON u.id = c.user_id
            WHERE c.post_id = ?
            ORDER BY c.created_at DESC
            LIMIT ?
            """,
            (post_id, preview_comments),
        ).fetchall()
        item["recent_comments"] = [
            {**dict(c), "is_verified": bool(c["is_verified"])} for c in reversed(comments)
        ]
    else:
        item["recent_comments"] = []
    return item


def _fetch_reel_dict(conn: sqlite3.Connection, reel_id: int, viewer_id: int) -> Optional[dict[str, Any]]:
    row = conn.execute(
        """
        SELECT
            r.id, r.user_id, r.media_url, r.media_type, r.media_scale, r.caption, r.audio_name, r.views_count, r.created_at,
            u.username, u.full_name, u.avatar_url, u.is_verified,
            (SELECT COUNT(*) FROM reel_likes WHERE reel_id = r.id) AS likes_count,
            (SELECT COUNT(*) FROM reel_comments WHERE reel_id = r.id) AS comments_count,
            EXISTS(SELECT 1 FROM reel_likes WHERE reel_id = r.id AND user_id = ?) AS is_liked,
            EXISTS(SELECT 1 FROM reel_bookmarks WHERE reel_id = r.id AND user_id = ?) AS is_bookmarked,
            EXISTS(SELECT 1 FROM follows WHERE follower_id = ? AND following_id = r.user_id) AS is_following_author
        FROM reels r
        JOIN users u ON u.id = r.user_id
        WHERE r.id = ?
        """,
        (viewer_id, viewer_id, viewer_id, reel_id),
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    item["media_url"] = _media_url_for_viewer(item["media_url"], viewer_id)
    item["is_liked"] = bool(item["is_liked"])
    item["is_bookmarked"] = bool(item["is_bookmarked"])
    item["is_following_author"] = bool(item["is_following_author"])
    item["is_verified"] = bool(item["is_verified"])
    return item


def _remove_local_upload(url: str) -> None:
    if not url or not url.startswith("/uploads/"):
        return
    rel = url.removeprefix("/uploads/")
    target = (UPLOADS_DIR / rel).resolve()
    try:
        if str(target).startswith(str(UPLOADS_DIR.resolve())) and target.is_file():
            target.unlink()
    except OSError:
        pass


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket, token: Optional[str] = Query(default=None)):
    user = get_user_from_token_str(token)
    if not user:
        await websocket.close(code=4401)
        return
    user_id = user["id"]
    await ws_manager.connect(user_id, websocket)
    try:
        while True:
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        await ws_manager.disconnect(user_id, websocket)
    except Exception:
        await ws_manager.disconnect(user_id, websocket)


@app.get("/api/health")
def health_check():
    return {"status": "ok", "service": "kadr", "time": utc_now_iso()}


@app.post("/api/auth/login")
def login(payload: LoginRequest):
    ident = payload.identifier.strip().lower().lstrip("@")
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? OR email = ? OR phone = ?",
            (ident, ident, _normalize_phone(ident) or ident),
        ).fetchone()
        if not row or not verify_password(payload.password, row["password_hash"]):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Xato: login yoki parol noto'g'ri.",
            )
        user = _serialize_user_stats(conn, row["id"], row["id"])

    token = create_token(row["id"], row["username"])
    return {"token": token, "user": user}


@app.post("/api/auth/telegram/request-otp")
def telegram_request_otp(payload: TelegramRequestOtpIn):
    email = payload.email.strip().lower()
    phone = _normalize_phone(payload.phone)
    if "@" not in email or "." not in email.split("@", 1)[-1]:
        raise HTTPException(status_code=400, detail="Xato: email manzil noto'g'ri.")
    if not phone:
        raise HTTPException(status_code=400, detail="Xato: telefon raqam noto'g'ri.")

    with get_db() as conn:
        user_by_phone = conn.execute("SELECT * FROM users WHERE phone = ?", (phone,)).fetchone()
        user_by_email = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()

        if user_by_phone and user_by_email and user_by_phone["id"] != user_by_email["id"]:
            raise HTTPException(
                status_code=409,
                detail="Xato: bu email va telefon raqam boshqa akkauntlarga tegishli.",
            )

        if user_by_phone:
            user = user_by_phone
            if user["email"] and user["email"].lower() != email:
                raise HTTPException(
                    status_code=409,
                    detail="Xato: bu telefon raqam boshqa emailga biriktirilgan.",
                )
            user_id = user["id"]
            link_token = user["telegram_link_token"] or secrets.token_urlsafe(12)
            conn.execute(
                "UPDATE users SET email = COALESCE(NULLIF(email, ''), ?), telegram_link_token = ? WHERE id = ?",
                (email, link_token, user_id),
            )
            chat_id = user["telegram_chat_id"]
        elif user_by_email:
            user = user_by_email
            if user["phone"] and user["phone"] != phone:
                raise HTTPException(
                    status_code=409,
                    detail="Xato: bu email boshqa telefon raqamga biriktirilgan.",
                )
            user_id = user["id"]
            link_token = user["telegram_link_token"] or secrets.token_urlsafe(12)
            conn.execute(
                "UPDATE users SET phone = ?, telegram_link_token = ? WHERE id = ?",
                (phone, link_token, user_id),
            )
            chat_id = user["telegram_chat_id"]
        else:
            base_username = re.sub(r"[^a-z0-9_]", "", email.split("@", 1)[0]) or "user"
            username = base_username[:20]
            suffix = 1
            while conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
                username = f"{base_username[:16]}_{suffix}"
                suffix += 1
            link_token = secrets.token_urlsafe(12)
            cur = conn.execute(
                """
                INSERT INTO users (
                    username, email, phone, full_name, password_hash, bio, website,
                    avatar_url, is_verified, telegram_link_token, created_at
                )
                VALUES (?, ?, ?, ?, ?, '', '', '/uploads/avatars/azizbek.jpg', 0, ?, ?)
                """,
                (
                    username,
                    email,
                    phone,
                    username,
                    hash_password(secrets.token_urlsafe(16)),
                    link_token,
                    utc_now_iso(),
                ),
            )
            user_id = cur.lastrowid
            chat_id = None

        code = _issue_telegram_otp(conn, user_id)

    if chat_id:
        sent = _send_telegram_message(
            int(chat_id),
            f"Kadiragram kirish kodi: {code}\nKod 5 daqiqa amal qiladi.",
        )
        if sent:
            return {
                "status": "sent",
                "phone": phone,
                "email": email,
                "expires_in": OTP_TTL_SECONDS,
            }

    start_link = _build_telegram_start_link(link_token)
    if not start_link:
        raise HTTPException(
            status_code=503,
            detail="Xato: TELEGRAM_BOT_USERNAME yoki TELEGRAM_BOT_TOKEN sozlanmagan.",
        )
    return {
        "status": "link_telegram",
        "phone": phone,
        "email": email,
        "start_link": start_link,
        "expires_in": OTP_TTL_SECONDS,
    }


@app.post("/api/telegram/webhook")
def telegram_webhook(update: dict[str, Any]):
    message = update.get("message") or update.get("edited_message") or {}
    chat = message.get("chat") or {}
    chat_id = chat.get("id")
    text = (message.get("text") or "").strip()

    if not chat_id or not text:
        return {"ok": True}

    if text.startswith("/start auth_"):
        token = text.removeprefix("/start auth_").strip()
        with get_db() as conn:
            user = conn.execute(
                "SELECT id, phone FROM users WHERE telegram_link_token = ?",
                (token,),
            ).fetchone()
            if not user:
                _send_telegram_message(
                    int(chat_id),
                    "Xato: havola eskirgan yoki noto'g'ri. Kadiragram saytidan qayta kod so'rang.",
                )
                return {"ok": True}

            conn.execute(
                "UPDATE users SET telegram_chat_id = ? WHERE id = ?",
                (int(chat_id), user["id"]),
            )
            code = _issue_telegram_otp(conn, user["id"])

        _send_telegram_message(
            int(chat_id),
            f"Kadiragram akkaunti ulandi!\nKirish kodi: {code}\nKod 5 daqiqa amal qiladi.",
        )
    elif text == "/start":
        _send_telegram_message(
            int(chat_id),
            "Kadiragram OTP botiga xush kelibsiz. Saytda email va telefon raqamni kiriting.",
        )
    return {"ok": True}


@app.post("/api/auth/telegram/verify-otp")
def telegram_verify_otp(payload: TelegramVerifyOtpIn):
    phone = _normalize_phone(payload.phone)
    code = (payload.code or "").strip()
    if not phone or not code:
        raise HTTPException(status_code=400, detail="Xato: telefon raqam yoki kod kiritilmadi.")

    with get_db() as conn:
        user = conn.execute("SELECT * FROM users WHERE phone = ?", (phone,)).fetchone()
        if not user or not user["otp_code_hash"]:
            raise HTTPException(status_code=400, detail="Xato: faol kod topilmadi. Qayta yuboring.")

        attempts = int(user["otp_attempts"] or 0)
        if attempts >= MAX_OTP_ATTEMPTS:
            conn.execute(
                "UPDATE users SET otp_code_hash = NULL, otp_expires_at = NULL, otp_attempts = 0 WHERE id = ?",
                (user["id"],),
            )
            raise HTTPException(
                status_code=429,
                detail="Xato: juda ko'p noto'g'ri urinish. Yangi kod oling.",
            )

        expires_raw = user["otp_expires_at"]
        try:
            expires_at = datetime.fromisoformat(expires_raw) if expires_raw else None
        except ValueError:
            expires_at = None

        if not expires_at or datetime.now(timezone.utc) > expires_at:
            conn.execute(
                "UPDATE users SET otp_code_hash = NULL, otp_expires_at = NULL, otp_attempts = 0 WHERE id = ?",
                (user["id"],),
            )
            raise HTTPException(status_code=400, detail="Xato: kod muddati tugagan.")

        if not hmac.compare_digest(_hash_otp(code), user["otp_code_hash"]):
            conn.execute(
                "UPDATE users SET otp_attempts = ? WHERE id = ?",
                (attempts + 1, user["id"]),
            )
            raise HTTPException(status_code=401, detail="Xato: tasdiqlash kodi noto'g'ri.")

        conn.execute(
            "UPDATE users SET otp_code_hash = NULL, otp_expires_at = NULL, otp_attempts = 0 WHERE id = ?",
            (user["id"],),
        )
        user_data = _serialize_user_stats(conn, user["id"], user["id"])

    token = create_token(user["id"], user["username"])
    return {"token": token, "user": user_data}


@app.post("/api/auth/login-otp")
def login_or_register_and_send_otp(payload: LoginRequest):
    raw_ident = payload.identifier.strip().lower()
    if "@" not in raw_ident:
        raise HTTPException(status_code=400, detail="Haqiqiy email manzil kiriting.")
    if len(payload.password) < 4:
        raise HTTPException(status_code=400, detail="Parol kamida 4 belgidan iborat bo'lsin.")

    with get_db() as conn:
        row = conn.execute("SELECT * FROM users WHERE email = ?", (raw_ident,)).fetchone()
        if row:
            if not verify_password(payload.password, row["password_hash"]):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Email yoki parol noto'g'ri.",
                )
            user_id = row["id"]
        else:
            base_username = re.sub(r"[^a-z0-9_]", "", raw_ident.split("@", 1)[0]) or "user"
            username = base_username[:20]
            suffix = 1
            while conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
                username = f"{base_username[:16]}_{suffix}"
                suffix += 1
            cur = conn.execute(
                """
                INSERT INTO users (username, email, full_name, password_hash, bio, website, avatar_url, is_verified, created_at)
                VALUES (?, ?, ?, ?, '', '', '/uploads/avatars/azizbek.jpg', 0, ?)
                """,
                (username, raw_ident, username, hash_password(payload.password), utc_now_iso()),
            )
            user_id = cur.lastrowid

    code = f"{random.randint(0, 999999):06d}"
    OTP_STORE[raw_ident] = {
        "user_id": user_id,
        "code_hash": _hash_otp(code),
        "expires_at": datetime.now(timezone.utc) + timedelta(seconds=600),
    }

    mail_res = send_otp_email(raw_ident, code)
    if not mail_res.get("sent_real_email"):
        raise HTTPException(
            status_code=502,
            detail=f"Kod yuborib bo'lmadi: {mail_res.get('error') or 'SMTP xatosi'}",
        )
    return {"otp_sent": True, "email": raw_ident, "expires_in": 600}


@app.post("/api/auth/verify-otp")
def verify_otp_and_login(payload: OtpVerifyRequest):
    email = payload.email.strip().lower()
    entry = OTP_STORE.get(email)
    if not entry:
        raise HTTPException(status_code=400, detail="Kod topilmadi. Qayta yuboring.")
    if datetime.now(timezone.utc) > entry["expires_at"]:
        OTP_STORE.pop(email, None)
        raise HTTPException(status_code=400, detail="Kod muddati tugagan.")
    if not hmac.compare_digest(_hash_otp(payload.code.strip()), entry["code_hash"]):
        raise HTTPException(status_code=401, detail="Tasdiqlash kodi noto'g'ri.")

    OTP_STORE.pop(email, None)
    with get_db() as conn:
        row = conn.execute("SELECT id, username FROM users WHERE id = ?", (entry["user_id"],)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        user = _serialize_user_stats(conn, row["id"], row["id"])

    token = create_token(row["id"], row["username"])
    return {"token": token, "user": user}


@app.get("/api/auth/accounts")
def list_linked_accounts(current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT u.id, u.username, u.email, u.full_name, u.avatar_url, u.is_verified
            FROM user_account_links l
            JOIN users u ON u.id = l.linked_user_id
            WHERE l.owner_user_id = ?
            ORDER BY l.linked_at, u.id
            """,
            (current_user["id"],),
        ).fetchall()
    return {"accounts": [{**dict(row), "is_verified": bool(row["is_verified"])} for row in rows]}


@app.post("/api/auth/accounts/link", status_code=status.HTTP_201_CREATED)
def link_account(payload: AccountLinkRequest, current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        target = conn.execute(
            "SELECT id, username, email, full_name, avatar_url, is_verified, password_hash FROM users WHERE email = ?",
            (payload.email,),
        ).fetchone()
        if not target or not verify_password(payload.password, target["password_hash"]):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Email yoki parol noto'g'ri.")
        if target["id"] == current_user["id"]:
            raise HTTPException(status_code=400, detail="Bu akkaunt hozirning o'zida ochiq.")

        linked_at = utc_now_iso()
        conn.execute(
            "INSERT OR IGNORE INTO user_account_links (owner_user_id, linked_user_id, linked_at) VALUES (?, ?, ?)",
            (current_user["id"], target["id"], linked_at),
        )
        conn.execute(
            "INSERT OR IGNORE INTO user_account_links (owner_user_id, linked_user_id, linked_at) VALUES (?, ?, ?)",
            (target["id"], current_user["id"], linked_at),
        )
        account = {k: target[k] for k in ("id", "username", "email", "full_name", "avatar_url", "is_verified")}
        account["is_verified"] = bool(account["is_verified"])
    return {"account": account}


@app.post("/api/auth/accounts/{account_id}/switch")
def switch_linked_account(account_id: int, current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT u.id, u.username
            FROM user_account_links l
            JOIN users u ON u.id = l.linked_user_id
            WHERE l.owner_user_id = ? AND l.linked_user_id = ?
            """,
            (current_user["id"], account_id),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Ulangan akkaunt topilmadi.")
        user = _serialize_user_stats(conn, row["id"], row["id"])

    return {"token": create_token(row["id"], row["username"]), "user": user}


@app.delete("/api/auth/accounts/{account_id}")
def unlink_account(account_id: int, current_user: dict = Depends(get_current_user)):
    if account_id == current_user["id"]:
        raise HTTPException(status_code=400, detail="Joriy akkauntni uzib bo'lmaydi.")
    with get_db() as conn:
        result = conn.execute(
            """
            DELETE FROM user_account_links
            WHERE (owner_user_id = ? AND linked_user_id = ?)
               OR (owner_user_id = ? AND linked_user_id = ?)
            """,
            (current_user["id"], account_id, account_id, current_user["id"]),
        )
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Ulangan akkaunt topilmadi.")
    return {"unlinked": True}


@app.get("/api/auth/me")
def get_me(current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        user = _serialize_user_stats(conn, current_user["id"], current_user["id"])
        unread = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE recipient_id = ? AND is_read = 0",
            (current_user["id"],),
        ).fetchone()[0]
    return {"user": user, "unread_notifications": unread, "online_user_ids": ws_manager.online_user_ids()}


@app.get("/api/users/suggested")
def suggested_users(limit: int = Query(default=6, ge=1, le=20), current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT u.id
            FROM users u
            WHERE u.id != ?
              AND NOT EXISTS (SELECT 1 FROM follows f WHERE f.follower_id = ? AND f.following_id = u.id)
            ORDER BY u.is_verified DESC, (SELECT COUNT(*) FROM follows WHERE following_id = u.id) DESC, u.created_at DESC
            LIMIT ?
            """,
            (me, me, limit),
        ).fetchall()
        if not rows:
            rows = conn.execute(
                "SELECT u.id FROM users u WHERE u.id != ? ORDER BY (SELECT COUNT(*) FROM follows WHERE following_id = u.id) DESC LIMIT ?",
                (me, limit),
            ).fetchall()
        users = [_serialize_user_stats(conn, r["id"], me) for r in rows]
    return {"users": [u for u in users if u]}


@app.get("/api/search")
def search(q: str = Query(default="", max_length=100), current_user: dict = Depends(get_current_user)):
    term = q.strip()
    me = current_user["id"]
    if not term:
        return {"users": [], "posts": [], "hashtags": []}
    like_term = f"%{term.lstrip('#@')}%"
    with get_db() as conn:
        user_rows = conn.execute(
            """
            SELECT id FROM users
            WHERE username LIKE ? OR full_name LIKE ?
            ORDER BY is_verified DESC, (SELECT COUNT(*) FROM follows WHERE following_id = users.id) DESC
            LIMIT 12
            """,
            (like_term, like_term),
        ).fetchall()
        users = [_serialize_user_stats(conn, r["id"], me) for r in user_rows]

        post_rows = conn.execute(
            """
            SELECT p.id FROM posts p
            JOIN users u ON u.id = p.user_id
            WHERE (p.caption LIKE ? OR p.location LIKE ?)
              AND (u.is_private = 0 OR p.user_id = ? OR EXISTS (SELECT 1 FROM follows f WHERE f.follower_id = ? AND f.following_id = p.user_id))
            ORDER BY p.created_at DESC LIMIT 24
            """,
            (like_term, like_term, me, me),
        ).fetchall()
        posts = [_fetch_post_dict(conn, r["id"], me, preview_comments=0) for r in post_rows]

        reel_rows = conn.execute(
            """
            SELECT r.id FROM reels r
            JOIN users u ON u.id = r.user_id
            WHERE (r.caption LIKE ? OR r.audio_name LIKE ?)
              AND (u.is_private = 0 OR r.user_id = ? OR EXISTS (SELECT 1 FROM follows f WHERE f.follower_id = ? AND f.following_id = r.user_id))
            ORDER BY r.created_at DESC LIMIT 18
            """,
            (like_term, like_term, me, me),
        ).fetchall()
        reels = [_fetch_reel_dict(conn, r["id"], me) for r in reel_rows]

        tag_rows = conn.execute(
            """
            SELECT p.caption FROM posts p
            JOIN users u ON u.id = p.user_id
            WHERE p.caption LIKE '%#%'
              AND (u.is_private = 0 OR p.user_id = ? OR EXISTS (SELECT 1 FROM follows f WHERE f.follower_id = ? AND f.following_id = p.user_id))
            ORDER BY p.created_at DESC LIMIT 100
            """,
            (me, me),
        ).fetchall()
        tag_counts: dict[str, int] = {}
        needle = term.lstrip("#").lower()
        for r in tag_rows:
            for word in (r["caption"] or "").split():
                if word.startswith("#"):
                    tag = word.strip("#.,!?;:()[]\"'").lower()
                    if tag and needle in tag:
                        tag_counts[tag] = tag_counts.get(tag, 0) + 1
        hashtags = [{"tag": tag, "count": cnt} for tag, cnt in sorted(tag_counts.items(), key=lambda x: (-x[1], x[0]))[:8]]

    return {"users": [u for u in users if u], "posts": [p for p in posts if p], "reels": [r for r in reels if r], "hashtags": hashtags}


def _get_profile_by_username(username: str, me: int) -> dict[str, Any]:
    clean = username.strip()
    with get_db() as conn:
        row = conn.execute("SELECT id FROM users WHERE username = ?", (clean,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        uid = row["id"]
        user = _serialize_user_stats(conn, uid, me)
        can_view_content = _can_view_user_content(conn, uid, me)
        user["can_view_content"] = can_view_content
        if can_view_content:
            post_rows = conn.execute("SELECT id FROM posts WHERE user_id = ? ORDER BY created_at DESC", (uid,)).fetchall()
            posts = [_fetch_post_dict(conn, r["id"], me, preview_comments=0) for r in post_rows]
            reel_rows = conn.execute("SELECT id FROM reels WHERE user_id = ? ORDER BY created_at DESC", (uid,)).fetchall()
            reels = [_fetch_reel_dict(conn, r["id"], me) for r in reel_rows]
        else:
            posts, reels = [], []
    return {"user": user, "posts": [p for p in posts if p], "reels": [r for r in reels if r]}


@app.get("/api/profiles")
def get_profile_by_query(username: str = Query(...), current_user: dict = Depends(get_current_user)):
    return _get_profile_by_username(username, current_user["id"])


@app.get("/api/users/{username}")
def get_profile(username: str, current_user: dict = Depends(get_current_user)):
    return _get_profile_by_username(username, current_user["id"])


@app.put("/api/users/me")
def update_profile(payload: ProfileUpdateRequest, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        updates: list[str] = []
        values: list[Any] = []
        if payload.username is not None:
            existing = conn.execute("SELECT 1 FROM users WHERE username = ? AND id != ?", (payload.username, me)).fetchone()
            if existing:
                raise HTTPException(status_code=409, detail="Bu nik boshqa foydalanuvchi tomonidan ishlatilmoqda.")
            updates.append("username = ?")
            values.append(payload.username)
        if payload.full_name is not None:
            updates.append("full_name = ?")
            values.append(payload.full_name.strip())
        if payload.bio is not None:
            updates.append("bio = ?")
            values.append(payload.bio.strip())
        if payload.website is not None:
            site = payload.website.strip()
            if site and not site.startswith(("http://", "https://")):
                site = f"https://{site}"
            updates.append("website = ?")
            values.append(site)
        if updates:
            values.append(me)
            conn.execute(f"UPDATE users SET {', '.join(updates)} WHERE id = ?", values)
        user = _serialize_user_stats(conn, me, me)
    return {"user": user}


@app.put("/api/users/me/privacy")
def update_account_privacy(is_private: bool = Query(...), current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        conn.execute("UPDATE users SET is_private = ? WHERE id = ?", (int(is_private), me))
        if not is_private:
            requests = conn.execute("SELECT requester_id FROM follow_requests WHERE target_id = ?", (me,)).fetchall()
            for req in requests:
                conn.execute(
                    "INSERT OR IGNORE INTO follows (follower_id, following_id, created_at) VALUES (?, ?, ?)",
                    (req["requester_id"], me, utc_now_iso()),
                )
            conn.execute("DELETE FROM follow_requests WHERE target_id = ?", (me,))
        user = _serialize_user_stats(conn, me, me)
    return {"user": user}


@app.post("/api/users/me/avatar")
def upload_avatar(file: UploadFile = File(...), current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    new_url = _save_uploaded_image(file, "avatars", max_dim=480, square_crop=True)
    with get_db() as conn:
        old = conn.execute("SELECT avatar_url FROM users WHERE id = ?", (me,)).fetchone()
        conn.execute("UPDATE users SET avatar_url = ? WHERE id = ?", (new_url, me))
        user = _serialize_user_stats(conn, me, me)
    if old and old["avatar_url"]:
        _remove_local_upload(old["avatar_url"])
    return {"user": user, "avatar_url": new_url}


@app.get("/uploads/{file_path:path}")
def serve_upload(file_path: str, media_token: Optional[str] = Query(default=None)):
    uploads_root = UPLOADS_DIR.resolve()
    full_path = (uploads_root / file_path).resolve()
    try:
        full_path.relative_to(uploads_root)
    except ValueError:
        raise HTTPException(status_code=404, detail="Fayl topilmadi.")
    if not full_path.is_file():
        raise HTTPException(status_code=404, detail="Fayl topilmadi.")

    normalized_file_path = file_path.replace("\\", "/")
    upload_url = f"/uploads/{normalized_file_path}"
    with get_db() as conn:
        owner = None
        if upload_url.startswith("/uploads/posts/"):
            owner = conn.execute("SELECT user_id FROM posts WHERE image_url = ?", (upload_url,)).fetchone()
        elif upload_url.startswith("/uploads/stories/"):
            owner = conn.execute("SELECT user_id FROM stories WHERE image_url = ?", (upload_url,)).fetchone()
        elif upload_url.startswith("/uploads/reels/"):
            owner = conn.execute("SELECT user_id FROM reels WHERE media_url = ?", (upload_url,)).fetchone()
        if owner:
            owner_id = owner["user_id"]
            private = conn.execute("SELECT is_private FROM users WHERE id = ?", (owner_id,)).fetchone()
            if private and private["is_private"]:
                viewer_id = get_media_token_user_id(media_token, upload_url)
                if not viewer_id:
                    raise HTTPException(status_code=401, detail="Yopiq akkaunt kontentini ko'rish uchun ruxsat kerak.")
                _require_user_content_access(conn, owner_id, viewer_id)
    return FileResponse(str(full_path))


app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/styles.css")
def serve_stylesheet():
    return FileResponse(str(FRONTEND_DIR / "styles.css"))


@app.get("/app.js")
def serve_frontend_script():
    return FileResponse(str(FRONTEND_DIR / "app.js"))


@app.get("/favicon.svg")
def serve_favicon():
    return FileResponse(str(FRONTEND_DIR / "favicon.svg"))


@app.get("/")
def serve_index():
    return FileResponse(str(FRONTEND_DIR / "index.html"))


@app.get("/{full_path:path}")
def spa_fallback(full_path: str):
    if full_path.startswith(("api/", "uploads/", "static/", "ws")):
        raise HTTPException(status_code=404, detail="Topilmadi.")
    return FileResponse(str(FRONTEND_DIR / "index.html"))   