"""Bounded, local source navigation over immutable snapshots.

RLM-inspired offloading, not an arbitrary Python interpreter. No execution,
network, model calls, or new authority. Build-info is repository data, not an
authenticated compiler run. Lexical indexes are navigation hints only.
"""
from __future__ import annotations
import bisect
import json
import re
from pathlib import PurePosixPath
from .store import digest, dumps

INDEX_VERSION=4
MAX_ROWS=100_000
MAX_NODES=250_000
MAX_BUILD_FILES=64
MASK=re.compile(r'//[^\n]*|/\*[\s\S]*?\*/|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'')
DECL=re.compile(r'\b(contract|interface|library|function|modifier|constructor|receive|fallback|event|error|struct|enum)\s*([A-Za-z_$][\w$]*)?\s*(?=[({;]|\bis\b)')
KINDS={'ContractDefinition','FunctionDefinition','ModifierDefinition','VariableDeclaration','EventDefinition','ErrorDefinition','StructDefinition','EnumDefinition'}

def _lexical(path,raw,sha):
    text=raw.decode('utf-8',errors='replace');clean=MASK.sub(lambda m: ''.join('\n' if c=='\n' else ' ' for c in m.group()),text);rows=[]
    breaks=[m.start() for m in re.finditer('\n',clean)]
    for m in DECL.finditer(clean):
        line=bisect.bisect_left(breaks,m.start())+1
        rows.append({'id':f'lex:{path}:{line}:{m.start()}','kind':m[1],'name':m[2] or m[1],'path':path,'line':line,'source_sha':sha,'origin':'lexical navigation hint'})
        if len(rows)>=MAX_ROWS:break
    return rows

def _location(node,path,raw,sha,breaks,source_id=None):
    src=node.get('src','')
    if not isinstance(src,str):return None
    try:start,length,actual_id=map(int,src.split(':'))
    except ValueError:return None
    if start<0 or length<0 or start+length>len(raw) or (type(source_id)==int and actual_id!=source_id):return None
    return dict(path=path,line=bisect.bisect_left(breaks,start)+1,end_line=bisect.bisect_left(breaks,start+max(0,length-1))+1,byte_offset=start,byte_length=length,source_sha=sha)

def _walk(node,owner=None):
    stack=[(node,owner)]
    while stack:
        item,ancestor=stack.pop()
        if isinstance(item,dict):
            if 'nodeType' in item:
                yield item,ancestor
                if item['nodeType'] in ('ContractDefinition','FunctionDefinition','ModifierDefinition'):ancestor=item.get('id',ancestor)
            stack.extend((x,ancestor) for x in reversed(list(item.values())) if isinstance(x,(dict,list)))
        elif isinstance(item,list):stack.extend((x,ancestor) for x in reversed(item) if isinstance(x,(dict,list)))

def _ast_unit(store,manifest,path,entry):
    data=json.loads(store.get(entry['sha']));inp=data.get('input',{}).get('sources',{});out=data.get('output',{}).get('sources',{})
    if not isinstance(inp,dict) or not isinstance(out,dict):return [],[],0
    rows=[];pending=[];ids={};count=0;seen=set();prefix='ast:'+entry['sha']+':'
    for name,record in sorted(out.items()):
        if name not in manifest or not name.endswith('.sol') or not isinstance(record,dict):continue
        if not isinstance(inp.get(name),dict):continue
        content=inp[name].get('content')
        if not isinstance(content,str) or digest(content.encode())!=manifest[name]['sha']:continue
        raw=store.get(manifest[name]['sha']); ast=record.get('ast')
        if not isinstance(ast,dict):continue
        breaks=[m.start() for m in re.finditer(b'\n',raw)]
        for node,owner in _walk(ast):
            count+=1
            if count>MAX_NODES:raise ValueError('AST node limit exceeded')
            ident=node.get('id');kind=node.get('nodeType');loc=_location(node,name,raw,manifest[name]['sha'],breaks,record.get('id'))
            if not isinstance(ident,int) or isinstance(ident,bool) or not loc:continue
            if ident in seen:raise ValueError('duplicate AST node ID in build unit')
            seen.add(ident)
            if kind in KINDS and (kind!='VariableDeclaration' or node.get('stateVariable') is True):
                row=dict(id=prefix+str(ident),kind=kind,name=str(node.get('name') or node.get('kind') or kind)[:200],owner=prefix+str(owner) if isinstance(owner,int) else None,origin='source-matched build-info (untrusted artifact)',build_info=path,**loc)
                if kind=='VariableDeclaration':row['state_variable']=True
                # Compiler metadata is navigation data, not a proof of runtime behavior.
                for key in ('visibility','stateMutability','contractKind','kind','mutability'):
                    if isinstance(node.get(key),str):row[key]=node[key][:80]
                if kind=='ContractDefinition' and isinstance(node.get('linearizedBaseContracts'),list):
                    row['base_declarations']=[prefix+str(x) for x in node['linearizedBaseContracts'][:128] if type(x)==int]
                ids[ident]=row;rows.append(row)
            target=node.get('referencedDeclaration')
            if isinstance(owner,int) and isinstance(target,int) and target>=0 and kind in ('Identifier','IdentifierPath','MemberAccess','UserDefinedTypeName'):
                pending.append((owner,target,kind,loc))
    links=[]
    for owner,target,kind,loc in pending:
        if owner in ids and target in ids and len(links)<MAX_ROWS:
            links.append(dict(source=ids[owner]['id'],target=ids[target]['id'],reference_kind=kind,**loc))
    return rows[:MAX_ROWS],links,count

def build_index(store,manifest):
    baseline=digest(dumps(manifest).encode());key=f'research_index/{INDEX_VERSION}/{baseline}'
    memory=getattr(store,'_research_index_cache',{})
    if key in memory:return memory[key]
    cached=store.meta(key)
    if isinstance(cached,str):
        index=json.loads(store.get(cached));store._research_index_cache={key:index};return index
    files=[];lex=[];symbols=[];links=[];warnings=[];ast_paths=set();used=0;nodes=0
    for path,entry in sorted(manifest.items()):
        if not path.endswith('.sol'):continue
        raw=store.get(entry['sha']);files.append({'path':path,'sha':entry['sha'],'bytes':len(raw),'lines':raw.count(b'\n')+int(bool(raw) and not raw.endswith(b'\n'))})
        if len(lex)<MAX_ROWS:lex.extend(_lexical(path,raw,entry['sha'])[:MAX_ROWS-len(lex)])
    build_inputs=dict(manifest)
    build_inputs.update(store.meta('generated_inputs',{}).get('artifacts',{}))
    warnings.extend(store.meta('generated_inputs',{}).get('warnings',[]))
    for path,entry in sorted(build_inputs.items()):
        if not path.endswith('.json') or 'build-info' not in PurePosixPath(path).parts:continue
        if used>=MAX_BUILD_FILES or nodes>=MAX_NODES or len(symbols)>=MAX_ROWS:
            warnings.append('Build-info index bound reached; remaining artifacts not indexed.');break
        used+=1
        try:
            rows,edges,n=_ast_unit(store,manifest,path,entry);nodes+=n
            ast_paths.update(r['path'] for r in rows);symbols.extend(rows[:MAX_ROWS-len(symbols)]);links.extend(edges[:MAX_ROWS-len(links)])
        except (ValueError,KeyError,TypeError,AttributeError,RecursionError,UnicodeError):warnings.append(f'Ignored incompatible or malformed build-info: {path}')
    symbols.extend(x for x in lex if x['path'] not in ast_paths and len(symbols)<MAX_ROWS)
    index={'version':INDEX_VERSION,'baseline':baseline,'files':files,'symbols':symbols,'references':links,'warnings':warnings[:64], 'limitations':['Index covers pinned Solidity sources only.','Source-matched build-info is untrusted repository data, not authenticated compilation.','Reference edges are syntactic AST references, not a sound call graph; dynamic dispatch, assembly and runtime state require separate analysis.','Lexical declarations are navigation hints; no proof of semantic completeness.','Source IDs are checked when present; legacy artifacts without IDs have weaker attribution.']}
    store._research_index_cache={key:index}
    store.set_meta(key,store.put(dumps(index).encode()));store.event('research.indexed',files=len(files),symbols=len(symbols),references=len(links),baseline=baseline)
    return index

def page(rows,args):
    offset=int(args.get('offset',0));limit=int(args.get('limit',8))
    if offset<0 or not 1<=limit<=100:raise ValueError('offset must be nonnegative and limit between 1 and 100')
    data=rows[offset:offset+limit]
    while len(data)>1 and len(dumps(data).encode())>12000:data=data[:len(data)//2]
    return {'rows':data,'total':len(rows),'offset':offset,'next_offset':offset+len(data) if offset+len(data)<len(rows) else None}

async def query(runner,args):
    op=args.get('op','overview');manifest=runner.workspace.baseline();q=args.get('query','')
    if not isinstance(q,str) or len(q)>512:raise ValueError('query must be a string of at most 512 characters')
    path=args.get('path','')
    if not isinstance(path,str) or len(path)>1024:raise ValueError('invalid path filter')
    if op in ('records','property_progress','historical_records','record_schema'):
        from .property_lab import summarize,KINDS,OPERATORS
        baseline=digest(dumps(manifest).encode())
        response={'op':op,'baseline':baseline}
        if op=='record_schema':return response|{'kinds':{k:list(v) for k,v in KINDS.items()},'operators':list(OPERATORS),'note':'Property relation: operator,left,right (omit right for monotonicity); trace fields contain exact numbers or decimal strings. Record evidence requires pinned source IDs; use related for records and commands for experiment_observation. Model interpretations are not proof.'}
        if op=='historical_records':
            if not runner.project_history:raise PermissionError('Historical research records are unavailable to this trajectory.')
            records=runner.store.meta('project_memory',{}).get('research_records',[])
            return response|page([r for r in records if not q or q.casefold() in dumps(r).casefold()],args)|{'note':'Historical summaries only. Re-read current source and re-establish evidence.'}
        summary=summarize(runner.store,runner.allowed,manifest);records=summary.pop('rows')
        kind=args.get('kind','')
        if not isinstance(kind,str) or len(kind)>64:raise ValueError('invalid record kind filter')
        records=[r for r in records if (not kind or r['kind']==kind) and (not q or q.casefold() in dumps(r).casefold()) and (not path or any(x['path']==path or x['path'].startswith(path.rstrip('/')+'/') for x in r.get('source_spans',[])))]
        return response|summary|page(records,args)
    if op=='reference_diff':
        from difflib import unified_diff
        from .property_lab import _authorized,_source
        a,b=args.get('left'),args.get('right');out=[]
        for ident in (a,b):
            e=_authorized(runner,ident);span=_source(runner.store,manifest,ident)
            if span is None:raise ValueError('reference diff requires two exact pinned source reads')
            raw=runner.store.get(e.artifact)
            if len(raw)>16000:raise ValueError('reference diff span too large; use narrower source reads')
            out.append((span,raw.decode().splitlines()))
        left,right=out
        diff=list(unified_diff(left[1],right[1],fromfile=left[0]['path'],tofile=right[0]['path'],lineterm=''))
        return {'op':op,'baseline':digest(dumps(manifest).encode()),'left':left[0],'right':right[0],**page([{'text':line[:1000]} for line in diff],args),'note':'Textual difference between supplied local source excerpts, not a semantic equivalence or vulnerability result.'}
    if op=='assumption_hints':
        # Only comment text, no claim that a qualifier is incorrect. Source
        # reads are necessary before any record can rely on the hint.
        marker=re.compile(r'\b(?:assum(?:e|es|ed|ption)|expected|trusted|always|never|minimal|negligible|invariant|by design|should)\b',re.I)
        hints=[];scope=runner.store.meta('audit_scope');paths=set(scope['paths']) if scope is not None else set(manifest)
        for name in sorted(paths):
            if not name.endswith('.sol') or name not in manifest or path and not (name==path or name.startswith(path.rstrip('/')+'/')):continue
            text=runner.store.get(manifest[name]['sha']).decode('utf-8',errors='replace')
            lines=[m.start() for m in re.finditer('\n',text)]
            for m in MASK.finditer(text):
                comment=m.group()
                if not comment.startswith(('//','/*')):continue
                match=marker.search(comment)
                if not match or q and q.casefold() not in comment.casefold():continue
                start=m.start()+match.start();hints.append({'path':name,'line':bisect.bisect_left(lines,start)+1,'qualifier':match.group(),'excerpt':comment[max(0,match.start()-80):match.end()+120],'sha':manifest[name]['sha']})
                if len(hints)>=2000:break
            if len(hints)>=2000:break
        return {'op':op,'baseline':digest(dumps(manifest).encode()),**page(hints,args),'bounded':len(hints)>=2000,'note':'Lexical comment navigation hints only. A qualifier is not a defect, and absence of hints is not assurance.'}
    index=build_index(runner.store,manifest)
    response={'op':op,'baseline':index['baseline'],'limitations':index['limitations'],'state':'immutable baseline; re-read current checkout after edits'}
    if op=='overview':return response|{'files':len(index['files']),'symbols':len(index['symbols']),'references':len(index['references']),'warnings':index['warnings'],'ast_symbols':sum(x['origin'].startswith('source-matched') for x in index['symbols'])}
    if op=='scope':
        scope=runner.store.meta('audit_scope')
        names=scope['paths'] if scope is not None else [r['path'] for r in index['files']]
        sizes={r['path']:r['bytes'] for r in index['files']}
        rows=[{'path':n,'sha':manifest[n]['sha'],'bytes':sizes.get(n)} for n in names if n in manifest and (not path or n==path or n.startswith(path.rstrip('/')+'/')) and (not q or q.casefold() in n.casefold())]
        return response|page(rows,args)|{'selectors':(scope or {}).get('selectors',[]),'excluded_source_files':(scope or {}).get('excluded_count',0),'note':'Pinned reporting scope, not semantic coverage or authority to interact with deployments.'}
    if op in ('components','entrypoints','state','neighborhood'):
        # Derived navigation views, never inferred control/dataflow semantics.
        symbols=index['symbols'];ident=args.get('symbol','')
        if not isinstance(ident,str) or len(ident)>2048:raise ValueError('invalid symbol')
        if op=='components':rows=[x for x in symbols if x['kind'] in ('ContractDefinition','contract','interface','library')]
        elif op=='state':rows=[x for x in symbols if x.get('state_variable') is True]
        elif op=='entrypoints':
            rows=[]
            for x in symbols:
                if x['kind']=='FunctionDefinition' and x.get('visibility') in ('public','external'):rows.append(x|{'entrypoint_hint':'AST visibility; not runtime reachability'})
                elif x['kind'] in ('function','constructor','receive','fallback') or x['kind']=='FunctionDefinition' and 'visibility' not in x:rows.append(x|{'entrypoint_hint':'visibility unknown; inspect exact source'})
        else:
            if not ident or not any(x['id']==ident for x in symbols):raise ValueError('neighborhood requires a known symbol ID')
            by_id={x['id']:x for x in symbols};rows=[]
            for x in symbols:
                if x.get('owner')==ident or x['id']==by_id[ident].get('owner'):
                    rows.append({'relation':'declaration ownership','source':x['id'] if x.get('owner')==ident else ident,'target':ident if x.get('owner')==ident else x['id'],'path':x['path'],'line':x['line'],'name':x['name']})
            for edge in index['references']:
                if ident in (edge['source'],edge['target']):
                    other=edge['target'] if edge['source']==ident else edge['source']
                    rows.append(edge|{'relation':'syntactic declaration reference','other_name':by_id.get(other,{}).get('name','')})
        if op!='neighborhood' and ident:rows=[r for r in rows if ident in (r.get('id'),r.get('owner'))]
        rows=[r for r in rows if (not path or r.get('path','')==path or r.get('path','').startswith(path.rstrip('/')+'/')) and (not q or q.casefold() in dumps(r).casefold())]
        return response|page(rows,args)|{'note':'Navigation only. Missing edges do not imply absence of calls, accesses or behavior. Re-read exact source.'}
    if op in ('files','symbols','references'):
        rows=index[op];ident=args.get('symbol','')
        if not isinstance(ident,str) or len(ident)>2048:raise ValueError('invalid symbol')
        rows=[r for r in rows if (not path or r.get('path','')==path or r.get('path','').startswith(path.rstrip('/')+'/')) and (not q or q.casefold() in dumps(r).casefold()) and (not ident or ident in (r.get('id'),r.get('source'),r.get('target'),r.get('owner')))]
        return response|page(rows,args)
    if op in ('history','historical_claims'):
        if not runner.project_history:raise PermissionError('Historical project memory is not available to this trajectory.')
        catalog=runner.store.meta('project_memory',{})
        rows=catalog.get('records' if op=='history' else 'claims',[])
        return response|page([r for r in rows if (not path or r.get('path','')==path) and (not q or q.casefold() in dumps(r).casefold())],args)|{'note':catalog.get('note','No linked history. Historical records are not current evidence.')}
    if op=='claims':
        return response|page([h.model_dump() for h in getattr(runner,'claims',[]) if not q or q.casefold() in h.claim.casefold()],args)|{'note':'Current trajectory claims, not independently verified conclusions.'}
    if op=='coverage':
        from .coverage import coverage
        summary=coverage(runner.store,manifest,runner.allowed,index=index)
        rows=summary.pop('files')
        return response|summary|page(rows,args)
    if op in ('observations','experiments'):
        seen=[];files=set()
        for ident in sorted(runner.allowed):
            try:e=runner.store.evidence(ident)
            except KeyError:continue
            if e.kind=='source' and e.meta.get('path') in manifest and e.meta.get('file_sha')==manifest[e.meta['path']]['sha']:files.add(e.meta['path'])
            if op=='experiments' and e.kind!='command':continue
            if e.kind not in ('source','search','listing','command','domain_tool','web_search'):continue
            row={'id':e.id,'kind':e.kind,'source':e.source[:500],'artifact':e.artifact,'exit_code':e.meta.get('exit_code')}
            if not q or q.casefold() in dumps(row).casefold():seen.append(row)
        return response|page(seen,args)
    raise ValueError('unknown research_query operation; use overview, scope, files, symbols, references, components, entrypoints, state, neighborhood, observations, experiments, coverage, claims, history, historical_claims')
