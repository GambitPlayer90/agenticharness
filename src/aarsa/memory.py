"""Non-destructive session-memory retrieval for conversational turns.

Complete messages are persisted with each task/session. Construct a compact
working set for the current question. Recent messages and pinned investigation
results take priority; older turns are exact excerpts, explicitly labeled.
"""
from __future__ import annotations
import json
import re


def _words(text):return set(re.findall(r'[a-zA-Z0-9_]{3,}',str(text).lower()))


def history_packet(history,message,system,limit,estimate,*,investigation=None):
    history=[x for x in history if isinstance(x,dict) and x.get('role') in ('user','assistant') and isinstance(x.get('content'),str)]
    packet={'message':message,'history':[]}
    if investigation:packet['last_investigation']=investigation
    def serialize():return json.dumps(packet,ensure_ascii=False,separators=(',',':'))
    # An oversized result may be very useful, but never silently remove the
    # question itself. Keep its exact excerpt and session reference.
    if estimate(system+'\n'+serialize())>limit and investigation:
        packet['last_investigation']={k:v for k,v in investigation.items() if k in ('session','stop_reason','selected','task')}
        packet['last_investigation']['answer_excerpt']=str(investigation.get('answer',''))[:1500]
    if estimate(system+'\n'+serialize())>limit:
        packet.pop('last_investigation',None)
    if estimate(system+'\n'+serialize())>limit:raise ValueError('The current message alone exceeds the model context budget. Shorten it or change the context limit.')
    # Whole conversational exchanges, newest first. Older relevant exchanges
    # can use spare space. Keep chronological order in the actual prompt.
    units=[]
    for i,m in enumerate(history):
        if m['role']=='user' or not units:units.append([(i,m)])
        else:units[-1].append((i,m))
    recent=units[-4:];older=units[:-4];terms=_words(message)
    older=sorted(older,key=lambda u:(len(terms&_words(' '.join(m['content'][:8000] for _,m in u))),u[0][0]),reverse=True)
    chosen=[]
    for unit in [*reversed(recent),*older[:12]]:
        exact=[(i,{'role':m['role'],'content':m['content']}) for i,m in unit]
        for cap in (None,1200,450):
            chunk=exact if cap is None else [(i,{'role':m['role'],'content':m['content'][:cap]+('\n[Earlier message excerpt; original retained in session history]' if len(m['content'])>cap else '')}) for i,m in unit]
            packet['history']=[m for _,m in sorted(chosen+chunk,key=lambda x:x[0])]
            if estimate(system+'\n'+serialize())<=limit:
                chosen.extend(chunk);break
        else:packet['history']=[m for _,m in sorted(chosen,key=lambda x:x[0])]
    return serialize()
