"""Content-addressed conversation history, shared by sessions in one state home.

Immutable linked records avoid copying all prior message bodies into every task
DB. Exports materialize their own history; old session DBs remain readable.
"""
from __future__ import annotations
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from .store import digest,dumps

MARKER='__aarsa_history_v1__'
MAX_MESSAGES=100000

class Journal:
    def __init__(self,home:Path):self.path=home/'.conversation-journal.sqlite3'
    def connect(self,readonly=False):
        if self.path.is_symlink():raise OSError('journal symlink refused')
        if readonly:
            return sqlite3.connect(self.path.as_uri()+'?mode=ro',uri=True,timeout=5)
        fd=os.open(self.path,os.O_CREAT|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd)
        db=sqlite3.connect(self.path,timeout=10)
        db.execute('CREATE TABLE IF NOT EXISTS messages(id TEXT PRIMARY KEY, parent TEXT NOT NULL, body TEXT NOT NULL)')
        return db
    def pin(self,messages):
        if len(messages)>MAX_MESSAGES:raise ValueError('conversation journal message limit reached; start a new conversation')
        parent='';rows=[]
        for m in messages:
            body=dumps(m);ident=digest(dumps([parent,body]).encode());rows.append((ident,parent,body));parent=ident
        if rows:
            with closing(self.connect()) as db:
                with db:db.executemany('INSERT OR IGNORE INTO messages VALUES(?,?,?)',rows)
        return {MARKER:True,'head':parent,'count':len(rows)}
    def read(self,ref):
        count=ref.get('count');head=ref.get('head')
        if not isinstance(count,int) or not 0<=count<=MAX_MESSAGES or not isinstance(head,str):raise ValueError('invalid journal reference')
        if count==0 and head=='':return []
        rows=[]
        with closing(self.connect(readonly=True)) as db:
            for _ in range(count):
                row=db.execute('SELECT parent,body FROM messages WHERE id=?',(head,)).fetchone()
                if row is None or digest(dumps(list(row)).encode())!=head:raise RuntimeError('conversation journal missing or corrupt; restore the state home or use a portable export')
                head,body=row;rows.append(json.loads(body))
        if head:raise RuntimeError('conversation journal length mismatch')
        return list(reversed(rows))
