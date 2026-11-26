"""Bounded compiler-AST interprocedural may-effects and structural CFG hints.

Every propagated fact is a *may* relation. Virtual dispatch, assembly,
external callbacks, storage aliasing and unresolved declarations are explicit
unknowns. No soundness or reachability guarantee is implied.
"""
from __future__ import annotations
from collections import defaultdict,deque
from .research import MAX_ROWS


def enrich(nodes,edges):
    declarations={n['id']:n for n in nodes}
    functions={k for k,n in declarations.items() if n['kind'] in ('FunctionDefinition','ModifierDefinition')}
    state={k for k,n in declarations.items() if n['kind']=='VariableDeclaration'}
    local={k:{'reads':set(),'writes':set(),'guards':set(),'calls':set(),'unknown':set()} for k in functions}
    for e in edges:
        owner=e['source'];target=e.get('target');kind=e['kind']
        if owner not in local:continue
        x=local[owner]
        if target in state:
            if kind in ('read','read_write','guard_read'):x['reads'].add(target)
            if kind=='guard_read':x['guards'].add(target)
            if kind in ('write','read_write'):x['writes'].add(target)
        if kind in ('call_reference','modifier') and target in functions:x['calls'].add(target)
        if kind.startswith(('unknown','unresolved','possible_external')):x['unknown'].add(kind)
        elif kind in ('call_reference','modifier') and target not in functions:x['unknown'].add('nonfunction_or_unresolved_reference')
    # A reverse worklist computes a fixed point for direct known call edges.
    # Bounds protect large codebases; incomplete summaries are visibly marked.
    summary={k:{a:set(v) for a,v in x.items()} for k,x in local.items()};reverse=defaultdict(set)
    for k,x in local.items():
        for target in x['calls']:reverse[target].add(k)
    queue=deque(sorted(functions));queued=set(queue);steps=0;limit=max(10000,30*len(functions));complete=True
    while queue:
        if steps>=limit:complete=False;break
        child=queue.popleft();queued.discard(child);steps+=1
        for parent in sorted(reverse[child]):
            changed=False
            for field in ('reads','writes','guards','unknown'):
                dst=summary[parent][field];src=summary[child][field]
                if not src<=dst:
                    missing=src-dst
                    if len(dst|src)>4096:complete=False
                    added=set(sorted(missing)[:max(0,4096-len(dst))])
                    if added:dst.update(added);changed=True
            if changed and parent not in queued:queue.append(parent);queued.add(parent)
    rows=[];writers=defaultdict(set);readers=defaultdict(set);guards=defaultdict(set)
    for key in sorted(functions):
        direct=local[key];x=summary[key]
        rows.append({'function':key,'name':declarations[key]['name'],'visibility':declarations[key].get('visibility'),'direct_reads':sorted(direct['reads']),'direct_writes':sorted(direct['writes']),'direct_calls':sorted(direct['calls']),'may_reads':sorted(x['reads']),'may_writes':sorted(x['writes']),'may_guard_reads':sorted(x['guards']),'unknown_effects':sorted(x['unknown']),'fixed_point_complete':complete})
        for s in x['writes']&state:writers[s].add(key)
        for s in x['reads']&state:readers[s].add(key)
        for s in x['guards']&state:guards[s].add(key)
    # State-centric dependency records avoid a quadratic materialization of
    # every possible writer/reader pair. They are candidates, not paths.
    dependencies=[{'state':s,'name':declarations[s]['name'],'writers':sorted(writers[s]),'readers':sorted(readers[s]),'guard_readers':sorted(guards[s]),'kind':'possible_state_dependency'} for s in sorted(state) if writers[s] or readers[s]]
    return rows[:MAX_ROWS],dependencies[:MAX_ROWS],complete


def structural_cfg(body,owner,prefix,locate,limit=20000):
    """Statement-level control skeleton. Explicit unsupported constructs.
    Edges are syntactic possible transitions, not feasible execution paths.
    """
    nodes=[];edges=[];known=set();unsupported=[]
    entry=owner+':entry';exit_=owner+':exit'
    def add(ident,kind,loc=None):
        if ident not in known:
            if len(nodes)>=limit:raise ValueError('CFG bound exceeded')
            known.add(ident);nodes.append({'id':ident,'function':owner,'kind':kind,**(loc or {})})
        return ident
    def link(a,b,kind='next'):
        if len(edges)>=limit*3:raise ValueError('CFG edge bound exceeded')
        edges.append({'source':a,'target':b,'function':owner,'kind':kind})
    add(entry,'entry');add(exit_,'exit')
    def visit(stmt,next_,break_,continue_,depth=0):
        if not isinstance(stmt,dict):return next_
        if depth>128:raise ValueError('CFG nesting bound exceeded')
        typ=stmt.get('nodeType','unknown');num=stmt.get('id');ident=prefix+str(num)+':cfg'
        if typ in ('Block','UncheckedBlock'):
            cur=next_
            for s in reversed(stmt.get('statements',[])):cur=visit(s,cur,break_,continue_,depth+1)
            return cur
        if type(num) is not int:unsupported.append(typ);return next_
        add(ident,typ,locate(stmt))
        if typ=='IfStatement':
            yes=visit(stmt.get('trueBody'),next_,break_,continue_,depth+1);no=visit(stmt.get('falseBody'),next_,break_,continue_,depth+1)
            link(ident,yes,'true');link(ident,no,'false')
        elif typ in ('WhileStatement','DoWhileStatement','ForStatement'):
            update=visit(stmt.get('loopExpression'),ident,break_,continue_,depth+1) if typ=='ForStatement' else ident
            loop=visit(stmt.get('body'),update,next_,update,depth+1);link(ident,loop,'loop_true');link(ident,next_,'loop_false')
            if typ=='DoWhileStatement':return loop
            if typ=='ForStatement':return visit(stmt.get('initializationExpression'),ident,break_,continue_,depth+1)
        elif typ in ('Return','RevertStatement','Throw'):link(ident,exit_,'terminate')
        elif typ=='Break':link(ident,break_ or exit_,'break')
        elif typ=='Continue':link(ident,continue_ or exit_,'continue')
        elif typ=='TryStatement':
            unsupported.append(typ)
            for clause in stmt.get('clauses',[]):link(ident,visit(clause.get('block'),next_,break_,continue_,depth+1),'try_or_catch')
            link(ident,exit_,'possible_unhandled_error')
        else:
            if typ in ('InlineAssembly','PlaceholderStatement','unknown'):unsupported.append(typ)
            link(ident,next_)
            if typ=='ExpressionStatement':
                # Calls can revert; the skeleton doesn't infer their behavior.
                expr=stmt.get('expression') or {}
                if expr.get('nodeType')=='FunctionCall':link(ident,exit_,'possible_call_termination')
        return ident
    first=visit(body,exit_,None,None);link(entry,first)
    return nodes,edges,sorted(set(unsupported))


def cfg_quality(nodes,edges):
    """Validate the retained structural graph, without claiming path feasibility."""
    by_function=defaultdict(list); links=defaultdict(list)
    for n in nodes:by_function[n['function']].append(n)
    for e in edges:links[e['function']].append(e)
    result=[]
    for owner in sorted(set(by_function)|set(links)):
        ns=by_function[owner]; es=links[owner]; ids={n['id'] for n in ns};adj=defaultdict(set)
        dangling=0
        for e in es:
            if e['source'] not in ids or e['target'] not in ids:dangling+=1
            else:adj[e['source']].add(e['target'])
        entries=[n['id'] for n in ns if n['kind']=='entry']; exits=[n['id'] for n in ns if n['kind']=='exit']; seen=set(); queue=list(entries)
        while queue:
            x=queue.pop()
            if x in seen:continue
            seen.add(x);queue.extend(adj[x]-seen)
        result.append({'function':owner,'nodes':len(ns),'edges':len(es),'entry_count':len(entries),'exit_count':len(exits),'dangling_edges':dangling,'unlocated_statements':sum(n['kind'] not in ('entry','exit') and 'source_sha' not in n for n in ns),'structurally_reachable_nodes':len(seen),'structural_graph_intact':len(ids)==len(ns) and len(entries)==len(exits)==1 and dangling==0})
    return result
