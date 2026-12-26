"""Guruh chatlari: faqat a'zolar o'qiydi va yozadi."""
import base64, io, uuid
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, ImageOps

from .auth import get_current_user
from .database import UPLOADS_DIR, get_db

router = APIRouter()
TYPES = {"image/jpeg", "image/png", "image/webp", "image/gif", "video/mp4", "video/webm",
         "video/quicktime", "audio/mp4", "audio/webm", "audio/ogg", "audio/mpeg"}
MUTUAL = ("SELECT u.id, u.username FROM users u JOIN follows f ON f.following_id = u.id AND f.follower_id = ? "
          "JOIN follows b ON b.follower_id = u.id AND b.following_id = f.follower_id")


def init():
    with get_db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS chat_groups (id TEXT PRIMARY KEY, name TEXT NOT NULL, avatar TEXT, created_at TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS group_members (group_id TEXT NOT NULL, user_id INTEGER NOT NULL, PRIMARY KEY (group_id, user_id))")
        conn.execute("CREATE TABLE IF NOT EXISTS group_messages (id TEXT PRIMARY KEY, group_id TEXT NOT NULL, sender_id INTEGER NOT NULL, "
                     "body TEXT, media TEXT, mime TEXT, created_at TEXT NOT NULL)")


def _now():
    return datetime.now(timezone.utc).isoformat()


def _member(conn, group_id, user_id):
    if not conn.execute("SELECT 1 FROM group_members WHERE group_id = ? AND user_id = ?", (group_id, user_id)).fetchone():
        raise HTTPException(404, "Guruh topilmadi.")


def _avatar(file):
    try:
        img = ImageOps.exif_transpose(Image.open(io.BytesIO(file.file.read(8_000_000)))).convert("RGB")
    except Exception:
        raise HTTPException(400, "Rasm yaroqsiz.")
    out = io.BytesIO()
    ImageOps.fit(img, (256, 256)).save(out, "JPEG", quality=80)
    return "data:image/jpeg;base64," + base64.b64encode(out.getvalue()).decode()


@router.get("/api/friends")
def friends(me: dict = Depends(get_current_user)):
    with get_db() as conn:
        return {"friends": [dict(r) for r in conn.execute(MUTUAL, (me["id"],)).fetchall()]}


@router.get("/api/groups")
def groups(me: dict = Depends(get_current_user)):
    with get_db() as conn:
        rows = conn.execute("SELECT g.id, g.name, g.avatar FROM chat_groups g JOIN group_members m ON m.group_id = g.id "
                            "WHERE m.user_id = ? ORDER BY g.created_at DESC", (me["id"],)).fetchall()
    return {"groups": [dict(r) for r in rows]}


@router.post("/api/groups")
def create(name: str = Form(...), members: str = Form(...), avatar: UploadFile = File(None), me: dict = Depends(get_current_user)):
    name = name.strip()[:40]
    with get_db() as conn:
        allowed = {r["id"] for r in conn.execute(MUTUAL, (me["id"],)).fetchall()}
        chosen = {int(x) for x in members.split(",") if x.isdigit()} & allowed
        if not name or not chosen:
            raise HTTPException(400, "Nom yozing va kamida bitta do'st tanlang.")
        group_id = uuid.uuid4().hex
        conn.execute("INSERT INTO chat_groups VALUES (?, ?, ?, ?)", (group_id, name, _avatar(avatar) if avatar else "", _now()))
        for user_id in chosen | {me["id"]}:
            conn.execute("INSERT INTO group_members VALUES (?, ?)", (group_id, user_id))
    return {"id": group_id}


@router.post("/api/groups/{group_id}/edit")
def edit(group_id: str, name: str = Form(...), avatar: UploadFile = File(None), me: dict = Depends(get_current_user)):
    with get_db() as conn:
        _member(conn, group_id, me["id"])
        if name.strip():
            conn.execute("UPDATE chat_groups SET name = ? WHERE id = ?", (name.strip()[:40], group_id))
        if avatar:
            conn.execute("UPDATE chat_groups SET avatar = ? WHERE id = ?", (_avatar(avatar), group_id))
    return {"ok": True}


@router.post("/api/groups/{group_id}/leave")
def leave(group_id: str, me: dict = Depends(get_current_user)):
    with get_db() as conn:
        conn.execute("DELETE FROM group_members WHERE group_id = ? AND user_id = ?", (group_id, me["id"]))
    return {"ok": True}


@router.get("/api/groups/{group_id}/messages")
def messages(group_id: str, me: dict = Depends(get_current_user)):
    with get_db() as conn:
        _member(conn, group_id, me["id"])
        rows = conn.execute("SELECT g.id, g.sender_id, u.username, g.body, g.mime FROM group_messages g JOIN users u ON u.id = g.sender_id "
                            "WHERE g.group_id = ? ORDER BY g.created_at DESC LIMIT 100", (group_id,)).fetchall()
    return {"me": me["id"], "messages": [dict(r) for r in rows][::-1]}


@router.post("/api/groups/{group_id}/messages")
def send(group_id: str, body: str = Form(""), file: UploadFile = File(None), me: dict = Depends(get_current_user)):
    with get_db() as conn:
        _member(conn, group_id, me["id"])
    media, mime, body = "", "", body.strip()[:2000]
    if file:
        mime = (file.content_type or "").split(";")[0].lower()
        raw = file.file.read(45_000_001)
        if mime not in TYPES or len(raw) > 45_000_000:
            raise HTTPException(400, "Fayl turi mos emas yoki 45 MB dan katta.")
        folder = UPLOADS_DIR / "groups"
        folder.mkdir(parents=True, exist_ok=True)
        media = uuid.uuid4().hex
        (folder / media).write_bytes(raw)
    elif not body:
        raise HTTPException(400, "Xabar bo'sh.")
    with get_db() as conn:
        conn.execute("INSERT INTO group_messages VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (uuid.uuid4().hex, group_id, me["id"], body, media, mime, _now()))
    return {"ok": True}


@router.get("/api/group-media/{message_id}")
def media(message_id: str, me: dict = Depends(get_current_user)):
    with get_db() as conn:
        row = conn.execute("SELECT group_id, media, mime FROM group_messages WHERE id = ?", (message_id,)).fetchone()
        if not row or not row["media"]:
            raise HTTPException(404, "Fayl topilmadi.")
        _member(conn, row["group_id"], me["id"])
    return FileResponse(UPLOADS_DIR / "groups" / row["media"], media_type=row["mime"])


@router.get("/groups.js")
def script():
    return FileResponse(Path(__file__).resolve().parent.parent / "frontend" / "groups.js")
