"""Non-secret user UI preferences; explicitly saved project skill selections."""
from __future__ import annotations
import json
from pathlib import Path
from .workspace import atomic_write

DEFAULT_KEYS={'palette':'c-p','skills':'c-s','provider':'c-o','agents':'f2','details':'f3','evidence':'c-e','genealogy':'c-g','find':'c-f','editor':'f7','help':'f1'}

class Preferences:
    def __init__(self,home):self.path=Path(home)/'ui.json'
    def read(self):
        try:
            with self.path.open('rb') as f:data=json.loads(f.read(65537))
            if not isinstance(data,dict):return {}
            return data
        except (OSError,ValueError):return {}
    def save(self,**updates):
        data=self.read();data.update(updates);atomic_write(self.path,json.dumps(data,indent=2).encode(),0o600)
    def keys(self):
        from prompt_toolkit.key_binding.key_bindings import _parse_key
        raw=self.read().get('keys',{});out=dict(DEFAULT_KEYS)
        if not isinstance(raw,dict):return out
        for action,key in raw.items():
            if action not in DEFAULT_KEYS or not isinstance(key,str) or not (key.startswith('c-') or key.startswith('f')):continue
            try:_parse_key(key)
            except ValueError:continue
            if key in ('c-c','c-q','c-m','c-i','c-j','c-d','c-h','c-a','c-b','c-e','c-f','c-k','c-n','c-u','c-w','c-y','c-z') and key!=DEFAULT_KEYS[action]:continue
            if key in [v for k,v in out.items() if k!=action]:continue
            out[action]=key
        return out
    def skills(self,root):
        data=self.read().get('project_skills',{})
        if not isinstance(data,dict):return None
        value=data.get(str(Path(root).resolve()))
        return value if isinstance(value,list) and all(isinstance(s,str) for s in value) else None
    def save_skills(self,root,active):
        data=self.read().get('project_skills',{});data=data if isinstance(data,dict) else {};data[str(Path(root).resolve())]=list(active);self.save(project_skills=data)
