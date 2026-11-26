"""Durable, credential-free observations per provider/model.

Hints are observations, not advertised guarantees. No key values or prompts are
stored here. SQLite permits concurrent sessions; corrupt/unavailable caches are
non-fatal and never relax a configured hard limit.
"""
from __future__ import annotations
import json
import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path
from .store import digest


def key(provider):
    return digest((provider.kind+'\x00'+provider.base_url.rstrip('/')+'\x00'+provider.model+'\x00'+provider.tokenizer).encode())

class CapabilityRegistry:
    def __init__(self,home:Path):self.path=home/'.provider-capabilities.sqlite3'
    def connect(self):
        # Home is a trusted private application directory; refuse symlink caches.
        if self.path.is_symlink():raise OSError('capability cache symlink refused')
        fd=os.open(self.path,os.O_CREAT|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd)
        db=sqlite3.connect(self.path,timeout=1)
        db.execute('CREATE TABLE IF NOT EXISTS capabilities (key TEXT PRIMARY KEY, value TEXT NOT NULL)')
        return db
    def read(self,provider):
        try:
            with closing(self.connect()) as db:
                row=db.execute('SELECT value FROM capabilities WHERE key=?',(key(provider),)).fetchone()
                value=json.loads(row[0]) if row else {}
                return value if isinstance(value,dict) else {}
        except (OSError,sqlite3.Error,ValueError):return {}
    def update(self,provider,*,sample=None,**fields):
        try:
            with closing(self.connect()) as db:
                with db:
                    db.execute('BEGIN IMMEDIATE');k=key(provider);row=db.execute('SELECT value FROM capabilities WHERE key=?',(k,)).fetchone();value=json.loads(row[0]) if row else {}
                    if not isinstance(value,dict):value={}
                    if sample is not None:
                        values=[x for x in value.get('samples',[]) if isinstance(x,(int,float)) and 0<x<=10]
                        value['samples']=[*values[-31:],sample]
                    value.update(fields);value['updated']=time.time()
                    db.execute('INSERT OR REPLACE INTO capabilities VALUES (?,?)',(k,json.dumps(value)))
                    # Limit the number of stored model profiles; no user data removed.
                    db.execute('DELETE FROM capabilities WHERE key IN (SELECT key FROM capabilities ORDER BY rowid DESC LIMIT -1 OFFSET 512)')
        except (OSError,sqlite3.Error,ValueError,TypeError):pass
    def hint(self,provider):
        value=self.read(provider);hint=value.get('working_context_hint');at=value.get('context_observed_at',0)
        return hint if isinstance(hint,int) and 2048<=hint and isinstance(at,(float,int)) and time.time()-at<3600 else None
