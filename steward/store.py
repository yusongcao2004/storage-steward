"""Private, transactional catalog. File contents and credentials are not stored here."""
import json
import os
import sqlite3
import threading
import time
import uuid
from pathlib import Path


def uid():
    return uuid.uuid4().hex


def default_home():
    return Path(os.environ.get("STORAGE_STEWARD_HOME", Path.home() / "Documents/Codex/StorageStewardData"))


class Store:
    def __init__(self, home=None):
        self.home = Path(home or default_home())
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.home, 0o700)
        self.lock = threading.RLock()
        self.db = sqlite3.connect(self.home / "catalog.sqlite3", check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA busy_timeout=5000")
        self.db.executescript("""
          CREATE TABLE IF NOT EXISTS objects(kind TEXT,id TEXT,data TEXT,PRIMARY KEY(kind,id));
          CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,time REAL,action TEXT,data TEXT);
        """)
        self.db.commit()
        os.chmod(self.home / "catalog.sqlite3", 0o600)

    def put(self, kind, obj):
        with self.lock, self.db:
            self.db.execute("INSERT OR REPLACE INTO objects VALUES(?,?,?)", (kind, obj["id"], json.dumps(obj, ensure_ascii=False)))
        return obj

    def get(self, kind, id):
        with self.lock:
            row = self.db.execute("SELECT data FROM objects WHERE kind=? AND id=?", (kind, id)).fetchone()
        if not row:
            raise ValueError("对象不存在或已经失效")
        return json.loads(row[0])

    def all(self, kind):
        with self.lock:
            return [json.loads(r[0]) for r in self.db.execute("SELECT data FROM objects WHERE kind=? ORDER BY rowid", (kind,))]

    def replace_files(self, storage_id, files):
        with self.lock, self.db:
            self.db.execute("DELETE FROM objects WHERE kind='file' AND json_extract(data,'$.storage_id')=?", (storage_id,))
            self.db.executemany("INSERT OR REPLACE INTO objects VALUES('file',?,?)", [(f["id"], json.dumps(f, ensure_ascii=False)) for f in files])

    def count_files(self):
        with self.lock:
            return self.db.execute("SELECT count(*) FROM objects WHERE kind='file'").fetchone()[0]

    def search_files(self, sid, query, limit, offset):
        clauses = "kind='file' AND instr(lower(json_extract(data,'$.rel')),?)>0"
        params = [query.lower()]
        if sid:
            clauses += " AND json_extract(data,'$.storage_id')=?"
            params.append(sid)
        with self.lock:
            total = self.db.execute('SELECT count(*) FROM objects WHERE ' + clauses, params).fetchone()[0]
            rows = self.db.execute('SELECT data FROM objects WHERE ' + clauses + " ORDER BY json_extract(data,'$.size') DESC LIMIT ? OFFSET ?", [*params, limit, offset]).fetchall()
        return total, [json.loads(r[0]) for r in rows]

    def event(self, action, **data):
        with self.lock, self.db:
            self.db.execute("INSERT INTO events(time,action,data) VALUES(?,?,?)", (time.time(), action, json.dumps(data, ensure_ascii=False)))

    def events(self):
        with self.lock:
            return [dict(id=r[0], time=r[1], action=r[2], data=json.loads(r[3])) for r in self.db.execute("SELECT * FROM events ORDER BY id DESC LIMIT 200")]
