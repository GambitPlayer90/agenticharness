"""Completed ToolRunner command observations, not total process CPU usage."""
from collections import Counter


def summarize(store):
    commands=Counter(); elapsed=0.; measured=0;total=0;timeouts=0;nonzero=0;truncated=0
    for e in store.all_evidence():
        if e.kind!='command':continue
        total+=1;m=e.meta
        commands[e.worker]+=1
        if isinstance(m.get('elapsed_seconds'),(int,float)):
            elapsed+=m['elapsed_seconds'];measured+=1
        timeouts+=bool(m.get('timed_out'));nonzero+=m.get('exit_code') not in (0,None);truncated+=bool(m.get('truncated'))
    return {'observations':total,'timed_observations':measured,'summed_wall_seconds':elapsed,'timeouts':timeouts,'nonzero_exits':nonzero,'truncated':truncated,'by_worker':dict(commands),'limitation':'Completed ToolRunner.run observations only; summed overlapping wall time is not CPU time, and other PTY or background jobs are not included.'}
