"""وضع الزوار (النسخة المستضافة): من غير حسابات.

كل متصفح بياخد مساحة عمل مؤقتة خاصة بيه، مربوطة بكوكي الجلسة. مفيش تسجيل
دخول، ومفيش كلمة سر. المساحة بتتمسح بعد مدة محددة، وفيه سقف لكل جلسة وسقف
إجمالي للسيرفر، ومهمة تنظيف بتشتغل في الخلفية.
"""
import os
import shutil
import threading
import time
import uuid

from . import db


def _env(name, default=""):
    return os.environ.get(name, default)


ON = _env("NOOR_GUEST", "").strip().lower() in ("1", "true", "yes", "on")
TTL_HOURS = float(_env("GUEST_TTL_HOURS", "6"))
MAX_BOOKS = int(_env("GUEST_MAX_BOOKS", "3"))
MAX_SESSION_MB = int(_env("GUEST_MAX_SESSION_MB", "120"))
GLOBAL_MB = int(_env("GUEST_GLOBAL_MB", "1500"))
MAX_PAGES = int(_env("GUEST_MAX_PAGES", "500"))
SWEEP_SECONDS = int(_env("GUEST_SWEEP_SECONDS", "300"))

_UPLOADS = None
_ARTIFACTS = None


def utcnow():
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())


def expires_iso(hours=None):
    hours = TTL_HOURS if hours is None else hours
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(time.time() + hours * 3600))


def migrate():
    """Add the columns guests need. Safe to run on every boot."""
    for stmt in ("ALTER TABLE users ADD COLUMN kind TEXT",
                 "ALTER TABLE users ADD COLUMN expires_at TEXT",
                 "ALTER TABLE users ADD COLUMN last_seen TEXT"):
        try:
            db.run(stmt)
        except Exception:
            pass


def new_guest():
    """Create a guest user plus its session row. Returns (user_id, token)."""
    uid = "g" + uuid.uuid4().hex[:20]
    token = uuid.uuid4().hex
    now = utcnow()
    db.run("INSERT INTO users(id,email,name,pass_hash,created_at,kind,expires_at,last_seen) "
           "VALUES(?,?,?,?,?,?,?,?)",
           (uid, f"{uid}@guest.noor.local", "زائر", "guest$none$none", now, "guest", expires_iso(), now))
    db.run("INSERT INTO sessions(token,user_id,created_at) VALUES(?,?,?)", (token, uid, now))
    return uid, token


def touch(user_id):
    db.run("UPDATE users SET last_seen=? WHERE id=?", (utcnow(), user_id))


def _file_bytes(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def session_bytes(user_id):
    total = 0
    for r in db.rows("SELECT id, ext FROM books WHERE user_id=?", (user_id,)):
        total += _file_bytes(os.path.join(_UPLOADS, f"{r['id']}.{r['ext']}"))
    return total


def global_bytes():
    total = 0
    for d in (_UPLOADS, _ARTIFACTS):
        if not d or not os.path.isdir(d):
            continue
        for entry in os.scandir(d):
            if entry.is_file():
                total += _file_bytes(entry.path)
    return total


def session_books(user_id):
    row = db.one("SELECT count(*) c FROM books WHERE user_id=?", (user_id,))
    return int(row["c"]) if row else 0


def check_upload(user_id, incoming_bytes):
    """Return an Arabic refusal message, or None when the upload may proceed."""
    if not ON:
        return None
    if session_books(user_id) >= MAX_BOOKS:
        return f"الجلسة المؤقتة بتسمح بـ{MAX_BOOKS} كتب. امسح كتاباً أو افتح جلسة جديدة."
    cap = MAX_SESSION_MB * 1024 * 1024
    if incoming_bytes and session_bytes(user_id) + incoming_bytes > cap:
        return f"مساحة جلستك المؤقتة {MAX_SESSION_MB} ميجا، والملف ده أكبر من الباقي."
    if global_bytes() > GLOBAL_MB * 1024 * 1024:
        return "السيرفر ممتلئ دلوقتي. جرّب تاني بعد شوية."
    return None


def purge_user(user_id):
    books = db.rows("SELECT id, ext FROM books WHERE user_id=?", (user_id,))
    for b in books:
        for table in ("pages", "chunks", "chapters", "messages", "artifacts"):
            db.run(f"DELETE FROM {table} WHERE book_id=?", (b["id"],))
        try:
            os.remove(os.path.join(_UPLOADS, f"{b['id']}.{b['ext']}"))
        except OSError:
            pass
    for a in db.rows("SELECT path FROM artifacts WHERE user_id=?", (user_id,)):
        try:
            os.remove(a["path"])
        except OSError:
            pass
    for table in ("books", "artifacts", "messages", "user_settings", "sessions"):
        db.run(f"DELETE FROM {table} WHERE user_id=?", (user_id,))
    db.run("DELETE FROM users WHERE id=?", (user_id,))


def sweep():
    """Delete expired guest workspaces, then trim the oldest if over the global cap."""
    now = utcnow()
    expired = db.rows("SELECT id FROM users WHERE kind='guest' AND (expires_at IS NULL OR expires_at < ?)", (now,))
    for r in expired:
        purge_user(r["id"])
    cap = GLOBAL_MB * 1024 * 1024
    guard = 0
    while global_bytes() > cap and guard < 50:
        oldest = db.one("SELECT id FROM users WHERE kind='guest' ORDER BY created_at ASC LIMIT 1")
        if not oldest:
            break
        purge_user(oldest["id"])
        guard += 1
    return len(expired)


def _loop():
    while True:
        try:
            sweep()
        except Exception:
            pass
        time.sleep(SWEEP_SECONDS)


def start(uploads_dir, artifacts_dir):
    global _UPLOADS, _ARTIFACTS
    _UPLOADS, _ARTIFACTS = uploads_dir, artifacts_dir
    migrate()
    t = threading.Thread(target=_loop, daemon=True, name="guest-sweeper")
    t.start()
