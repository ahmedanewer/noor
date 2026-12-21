"""SQLite storage for the study platform. One file, WAL, thread-safe helpers."""
import os
import pathlib
import sqlite3
import threading

_LOCK = threading.RLock()
_CONN = None

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id TEXT PRIMARY KEY, email TEXT UNIQUE NOT NULL, name TEXT,
  pass_hash TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS sessions(
  token TEXT PRIMARY KEY, user_id TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS user_settings(
  user_id TEXT PRIMARY KEY, provider TEXT, base_url TEXT, api_key TEXT,
  model TEXT, updated_at TEXT);
CREATE TABLE IF NOT EXISTS books(
  id TEXT PRIMARY KEY, user_id TEXT NOT NULL, title TEXT NOT NULL,
  filename TEXT, ext TEXT, status TEXT NOT NULL DEFAULT 'queued',
  progress INTEGER NOT NULL DEFAULT 0, page_count INTEGER DEFAULT 0,
  ocr_pages INTEGER DEFAULT 0, error TEXT, created_at TEXT NOT NULL,
  ready_at TEXT, meta TEXT);
CREATE TABLE IF NOT EXISTS pages(
  book_id TEXT NOT NULL, page_no INTEGER NOT NULL, text TEXT,
  chars INTEGER DEFAULT 0, ocr INTEGER DEFAULT 0,
  PRIMARY KEY(book_id, page_no));
CREATE TABLE IF NOT EXISTS chunks(
  id INTEGER PRIMARY KEY AUTOINCREMENT, book_id TEXT NOT NULL,
  ord INTEGER NOT NULL, page_from INTEGER NOT NULL, page_to INTEGER NOT NULL,
  text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_chunks_book ON chunks(book_id);
CREATE TABLE IF NOT EXISTS chapters(
  book_id TEXT NOT NULL, ord INTEGER NOT NULL, title TEXT NOT NULL,
  page_from INTEGER NOT NULL, page_to INTEGER NOT NULL,
  PRIMARY KEY(book_id, ord));
CREATE TABLE IF NOT EXISTS artifacts(
  id TEXT PRIMARY KEY, book_id TEXT, user_id TEXT NOT NULL, kind TEXT NOT NULL,
  title TEXT, path TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS messages(
  id TEXT PRIMARY KEY, book_id TEXT NOT NULL, user_id TEXT NOT NULL,
  role TEXT NOT NULL, content TEXT, refs TEXT, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS idx_messages_book ON messages(book_id, created_at);
"""


def init(path):
    global _CONN
    p = pathlib.Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    _CONN = sqlite3.connect(str(p), check_same_thread=False, timeout=30)
    _CONN.row_factory = sqlite3.Row
    _CONN.execute("PRAGMA journal_mode=WAL")
    _CONN.execute("PRAGMA synchronous=NORMAL")
    _CONN.executescript(SCHEMA)
    _CONN.commit()
    return _CONN


def rows(sql, args=()):
    with _LOCK:
        return _CONN.execute(sql, args).fetchall()


def one(sql, args=()):
    with _LOCK:
        return _CONN.execute(sql, args).fetchone()


def run(sql, args=()):
    with _LOCK:
        cur = _CONN.execute(sql, args)
        _CONN.commit()
        return cur


def runmany(sql, seq):
    if not seq:
        return
    with _LOCK:
        _CONN.executemany(sql, seq)
        _CONN.commit()
