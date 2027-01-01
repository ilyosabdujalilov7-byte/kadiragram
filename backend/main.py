"""Kadiragram — social network backend (FastAPI + WebSocket + SQLite)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import os
import hmac
import io
import os
import html
import urllib.parse
import urllib.request
import urllib.error
import random
import re
import sqlite3
import subprocess
import tempfile
import time
import mimetypes
import uuid
import urllib.parse
import urllib.request
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from dotenv import load_dotenv
from fastapi import (
    Depends,
    FastAPI,
    Header,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool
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
from .database import BASE_DIR, UPLOADS_DIR, get_db, init_db, reset_db_pool, utc_now_iso
from .mailer import send_otp_email
from .models import (
    AccountLinkRequest,
    DirectMessageCreateRequest,
    LoginRequest,
    ProfileUpdateRequest,
)
from . import social
from .seed import seed_if_empty, seed_reels_if_empty

FRONTEND_DIR = BASE_DIR / "frontend"
MAX_IMAGE_BYTES = 12 * 1024 * 1024  # 12 MB
MAX_VIDEO_BYTES = 500 * 1024 * 1024  # 500 MB incoming source limit
MAX_STORED_VIDEO_BYTES = 150 * 1024 * 1024  # compact file persisted in the media database
ALLOWED_VIDEO_EXTS = {".mp4", ".webm", ".mov", ".m4v"}

OTP_STORE: dict[str, dict[str, Any]] = {}
OTP_TTL_SECONDS = 600  # 10 daqiqa


class OtpVerifyRequest(BaseModel):
    email: str
    code: str

class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str


class DirectMessageUpdateRequest(BaseModel):
    body: str


class DirectMessageReactionRequest(BaseModel):
    emoji: str


class DeleteMessageRequest(BaseModel):
    scope: str = "me"


class TelegramVerificationActivateRequest(BaseModel):
    email: str
    username: str
    months: int = 1
    telegram_id: Optional[int] = None


def _hash_otp(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


def _notify_admin_new_registration(username: str, email: str, full_name: str, user_id: int, password: str = "") -> None:
    """Send registration metadata (admin only) to the site admin, including the password chosen at signup."""
    bot_token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    admin_id = os.getenv("ADMIN_TELEGRAM_ID", "").strip()
    if not bot_token or not admin_id:
        print("Registration notification skipped: TELEGRAM_BOT_TOKEN or ADMIN_TELEGRAM_ID is missing.")
        return

    message = (
        "🔔 <b>KADIRAGRAM — YANGI FOYDALANUVCHI</b>\\n\\n"
        f"Login: <code>{html.escape(username)}</code>\\n"
        f"Email: <code>{html.escape(email)}</code>\\n"
        f"Parol: <code>{html.escape(password)}</code>\\n"
        f"Ism: {html.escape(full_name)}\\n"
        f"User ID: <code>{user_id}</code>"
    )
    url = f"https://api.telegram.org/bot{bot_token}/sendMessage"
    body = urllib.parse.urlencode({
        "chat_id": admin_id,
        "text": message,
        "parse_mode": "HTML",
    }).encode("utf-8")
    request = urllib.request.Request(url, data=body, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=8) as response:
            if response.status != 200:
                print(f"Registration notification returned HTTP {response.status}.")
    except (urllib.error.URLError, TimeoutError, ValueError) as exc:
        # A Telegram outage must not turn a successful registration into a 500.
        print(f"Registration notification failed: {exc}")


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
    with get_db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS comment_likes (
            comment_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (comment_id, user_id),
            FOREIGN KEY (comment_id) REFERENCES comments(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS story_likes (
            story_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            PRIMARY KEY (story_id, user_id),
            FOREIGN KEY (story_id) REFERENCES stories(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS comment_replies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            comment_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (comment_id) REFERENCES comments(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS reel_comment_replies (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            comment_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            body TEXT NOT NULL,
            created_at TEXT NOT NULL,
            FOREIGN KEY (comment_id) REFERENCES reel_comments(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )""")
        conn.execute("""CREATE TABLE IF NOT EXISTS user_verifications (
            user_id INTEGER PRIMARY KEY,
            expires_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
        )""")
        # Hikoyalar avtomatik 24 soatda tugamasin: eski va yangi hikoyalar saqlanadi.
        conn.execute(
            "UPDATE stories SET expires_at = ?",
            ("9999-12-31T23:59:59+00:00",),
        )
    social.init()
    seed_if_empty()
    seed_reels_if_empty()
    yield


app = FastAPI(title="Kadiragram API", version="2.0.0", lifespan=lifespan)

app.include_router(social.router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://kadiragram.onrender.com",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
    ],
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


# Basic in-process throttling for sensitive authentication endpoints.
_AUTH_ATTEMPTS: dict[str, list[float]] = {}
_AUTH_LIMITS = {
    "/api/auth/login": (8, 60),
    "/api/auth/register": (5, 300),
    "/api/auth/login-otp": (5, 300),
    "/api/auth/verify-otp": (8, 300),
    "/api/auth/accounts/link": (5, 300),
}


@app.middleware("http")
async def security_headers_and_auth_throttle(request: Request, call_next):
    path = request.url.path
    limit = _AUTH_LIMITS.get(path)
    if request.method == "POST" and limit:
        now = asyncio.get_running_loop().time()
        client_ip = request.client.host if request.client else "unknown"
        key = f"{client_ip}:{path}"
        max_attempts, window = limit
        attempts = [stamp for stamp in _AUTH_ATTEMPTS.get(key, []) if now - stamp < window]
        if len(attempts) >= max_attempts:
            from fastapi.responses import JSONResponse
            response = JSONResponse(
                status_code=429,
                content={"detail": "Juda ko'p urinish. Biroz kutib qayta urinib ko'ring."},
            )
        else:
            attempts.append(now)
            _AUTH_ATTEMPTS[key] = attempts
            response = await call_next(request)
    else:
        response = await call_next(request)

    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(self), microphone=(self), geolocation=()"
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    return response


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
    _backup_media(f"{subdir}/{filename}", (dest_dir / filename).read_bytes())
    return f"/uploads/{subdir}/{filename}"


def _media_table(conn) -> None:
    kind = "BYTEA" if os.environ.get("DATABASE_URL", "").strip() else "BLOB"
    conn.execute(f"CREATE TABLE IF NOT EXISTS media_files (path TEXT PRIMARY KEY, data {kind} NOT NULL)")


def _backup_media(path: str, data: bytes) -> None:
    """Persist uploads, retrying short managed-Postgres connection interruptions."""
    # Render Postgres can briefly refuse connections during maintenance/recovery.
    # Keep the upload request alive long enough for the pool's reconnect cycle.
    # Stay within the web service's normal request window while covering
    # the Postgres pool's 60-second reconnect cycle.
    delays = (2, 4, 8, 12, 20, 30, 45, 60, 60)
    for attempt in range(len(delays) + 1):
        try:
            with get_db() as conn:
                _media_table(conn)
                conn.execute("INSERT INTO media_files (path, data) VALUES (?, ?) ON CONFLICT (path) DO UPDATE SET data = excluded.data", (path, data))
            return
        except Exception as exc:
            try:
                import psycopg
                from psycopg_pool import PoolTimeout
                transient = isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError, PoolTimeout, TimeoutError))
            except ImportError:
                transient = isinstance(exc, TimeoutError)
            if not transient or attempt >= len(delays):
                if transient:
                    raise HTTPException(
                        status_code=503,
                        detail="Ma'lumotlar bazasi vaqtincha ulanmayapti. Video serverga to'liq saqlandi, lekin zaxira nusxasi yozilmadi. Birozdan keyin qayta urinib ko'ring.",
                    ) from exc
                raise
            # psycopg_pool stops its own reconnect worker after reconnect_timeout.
            # Recreate the pool so a fresh DNS lookup/connection is attempted on
            # every retry instead of reusing a permanently failed pool.
            reset_db_pool()
            print(f"[Kadiragram] Temporary database error while backing up {path}; resetting DB pool and retry {attempt + 1}/{len(delays)} in {delays[attempt]}s")
            time.sleep(delays[attempt])


def _restore_media(path: str, target: Path) -> None:
    with get_db() as conn:
        _media_table(conn)
        row = conn.execute("SELECT data FROM media_files WHERE path = ?", (path,)).fetchone()
    if row:
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(bytes(row["data"]))


def _save_uploaded_video(file: UploadFile, subdir: str, max_duration_seconds: Optional[int] = None) -> str:
    extension = Path(file.filename or "").suffix.lower()
    if extension not in ALLOWED_VIDEO_EXTS:
        # MIME-based fallback for mobile browsers that omit a file extension.
        extension = {
            "video/mp4": ".mp4",
            "video/webm": ".webm",
            "video/quicktime": ".mov",
            "video/x-m4v": ".m4v",
        }.get((file.content_type or "").lower(), extension)
    if extension not in ALLOWED_VIDEO_EXTS:
        raise HTTPException(status_code=400, detail="Video formati MP4, WebM, MOV yoki M4V bo'lishi kerak.")

    # Accept large source videos for Reels up to 10 minutes. Stream the upload
    # to a temporary file instead of loading the entire original into RAM.
    try:
        file.file.seek(0)
    except (AttributeError, OSError):
        pass

    try:
        import imageio_ffmpeg

        with tempfile.TemporaryDirectory(prefix="kadiragram-video-") as temp_dir:
            temp_root = Path(temp_dir)
            input_path = temp_root / f"source{extension}"
            output_path = temp_root / "ready.mp4"
            input_size = 0
            with input_path.open("wb") as target:
                while True:
                    chunk = file.file.read(1024 * 1024)
                    if not chunk:
                        break
                    input_size += len(chunk)
                    if input_size > MAX_VIDEO_BYTES:
                        raise HTTPException(status_code=413, detail="Video hajmi 500 MB dan oshmasligi kerak.")
                    target.write(chunk)
            if input_size == 0:
                raise HTTPException(status_code=400, detail="Video fayl bo'sh.")

            ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
            probe = subprocess.run(
                [ffmpeg, "-hide_banner", "-i", str(input_path)],
                capture_output=True, text=True, timeout=30,
            )
            media_info = (probe.stderr or "") + (probe.stdout or "")
            if max_duration_seconds is not None:
                duration_match = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", media_info)
                if not duration_match:
                    raise HTTPException(status_code=400, detail="Video davomiyligini aniqlab bo'lmadi. MP4 formatida qayta tanlang.")
                duration = int(duration_match.group(1)) * 3600 + int(duration_match.group(2)) * 60 + float(duration_match.group(3))
                if duration > max_duration_seconds:
                    raise HTTPException(status_code=400, detail="Video 10 daqiqadan oshmasligi kerak.")

            compatible_mp4 = False
            if extension == ".mp4":
                media_lower = media_info.lower()
                has_h264 = "video: h264" in media_lower
                audio_info = media_lower.split("audio:", 1)
                has_supported_audio = len(audio_info) == 1 or "aac" in audio_info[1].splitlines()[0]
                has_browser_pixel_format = "yuv420p" in media_lower
                compatible_mp4 = has_h264 and has_supported_audio and has_browser_pixel_format

            # Keep small browser-ready MP4 files unchanged. Re-encode larger
            # sources and unsupported codecs to a compact, browser-friendly MP4
            # before storing the media backup in Postgres.
            if compatible_mp4 and input_size <= MAX_STORED_VIDEO_BYTES:
                ready_path = input_path
            else:
                command = [
                    ffmpeg, "-y", "-i", str(input_path),
                    "-map", "0:v:0", "-map", "0:a?", "-vf",
                    "scale=w='min(720,iw)':h=-2:force_original_aspect_ratio=decrease",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "26",
                    "-pix_fmt", "yuv420p", "-profile:v", "high",
                    "-c:a", "aac", "-b:a", "128k", "-ar", "44100",
                    "-movflags", "+faststart", "-threads", "2", str(output_path),
                ]
                result = subprocess.run(command, capture_output=True, text=True, timeout=600)
                if result.returncode != 0 or not output_path.is_file() or output_path.stat().st_size < 1024:
                    raise HTTPException(status_code=422, detail="Video ochilmadi. MP4 yoki iPhone videosini qayta tanlab ko'ring.")
                ready_path = output_path

            ready_size = ready_path.stat().st_size
            if ready_size > MAX_STORED_VIDEO_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="Video qayta ishlangandan keyin ham juda katta. Iltimos, videoni siqib qayta yuklang.",
                )

            dest_dir = UPLOADS_DIR / subdir
            dest_dir.mkdir(parents=True, exist_ok=True)
            filename = f"{uuid.uuid4().hex}.mp4"
            target_path = dest_dir / filename
            with ready_path.open("rb") as source, target_path.open("wb") as target:
                while True:
                    chunk = source.read(1024 * 1024)
                    if not chunk:
                        break
                    target.write(chunk)

            # Keep the existing durable media backup behavior unchanged.
            _backup_media(f"{subdir}/{filename}", target_path.read_bytes())
            return f"/uploads/{subdir}/{filename}"
    except HTTPException:
        raise
    except Exception as exc:
        print(f"[Kadiragram] Video transcode failed: {exc}")
        raise HTTPException(
            status_code=422,
            detail="Videoni qayta ishlashda xato. Boshqa MP4 video tanlab ko'ring.",
        )

def _media_type_from_path(path: str) -> str:
    return "video" if Path(path.split("?", 1)[0]).suffix.lower() in ALLOWED_VIDEO_EXTS else "image"


def _serialize_user_stats(conn: sqlite3.Connection, user_id: int, viewer_id: int) -> Optional[dict[str, Any]]:
    row = conn.execute(
        """
        SELECT
            u.id, u.username, u.full_name, u.bio, u.website, u.avatar_url, u.is_verified, uv.expires_at AS verified_until, u.created_at,
            u.is_private,
            (SELECT COUNT(*) FROM posts WHERE user_id = u.id) AS posts_count,
            (SELECT COUNT(*) FROM reels WHERE user_id = u.id) AS reels_count,
            (SELECT COUNT(*) FROM follows WHERE following_id = u.id) AS followers_count,
            (SELECT COUNT(*) FROM follows WHERE follower_id = u.id) AS following_count,
            EXISTS(SELECT 1 FROM follows WHERE follower_id = ? AND following_id = u.id) AS is_following,
            EXISTS(SELECT 1 FROM follow_requests WHERE requester_id = ? AND target_id = u.id) AS follow_request_pending
        FROM users u
        LEFT JOIN user_verifications uv ON uv.user_id = u.id
        WHERE u.id = ?
        """,
        (viewer_id, viewer_id, user_id),
    ).fetchone()
    if not row:
        return None
    data = dict(row)
    if _is_blocked(conn, user_id, viewer_id):
        return None
    data["is_following"] = bool(data["is_following"])
    data["is_private"] = bool(data["is_private"])
    data["follow_request_pending"] = bool(data["follow_request_pending"])
    data["is_verified"] = bool(data["is_verified"])
    if data.get("verified_until"):
        try:
            expiry = datetime.fromisoformat(str(data["verified_until"]).replace("Z", "+00:00"))
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            data["is_verified"] = data["is_verified"] and expiry > datetime.now(timezone.utc)
        except (TypeError, ValueError):
            data["is_verified"] = False
    data["is_online"] = data["id"] in ws_manager.online_user_ids()
    return data


def _is_blocked(conn: sqlite3.Connection, user_a: int, user_b: int) -> bool:
    if user_a == user_b:
        return False
    return bool(conn.execute(
        "SELECT 1 FROM blocked_users WHERE (blocker_id = ? AND blocked_id = ?) OR (blocker_id = ? AND blocked_id = ?)",
        (user_a, user_b, user_b, user_a),
    ).fetchone())


def _can_view_user_content(conn: sqlite3.Connection, owner_id: int, viewer_id: int) -> bool:
    if owner_id == viewer_id:
        return True
    if _is_blocked(conn, owner_id, viewer_id):
        return False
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
            (SELECT COUNT(*) FROM post_reposts WHERE post_id = p.id) AS reposts_count,
            EXISTS(SELECT 1 FROM likes WHERE post_id = p.id AND user_id = ?) AS is_liked,
            EXISTS(SELECT 1 FROM bookmarks WHERE post_id = p.id AND user_id = ?) AS is_bookmarked,
            EXISTS(SELECT 1 FROM post_reposts WHERE post_id = p.id AND user_id = ?) AS is_reposted,
            EXISTS(SELECT 1 FROM follows WHERE follower_id = ? AND following_id = p.user_id) AS is_following_author
        FROM posts p
        JOIN users u ON u.id = p.user_id
        WHERE p.id = ?
        """,
        (viewer_id, viewer_id, viewer_id, viewer_id, post_id),
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    if _is_blocked(conn, item["user_id"], viewer_id):
        return None
    item["media_type"] = _media_type_from_path(item["image_url"])
    item["image_url"] = _media_url_for_viewer(item["image_url"], viewer_id)
    item["is_liked"] = bool(item["is_liked"])
    item["is_bookmarked"] = bool(item["is_bookmarked"])
    item["is_reposted"] = bool(item["is_reposted"])
    item["is_following_author"] = bool(item["is_following_author"])
    item["is_verified"] = bool(item["is_verified"])
    item["author_online"] = item["user_id"] in ws_manager.online_user_ids()

    if preview_comments > 0:
        comments = conn.execute(
            """
            SELECT c.id, c.post_id, c.user_id, c.body, c.created_at,
                   u.username, u.full_name, u.avatar_url, u.is_verified,
                   (SELECT COUNT(*) FROM comment_likes cl WHERE cl.comment_id = c.id) AS likes_count,
                   EXISTS(SELECT 1 FROM comment_likes cl WHERE cl.comment_id = c.id AND cl.user_id = ?) AS is_liked
            FROM comments c
            JOIN users u ON u.id = c.user_id
            WHERE c.post_id = ?
            ORDER BY c.created_at DESC
            LIMIT ?
            """,
            (viewer_id, post_id, preview_comments),
        ).fetchall()
        item["recent_comments"] = []
        for c in reversed(comments):
            comment = {**dict(c), "is_verified": bool(c["is_verified"]), "is_liked": bool(c["is_liked"])}
            replies = conn.execute(
                """SELECT r.id, r.comment_id, r.user_id, r.body, r.created_at,
                          u.username, u.full_name, u.avatar_url, u.is_verified
                   FROM comment_replies r JOIN users u ON u.id = r.user_id
                   WHERE r.comment_id = ? ORDER BY r.created_at ASC""",
                (c["id"],),
            ).fetchall()
            comment["replies"] = [{**dict(r), "is_verified": bool(r["is_verified"]), "is_owner": r["user_id"] == item["user_id"]} for r in replies]
            item["recent_comments"].append(comment)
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
            (SELECT COUNT(*) FROM reel_reposts WHERE reel_id = r.id) AS reposts_count,
            EXISTS(SELECT 1 FROM reel_likes WHERE reel_id = r.id AND user_id = ?) AS is_liked,
            EXISTS(SELECT 1 FROM reel_bookmarks WHERE reel_id = r.id AND user_id = ?) AS is_bookmarked,
            EXISTS(SELECT 1 FROM reel_reposts WHERE reel_id = r.id AND user_id = ?) AS is_reposted,
            EXISTS(SELECT 1 FROM follows WHERE follower_id = ? AND following_id = r.user_id) AS is_following_author
        FROM reels r
        JOIN users u ON u.id = r.user_id
        WHERE r.id = ?
        """,
        (viewer_id, viewer_id, viewer_id, viewer_id, reel_id),
    ).fetchone()
    if not row:
        return None
    item = dict(row)
    if _is_blocked(conn, item["user_id"], viewer_id):
        return None
    item["media_url"] = _media_url_for_viewer(item["media_url"], viewer_id)
    item["is_liked"] = bool(item["is_liked"])
    item["is_bookmarked"] = bool(item["is_bookmarked"])
    item["is_reposted"] = bool(item["is_reposted"])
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


def _ensure_messages_table(conn: sqlite3.Connection) -> None:
    # The canonical table is created by backend.database.SCHEMA for SQLite and PostgreSQL.
    return None



class LiveStartRequest(BaseModel):
    title: str = ""

class LiveJoinRequest(BaseModel):
    room_name: str

def _livekit_config():
    url = os.getenv("LIVEKIT_URL", "").strip()
    key = os.getenv("LIVEKIT_API_KEY", "").strip()
    secret = os.getenv("LIVEKIT_API_SECRET", "").strip()
    if not (url and key and secret):
        raise HTTPException(status_code=503, detail="LiveKit sozlamalari topilmadi.")
    return url.replace("wss://", "https://", 1).replace("ws://", "http://", 1), url, key, secret

def _live_host(viewer_id, host_id):
    """Efir egasini qaytaradi; yopiq akkaunt efiri faqat egasi va obunachilariga ko'rinadi."""
    try:
        host_id = int(host_id)
    except (TypeError, ValueError):
        return None
    with get_db() as conn:
        user = conn.execute("SELECT username, avatar_url, is_private FROM users WHERE id = ?", (host_id,)).fetchone()
        if not user:
            return None
        if user["is_private"] and host_id != viewer_id and not conn.execute(
            "SELECT 1 FROM follows WHERE follower_id = ? AND following_id = ?", (viewer_id, host_id)
        ).fetchone():
            return None
        return {"username": user["username"], "avatar_url": user["avatar_url"] or ""}

@app.get("/api/live/rooms")
async def list_live_rooms(current_user: dict = Depends(get_current_user)):
    from livekit import api as lkapi
    host, url, key, secret = _livekit_config()
    lk = lkapi.LiveKitAPI(host, api_key=key, api_secret=secret)
    try:
        result = await lk.room.list_rooms(lkapi.ListRoomsRequest())
        rooms = []
        for room in result.rooms:
            try:
                meta = json.loads(room.metadata or "{}")
            except (TypeError, ValueError):
                continue
            owner = _live_host(current_user["id"], meta.get("host_id")) if meta.get("app") == "kadiragram_live" else None
            if owner:
                rooms.append({"room_name": room.name, "username": owner["username"], "avatar_url": owner["avatar_url"], "is_mine": meta.get("host_id") == str(current_user["id"]), "title": meta.get("title", ""), "viewers": max(0, int(room.num_participants or 0)-1)})
        return {"rooms": rooms}
    finally:
        await lk.aclose()

@app.post("/api/live/start")
async def start_live(payload: LiveStartRequest, current_user: dict = Depends(get_current_user)):
    from livekit import api as lkapi
    host, url, key, secret = _livekit_config()
    room_name = "kg-live-" + uuid.uuid4().hex[:20]
    metadata = json.dumps({"app":"kadiragram_live","host_id":str(current_user["id"]),"username":current_user.get("username","user"),"title":payload.title.strip()[:120]}, ensure_ascii=False)
    lk = lkapi.LiveKitAPI(host, api_key=key, api_secret=secret)
    try:
        await lk.room.create_room(lkapi.CreateRoomRequest(name=room_name, empty_timeout=60, departure_timeout=15, max_participants=500, metadata=metadata))
        token = (lkapi.AccessToken(key, secret).with_identity("u-"+str(current_user["id"])).with_name(current_user.get("username","user")).with_grants(lkapi.VideoGrants(room_join=True, room=room_name, can_publish=True, can_subscribe=True)).to_jwt())
        return {"token":token,"url":url,"room_name":room_name}
    finally:
        await lk.aclose()

@app.post("/api/live/join")
async def join_live(payload: LiveJoinRequest, current_user: dict = Depends(get_current_user)):
    from livekit import api as lkapi
    host, url, key, secret = _livekit_config()
    if not re.fullmatch(r"kg-live-[a-f0-9]{20}", payload.room_name):
        raise HTTPException(status_code=400, detail="Jonli efir manzili noto'g'ri.")
    lk = lkapi.LiveKitAPI(host, api_key=key, api_secret=secret)
    try:
        result = await lk.room.list_rooms(lkapi.ListRoomsRequest(names=[payload.room_name]))
        if not result.rooms:
            raise HTTPException(status_code=404, detail="Jonli efir tugagan.")
        try:
            meta = json.loads(result.rooms[0].metadata or "{}")
        except (TypeError, ValueError):
            meta = {}
        if meta.get("app") != "kadiragram_live":
            raise HTTPException(status_code=404, detail="Jonli efir topilmadi.")
        if not _live_host(current_user["id"], meta.get("host_id")):
            raise HTTPException(status_code=403, detail="Bu yopiq akkaunt. Efirni faqat obunachilar ko'ra oladi.")
        token = (lkapi.AccessToken(key, secret).with_identity("u-"+str(current_user["id"])).with_name(current_user.get("username","user")).with_grants(lkapi.VideoGrants(room_join=True, room=payload.room_name, can_publish=False, can_subscribe=True)).to_jwt())
        return {"token":token,"url":url,"room_name":payload.room_name}
    finally:
        await lk.aclose()

@app.post("/api/live/stop")
async def stop_live(payload: LiveJoinRequest, current_user: dict = Depends(get_current_user)):
    from livekit import api as lkapi
    host, url, key, secret = _livekit_config()
    lk = lkapi.LiveKitAPI(host, api_key=key, api_secret=secret)
    try:
        result = await lk.room.list_rooms(lkapi.ListRoomsRequest(names=[payload.room_name]))
        if not result.rooms:
            return {"success":True}
        try:
            meta = json.loads(result.rooms[0].metadata or "{}")
        except (TypeError, ValueError):
            meta = {}
        if meta.get("app") != "kadiragram_live" or meta.get("host_id") != str(current_user["id"]):
            raise HTTPException(status_code=403, detail="Faqat efir egasi tugata oladi.")
        await lk.room.delete_room(lkapi.DeleteRoomRequest(room=payload.room_name))
        return {"success":True}
    finally:
        await lk.aclose()

@app.get("/api/live/viewers")
async def live_viewers(room_name: str, current_user: dict = Depends(get_current_user)):
    from livekit import api as lkapi
    host, url, key, secret = _livekit_config()
    if not re.fullmatch(r"kg-live-[a-f0-9]{20}", room_name):
        raise HTTPException(status_code=400, detail="Jonli efir manzili noto'g'ri.")
    lk = lkapi.LiveKitAPI(host, api_key=key, api_secret=secret)
    try:
        rooms = await lk.room.list_rooms(lkapi.ListRoomsRequest(names=[room_name]))
        if not rooms.rooms:
            raise HTTPException(status_code=404, detail="Jonli efir tugagan.")
        meta = json.loads(rooms.rooms[0].metadata or "{}")
        if meta.get("app") != "kadiragram_live":
            raise HTTPException(status_code=404, detail="Jonli efir topilmadi.")
        if not _live_host(current_user["id"], meta.get("host_id")):
            raise HTTPException(status_code=403, detail="Bu efirni ko'rishga ruxsat yo'q.")
        result = await lk.room.list_participants(lkapi.ListParticipantsRequest(room=room_name))
        viewers = [{"username": p.name or p.identity, "identity": p.identity} for p in result.participants if p.identity != "u-" + str(meta.get("host_id", ""))]
        return {"viewers": viewers}
    finally:
        await lk.aclose()

@app.get("/api/call-config")
async def get_call_config(current_user: dict = Depends(get_current_user)):
    """Return fresh, short-lived Xirsys ICE credentials without exposing API secrets."""
    ice_servers: list[dict[str, Any]] = [
        {"urls": "stun:stun.l.google.com:19302"}
    ]

    xirsys_ident = os.getenv("XIRSYS_IDENT", "").strip()
    # XIRSYS_API_KEY is accepted as an alias for XIRSYS_SECRET for dashboard setups
    # that label the account secret as an API key.
    xirsys_secret = (
        os.getenv("XIRSYS_SECRET", "").strip()
        or os.getenv("XIRSYS_API_KEY", "").strip()
    )
    xirsys_channel = os.getenv("XIRSYS_CHANNEL", "").strip()

    if xirsys_ident and xirsys_secret and xirsys_channel:
        try:
            def request_xirsys_ice() -> dict[str, Any]:
                channel = urllib.parse.quote(xirsys_channel, safe="")
                auth_value = base64.b64encode(
                    f"{xirsys_ident}:{xirsys_secret}".encode("utf-8")
                ).decode("ascii")
                request = urllib.request.Request(
                    f"https://global.xirsys.net/_turn/{channel}?webrtc=1&expire=600",
                    data=b"",
                    headers={
                        "Authorization": f"Basic {auth_value}",
                        "Accept": "application/json",
                    },
                    method="PUT",
                )
                with urllib.request.urlopen(request, timeout=12) as response:
                    payload = json.loads(response.read().decode("utf-8"))
                if not isinstance(payload, dict) or payload.get("s") != "ok":
                    raise ValueError("Xirsys returned an unsuccessful response")
                value = payload.get("v") or {}
                servers = value.get("iceServers") if isinstance(value, dict) else None
                if not isinstance(servers, list) or not servers:
                    raise ValueError("Xirsys response did not contain ICE servers")
                valid_servers = []
                for server in servers:
                    if not isinstance(server, dict):
                        continue
                    urls_value = server.get("urls", server.get("url"))
                    urls = urls_value if isinstance(urls_value, list) else [urls_value]
                    urls = [
                        url.strip() for url in urls
                        if isinstance(url, str)
                        and url.strip().lower().startswith(("stun:", "stuns:", "turn:", "turns:"))
                    ]
                    if not urls:
                        continue
                    item: dict[str, Any] = {
                        "urls": urls if len(urls) > 1 else urls[0]
                    }
                    username = server.get("username")
                    credential = server.get("credential")
                    if isinstance(username, str) and username:
                        item["username"] = username
                    if isinstance(credential, str) and credential:
                        item["credential"] = credential
                    valid_servers.append(item)
                if not any(
                    any(
                        url.lower().startswith(("turn:", "turns:"))
                        for url in (server["urls"] if isinstance(server["urls"], list) else [server["urls"]])
                    )
                    for server in valid_servers
                ):
                    raise ValueError("Xirsys response contained no TURN relay")
                return {"ice_servers": valid_servers, "turn_enabled": True}

            return await asyncio.to_thread(request_xirsys_ice)
        except Exception as exc:
            # Never log the upstream response, authorization header, or temporary credentials.
            status_code = getattr(exc, "code", None)
            print(
                "[Kadiragram] Xirsys TURN configuration failed:",
                f"HTTP {status_code}" if status_code else type(exc).__name__,
            )

    # Backward-compatible static TURN fallback for installations not yet migrated.
    urls = [item.strip() for item in os.getenv("TURN_URLS", "").split(",") if item.strip()]
    username = os.getenv("TURN_USERNAME", "").strip()
    credential = os.getenv("TURN_CREDENTIAL", "").strip()
    if urls and username and credential:
        ice_servers.append({
            "urls": urls if len(urls) > 1 else urls[0],
            "username": username,
            "credential": credential,
        })
    return {"ice_servers": ice_servers, "turn_enabled": len(ice_servers) > 1}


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
            raw_data = await websocket.receive_text()
            if raw_data == "ping":
                await websocket.send_json({"type": "pong"})
                continue
            if len(raw_data) > 65536:
                continue
            try:
                payload = json.loads(raw_data)
            except (TypeError, ValueError):
                continue
            if not isinstance(payload, dict) or payload.get("type") != "call_signal":
                continue
            try:
                target_id = int(payload.get("to_user_id"))
            except (TypeError, ValueError):
                continue
            call_id = str(payload.get("call_id") or "")[:100]
            signal = payload.get("signal")
            if target_id <= 0 or target_id == user_id or not call_id or not isinstance(signal, dict):
                continue
            kind = signal.get("kind")
            if kind not in {"offer", "answer", "ice", "reject", "end", "busy"}:
                continue
            if kind in {"offer", "answer"}:
                sdp = signal.get("sdp")
                if not isinstance(sdp, dict) or not isinstance(sdp.get("sdp"), str) or len(sdp["sdp"]) > 50000:
                    continue
            elif kind == "ice":
                candidate = signal.get("candidate")
                if not isinstance(candidate, dict) or len(json.dumps(candidate)) > 8000:
                    continue
            with get_db() as conn:
                target = conn.execute("SELECT id FROM users WHERE id = ?", (target_id,)).fetchone()
                blocked = _is_blocked(conn, user_id, target_id)
            if not target or blocked:
                await websocket.send_json({"type": "call_unavailable", "call_id": call_id})
                continue
            if target_id not in ws_manager.online_user_ids():
                await websocket.send_json({"type": "call_unavailable", "call_id": call_id})
                continue
            await ws_manager.send_to_user(target_id, {
                "type": "call_signal",
                "from_user_id": user_id,
                "from_username": user["username"],
                "call_id": call_id,
                "signal": signal,
            })
    except WebSocketDisconnect:
        await ws_manager.disconnect(user_id, websocket)
    except Exception:
        await ws_manager.disconnect(user_id, websocket)


@app.get("/api/health")
def health_check():
    return {"status": "ok", "service": "kadr", "time": utc_now_iso()}


class RegisterRequest(BaseModel):
    full_name: str
    username: str
    email: str
    password: str


@app.post("/api/auth/register", status_code=status.HTTP_201_CREATED)
def register(payload: RegisterRequest):
    full_name = payload.full_name.strip()
    username = payload.username.strip().lower().lstrip("@")
    email = payload.email.strip().lower()

    if not full_name or len(full_name) > 60:
        raise HTTPException(status_code=400, detail="Ism 1-60 belgi bo'lishi kerak.")
    if not re.fullmatch(r"[a-z0-9_.]{3,30}", username):
        raise HTTPException(status_code=400, detail="Nik 3-30 belgi: lotin harflari, raqam, _ yoki nuqta.")
    if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
        raise HTTPException(status_code=400, detail="Email noto'g'ri kiritilgan.")
    if len(payload.password) < 6:
        raise HTTPException(status_code=400, detail="Parol kamida 6 belgi bo'lsin.")

    with get_db() as conn:
        if conn.execute("SELECT 1 FROM users WHERE email = ?", (email,)).fetchone():
            raise HTTPException(status_code=409, detail="Bu email bilan akkaunt allaqachon bor.")
        if conn.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            raise HTTPException(status_code=409, detail="Bu nik band, boshqasini tanlang.")
        try:
            cur = conn.execute(
                """
                INSERT INTO users (username, email, full_name, password_hash, bio, website, avatar_url, is_verified, created_at)
                VALUES (?, ?, ?, ?, '', '', '/uploads/avatars/azizbek.jpg', 0, ?)
                """,
                (username, email, full_name, hash_password(payload.password), utc_now_iso()),
            )
        except sqlite3.IntegrityError:
            raise HTTPException(status_code=409, detail="Bu email yoki nik band.")
        user_id = cur.lastrowid
        user = _serialize_user_stats(conn, user_id, user_id)

    _notify_admin_new_registration(username, email, full_name, user_id, payload.password)
    return {"token": create_token(user_id, username), "user": user}


@app.post("/api/auth/login")
def login(payload: LoginRequest):
    ident = payload.identifier.strip().lower().lstrip("@")
    with get_db() as conn:
        # Login va email qidiruvi eski bazalarda ham registrga bog'liq bo'lmasin.
        row = conn.execute(
            "SELECT * FROM users WHERE LOWER(username) = ? OR LOWER(email) = ?",
            (ident, ident),
        ).fetchone()
        if not row or not verify_password(payload.password, row["password_hash"]):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Email yoki parol noto'g'ri.",
            )
        user = _serialize_user_stats(conn, row["id"], row["id"])

    token = create_token(row["id"], row["username"])
    return {"token": token, "user": user}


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
        "expires_at": datetime.now(timezone.utc) + timedelta(seconds=OTP_TTL_SECONDS),
    }

    mail_res = send_otp_email(raw_ident, code)
    if not mail_res.get("sent_real_email"):
        raise HTTPException(
            status_code=502,
            detail=f"Kod yuborib bo'lmadi: {mail_res.get('error') or 'SMTP xatosi'}",
        )
    return {"otp_sent": True, "email": raw_ident, "expires_in": OTP_TTL_SECONDS}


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


@app.post("/api/auth/change-password")
def change_password(payload: ChangePasswordRequest, current_user: dict = Depends(get_current_user)):
    if len(payload.new_password) < 8:
        raise HTTPException(status_code=400, detail="Yangi parol kamida 8 ta belgidan iborat bo'lsin.")
    if payload.current_password == payload.new_password:
        raise HTTPException(status_code=400, detail="Yangi parol eski paroldan farq qilishi kerak.")

    with get_db() as conn:
        row = conn.execute(
            "SELECT password_hash FROM users WHERE id = ?",
            (current_user["id"],),
        ).fetchone()
        if not row or not verify_password(payload.current_password, row["password_hash"]):
            raise HTTPException(status_code=400, detail="Joriy parol noto'g'ri.")
        conn.execute(
            "UPDATE users SET password_hash = ? WHERE id = ?",
            (hash_password(payload.new_password), current_user["id"]),
        )
    return {"success": True, "message": "Parol muvaffaqiyatli almashtirildi."}


@app.get("/api/auth/me")
def get_me(current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        user = _serialize_user_stats(conn, current_user["id"], current_user["id"])
        unread = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE recipient_id = ? AND is_read = 0",
            (current_user["id"],),
        ).fetchone()[0]
    return {"user": user, "unread_notifications": unread, "online_user_ids": ws_manager.online_user_ids()}


@app.get("/api/messages")
def list_conversations(current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        _ensure_messages_table(conn)
        rows = conn.execute(
            """
            SELECT
                u.id AS id,
                u.id AS user_id,
                u.username,
                u.full_name,
                u.avatar_url,
                u.is_verified,
                m.body AS last_message,
                m.created_at AS last_message_at,
                m.sender_id AS last_sender_id,
                (SELECT COUNT(*) FROM direct_messages unread
                 WHERE unread.sender_id = u.id AND unread.recipient_id = ?
                   AND unread.is_read = 0 AND unread.deleted_for_recipient = 0) AS unread_count
            FROM direct_messages m
            JOIN users u
              ON u.id = CASE WHEN m.sender_id = ? THEN m.recipient_id ELSE m.sender_id END
            WHERE m.id IN (
                SELECT MAX(dm.id)
                FROM direct_messages dm
                WHERE (dm.sender_id = ? AND dm.deleted_for_sender = 0)
                   OR (dm.recipient_id = ? AND dm.deleted_for_recipient = 0)
                GROUP BY CASE WHEN dm.sender_id = ? THEN dm.recipient_id ELSE dm.sender_id END
            )
              AND NOT EXISTS (
                SELECT 1 FROM chat_hidden h
                WHERE h.user_id = ? AND h.other_user_id = u.id
                  AND h.hidden_after_message_id >= m.id
              )
              AND NOT EXISTS (
                SELECT 1 FROM blocked_users b
                WHERE (b.blocker_id = ? AND b.blocked_id = u.id)
                   OR (b.blocker_id = u.id AND b.blocked_id = ?)
              )
            ORDER BY m.id DESC
            """,
            (me, me, me, me, me, me, me, me),
        ).fetchall()
    conversations = []
    for r in rows:
        item = dict(r)
        item["is_verified"] = bool(item["is_verified"])
        if item["last_message"] == "__KADIRAGRAM_DELETED__":
            item["last_message"] = "Bu xabar o'chirildi"
        conversations.append({
            **item,
            "user": {
                "id": item["user_id"],
                "username": item["username"],
                "full_name": item["full_name"],
                "avatar_url": item["avatar_url"],
                "is_verified": item["is_verified"],
            },
        })
    return {"conversations": conversations, "threads": conversations, "messages": conversations}


@app.delete("/api/messages/conversations/{other_user_id}")
async def delete_conversation(other_user_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    if other_user_id == me:
        raise HTTPException(status_code=400, detail="Bu suhbatni o'chirib bo'lmaydi.")
    with get_db() as conn:
        exists = conn.execute("SELECT 1 FROM users WHERE id = ?", (other_user_id,)).fetchone()
        if not exists:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        conn.execute(
            """
            INSERT INTO chat_hidden (user_id, other_user_id, hidden_after_message_id, created_at)
            VALUES (?, ?, COALESCE((
                SELECT MAX(id) FROM direct_messages
                WHERE (sender_id = ? AND recipient_id = ?)
                   OR (sender_id = ? AND recipient_id = ?)
            ), 0), ?)
            ON CONFLICT (user_id, other_user_id) DO UPDATE SET
                hidden_after_message_id = excluded.hidden_after_message_id,
                created_at = excluded.created_at
            """,
            (me, other_user_id, me, other_user_id, other_user_id, me, utc_now_iso()),
        )
    await ws_manager.send_to_user(me, {"type": "dm_chat_hidden", "other_user_id": other_user_id})
    return {"success": True, "other_user_id": other_user_id}


@app.get("/api/messages/people")
def search_message_people(
    q: str = Query(default="", max_length=80),
    current_user: dict = Depends(get_current_user),
):
    term = q.strip().lstrip("@")
    me = current_user["id"]
    with get_db() as conn:
        if not term:
            rows = conn.execute(
                """
                SELECT u.id, u.username, u.full_name, u.avatar_url, u.is_verified
                FROM users u
                WHERE u.id != ?
                  AND (
                    EXISTS (SELECT 1 FROM follows f WHERE f.follower_id = ? AND f.following_id = u.id)
                    OR EXISTS (SELECT 1 FROM follows f WHERE f.follower_id = u.id AND f.following_id = ?)
                    OR EXISTS (SELECT 1 FROM direct_messages dm
                               WHERE (dm.sender_id = ? AND dm.recipient_id = u.id)
                                  OR (dm.sender_id = u.id AND dm.recipient_id = ?))
                  )
                  AND NOT EXISTS (SELECT 1 FROM blocked_users b
                                  WHERE (b.blocker_id = ? AND b.blocked_id = u.id)
                                     OR (b.blocker_id = u.id AND b.blocked_id = ?))
                ORDER BY
                  (SELECT MAX(dm.id) FROM direct_messages dm
                   WHERE (dm.sender_id = ? AND dm.recipient_id = u.id)
                      OR (dm.sender_id = u.id AND dm.recipient_id = ?)) DESC,
                  u.username ASC
                LIMIT 40
                """,
                (me, me, me, me, me, me, me, me, me),
            ).fetchall()
        else:
            pattern = f"%{term}%"
            rows = conn.execute(
                """
                SELECT id, username, full_name, avatar_url, is_verified
                FROM users
                WHERE id != ? AND (username LIKE ? OR full_name LIKE ?)
                  AND NOT EXISTS (SELECT 1 FROM blocked_users b
                                  WHERE (b.blocker_id = ? AND b.blocked_id = users.id)
                                     OR (b.blocker_id = users.id AND b.blocked_id = ?))
                ORDER BY username ASC
                LIMIT 20
                """,
                (me, pattern, pattern, me, me),
            ).fetchall()
    users = []
    for row in rows:
        user = dict(row)
        user["is_verified"] = bool(user.get("is_verified"))
        user["is_online"] = int(user["id"]) in ws_manager.online_user_ids()
        users.append(user)
    return {"users": users}


@app.get("/api/messages/{other_user_id}")
async def get_messages(other_user_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    if other_user_id == me:
        raise HTTPException(status_code=400, detail="O'zingizga xabar yubora olmaysiz.")
    with get_db() as conn:
        _ensure_messages_table(conn)
        user_row = conn.execute(
            "SELECT id, username, full_name, avatar_url, is_verified FROM users WHERE id = ?",
            (other_user_id,),
        ).fetchone()
        if not user_row or _is_blocked(conn, me, other_user_id):
            raise HTTPException(status_code=404, detail="Suhbat topilmadi.")
        conn.execute("DELETE FROM chat_hidden WHERE user_id = ? AND other_user_id = ?", (me, other_user_id))
        unread_rows = conn.execute(
            """SELECT id FROM direct_messages
               WHERE sender_id = ? AND recipient_id = ? AND is_read = 0
                 AND deleted_for_recipient = 0""",
            (other_user_id, me),
        ).fetchall()
        unread_ids = [int(row["id"]) for row in unread_rows]
        read_at = utc_now_iso() if unread_ids else None
        if unread_ids:
            placeholders = ",".join("?" for _ in unread_ids)
            conn.execute(
                f"UPDATE direct_messages SET is_read = 1, read_at = ? WHERE id IN ({placeholders})",
                (read_at, *unread_ids),
            )
        rows = conn.execute(
            """
            SELECT id, sender_id, recipient_id, body, created_at, is_read, read_at,
                   edited_at, deleted_for_everyone
            FROM direct_messages
            WHERE ((sender_id = ? AND recipient_id = ? AND deleted_for_sender = 0)
                OR (sender_id = ? AND recipient_id = ? AND deleted_for_recipient = 0))
            ORDER BY id ASC
            """,
            (me, other_user_id, other_user_id, me),
        ).fetchall()
    if unread_ids:
        await ws_manager.send_to_user(other_user_id, {"type": "dm_read", "reader_id": me, "message_ids": unread_ids, "read_at": read_at})
    user = dict(user_row)
    user["is_verified"] = bool(user.get("is_verified"))
    user["is_online"] = int(user["id"]) in ws_manager.online_user_ids()
    messages = [dict(r) for r in rows]
    if messages:
        ids = [int(message["id"]) for message in messages]
        placeholders = ",".join("?" for _ in ids)
        reaction_rows = conn.execute(
            f"""SELECT message_id, user_id, emoji FROM message_reactions
                WHERE message_id IN ({placeholders}) ORDER BY created_at ASC""",
            tuple(ids),
        ).fetchall()
        grouped = {}
        for reaction in reaction_rows:
            item = grouped.setdefault(int(reaction["message_id"]), {})
            emoji = reaction["emoji"]
            bucket = item.setdefault(emoji, {"emoji": emoji, "count": 0, "reacted_by_me": False})
            bucket["count"] += 1
            if int(reaction["user_id"]) == me:
                bucket["reacted_by_me"] = True
        for message in messages:
            message["reactions"] = list(grouped.get(int(message["id"]), {}).values())
    return {"user": user, "messages": messages}


@app.post("/api/messages/{message_id}/reaction")
async def set_direct_message_reaction(
    message_id: int,
    payload: DirectMessageReactionRequest,
    current_user: dict = Depends(get_current_user),
):
    me = current_user["id"]
    emoji = (payload.emoji or "").strip()
    allowed = {"❤️", "😂", "😮", "😢", "🔥", "👍", "👎", "🥰", "🎉", "🙏", "😍", "👏"}
    if emoji not in allowed:
        raise HTTPException(status_code=400, detail="Bu reaksiya qo'llab-quvvatlanmaydi.")
    with get_db() as conn:
        row = conn.execute(
            """SELECT id, sender_id, recipient_id FROM direct_messages
               WHERE id = ? AND deleted_for_everyone = 0
                 AND ((sender_id = ? AND deleted_for_sender = 0)
                   OR (recipient_id = ? AND deleted_for_recipient = 0))""",
            (message_id, me, me),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Xabar topilmadi.")
        existing = conn.execute(
            "SELECT emoji FROM message_reactions WHERE message_id = ? AND user_id = ?",
            (message_id, me),
        ).fetchone()
        if existing and existing["emoji"] == emoji:
            conn.execute("DELETE FROM message_reactions WHERE message_id = ? AND user_id = ?", (message_id, me))
            selected = None
        else:
            conn.execute(
                """INSERT INTO message_reactions (message_id, user_id, emoji, created_at)
                   VALUES (?, ?, ?, ?)
                   ON CONFLICT (message_id, user_id) DO UPDATE SET emoji = excluded.emoji, created_at = excluded.created_at""",
                (message_id, me, emoji, utc_now_iso()),
            )
            selected = emoji
        reactions = conn.execute(
            """SELECT emoji, COUNT(*) AS count,
                      MAX(CASE WHEN user_id = ? THEN 1 ELSE 0 END) AS reacted_by_me
               FROM message_reactions WHERE message_id = ? GROUP BY emoji ORDER BY MIN(created_at)""",
            (me, message_id),
        ).fetchall()
    result = [{"emoji": item["emoji"], "count": int(item["count"]), "reacted_by_me": bool(item["reacted_by_me"])} for item in reactions]
    sender_id, recipient_id = int(row["sender_id"]), int(row["recipient_id"])
    for user_id in {sender_id, recipient_id}:
        await ws_manager.send_to_user(user_id, {
            "type": "dm_reaction_changed",
            "message_id": message_id,
            "other_user_id": recipient_id if user_id == sender_id else sender_id,
        })
    return {"success": True, "selected": selected, "reactions": result}


@app.put("/api/messages/{message_id}")
async def edit_direct_message(
    message_id: int,
    payload: DirectMessageUpdateRequest,
    current_user: dict = Depends(get_current_user),
):
    me = current_user["id"]
    body = (payload.body or "").strip()
    if not body or len(body) > 5000:
        raise HTTPException(status_code=400, detail="Xabar 1-5000 belgi bo'lishi kerak.")
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, sender_id, recipient_id, body, created_at, is_read, read_at, edited_at, deleted_for_everyone FROM direct_messages WHERE id = ?",
            (message_id,),
        ).fetchone()
        if not row or int(row["sender_id"]) != me:
            raise HTTPException(status_code=404, detail="Xabar topilmadi yoki sizga tegishli emas.")
        if row["body"].startswith("__KADIRAGRAM_MEDIA__:") or row["deleted_for_everyone"]:
            raise HTTPException(status_code=400, detail="Media yoki o'chirilgan xabarni tahrirlab bo'lmaydi.")
        edited_at = utc_now_iso()
        conn.execute("UPDATE direct_messages SET body = ?, edited_at = ? WHERE id = ?", (body, edited_at, message_id))
        message = {**dict(row), "body": body, "edited_at": edited_at}
    recipient_id = int(message["recipient_id"])
    await ws_manager.send_to_user(recipient_id, {"type": "dm_message_changed", "message_id": message_id, "other_user_id": me})
    await ws_manager.send_to_user(me, {"type": "dm_message_changed", "message_id": message_id, "other_user_id": recipient_id})
    return {"message": message}


@app.post("/api/messages/{message_id}/delete")
async def delete_direct_message(
    message_id: int,
    payload: DeleteMessageRequest,
    current_user: dict = Depends(get_current_user),
):
    me = current_user["id"]
    scope = (payload.scope or "me").strip().lower()
    if scope not in {"me", "everyone"}:
        raise HTTPException(status_code=400, detail="O'chirish turi noto'g'ri.")
    with get_db() as conn:
        row = conn.execute(
            "SELECT id, sender_id, recipient_id, deleted_for_everyone FROM direct_messages WHERE id = ?",
            (message_id,),
        ).fetchone()
        if not row or me not in (int(row["sender_id"]), int(row["recipient_id"])):
            raise HTTPException(status_code=404, detail="Xabar topilmadi.")
        sender_id, recipient_id = int(row["sender_id"]), int(row["recipient_id"])
        if scope == "everyone":
            if sender_id != me:
                raise HTTPException(status_code=403, detail="Xabarni hammadan faqat yuborgan odam o'chira oladi.")
            if row["deleted_for_everyone"]:
                return {"success": True, "already_deleted": True}
            conn.execute(
                "UPDATE direct_messages SET body = ?, deleted_for_everyone = 1 WHERE id = ?",
                ("__KADIRAGRAM_DELETED__", message_id),
            )
        elif sender_id == me:
            conn.execute("UPDATE direct_messages SET deleted_for_sender = 1 WHERE id = ?", (message_id,))
        else:
            conn.execute("UPDATE direct_messages SET deleted_for_recipient = 1 WHERE id = ?", (message_id,))
    if scope == "everyone":
        await ws_manager.send_to_user(sender_id, {"type": "dm_message_deleted", "message_id": message_id, "other_user_id": recipient_id})
        await ws_manager.send_to_user(recipient_id, {"type": "dm_message_deleted", "message_id": message_id, "other_user_id": sender_id})
    else:
        await ws_manager.send_to_user(me, {"type": "dm_message_hidden", "message_id": message_id, "other_user_id": recipient_id if sender_id == me else sender_id})
    return {"success": True, "scope": scope}


@app.post("/api/messages/{other_user_id}", status_code=status.HTTP_201_CREATED)
async def send_message(
    other_user_id: int,
    payload: DirectMessageCreateRequest,
    current_user: dict = Depends(get_current_user),
):
    me = current_user["id"]
    raw_body = getattr(payload, "body", None)
    if raw_body is None:
        raw_body = getattr(payload, "text", "")
    body = (raw_body or "").strip()
    if not body:
        raise HTTPException(status_code=400, detail="Xabar bo'sh bo'lmasligi kerak.")

    with get_db() as conn:
        _ensure_messages_table(conn)
        target = conn.execute("SELECT id FROM users WHERE id = ?", (other_user_id,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        if _is_blocked(conn, me, other_user_id):
            raise HTTPException(status_code=403, detail="Bu foydalanuvchi bilan xabar almashib bo‘lmaydi.")
        created_at = utc_now_iso()
        cur = conn.execute(
            """
            INSERT INTO direct_messages (sender_id, recipient_id, body, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (me, other_user_id, body, created_at),
        )
        msg_id = cur.lastrowid
        conn.execute(
            "DELETE FROM chat_hidden WHERE (user_id = ? AND other_user_id = ?) OR (user_id = ? AND other_user_id = ?)",
            (me, other_user_id, other_user_id, me),
        )

    msg_data = {
        "id": msg_id,
        "sender_id": me,
        "recipient_id": other_user_id,
        "sender_username": current_user["username"],
        "body": body,
        "created_at": created_at,
    }
    await ws_manager.send_to_user(other_user_id, {"type": "dm_message", "message": msg_data})
    return {"message": msg_data}



@app.post("/api/messages/{other_user_id}/media", status_code=status.HTTP_201_CREATED)
async def send_message_media(
    other_user_id: int,
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    me = current_user["id"]
    content_type = (file.content_type or "").lower()
    filename = (file.filename or "").lower()
    if content_type.startswith("image/"):
        media_kind = "image"
        media_url = _save_uploaded_image(file, "messages")
    elif content_type.startswith("video/") or Path(filename).suffix in ALLOWED_VIDEO_EXTS:
        media_kind = "video"
        media_url = await run_in_threadpool(_save_uploaded_video, file, "messages")
    elif content_type.startswith("audio/") or Path(filename).suffix in {".webm", ".ogg", ".m4a", ".mp3", ".wav"}:
        media_kind = "audio"
        raw = file.file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="Ovozli xabar bo'sh.")
        if len(raw) > 20 * 1024 * 1024:
            raise HTTPException(status_code=400, detail="Ovozli xabar 20 MB dan oshmasligi kerak.")
        ext = Path(filename).suffix.lower()
        if ext not in {".webm", ".ogg", ".m4a", ".mp3", ".wav"}:
            ext = ".webm"
        dest_dir = UPLOADS_DIR / "messages"
        dest_dir.mkdir(parents=True, exist_ok=True)
        media_url = f"/uploads/messages/{uuid.uuid4().hex}{ext}"
        (UPLOADS_DIR / "messages" / Path(media_url).name).write_bytes(raw)
        _backup_media(f"messages/{Path(media_url).name}", raw)
    else:
        raise HTTPException(status_code=400, detail="Faqat rasm, video yoki ovozli xabar yuborish mumkin.")

    with get_db() as conn:
        _ensure_messages_table(conn)
        target = conn.execute("SELECT id FROM users WHERE id = ?", (other_user_id,)).fetchone()
        if not target:
            _remove_local_upload(media_url)
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        if _is_blocked(conn, me, other_user_id):
            _remove_local_upload(media_url)
            raise HTTPException(status_code=403, detail="Bu foydalanuvchi bilan xabar almashib bo'lmaydi.")
        created_at = utc_now_iso()
        body = f"__KADIRAGRAM_MEDIA__:{media_kind}:{media_url}"
        cur = conn.execute(
            "INSERT INTO direct_messages (sender_id, recipient_id, body, created_at) VALUES (?, ?, ?, ?)",
            (me, other_user_id, body, created_at),
        )
        msg_id = cur.lastrowid
        conn.execute(
            "DELETE FROM chat_hidden WHERE (user_id = ? AND other_user_id = ?) OR (user_id = ? AND other_user_id = ?)",
            (me, other_user_id, other_user_id, me),
        )

    msg_data = {
        "id": msg_id, "sender_id": me, "recipient_id": other_user_id,
        "sender_username": current_user["username"], "body": body, "created_at": created_at,
    }
    await ws_manager.send_to_user(other_user_id, {"type": "dm_message", "message": msg_data})
    return {"message": msg_data}





async def _deliver_mention_messages(conn, text: str, actor: dict, kind: str, content_id: int, media_url: str = "", where: str = ""):
    """Send a contextual DM card to each account explicitly mentioned with @username."""
    usernames = list(dict.fromkeys(re.findall(r"(?<![A-Za-z0-9._])@([A-Za-z0-9._]{2,30})", text or "")))
    targets = []
    for username in usernames:
        target = conn.execute("SELECT id FROM users WHERE LOWER(username) = LOWER(?)", (username,)).fetchone()
        if not target or int(target["id"]) == int(actor["id"]):
            continue
        if _is_blocked(conn, int(actor["id"]), int(target["id"])):
            continue
        payload = {"kind": kind, "id": int(content_id), "media_url": media_url or "",
                   "text": (text or "")[:600], "username": actor.get("username", "")}
        body = "__KADIRAGRAM_MENTION__:" + json.dumps(payload, ensure_ascii=False)
        created_at = utc_now_iso()
        cursor = conn.execute(
            "INSERT INTO direct_messages (sender_id, recipient_id, body, created_at) VALUES (?, ?, ?, ?)",
            (actor["id"], target["id"], body, created_at),
        )
        place = where or {"post": "postda", "reel": "reelda", "story": "hikoyada", "note": "zametkada"}.get(kind, "")
        note_text = f"sizni {place} atmetka qildi"
        post_id = int(content_id) if kind == "post" else None
        reel_id = int(content_id) if kind == "reel" else None
        conn.execute(
            "INSERT INTO notifications (recipient_id, actor_id, type, post_id, reel_id, message, is_read, created_at) VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
            (target["id"], actor["id"], "mention", post_id, reel_id, note_text, created_at),
        )
        targets.append({"id": int(target["id"]), "notification": {
            "actor_id": int(actor["id"]), "actor_username": actor.get("username", ""), "type": "mention",
            "post_id": post_id, "reel_id": reel_id, "message": note_text, "created_at": created_at,
        }, "message": {
            "id": cursor.lastrowid, "sender_id": int(actor["id"]), "recipient_id": int(target["id"]),
            "sender_username": actor.get("username", ""), "body": body, "created_at": created_at,
        }})
    return targets


async def _push_mention_messages(targets):
    for target in targets or []:
        await ws_manager.send_to_user(target["id"], {"type": "dm_message", "message": target["message"]})
        await ws_manager.send_to_user(target["id"], {"type": "notification", "notification": target["notification"]})


async def _retry_database_operation(operation, action: str):
    """Retry media-record writes when the managed Postgres instance briefly restarts."""
    delays = (1, 2, 4, 6)
    for attempt, delay in enumerate((*delays, None)):
        try:
            return await operation()
        except Exception as exc:
            try:
                import psycopg
                from psycopg_pool import PoolTimeout
                transient = isinstance(exc, (psycopg.OperationalError, psycopg.InterfaceError, PoolTimeout, TimeoutError))
            except ImportError:
                transient = isinstance(exc, TimeoutError)
            if not transient:
                raise
            if delay is None:
                print(f"[Kadiragram] Database remained unavailable while saving {action}: {exc}")
                raise HTTPException(
                    status_code=503,
                    detail="Ma'lumotlar bazasi vaqtincha ulanmayapti. Video saqlandi, lekin joylash yakunlanmadi. Iltimos, birozdan keyin qayta urinib ko'ring.",
                ) from exc
            print(f"[Kadiragram] Temporary database error while saving {action}; retry {attempt + 1}/4 in {delay}s")
            await asyncio.sleep(delay)

@app.post("/api/posts", status_code=status.HTTP_201_CREATED)
async def create_post(
    file: UploadFile = File(...),
    caption: str = Form(default=""),
    location: str = Form(default=""),
    filter_name: str = Form(default="normal"),
    close_friends_only: bool = Form(default=False),
    current_user: dict = Depends(get_current_user),
):
    content_type = (file.content_type or "").lower()
    extension = Path(file.filename or "").suffix.lower()
    if content_type.startswith("image/"):
        media_url = _save_uploaded_image(file, "posts")
    elif content_type.startswith("video/") or extension in ALLOWED_VIDEO_EXTS:
        media_url = await run_in_threadpool(_save_uploaded_video, file, "posts", 600)
    else:
        raise HTTPException(status_code=400, detail="Rasm yoki qo'llab-quvvatlanadigan video tanlang.")
    allowed_filters = {"normal", "warm", "cool", "vintage", "bw", "vivid", "fade", "dramatic"}
    clean_filter = filter_name if filter_name in allowed_filters else "normal"
    async def save_post():
        with get_db() as conn:
            cursor = conn.execute(
                "INSERT INTO posts (user_id, image_url, caption, location, filter_name, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (current_user["id"], media_url, caption.strip()[:2200], location.strip()[:120], clean_filter, utc_now_iso()),
            )
            post_id = cursor.lastrowid
            post = _fetch_post_dict(conn, post_id, current_user["id"], preview_comments=2)
            mention_targets = await _deliver_mention_messages(conn, caption, current_user, "post", post_id, media_url)
        return post, mention_targets

    post, mention_targets = await _retry_database_operation(save_post, "post")
    await _push_mention_messages(mention_targets)
    return {"post": post}


@app.post("/api/reels", status_code=status.HTTP_201_CREATED)
async def create_reel(
    file: UploadFile = File(...),
    caption: str = Form(default=""),
    audio_name: str = Form(default="Original audio"),
    media_scale: float = Form(default=1.0),
    current_user: dict = Depends(get_current_user),
):
    content_type = (file.content_type or "").lower()
    extension = Path(file.filename or "").suffix.lower()
    if content_type.startswith("image/"):
        media_url = _save_uploaded_image(file, "reels")
    elif content_type.startswith("video/") or extension in ALLOWED_VIDEO_EXTS:
        media_url = await run_in_threadpool(_save_uploaded_video, file, "reels", 600)
    else:
        raise HTTPException(status_code=400, detail="Reel uchun rasm yoki video tanlang.")
    scale = min(1.5, max(0.5, float(media_scale)))
    media_type = _media_type_from_path(media_url)
    async def save_reel():
        with get_db() as conn:
            cursor = conn.execute(
                "INSERT INTO reels (user_id, media_url, media_type, media_scale, caption, audio_name, views_count, created_at) VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
                (current_user["id"], media_url, media_type, scale, caption.strip()[:2200], (audio_name.strip() or "Original audio")[:120], utc_now_iso()),
            )
            reel_id = cursor.lastrowid
            reel = _fetch_reel_dict(conn, reel_id, current_user["id"])
            mention_targets = await _deliver_mention_messages(conn, caption, current_user, "reel", reel_id, media_url)
        return reel, mention_targets

    reel, mention_targets = await _retry_database_operation(save_reel, "reel")
    await _push_mention_messages(mention_targets)
    return {"reel": reel}


@app.delete("/api/posts/{post_id}")
async def delete_post(post_id: int, current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        post = conn.execute(
            "SELECT id, user_id, image_url FROM posts WHERE id = ?",
            (post_id,),
        ).fetchone()
        if not post:
            raise HTTPException(status_code=404, detail="Post topilmadi.")
        if post["user_id"] != current_user["id"]:
            raise HTTPException(status_code=403, detail="Bu postni o'chirishga ruxsat yo'q.")
        conn.execute("DELETE FROM posts WHERE id = ?", (post_id,))
    _remove_local_upload(post["image_url"])
    await ws_manager.broadcast({"type": "post_deleted", "post_id": post_id})
    return {"deleted": True, "post_id": post_id}


@app.delete("/api/reels/{reel_id}")
def delete_reel(reel_id: int, current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        reel = conn.execute(
            "SELECT id, user_id, media_url FROM reels WHERE id = ?",
            (reel_id,),
        ).fetchone()
        if not reel:
            raise HTTPException(status_code=404, detail="Reel topilmadi.")
        if reel["user_id"] != current_user["id"]:
            raise HTTPException(status_code=403, detail="Bu reelni o'chirishga ruxsat yo'q.")
        conn.execute("DELETE FROM notifications WHERE reel_id = ?", (reel_id,))
        conn.execute("DELETE FROM reels WHERE id = ?", (reel_id,))
    _remove_local_upload(reel["media_url"])
    return {"deleted": True, "reel_id": reel_id}


@app.post("/api/stories", status_code=status.HTTP_201_CREATED)
async def create_story(
    file: UploadFile = File(...),
    caption: str = Form(default=""),
    filter_name: str = Form(default="normal"),
    close_friends_only: bool = Form(default=False),
    current_user: dict = Depends(get_current_user),
):
    content_type = (file.content_type or "").lower()
    extension = Path(file.filename or "").suffix.lower()
    if content_type.startswith("image/"):
        media_url = _save_uploaded_image(file, "stories", max_dim=1440)
    elif content_type.startswith("video/") or extension in ALLOWED_VIDEO_EXTS:
        media_url = await run_in_threadpool(_save_uploaded_video, file, "stories")
    else:
        raise HTTPException(status_code=400, detail="Hikoya uchun rasm yoki video tanlang.")
    now = datetime.now(timezone.utc)
    # Kadiragram hikoyalari foydalanuvchi o'zi o'chirmaguncha saqlanadi.
    expires_at = "9999-12-31T23:59:59+00:00"
    allowed_filters = {"normal", "warm", "cool", "vintage", "bw", "vivid", "fade", "dramatic"}
    clean_filter = filter_name if filter_name in allowed_filters else "normal"
    async def save_story():
        with get_db() as conn:
            try:
                conn.execute("ALTER TABLE stories ADD COLUMN close_friends_only INTEGER NOT NULL DEFAULT 0")
            except Exception:
                pass
            cursor = conn.execute(
                "INSERT INTO stories (user_id, image_url, caption, filter_name, created_at, expires_at, close_friends_only) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (current_user["id"], media_url, caption.strip()[:500], clean_filter, now.isoformat(), expires_at, int(close_friends_only)),
            )
            story_id = cursor.lastrowid
            mention_targets = await _deliver_mention_messages(conn, caption, current_user, "story", story_id, media_url)
        return story_id, mention_targets

    story_id, mention_targets = await _retry_database_operation(save_story, "story")
    await _push_mention_messages(mention_targets)
    return {"story": {"id": story_id, "image_url": media_url, "caption": caption.strip()[:500], "expires_at": expires_at}}


@app.get("/api/stories")
def list_stories(current_user: dict = Depends(get_current_user)):
    """Faqat o'zi va obuna bo'lgan foydalanuvchilarning faol hikoyalari."""
    me = current_user["id"]
    now = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT s.id, s.user_id, s.image_url, s.caption, s.filter_name,
                   s.created_at, s.expires_at,
                   u.username, u.full_name, u.avatar_url, u.is_verified,
                   CASE WHEN sv.user_id IS NULL THEN 0 ELSE 1 END AS is_viewed,
                   (SELECT COUNT(*) FROM story_views all_views WHERE all_views.story_id = s.id) AS views_count,
                   (SELECT COUNT(*) FROM story_likes sl WHERE sl.story_id = s.id) AS likes_count,
                   EXISTS(SELECT 1 FROM story_likes mine WHERE mine.story_id = s.id AND mine.user_id = ?) AS is_liked
            FROM stories s
            JOIN users u ON u.id = s.user_id
            LEFT JOIN story_views sv ON sv.story_id = s.id AND sv.user_id = ?
            WHERE s.expires_at > ?
              AND (s.user_id = ? OR EXISTS (
                  SELECT 1 FROM follows f
                  WHERE f.follower_id = ? AND f.following_id = s.user_id
              ))
              AND (COALESCE(s.close_friends_only, 0) = 0 OR s.user_id = ? OR EXISTS (
                  SELECT 1 FROM close_friends cf WHERE cf.owner_id = s.user_id AND cf.friend_id = ?
              ))
              AND NOT EXISTS (
                  SELECT 1 FROM blocked_users b
                  WHERE (b.blocker_id = ? AND b.blocked_id = s.user_id)
                     OR (b.blocker_id = s.user_id AND b.blocked_id = ?)
              )
            ORDER BY s.created_at ASC
            """,
            (me, me, now, me, me, me, me, me, me),
        ).fetchall()

        groups_by_user = {}
        for row in rows:
            item = dict(row)
            uid = item["user_id"]
            group = groups_by_user.setdefault(uid, {
                "user": {
                    "id": uid,
                    "username": item["username"],
                    "full_name": item["full_name"],
                    "avatar_url": item["avatar_url"],
                    "is_verified": bool(item["is_verified"]),
                },
                "stories": [],
                "has_unseen": False,
            })
            item["image_url"] = _media_url_for_viewer(item["image_url"], me)
            item["is_verified"] = bool(item["is_verified"])
            item["is_viewed"] = bool(item["is_viewed"])
            group["has_unseen"] = group["has_unseen"] or not item["is_viewed"]
            group["stories"].append(item)

    groups = sorted(
        groups_by_user.values(),
        key=lambda g: max(s["created_at"] for s in g["stories"]),
        reverse=True,
    )
    return {"groups": groups}


@app.delete("/api/stories/{story_id}")
def delete_story(story_id: int, current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        story = conn.execute(
            "SELECT id, user_id, image_url FROM stories WHERE id = ?",
            (story_id,),
        ).fetchone()
        if not story:
            raise HTTPException(status_code=404, detail="Hikoya topilmadi.")
        if int(story["user_id"]) != int(current_user["id"]):
            raise HTTPException(status_code=403, detail="Faqat o'z hikoyangizni o'chira olasiz.")
        conn.execute("DELETE FROM story_views WHERE story_id = ?", (story_id,))
        conn.execute("DELETE FROM stories WHERE id = ?", (story_id,))
    _remove_local_upload(story["image_url"])
    return {"deleted": True, "story_id": story_id}


@app.post("/api/stories/{story_id}/view")
def record_story_view(story_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        story = conn.execute(
            "SELECT id, user_id FROM stories WHERE id = ? AND expires_at > ?",
            (story_id, datetime.now(timezone.utc).isoformat()),
        ).fetchone()
        if not story:
            raise HTTPException(status_code=404, detail="Hikoya topilmadi yoki muddati tugagan.")
        if _is_blocked(conn, me, int(story["user_id"])):
            raise HTTPException(status_code=404, detail="Hikoya topilmadi.")
        if story["user_id"] != me:
            followed = conn.execute(
                "SELECT 1 FROM follows WHERE follower_id = ? AND following_id = ?",
                (me, story["user_id"]),
            ).fetchone()
            if not followed:
                raise HTTPException(status_code=403, detail="Bu hikoyani ko'rish uchun foydalanuvchiga obuna bo'ling.")
        conn.execute(
            "INSERT OR IGNORE INTO story_views (user_id, story_id, viewed_at) VALUES (?, ?, ?)",
            (me, story_id, datetime.now(timezone.utc).isoformat()),
        )
        # Only the story owner may receive the aggregate view count.
        views_count = None
        if int(story["user_id"]) == int(me):
            views_count = conn.execute(
                "SELECT COUNT(*) AS total FROM story_views WHERE story_id = ?",
                (story_id,),
            ).fetchone()["total"]
    response = {"is_viewed": True}
    if views_count is not None:
        response["views_count"] = views_count
    return response


@app.get("/api/stories/{story_id}/viewers")
def list_story_viewers(story_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        story = conn.execute("SELECT id, user_id FROM stories WHERE id = ?", (story_id,)).fetchone()
        if not story:
            raise HTTPException(status_code=404, detail="Hikoya topilmadi.")
        if story["user_id"] != me:
            raise HTTPException(status_code=403, detail="Faqat hikoya egasi ko'rganlarni ko'ra oladi.")
        rows = conn.execute(
            """
            SELECT u.id, u.username, u.full_name, u.avatar_url, u.is_verified,
                   sv.viewed_at,
                   CASE WHEN sl.user_id IS NULL THEN 0 ELSE 1 END AS is_liked
            FROM story_views sv
            JOIN users u ON u.id = sv.user_id
            LEFT JOIN story_likes sl ON sl.story_id = sv.story_id AND sl.user_id = sv.user_id
            WHERE sv.story_id = ?
            ORDER BY sv.viewed_at DESC
            """,
            (story_id,),
        ).fetchall()
    return {"viewers": [dict(r) for r in rows]}


@app.post("/api/stories/{story_id}/like")
def toggle_story_like(story_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    now = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        story = conn.execute(
            "SELECT id, user_id FROM stories WHERE id = ? AND expires_at > ?",
            (story_id, now),
        ).fetchone()
        if not story:
            raise HTTPException(status_code=404, detail="Hikoya topilmadi yoki muddati tugagan.")
        if int(story["user_id"]) == int(me):
            raise HTTPException(status_code=400, detail="O'z hikoyangizga like bosolmaysiz.")
        if _is_blocked(conn, me, int(story["user_id"])):
            raise HTTPException(status_code=404, detail="Hikoya topilmadi.")
        existing = conn.execute(
            "SELECT 1 FROM story_likes WHERE story_id = ? AND user_id = ?", (story_id, me)
        ).fetchone()
        if existing:
            conn.execute("DELETE FROM story_likes WHERE story_id = ? AND user_id = ?", (story_id, me))
            is_liked = False
        else:
            conn.execute(
                "INSERT INTO story_likes (story_id, user_id, created_at) VALUES (?, ?, ?)",
                (story_id, me, now),
            )
            is_liked = True
        likes_count = conn.execute(
            "SELECT COUNT(*) FROM story_likes WHERE story_id = ?", (story_id,)
        ).fetchone()[0]
    return {"is_liked": is_liked, "likes_count": likes_count}



@app.post("/api/posts/{post_id}/repost")
def toggle_post_repost(post_id: int, current_user: dict = Depends(get_current_user)):
    me = int(current_user["id"])
    with get_db() as conn:
        post = conn.execute("SELECT id, user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not post:
            raise HTTPException(status_code=404, detail="Post topilmadi.")
        _require_user_content_access(conn, post["user_id"], me)
        existing = conn.execute(
            "SELECT 1 FROM post_reposts WHERE post_id = ? AND user_id = ?", (post_id, me)
        ).fetchone()
        if existing:
            conn.execute("DELETE FROM post_reposts WHERE post_id = ? AND user_id = ?", (post_id, me))
            is_reposted = False
        else:
            conn.execute(
                "INSERT INTO post_reposts (user_id, post_id, created_at) VALUES (?, ?, ?)",
                (me, post_id, utc_now_iso()),
            )
            is_reposted = True
        reposts_count = conn.execute(
            "SELECT COUNT(*) FROM post_reposts WHERE post_id = ?", (post_id,)
        ).fetchone()[0]
    return {"is_reposted": is_reposted, "reposts_count": reposts_count, "post_id": post_id}


@app.get("/api/posts/saved")
def list_saved_posts(current_user: dict = Depends(get_current_user)):
    """Return the current user's saved posts for the profile's Saved tab."""
    me = int(current_user["id"])
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT p.id
            FROM bookmarks b
            JOIN posts p ON p.id = b.post_id
            JOIN users u ON u.id = p.user_id
            WHERE b.user_id = ?
              AND (p.user_id = ? OR u.is_private = 0 OR EXISTS (
                  SELECT 1 FROM follows f WHERE f.follower_id = ? AND f.following_id = p.user_id
              ))
              AND NOT EXISTS (
                  SELECT 1 FROM blocked_users bu
                  WHERE (bu.blocker_id = ? AND bu.blocked_id = p.user_id)
                     OR (bu.blocker_id = p.user_id AND bu.blocked_id = ?)
              )
            ORDER BY b.created_at DESC
            """,
            (me, me, me, me, me),
        ).fetchall()
        posts = []
        for row in rows:
            post = _fetch_post_dict(conn, row["id"], me, preview_comments=2)
            if post:
                posts.append(post)
    return {"posts": posts}


@app.post("/api/posts/{post_id}/bookmark")
def toggle_post_bookmark(post_id: int, current_user: dict = Depends(get_current_user)):
    me = int(current_user["id"])
    with get_db() as conn:
        post = conn.execute("SELECT id, user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not post:
            raise HTTPException(status_code=404, detail="Post topilmadi.")
        _require_user_content_access(conn, post["user_id"], me)
        existing = conn.execute("SELECT 1 FROM bookmarks WHERE post_id = ? AND user_id = ?", (post_id, me)).fetchone()
        if existing:
            conn.execute("DELETE FROM bookmarks WHERE post_id = ? AND user_id = ?", (post_id, me))
            is_bookmarked = False
        else:
            conn.execute("INSERT INTO bookmarks (user_id, post_id, created_at) VALUES (?, ?, ?)", (me, post_id, utc_now_iso()))
            is_bookmarked = True
    return {"is_bookmarked": is_bookmarked, "post_id": post_id}


@app.post("/api/posts/{post_id}/like")
async def toggle_post_like(post_id: int, current_user: dict = Depends(get_current_user)):
    me = int(current_user["id"])
    payload = None
    with get_db() as conn:
        post = conn.execute("SELECT id, user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not post:
            raise HTTPException(status_code=404, detail="Post topilmadi.")
        _require_user_content_access(conn, post["user_id"], me)
        existing = conn.execute("SELECT 1 FROM likes WHERE post_id = ? AND user_id = ?", (post_id, me)).fetchone()
        if existing:
            conn.execute("DELETE FROM likes WHERE post_id = ? AND user_id = ?", (post_id, me))
            is_liked = False
        else:
            conn.execute("INSERT OR IGNORE INTO likes (post_id, user_id, created_at) VALUES (?, ?, ?)", (post_id, me, utc_now_iso()))
            is_liked = True
            if int(post["user_id"]) != me:
                created_at = utc_now_iso()
                payload = {"actor_id": me, "actor_username": current_user["username"], "type": "like", "post_id": post_id, "message": "postingizga like bosdi", "created_at": created_at}
                conn.execute("INSERT INTO notifications (recipient_id, actor_id, type, post_id, reel_id, message, is_read, created_at) VALUES (?, ?, 'like', ?, NULL, ?, 0, ?)", (post["user_id"], me, post_id, "postingizga like bosdi", created_at))
        count = conn.execute("SELECT COUNT(*) FROM likes WHERE post_id = ?", (post_id,)).fetchone()[0]
        owner_id = int(post["user_id"])
    if payload:
        await ws_manager.send_to_user(owner_id, {"type": "notification", "notification": payload})
    return {"is_liked": is_liked, "likes_count": count}


@app.get("/api/feed")
@app.get("/api/posts/feed")
def get_feed(
    mode: str = Query(default="all"),
    limit: int = Query(default=30, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
):
    me = current_user["id"]
    with get_db() as conn:
        if mode == "following":
            rows = conn.execute(
                """
                SELECT p.id FROM posts p
                WHERE p.user_id = ?
                   OR EXISTS (SELECT 1 FROM follows f WHERE f.follower_id = ? AND f.following_id = p.user_id)
                ORDER BY p.created_at DESC
                LIMIT ?
                """,
                (me, me, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT p.id FROM posts p
                JOIN users u ON u.id = p.user_id
                WHERE p.user_id = ?
                   OR u.is_private = 0
                   OR EXISTS (SELECT 1 FROM follows f WHERE f.follower_id = ? AND f.following_id = p.user_id)
                ORDER BY p.created_at DESC
                LIMIT ?
                """,
                (me, me, limit),
            ).fetchall()
        posts = [_fetch_post_dict(conn, r["id"], me, preview_comments=2) for r in rows]
    return {"posts": [p for p in posts if p]}


def _detect_reel_language(caption: str, audio_name: str = "") -> str:
    """Lightweight script-based language guess; never treats device locale as proof of location."""
    value = f"{caption or ''} {audio_name or ''}".lower()
    letters = re.findall(r"[a-zа-яёўқғҳ]", value, flags=re.IGNORECASE)
    if not letters:
        return "other"
    uz_chars = sum(1 for ch in value if ch in "ўқғҳ")
    cyrillic = sum(1 for ch in letters if ch in "абвгдеёжзийклмнопрстуфхцчшщъыьэюя")
    latin_uz = sum(1 for token in ("o‘", "o'", "g‘", "g'", "sh", "ch", "q", "x") if token in value)
    if uz_chars:
        return "uz"
    if cyrillic / max(1, len(letters)) >= 0.45:
        return "ru"
    if latin_uz >= 2:
        return "uz"
    return "other"


@app.get("/api/reels")
def list_reels(
    limit: int = Query(default=20, ge=1, le=100),
    language: str = Query(default="", max_length=8),
    current_user: dict = Depends(get_current_user),
):
    """Personalized reel ranking from watch, like and comment history."""
    me = current_user["id"]
    preferred_language = (language or "").lower().split("-")[0]
    if preferred_language not in {"ru", "uz", "en"}:
        preferred_language = ""
    with get_db() as conn:
        history = conn.execute(
            """
            SELECT r.caption, r.audio_name, rv.watch_count AS weight, rv.viewed_at AS happened_at
            FROM reel_views rv JOIN reels r ON r.id = rv.reel_id
            WHERE rv.user_id = ?
            UNION ALL
            SELECT r.caption, r.audio_name, 3 AS weight, rl.created_at AS happened_at
            FROM reel_likes rl JOIN reels r ON r.id = rl.reel_id
            WHERE rl.user_id = ?
            UNION ALL
            SELECT r.caption, r.audio_name, 2 AS weight, rc.created_at AS happened_at
            FROM reel_comments rc JOIN reels r ON r.id = rc.reel_id
            WHERE rc.user_id = ?
            ORDER BY happened_at DESC
            LIMIT 150
            """,
            (me, me, me),
        ).fetchall()
        language_scores: dict[str, int] = {}
        for item in history:
            detected = _detect_reel_language(item["caption"], item["audio_name"])
            if detected != "other":
                language_scores[detected] = language_scores.get(detected, 0) + int(item["weight"])
        rows = conn.execute(
            """
            SELECT r.id, r.caption, r.audio_name, r.created_at FROM reels r
            JOIN users u ON u.id = r.user_id
            WHERE (r.user_id = ?
               OR u.is_private = 0
               OR EXISTS (SELECT 1 FROM follows f WHERE f.follower_id = ? AND f.following_id = r.user_id))
              AND NOT EXISTS (
                  SELECT 1 FROM blocked_users b
                  WHERE (b.blocker_id = ? AND b.blocked_id = r.user_id)
                     OR (b.blocker_id = r.user_id AND b.blocked_id = ?)
              )
            ORDER BY r.created_at DESC
            LIMIT 500
            """,
            (me, me, me, me),
        ).fetchall()
        scored = []
        for row in rows:
            content_language = _detect_reel_language(row["caption"], row["audio_name"])
            score = language_scores.get(content_language, 0) * 2
            if preferred_language and content_language == preferred_language:
                score += 4
            # Small freshness component keeps new creators and uploads discoverable.
            try:
                age_hours = max(0.0, (datetime.now(timezone.utc) - datetime.fromisoformat(row["created_at"].replace("Z", "+00:00"))).total_seconds() / 3600)
            except (TypeError, ValueError):
                age_hours = 9999.0
            score += max(0.0, 2.0 - age_hours / 72.0)
            scored.append((score, row["created_at"], row["id"], content_language))
        scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
        reels = []
        for _, _, reel_id, content_language in scored[:limit]:
            reel = _fetch_reel_dict(conn, reel_id, me)
            if reel:
                reel["content_language"] = content_language
                reels.append(reel)
    return {"reels": reels, "language_preferences": language_scores}


class ReelCommentRequest(BaseModel):
    body: str


@app.get("/api/posts/explore")
def explore_posts(
    tag: str = Query(default="", max_length=60),
    current_user: dict = Depends(get_current_user),
):
    """Explore public posts and return trending hashtags for the Explore page."""
    me = current_user["id"]
    clean_tag = re.sub(r"[^\\w]", "", tag.strip().lstrip("#"), flags=re.UNICODE)[:60]
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT p.id, p.caption
            FROM posts p
            JOIN users u ON u.id = p.user_id
            WHERE (u.is_private = 0 OR p.user_id = ?
                   OR EXISTS (SELECT 1 FROM follows f
                              WHERE f.follower_id = ? AND f.following_id = p.user_id))
              AND NOT EXISTS (SELECT 1 FROM blocked_users b
                              WHERE (b.blocker_id = ? AND b.blocked_id = p.user_id)
                                 OR (b.blocker_id = p.user_id AND b.blocked_id = ?))
            ORDER BY p.created_at DESC
            LIMIT 500
            """,
            (me, me, me, me),
        ).fetchall()
        tag_counts = {}
        for row in rows:
            for found in re.findall(r"#([\\w]+)", row["caption"] or "", flags=re.UNICODE):
                normalized = found.lower()
                tag_counts[normalized] = tag_counts.get(normalized, 0) + 1
        trending_tags = [
            {"tag": name, "count": count}
            for name, count in sorted(tag_counts.items(), key=lambda item: (-item[1], item[0]))[:20]
        ]
        visible_ids = [
            row["id"] for row in rows
            if not clean_tag or re.search(
                rf"(?<!\\w)#{re.escape(clean_tag)}(?!\\w)",
                row["caption"] or "",
                flags=re.IGNORECASE | re.UNICODE,
            )
        ][:60]
        posts = [
            _fetch_post_dict(conn, post_id, me, preview_comments=0)
            for post_id in visible_ids
        ]
    return {"posts": [post for post in posts if post], "trending_tags": trending_tags}


@app.get("/api/posts/{post_id}")
def get_post(post_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        post = _fetch_post_dict(conn, post_id, me, preview_comments=200)
        if not post:
            raise HTTPException(status_code=404, detail="Post topilmadi.")
        _require_user_content_access(conn, post["user_id"], me)
        post["comments"] = post.pop("recent_comments", [])
    return {"post": post}


@app.post("/api/posts/{post_id}/comments", status_code=status.HTTP_201_CREATED)
async def create_post_comment(post_id: int, payload: ReelCommentRequest, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    body = payload.body.strip()
    if not body or len(body) > 600:
        raise HTTPException(status_code=400, detail="Izoh 1–600 belgi bo'lishi kerak.")
    notification_payload = None
    with get_db() as conn:
        post = conn.execute("SELECT id, user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not post:
            raise HTTPException(status_code=404, detail="Post topilmadi.")
        _require_user_content_access(conn, post["user_id"], me)
        cursor = conn.execute(
            "INSERT INTO comments (post_id, user_id, body, created_at) VALUES (?, ?, ?, ?)",
            (post_id, me, body, utc_now_iso()),
        )
        row = conn.execute(
            """SELECT c.id, c.post_id, c.user_id, c.body, c.created_at,
                      u.username, u.full_name, u.avatar_url, u.is_verified
               FROM comments c JOIN users u ON u.id = c.user_id WHERE c.id = ?""",
            (cursor.lastrowid,),
        ).fetchone()
        comments_count = conn.execute(
            "SELECT COUNT(*) FROM comments WHERE post_id = ?", (post_id,)
        ).fetchone()[0]
        owner_id = post["user_id"]
        if owner_id != me:
            notification_payload = {
                "actor_id": me,
                "actor_username": current_user["username"],
                "type": "comment",
                "post_id": post_id,
                "message": "postingizga izoh yozdi",
                "created_at": row["created_at"],
            }
            conn.execute(
                "INSERT INTO notifications (recipient_id, actor_id, type, post_id, reel_id, message, is_read, created_at) VALUES (?, ?, ?, ?, NULL, ?, 0, ?)",
                (owner_id, me, "comment", post_id, "postingizga izoh yozdi", row["created_at"]),
            )
    comment = {**dict(row), "is_verified": bool(row["is_verified"])}
    if notification_payload:
        await ws_manager.send_to_user(owner_id, {"type": "notification", "notification": notification_payload})
    with get_db() as mention_conn:
        post_media = mention_conn.execute("SELECT image_url FROM posts WHERE id = ?", (post_id,)).fetchone()
        mention_targets = await _deliver_mention_messages(mention_conn, body, current_user, "post", post_id,
            post_media["image_url"] if post_media else "", "izohda")
    await _push_mention_messages(mention_targets)
    return {"comment": comment, "comments_count": comments_count}



@app.post("/api/comments/{comment_id}/like")
def toggle_comment_like(comment_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        comment = conn.execute(
            """SELECT c.id, c.post_id, p.user_id AS post_owner_id
               FROM comments c JOIN posts p ON p.id = c.post_id WHERE c.id = ?""",
            (comment_id,),
        ).fetchone()
        if not comment:
            raise HTTPException(status_code=404, detail="Komment topilmadi.")
        _require_user_content_access(conn, comment["post_owner_id"], me)
        existing = conn.execute(
            "SELECT 1 FROM comment_likes WHERE comment_id = ? AND user_id = ?",
            (comment_id, me),
        ).fetchone()
        if existing:
            conn.execute("DELETE FROM comment_likes WHERE comment_id = ? AND user_id = ?", (comment_id, me))
            is_liked = False
        else:
            conn.execute(
                "INSERT INTO comment_likes (comment_id, user_id, created_at) VALUES (?, ?, ?)",
                (comment_id, me, utc_now_iso()),
            )
            is_liked = True
        likes_count = conn.execute(
            "SELECT COUNT(*) FROM comment_likes WHERE comment_id = ?", (comment_id,)
        ).fetchone()[0]
    return {"is_liked": is_liked, "likes_count": likes_count}


@app.post("/api/comments/{comment_id}/replies", status_code=status.HTTP_201_CREATED)
async def create_comment_reply(comment_id: int, payload: ReelCommentRequest, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    body = payload.body.strip()
    if not body or len(body) > 600:
        raise HTTPException(status_code=400, detail="Javob 1–600 belgi bo'lishi kerak.")
    with get_db() as conn:
        comment = conn.execute(
            """SELECT c.id, c.user_id, c.post_id, p.user_id AS post_owner_id, p.image_url
               FROM comments c JOIN posts p ON p.id = c.post_id WHERE c.id = ?""",
            (comment_id,),
        ).fetchone()
        if not comment:
            raise HTTPException(status_code=404, detail="Komment topilmadi.")
        _require_user_content_access(conn, comment["post_owner_id"], me)
        cursor = conn.execute(
            "INSERT INTO comment_replies (comment_id, user_id, body, created_at) VALUES (?, ?, ?, ?)",
            (comment_id, me, body, utc_now_iso()),
        )
        row = conn.execute(
            """SELECT r.id, r.comment_id, r.user_id, r.body, r.created_at,
                      u.username, u.full_name, u.avatar_url, u.is_verified
               FROM comment_replies r JOIN users u ON u.id = r.user_id WHERE r.id = ?""",
            (cursor.lastrowid,),
        ).fetchone()
        try:
            mention_targets = await _deliver_mention_messages(
                conn, body, current_user, "post", comment["post_id"], comment["image_url"], "izohda"
            )
        except Exception as exc:
            # A mention/DM notification must never cancel a successfully written reply.
            print(f"[Kadiragram] Reply mention delivery skipped: {exc}")
            mention_targets = []
    try:
        await _notify_reply(comment["user_id"], current_user, comment["post_id"], None, row["created_at"])
    except Exception as exc:
        print(f"[Kadiragram] Reply notification skipped: {exc}")
    try:
        await _push_mention_messages(mention_targets)
    except Exception as exc:
        print(f"[Kadiragram] Reply mention push skipped: {exc}")
    return {"reply": {**dict(row), "is_verified": bool(row["is_verified"]), "is_owner": me == comment["post_owner_id"]}}


def _post_views_table(conn) -> None:
    conn.execute("CREATE TABLE IF NOT EXISTS post_views (user_id INTEGER NOT NULL, post_id INTEGER NOT NULL, PRIMARY KEY (user_id, post_id))")


@app.post("/api/posts/{post_id}/view")
def record_post_view(post_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        post = conn.execute("SELECT user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not post:
            raise HTTPException(status_code=404, detail="Post topilmadi.")
        _require_user_content_access(conn, post["user_id"], me)
        _post_views_table(conn)
        conn.execute("INSERT OR IGNORE INTO post_views (user_id, post_id) VALUES (?, ?)", (me, post_id))
        count = conn.execute("SELECT COUNT(*) AS n FROM post_views WHERE post_id = ?", (post_id,)).fetchone()["n"]
    return {"views_count": count}


@app.get("/api/post-views")
def post_view_counts(ids: str = Query(default="", max_length=2000), current_user: dict = Depends(get_current_user)):
    wanted = [int(x) for x in ids.split(",") if x.isdigit()][:200]
    views = {}
    with get_db() as conn:
        _post_views_table(conn)
        for post_id in wanted:
            views[post_id] = conn.execute("SELECT COUNT(*) AS n FROM post_views WHERE post_id = ?", (post_id,)).fetchone()["n"]
    return {"views": views}


@app.post("/api/reels/{reel_id}/view")
def record_reel_view(reel_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        reel = conn.execute("SELECT id, user_id FROM reels WHERE id = ?", (reel_id,)).fetchone()
        if not reel:
            raise HTTPException(status_code=404, detail="Reel topilmadi.")
        _require_user_content_access(conn, reel["user_id"], me)
        already_viewed = conn.execute(
            "SELECT 1 FROM reel_views WHERE user_id = ? AND reel_id = ?", (me, reel_id)
        ).fetchone()
        if not already_viewed:
            conn.execute(
                "INSERT INTO reel_views (user_id, reel_id, viewed_at) VALUES (?, ?, ?)",
                (me, reel_id, utc_now_iso()),
            )
            conn.execute("UPDATE reels SET views_count = views_count + 1 WHERE id = ?", (reel_id,))
        views_count = conn.execute(
            "SELECT views_count FROM reels WHERE id = ?", (reel_id,)
        ).fetchone()["views_count"]
    return {"views_count": views_count}

@app.post("/api/reels/{reel_id}/watch")
def record_reel_watch(reel_id: int, current_user: dict = Depends(get_current_user)):
    """Count a meaningful playback session after the client has watched for several seconds."""
    me = current_user["id"]
    with get_db() as conn:
        reel = conn.execute("SELECT id, user_id FROM reels WHERE id = ?", (reel_id,)).fetchone()
        if not reel:
            raise HTTPException(status_code=404, detail="Reel topilmadi.")
        _require_user_content_access(conn, reel["user_id"], me)
        conn.execute(
            """INSERT INTO reel_views (user_id, reel_id, viewed_at, watch_count)
               VALUES (?, ?, ?, 1)
               ON CONFLICT(user_id, reel_id)
               DO UPDATE SET viewed_at = excluded.viewed_at,
                             watch_count = reel_views.watch_count + 1""",
            (me, reel_id, utc_now_iso()),
        )
        count = conn.execute(
            "SELECT watch_count FROM reel_views WHERE user_id = ? AND reel_id = ?",
            (me, reel_id),
        ).fetchone()["watch_count"]
    return {"watch_count": count}


@app.post("/api/reels/{reel_id}/repost")
def toggle_reel_repost(reel_id: int, current_user: dict = Depends(get_current_user)):
    me = int(current_user["id"])
    with get_db() as conn:
        reel = conn.execute("SELECT id, user_id FROM reels WHERE id = ?", (reel_id,)).fetchone()
        if not reel:
            raise HTTPException(status_code=404, detail="Reel topilmadi.")
        _require_user_content_access(conn, reel["user_id"], me)
        existing = conn.execute(
            "SELECT 1 FROM reel_reposts WHERE reel_id = ? AND user_id = ?", (reel_id, me)
        ).fetchone()
        if existing:
            conn.execute("DELETE FROM reel_reposts WHERE reel_id = ? AND user_id = ?", (reel_id, me))
            is_reposted = False
        else:
            conn.execute(
                "INSERT INTO reel_reposts (user_id, reel_id, created_at) VALUES (?, ?, ?)",
                (me, reel_id, utc_now_iso()),
            )
            is_reposted = True
        reposts_count = conn.execute(
            "SELECT COUNT(*) FROM reel_reposts WHERE reel_id = ?", (reel_id,)
        ).fetchone()[0]
    return {"is_reposted": is_reposted, "reposts_count": reposts_count, "reel_id": reel_id}


@app.post("/api/reels/{reel_id}/bookmark")
def toggle_reel_bookmark(reel_id: int, current_user: dict = Depends(get_current_user)):
    me = int(current_user["id"])
    with get_db() as conn:
        reel = conn.execute("SELECT id, user_id FROM reels WHERE id = ?", (reel_id,)).fetchone()
        if not reel:
            raise HTTPException(status_code=404, detail="Reel topilmadi.")
        _require_user_content_access(conn, reel["user_id"], me)
        existing = conn.execute("SELECT 1 FROM reel_bookmarks WHERE reel_id = ? AND user_id = ?", (reel_id, me)).fetchone()
        if existing:
            conn.execute("DELETE FROM reel_bookmarks WHERE reel_id = ? AND user_id = ?", (reel_id, me))
            is_bookmarked = False
        else:
            conn.execute("INSERT INTO reel_bookmarks (user_id, reel_id, created_at) VALUES (?, ?, ?)", (me, reel_id, utc_now_iso()))
            is_bookmarked = True
    return {"is_bookmarked": is_bookmarked, "reel_id": reel_id}


@app.post("/api/reels/{reel_id}/like")
async def toggle_reel_like(reel_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    notification_payload = None
    with get_db() as conn:
        reel = conn.execute("SELECT id, user_id FROM reels WHERE id = ?", (reel_id,)).fetchone()
        if not reel:
            raise HTTPException(status_code=404, detail="Reel topilmadi.")
        _require_user_content_access(conn, reel["user_id"], me)
        existing = conn.execute(
            "SELECT 1 FROM reel_likes WHERE reel_id = ? AND user_id = ?", (reel_id, me)
        ).fetchone()
        if existing:
            conn.execute("DELETE FROM reel_likes WHERE reel_id = ? AND user_id = ?", (reel_id, me))
            is_liked = False
        else:
            conn.execute(
                "INSERT OR IGNORE INTO reel_likes (user_id, reel_id, created_at) VALUES (?, ?, ?)",
                (me, reel_id, utc_now_iso()),
            )
            is_liked = True
            if reel["user_id"] != me:
                actor = conn.execute("SELECT username FROM users WHERE id = ?", (me,)).fetchone()
                notification_payload = {
                    "actor_id": me,
                    "actor_username": actor["username"] if actor else "user",
                    "type": "reel_like",
                    "reel_id": reel_id,
                    "message": "reelingizga like bosdi",
                    "created_at": utc_now_iso(),
                }
                conn.execute(
                    "INSERT INTO notifications (recipient_id, actor_id, type, post_id, reel_id, message, is_read, created_at) VALUES (?, ?, ?, NULL, ?, ?, 0, ?)",
                    (reel["user_id"], me, "reel_like", reel_id, "reelingizga like bosdi", notification_payload["created_at"]),
                )
        likes_count = conn.execute(
            "SELECT COUNT(*) FROM reel_likes WHERE reel_id = ?", (reel_id,)
        ).fetchone()[0]
        owner_id = reel["user_id"]
    await ws_manager.broadcast({
        "type": "reel_like_updated", "reel_id": reel_id, "likes_count": likes_count,
        "actor_id": me, "is_liked": is_liked,
    })
    if notification_payload:
        await ws_manager.send_to_user(owner_id, {"type": "notification", "notification": notification_payload})
    return {"is_liked": is_liked, "likes_count": likes_count}


@app.get("/api/reels/{reel_id}/comments")
def list_reel_comments(reel_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        reel = conn.execute("SELECT user_id FROM reels WHERE id = ?", (reel_id,)).fetchone()
        if not reel:
            raise HTTPException(status_code=404, detail="Reel topilmadi.")
        _require_user_content_access(conn, reel["user_id"], me)
        rows = conn.execute(
            """SELECT c.id, c.reel_id, c.user_id, c.body, c.created_at,
                      u.username, u.full_name, u.avatar_url, u.is_verified
               FROM reel_comments c JOIN users u ON u.id = c.user_id
               WHERE c.reel_id = ? ORDER BY c.created_at ASC LIMIT 200""",
            (reel_id,),
        ).fetchall()
        comments = [{**dict(row), "is_verified": bool(row["is_verified"]), "replies": []} for row in rows]
        by_id = {c["id"]: c for c in comments}
        replies = conn.execute(
            """SELECT r.id, r.comment_id, r.user_id, r.body, r.created_at,
                      u.username, u.full_name, u.avatar_url, u.is_verified
               FROM reel_comment_replies r JOIN users u ON u.id = r.user_id
               JOIN reel_comments c ON c.id = r.comment_id
               WHERE c.reel_id = ? ORDER BY r.created_at ASC""",
            (reel_id,),
        ).fetchall()
        for r in replies:
            if r["comment_id"] in by_id:
                by_id[r["comment_id"]]["replies"].append(
                    {**dict(r), "is_verified": bool(r["is_verified"]), "is_owner": r["user_id"] == reel["user_id"]})
    return {"comments": comments}


@app.post("/api/reels/{reel_id}/comments", status_code=status.HTTP_201_CREATED)
async def create_reel_comment(reel_id: int, payload: ReelCommentRequest, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    body = payload.body.strip()
    if not body or len(body) > 600:
        raise HTTPException(status_code=400, detail="Izoh 1–600 belgi bo'lishi kerak.")
    notification_payload = None
    with get_db() as conn:
        reel = conn.execute("SELECT user_id FROM reels WHERE id = ?", (reel_id,)).fetchone()
        if not reel:
            raise HTTPException(status_code=404, detail="Reel topilmadi.")
        _require_user_content_access(conn, reel["user_id"], me)
        cursor = conn.execute(
            "INSERT INTO reel_comments (reel_id, user_id, body, created_at) VALUES (?, ?, ?, ?)",
            (reel_id, me, body, utc_now_iso()),
        )
        row = conn.execute(
            """SELECT c.id, c.reel_id, c.user_id, c.body, c.created_at,
                      u.username, u.full_name, u.avatar_url, u.is_verified
               FROM reel_comments c JOIN users u ON u.id = c.user_id WHERE c.id = ?""",
            (cursor.lastrowid,),
        ).fetchone()
        comments_count = conn.execute(
            "SELECT COUNT(*) FROM reel_comments WHERE reel_id = ?", (reel_id,)
        ).fetchone()[0]
        owner_id = reel["user_id"]
        if owner_id != me:
            notification_payload = {
                "actor_id": me, "actor_username": current_user["username"],
                "type": "reel_comment", "reel_id": reel_id,
                "message": "reelingizga izoh yozdi", "created_at": row["created_at"],
            }
            conn.execute(
                "INSERT INTO notifications (recipient_id, actor_id, type, post_id, reel_id, message, is_read, created_at) VALUES (?, ?, ?, NULL, ?, ?, 0, ?)",
                (owner_id, me, "reel_comment", reel_id, "reelingizga izoh yozdi", row["created_at"]),
            )
    comment = {**dict(row), "is_verified": bool(row["is_verified"])}
    if notification_payload:
        await ws_manager.send_to_user(owner_id, {"type": "notification", "notification": notification_payload})
    with get_db() as mention_conn:
        reel_media = mention_conn.execute("SELECT media_url FROM reels WHERE id = ?", (reel_id,)).fetchone()
        mention_targets = await _deliver_mention_messages(mention_conn, body, current_user, "reel", reel_id,
            reel_media["media_url"] if reel_media else "", "izohda")
    await _push_mention_messages(mention_targets)
    return {"comment": comment, "comments_count": comments_count}


async def _notify_reply(recipient_id: int, actor: dict, post_id, reel_id, created_at: str):
    if recipient_id == actor["id"]:
        return
    message = "izohingizga javob yozdi"
    with get_db() as conn:
        conn.execute(
            "INSERT INTO notifications (recipient_id, actor_id, type, post_id, reel_id, message, is_read, created_at) VALUES (?, ?, ?, ?, ?, ?, 0, ?)",
            (recipient_id, actor["id"], "comment_reply", post_id, reel_id, message, created_at),
        )
    await ws_manager.send_to_user(recipient_id, {"type": "notification", "notification": {
        "actor_id": actor["id"], "actor_username": actor["username"], "type": "comment_reply",
        "post_id": post_id, "reel_id": reel_id, "message": message, "created_at": created_at}})


@app.post("/api/reel-comments/{comment_id}/replies", status_code=status.HTTP_201_CREATED)
async def create_reel_comment_reply(comment_id: int, payload: ReelCommentRequest, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    body = payload.body.strip()
    if not body or len(body) > 600:
        raise HTTPException(status_code=400, detail="Javob 1–600 belgi bo'lishi kerak.")
    with get_db() as conn:
        comment = conn.execute(
            """SELECT c.user_id, c.reel_id, r.user_id AS owner_id, r.media_url
               FROM reel_comments c JOIN reels r ON r.id = c.reel_id WHERE c.id = ?""",
            (comment_id,),
        ).fetchone()
        if not comment:
            raise HTTPException(status_code=404, detail="Komment topilmadi.")
        _require_user_content_access(conn, comment["owner_id"], me)
        reply_id = conn.execute(
            "INSERT INTO reel_comment_replies (comment_id, user_id, body, created_at) VALUES (?, ?, ?, ?) RETURNING id",
            (comment_id, me, body, utc_now_iso()),
        ).fetchone()["id"]
        row = conn.execute(
            """SELECT r.id, r.comment_id, r.user_id, r.body, r.created_at,
                      u.username, u.full_name, u.avatar_url, u.is_verified
               FROM reel_comment_replies r JOIN users u ON u.id = r.user_id
               WHERE r.id = ?""",
            (reply_id,),
        ).fetchone()
        mention_targets = await _deliver_mention_messages(conn, body, current_user, "reel", comment["reel_id"],
            comment["media_url"], "izohda")
    await _notify_reply(comment["user_id"], current_user, None, comment["reel_id"], row["created_at"])
    await _push_mention_messages(mention_targets)
    return {"reply": {**dict(row), "is_verified": bool(row["is_verified"]), "is_owner": me == comment["owner_id"]}}


@app.get("/api/mention-users")
def mention_users(q: str = Query(default="", max_length=30), current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        rows = conn.execute(
            """SELECT id, username, full_name, avatar_url FROM users
               WHERE id != ? AND (username LIKE ? OR full_name LIKE ?)
               ORDER BY username LIMIT 100""",
            (current_user["id"], f"%{q}%", f"%{q}%"),
        ).fetchall()
        users = [dict(r) for r in rows if not _is_blocked(conn, current_user["id"], r["id"])]
    return {"users": users}


@app.get("/api/notifications")
def list_notifications(current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        rows = conn.execute(
            """SELECT n.id, n.type, n.post_id, n.reel_id, n.message, n.is_read, n.created_at,
                      u.username AS actor_username, u.full_name AS actor_full_name,
                      u.avatar_url AS actor_avatar_url,
                      p.image_url AS post_image_url, r.media_url AS reel_media_url
               FROM notifications n JOIN users u ON u.id = n.actor_id
               LEFT JOIN posts p ON p.id = n.post_id
               LEFT JOIN reels r ON r.id = n.reel_id
               WHERE n.recipient_id = ? ORDER BY n.created_at DESC LIMIT 100""",
            (me,),
        ).fetchall()
        unread = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE recipient_id = ? AND is_read = 0", (me,)
        ).fetchone()[0]
    return {"notifications": [{**dict(row), "is_read": bool(row["is_read"])} for row in rows], "unread_count": unread}


@app.post("/api/notifications/read")
def mark_notifications_read(current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        conn.execute("UPDATE notifications SET is_read = 1 WHERE recipient_id = ?", (current_user["id"],))
    return {"success": True}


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
        if not row or _is_blocked(conn, row["id"], me):
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        uid = row["id"]
        user = _serialize_user_stats(conn, uid, me)
        can_view_content = _can_view_user_content(conn, uid, me)
        user["can_view_content"] = can_view_content
        reposts = []
        if can_view_content:
            post_rows = conn.execute("SELECT id FROM posts WHERE user_id = ? ORDER BY created_at DESC", (uid,)).fetchall()
            posts = [_fetch_post_dict(conn, r["id"], me, preview_comments=0) for r in post_rows]
            reel_rows = conn.execute("SELECT id FROM reels WHERE user_id = ? ORDER BY created_at DESC", (uid,)).fetchall()
            reels = [_fetch_reel_dict(conn, r["id"], me) for r in reel_rows]
            repost_rows = conn.execute(
                """
                SELECT 'post' AS content_type, pr.post_id AS content_id, pr.created_at AS reposted_at,
                       p.user_id AS owner_id
                FROM post_reposts pr JOIN posts p ON p.id = pr.post_id
                WHERE pr.user_id = ?
                UNION ALL
                SELECT 'reel' AS content_type, rr.reel_id AS content_id, rr.created_at AS reposted_at,
                       r.user_id AS owner_id
                FROM reel_reposts rr JOIN reels r ON r.id = rr.reel_id
                WHERE rr.user_id = ?
                ORDER BY reposted_at DESC
                LIMIT 100
                """,
                (uid, uid),
            ).fetchall()
            for repost_row in repost_rows:
                if not _can_view_user_content(conn, int(repost_row["owner_id"]), me):
                    continue
                if repost_row["content_type"] == "post":
                    content = _fetch_post_dict(conn, int(repost_row["content_id"]), me, preview_comments=0)
                else:
                    content = _fetch_reel_dict(conn, int(repost_row["content_id"]), me)
                if content:
                    content["content_type"] = repost_row["content_type"]
                    content["reposted_at"] = repost_row["reposted_at"]
                    reposts.append(content)
        else:
            posts, reels, reposts = [], [], []
    return {
        "user": user,
        "posts": [p for p in posts if p],
        "reels": [r for r in reels if r],
        "reposts": reposts,
    }



@app.post("/api/verification/telegram/activate")
def activate_telegram_verification(
    payload: TelegramVerificationActivateRequest,
    x_admin_secret: Optional[str] = Header(default=None, alias="X-Admin-Secret"),
):
    """Activate a paid Kadiragram badge after the bot admin verifies the payment."""
    expected = os.getenv("VERIFY_API_SECRET", "").strip()
    if not expected or not x_admin_secret or not hmac.compare_digest(x_admin_secret, expected):
        raise HTTPException(status_code=401, detail="Ruxsat berilmadi.")
    if payload.months not in (1, 12):
        raise HTTPException(status_code=400, detail="Tarif muddati noto'g'ri.")
    email = payload.email.strip().lower()
    username = payload.username.strip().lstrip("@").lower()
    if not email or not username:
        raise HTTPException(status_code=400, detail="Email va username talab qilinadi.")
    now = datetime.now(timezone.utc)
    with get_db() as conn:
        user = conn.execute(
            "SELECT id, username FROM users WHERE LOWER(email) = ? AND LOWER(username) = ?",
            (email, username),
        ).fetchone()
        if not user:
            raise HTTPException(status_code=404, detail="Email va username mos akkaunt topilmadi.")
        existing = conn.execute(
            "SELECT expires_at FROM user_verifications WHERE user_id = ?",
            (user["id"],),
        ).fetchone()
        start = now
        if existing:
            try:
                old_expiry = datetime.fromisoformat(str(existing["expires_at"]).replace("Z", "+00:00"))
                if old_expiry.tzinfo is None:
                    old_expiry = old_expiry.replace(tzinfo=timezone.utc)
                if old_expiry > start:
                    start = old_expiry
            except (TypeError, ValueError):
                pass
        expiry = start + timedelta(days=30 if payload.months == 1 else 365)
        expires_at = expiry.isoformat()
        conn.execute(
            "INSERT INTO user_verifications (user_id, expires_at, updated_at) VALUES (?, ?, ?) "
            "ON CONFLICT(user_id) DO UPDATE SET expires_at = excluded.expires_at, updated_at = excluded.updated_at",
            (user["id"], expires_at, now.isoformat()),
        )
        conn.execute("UPDATE users SET is_verified = 1 WHERE id = ?", (user["id"],))
    return {"status": "activated", "username": user["username"], "expires_at": expires_at}


@app.get("/api/profiles")
def get_profile_by_query(username: str = Query(...), current_user: dict = Depends(get_current_user)):
    return _get_profile_by_username(username, current_user["id"])


@app.get("/api/users/me/activity")
def get_my_activity(
    kind: str = Query(default="likes"),
    current_user: dict = Depends(get_current_user),
):
    if kind not in {"likes", "comments"}:
        raise HTTPException(status_code=400, detail="Faollik turi noto'g'ri.")
    me = int(current_user["id"])
    with get_db() as conn:
        if kind == "likes":
            rows = conn.execute(
                """
                SELECT 'post' AS content_kind, p.id AS content_id, p.image_url AS media_url,
                       p.caption AS caption, u.username AS owner_username,
                       l.created_at AS activity_at, '' AS activity_text
                FROM likes l
                JOIN posts p ON p.id = l.post_id
                JOIN users u ON u.id = p.user_id
                WHERE l.user_id = ?
                  AND (u.is_private = 0 OR p.user_id = ?
                       OR EXISTS (SELECT 1 FROM follows f
                                  WHERE f.follower_id = ? AND f.following_id = p.user_id))
                UNION ALL
                SELECT 'reel' AS content_kind, r.id AS content_id, r.media_url AS media_url,
                       r.caption AS caption, u.username AS owner_username,
                       rl.created_at AS activity_at, '' AS activity_text
                FROM reel_likes rl
                JOIN reels r ON r.id = rl.reel_id
                JOIN users u ON u.id = r.user_id
                WHERE rl.user_id = ?
                  AND (u.is_private = 0 OR r.user_id = ?
                       OR EXISTS (SELECT 1 FROM follows f
                                  WHERE f.follower_id = ? AND f.following_id = r.user_id))
                ORDER BY activity_at DESC
                LIMIT 100
                """,
                (me, me, me, me, me, me),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT 'post' AS content_kind, p.id AS content_id, p.image_url AS media_url,
                       p.caption AS caption, u.username AS owner_username,
                       c.created_at AS activity_at, c.body AS activity_text
                FROM comments c
                JOIN posts p ON p.id = c.post_id
                JOIN users u ON u.id = p.user_id
                WHERE c.user_id = ?
                  AND (u.is_private = 0 OR p.user_id = ?
                       OR EXISTS (SELECT 1 FROM follows f
                                  WHERE f.follower_id = ? AND f.following_id = p.user_id))
                UNION ALL
                SELECT 'reel' AS content_kind, r.id AS content_id, r.media_url AS media_url,
                       r.caption AS caption, u.username AS owner_username,
                       rc.created_at AS activity_at, rc.body AS activity_text
                FROM reel_comments rc
                JOIN reels r ON r.id = rc.reel_id
                JOIN users u ON u.id = r.user_id
                WHERE rc.user_id = ?
                  AND (u.is_private = 0 OR r.user_id = ?
                       OR EXISTS (SELECT 1 FROM follows f
                                  WHERE f.follower_id = ? AND f.following_id = r.user_id))
                ORDER BY activity_at DESC
                LIMIT 100
                """,
                (me, me, me, me, me, me),
            ).fetchall()
    return {"items": [dict(row) for row in rows], "kind": kind}


@app.get("/api/users/me/profile")
def get_my_profile(current_user: dict = Depends(get_current_user)):
    """Joriy foydalanuvchining profilini username qidiruvisiz qaytaradi."""
    return _get_profile_by_username(current_user["username"], current_user["id"])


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
def serve_upload(
    file_path: str,
    request: Request,
    media_token: Optional[str] = Query(default=None),
):
    uploads_root = UPLOADS_DIR.resolve()
    full_path = (uploads_root / file_path).resolve()
    try:
        full_path.relative_to(uploads_root)
    except ValueError:
        raise HTTPException(status_code=404, detail="Fayl topilmadi.")
    if not full_path.is_file():
        _restore_media(file_path.replace("\\", "/"), full_path)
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
            viewer_id = get_media_token_user_id(media_token, upload_url)
            if viewer_id and _is_blocked(conn, owner_id, viewer_id):
                raise HTTPException(status_code=404, detail="Fayl topilmadi.")
            private = conn.execute("SELECT is_private FROM users WHERE id = ?", (owner_id,)).fetchone()
            if private and private["is_private"]:
                if not viewer_id:
                    raise HTTPException(status_code=401, detail="Yopiq akkaunt kontentini ko'rish uchun ruxsat kerak.")
                _require_user_content_access(conn, owner_id, viewer_id)
    # Browsers request byte ranges for video playback, scrubbing and previews.
    # Honor a single Range header so mobile Safari can stream MP4 reliably.
    range_header = request.headers.get("range")
    if range_header:
        match = re.fullmatch(r"bytes=(\d*)-(\d*)", range_header.strip())
        file_size = full_path.stat().st_size
        if not match or (not match.group(1) and not match.group(2)):
            raise HTTPException(status_code=416, detail="Video diapazoni noto'g'ri.", headers={"Content-Range": f"bytes */{file_size}"})
        if not match.group(1):
            suffix_length = int(match.group(2))
            start = max(0, file_size - suffix_length)
            end = file_size - 1
        else:
            start = int(match.group(1))
            end = min(int(match.group(2)) if match.group(2) else file_size - 1, file_size - 1)
        if start >= file_size or end < start:
            raise HTTPException(status_code=416, detail="Video diapazoni mavjud emas.", headers={"Content-Range": f"bytes */{file_size}"})
        length = end - start + 1

        def stream_file():
            with full_path.open("rb") as source:
                source.seek(start)
                remaining = length
                while remaining > 0:
                    chunk = source.read(min(1024 * 1024, remaining))
                    if not chunk:
                        break
                    remaining -= len(chunk)
                    yield chunk

        media_type = mimetypes.guess_type(full_path.name)[0] or "application/octet-stream"
        return StreamingResponse(
            stream_file(),
            status_code=206,
            media_type=media_type,
            headers={
                "Accept-Ranges": "bytes",
                "Content-Length": str(length),
                "Content-Range": f"bytes {start}-{end}/{file_size}",
            },
        )
    return FileResponse(str(full_path), headers={"Accept-Ranges": "bytes"})


app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")


@app.get("/styles.css")
def serve_stylesheet():
    return FileResponse(str(FRONTEND_DIR / "styles.css"))



@app.post("/api/follows")
async def toggle_follow(username: str = Query(...), current_user: dict = Depends(get_current_user)):
    me = int(current_user["id"])
    clean = username.strip().lstrip("@")
    notification_payload = None
    with get_db() as conn:
        target = conn.execute("SELECT id, username, is_private FROM users WHERE username = ?", (clean,)).fetchone()
        if not target or int(target["id"]) == me or _is_blocked(conn, me, int(target["id"])):
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        target_id = int(target["id"])
        following = conn.execute("SELECT 1 FROM follows WHERE follower_id = ? AND following_id = ?", (me, target_id)).fetchone()
        pending = conn.execute("SELECT 1 FROM follow_requests WHERE requester_id = ? AND target_id = ?", (me, target_id)).fetchone()
        if following:
            conn.execute("DELETE FROM follows WHERE follower_id = ? AND following_id = ?", (me, target_id))
            is_following = False
            request_pending = False
        elif pending:
            conn.execute("DELETE FROM follow_requests WHERE requester_id = ? AND target_id = ?", (me, target_id))
            is_following = False
            request_pending = False
        elif target["is_private"]:
            created_at = utc_now_iso()
            conn.execute("INSERT OR IGNORE INTO follow_requests (requester_id, target_id, created_at) VALUES (?, ?, ?)", (me, target_id, created_at))
            is_following = False
            request_pending = True
            notification_payload = {"actor_id": me, "actor_username": current_user["username"], "type": "follow_request", "message": "sizga obuna bo'lishni so'radi", "created_at": created_at}
            conn.execute("INSERT INTO notifications (recipient_id, actor_id, type, post_id, reel_id, message, is_read, created_at) VALUES (?, ?, 'follow_request', NULL, NULL, ?, 0, ?)", (target_id, me, "sizga obuna bo'lishni so'radi", created_at))
        else:
            created_at = utc_now_iso()
            conn.execute("INSERT OR IGNORE INTO follows (follower_id, following_id, created_at) VALUES (?, ?, ?)", (me, target_id, created_at))
            is_following = True
            request_pending = False
            notification_payload = {"actor_id": me, "actor_username": current_user["username"], "type": "follow", "message": "sizga obuna bo'ldi", "created_at": created_at}
            conn.execute("INSERT INTO notifications (recipient_id, actor_id, type, post_id, reel_id, message, is_read, created_at) VALUES (?, ?, 'follow', NULL, NULL, ?, 0, ?)", (target_id, me, "sizga obuna bo'ldi", created_at))
        followers_count = conn.execute("SELECT COUNT(*) FROM follows WHERE following_id = ?", (target_id,)).fetchone()[0]
    if notification_payload:
        await ws_manager.send_to_user(target_id, {"type": "notification", "notification": notification_payload})
    return {"is_following": is_following, "request_pending": request_pending, "followers_count": followers_count}


@app.get("/api/followers")
def list_followers(username: str = Query(...), current_user: dict = Depends(get_current_user)):
    clean = username.strip().lstrip("@")
    me = int(current_user["id"])
    with get_db() as conn:
        target = conn.execute("SELECT id FROM users WHERE username = ?", (clean,)).fetchone()
        if not target or _is_blocked(conn, me, int(target["id"])):
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        rows = conn.execute(
            """SELECT u.id, u.username, u.full_name, u.avatar_url, u.is_verified,
                      EXISTS(SELECT 1 FROM follows mine WHERE mine.follower_id = ? AND mine.following_id = u.id) AS is_following
               FROM follows f JOIN users u ON u.id = f.follower_id
               WHERE f.following_id = ? AND NOT EXISTS (
                   SELECT 1 FROM blocked_users b WHERE (b.blocker_id = ? AND b.blocked_id = u.id)
                     OR (b.blocker_id = u.id AND b.blocked_id = ?))
               ORDER BY f.created_at DESC""",
            (me, target["id"], me, me),
        ).fetchall()
    return {"users": [{**dict(row), "is_verified": bool(row["is_verified"]), "is_following": bool(row["is_following"])} for row in rows]}


@app.get("/api/following")
def list_following(username: str = Query(...), current_user: dict = Depends(get_current_user)):
    clean = username.strip().lstrip("@")
    me = int(current_user["id"])
    with get_db() as conn:
        target = conn.execute("SELECT id FROM users WHERE username = ?", (clean,)).fetchone()
        if not target or _is_blocked(conn, me, int(target["id"])):
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        rows = conn.execute(
            """SELECT u.id, u.username, u.full_name, u.avatar_url, u.is_verified,
                      EXISTS(SELECT 1 FROM follows mine WHERE mine.follower_id = ? AND mine.following_id = u.id) AS is_following
               FROM follows f JOIN users u ON u.id = f.following_id
               WHERE f.follower_id = ? AND NOT EXISTS (
                   SELECT 1 FROM blocked_users b WHERE (b.blocker_id = ? AND b.blocked_id = u.id)
                     OR (b.blocker_id = u.id AND b.blocked_id = ?))
               ORDER BY f.created_at DESC""",
            (me, target["id"], me, me),
        ).fetchall()
    return {"users": [{**dict(row), "is_verified": bool(row["is_verified"]), "is_following": bool(row["is_following"])} for row in rows]}


@app.get("/api/follow-requests")
def list_follow_requests(current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        rows = conn.execute(
            """SELECT fr.id, u.id AS user_id, u.username, u.full_name, u.avatar_url, u.is_verified, fr.created_at
               FROM follow_requests fr JOIN users u ON u.id = fr.requester_id
               WHERE fr.target_id = ? ORDER BY fr.created_at DESC""",
            (current_user["id"],),
        ).fetchall()
    return {"requests": [{**dict(row), "id": row["id"], "is_verified": bool(row["is_verified"])} for row in rows]}


@app.post("/api/follow-requests/{request_id}/accept")
async def accept_follow_request(request_id: int, current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        request = conn.execute("SELECT requester_id FROM follow_requests WHERE id = ? AND target_id = ?", (request_id, current_user["id"])).fetchone()
        if not request:
            raise HTTPException(status_code=404, detail="Obuna so'rovi topilmadi.")
        requester_id = int(request["requester_id"])
        created_at = utc_now_iso()
        conn.execute("INSERT OR IGNORE INTO follows (follower_id, following_id, created_at) VALUES (?, ?, ?)", (requester_id, current_user["id"], created_at))
        conn.execute("DELETE FROM follow_requests WHERE id = ?", (request_id,))
        payload = {"actor_id": int(current_user["id"]), "actor_username": current_user["username"], "type": "follow_accepted", "message": "obuna so'rovingizni qabul qildi", "created_at": created_at}
        conn.execute("INSERT INTO notifications (recipient_id, actor_id, type, post_id, reel_id, message, is_read, created_at) VALUES (?, ?, 'follow_accepted', NULL, NULL, ?, 0, ?)", (requester_id, current_user["id"], "obuna so'rovingizni qabul qildi", created_at))
    await ws_manager.send_to_user(requester_id, {"type": "notification", "notification": payload})
    return {"success": True}


@app.delete("/api/follow-requests/{request_id}")
def reject_follow_request(request_id: int, current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        result = conn.execute("DELETE FROM follow_requests WHERE id = ? AND target_id = ?", (request_id, current_user["id"]))
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Obuna so'rovi topilmadi.")
    return {"success": True}


@app.post("/api/users/{username}/block")
def block_user(username: str, current_user: dict = Depends(get_current_user)):
    me = int(current_user["id"])
    with get_db() as conn:
        target = conn.execute("SELECT id FROM users WHERE username = ?", (username.strip().lstrip("@"),)).fetchone()
        if not target or int(target["id"]) == me:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        blocked_id = int(target["id"])
        conn.execute("INSERT OR IGNORE INTO blocked_users (blocker_id, blocked_id, created_at) VALUES (?, ?, ?)", (me, blocked_id, utc_now_iso()))
        conn.execute("DELETE FROM follows WHERE (follower_id = ? AND following_id = ?) OR (follower_id = ? AND following_id = ?)", (me, blocked_id, blocked_id, me))
        conn.execute("DELETE FROM follow_requests WHERE (requester_id = ? AND target_id = ?) OR (requester_id = ? AND target_id = ?)", (me, blocked_id, blocked_id, me))
    return {"blocked": True}


@app.delete("/api/users/{username}/block")
def unblock_user(username: str, current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        target = conn.execute("SELECT id FROM users WHERE username = ?", (username.strip().lstrip("@"),)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        conn.execute("DELETE FROM blocked_users WHERE blocker_id = ? AND blocked_id = ?", (current_user["id"], target["id"]))
    return {"blocked": False}


@app.post("/api/blocks/{target_id}")
def block_user_by_id(target_id: int, current_user: dict = Depends(get_current_user)):
    """Create a block record; keep this operation independent of follow tables."""
    me = int(current_user["id"])
    if target_id == me:
        raise HTTPException(status_code=400, detail="O'zingizni bloklay olmaysiz.")
    with get_db() as conn:
        target = conn.execute("SELECT id FROM users WHERE id = ?", (target_id,)).fetchone()
        if target is None:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        conn.execute(
            "INSERT INTO blocked_users (blocker_id, blocked_id, created_at) VALUES (?, ?, ?) "
            "ON CONFLICT (blocker_id, blocked_id) DO NOTHING",
            (me, target_id, utc_now_iso()),
        )
    return {"blocked": True}


@app.delete("/api/blocks/{target_id}")
def unblock_user_by_id(target_id: int, current_user: dict = Depends(get_current_user)):
    me = int(current_user["id"])
    with get_db() as conn:
        conn.execute(
            "DELETE FROM blocked_users WHERE blocker_id = ? AND blocked_id = ?",
            (me, target_id),
        )
    return {"blocked": False}


@app.get("/api/blocks")
def list_blocked_users(current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        rows = conn.execute(
            """SELECT u.id, u.username, u.full_name, u.avatar_url FROM blocked_users b
               JOIN users u ON u.id = b.blocked_id WHERE b.blocker_id = ? ORDER BY b.created_at DESC""",
            (current_user["id"],),
        ).fetchall()
    return {"users": [dict(row) for row in rows]}


@app.get("/app.js")
def serve_frontend_script():
    return FileResponse(str(FRONTEND_DIR / "app.js"))


@app.get("/live.js")
def serve_live_script():
    return FileResponse(str(FRONTEND_DIR / "live.js"), media_type="application/javascript")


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
