"""Explicit user-initiated shell command. Runs in a disposable checkout."""
from __future__ import annotations
import asyncio,json,tempfile,shutil
from pathlib import Path
from .budget import Budget
from .tools import ToolRunner
from .workspace import Workspace
from .schema import Action,Result,Candidate

async def run_shell(store,cfg):
    info=store.info();budget=Budget(store,cfg.budget);workspace=Workspace(store,cfg.tools)
    temp=Path(tempfile.mkdtemp(prefix='shell-',dir=store.path));root=temp/'checkout'
    try:
        store.status('running');workspace.checkout(root)
        runner=ToolRunner(store,workspace,root,'user-shell',budget)
        record=await runner.action(Action(name='bash',args={'command':info['task']}))
        if 'error' in record:
            result=Result(session=info['id'],task=info['task'],stop_reason='shell_failed',answer=record['error'],usage=store.usage())
        else:
            data=json.loads(store.get(record['artifact']));changes=workspace.changes(root)
            candidate=Candidate(id='user-shell',generation=0,slot=0,parents=[],blind=False,status='complete',answer='User-requested command completed.',evidence=[record['id']],changes=changes);store.save_candidate(candidate)
            answer=f"Shell exited {data['exit_code']}"+(' (timeout)' if data['timed_out'] else '')+(' (output truncated)' if data['truncated'] else '')+'\n\n'+(data['stdout']+'\n'+data['stderr']).strip()
            if len(answer)>20000:answer=answer[:20000]+'\n[Output preview capped; full captured output in evidence '+record['id']+']'
            if changes:answer+='\n\nCommand changed the isolated checkout. Review /diff, then /apply only if desired.'
            result=Result(session=info['id'],task=info['task'],stop_reason='shell_complete',answer=answer,selected=candidate.id,candidates=[candidate.id],usage=store.usage())
        store.finish(result);return result
    except asyncio.CancelledError:store.status('interrupted');store.event('session.interrupted');raise
    finally:shutil.rmtree(temp,ignore_errors=True);budget.persist_time()
