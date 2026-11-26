"""Compiler-grounded, source-bound graph of syntactic effects and declarations.
No claim of sound dynamic call graph, alias analysis or path feasibility.
Build-info is repository data unless produced by an explicitly recorded command.
"""
from __future__ import annotations
from collections import defaultdict
import json,re,os,stat
from pathlib import Path
from .store import digest,dumps
from .research import _location,page,MAX_NODES,MAX_ROWS

# AST traversal preserves context for reads/writes instead of classifying every
# reference as a call. Unknown external/assembly effects remain explicit.
def analyze_unit(data,manifest,store,origin):
    inputs=data.get('input',{}).get('sources',{});outputs=data.get('output',{}).get('sources',{})
    nodes={};edges=[];warnings=[];count=0;unit=digest(dumps(data).encode());prefix=unit[:24]+':'
    matched=[];storage=[];cfg_nodes=[];cfg_edges=[];cfg_unknown=[];semantic_events=[];dataflow_contexts=[]
    def edge(owner,target,kind,loc):
        if owner is not None and len(edges)<MAX_ROWS:edges.append({'source':prefix+str(owner),'target':prefix+str(target) if type(target)==int and target>=0 else None,'kind':kind,**loc})
    for path,record in sorted(outputs.items()):
        if path not in manifest or not isinstance(record,dict):continue
        text=inputs.get(path,{}).get('content');ast=record.get('ast')
        if not isinstance(text,str) or digest(text.encode())!=manifest[path]['sha'] or not isinstance(ast,dict):continue
        raw=store.get(manifest[path]['sha']);breaks=[m.start() for m in re.finditer(b'\n',raw)];matched.append(path)
        if type(record.get('id'))!=int:warnings.append('Missing compiler source ID: '+path)
        dataflow_contexts.append((ast, lambda n, p=path, r=raw, s=manifest[path]['sha'], b=breaks, sid=record.get('id'):
                                  _location(n,p,r,s,b,sid)))
        stack=[(ast,None,'read')]
        seen=set()
        while stack:
            node,owner,mode=stack.pop()
            if not isinstance(node,dict):continue
            typ=node.get('nodeType');ident=node.get('id');count+=1
            if count>MAX_NODES:raise ValueError('compiler graph node bound exceeded')
            loc=_location(node,path,raw,manifest[path]['sha'],breaks,record.get('id'))
            if loc and type(ident)==int and typ:
                if ident in seen:raise ValueError('duplicate AST node ID')
                seen.add(ident)
                if typ in ('ContractDefinition','FunctionDefinition','ModifierDefinition') or typ=='VariableDeclaration' and node.get('stateVariable'):
                    key=prefix+str(ident)
                    if key in nodes:raise ValueError('duplicate declaration in compilation unit')
                    nodes[key]={'id':key,'name':node.get('name') or node.get('kind') or typ,'kind':typ,'owner':prefix+str(owner) if owner is not None else None,'visibility':node.get('visibility'),'type':node.get('typeDescriptions',{}).get('typeString'),**loc}
                    if typ in ('FunctionDefinition','ModifierDefinition'):
                        modifiers=[]
                        for invocation in node.get('modifiers',[])[:64]:
                            name=invocation.get('modifierName',{}) if isinstance(invocation,dict) else {}
                            if isinstance(name,dict):
                                modifiers.append({'name':name.get('name') or name.get('memberName'),'declaration':name.get('referencedDeclaration')})
                        nodes[key]['modifiers']=modifiers
                    if typ in ('ContractDefinition','FunctionDefinition','ModifierDefinition'):owner=ident
                    if typ in ('FunctionDefinition','ModifierDefinition') and isinstance(node.get('body'),dict):
                        from .program_analysis import structural_cfg
                        try:
                            ns,es,unknown=structural_cfg(node['body'],key,prefix,lambda n:_location(n,path,raw,manifest[path]['sha'],breaks,record.get('id')))
                            if len(cfg_nodes)+len(ns)>MAX_ROWS or len(cfg_edges)+len(es)>MAX_ROWS:warnings.append('CFG row cap reached')
                            else:cfg_nodes.extend(ns);cfg_edges.extend(es);cfg_unknown.extend({'function':key,'kind':x} for x in unknown)
                        except (ValueError,RecursionError):warnings.append('CFG unavailable for '+key)
                    if typ=='ContractDefinition':
                        for base in node.get('linearizedBaseContracts',[]):
                            if base!=ident:edge(owner,base,'inherits',loc)
                target=node.get('referencedDeclaration')
                if typ in ('Identifier','MemberAccess','IdentifierPath') and type(target)==int:edge(owner,target,mode,loc)
                if typ=='FunctionCall':
                    expr=node.get('expression',{});target=expr.get('referencedDeclaration') if isinstance(expr,dict) else None
                    if node.get('kind')=='functionCall':edge(owner,target,'call_reference' if type(target)==int and target>=0 else 'unknown_call',loc)
                    if isinstance(expr,dict) and expr.get('nodeType')=='MemberAccess':edge(owner,target,'possible_external_or_library_call',loc)
                    operation=''
                    value_option=False
                    base_expr=expr
                    if isinstance(expr,dict) and expr.get('nodeType')=='FunctionCallOptions':
                        value_option='value' in expr.get('names',[]);base_expr=expr.get('expression',{})
                    if isinstance(base_expr,dict):
                        operation=base_expr.get('memberName') or base_expr.get('name') or ''
                    event_kind=None
                    if operation=='delegatecall':event_kind='delegatecall'
                    elif operation=='staticcall':event_kind='staticcall'
                    elif operation in ('call','send','transfer'):event_kind='value_transfer' if value_option or operation in ('send','transfer') else 'low_level_call'
                    elif operation in ('transferFrom','approve','safeTransfer','safeTransferFrom','mint','burn'):event_kind='token_interaction'
                    elif operation in ('selfdestruct','suicide'):event_kind='selfdestruct'
                    elif node.get('kind')=='typeConversion':event_kind=None
                    elif isinstance(base_expr,dict) and base_expr.get('nodeType')=='NewExpression':event_kind='contract_creation'
                    elif isinstance(base_expr,dict) and base_expr.get('nodeType')=='MemberAccess':event_kind='external_call'
                    if event_kind and owner is not None and loc:
                        semantic_events.append({'kind':event_kind,'function':prefix+str(owner),'operation':operation or event_kind,'value_option':value_option,**loc})
                if typ=='MemberAccess':
                    base=node.get('expression',{});member=node.get('memberName')
                    if isinstance(base,dict) and base.get('nodeType')=='Identifier' and base.get('name') in ('msg','tx') and member:
                        semantic_events.append({'kind':'authority_context','function':prefix+str(owner) if owner is not None else None,'operation':base['name']+'.'+member,**loc})
                if typ=='ModifierInvocation':edge(owner,node.get('modifierName',{}).get('referencedDeclaration'),'modifier',loc)
                if typ in ('IfStatement','ForStatement','WhileStatement','DoWhileStatement','Conditional','TryStatement'):edge(owner,None,'control_branch',loc)
                if typ=='InlineAssembly':edge(owner,None,'unknown_assembly_effect',loc)
            for k,v in node.items():
                child_mode=mode
                if typ=='Assignment' and k=='leftHandSide':child_mode='write' if node.get('operator')=='=' else 'read_write'
                elif typ=='UnaryOperation' and k=='subExpression' and node.get('operator') in ('++','--','delete'):child_mode='read_write' if node.get('operator')!='delete' else 'write'
                elif typ=='IndexAccess' and k=='indexExpression':child_mode='read'
                elif typ in ('IfStatement','ForStatement','WhileStatement','DoWhileStatement','Conditional') and k=='condition':child_mode='guard_read'
                elif typ=='FunctionCall' and k=='arguments' and node.get('expression',{}).get('name') in ('require','assert'):child_mode='guard_read' 
                if isinstance(v,dict) and 'nodeType' in v:stack.append((v,owner,child_mode))
                elif isinstance(v,list):stack.extend((x,owner,child_mode) for x in reversed(v) if isinstance(x,dict) and 'nodeType' in x)
        for name,contract in data.get('output',{}).get('contracts',{}).get(path,{}).items():
            for row in contract.get('storageLayout',{}).get('storage',[])[:MAX_ROWS]:
                storage.append({'path':path,'contract':name,'slot':row.get('slot'),'offset':row.get('offset'),'label':row.get('label'),'type':row.get('type'),'ast_id':row.get('astId')})
    filtered=[]
    for e in edges:
        if e['source'] not in nodes:continue
        target=nodes.get(e['target'])
        if e['kind'] in ('read','write','read_write','guard_read'):
            if not target or target['kind']!='VariableDeclaration':continue
        elif e['target'] and not target:e['kind']='unresolved_'+e['kind']
        filtered.append(e)
    from .interprocedural_dataflow import analyze as analyze_dataflow
    dataflow=analyze_dataflow(dataflow_contexts,prefix,limit=MAX_ROWS) if dataflow_contexts else {
        'nodes':[],'edges':[],'calls':[],'facts':[],'paths':[],'summaries':[],'unknowns':[],
        'complete':True,'stats':{},'limitations':[]}
    if not dataflow['complete']:warnings.append('interprocedural data-flow convergence or materialization bound reached')
    from .deep_security import analyze as analyze_deep
    deep=analyze_deep(dataflow_contexts,data,prefix,limit=MAX_ROWS) if dataflow_contexts else {}
    return {'origin':origin,'unit':unit,'matched_sources':matched,'nodes':list(nodes.values()),'edges':filtered,'storage':storage,'warnings':warnings,'visited_nodes':count,'cfg_nodes':cfg_nodes,'cfg_edges':cfg_edges,'cfg_unknown':cfg_unknown,'semantic_events':semantic_events,'dataflow':dataflow,'deep':deep}

def build(runner,generated=False):
    store=runner.store;manifest=runner.workspace.baseline();baseline=digest(dumps(manifest).encode());units=[];warnings=[]
    inputs=dict(manifest);inputs.update(store.meta('generated_inputs',{}).get('artifacts',{}))
    if generated:
        # Only parse explicit build-info roots in the current trajectory. Do not
        # update global baseline or leak generated artifacts to blind workers.
        total=0
        for dirname in ('out/build-info','artifacts/build-info'):
            p=runner.root/dirname
            if p.is_symlink() or any(x.is_symlink() for x in (p.parent,)) or not p.is_dir():continue
            for f in sorted(p.glob('*.json'))[:64]:
                if f.is_symlink() or not f.is_file():continue
                cap=min(runner.cfg.max_build_info_bytes,runner.cfg.max_build_info_total-total)
                try:
                    fd=os.open(f,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
                    with os.fdopen(fd,'rb') as stream:
                        st=os.fstat(stream.fileno())
                        if not stat.S_ISREG(st.st_mode) or st.st_size>cap:continue
                        raw=stream.read(cap+1)
                        if len(raw)!=st.st_size or len(raw)>cap:continue
                except OSError:continue
                total+=len(raw);inputs['current/'+f.relative_to(runner.root).as_posix()]={'sha':store.put(raw)}
    try:rsa_cfg=store.info().get('config',{}).get('rsa',{})
    except (AttributeError,KeyError,TypeError,ValueError):rsa_cfg={}
    build_inputs=[(p,v['sha']) for p,v in sorted(inputs.items()) if 'build-info' in p and p.endswith('.json')]
    revision=digest(dumps(['v12',baseline,build_inputs,rsa_cfg]).encode())
    key='v12/graph/'+revision
    cached=store.meta(key)
    if cached:return json.loads(store.get(cached))
    for path,entry in [(p,e) for p,e in sorted(inputs.items()) if 'build-info' in p and p.endswith('.json')][:64]:
        try:
            unit=analyze_unit(json.loads(store.get(entry['sha'])),manifest,store,path)
            if unit['matched_sources']:units.append(unit)
        except (ValueError,TypeError,KeyError,AttributeError,RecursionError) as exc:warnings.append(f'{path}: {type(exc).__name__}')
    nodes=[];edges=[];storage=[];cfg_nodes=[];cfg_edges=[];cfg_unknown=[];semantic_events=[];matched=set();seen=set()
    dataflow_nodes=[];dataflow_edges=[];dataflow_calls=[];dataflow_facts=[];dataflow_paths=[];dataflow_summaries=[];dataflow_unknowns=[];dataflow_stats=[];dataflow_complete=True;dataflow_limitations=[]
    deep_tables=defaultdict(list);deep_limitations=[]
    for u in units:
        if u['unit'] in seen:continue
        seen.add(u['unit']);warnings.extend(u['warnings']);nodes+=u['nodes'];edges+=u['edges'];storage+=u['storage'];cfg_nodes+=u['cfg_nodes'];cfg_edges+=u['cfg_edges'];cfg_unknown+=u['cfg_unknown'];semantic_events+=u.get('semantic_events',[]);matched.update(u['matched_sources'])
        flow=u.get('dataflow',{});dataflow_nodes+=flow.get('nodes',[]);dataflow_edges+=flow.get('edges',[]);dataflow_calls+=flow.get('calls',[]);dataflow_facts+=flow.get('facts',[]);dataflow_paths+=flow.get('paths',[]);dataflow_summaries+=flow.get('summaries',[]);dataflow_unknowns+=flow.get('unknowns',[]);dataflow_stats.append(flow.get('stats',{}));dataflow_complete=dataflow_complete and bool(flow.get('complete',True));dataflow_limitations+=flow.get('limitations',[])
        deep=u.get('deep',{});deep_limitations+=deep.get('limitations',[])
        for name,rows in deep.items():
            if name!='limitations' and isinstance(rows,list):deep_tables[name]+=rows
        if len(nodes)>MAX_ROWS or len(edges)>MAX_ROWS:warnings.append('graph cap reached');break
    from .program_analysis import enrich,cfg_quality
    summaries,dependencies,complete=enrich(nodes[:MAX_ROWS],edges[:MAX_ROWS])
    if not complete:warnings.append('interprocedural summary convergence bound reached')
    from .security_semantics import derive
    surfaces,semantic_targets=derive(nodes[:MAX_ROWS],edges[:MAX_ROWS],semantic_events[:MAX_ROWS])
    from .cfg_advanced import analyze as analyze_cfg
    cfg_deep=analyze_cfg(cfg_nodes[:MAX_ROWS],cfg_edges[:MAX_ROWS],MAX_ROWS)
    graph={'cfg_quality':cfg_quality(cfg_nodes[:MAX_ROWS],cfg_edges[:MAX_ROWS]),'cfg_analysis':cfg_deep['summaries'],'cfg_dominators':cfg_deep['dominators'],'cfg_control_dependencies':cfg_deep['control_dependencies'],'cfg_loops':cfg_deep['loops'],'summaries':summaries,'dependencies':dependencies,'cfg_nodes':cfg_nodes[:MAX_ROWS],'cfg_edges':cfg_edges[:MAX_ROWS],'cfg_unknown':cfg_unknown[:MAX_ROWS],'semantic_events':semantic_events[:MAX_ROWS],'security_surfaces':surfaces,'semantic_targets':semantic_targets,'dataflow_nodes':dataflow_nodes[:MAX_ROWS],'dataflow_edges':dataflow_edges[:MAX_ROWS],'dataflow_calls':dataflow_calls[:MAX_ROWS],'dataflow_facts':dataflow_facts[:MAX_ROWS],'dataflow_paths':dataflow_paths[:MAX_ROWS],'dataflow_summaries':dataflow_summaries[:MAX_ROWS],'dataflow_unknowns':dataflow_unknowns[:MAX_ROWS],'dataflow_complete':dataflow_complete,'dataflow_stats':dataflow_stats,'baseline':baseline,'nodes':nodes[:MAX_ROWS],'edges':edges[:MAX_ROWS],'storage':storage[:MAX_ROWS],'matched_sources':sorted(matched),'unmatched_sources':sorted(p for p in manifest if p.endswith('.sol') and p not in matched),'warnings':warnings,'limitations':['Source-matched compiler artifacts are not authenticated compiler output.','All advanced views are bounded compiler-grounded may-analyses; path feasibility and exploitability require execution.','The interprocedural engine uses bounded call contexts and field paths without symbolic execution.','Unknown edges are retained. Security surfaces, obligations and exploit plans are investigation targets, never vulnerability findings.']+list(dict.fromkeys(dataflow_limitations+deep_limitations+cfg_deep['limitations']))}
    for name,rows in deep_tables.items():graph[name]=rows[:MAX_ROWS]
    from .exploit_synthesis import synthesize
    # Session configuration is immutable and therefore safe to include in the
    # cached graph product even when a read-only frontend builds via an adapter.
    graph['revision']=revision
    graph['graph_revision']=revision
    graph['dataflow_converged_within_bounds']=dataflow_complete if matched else None
    graph['dataflow_language_coverage']='partial' if matched else 'unavailable'
    if not matched:graph['dataflow_complete']=False
    graph['build_input_count']=len(build_inputs)
    graph['exploit_synthesis']=synthesize(graph,width=rsa_cfg.get('population',12),parents=rsa_cfg.get('parents',2),rounds=rsa_cfg.get('generations',2),seed=rsa_cfg.get('seed',1729))
    graph['exploit_candidates']=graph['exploit_synthesis']['population']
    graph['reserved_candidates']=graph['exploit_synthesis']['reserve']
    graph['scaling_lanes']=graph['exploit_synthesis']['lanes']
    if not getattr(store,'readonly',False):store.set_meta(key,store.put(dumps(graph).encode()))
    return graph

def resolve_graph(runner,args):
    # Reconstruct only from the baseline and this checkout. A revision ID is
    # an assertion of identity, never a capability to read another worker.
    current=args.get('current',False)
    if type(current) is not bool:raise ValueError('current must be boolean')
    graph=build(runner,current)
    expected=args.get('graph_revision')
    if expected is not None and expected!=graph['revision']:
        raise ValueError('graph revision mismatch; refresh protocol_graph with the same current setting')
    return graph

async def query(runner,args):
    graph=resolve_graph(runner,args);op=args.get('op','overview');q=args.get('query','')
    if not isinstance(q,str):raise ValueError('query must be text')
    tables=('nodes','edges','storage','summaries','dependencies','cfg_nodes','cfg_edges','cfg_unknown','cfg_quality','cfg_analysis','cfg_dominators','cfg_control_dependencies','cfg_loops','semantic_events','security_surfaces','semantic_targets','dataflow_nodes','dataflow_edges','dataflow_calls','dataflow_facts','dataflow_paths','dataflow_summaries','dataflow_unknowns','storage_paths','storage_aliases','dispatch_targets','assembly_effects','numeric_operations','rounding_operations','boundary_recipes','semantic_obligations','state_transitions','transition_edges','storage_layouts','storage_collisions','proxy_surfaces','bytecode_semantics','deep_entrypoints','exploit_candidates','reserved_candidates','scaling_lanes')
    if op=='overview':return {k:v for k,v in graph.items() if k not in tables and k!='exploit_synthesis'}|{k:len(graph.get(k,[])) for k in tables}|{'exploit_synthesis':{'method':graph['exploit_synthesis']['method'],'initial_candidates':graph['exploit_synthesis']['initial_candidates'],'generated_children':len(graph['exploit_synthesis']['generated_children']),'stop_decision':graph['exploit_synthesis']['stop_decision'],'limitations':graph['exploit_synthesis']['limitations']}}
    if op not in (*tables,'effects'):raise ValueError('unknown graph view')
    rows=graph.get('edges' if op=='effects' else op,[])
    if op=='effects':rows=[r for r in rows if r['kind'] in ('read','write','read_write','guard_read','unknown_assembly_effect','unknown_call','possible_external_or_library_call')]
    if q:rows=[r for r in rows if q.casefold() in dumps(r).casefold()]
    return page(rows,args)|{'baseline':graph['baseline'],'graph_revision':graph['revision'],'limitations':graph['limitations']}
