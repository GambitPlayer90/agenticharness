from __future__ import annotations
import hashlib
import json
import os
import sqlite3
import tempfile
import time
import uuid
from contextlib import contextmanager
from pathlib import Path
from typing import Any
from .schema import Candidate, Evidence, Result

SCHEMA = """
CREATE TABLE IF NOT EXISTS session(id TEXT PRIMARY KEY, task TEXT NOT NULL, config TEXT NOT NULL, root TEXT NOT NULL, created REAL NOT NULL, status TEXT NOT NULL, checkpoint TEXT NOT NULL, result TEXT);
CREATE TABLE IF NOT EXISTS events(seq INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, kind TEXT NOT NULL, data TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS evidence(id TEXT PRIMARY KEY, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS candidates(id TEXT PRIMARY KEY, generation INTEGER NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS charges(id TEXT PRIMARY KEY, label TEXT NOT NULL, input INTEGER NOT NULL, output INTEGER NOT NULL, cost REAL NOT NULL, state TEXT NOT NULL, estimated INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

SCHEMA_VERSION = 13

MIGRATIONS = {
    13: """
    CREATE TABLE IF NOT EXISTS security_records(
        id TEXT PRIMARY KEY,
        campaign TEXT NOT NULL,
        kind TEXT NOT NULL,
        worker TEXT NOT NULL,
        created REAL NOT NULL,
        artifact TEXT NOT NULL,
        body TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS security_records_campaign_kind
        ON security_records(campaign,kind,created,id);
    CREATE INDEX IF NOT EXISTS security_records_worker
        ON security_records(worker,created,id);
    CREATE TABLE IF NOT EXISTS security_links(
        source TEXT NOT NULL,
        target TEXT NOT NULL,
        relation TEXT NOT NULL,
        created REAL NOT NULL,
        PRIMARY KEY(source,target,relation),
        FOREIGN KEY(source) REFERENCES security_records(id),
        FOREIGN KEY(target) REFERENCES security_records(id)
    );
    CREATE TABLE IF NOT EXISTS approval_requests(
        id TEXT PRIMARY KEY,
        worker TEXT NOT NULL,
        tool TEXT NOT NULL,
        fingerprint TEXT NOT NULL,
        status TEXT NOT NULL,
        scope TEXT NOT NULL,
        created REAL NOT NULL,
        resolved REAL,
        body TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS approval_requests_status
        ON approval_requests(status,created,id);
    """,
}

def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()

def dumps(x: Any) -> str:
    return json.dumps(x, ensure_ascii=False, sort_keys=True, separators=(",", ":"))

class Store:
    def __init__(self, path: Path, readonly=False):
        self.path = path.resolve(); self.artifacts = self.path / "artifacts"; self.readonly = readonly
        if readonly:
            self.db=sqlite3.connect((self.path/"session.sqlite").as_uri()+"?mode=ro",uri=True,isolation_level=None,timeout=0.0)
            self.db.execute("PRAGMA query_only=ON")
        else:
            self.path.mkdir(parents=True, exist_ok=True, mode=0o700); self.artifacts.mkdir(exist_ok=True, mode=0o700)
            self.db=sqlite3.connect(self.path / "session.sqlite",isolation_level=None,timeout=15)
            self.db.execute("PRAGMA journal_mode=WAL"); self.db.execute("PRAGMA synchronous=FULL")
            self.db.executescript(SCHEMA)
            self._migrate()
        self.db.row_factory=sqlite3.Row
    def _migrate(self):
        """Apply forward-only migrations only on a writable connection.

        Read-only UI/session inspection deliberately never calls this method;
        legacy sessions remain inspectable without attempting DDL.
        """
        if self.readonly: return
        current=int(self.db.execute("PRAGMA user_version").fetchone()[0])
        if current>SCHEMA_VERSION:raise RuntimeError("session schema is newer than this AARSA build")
        for version in sorted(MIGRATIONS):
            if version<=current:continue
            try:self.db.executescript("BEGIN IMMEDIATE;\n"+MIGRATIONS[version]+f"\nPRAGMA user_version={version};\nCOMMIT;")
            except BaseException:
                if self.db.in_transaction:self.db.execute("ROLLBACK")
                raise
            current=version
    def schema_version(self):
        return int(self.db.execute("PRAGMA user_version").fetchone()[0])
    def has_table(self,name):
        if not isinstance(name,str) or not name.replace('_','').isalnum():raise ValueError("invalid table name")
        return self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",(name,)).fetchone() is not None
    def close(self): self.db.close()
    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK"); raise
        else: self.db.execute("COMMIT")
    @contextmanager
    def lock(self):
        import fcntl
        with (self.path / "run.lock").open("a") as f:
            try: fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as e: raise RuntimeError("session is already running") from e
            try: yield
            finally: fcntl.flock(f, fcntl.LOCK_UN)
    def initialize(self, task, config, root):
        self.db.execute("INSERT INTO session VALUES(?,?,?,?,?,?,?,NULL)", (self.path.name, task, dumps(config), str(root), time.time(), "ready", dumps({"generation":0,"population":[],"archive":[],"reviews":[],"width":1 if config["rsa"].get("progressive") else config["rsa"]["population"],"stale":0,"signals":[]})))
        self.event("session.created", task=task)
    def info(self):
        row = self.db.execute("SELECT * FROM session").fetchone()
        if not row: raise ValueError("not an initialized session")
        result = dict(row)
        for k in ("config","checkpoint","result"):
            if result[k] is not None: result[k] = json.loads(result[k])
        return result
    def status(self, status): self.db.execute("UPDATE session SET status=?", (status,))
    def finish(self, result: Result, status="complete"):
        with self.transaction():
            self.db.execute("UPDATE session SET status=?, result=?", (status, result.model_dump_json()))
            self.event("session.finished", reason=result.stop_reason, selected=result.selected, status=status)
    def checkpoint(self, state, candidates):
        with self.transaction():
            for c in candidates:
                self.db.execute("INSERT OR REPLACE INTO candidates VALUES(?,?,?)", (c.id,c.generation,c.model_dump_json()))
            self.db.execute("UPDATE session SET checkpoint=?", (dumps(state),))
            self.event("generation.committed", generation=state["generation"], candidates=state["population"], width=state["width"],
                       hypotheses=sum(len(c.hypotheses) for c in candidates),
                       rejected=sum(len(set(c.rejected)|{h.claim for h in c.hypotheses if h.status=="refuted"}) for c in candidates))
    def save_candidate(self, candidate):
        """Persist completed workers independently of a generation barrier."""
        with self.transaction():
            self.db.execute("INSERT OR REPLACE INTO candidates VALUES(?,?,?)", (candidate.id,candidate.generation,candidate.model_dump_json()))
            self.event("worker.checkpointed",worker=candidate.id,generation=candidate.generation,slot=candidate.slot)
    def candidate(self, id):
        row = self.db.execute("SELECT body FROM candidates WHERE id=?", (id,)).fetchone()
        if not row: raise KeyError(id)
        return Candidate.model_validate_json(row[0])
    def candidates(self):
        return [Candidate.model_validate_json(r[0]) for r in self.db.execute("SELECT body FROM candidates ORDER BY generation,id")]
    def event(self, event_kind, **data):
        self.db.execute("INSERT INTO events(at,kind,data) VALUES(?,?,?)", (time.time(),event_kind,dumps(data)))
    def events(self, after=0, limit=200):
        return [dict(seq=r[0], at=r[1], kind=r[2], data=json.loads(r[3])) for r in self.db.execute("SELECT seq,at,kind,data FROM events WHERE seq>? ORDER BY seq LIMIT ?",(after,limit))]
    def put(self, data: bytes) -> str:
        h = digest(data); target = self.artifacts / h
        if target.exists():
            if digest(target.read_bytes()) != h: raise RuntimeError("artifact corruption")
            return h
        fd, tmp = tempfile.mkstemp(dir=self.artifacts)
        try:
            with os.fdopen(fd,"wb") as f: f.write(data); f.flush(); os.fsync(f.fileno())
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
        return h
    def get(self, h: str) -> bytes:
        if len(h)!=64 or any(c not in "0123456789abcdef" for c in h): raise ValueError("invalid artifact hash")
        data = (self.artifacts / h).read_bytes()
        if digest(data)!=h: raise RuntimeError("artifact integrity failure")
        return data
    def observe(self, worker, kind, source, raw: bytes, **meta) -> Evidence:
        a = self.put(raw)
        e = Evidence(id="E-"+uuid.uuid4().hex, artifact=a, kind=kind, source=source, worker=worker, meta=meta)
        self.db.execute("INSERT INTO evidence VALUES(?,?)", (e.id,e.model_dump_json()))
        self.event("evidence.added", id=e.id, worker=worker, source=source, kind=kind)
        return e
    def evidence(self, id):
        r = self.db.execute("SELECT body FROM evidence WHERE id=?", (id,)).fetchone()
        if r is None: raise KeyError(id)
        return Evidence.model_validate_json(r[0])
    def all_evidence(self):
        return [Evidence.model_validate_json(r[0]) for r in self.db.execute("SELECT body FROM evidence ORDER BY rowid")]
    def set_meta(self,k,v):
        if k=='history' and isinstance(v,list):
            from .journal import Journal
            v=Journal(self.path.parent).pin(v)
        self.db.execute("INSERT OR REPLACE INTO metadata VALUES(?,?)",(k,dumps(v)))
    def meta(self,k,default=None):
        r=self.db.execute("SELECT value FROM metadata WHERE key=?",(k,)).fetchone();value=json.loads(r[0]) if r else default
        if k=='history' and isinstance(value,dict):
            from .journal import Journal,MARKER
            if value.get(MARKER):return Journal(self.path.parent).read(value)
        return value
    def usage(self):
        r=self.db.execute("SELECT count(*),coalesce(sum(input),0),coalesce(sum(output),0),coalesce(sum(cost),0),coalesce(sum(estimated),0),coalesce(sum(CASE WHEN estimated=0 THEN input ELSE 0 END),0),coalesce(sum(CASE WHEN estimated=0 THEN output ELSE 0 END),0),coalesce(sum(CASE WHEN estimated=1 THEN input ELSE 0 END),0),coalesce(sum(CASE WHEN estimated=1 THEN output ELSE 0 END),0) FROM charges").fetchone()
        return dict(calls=r[0],input_tokens=r[1],output_tokens=r[2],tokens=r[1]+r[2],estimated_dollars=r[3],estimated_calls=r[4],reported_input_tokens=r[5],reported_output_tokens=r[6],reserved_input_tokens=r[7],reserved_output_tokens=r[8],reported_tokens=r[5]+r[6],reserved_tokens=r[7]+r[8])
