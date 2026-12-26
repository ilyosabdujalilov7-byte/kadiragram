"""Zametkalar va bir martalik (momental) suratlar. Faqat o'zaro obunachilar ko'radi."""
import base64, io, time, uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse
from PIL import Image, ImageOps
from pydantic import BaseModel

from . import groups
from .auth import get_current_user
from .database import DATABASE_URL, UPLOADS_DIR, get_db

router = APIRouter()
router.include_router(groups.router)
FRONT = Path(__file__).resolve().parent.parent / "frontend"
# men unga obunaman va u ham menga obuna
MUTUAL = ("SELECT f.following_id FROM follows f JOIN follows b ON b.follower_id = f.following_id "
          "AND b.following_id = f.follower_id WHERE f.follower_id = ?")


def init():
    groups.init()
    with get_db() as conn:
        conn.execute("CREATE TABLE IF NOT EXISTS notes (user_id INTEGER PRIMARY KEY, body TEXT NOT NULL, created_at TEXT NOT NULL, close_friends_only INTEGER NOT NULL DEFAULT 0)")
        conn.execute("CREATE TABLE IF NOT EXISTS close_friends (owner_id INTEGER NOT NULL, friend_id INTEGER NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY(owner_id, friend_id), FOREIGN KEY(owner_id) REFERENCES users(id) ON DELETE CASCADE, FOREIGN KEY(friend_id) REFERENCES users(id) ON DELETE CASCADE)")
        if DATABASE_URL:
            conn.execute("ALTER TABLE notes ADD COLUMN IF NOT EXISTS close_friends_only INTEGER NOT NULL DEFAULT 0")
            conn.execute("ALTER TABLE stories ADD COLUMN IF NOT EXISTS close_friends_only INTEGER NOT NULL DEFAULT 0")
        else:
            note_columns = {row["name"] for row in conn.execute("PRAGMA table_info(notes)").fetchall()}
            if "close_friends_only" not in note_columns:
                conn.execute("ALTER TABLE notes ADD COLUMN close_friends_only INTEGER NOT NULL DEFAULT 0")
            story_columns = {row["name"] for row in conn.execute("PRAGMA table_info(stories)").fetchall()}
            if "close_friends_only" not in story_columns:
                conn.execute("ALTER TABLE stories ADD COLUMN close_friends_only INTEGER NOT NULL DEFAULT 0")
        conn.execute("CREATE TABLE IF NOT EXISTS instants (id TEXT PRIMARY KEY, sender_id INTEGER NOT NULL, "
                     "recipient_id INTEGER NOT NULL, image TEXT NOT NULL, caption TEXT, created_at TEXT NOT NULL)")
        # Kamera suratlari diskka bog'lanib qolmasin: rasmning o'zi bazada saqlanadi.
        conn.execute("CREATE TABLE IF NOT EXISTS instant_media (id TEXT PRIMARY KEY, mime TEXT NOT NULL, data TEXT NOT NULL)")
        conn.execute("CREATE TABLE IF NOT EXISTS instant_views (instant_id TEXT NOT NULL, viewer_id INTEGER NOT NULL, viewed_at TEXT NOT NULL, PRIMARY KEY (instant_id, viewer_id))")
        conn.execute("CREATE TABLE IF NOT EXISTS instant_reactions (instant_id TEXT NOT NULL, user_id INTEGER NOT NULL, emoji TEXT NOT NULL, created_at TEXT NOT NULL, PRIMARY KEY (instant_id, user_id))")


def _since():
    return (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()


class Note(BaseModel):
    body: str
    close_friends_only: bool = False


class CloseFriendsUpdate(BaseModel):
    user_ids: list[int] = []


@router.get("/api/notes")
def notes(me: dict = Depends(get_current_user)):
    with get_db() as conn:
        rows = conn.execute(
            "SELECT u.id, u.username, u.avatar_url, n.body FROM users u "
            "LEFT JOIN notes n ON n.user_id = u.id AND n.created_at > ? "
            f"WHERE u.id = ? OR (n.body IS NOT NULL AND (n.close_friends_only = 0 OR EXISTS (SELECT 1 FROM close_friends cf WHERE cf.owner_id = n.user_id AND cf.friend_id = ?)) AND u.id IN ({MUTUAL})) ORDER BY n.created_at DESC",
            (_since(), me["id"], me["id"], me["id"])).fetchall()
    return {"me": me["id"], "notes": [dict(r) for r in rows]}


@router.get("/api/close-friends")
def get_close_friends(me: dict = Depends(get_current_user)):
    with get_db() as conn:
        candidates = conn.execute(
            f"SELECT u.id, u.username, u.full_name, u.avatar_url FROM users u WHERE u.id IN ({MUTUAL}) ORDER BY u.username",
            (me["id"],),
        ).fetchall()
        selected = conn.execute("SELECT friend_id FROM close_friends WHERE owner_id = ?", (me["id"],)).fetchall()
    return {"users": [dict(row) for row in candidates], "selected_ids": [int(row["friend_id"]) for row in selected]}


@router.put("/api/close-friends")
def update_close_friends(payload: CloseFriendsUpdate, me: dict = Depends(get_current_user)):
    ids = list(dict.fromkeys(int(value) for value in payload.user_ids if int(value) != int(me["id"])))
    with get_db() as conn:
        mutual_ids = {int(row["id"]) for row in conn.execute(
            f"SELECT u.id FROM users u WHERE u.id IN ({MUTUAL})", (me["id"],)
        ).fetchall()}
        if any(uid not in mutual_ids for uid in ids):
            raise HTTPException(400, "Faqat o'zaro obunachilarni tanlash mumkin.")
        conn.execute("DELETE FROM close_friends WHERE owner_id = ?", (me["id"],))
        now = datetime.now(timezone.utc).isoformat()
        conn.executemany("INSERT INTO close_friends (owner_id, friend_id, created_at) VALUES (?, ?, ?)",
                         [(me["id"], uid, now) for uid in ids])
    return {"ok": True, "selected_ids": ids}


@router.put("/api/notes")
async def save_note(note: Note, me: dict = Depends(get_current_user)):
    body = note.body.strip()[:60]
    with get_db() as conn:
        if body:
            conn.execute("INSERT INTO notes (user_id, body, created_at, close_friends_only) VALUES (?, ?, ?, ?) ON CONFLICT (user_id) "
                         "DO UPDATE SET body = excluded.body, created_at = excluded.created_at, close_friends_only = excluded.close_friends_only",
                         (me["id"], body, datetime.now(timezone.utc).isoformat(), int(note.close_friends_only)))
            from . import main as app_main
            mention_targets = await app_main._deliver_mention_messages(conn, body, me, "note", me["id"], "")
        else:
            conn.execute("DELETE FROM notes WHERE user_id = ?", (me["id"],))
            mention_targets = []
    from . import main as app_main
    await app_main._push_mention_messages(mention_targets)
    return {"ok": True}


def _data_url(value, conn):
    if value.startswith("db|"):
        name = value.split("|", 1)[1]
        row = conn.execute("SELECT mime, data FROM instant_media WHERE id = ?", (name,)).fetchone()
        if not row:
            raise HTTPException(404, "Surat fayli topilmadi.")
        return f"data:{row['mime']};base64,{row['data']}"
    if "|" not in value:  # eski yozuvlar bazada base64 holida
        return "data:image/jpeg;base64," + value
    mime, name = value.split("|", 1)
    path = UPLOADS_DIR / "instants" / name
    if not path.is_file():
        raise HTTPException(404, "Eski surat fayli serverda topilmadi.")
    return f"data:{mime};base64," + base64.b64encode(path.read_bytes()).decode()


@router.post("/api/instants")
def send_instant(file: UploadFile = File(...), caption: str = Form(""), me: dict = Depends(get_current_user)):
    raw = file.file.read(12_000_001)
    if len(raw) > 12_000_000:
        raise HTTPException(400, "Fayl juda katta.")
    mime = (file.content_type or "").split(";")[0].lower()
    if mime not in ("video/mp4", "video/webm", "video/quicktime"):
        try:
            img = ImageOps.exif_transpose(Image.open(io.BytesIO(raw))).convert("RGB")
        except Exception:
            raise HTTPException(400, "Surat yaroqsiz.")
        img.thumbnail((1080, 1080))
        out = io.BytesIO()
        img.save(out, "JPEG", quality=80)
        raw, mime = out.getvalue(), "image/jpeg"
    folder = UPLOADS_DIR / "instants"
    now = datetime.now(timezone.utc).isoformat()
    with get_db() as conn:
        # Moment profil egasiga obuna bo'lgan barcha foydalanuvchilarga ko'rinadi.
        followers = [r[0] for r in conn.execute(
            "SELECT follower_id FROM follows WHERE following_id = ?", (me["id"],)
        ).fetchall()]
        conn.execute("DELETE FROM instants WHERE created_at <= ?", (_since(),))
        name = uuid.uuid4().hex
        if mime.startswith("video/"):
            # Video fayllar hozircha mavjud media saqlash yo'lida qoladi.
            folder.mkdir(parents=True, exist_ok=True)
            for old in folder.iterdir():
                if time.time() - old.stat().st_mtime > 86400:
                    old.unlink(missing_ok=True)
            (folder / name).write_bytes(raw)
            image_ref = f"{mime}|{name}"
        else:
            # Suratlar Postgres/SQLite bazasida saqlanadi; Render qayta ishga tushsa ham yo'qolmaydi.
            encoded = base64.b64encode(raw).decode("ascii")
            conn.execute("INSERT INTO instant_media (id, mime, data) VALUES (?, ?, ?)", (name, mime, encoded))
            image_ref = f"db|{name}"
        # Har bir qabul qiluvchi uchun ko'rish qatori, rasmning o'zi esa bazada bir marta.
        for user_id in followers + [me["id"]]:
            conn.execute("INSERT INTO instants VALUES (?, ?, ?, ?, ?, ?)",
                         (uuid.uuid4().hex, me["id"], user_id, image_ref, caption.strip()[:100], now))
        conn.execute("DELETE FROM instant_media WHERE id NOT IN "
                     "(SELECT SUBSTR(image, 4) FROM instants WHERE image LIKE 'db|%')")
    return {"sent": len(followers)}


@router.get("/api/instants")
def inbox(me: dict = Depends(get_current_user)):
    with get_db() as conn:
        # Har bir momentning muallifga tegishli nusxasi barcha obunachilar uchun manba bo'ladi.
        # Shu yo'l bilan eski joylangan momentlar ham yangi obunachilarga ko'rinadi.
        rows = conn.execute(
            "SELECT i.id, i.image, u.username, u.avatar_url FROM instants i JOIN users u ON u.id = i.sender_id "
            "WHERE i.recipient_id = i.sender_id AND i.created_at > ? "
            "AND i.sender_id IN (SELECT following_id FROM follows WHERE follower_id = ?) "
            "AND NOT EXISTS (SELECT 1 FROM instant_views v WHERE v.instant_id = i.id AND v.viewer_id = ?) "
            "ORDER BY i.created_at DESC",
            (_since(), me["id"], me["id"])).fetchall()
        instants = []
        for row in rows:
            item = dict(row)
            item["preview"] = _data_url(item.pop("image"), conn)
            instants.append(item)
    return {"instants": instants}


@router.delete("/api/instants/{instant_id}")
def delete_instant(instant_id: str, me: dict = Depends(get_current_user)):
    with get_db() as conn:
        row = conn.execute("SELECT id FROM instants WHERE id = ? AND sender_id = ? AND recipient_id = sender_id AND created_at > ?",
                           (instant_id, me["id"], _since())).fetchone()
        if not row:
            raise HTTPException(404, "Moment topilmadi yoki muddati tugagan.")
        conn.execute("DELETE FROM instants WHERE id = ? AND sender_id = ?", (instant_id, me["id"]))
        conn.execute("DELETE FROM instant_reactions WHERE instant_id = ?", (instant_id,))
        conn.execute("DELETE FROM instant_views WHERE instant_id = ?", (instant_id,))
        conn.execute("DELETE FROM notifications WHERE instant_id = ?", (instant_id,))
    return {"ok": True}


@router.get("/api/instants/mine")
def mine(me: dict = Depends(get_current_user)):
    with get_db() as conn:
        rows = conn.execute("SELECT id, image, caption FROM instants WHERE sender_id = ? AND recipient_id = ? AND created_at > ? "
                            "ORDER BY created_at DESC LIMIT 12", (me["id"], me["id"], _since())).fetchall()
        items, unavailable = [], 0
        for row in rows:
            try:
                reactions = conn.execute(
                    "SELECT r.emoji, u.id AS user_id, u.username, u.avatar_url FROM instant_reactions r "
                    "JOIN users u ON u.id = r.user_id WHERE r.instant_id = ? ORDER BY r.created_at",
                    (row["id"],),
                ).fetchall()
                items.append({"id": row["id"], "media": _data_url(row["image"], conn), "caption": row["caption"],
                              "reactions": [dict(r) for r in reactions]})
            except HTTPException:
                unavailable += 1
    return {"instants": items, "unavailable_count": unavailable}


@router.post("/api/instants/{instant_id}/open")
def open_instant(instant_id: str, me: dict = Depends(get_current_user)):
    with get_db() as conn:
        row = conn.execute(
            "SELECT sender_id, recipient_id, image, caption FROM instants "
            "WHERE id = ? AND recipient_id = sender_id AND created_at > ? "
            "AND sender_id IN (SELECT following_id FROM follows WHERE follower_id = ?)",
            (instant_id, _since(), me["id"])).fetchone()
        if not row:
            raise HTTPException(404, "Surat endi mavjud emas.")
        conn.execute(
            "INSERT OR IGNORE INTO instant_views (instant_id, viewer_id, viewed_at) VALUES (?, ?, ?)",
            (instant_id, me["id"], datetime.now(timezone.utc).isoformat()))
        media = _data_url(row["image"], conn)
        reaction = conn.execute("SELECT emoji FROM instant_reactions WHERE instant_id = ? AND user_id = ?",
                                (instant_id, me["id"])).fetchone()
    return {"id": instant_id, "media": media, "caption": row["caption"],
            "my_reaction": reaction["emoji"] if reaction else None}


class InstantReaction(BaseModel):
    emoji: str


@router.post("/api/instants/{instant_id}/react")
async def react_to_instant(instant_id: str, payload: InstantReaction, me: dict = Depends(get_current_user)):
    allowed = {"❤️", "😍", "😂", "🔥", "👏", "😮"}
    emoji = payload.emoji.strip()
    if emoji not in allowed:
        raise HTTPException(400, "Bu reaksiya qo‘llab-quvvatlanmaydi.")
    notification = None
    with get_db() as conn:
        moment = conn.execute(
            "SELECT id, sender_id FROM instants WHERE id = ? AND recipient_id = sender_id AND created_at > ? "
            "AND sender_id IN (SELECT following_id FROM follows WHERE follower_id = ?)",
            (instant_id, _since(), me["id"])).fetchone()
        if not moment:
            raise HTTPException(404, "Moment topilmadi yoki muddati tugagan.")
        owner_id = int(moment["sender_id"])
        if owner_id == int(me["id"]):
            raise HTTPException(400, "O‘z momentingizga reaksiya bosib bo‘lmaydi.")
        existing = conn.execute("SELECT emoji FROM instant_reactions WHERE instant_id = ? AND user_id = ?",
                                (instant_id, me["id"])).fetchone()
        if existing and existing["emoji"] == emoji:
            conn.execute("DELETE FROM instant_reactions WHERE instant_id = ? AND user_id = ?", (instant_id, me["id"]))
            selected = None
        else:
            if existing:
                conn.execute("UPDATE instant_reactions SET emoji = ?, created_at = ? WHERE instant_id = ? AND user_id = ?",
                             (emoji, datetime.now(timezone.utc).isoformat(), instant_id, me["id"]))
            else:
                conn.execute("INSERT INTO instant_reactions (instant_id, user_id, emoji, created_at) VALUES (?, ?, ?, ?)",
                             (instant_id, me["id"], emoji, datetime.now(timezone.utc).isoformat()))
            selected = emoji
            created_at = datetime.now(timezone.utc).isoformat()
            message = "momentingizga " + emoji + " reaksiyasini bosdi"
            conn.execute(
                "INSERT INTO notifications (recipient_id, actor_id, type, post_id, reel_id, instant_id, message, is_read, created_at) "
                "VALUES (?, ?, 'instant_reaction', NULL, NULL, ?, ?, 0, ?)",
                (owner_id, me["id"], instant_id, message, created_at))
            notification = {"actor_id": me["id"], "actor_username": me["username"], "type": "instant_reaction",
                            "instant_id": instant_id, "message": message, "created_at": created_at}
        reactions = conn.execute(
            "SELECT r.emoji, u.id AS user_id, u.username, u.avatar_url FROM instant_reactions r "
            "JOIN users u ON u.id = r.user_id WHERE r.instant_id = ? ORDER BY r.created_at",
            (instant_id,)).fetchall()
    if notification:
        from . import main
        await main.ws_manager.send_to_user(owner_id, {"type": "notification", "notification": notification})
    return {"my_reaction": selected, "reactions": [dict(r) for r in reactions]}


@router.get("/insta.js")
def script():
    return FileResponse(FRONT / "insta.js")


@router.get("/insta.css")
def style():
    return FileResponse(FRONT / "insta.css")
