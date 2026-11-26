"""Opt-in smoke using a real installed Forge binary, no API or network RPC.
Forge may need to install the project compiler through its ordinary mechanism.
"""
from __future__ import annotations
import asyncio, json, tempfile
from pathlib import Path
from aarsa.config import Config, ProviderConfig, BudgetConfig
from aarsa.engine import new_session
from aarsa.workspace import Workspace
from aarsa.budget import Budget
from aarsa.tools import ToolRunner
from aarsa.cartridges import load_cartridge
from aarsa.experiments import campaign
from aarsa.toolchain import discover_tools

async def main():
    cfg=Config(cartridge='security', provider=ProviderConfig(kind='demo',model='foundry-smoke'),budget=BudgetConfig(seconds=180,calls=1))
    cfg.tools.execution='trusted';cfg.tools.allowed_commands=['forge'];cfg.tools.timeout=150
    found=discover_tools(cfg.tools,['forge'])[0]
    if not found['allowed']:
        print('SKIP: installed forge unavailable');return 77
    with tempfile.TemporaryDirectory(prefix='aarsa-v7-smoke-') as t:
        base=Path(t);root=base/'project';root.mkdir();(root/'src').mkdir();(root/'test').mkdir()
        (root/'foundry.toml').write_text('[profile.default]\nsrc="src"\ntest="test"\n')
        (root/'src'/'Counter.sol').write_text('pragma solidity >=0.8.0 <0.9.0; contract Counter { uint256 public value; function increment() external { value++; } }\n')
        (root/'test'/'Counter.t.sol').write_text('pragma solidity >=0.8.0 <0.9.0; import "../src/Counter.sol"; contract CounterTest { function testCounter() public { Counter c=new Counter(); c.increment(); require(c.value()==1); } }\n')
        s=new_session(base/'sessions','Harmless Foundry smoke',cfg,root)
        try:
            actual=Config.model_validate(s.info()['config']);ws=Workspace(s,actual.tools);checkout=s.path/'local-smoke';ws.checkout(checkout)
            runner=ToolRunner(s,ws,checkout,'smoke',Budget(s,cfg.budget),domain_tools=load_cartridge('security').tools)
            plan=await campaign(runner,{'op':'prepare','tool':'foundry','target':'test/Counter.t.sol','match':'testCounter','runs':73,'invariant_runs':37,'sequence_length':19,'workers':2,'seed':10,'timeout':150})
            row=await campaign(runner,{'op':'run_plan','id':plan['id']})
            assert row['effective_configuration']['invariant_runs']==37 and row['environment']['FOUNDRY_INVARIANT_DEPTH']=='19'
            assert '--threads' in row['arguments']
            print(json.dumps(row,indent=2))
            if row.get('command'):
                rec=json.loads(s.get(s.evidence(row['command']).artifact));print(rec.get('stdout',''));print(rec.get('stderr',''))
            return 0 if row.get('status')=='tests_passed_observed' else 1
        finally:s.close()

if __name__=='__main__':raise SystemExit(asyncio.run(main()))
