"""Noor — Arabic study assistant. FastAPI app: auth, upload, ask, summarise, exam."""
import hashlib
import json
import os
import re
import secrets
import threading
import time
import uuid

from fastapi import FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import db, guest, ingest, llm, ocr, retrieve, study

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
DATA_DIR = os.path.abspath(os.environ.get("DATA_DIR", os.path.join(ROOT, "data")))
UPLOADS = os.path.join(DATA_DIR, "uploads")
ARTIFACTS = os.path.join(DATA_DIR, "artifacts")
for d in (DATA_DIR, UPLOADS, ARTIFACTS):
    os.makedirs(d, exist_ok=True)

db.init(os.path.join(DATA_DIR, "noor.db"))
study.DATA_DIR = DATA_DIR

if guest.ON:
    guest.start(UPLOADS, ARTIFACTS)
    ingest.MAX_BOOK_PAGES = guest.MAX_PAGES

MAX_UPLOAD = int(os.environ.get("MAX_UPLOAD_MB", "200")) * 1024 * 1024
ALLOWED = {"pdf", "png", "jpg", "jpeg", "webp", "tif", "tiff", "bmp", "docx", "doc", "heic"}

app = FastAPI(title="Noor", docs_url=None, redoc_url=None)


@app.middleware("http")
async def guest_session(request: Request, call_next):
    """في وضع الزوار: أول زيارة بتفتح مساحة عمل مؤقتة بدل شاشة الدخول."""
    if guest.ON and request.url.path != "/healthz" and not request.url.path.startswith("/static"):
        token = request.cookies.get("noor_session")
        row = db.one("SELECT user_id FROM sessions WHERE token=?", (token,)) if token else None
        if row:
            guest.touch(row["user_id"])
        else:
            _uid, token = guest.new_guest()
            # the downstream handler gets its own Request built from this scope,
            # so the fresh cookie has to go into the scope headers.
            existing = request.headers.get("cookie")
            raw = f"noor_session={token}" + (f"; {existing}" if existing else "")
            headers = [(k, v) for k, v in request.scope["headers"] if k != b"cookie"]
            headers.append((b"cookie", raw.encode()))
            request.scope["headers"] = headers
            request.state.new_guest_token = token
    response = await call_next(request)
    fresh = getattr(request.state, "new_guest_token", None)
    if fresh:
        response.set_cookie("noor_session", fresh, httponly=True, samesite="lax",
                            max_age=int(guest.TTL_HOURS * 3600))
    return response
app.mount("/static", StaticFiles(directory=os.path.join(BASE, "static")), name="static")

_worker = threading.Semaphore(int(os.environ.get("INGEST_WORKERS", "1")))


def now():
    return time.strftime("%Y-%m-%dT%H:%M:%S")


# ------------------------------------------------------------------ auth
def hash_pw(pw: str, salt: str = None) -> str:
    salt = salt or secrets.token_hex(8)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt.encode(), 120_000).hex()
    return f"pbkdf2${salt}${h}"


def check_pw(pw: str, stored: str) -> bool:
    try:
        _, salt, _h = stored.split("$")
    except ValueError:
        return False
    return secrets.compare_digest(hash_pw(pw, salt), stored)


def current_user(request: Request):
    token = request.cookies.get("noor_session")
    if not token:
        return None
    row = db.one("SELECT u.id, u.email, u.name FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token=?", (token,))
    return dict(row) if row else None


def require_user(request: Request):
    u = current_user(request)
    if not u:
        raise HTTPException(status_code=401, detail="سجّل الدخول أولاً")
    return u


class Creds(BaseModel):
    email: str
    password: str
    name: str | None = None


@app.post("/api/auth/register")
def register(c: Creds):
    email = c.email.strip().lower()
    if not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", email):
        raise HTTPException(400, "اكتب بريداً صحيحاً")
    if len(c.password) < 6:
        raise HTTPException(400, "كلمة المرور ٦ أحرف على الأقل")
    if db.one("SELECT id FROM users WHERE email=?", (email,)):
        raise HTTPException(400, "هذا البريد مسجّل بالفعل، سجّل الدخول")
    uid = uuid.uuid4().hex
    name = (c.name or email.split("@")[0]).strip()[:60]
    db.run("INSERT INTO users(id,email,name,pass_hash,created_at) VALUES(?,?,?,?,?)",
           (uid, email, name, hash_pw(c.password), now()))
    return _login_response(uid, email, name)


@app.post("/api/auth/login")
def login(c: Creds):
    row = db.one("SELECT id, email, name, pass_hash FROM users WHERE email=?", (c.email.strip().lower(),))
    if not row or not check_pw(c.password, row["pass_hash"]):
        raise HTTPException(400, "البريد أو كلمة المرور غير صحيحة")
    return _login_response(row["id"], row["email"], row["name"])


def _login_response(uid, email, name):
    token = secrets.token_urlsafe(32)
    db.run("INSERT INTO sessions(token,user_id,created_at) VALUES(?,?,?)", (token, uid, now()))
    resp = JSONResponse({"ok": True, "user": {"id": uid, "email": email, "name": name}})
    resp.set_cookie("noor_session", token, httponly=True, samesite="lax", max_age=60 * 60 * 24 * 60)
    return resp


@app.post("/api/auth/logout")
def logout(request: Request):
    token = request.cookies.get("noor_session")
    if token:
        db.run("DELETE FROM sessions WHERE token=?", (token,))
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("noor_session")
    return resp


@app.get("/api/me")
def me(request: Request):
    u = current_user(request)
    if not u:
        return {"user": None}
    cfg = llm.config_for(u["id"])
    row = db.one("SELECT expires_at FROM users WHERE id=?", (u["id"],))
    return {"user": u, "model": {"configured": bool(cfg.get("model")), "name": cfg.get("model") or "",
                                 "provider": cfg.get("provider"), "base_url": cfg.get("base_url")},
            "ocr": ocr.tesseract_ok(),
            "guest": guest.ON,
            "expires_at": (row["expires_at"] if row else None),
            "limits": ({"ttl_hours": guest.TTL_HOURS, "books": guest.MAX_BOOKS,
                        "session_mb": guest.MAX_SESSION_MB, "pages": guest.MAX_PAGES}
                       if guest.ON else None)}


# ------------------------------------------------------------------ settings
class Settings(BaseModel):
    provider: str = "openai"
    base_url: str = ""
    api_key: str = ""
    model: str = ""


@app.get("/api/settings")
def get_settings(request: Request):
    u = require_user(request)
    if guest.ON:
        return {"provider": "openai", "base_url": "", "model": "", "has_key": False, "key_hint": "",
                "locked": True}
    cfg = llm.config_for(u["id"])
    key = cfg.get("api_key") or ""
    return {"provider": cfg.get("provider"), "base_url": cfg.get("base_url"),
            "model": cfg.get("model"), "has_key": bool(key), "key_hint": (key[:3] + "…" + key[-4:]) if len(key) > 8 else ""}


@app.put("/api/settings")
def put_settings(s: Settings, request: Request):
    u = require_user(request)
    if guest.ON:
        raise HTTPException(403, "إعدادات الموديل متاحة في النسخة اللي بتشغلها بنفسك")
    old = llm.config_for(u["id"])
    key = s.api_key.strip() or old.get("api_key") or ""
    db.run("""INSERT INTO user_settings(user_id,provider,base_url,api_key,model,updated_at) VALUES(?,?,?,?,?,?)
              ON CONFLICT(user_id) DO UPDATE SET provider=?, base_url=?, api_key=?, model=?, updated_at=?""",
           (u["id"], s.provider, s.base_url.strip(), key, s.model.strip(), now(),
            s.provider, s.base_url.strip(), key, s.model.strip(), now()))
    return {"ok": True, "model": s.model.strip(), "configured": bool(s.model.strip())}


@app.post("/api/settings/test")
def test_settings(request: Request):
    u = require_user(request)
    if guest.ON:
        return {"ok": False, "error": "إعدادات الموديل متاحة في النسخة اللي بتشغلها بنفسك"}
    cfg = llm.config_for(u["id"])
    model = llm.LLM(cfg)
    if not model.available:
        return {"ok": False, "error": "لم تحدد اسم الموديل"}
    try:
        out = model.chat("أنت مساعد.", "اكتب كلمة: جاهز", max_tokens=10, temperature=0)
        return {"ok": True, "reply": out[:60], "models": model.list_models()[:20]}
    except llm.LLMError as e:
        return {"ok": False, "error": str(e), "models": model.list_models()[:20]}


# ------------------------------------------------------------------ books
def _book_or_404(book_id, user):
    row = db.one("SELECT * FROM books WHERE id=? AND user_id=?", (book_id, user["id"]))
    if not row:
        raise HTTPException(404, "الكتاب غير موجود")
    return dict(row)


def _book_json(b):
    return {"id": b["id"], "title": b["title"], "status": b["status"], "progress": b["progress"],
            "pages": b["page_count"], "ocr_pages": b["ocr_pages"], "error": b["error"],
            "created_at": b["created_at"], "meta": json.loads(b["meta"]) if b["meta"] else {}}


@app.get("/api/books")
def list_books(request: Request):
    u = require_user(request)
    rows = db.rows("SELECT * FROM books WHERE user_id=? ORDER BY created_at DESC", (u["id"],))
    return {"books": [_book_json(dict(r)) for r in rows]}


@app.post("/api/books")
async def upload_book(request: Request, file: UploadFile = File(...)):
    u = require_user(request)
    name = file.filename or "book"
    ext = (name.rsplit(".", 1)[-1] if "." in name else "").lower()
    if ext == "doc":
        ext = "docx"
    if ext not in ALLOWED:
        raise HTTPException(400, "صيغة غير مدعومة. المسموح: PDF، صور، DOCX")
    if guest.ON:
        try:
            declared = int(request.headers.get("content-length") or 0)
        except ValueError:
            declared = 0
        refuse = guest.check_upload(u["id"], declared)
        if refuse:
            raise HTTPException(429 if "كتب" in refuse else 507, refuse)
    bid = ingest.new_book_id()
    path = os.path.join(UPLOADS, f"{bid}.{ext}")
    size = 0
    with open(path, "wb") as fh:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            size += len(chunk)
            if size > MAX_UPLOAD:
                fh.close()
                os.remove(path)
                raise HTTPException(413, f"الملف أكبر من {MAX_UPLOAD // (1024*1024)} ميجا")
            fh.write(chunk)
    if guest.ON:
        refuse = guest.check_upload(u["id"], size)
        if refuse:
            try:
                os.remove(path)
            except OSError:
                pass
            raise HTTPException(507, refuse)
    title = re.sub(r"[_\-]+", " ", name.rsplit(".", 1)[0]).strip()[:120] or "كتاب"
    db.run("INSERT INTO books(id,user_id,title,filename,ext,status,progress,created_at) VALUES(?,?,?,?,?,?,?,?)",
           (bid, u["id"], title, name, ext, "queued", 0, now()))
    _start_ingest(bid, path, ext)
    return {"ok": True, "book": _book_json(dict(db.one("SELECT * FROM books WHERE id=?", (bid,))))}


def _start_ingest(bid, path, ext):
    def work():
        with _worker:
            ingest.ingest(bid, path, ext)
            retrieve.invalidate(bid)

    threading.Thread(target=work, daemon=True).start()


@app.get("/api/books/{book_id}")
def book_detail(book_id: str, request: Request):
    u = require_user(request)
    b = _book_or_404(book_id, u)
    out = _book_json(b)
    out["chapters"] = study.chapters(book_id)
    return out


@app.delete("/api/books/{book_id}")
def delete_book(book_id: str, request: Request):
    u = require_user(request)
    b = _book_or_404(book_id, u)
    for table in ("pages", "chunks", "chapters", "messages", "artifacts"):
        db.run(f"DELETE FROM {table} WHERE book_id=?", (book_id,))
    db.run("DELETE FROM books WHERE id=?", (book_id,))
    try:
        os.remove(os.path.join(UPLOADS, f"{book_id}.{b['ext']}"))
    except OSError:
        pass
    retrieve.invalidate(book_id)
    return {"ok": True}


@app.get("/api/books/{book_id}/page/{page_no}")
def page_text(book_id: str, page_no: int, request: Request):
    u = require_user(request)
    _book_or_404(book_id, u)
    row = db.one("SELECT text, ocr FROM pages WHERE book_id=? AND page_no=?", (book_id, page_no))
    return {"page": page_no, "text": (row["text"] if row else ""), "ocr": bool(row["ocr"]) if row else False}


@app.get("/api/books/{book_id}/messages")
def messages(book_id: str, request: Request):
    u = require_user(request)
    _book_or_404(book_id, u)
    rows = db.rows("SELECT * FROM messages WHERE book_id=? AND user_id=? ORDER BY created_at", (book_id, u["id"]))
    out = []
    for r in rows:
        content = json.loads(r["content"])
        if r["refs"]:
            try:
                content["cites"] = json.loads(r["refs"])
            except Exception:
                content["cites"] = []
        out.append({"id": r["id"], "role": r["role"], "content": content, "created_at": r["created_at"]})
    return {"messages": out}


class AskBody(BaseModel):
    message: str
    chapter: int | None = None


@app.post("/api/books/{book_id}/ask")
def ask(book_id: str, body: AskBody, request: Request):
    u = require_user(request)
    b = _book_or_404(book_id, u)
    if b["status"] != "ready":
        raise HTTPException(409, "الكتاب لسه بيتجهز")
    q = body.message.strip()
    if not q:
        raise HTTPException(400, "اكتب سؤالك")
    db.run("INSERT INTO messages(id,book_id,user_id,role,content,created_at) VALUES(?,?,?,?,?,?)",
           (uuid.uuid4().hex[:10], book_id, u["id"], "user", json.dumps({"text": q}, ensure_ascii=False), now()))
    out = study.answer(b, u["id"], q)
    db.run("INSERT INTO messages(id,book_id,user_id,role,content,refs,created_at) VALUES(?,?,?,?,?,?,?)",
           (uuid.uuid4().hex[:10], book_id, u["id"], "assistant",
            json.dumps({"text": out.get("answer", ""), "note": out.get("note"), "mode": out.get("mode"),
                        "followups": out.get("followups", [])}, ensure_ascii=False),
            json.dumps(out.get("citations", []), ensure_ascii=False), now()))
    return out


class TargetBody(BaseModel):
    text: str = ""
    chapter: int | None = None
    page_from: int | None = None
    page_to: int | None = None
    count: int | None = None


def _resolve(b, body):
    req = study.parse_request(body.text or "")
    if body.chapter:
        req["chapter"] = body.chapter
    if body.page_from and body.page_to:
        req["page_from"], req["page_to"] = body.page_from, body.page_to
    if body.count:
        req["count"] = body.count
    got = study.resolve_range(b["id"], req, b["page_count"])
    return req, got


@app.post("/api/books/{book_id}/summary")
def summary(book_id: str, body: TargetBody, request: Request):
    u = require_user(request)
    b = _book_or_404(book_id, u)
    if b["status"] != "ready":
        raise HTTPException(409, "الكتاب لسه بيتجهز")
    req, got = _resolve(b, body)
    if not got:
        return JSONResponse({"need_target": True, "chapters": study.chapters(book_id),
                             "message": "حدد الفصل أو نطاق الصفحات اللي تحب ألخصه."})
    page_from, page_to, label = got
    data, mode = study.make_summary(b, u["id"], page_from, page_to, label)
    aid, path = study.render_summary_pdf(b, data, page_from, page_to, label, ARTIFACTS)
    db.run("INSERT INTO artifacts(id,book_id,user_id,kind,title,path,created_at) VALUES(?,?,?,?,?,?,?)",
           (aid, book_id, u["id"], "summary", data.get("title") or label, path, now()))
    return {"ok": True, "artifact": {"id": aid, "kind": "summary", "title": data.get("title") or label,
                                     "url": f"/api/artifacts/{aid}/download"},
            "preview": data, "mode": mode, "range": {"from": page_from, "to": page_to, "label": label}}


@app.post("/api/books/{book_id}/exam")
def exam(book_id: str, body: TargetBody, request: Request):
    u = require_user(request)
    b = _book_or_404(book_id, u)
    if b["status"] != "ready":
        raise HTTPException(409, "الكتاب لسه بيتجهز")
    req, got = _resolve(b, body)
    if not got:
        return JSONResponse({"need_target": True, "chapters": study.chapters(book_id),
                             "message": "حدد الفصل اللي أعمل منه الامتحان."})
    page_from, page_to, label = got
    count = req.get("count") or body.count or 10
    data, mode = study.make_exam(b, u["id"], page_from, page_to, label, count=count)
    aid, path = study.render_exam_pdf(b, data, page_from, page_to, label, ARTIFACTS)
    db.run("INSERT INTO artifacts(id,book_id,user_id,kind,title,path,created_at) VALUES(?,?,?,?,?,?,?)",
           (aid, book_id, u["id"], "exam", data.get("title") or label, path, now()))
    return {"ok": True, "artifact": {"id": aid, "kind": "exam", "title": data.get("title") or label,
                                     "url": f"/api/artifacts/{aid}/download"},
            "exam": data, "mode": mode, "range": {"from": page_from, "to": page_to, "label": label}}


@app.get("/api/artifacts/{artifact_id}/download")
def download(artifact_id: str, request: Request):
    u = require_user(request)
    row = db.one("SELECT * FROM artifacts WHERE id=? AND user_id=?", (artifact_id, u["id"]))
    if not row or not os.path.exists(row["path"]):
        raise HTTPException(404, "الملف غير موجود")
    fname = f"{row['kind']}-{row['title'][:40]}.pdf".replace("/", "-").replace(" ", "_")
    return FileResponse(row["path"], media_type="application/pdf", filename=fname)


@app.get("/api/books/{book_id}/artifacts")
def artifacts(book_id: str, request: Request):
    u = require_user(request)
    _book_or_404(book_id, u)
    rows = db.rows("SELECT id, kind, title, created_at FROM artifacts WHERE book_id=? AND user_id=? ORDER BY created_at DESC",
                   (book_id, u["id"]))
    return {"artifacts": [{"id": r["id"], "kind": r["kind"], "title": r["title"], "created_at": r["created_at"],
                           "url": f"/api/artifacts/{r['id']}/download"} for r in rows]}


@app.get("/healthz")
def healthz():
    return {"ok": True, "ocr": ocr.tesseract_ok()}


@app.get("/")
def index():
    return FileResponse(os.path.join(BASE, "static", "index.html"))
