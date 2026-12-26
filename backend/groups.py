"""Guruh chatlari: faqat a'zolar o'qiydi va yozadi."""
import base64, io, json, time, uuid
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
        conn.execute("CREATE TABLE IF NOT EXISTS group_admins (group_id TEXT PRIMARY KEY, user_id INTEGER NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS group_call (group_id TEXT NOT NULL, user_id INTEGER NOT NULL, session TEXT NOT NULL, seen DOUBLE PRECISION NOT NULL, PRIMARY KEY (group_id, user_id))")
        conn.execute("CREATE TABLE IF NOT EXISTS group_signals (id TEXT PRIMARY KEY, group_id TEXT NOT NULL, sender_id INTEGER NOT NULL, recipient_id INTEGER NOT NULL, data TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS chat_groups (id TEXT PRIMARY KEY, name TEXT NOT NULL, avatar TEXT, created_at TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS group_members (group_id TEXT NOT NULL, user_id INTEGER NOT NULL, PRIMARY KEY (group_id, user_id))")
        conn.execute("CREATE TABLE IF NOT EXISTS group_messages (id TEXT PRIMARY KEY, group_id TEXT NOT NULL, sender_id INTEGER NOT NULL, "
                     "body TEXT, media TEXT, mime TEXT, created_at TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS group_message_reactions (message_id TEXT NOT NULL, user_id INTEGER NOT NULL, emoji TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (message_id, user_id))")


def _admin(conn, group_id):
    row = conn.execute("SELECT user_id FROM group_admins WHERE group_id = ?", (group_id,)).fetchone()
    return row["user_id"] if row else None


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
        conn.execute("INSERT INTO group_admins VALUES (?, ?)", (group_id, me["id"]))
        for user_id in chosen | {me["id"]}:
            conn.execute("INSERT INTO group_members VALUES (?, ?)", (group_id, user_id))
    return {"id": group_id}


@router.post("/api/groups/{group_id}/edit")
def edit(group_id: str, name: str = Form(...), avatar: UploadFile = File(None), me: dict = Depends(get_current_user)):
    with get_db() as conn:
        _member(conn, group_id, me["id"])
        if _admin(conn, group_id) != me["id"]:
            raise HTTPException(403, "Guruhni faqat admin tahrirlay oladi.")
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
        messages = [dict(r) for r in rows][::-1]
        for item in messages:
            item["reactions"] = [dict(r) for r in conn.execute(
                "SELECT r.emoji, r.user_id, u.username FROM group_message_reactions r "
                "JOIN users u ON u.id = r.user_id WHERE r.message_id = ? ORDER BY r.created_at",
                (item["id"],)).fetchall()]
            mine = conn.execute("SELECT emoji FROM group_message_reactions WHERE message_id = ? AND user_id = ?",
                                (item["id"], me["id"])).fetchone()
            item["my_reaction"] = mine["emoji"] if mine else None
        admin = _admin(conn, group_id)
        live = conn.execute("SELECT COUNT(*) FROM group_call WHERE group_id = ? AND seen > ?", (group_id, time.time() - 10)).fetchone()[0]
    return {"me": me["id"], "admin": admin, "live": live, "messages": messages}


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


@router.post("/api/group-messages/{message_id}/delete")
def delete_message(message_id: str, me: dict = Depends(get_current_user)):
    with get_db() as conn:
        row = conn.execute("SELECT group_id, sender_id, media FROM group_messages WHERE id = ?", (message_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Xabar topilmadi.")
        _member(conn, row["group_id"], me["id"])
        if me["id"] not in (row["sender_id"], _admin(conn, row["group_id"])):
            raise HTTPException(403, "Faqat o'z xabaringizni o'chira olasiz.")
        conn.execute("DELETE FROM group_messages WHERE id = ?", (message_id,))
    if row["media"]:
        (UPLOADS_DIR / "groups" / row["media"]).unlink(missing_ok=True)
    return {"ok": True}


@router.post("/api/group-messages/{message_id}/edit")
def edit_message(message_id: str, body: str = Form(...), me: dict = Depends(get_current_user)):
    body = body.strip()[:2000]
    if not body:
        raise HTTPException(400, "Xabar bo‘sh.")
    with get_db() as conn:
        row = conn.execute("SELECT group_id, sender_id, mime FROM group_messages WHERE id = ?", (message_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Xabar topilmadi.")
        _member(conn, row["group_id"], me["id"])
        if row["sender_id"] != me["id"] or row["mime"]:
            raise HTTPException(403, "Faqat o‘zingiz yuborgan matnli xabarni tahrirlaysiz.")
        conn.execute("UPDATE group_messages SET body = ? WHERE id = ?", (body, message_id))
    return {"ok": True}


@router.post("/api/group-messages/{message_id}/reaction")
def react_message(message_id: str, emoji: str = Form(...), me: dict = Depends(get_current_user)):
    allowed = {"❤️", "😂", "😮", "😢", "🔥", "👍", "👎", "🥰", "🎉", "🙏", "😍", "👏"}
    emoji = emoji.strip()
    if emoji not in allowed:
        raise HTTPException(400, "Reaksiya noto‘g‘ri.")
    with get_db() as conn:
        row = conn.execute("SELECT group_id FROM group_messages WHERE id = ?", (message_id,)).fetchone()
        if not row:
            raise HTTPException(404, "Xabar topilmadi.")
        _member(conn, row["group_id"], me["id"])
        current = conn.execute("SELECT emoji FROM group_message_reactions WHERE message_id = ? AND user_id = ?", (message_id, me["id"])).fetchone()
        if current and current["emoji"] == emoji:
            conn.execute("DELETE FROM group_message_reactions WHERE message_id = ? AND user_id = ?", (message_id, me["id"]))
        else:
            conn.execute("INSERT INTO group_message_reactions (message_id, user_id, emoji, created_at) VALUES (?, ?, ?, ?) "
                         "ON CONFLICT(message_id, user_id) DO UPDATE SET emoji = excluded.emoji, created_at = excluded.created_at",
                         (message_id, me["id"], emoji, _now()))
        reactions = conn.execute("SELECT r.emoji, r.user_id, u.username FROM group_message_reactions r JOIN users u ON u.id = r.user_id WHERE r.message_id = ? ORDER BY r.created_at", (message_id,)).fetchall()
        mine = conn.execute("SELECT emoji FROM group_message_reactions WHERE message_id = ? AND user_id = ?", (message_id, me["id"])).fetchone()
    return {"reactions": [dict(r) for r in reactions], "my_reaction": mine["emoji"] if mine else None}


@router.get("/api/groups/{group_id}/members")
def members(group_id: str, me: dict = Depends(get_current_user)):
    with get_db() as conn:
        _member(conn, group_id, me["id"])
        rows = conn.execute("SELECT u.id, u.username FROM users u JOIN group_members m ON m.user_id = u.id WHERE m.group_id = ?", (group_id,)).fetchall()
        admin = _admin(conn, group_id)
    return {"me": me["id"], "admin": admin, "members": [dict(r) for r in rows]}


@router.post("/api/groups/{group_id}/remove/{user_id}")
def remove(group_id: str, user_id: int, me: dict = Depends(get_current_user)):
    with get_db() as conn:
        _member(conn, group_id, me["id"])
        if _admin(conn, group_id) != me["id"] or user_id == me["id"]:
            raise HTTPException(403, "Faqat admin boshqalarni chiqara oladi.")
        conn.execute("DELETE FROM group_members WHERE group_id = ? AND user_id = ?", (group_id, user_id))
        conn.execute("DELETE FROM group_call WHERE group_id = ? AND user_id = ?", (group_id, user_id))
    return {"ok": True}


@router.post("/api/groups/{group_id}/call")
def call(group_id: str, session: str = Form(...), signals: str = Form("[]"), leave: str = Form(""), me: dict = Depends(get_current_user)):
    where, key = "group_id = ? AND user_id = ?", (group_id, me["id"])
    with get_db() as conn:
        _member(conn, group_id, me["id"])
        conn.execute("DELETE FROM group_call WHERE seen <= ?", (time.time() - 10,))
        mine = conn.execute(f"SELECT session FROM group_call WHERE {where}", key).fetchone()
        if leave:
            conn.execute(f"DELETE FROM group_call WHERE {where}", key)
            return {"ok": True}
        if not mine or mine["session"] != session:
            others = conn.execute("SELECT COUNT(*) FROM group_call WHERE group_id = ? AND user_id <> ?", key).fetchone()[0]
            if others >= 6:
                raise HTTPException(400, "Qo'ng'iroq to'la (6 kishi).")
            if not others:
                conn.execute("INSERT INTO group_messages VALUES (?, ?, ?, ?, '', '', ?)",
                             (uuid.uuid4().hex, group_id, me["id"], "Video qo'ng'iroq boshlandi", _now()))
            conn.execute(f"DELETE FROM group_call WHERE {where}", key)
            conn.execute("DELETE FROM group_signals WHERE group_id = ? AND recipient_id = ?", key)
            conn.execute("INSERT INTO group_call VALUES (?, ?, ?, ?)", (group_id, me["id"], session, time.time()))
        conn.execute(f"UPDATE group_call SET seen = ? WHERE {where}", (time.time(), *key))
        for item in json.loads(signals)[:12]:
            conn.execute("INSERT INTO group_signals VALUES (?, ?, ?, ?, ?)",
                         (uuid.uuid4().hex, group_id, me["id"], int(item["to"]), json.dumps(item["data"])[:60000]))
        peers = conn.execute("SELECT c.user_id AS id, c.session, u.username FROM group_call c JOIN users u ON u.id = c.user_id "
                             "WHERE c.group_id = ? AND c.user_id <> ?", key).fetchall()
        inbox = conn.execute("SELECT id, sender_id, data FROM group_signals WHERE group_id = ? AND recipient_id = ?", key).fetchall()
        for row in inbox:
            conn.execute("DELETE FROM group_signals WHERE id = ?", (row["id"],))
    return {"me": me["id"], "peers": [dict(r) for r in peers],
            "signals": [{"from": r["sender_id"], "data": json.loads(r["data"])} for r in inbox]}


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
