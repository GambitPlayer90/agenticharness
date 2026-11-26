"""Content-integrity manifests for portable, sensitive research sessions.

A manifest is not a signature or evidence of scientific validity. Verify before
extracting; no filesystem extraction or execution is performed by verify().
"""
from __future__ import annotations
import hashlib
import json
import os
import re
import tempfile
import zipfile
from pathlib import Path

ARTIFACT = re.compile(r'artifacts/([0-9a-f]{64})\Z')
MANIFEST='integrity.json'
MAX_MEMBERS=200000
MAX_TOTAL=32*1024**3
MAX_MANIFEST=64*1024**2


def _hash(stream, size):
    h=hashlib.sha256();count=0
    while chunk:=stream.read(1024*1024):
        count+=len(chunk)
        if count>size:raise ValueError('archive member exceeds declared size')
        h.update(chunk)
    if count!=size:raise ValueError('member size mismatch')
    return h.hexdigest()


def write(path, dbpath, artifacts):
    from . import __version__
    fd, tmp=tempfile.mkstemp(prefix='.aarsa-export-',dir=path.parent)
    os.close(fd)
    try:
        files={}
        with zipfile.ZipFile(tmp,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as z:
            for name,p in [('session.sqlite',dbpath),*((f'artifacts/{p.name}',p) for p in sorted(artifacts.iterdir()) if ARTIFACT.fullmatch('artifacts/'+p.name) and p.is_file() and not p.is_symlink())]:
                with p.open('rb') as src,z.open(name,'w',force_zip64=True) as dst:
                    h=hashlib.sha256();count=0
                    while chunk:=src.read(1024*1024):
                        count+=len(chunk);h.update(chunk);dst.write(chunk)
                sha=h.hexdigest()
                if name.startswith('artifacts/') and sha!=p.name:raise ValueError('corrupt artifact: '+name)
                files[name]={'sha256':sha,'bytes':count}
            z.writestr(MANIFEST,json.dumps({'format':1,'aarsa_version':__version__,'files':files},sort_keys=True))
        verify(Path(tmp))
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    return path


def verify(path):
    with zipfile.ZipFile(path) as z:
        infos=z.infolist(); names=[i.filename for i in infos]
        if len(infos)>MAX_MEMBERS or len(names)!=len(set(names)) or sum(i.file_size for i in infos)>MAX_TOTAL:raise ValueError('duplicate or oversized export')
        if MANIFEST not in names or 'session.sqlite' not in names:raise ValueError('missing integrity manifest or database; legacy exports are not verified')
        if any(n not in (MANIFEST,'session.sqlite') and not ARTIFACT.fullmatch(n) for n in names):raise ValueError('unexpected archive path')
        if z.getinfo(MANIFEST).file_size>MAX_MANIFEST:raise ValueError('integrity manifest too large')
        data=json.loads(z.read(MANIFEST)); files=data.get('files',{})
        if data.get('format')!=1 or set(files)!=set(names)-{MANIFEST}:raise ValueError('integrity manifest membership mismatch')
        for name,record in files.items():
            info=z.getinfo(name)
            if record.get('bytes')!=info.file_size:raise ValueError('manifest size mismatch: '+name)
            with z.open(info) as stream:sha=_hash(stream,info.file_size)
            if sha!=record.get('sha256') or (name.startswith('artifacts/') and sha!=name.split('/')[1]):raise ValueError('integrity mismatch: '+name)
    return {'status':'integrity_verified','version':data.get('aarsa_version'),'files':len(files),'bytes':sum(r['bytes'] for r in files.values()),'limitation':'Hashes detect corruption relative to this unsigned manifest. They do not authenticate authorship, provenance, or scientific correctness.'}
