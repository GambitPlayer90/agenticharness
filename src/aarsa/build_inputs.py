"""Bounded, immutable compiler-input capture outside checkout manifests."""
from __future__ import annotations
import os
import stat
from .workspace import ignored


def capture_build_info(store,root,cfg):
    artifacts={};warnings=[];total=0;count=0;excluded=[]
    if cfg.generated_policy=='auto':
        for name in ('out','artifacts','cache','broadcast'):
            if './'+name not in cfg.ignore:continue
            folder=root/name
            if not folder.is_dir() or folder.is_symlink():continue
            excluded.append(name)
            sub=folder/'build-info'
            if not sub.is_dir() or sub.is_symlink():continue
            for p in sorted(sub.iterdir()):
                if p.is_symlink() or p.suffix!='.json':continue
                if count>=64:warnings.append('Compiler artifact count bound reached.');break
                count+=1
                rel=p.relative_to(root).as_posix()
                # Keep all explicit user exclusions, except the generated root.
                if ignored(p.relative_to(root),[x for x in cfg.ignore if x!='./'+name]):continue
                try:
                    fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
                    with os.fdopen(fd,'rb') as f:
                        st=os.fstat(f.fileno())
                        if not stat.S_ISREG(st.st_mode):continue
                        cap=min(cfg.max_build_info_bytes,cfg.max_build_info_total-total)
                        if st.st_size>cap:
                            warnings.append('Compiler artifact exceeds separate capture bound: '+rel);continue
                        data=f.read(cap+1)
                        if len(data)!=st.st_size or len(data)>cap:
                            warnings.append('Compiler artifact changed or exceeded bound: '+rel);continue
                    artifacts[rel]={'sha':store.put(data),'bytes':len(data)};total+=len(data)
                except OSError:warnings.append('Could not capture compiler artifact: '+rel)
    record={'excluded_roots':excluded,'artifacts':artifacts,'bytes':total,'warnings':warnings[:64]}
    store.set_meta('generated_inputs',record)
    if excluded or warnings:store.event('workspace.generated',excluded_roots=excluded,artifacts=len(artifacts),bytes=total,warnings=warnings[:10])
