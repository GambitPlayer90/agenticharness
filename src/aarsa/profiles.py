"""Local, non-secret provider profiles; optional explicit OS-keyring storage."""
from __future__ import annotations
import json
import os
import hashlib
from pathlib import Path
from .config import Config,ProviderConfig
from .workspace import atomic_write

class Profiles:
    def __init__(self,home):self.path=Path(home)/'providers.json'
    def read(self):
        if not self.path.exists():return {'active':None,'profiles':{}}
        d=json.loads(self.path.read_text())
        if not isinstance(d,dict) or not isinstance(d.get('profiles'),dict):raise ValueError('Invalid provider profile file')
        return d
    @staticmethod
    def id(p):return hashlib.sha256((p.kind+'\n'+p.base_url.rstrip('/')+'\n'+p.model).encode()).hexdigest()[:20]
    def save(self,p,*,remember_key=False):
        d=self.read(); ident=self.id(p); old=d['profiles'].get(ident,{})
        stored=False
        if remember_key:
            import keyring
            secret=os.getenv(p.key_env)
            if not secret:raise ValueError('No API key to remember')
            # Reject known insecure/null keyring backends; never fall back to plaintext.
            backend=keyring.get_keyring(); module=type(backend).__module__
            if not module.startswith(('keyring.backends.SecretService','keyring.backends.kwallet','keyring.backends.macOS','keyring.backends.Windows')):
                raise RuntimeError('No supported OS credential store; use process-only API keys.')
            keyring.set_password('aarsa',ident,secret);stored=True
        elif old.get('keyring') and old.get('provider',{}).get('key_env')==p.key_env:stored=True
        d['profiles'][ident]={'provider':p.model_dump(),'keyring':stored};d['active']=ident
        atomic_write(self.path,json.dumps(d,indent=2).encode(),0o600);return ident
    def list(self):
        d=self.read();return [(ident,ProviderConfig.model_validate(row['provider']),ident==d.get('active'),bool(row.get('keyring'))) for ident,row in d['profiles'].items()]
    def select(self,ident,config,*,activate=True,load_key=True):
        d=self.read();row=d['profiles'][ident];p=ProviderConfig.model_validate(row['provider'])
        if load_key and row.get('keyring') and not os.getenv(p.key_env):
            try:
                import keyring
                module=type(keyring.get_keyring()).__module__
                if module.startswith(('keyring.backends.SecretService','keyring.backends.kwallet','keyring.backends.macOS','keyring.backends.Windows')):
                    secret=keyring.get_password('aarsa',ident)
                    if secret:os.environ[p.key_env]=secret
            except Exception:pass # explicit prompt remains available
        values=config.model_dump();values['provider']=p.model_dump();cfg=Config.model_validate(values)
        if activate:
            d['active']=ident;atomic_write(self.path,json.dumps(d,indent=2).encode(),0o600)
        return cfg
    def restore(self,config):
        ident=self.read().get('active')
        return self.select(ident,config,activate=False) if ident and not config.provider.model else config
