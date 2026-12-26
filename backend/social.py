"""Zametkalar va bir martalik (momental) suratlar. Faqat o'zaro obunachilar ko'radi."""
import base64, io, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, ImageOps
from pydantic import BaseModel

from . import groups
from .auth import get_current_user
from .database import get_db

router = APIRouter()
router.include_router(groups.router)
FRONT = Path(__file__).resolve().parent.parent / "frontend"
# men unga obunaman va u ham menga obuna
MUTUAL = ("SELECT f.following_id FROM follows f JOIN follows b ON b.follower_id = f.following_id "
          "AND b.following_id = f.follower_id WHERE f.follower_id = ?")


def init():
    groups.init()
    with get_db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS notes (user_id INTEGER PRIMARY KEY, body TEXT NOT NULL, created_at TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS instants (id TEXT PRIMARY KEY, sender_id INTEGER NOT NULL, "
                     "recipient_id INTEGER NOT NULL, image TEXT NOT NULL, caption TEXT, created_at TEXT NOT NULL)")


def _since():
    return (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()


class Note(BaseModel):
    body: str


@router.get("/api/notes")
def notes(me: dict = Depends(get_current_user)):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT u.id, u.username, u.avatar_url, n.body FROM users u "
            "LEFT JOIN notes n ON n.user_id = u.id AND n.created_at > ? "
            f"WHERE u.id = ? OR (n.body IS NOT NULL AND u.id IN ({MUTUAL})) ORDER BY n.created_at DESC",
            (_since(), me["id"], me["id"])).fetchall()
    return {"me": me["id"], "notes": [dict(r) for r in rows]}


@router.put("/api/notes")
def save_note(note: Note, me: dict = Depends(get_current_user)):
    body = note.body.strip()[:60]
    with get_db() as conn:
        if body:
            conn.execute("INSERT INTO notes (user_id, body, created_at) VALUES (?, ?, ?) ON CONFLICT (user_id) "
                         "DO UPDATE SET body = excluded.body, created_at = excluded.created_at",
                         (me["id"], body, datetime.now(timezone.utc).isoformat()))
        else:
            conn.execute("DELETE FROM notes WHERE user_id = ?", (me["id"],))
    return {"ok": True}


@router.post("/api/instants")
def send_instant(file: UploadFile = File(...), caption: str = Form(""), me: dict = Depends(get_current_user)):
    raw = file.file.read(8_000_001)
    if len(raw) > 8_000_000:
        raise HTTPException(400, "Surat juda katta.")
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
    except Exception:
        raise HTTPException(400, "Surat yaroqsiz.")
    img.thumbnail((1080, 1080))
    out = io.BytesIO()
    img.save(out, "JPEG", quality=80)
    data = base64.b64encode(out.getvalue()).decode()
    now = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        friends = [r[0] for r in conn.execute(MUTUAL, (me["id"],)).fetchall()]
        if not friends:
            raise HTTPException(400, "Hozircha o'zaro obunachingiz yo'q.")
        conn.execute("DELETE FROM instants WHERE created_at <= ?", (_since(),))
        for friend in friends:
            conn.execute("INSERT INTO instants VALUES (?, ?, ?, ?, ?, ?)",
                         (uuid.uuid4().hex, me["id"], friend, data, caption.strip()[:100], now))
    return {"sent": len(friends)}


@router.get("/api/instants")
def inbox(me: dict = Depends(get_current_user)):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT i.id, u.username FROM instants i JOIN users u ON u.id = i.sender_id "
            f"WHERE i.recipient_id = ? AND i.created_at > ? AND i.sender_id IN ({MUTUAL}) ORDER BY i.created_at",
            (me["id"], _since(), me["id"])).fetchall()
    return {"instants": [dict(r) for r in rows]}


@router.post("/api/instants/{instant_id}/open")
def open_instant(instant_id: str, me: dict = Depends(get_current_user)):
    with get_db() as conn:
        row = conn.execute(
            f"SELECT image, caption FROM instants WHERE id = ? AND recipient_id = ? AND created_at > ? AND sender_id IN ({MUTUAL})",
            (instant_id, me["id"], _since(), me["id"])).fetchone()
        # faqat birinchi so'rov o'chira oladi, shuning uchun surat bir marta ochiladi
        if not row or conn.execute("DELETE FROM instants WHERE id = ?", (instant_id,)).rowcount != 1:
            raise HTTPException(404, "Surat endi mavjud emas.")
    return {"image": "data:image/jpeg;base64," + row["image"], "caption": row["caption"]}


@router.get("/insta.js")
def script():
    return FileResponse(FRONT / "insta.js")


@router.get("/insta.css")
def style():
    return FileResponse(FRONT / "insta.css")
