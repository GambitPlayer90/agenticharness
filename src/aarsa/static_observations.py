"""Normalize explicit Slither JSON and SARIF detections into source hints.

No detector result becomes a finding. Paths are bound to the current checkout;
external/unresolved locations are intentionally omitted.
"""
from pathlib import Path
from urllib.parse import unquote, urlsplit
from .store import digest


def location(root, path, lines):
    if not isinstance(path, str) or not isinstance(lines, list) or not lines or len(lines)>10000:
        return None
    if any(type(x) is not int or x < 1 for x in lines):
        return None
    try:
        parsed=urlsplit(path)
        if parsed.scheme not in ('','file') or parsed.netloc:return None
        p=Path(unquote(parsed.path))
        p=(root/p).resolve() if not p.is_absolute() else p.resolve()
        base=root.resolve()
        if not p.is_relative_to(base) or not p.is_file() or p.stat().st_size>8_000_000:return None
        raw=p.read_bytes()
        if max(lines)>len(raw.splitlines()):return None
        return {'path':p.relative_to(base).as_posix(),'sha':digest(raw),'start':min(lines),'end':max(lines)}
    except (OSError,ValueError,RuntimeError):return None


def parse_static(tool, data, root):
    rows=[]
    if not isinstance(data,dict):return rows
    if tool=='slither' and data.get('success') is True and isinstance(data.get('results'),dict):
        for d in data['results'].get('detectors',[])[:512]:
            if not isinstance(d,dict) or not isinstance(d.get('check'),str):continue
            spans=[]
            for e in d.get('elements',[])[:64]:
                if not isinstance(e,dict):continue
                m=e.get('source_mapping',{})
                if not isinstance(m,dict):continue
                loc=location(root,m.get('filename_relative') or m.get('filename_absolute'),m.get('lines'))
                if loc and loc not in spans:spans.append(loc)
            rows.append({'tool':tool,'rule':d['check'],'impact':d.get('impact'),'confidence':d.get('confidence'),'message':str(d.get('description',''))[:2000],'locations':spans,'authority':'detector hint only'})
    elif data.get('version')=='2.1.0' and isinstance(data.get('runs'),list):
        for run in data['runs'][:16]:
            if not isinstance(run,dict):continue
            for r in run.get('results',[])[:512]:
                if not isinstance(r,dict) or not isinstance(r.get('ruleId'),str):continue
                spans=[]
                for e in r.get('locations',[])[:64]:
                    if not isinstance(e,dict):continue
                    p=e.get('physicalLocation',{});a=p.get('artifactLocation',{});region=p.get('region',{})
                    first=region.get('startLine');last=region.get('endLine',first)
                    if type(first) is int and type(last) is int and 1<=first<=last:
                        loc=location(root,a.get('uri'),[first,last])
                        if loc and loc not in spans:spans.append(loc)
                rows.append({'tool':tool,'rule':r['ruleId'],'level':r.get('level'),'message':str(r.get('message',{}).get('text',''))[:2000],'locations':spans,'authority':'detector hint only'})
    return rows[:512]
