"""Kadiragram — social network backend (FastAPI + WebSocket + SQLite)."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sqlite3
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional
from urllib.error import URLError
from urllib.parse import quote, urlencode, urlsplit
from urllib.request import Request, urlopen

from dotenv import load_dotenv
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    HTTPException,
    Query,
    Request as FastAPIRequest,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps, UnidentifiedImageError

load_dotenv(Path(__file__).resolve().parent.parent / ".env")

from .auth import (
    create_token,
    create_media_token,
    get_current_user,
    get_media_token_user_id,
    get_user_from_token_str,
    hash_password,
    verify_password,
)
from .database import BASE_DIR, UPLOADS_DIR, get_db, init_db, utc_now_iso
from .mailer import send_otp_email
from .models import (
    CommentCreateRequest,
    DirectMessageCreateRequest,
    LoginRequest,
    OtpRequest,
    OtpVerifyRequest,
    ProfileUpdateRequest,
    normalize_filter,
)
from .seed import seed_if_empty, seed_reels_if_empty

FRONTEND_DIR = BASE_DIR / "frontend"
MAX_IMAGE_BYTES = 12 * 1024 * 1024  # 12 MB
MAX_VIDEO_BYTES = 45 * 1024 * 1024  # 45 MB
ALLOWED_VIDEO_EXTS = {".mp4", ".webm", ".mov", ".m4v"}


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
            u.is_private,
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


def _create_notification(
    conn: sqlite3.Connection,
    recipient_id: int,
    actor_id: int,
    notif_type: str,
    message: str,
    post_id: Optional[int] = None,
) -> Optional[dict[str, Any]]:
    if recipient_id == actor_id:
        return None
    created_at = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO notifications (recipient_id, actor_id, type, post_id, message, is_read, created_at)
        VALUES (?, ?, ?, ?, ?, 0, ?)
        """,
        (recipient_id, actor_id, notif_type, post_id, message, created_at),
    )
    row = conn.execute(
        """
        SELECT n.id, n.recipient_id, n.actor_id, n.type, n.post_id, n.message, n.is_read, n.created_at,
               u.username AS actor_username, u.full_name AS actor_full_name,
               u.avatar_url AS actor_avatar_url, u.is_verified AS actor_is_verified,
               p.image_url AS post_image_url
        FROM notifications n
        JOIN users u ON u.id = n.actor_id
        LEFT JOIN posts p ON p.id = n.post_id
        WHERE n.id = ?
        """,
        (cur.lastrowid,),
    ).fetchone()
    if not row:
        return None
    data = dict(row)
    data["is_read"] = bool(data["is_read"])
    data["actor_is_verified"] = bool(data["actor_is_verified"])
    return data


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


# ---------------------------------------------------------------------------
# WebSocket
# ---------------------------------------------------------------------------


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
            # Keep connection alive; ignore client pings or respond with pong
            data = await websocket.receive_text()
            if data == "ping":
                await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        await ws_manager.disconnect(user_id, websocket)
    except Exception:
        await ws_manager.disconnect(user_id, websocket)


# ---------------------------------------------------------------------------
# Health & Auth
# ---------------------------------------------------------------------------


@app.get("/api/health")
def health_check():
    return {"status": "ok", "service": "kadr", "time": utc_now_iso()}


def _hash_otp_code(email: str, code: str) -> str:
    return hashlib.sha256(f"kadr-otp:{email.lower()}:{code}".encode("utf-8")).hexdigest()


def _make_unique_username(conn: sqlite3.Connection, email: str) -> str:
    base = re.sub(r"[^a-zA-Z0-9._]", "", email.split("@", 1)[0].lower())
    if len(base) < 3:
        base = f"{base}user"
    base = base[:24]
    candidate = base
    counter = 1
    while conn.execute("SELECT 1 FROM users WHERE username = ?", (candidate,)).fetchone():
        candidate = f"{base[:20]}{counter}"
        counter += 1
    return candidate


def _auto_follow_featured(conn: sqlite3.Connection, user_id: int, created_at: str) -> None:
    demo_rows = conn.execute(
        "SELECT id FROM users WHERE username IN ('azizbek', 'malika', 'jasur') AND id != ?",
        (user_id,),
    ).fetchall()
    for r in demo_rows:
        conn.execute(
            "INSERT OR IGNORE INTO follows (follower_id, following_id, created_at) VALUES (?, ?, ?)",
            (user_id, r["id"], created_at),
        )


def _render_external_origin() -> Optional[str]:
    external_url = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
    if not external_url:
        return None
    parsed = urlsplit(external_url)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


def _google_callback_origin() -> Optional[str]:
    render_origin = _render_external_origin()
    if render_origin:
        return render_origin

    redirect_uri = os.environ.get("GOOGLE_REDIRECT_URI", "").strip()
    parsed = urlsplit(redirect_uri)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.netloc
        or not parsed.hostname
        or parsed.username
        or parsed.password
    ):
        return None
    if (parsed.hostname or "").lower() in {"localhost", "127.0.0.1", "::1"}:
        return None
    return f"{parsed.scheme}://{parsed.netloc}"


def _google_oauth_settings() -> tuple[str, str, str, str]:
    client_id = os.environ.get("GOOGLE_CLIENT_ID", "").strip()
    client_secret = os.environ.get("GOOGLE_CLIENT_SECRET", "").strip()
    redirect_uri = os.environ.get("GOOGLE_REDIRECT_URI", "").strip()
    session_secret = os.environ.get("SESSION_SECRET", "").strip()
    render_origin = _render_external_origin()
    if render_origin:
        redirect_uri = f"{render_origin}/auth/google/callback"

    missing_settings = [
        name
        for name, value in (
            ("GOOGLE_CLIENT_ID", client_id),
            ("GOOGLE_CLIENT_SECRET", client_secret),
            ("GOOGLE_REDIRECT_URI", redirect_uri),
            ("SESSION_SECRET", session_secret),
        )
        if not value
    ]
    if missing_settings:
        location = (
            "Render Dashboard > Environment"
            if render_origin
            else ".env fayli"
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Google orqali kirish sozlanmagan. "
                f"{location} bo'limida quyidagilarni sozlang: {', '.join(missing_settings)}."
            ),
        )
    return client_id, client_secret, redirect_uri, session_secret


def _google_json_request(request: Request) -> dict[str, Any]:
    with urlopen(request, timeout=10) as response:
        payload = json.loads(response.read(65536).decode("utf-8"))
    if not isinstance(payload, dict):
        raise ValueError("Google javobi noto'g'ri formatda.")
    return payload


def _google_frontend_origin(frontend_origin: Optional[str], request: FastAPIRequest) -> str:
    backend_origin = (
        _google_callback_origin()
        or _render_external_origin()
        or f"{request.url.scheme}://{request.url.netloc}"
    )
    if not frontend_origin:
        return backend_origin

    parsed = urlsplit(frontend_origin)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.username
        or parsed.password
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
    ):
        raise HTTPException(status_code=400, detail="Frontend manzili noto'g'ri.")
    origin = f"{parsed.scheme}://{parsed.netloc}"
    if origin == backend_origin:
        return origin
    try:
        port = parsed.port
    except ValueError:
        port = None
    if (
        parsed.scheme == "http"
        and port is not None
        and 5500 <= port <= 5509
        and (
            (parsed.hostname or "").lower() in {"localhost", "127.0.0.1"}
            or (parsed.hostname or "").lower() == (request.url.hostname or "").lower()
        )
    ):
        return origin
    raise HTTPException(status_code=400, detail="Frontend manzili ruxsat etilmagan.")


def _google_auth_redirect(
    frontend_origin: str,
    token: Optional[str] = None,
    error: Optional[str] = None,
) -> RedirectResponse:
    if token:
        return RedirectResponse(f"{frontend_origin}/#google-auth={quote(token, safe='')}", status_code=303)
    return RedirectResponse(
        f"{frontend_origin}/#google-auth-error={quote(error or 'failed', safe='')}",
        status_code=303,
    )


@app.get("/api/auth/google")
def google_login(request: FastAPIRequest, frontend_origin: Optional[str] = None):
    client_id, _, redirect_uri, session_secret = _google_oauth_settings()
    frontend_origin = _google_frontend_origin(frontend_origin, request)
    callback_host = (urlsplit(redirect_uri).hostname or "").lower()
    frontend_host = (urlsplit(frontend_origin).hostname or "").lower()
    if callback_host in {"localhost", "127.0.0.1", "::1"} and frontend_host not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        return _google_auth_redirect(frontend_origin, error="phone-requires-render")
    state = secrets.token_urlsafe(32)
    encoded_origin = base64.urlsafe_b64encode(frontend_origin.encode("utf-8")).rstrip(b"=").decode("ascii")
    state_signature = hmac.new(
        session_secret.encode("utf-8"),
        f"{state}.{encoded_origin}".encode("ascii"),
        hashlib.sha256,
    ).hexdigest()
    oauth_url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": "openid email profile",
            "state": state,
            "prompt": "select_account",
        }
    )
    response = RedirectResponse(oauth_url, status_code=302)
    response.set_cookie(
        "google_oauth_state",
        f"{state}.{encoded_origin}.{state_signature}",
        max_age=600,
        httponly=True,
        secure=frontend_origin.startswith("https://"),
        samesite="lax",
        path="/",
    )
    return response


@app.get("/api/auth/google/callback")
@app.get("/auth/google/callback")
def google_login_callback(
    request: FastAPIRequest,
    code: Optional[str] = None,
    state: Optional[str] = None,
    error: Optional[str] = None,
):
    try:
        client_id, client_secret, redirect_uri, session_secret = _google_oauth_settings()
    except HTTPException:
        return _google_auth_redirect(f"{request.url.scheme}://{request.url.netloc}", error="failed")

    backend_origin = (
        _google_callback_origin()
        or _render_external_origin()
        or f"{request.url.scheme}://{request.url.netloc}"
    )
    cookie_parts = request.cookies.get("google_oauth_state", "").split(".")
    frontend_origin = backend_origin
    valid_state = False
    if len(cookie_parts) == 3 and state:
        cookie_state, encoded_origin, cookie_signature = cookie_parts
        try:
            expected_signature = hmac.new(
                session_secret.encode("utf-8"),
                f"{cookie_state}.{encoded_origin}".encode("ascii"),
                hashlib.sha256,
            ).hexdigest()
            padding = "=" * (-len(encoded_origin) % 4)
            decoded_origin = base64.urlsafe_b64decode(encoded_origin + padding).decode("utf-8")
            candidate_origin = _google_frontend_origin(decoded_origin, request)
            valid_state = (
                hmac.compare_digest(cookie_state, state)
                and hmac.compare_digest(cookie_signature, expected_signature)
            )
        except (HTTPException, ValueError, UnicodeError):
            valid_state = False
        if valid_state:
            frontend_origin = candidate_origin

    response = _google_auth_redirect(
        frontend_origin,
        error="cancelled" if error == "access_denied" and valid_state else "failed",
    )
    response.delete_cookie("google_oauth_state", path="/")
    if error or not code or not state or not valid_state:
        return response

    try:
        token_data = _google_json_request(
            Request(
                "https://oauth2.googleapis.com/token",
                data=urlencode(
                    {
                        "code": code,
                        "client_id": client_id,
                        "client_secret": client_secret,
                        "redirect_uri": redirect_uri,
                        "grant_type": "authorization_code",
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/x-www-form-urlencoded"},
                method="POST",
            )
        )
        access_token = token_data.get("access_token")
        if not isinstance(access_token, str) or not access_token:
            return response
        google_user = _google_json_request(
            Request(
                "https://openidconnect.googleapis.com/v1/userinfo",
                headers={"Authorization": f"Bearer {access_token}"},
            )
        )
        email = google_user.get("email")
        google_id = google_user.get("sub")
        email_verified = google_user.get("email_verified") is True or google_user.get("email_verified") == "true"
        if (
            not email_verified
            or not isinstance(email, str)
            or "@" not in email
            or not isinstance(google_id, str)
            or not google_id
        ):
            return response
    except (OSError, URLError, ValueError):
        return response

    email = email.strip().lower()
    full_name = google_user.get("name")
    if not isinstance(full_name, str) or len(full_name.strip()) < 2:
        full_name = email.split("@", 1)[0].replace(".", " ").replace("_", " ").title()
    full_name = full_name.strip()[:60]
    picture = google_user.get("picture")
    avatar_url = picture if isinstance(picture, str) and picture.startswith("https://") else ""
    created_at = utc_now_iso()

    with get_db() as conn:
        user_row = conn.execute(
            "SELECT id, username FROM users WHERE email = ?",
            (email,),
        ).fetchone()
        if user_row:
            user_id = user_row["id"]
            username = user_row["username"]
        else:
            username = _make_unique_username(conn, email)
            password_hash = hash_password(secrets.token_urlsafe(32))
            cursor = conn.execute(
                """
                INSERT INTO users (username, email, full_name, password_hash, bio, website, avatar_url, is_verified, created_at)
                VALUES (?, ?, ?, ?, '', '', ?, 0, ?)
                """,
                (username, email, full_name, password_hash, avatar_url, created_at),
            )
            user_id = cursor.lastrowid
            _auto_follow_featured(conn, user_id, created_at)
        user = _serialize_user_stats(conn, user_id, user_id)

    token = create_token(user_id, username)
    return _google_auth_redirect(frontend_origin, token=token)


@app.post("/api/auth/request-otp")
def request_otp(payload: OtpRequest):
    email = payload.email.strip().lower()
    now = datetime.now(timezone.utc)
    expires = now + timedelta(minutes=10)
    code = f"{secrets.randbelow(900000) + 100000}"
    code_hash = _hash_otp_code(email, code)

    with get_db() as conn:
        existing = conn.execute("SELECT id, password_hash FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            if not verify_password(payload.password, existing["password_hash"]):
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Bu email uchun kiritilgan parol noto'g'ri.",
                )
            pending_pw_hash = ""
        else:
            pending_pw_hash = hash_password(payload.password)

        # Invalidate previous unused codes for this email
        conn.execute("UPDATE email_otp_codes SET is_used = 1 WHERE email = ? AND is_used = 0", (email,))
        conn.execute(
            """
            INSERT INTO email_otp_codes (email, code_hash, pending_password_hash, attempts, is_used, expires_at, created_at)
            VALUES (?, ?, ?, 0, 0, ?, ?)
            """,
            (email, code_hash, pending_pw_hash, expires.isoformat(), now.isoformat()),
        )

    mail_result = send_otp_email(email, code)
    if mail_result.get("channel") == "error":
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail=f"Email yuborishda xatolik: {mail_result['error']}. .env SMTP sozlamalarini tekshiring.",
        )
    sent_real_email = mail_result.get("sent_real_email") is True

    response: dict[str, Any] = {
        "ok": True,
        "email": email,
        "expires_in": 600,
        "sent_real_email": sent_real_email,
    }
    if sent_real_email:
        response["message"] = f"6 xonali tasdiqlash kodi {email} manziliga yuborildi."
    else:
        response["message"] = (
            "SMTP hali sozlanmagan (lokal demo rejim). Kod server terminaliga chiqarildi."
        )
        response["dev_mode"] = True
        response["dev_code"] = code
    return response


@app.post("/api/auth/verify-otp")
def verify_otp(payload: OtpVerifyRequest):
    email = payload.email.strip().lower()
    now_iso = utc_now_iso()
    with get_db() as conn:
        otp_row = conn.execute(
            """
            SELECT * FROM email_otp_codes
            WHERE email = ? AND is_used = 0
            ORDER BY id DESC LIMIT 1
            """,
            (email,),
        ).fetchone()
        if not otp_row:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Tasdiqlash kodi topilmadi. Qaytadan kod so'rang.",
            )
        if otp_row["expires_at"] < now_iso:
            conn.execute("UPDATE email_otp_codes SET is_used = 1 WHERE id = ?", (otp_row["id"],))
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Kodning amal qilish muddati tugagan. Qaytadan kod yuboring.",
            )
        if otp_row["attempts"] >= 5:
            conn.execute("UPDATE email_otp_codes SET is_used = 1 WHERE id = ?", (otp_row["id"],))
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Juda ko'p noto'g'ri urinish. Yangi kod so'rang.",
            )

        expected_hash = _hash_otp_code(email, payload.code)
        if not hmac.compare_digest(expected_hash, otp_row["code_hash"]):
            conn.execute("UPDATE email_otp_codes SET attempts = attempts + 1 WHERE id = ?", (otp_row["id"],))
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Tasdiqlash kodi noto'g'ri. Qaytadan tekshiring.",
            )

        conn.execute("UPDATE email_otp_codes SET is_used = 1 WHERE id = ?", (otp_row["id"],))

        user_row = conn.execute("SELECT id, username FROM users WHERE email = ?", (email,)).fetchone()
        if user_row:
            user_id = user_row["id"]
            username = user_row["username"]
        else:
            username = _make_unique_username(conn, email)
            full_name = email.split("@", 1)[0].replace(".", " ").replace("_", " ").title()[:50] or username
            pw_hash = otp_row["pending_password_hash"] or hash_password(secrets.token_urlsafe(16))
            cur = conn.execute(
                """
                INSERT INTO users (username, email, full_name, password_hash, bio, website, avatar_url, is_verified, created_at)
                VALUES (?, ?, ?, ?, '', '', '', 0, ?)
                """,
                (username, email, full_name, pw_hash, now_iso),
            )
            user_id = cur.lastrowid
            _auto_follow_featured(conn, user_id, now_iso)

        user = _serialize_user_stats(conn, user_id, user_id)

    token = create_token(user_id, username)
    return {"token": token, "user": user}


@app.post("/api/auth/login")
def login(payload: LoginRequest):
    ident = payload.identifier.strip().lower().lstrip("@")
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? OR email = ?",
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


@app.get("/api/auth/me")
def get_me(current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        user = _serialize_user_stats(conn, current_user["id"], current_user["id"])
        unread = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE recipient_id = ? AND is_read = 0",
            (current_user["id"],),
        ).fetchone()[0]
    return {"user": user, "unread_notifications": unread, "online_user_ids": ws_manager.online_user_ids()}


# ---------------------------------------------------------------------------
# Users & Profiles
# ---------------------------------------------------------------------------


@app.get("/api/users/suggested")
def suggested_users(limit: int = Query(default=6, ge=1, le=20), current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT u.id
            FROM users u
            WHERE u.id != ?
              AND NOT EXISTS (
                  SELECT 1 FROM follows f WHERE f.follower_id = ? AND f.following_id = u.id
              )
            ORDER BY u.is_verified DESC,
                     (SELECT COUNT(*) FROM follows WHERE following_id = u.id) DESC,
                     u.created_at DESC
            LIMIT ?
            """,
            (me, me, limit),
        ).fetchall()
        # If the user already follows everyone, still show active profiles
        if not rows:
            rows = conn.execute(
                """
                SELECT u.id FROM users u
                WHERE u.id != ?
                ORDER BY (SELECT COUNT(*) FROM follows WHERE following_id = u.id) DESC
                LIMIT ?
                """,
                (me, limit),
            ).fetchall()
        users = [_serialize_user_stats(conn, r["id"], me) for r in rows]
    return {"users": [u for u in users if u]}


@app.get("/api/search")
def search(
    q: str = Query(default="", max_length=100),
    current_user: dict = Depends(get_current_user),
):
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
            ORDER BY is_verified DESC,
                     (SELECT COUNT(*) FROM follows WHERE following_id = users.id) DESC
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
              AND (
                  u.is_private = 0 OR p.user_id = ?
                  OR EXISTS (
                      SELECT 1 FROM follows f
                      WHERE f.follower_id = ? AND f.following_id = p.user_id
                  )
              )
            ORDER BY p.created_at DESC
            LIMIT 24
            """,
            (like_term, like_term, me, me),
        ).fetchall()
        posts = [_fetch_post_dict(conn, r["id"], me, preview_comments=0) for r in post_rows]

        reel_rows = conn.execute(
            """
            SELECT r.id FROM reels r
            JOIN users u ON u.id = r.user_id
            WHERE (r.caption LIKE ? OR r.audio_name LIKE ?)
              AND (
                  u.is_private = 0 OR r.user_id = ?
                  OR EXISTS (
                      SELECT 1 FROM follows f
                      WHERE f.follower_id = ? AND f.following_id = r.user_id
                  )
              )
            ORDER BY r.created_at DESC
            LIMIT 18
            """,
            (like_term, like_term, me, me),
        ).fetchall()
        reels = [_fetch_reel_dict(conn, r["id"], me) for r in reel_rows]

        # Extract matching hashtags
        tag_rows = conn.execute(
            """
            SELECT p.caption FROM posts p
            JOIN users u ON u.id = p.user_id
            WHERE p.caption LIKE '%#%'
              AND (
                  u.is_private = 0 OR p.user_id = ?
                  OR EXISTS (
                      SELECT 1 FROM follows f
                      WHERE f.follower_id = ? AND f.following_id = p.user_id
                  )
              )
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
        hashtags = [
            {"tag": tag, "count": cnt}
            for tag, cnt in sorted(tag_counts.items(), key=lambda x: (-x[1], x[0]))[:8]
        ]

    return {
        "users": [u for u in users if u],
        "posts": [p for p in posts if p],
        "reels": [r for r in reels if r],
        "hashtags": hashtags,
    }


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
            post_rows = conn.execute(
                "SELECT id FROM posts WHERE user_id = ? ORDER BY created_at DESC",
                (uid,),
            ).fetchall()
            posts = [_fetch_post_dict(conn, r["id"], me, preview_comments=0) for r in post_rows]
            reel_rows = conn.execute(
                "SELECT id FROM reels WHERE user_id = ? ORDER BY created_at DESC",
                (uid,),
            ).fetchall()
            reels = [_fetch_reel_dict(conn, r["id"], me) for r in reel_rows]
        else:
            posts = []
            reels = []
    return {"user": user, "posts": [p for p in posts if p], "reels": [r for r in reels if r]}


@app.get("/api/profiles")
def get_profile_by_query(
    username: str = Query(...),
    current_user: dict = Depends(get_current_user),
):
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
            existing = conn.execute(
                "SELECT 1 FROM users WHERE username = ? AND id != ?",
                (payload.username, me),
            ).fetchone()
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
def update_account_privacy(
    is_private: bool = Query(...),
    current_user: dict = Depends(get_current_user),
):
    me = current_user["id"]
    with get_db() as conn:
        conn.execute("UPDATE users SET is_private = ? WHERE id = ?", (int(is_private), me))
        if not is_private:
            requests = conn.execute(
                "SELECT requester_id FROM follow_requests WHERE target_id = ?",
                (me,),
            ).fetchall()
            for request in requests:
                conn.execute(
                    "INSERT OR IGNORE INTO follows (follower_id, following_id, created_at) VALUES (?, ?, ?)",
                    (request["requester_id"], me, utc_now_iso()),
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


async def _toggle_follow_for_username(username: str, me: int) -> dict[str, Any]:
    clean = username.strip()
    notif = None
    with get_db() as conn:
        target = conn.execute("SELECT id, username, is_private FROM users WHERE username = ?", (clean,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        target_id = target["id"]
        if target_id == me:
            raise HTTPException(status_code=400, detail="O'zingizga obuna bo'la olmaysiz.")
        exists = conn.execute(
            "SELECT 1 FROM follows WHERE follower_id = ? AND following_id = ?",
            (me, target_id),
        ).fetchone()
        pending = conn.execute(
            "SELECT 1 FROM follow_requests WHERE requester_id = ? AND target_id = ?",
            (me, target_id),
        ).fetchone()
        if exists:
            conn.execute(
                "DELETE FROM follows WHERE follower_id = ? AND following_id = ?",
                (me, target_id),
            )
            is_following = False
            request_pending = False
        elif pending:
            conn.execute(
                "DELETE FROM follow_requests WHERE requester_id = ? AND target_id = ?",
                (me, target_id),
            )
            is_following = False
            request_pending = False
        elif target["is_private"]:
            conn.execute(
                "INSERT INTO follow_requests (requester_id, target_id, created_at) VALUES (?, ?, ?)",
                (me, target_id, utc_now_iso()),
            )
            is_following = False
            request_pending = True
            notif = _create_notification(
                conn,
                recipient_id=target_id,
                actor_id=me,
                notif_type="follow_request",
                message="sizga obuna bo'lish uchun so'rov yubordi",
            )
        else:
            conn.execute(
                "INSERT INTO follows (follower_id, following_id, created_at) VALUES (?, ?, ?)",
                (me, target_id, utc_now_iso()),
            )
            is_following = True
            request_pending = False
            notif = _create_notification(
                conn,
                recipient_id=target_id,
                actor_id=me,
                notif_type="follow",
                message="sizga obuna bo'ldi",
            )
        followers_count = conn.execute(
            "SELECT COUNT(*) FROM follows WHERE following_id = ?",
            (target_id,),
        ).fetchone()[0]
        following_count_me = conn.execute(
            "SELECT COUNT(*) FROM follows WHERE follower_id = ?",
            (me,),
        ).fetchone()[0]

    if notif:
        await ws_manager.send_to_user(target_id, {"type": "notification", "notification": notif})

    return {
        "is_following": is_following,
        "request_pending": request_pending,
        "followers_count": followers_count,
        "my_following_count": following_count_me,
    }


@app.post("/api/follows")
async def toggle_follow_by_query(
    username: str = Query(...),
    current_user: dict = Depends(get_current_user),
):
    return await _toggle_follow_for_username(username, current_user["id"])


@app.post("/api/users/{username}/follow")
async def toggle_follow(username: str, current_user: dict = Depends(get_current_user)):
    return await _toggle_follow_for_username(username, current_user["id"])


@app.get("/api/follow-requests")
def list_follow_requests(current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT fr.id, fr.created_at, u.id AS user_id, u.username, u.full_name,
                   u.avatar_url, u.is_verified
            FROM follow_requests fr
            JOIN users u ON u.id = fr.requester_id
            WHERE fr.target_id = ?
            ORDER BY fr.created_at DESC
            """,
            (current_user["id"],),
        ).fetchall()
    return {
        "requests": [
            {**dict(row), "is_verified": bool(row["is_verified"])}
            for row in rows
        ]
    }


@app.post("/api/follow-requests/{request_id}/accept")
async def accept_follow_request(request_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    notif = None
    requester_id = None
    with get_db() as conn:
        request = conn.execute(
            "SELECT requester_id FROM follow_requests WHERE id = ? AND target_id = ?",
            (request_id, me),
        ).fetchone()
        if not request:
            raise HTTPException(status_code=404, detail="Obuna so'rovi topilmadi.")
        conn.execute(
            "INSERT OR IGNORE INTO follows (follower_id, following_id, created_at) VALUES (?, ?, ?)",
            (request["requester_id"], me, utc_now_iso()),
        )
        conn.execute("DELETE FROM follow_requests WHERE id = ?", (request_id,))
        requester_id = request["requester_id"]
        username = conn.execute(
            "SELECT username FROM users WHERE id = ?",
            (requester_id,),
        ).fetchone()["username"]
        notif = _create_notification(
            conn,
            recipient_id=requester_id,
            actor_id=me,
            notif_type="follow_accepted",
            message="obuna so'rovingizni qabul qildi",
        )
    if notif and requester_id:
        await ws_manager.send_to_user(requester_id, {"type": "notification", "notification": notif})
    return {"accepted": True, "username": username}


@app.delete("/api/follow-requests/{request_id}")
def reject_follow_request(request_id: int, current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        result = conn.execute(
            "DELETE FROM follow_requests WHERE id = ? AND target_id = ?",
            (request_id, current_user["id"]),
        )
        if result.rowcount == 0:
            raise HTTPException(status_code=404, detail="Obuna so'rovi topilmadi.")
    return {"deleted": True}


def _list_user_relationships(username: str, me: int, relationship: str) -> dict[str, Any]:
    clean = username.strip()
    with get_db() as conn:
        target = conn.execute("SELECT id FROM users WHERE username = ?", (clean,)).fetchone()
        if not target:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        _require_user_content_access(conn, target["id"], me)
        if relationship == "followers":
            rows = conn.execute(
                "SELECT follower_id AS id FROM follows WHERE following_id = ? ORDER BY created_at DESC",
                (target["id"],),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT following_id AS id FROM follows WHERE follower_id = ? ORDER BY created_at DESC",
                (target["id"],),
            ).fetchall()
        users = [_serialize_user_stats(conn, r["id"], me) for r in rows]
    return {"users": [u for u in users if u]}


@app.get("/api/followers")
def list_followers_by_query(
    username: str = Query(...),
    current_user: dict = Depends(get_current_user),
):
    return _list_user_relationships(username, current_user["id"], "followers")


@app.get("/api/following")
def list_following_by_query(
    username: str = Query(...),
    current_user: dict = Depends(get_current_user),
):
    return _list_user_relationships(username, current_user["id"], "following")


@app.get("/api/users/{username}/followers")
def list_followers(username: str, current_user: dict = Depends(get_current_user)):
    return _list_user_relationships(username, current_user["id"], "followers")


@app.get("/api/users/{username}/following")
def list_following(username: str, current_user: dict = Depends(get_current_user)):
    return _list_user_relationships(username, current_user["id"], "following")


# ---------------------------------------------------------------------------
# Posts & Feed
# ---------------------------------------------------------------------------


@app.get("/api/posts/feed")
def get_feed(
    mode: str = Query(default="all", pattern="^(all|following)$"),
    limit: int = Query(default=20, ge=1, le=60),
    offset: int = Query(default=0, ge=0),
    current_user: dict = Depends(get_current_user),
):
    me = current_user["id"]
    with get_db() as conn:
        if mode == "following":
            rows = conn.execute(
                """
                SELECT p.id FROM posts p
                WHERE p.user_id = ?
                   OR EXISTS (
                       SELECT 1 FROM follows f
                       WHERE f.follower_id = ? AND f.following_id = p.user_id
                   )
                ORDER BY p.created_at DESC
                LIMIT ? OFFSET ?
                """,
                (me, me, limit, offset),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT p.id FROM posts p
                JOIN users u ON u.id = p.user_id
                WHERE u.is_private = 0 OR p.user_id = ?
                   OR EXISTS (
                       SELECT 1 FROM follows f
                       WHERE f.follower_id = ? AND f.following_id = p.user_id
                   )
                ORDER BY p.created_at DESC LIMIT ? OFFSET ?
                """,
                (me, me, limit, offset),
            ).fetchall()
        posts = [_fetch_post_dict(conn, r["id"], me, preview_comments=2) for r in rows]
    return {"posts": [p for p in posts if p], "has_more": len(rows) == limit}


@app.get("/api/posts/explore")
def get_explore(
    tag: str = Query(default="", max_length=60),
    limit: int = Query(default=36, ge=1, le=90),
    current_user: dict = Depends(get_current_user),
):
    me = current_user["id"]
    clean_tag = tag.strip().lstrip("#").lower()
    with get_db() as conn:
        if clean_tag:
            rows = conn.execute(
                """
                SELECT p.id FROM posts p
                JOIN users u ON u.id = p.user_id
                WHERE LOWER(p.caption) LIKE ?
                  AND (
                      u.is_private = 0 OR p.user_id = ?
                      OR EXISTS (
                          SELECT 1 FROM follows f
                          WHERE f.follower_id = ? AND f.following_id = p.user_id
                      )
                  )
                ORDER BY p.created_at DESC
                LIMIT ?
                """,
                (f"%#{clean_tag}%", me, me, limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT p.id FROM posts p
                JOIN users u ON u.id = p.user_id
                WHERE u.is_private = 0 OR p.user_id = ?
                   OR EXISTS (
                       SELECT 1 FROM follows f
                       WHERE f.follower_id = ? AND f.following_id = p.user_id
                   )
                ORDER BY (SELECT COUNT(*) FROM likes WHERE post_id = p.id) DESC, p.created_at DESC
                LIMIT ?
                """,
                (me, me, limit),
            ).fetchall()
        posts = [_fetch_post_dict(conn, r["id"], me, preview_comments=0) for r in rows]

        # Trending hashtags
        cap_rows = conn.execute(
            """
            SELECT p.caption FROM posts p
            JOIN users u ON u.id = p.user_id
            WHERE p.caption LIKE '%#%'
              AND (
                  u.is_private = 0 OR p.user_id = ?
                  OR EXISTS (
                      SELECT 1 FROM follows f
                      WHERE f.follower_id = ? AND f.following_id = p.user_id
                  )
              )
            ORDER BY p.created_at DESC LIMIT 120
            """,
            (me, me),
        ).fetchall()
        tag_counts: dict[str, int] = {}
        for r in cap_rows:
            for word in (r["caption"] or "").split():
                if word.startswith("#"):
                    t = word.strip("#.,!?;:()[]\"'").lower()
                    if t:
                        tag_counts[t] = tag_counts.get(t, 0) + 1
        trending = [
            {"tag": k, "count": v}
            for k, v in sorted(tag_counts.items(), key=lambda x: (-x[1], x[0]))[:10]
        ]

    return {"posts": [p for p in posts if p], "trending_tags": trending}


@app.get("/api/posts/saved")
def get_saved_posts(current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT b.post_id AS id FROM bookmarks b
            JOIN posts p ON p.id = b.post_id
            JOIN users u ON u.id = p.user_id
            WHERE b.user_id = ?
              AND (
                  u.is_private = 0 OR p.user_id = ?
                  OR EXISTS (
                      SELECT 1 FROM follows f
                      WHERE f.follower_id = ? AND f.following_id = p.user_id
                  )
              )
            ORDER BY b.created_at DESC
            """,
            (me, me, me),
        ).fetchall()
        posts = [_fetch_post_dict(conn, r["id"], me, preview_comments=0) for r in rows]
    return {"posts": [p for p in posts if p]}


@app.post("/api/posts", status_code=status.HTTP_201_CREATED)
async def create_post(
    file: UploadFile = File(...),
    caption: str = Form(default=""),
    location: str = Form(default=""),
    filter_name: str = Form(default="normal"),
    current_user: dict = Depends(get_current_user),
):
    me = current_user["id"]
    image_url, media_type = _save_uploaded_media(file, "posts", max_dim=1440)
    clean_filter = normalize_filter(filter_name)
    created_at = utc_now_iso()
    with get_db() as conn:
        cur = conn.execute(
            """
            INSERT INTO posts (user_id, image_url, caption, location, filter_name, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (me, image_url, caption.strip()[:1200], location.strip()[:100], clean_filter, created_at),
        )
        post = _fetch_post_dict(conn, cur.lastrowid, me, preview_comments=0)

    await ws_manager.broadcast(
        {
            "type": "post_created",
            "post_id": post["id"],
            "author_id": me,
            "author_username": current_user["username"],
        }
    )
    post["media_type"] = media_type
    return {"post": post}


@app.get("/api/posts/{post_id}")
def get_post(post_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        post = _fetch_post_dict(conn, post_id, me, preview_comments=0)
        if not post:
            raise HTTPException(status_code=404, detail="Post topilmadi.")
        _require_user_content_access(conn, post["user_id"], me)
        comments = conn.execute(
            """
            SELECT c.id, c.post_id, c.user_id, c.body, c.created_at,
                   u.username, u.full_name, u.avatar_url, u.is_verified
            FROM comments c
            JOIN users u ON u.id = c.user_id
            WHERE c.post_id = ?
            ORDER BY c.created_at ASC
            """,
            (post_id,),
        ).fetchall()
        post["comments"] = [{**dict(c), "is_verified": bool(c["is_verified"])} for c in comments]
    return {"post": post}


@app.delete("/api/posts/{post_id}")
async def delete_post(post_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        row = conn.execute("SELECT id, user_id, image_url FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Post topilmadi.")
        if row["user_id"] != me:
            raise HTTPException(status_code=403, detail="Faqat o'zingizning postingizni o'chira olasiz.")
        conn.execute("DELETE FROM posts WHERE id = ?", (post_id,))
    _remove_local_upload(row["image_url"])
    await ws_manager.broadcast({"type": "post_deleted", "post_id": post_id})
    return {"deleted": True, "post_id": post_id}


@app.post("/api/posts/{post_id}/like")
async def toggle_like(post_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    notif = None
    with get_db() as conn:
        post = conn.execute("SELECT id, user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not post:
            raise HTTPException(status_code=404, detail="Post topilmadi.")
        _require_user_content_access(conn, post["user_id"], me)
        exists = conn.execute(
            "SELECT 1 FROM likes WHERE user_id = ? AND post_id = ?",
            (me, post_id),
        ).fetchone()
        if exists:
            conn.execute("DELETE FROM likes WHERE user_id = ? AND post_id = ?", (me, post_id))
            is_liked = False
        else:
            conn.execute(
                "INSERT INTO likes (user_id, post_id, created_at) VALUES (?, ?, ?)",
                (me, post_id, utc_now_iso()),
            )
            is_liked = True
            notif = _create_notification(
                conn,
                recipient_id=post["user_id"],
                actor_id=me,
                notif_type="like",
                message="postingizga like bosdi",
                post_id=post_id,
            )
        likes_count = conn.execute(
            "SELECT COUNT(*) FROM likes WHERE post_id = ?",
            (post_id,),
        ).fetchone()[0]

    await ws_manager.broadcast(
        {
            "type": "like_updated",
            "post_id": post_id,
            "likes_count": likes_count,
            "actor_id": me,
            "is_liked": is_liked,
        }
    )
    if notif:
        await ws_manager.send_to_user(post["user_id"], {"type": "notification", "notification": notif})
    return {"post_id": post_id, "is_liked": is_liked, "likes_count": likes_count}


@app.post("/api/posts/{post_id}/bookmark")
def toggle_bookmark(post_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        post = conn.execute("SELECT id, user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not post:
            raise HTTPException(status_code=404, detail="Post topilmadi.")
        _require_user_content_access(conn, post["user_id"], me)
        exists = conn.execute(
            "SELECT 1 FROM bookmarks WHERE user_id = ? AND post_id = ?",
            (me, post_id),
        ).fetchone()
        if exists:
            conn.execute("DELETE FROM bookmarks WHERE user_id = ? AND post_id = ?", (me, post_id))
            is_bookmarked = False
        else:
            conn.execute(
                "INSERT INTO bookmarks (user_id, post_id, created_at) VALUES (?, ?, ?)",
                (me, post_id, utc_now_iso()),
            )
            is_bookmarked = True
    return {"post_id": post_id, "is_bookmarked": is_bookmarked}


@app.post("/api/posts/{post_id}/comments", status_code=status.HTTP_201_CREATED)
async def add_comment(
    post_id: int,
    payload: CommentCreateRequest,
    current_user: dict = Depends(get_current_user),
):
    me = current_user["id"]
    notif = None
    with get_db() as conn:
        post = conn.execute("SELECT id, user_id FROM posts WHERE id = ?", (post_id,)).fetchone()
        if not post:
            raise HTTPException(status_code=404, detail="Post topilmadi.")
        _require_user_content_access(conn, post["user_id"], me)
        cur = conn.execute(
            "INSERT INTO comments (post_id, user_id, body, created_at) VALUES (?, ?, ?, ?)",
            (post_id, me, payload.body, utc_now_iso()),
        )
        row = conn.execute(
            """
            SELECT c.id, c.post_id, c.user_id, c.body, c.created_at,
                   u.username, u.full_name, u.avatar_url, u.is_verified
            FROM comments c
            JOIN users u ON u.id = c.user_id
            WHERE c.id = ?
            """,
            (cur.lastrowid,),
        ).fetchone()
        comment = {**dict(row), "is_verified": bool(row["is_verified"])}
        comments_count = conn.execute(
            "SELECT COUNT(*) FROM comments WHERE post_id = ?",
            (post_id,),
        ).fetchone()[0]
        notif = _create_notification(
            conn,
            recipient_id=post["user_id"],
            actor_id=me,
            notif_type="comment",
            message=f"izoh qoldirdi: \"{payload.body[:48]}\"",
            post_id=post_id,
        )

    await ws_manager.broadcast(
        {
            "type": "comment_added",
            "post_id": post_id,
            "comment": comment,
            "comments_count": comments_count,
        }
    )
    if notif:
        await ws_manager.send_to_user(post["user_id"], {"type": "notification", "notification": notif})
    return {"comment": comment, "comments_count": comments_count}


@app.delete("/api/comments/{comment_id}")
async def delete_comment(comment_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT c.id, c.post_id, c.user_id, p.user_id AS post_owner_id
            FROM comments c
            JOIN posts p ON p.id = c.post_id
            WHERE c.id = ?
            """,
            (comment_id,),
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Izoh topilmadi.")
        if row["user_id"] != me and row["post_owner_id"] != me:
            raise HTTPException(status_code=403, detail="Bu izohni o'chirishga ruxsat yo'q.")
        conn.execute("DELETE FROM comments WHERE id = ?", (comment_id,))
        comments_count = conn.execute(
            "SELECT COUNT(*) FROM comments WHERE post_id = ?",
            (row["post_id"],),
        ).fetchone()[0]

    await ws_manager.broadcast(
        {
            "type": "comment_deleted",
            "post_id": row["post_id"],
            "comment_id": comment_id,
            "comments_count": comments_count,
        }
    )
    return {"deleted": True, "comment_id": comment_id, "comments_count": comments_count}


# ---------------------------------------------------------------------------
# Stories
# ---------------------------------------------------------------------------


@app.get("/api/stories")
def get_stories(current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    now_iso = utc_now_iso()
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT s.id, s.user_id, s.image_url, s.caption, s.filter_name, s.created_at, s.expires_at,
                   u.username, u.full_name, u.avatar_url, u.is_verified,
                   (SELECT COUNT(*) FROM story_views
                    WHERE story_id = s.id AND user_id != s.user_id) AS views_count,
                   EXISTS(
                       SELECT 1 FROM story_views
                       WHERE story_id = s.id AND user_id = ?
                   ) AS is_viewed
            FROM stories s
            JOIN users u ON u.id = s.user_id
            WHERE s.expires_at > ?
              AND (
                  s.user_id = ?
                  OR EXISTS (
                      SELECT 1 FROM follows f
                      WHERE f.follower_id = ? AND f.following_id = s.user_id
                  )
              )
            ORDER BY s.created_at ASC
            """,
              (me, now_iso, me, me),
        ).fetchall()

    grouped: dict[int, dict[str, Any]] = {}
    for r in rows:
        uid = r["user_id"]
        if uid not in grouped:
            grouped[uid] = {
                "user": {
                    "id": uid,
                    "username": r["username"],
                    "full_name": r["full_name"],
                    "avatar_url": r["avatar_url"],
                    "is_verified": bool(r["is_verified"]),
                    "is_online": uid in ws_manager.online_user_ids(),
                },
                "stories": [],
                "has_unseen": False,
            }
        viewed = bool(r["is_viewed"])
        grouped[uid]["stories"].append(
            {
                "id": r["id"],
                "image_url": _media_url_for_viewer(r["image_url"], me),
                "media_type": _media_type_from_path(r["image_url"]),
                "caption": r["caption"],
                "filter_name": r["filter_name"],
                "created_at": r["created_at"],
                "expires_at": r["expires_at"],
                "views_count": r["views_count"],
                "is_viewed": viewed,
            }
        )
        if not viewed:
            grouped[uid]["has_unseen"] = True

    result = list(grouped.values())
    # Put current user's stories first, then unseen, then seen
    result.sort(key=lambda g: (0 if g["user"]["id"] == me else 1, 0 if g["has_unseen"] else 1))
    return {"groups": result}


@app.post("/api/stories", status_code=status.HTTP_201_CREATED)
async def create_story(
    file: UploadFile = File(...),
    caption: str = Form(default=""),
    filter_name: str = Form(default="normal"),
    current_user: dict = Depends(get_current_user),
):
    me = current_user["id"]
    image_url, media_type = _save_uploaded_media(file, "stories", max_dim=1280)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(hours=24)
    clean_filter = normalize_filter(filter_name)
    with get_db() as conn:
        cur = conn.execute(
            """
            INSERT INTO stories (user_id, image_url, caption, filter_name, created_at, expires_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (me, image_url, caption.strip()[:220], clean_filter, now.isoformat(), expires.isoformat()),
        )
        story_id = cur.lastrowid

    await ws_manager.broadcast(
        {"type": "story_created", "story_id": story_id, "user_id": me}
    )
    return {
        "story_id": story_id,
        "image_url": _media_url_for_viewer(image_url, me),
        "media_type": media_type,
    }


@app.post("/api/stories/{story_id}/view")
def mark_story_viewed(story_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        story = conn.execute("SELECT user_id FROM stories WHERE id = ?", (story_id,)).fetchone()
        if not story:
            raise HTTPException(status_code=404, detail="Hikoya topilmadi.")
        _require_user_content_access(conn, story["user_id"], me)
        conn.execute(
            "INSERT OR IGNORE INTO story_views (user_id, story_id, viewed_at) VALUES (?, ?, ?)",
            (me, story_id, utc_now_iso()),
        )
        views = conn.execute(
            "SELECT COUNT(*) FROM story_views WHERE story_id = ? AND user_id != ?",
            (story_id, story["user_id"]),
        ).fetchone()[0]
    return {"story_id": story_id, "views_count": views}


@app.get("/api/stories/{story_id}/viewers")
def get_story_viewers(story_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        story = conn.execute("SELECT user_id FROM stories WHERE id = ?", (story_id,)).fetchone()
        if not story:
            raise HTTPException(status_code=404, detail="Hikoya topilmadi.")
        if story["user_id"] != me:
            raise HTTPException(status_code=403, detail="Faqat o'z hikoyangizni ko'rganlarni ko'ra olasiz.")
        rows = conn.execute(
            """
            SELECT u.id, u.username, u.full_name, u.avatar_url, u.is_verified, sv.viewed_at
            FROM story_views sv
            JOIN users u ON u.id = sv.user_id
            WHERE sv.story_id = ? AND sv.user_id != ?
            ORDER BY sv.viewed_at DESC
            """,
            (story_id, story["user_id"]),
        ).fetchall()
    return {
        "viewers": [
            {
                "id": row["id"],
                "username": row["username"],
                "full_name": row["full_name"],
                "avatar_url": row["avatar_url"],
                "is_verified": bool(row["is_verified"]),
                "viewed_at": row["viewed_at"],
            }
            for row in rows
        ]
    }


@app.delete("/api/stories/{story_id}")
def delete_story(story_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        row = conn.execute("SELECT id, user_id, image_url FROM stories WHERE id = ?", (story_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Hikoya topilmadi.")
        if row["user_id"] != me:
            raise HTTPException(status_code=403, detail="Faqat o'zingizning hikoyangizni o'chira olasiz.")
        conn.execute("DELETE FROM stories WHERE id = ?", (story_id,))
    _remove_local_upload(row["image_url"])
    return {"deleted": True, "story_id": story_id}


# ---------------------------------------------------------------------------
# Reels
# ---------------------------------------------------------------------------


@app.get("/api/reels")
def list_reels(limit: int = Query(default=30, ge=1, le=60), current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT r.id FROM reels r
            JOIN users u ON u.id = r.user_id
            WHERE u.is_private = 0 OR r.user_id = ?
               OR EXISTS (
                   SELECT 1 FROM follows f
                   WHERE f.follower_id = ? AND f.following_id = r.user_id
               )
            ORDER BY r.created_at DESC LIMIT ?
            """,
            (me, me, limit),
        ).fetchall()
        reels = [_fetch_reel_dict(conn, r["id"], me) for r in rows]
    return {"reels": [r for r in reels if r]}


@app.post("/api/reels", status_code=status.HTTP_201_CREATED)
async def create_reel(
    file: UploadFile = File(...),
    caption: str = Form(default=""),
    audio_name: str = Form(default=""),
    media_scale: float = Form(default=1.0),
    current_user: dict = Depends(get_current_user),
):
    if not 0.5 <= media_scale <= 2.0:
        raise HTTPException(status_code=400, detail="Video o'lchami 50% dan 200% gacha bo'lishi kerak.")
    me = current_user["id"]
    content_type = (file.content_type or "").lower()
    orig_ext = Path(file.filename or "").suffix.lower()

    reels_dir = UPLOADS_DIR / "reels"
    reels_dir.mkdir(parents=True, exist_ok=True)

    if content_type.startswith("video/") or orig_ext in ALLOWED_VIDEO_EXTS:
        raw = file.file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="Video fayl bo'sh.")
        if len(raw) > MAX_VIDEO_BYTES:
            raise HTTPException(status_code=400, detail="Video hajmi 45 MB dan oshmasligi kerak.")
        ext = orig_ext if orig_ext in ALLOWED_VIDEO_EXTS else ".mp4"
        filename = f"{uuid.uuid4().hex}{ext}"
        (reels_dir / filename).write_bytes(raw)
        media_url = f"/uploads/reels/{filename}"
        media_type = "video"
    elif content_type.startswith("image/"):
        media_url = _save_uploaded_image(file, "reels", max_dim=1280, square_crop=False)
        media_type = "animated"
    else:
        raise HTTPException(
            status_code=400,
            detail="Reels uchun video (MP4, WebM, MOV) yoki rasm faylini tanlang.",
        )

    audio = audio_name.strip()[:80] or f"@{current_user['username']} · Original audio"
    with get_db() as conn:
        cur = conn.execute(
            """
            INSERT INTO reels (user_id, media_url, media_type, media_scale, caption, audio_name, views_count, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (me, media_url, media_type, media_scale, caption.strip()[:1000], audio, utc_now_iso()),
        )
        reel = _fetch_reel_dict(conn, cur.lastrowid, me)

    await ws_manager.broadcast(
        {"type": "reel_created", "reel_id": reel["id"], "author_id": me, "author_username": current_user["username"]}
    )
    return {"reel": reel}


@app.post("/api/reels/{reel_id}/view")
def view_reel(reel_id: int, current_user: dict = Depends(get_current_user)):
    with get_db() as conn:
        reel = conn.execute("SELECT user_id FROM reels WHERE id = ?", (reel_id,)).fetchone()
        if not reel:
            raise HTTPException(status_code=404, detail="Reel topilmadi.")
        _require_user_content_access(conn, reel["user_id"], current_user["id"])
        conn.execute("UPDATE reels SET views_count = views_count + 1 WHERE id = ?", (reel_id,))
        views = conn.execute("SELECT views_count FROM reels WHERE id = ?", (reel_id,)).fetchone()[0]
    return {"reel_id": reel_id, "views_count": views}


@app.post("/api/reels/{reel_id}/like")
async def toggle_reel_like(reel_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    notif = None
    with get_db() as conn:
        reel = conn.execute("SELECT id, user_id FROM reels WHERE id = ?", (reel_id,)).fetchone()
        if not reel:
            raise HTTPException(status_code=404, detail="Reel topilmadi.")
        _require_user_content_access(conn, reel["user_id"], me)
        exists = conn.execute(
            "SELECT 1 FROM reel_likes WHERE user_id = ? AND reel_id = ?",
            (me, reel_id),
        ).fetchone()
        if exists:
            conn.execute("DELETE FROM reel_likes WHERE user_id = ? AND reel_id = ?", (me, reel_id))
            is_liked = False
        else:
            conn.execute(
                "INSERT INTO reel_likes (user_id, reel_id, created_at) VALUES (?, ?, ?)",
                (me, reel_id, utc_now_iso()),
            )
            is_liked = True
            notif = _create_notification(
                conn,
                recipient_id=reel["user_id"],
                actor_id=me,
                notif_type="like",
                message="reels videongizga like bosdi",
            )
        likes_count = conn.execute("SELECT COUNT(*) FROM reel_likes WHERE reel_id = ?", (reel_id,)).fetchone()[0]
    await ws_manager.broadcast(
        {"type": "reel_like_updated", "reel_id": reel_id, "likes_count": likes_count}
    )
    if notif:
        await ws_manager.send_to_user(reel["user_id"], {"type": "notification", "notification": notif})
    return {"reel_id": reel_id, "is_liked": is_liked, "likes_count": likes_count}


@app.post("/api/reels/{reel_id}/bookmark")
def toggle_reel_bookmark(reel_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        reel = conn.execute("SELECT id, user_id FROM reels WHERE id = ?", (reel_id,)).fetchone()
        if not reel:
            raise HTTPException(status_code=404, detail="Reel topilmadi.")
        _require_user_content_access(conn, reel["user_id"], me)
        exists = conn.execute(
            "SELECT 1 FROM reel_bookmarks WHERE user_id = ? AND reel_id = ?",
            (me, reel_id),
        ).fetchone()
        if exists:
            conn.execute("DELETE FROM reel_bookmarks WHERE user_id = ? AND reel_id = ?", (me, reel_id))
            is_bookmarked = False
        else:
            conn.execute(
                "INSERT INTO reel_bookmarks (user_id, reel_id, created_at) VALUES (?, ?, ?)",
                (me, reel_id, utc_now_iso()),
            )
            is_bookmarked = True
    return {"reel_id": reel_id, "is_bookmarked": is_bookmarked}


@app.get("/api/reels/{reel_id}/comments")
def list_reel_comments(reel_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        reel = conn.execute("SELECT user_id FROM reels WHERE id = ?", (reel_id,)).fetchone()
        if not reel:
            raise HTTPException(status_code=404, detail="Reel topilmadi.")
        _require_user_content_access(conn, reel["user_id"], me)
        rows = conn.execute(
            """
            SELECT c.id, c.reel_id, c.user_id, c.body, c.created_at,
                   u.username, u.full_name, u.avatar_url, u.is_verified
            FROM reel_comments c
            JOIN users u ON u.id = c.user_id
            WHERE c.reel_id = ?
            ORDER BY c.created_at ASC
            """,
            (reel_id,),
        ).fetchall()
    return {"comments": [{**dict(r), "is_verified": bool(r["is_verified"])} for r in rows]}


@app.post("/api/reels/{reel_id}/comments", status_code=status.HTTP_201_CREATED)
async def add_reel_comment(
    reel_id: int,
    payload: CommentCreateRequest,
    current_user: dict = Depends(get_current_user),
):
    me = current_user["id"]
    with get_db() as conn:
        reel = conn.execute("SELECT id, user_id FROM reels WHERE id = ?", (reel_id,)).fetchone()
        if not reel:
            raise HTTPException(status_code=404, detail="Reel topilmadi.")
        _require_user_content_access(conn, reel["user_id"], me)
        cur = conn.execute(
            "INSERT INTO reel_comments (reel_id, user_id, body, created_at) VALUES (?, ?, ?, ?)",
            (reel_id, me, payload.body, utc_now_iso()),
        )
        row = conn.execute(
            """
            SELECT c.id, c.reel_id, c.user_id, c.body, c.created_at,
                   u.username, u.full_name, u.avatar_url, u.is_verified
            FROM reel_comments c
            JOIN users u ON u.id = c.user_id
            WHERE c.id = ?
            """,
            (cur.lastrowid,),
        ).fetchone()
        comments_count = conn.execute("SELECT COUNT(*) FROM reel_comments WHERE reel_id = ?", (reel_id,)).fetchone()[0]
    comment = {**dict(row), "is_verified": bool(row["is_verified"])}
    return {"comment": comment, "comments_count": comments_count}


@app.delete("/api/reels/{reel_id}")
def delete_reel(reel_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        row = conn.execute("SELECT id, user_id, media_url FROM reels WHERE id = ?", (reel_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Reel topilmadi.")
        if row["user_id"] != me:
            raise HTTPException(status_code=403, detail="Faqat o'zingizning reel'ingizni o'chira olasiz.")
        conn.execute("DELETE FROM reels WHERE id = ?", (reel_id,))
    _remove_local_upload(row["media_url"])
    return {"deleted": True, "reel_id": reel_id}


# ---------------------------------------------------------------------------
# Direct messages
# ---------------------------------------------------------------------------


@app.get("/api/messages")
def list_message_conversations(current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        rows = conn.execute(
            """
            WITH conversations AS (
                SELECT
                    CASE WHEN sender_id = ? THEN recipient_id ELSE sender_id END AS other_user_id,
                    MAX(id) AS last_message_id
                FROM direct_messages
                WHERE sender_id = ? OR recipient_id = ?
                GROUP BY other_user_id
            )
            SELECT
                u.id, u.username, u.full_name, u.avatar_url, u.is_verified,
                lm.body AS last_message, lm.created_at AS last_message_at,
                (SELECT COUNT(*) FROM direct_messages unread
                 WHERE unread.sender_id = u.id AND unread.recipient_id = ? AND unread.is_read = 0) AS unread_count
            FROM conversations c
            JOIN direct_messages lm ON lm.id = c.last_message_id
            JOIN users u ON u.id = c.other_user_id
            ORDER BY lm.id DESC
            """,
            (me, me, me, me),
        ).fetchall()
    return {
        "conversations": [
            {
                "user": {
                    "id": row["id"],
                    "username": row["username"],
                    "full_name": row["full_name"],
                    "avatar_url": row["avatar_url"],
                    "is_verified": bool(row["is_verified"]),
                    "is_online": row["id"] in ws_manager.online_user_ids(),
                },
                "last_message": row["last_message"],
                "last_message_at": row["last_message_at"],
                "unread_count": row["unread_count"],
            }
            for row in rows
        ]
    }


@app.get("/api/messages/people")
def search_message_people(
    q: str = Query(default="", max_length=100),
    current_user: dict = Depends(get_current_user),
):
    term = q.strip().lstrip("@")
    if not term:
        return {"users": []}
    me = current_user["id"]
    like_term = f"%{term}%"
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT id FROM users
            WHERE id != ? AND (username LIKE ? OR full_name LIKE ?)
            ORDER BY is_verified DESC,
                     (SELECT COUNT(*) FROM follows WHERE following_id = users.id) DESC,
                     username COLLATE NOCASE
            LIMIT 15
            """,
            (me, like_term, like_term),
        ).fetchall()
        users = [_serialize_user_stats(conn, row["id"], me) for row in rows]
    return {"users": [user for user in users if user]}


@app.get("/api/messages/{other_user_id}")
def get_direct_messages(other_user_id: int, current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    if other_user_id == me:
        raise HTTPException(status_code=400, detail="O'zingizga xabar yubora olmaysiz.")
    with get_db() as conn:
        user_row = conn.execute(
            "SELECT id, username, full_name, avatar_url, is_verified FROM users WHERE id = ?",
            (other_user_id,),
        ).fetchone()
        if not user_row:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        conn.execute(
            "UPDATE direct_messages SET is_read = 1 WHERE sender_id = ? AND recipient_id = ? AND is_read = 0",
            (other_user_id, me),
        )
        rows = conn.execute(
            """
            SELECT d.id, d.sender_id, d.recipient_id, d.body, d.created_at, d.is_read,
                   u.username AS sender_username, u.full_name AS sender_full_name,
                   u.avatar_url AS sender_avatar_url
            FROM direct_messages d
            JOIN users u ON u.id = d.sender_id
            WHERE (d.sender_id = ? AND d.recipient_id = ?)
               OR (d.sender_id = ? AND d.recipient_id = ?)
            ORDER BY d.id DESC
            LIMIT 100
            """,
            (me, other_user_id, other_user_id, me),
        ).fetchall()
    return {
        "user": {
            "id": user_row["id"],
            "username": user_row["username"],
            "full_name": user_row["full_name"],
            "avatar_url": user_row["avatar_url"],
            "is_verified": bool(user_row["is_verified"]),
            "is_online": user_row["id"] in ws_manager.online_user_ids(),
        },
        "messages": [dict(row) for row in reversed(rows)],
    }


@app.post("/api/messages/{other_user_id}", status_code=status.HTTP_201_CREATED)
async def send_direct_message(
    other_user_id: int,
    payload: DirectMessageCreateRequest,
    current_user: dict = Depends(get_current_user),
):
    me = current_user["id"]
    if other_user_id == me:
        raise HTTPException(status_code=400, detail="O'zingizga xabar yubora olmaysiz.")
    now = utc_now_iso()
    with get_db() as conn:
        recipient = conn.execute(
            "SELECT id FROM users WHERE id = ?",
            (other_user_id,),
        ).fetchone()
        if not recipient:
            raise HTTPException(status_code=404, detail="Foydalanuvchi topilmadi.")
        cur = conn.execute(
            """
            INSERT INTO direct_messages (sender_id, recipient_id, body, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (me, other_user_id, payload.body, now),
        )
        row = conn.execute(
            """
            SELECT d.id, d.sender_id, d.recipient_id, d.body, d.created_at, d.is_read,
                   u.username AS sender_username, u.full_name AS sender_full_name,
                   u.avatar_url AS sender_avatar_url
            FROM direct_messages d
            JOIN users u ON u.id = d.sender_id
            WHERE d.id = ?
            """,
            (cur.lastrowid,),
        ).fetchone()
        message = dict(row)
    await ws_manager.send_to_user(other_user_id, {"type": "direct_message", "message": message})
    return {"message": message}


# ---------------------------------------------------------------------------
# Notifications
# ---------------------------------------------------------------------------


@app.get("/api/notifications")
def get_notifications(current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT n.id, n.recipient_id, n.actor_id, n.type, n.post_id, n.message, n.is_read, n.created_at,
                   u.username AS actor_username, u.full_name AS actor_full_name,
                   u.avatar_url AS actor_avatar_url, u.is_verified AS actor_is_verified,
                   p.image_url AS post_image_url
            FROM notifications n
            JOIN users u ON u.id = n.actor_id
            LEFT JOIN posts p ON p.id = n.post_id
            WHERE n.recipient_id = ?
            ORDER BY n.created_at DESC
            LIMIT 40
            """,
            (me,),
        ).fetchall()
        unread = conn.execute(
            "SELECT COUNT(*) FROM notifications WHERE recipient_id = ? AND is_read = 0",
            (me,),
        ).fetchone()[0]
    items = []
    for row in rows:
        item = {**dict(row), "is_read": bool(row["is_read"]), "actor_is_verified": bool(row["actor_is_verified"])}
        if item["post_image_url"]:
            item["post_image_url"] = _media_url_for_viewer(item["post_image_url"], me)
        items.append(item)
    return {"notifications": items, "unread_count": unread}


@app.post("/api/notifications/read-all")
def mark_notifications_read(current_user: dict = Depends(get_current_user)):
    me = current_user["id"]
    with get_db() as conn:
        conn.execute("UPDATE notifications SET is_read = 1 WHERE recipient_id = ? AND is_read = 0", (me,))
    return {"unread_count": 0}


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


# ---------------------------------------------------------------------------
# Static files & SPA fallback
# ---------------------------------------------------------------------------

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
