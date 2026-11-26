#!/usr/bin/env python3
"""Exercise real installed Solidity tools on a harmless temporary fixture.

This script is intentionally separate from unit tests. It performs no network
access and writes only to a temporary directory plus an optional JSON report.
"""
from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import tempfile
import time
from pathlib import Path


SOURCE='pragma solidity ^0.8.20; contract Counter { uint256 public n; function increment() external { n += 1; } }\n'


def run(argv,cwd,timeout=120):
    started=time.monotonic()
    try:
        p=subprocess.run(argv,cwd=cwd,text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,env={'PATH':__import__('os').environ.get('PATH','/usr/bin:/bin'),'HOME':str(cwd)})
        return {'argv':argv,'exit_code':p.returncode,'seconds':time.monotonic()-started,'stdout':p.stdout[-4000:],'stderr':p.stderr[-4000:],'passed':p.returncode==0}
    except subprocess.TimeoutExpired as exc:
        return {'argv':argv,'exit_code':None,'seconds':time.monotonic()-started,'stdout':(exc.stdout or '')[-4000:] if isinstance(exc.stdout,str) else '', 'stderr':(exc.stderr or '')[-4000:] if isinstance(exc.stderr,str) else '', 'passed':False,'timed_out':True}


def validate(required=()):
    found={name:shutil.which(name) for name in ('forge','solc','slither','wake','echidna','medusa','halmos')}
    rows=[]
    with tempfile.TemporaryDirectory(prefix='aarsa-v9-tools-') as name:
        root=Path(name);(root/'src').mkdir();(root/'src/Counter.sol').write_text(SOURCE);(root/'foundry.toml').write_text('[profile.default]\nsrc = "src"\nout = "out"\n')
        for tool,path in found.items():
            if path:rows.append({'tool':tool,'phase':'version',**run([path,'--version'],root,30)})
        if found['solc']:rows.append({'tool':'solc','phase':'compile',**run([found['solc'],'--bin','src/Counter.sol'],root)})
        if found['forge']:rows.append({'tool':'forge','phase':'build',**run([found['forge'],'build','--root',str(root)],root)})
        if found['slither']:rows.append({'tool':'slither','phase':'analysis',**run([found['slither'],'src/Counter.sol','--json','slither.json'],root)})
    missing=sorted(set(required)-{k for k,v in found.items() if v})
    failed=[r for r in rows if r['phase']!='version' and not r['passed']]
    return {'schema_version':1,'found':found,'required':list(required),'missing_required':missing,'checks':rows,
            'passed':not missing and not failed,'limitations':['Harmless compiler/analyzer smoke only; no vulnerability-detection effectiveness claim.','Tool versions and platform are environmental evidence and must be stored with thesis results.']}


def main():
    p=argparse.ArgumentParser();p.add_argument('--require',nargs='*',default=[]);p.add_argument('--output',type=Path);args=p.parse_args()
    result=validate(args.require);body=json.dumps(result,indent=2)
    if args.output:args.output.write_text(body+'\n')
    print(body);return 0 if result['passed'] else 1


if __name__=='__main__':raise SystemExit(main())

