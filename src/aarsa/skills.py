"""Discover user-installed Agent Skills and pin explicitly enabled ones per run.

Discovery is metadata-only. No scripts are imported or executed; resources are
read-only, content-addressed artifacts, separate from the target workspace.
"""
from __future__ import annotations
import os
import re
from dataclasses import dataclass
from pathlib import Path

MAX_DIRS=10000
MAX_METADATA=16384
MAX_FILE=256_000
MAX_TOTAL=8_000_000
MAX_FILES=1000
MAX_INSTRUCTIONS=128_000
TEXT_EXTENSIONS={'.md','.txt','.rst','.json','.jsonl','.yaml','.yml','.toml','.ini','.cfg','.csv','.tsv','.py','.sh','.bash','.zsh','.js','.ts','.sol','.rs','.go','.c','.h','.cpp','.java','.rb','.sql','.xml','.html','.css','.lua','.move','.clar','.fe','.graphql','.smt2'}
SKIP_NAMES={'node_modules','__pycache__','venv','dist','build','vendor','target','credentials','secrets','private','id_rsa','id_ed25519'}

def _safe_name(name):
    lower=name.casefold()
    return not name.startswith('.') and lower not in SKIP_NAMES and not any(x in lower for x in ('secret','credential','private_key','api_key')) and Path(lower).suffix not in ('.pem','.key','.p12','.pfx','.env')

def _metadata(text, fallback):
    # Agent Skills use YAML frontmatter. Support plain/quoted scalar fields and
    # folded/literal descriptions without executing YAML tags or code.
    data={}; lines=text.splitlines()
    if lines and lines[0].strip()=='---':
        field=None; folded=[]
        for line in lines[1:]:
            if line.strip()=='---':break
            match=re.match(r'^(name|description):\s*(.*)$',line)
            if match:
                if field and folded:data[field]=' '.join(folded).strip()
                field=match.group(1); value=match.group(2).strip(); folded=[]
                if value.startswith(('>','|')):continue
                data[field]=value.strip('\"\''); field=None
            elif field and line.startswith((' ','\t')):folded.append(line.strip())
            else:
                if field and folded:data[field]=' '.join(folded).strip()
                field=None;folded=[]
        if field and folded:data[field]=' '.join(folded).strip()
    return (data.get('name') or fallback)[:120],(data.get('description') or '')[:600]

@dataclass(frozen=True)
class Skill:
    id: str
    name: str
    description: str
    directory: Path

@dataclass(frozen=True)
class Catalog:
    skills: tuple[Skill,...]
    warnings: tuple[str,...]=()
    def resolve(self,identifier):
        exact=[s for s in self.skills if s.id==identifier]
        matches=exact or [s for s in self.skills if identifier in (s.name,s.directory.name,s.id.rsplit('/',1)[-1])]
        if not matches:raise ValueError(f'Unknown skill {identifier!r}; use /skills or /skills refresh')
        if len(matches)>1:raise ValueError('Ambiguous skill name; use one of: '+', '.join(s.id for s in matches))
        return matches[0]
    def search(self,query=''):
        q=query.casefold().split()
        return [s for s in self.skills if all(t in (s.id+' '+s.name+' '+s.description).casefold() for t in q)]

def discover(roots):
    found=[];warnings=[];seen=set();count=0; ids=set()
    for i,root_value in enumerate(roots):
        root=Path(root_value).expanduser()
        if not root.exists():continue
        if not root.is_dir():warnings.append(f'Not a skill directory: {root}');continue
        stack=[(root,Path('.'))]
        while stack:
            directory,rel=stack.pop();count+=1
            if count>MAX_DIRS:
                return Catalog(tuple(sorted(found,key=lambda s:s.id)),tuple(warnings+['Discovery directory limit reached; configure narrower skills.roots.']))
            try:
                real=directory.resolve(strict=True)
                if real in seen:continue
                seen.add(real)
                doc=real/'SKILL.md'
                if doc.is_file() and not doc.is_symlink():
                    with doc.open('rb') as f:text=f.read(MAX_METADATA).decode('utf-8',errors='replace')
                    name,description=_metadata(text,real.name)
                    relative=rel.as_posix(); identifier=relative if relative!='.' else real.name
                    if identifier.startswith('skills/'):identifier=identifier[7:]
                    if identifier in ids:identifier=f'root{i+1}/{identifier}'
                    if identifier in ids:raise ValueError('duplicate skill ID')
                    ids.add(identifier);found.append(Skill(identifier,name,description,real));continue
                if directory.is_symlink() and rel!=Path('.'):continue
                children=sorted(directory.iterdir(),key=lambda x:x.name,reverse=True)
                for child in children:
                    if _safe_name(child.name) and child.is_dir():stack.append((child,rel/child.name))
            except (OSError,ValueError) as exc:warnings.append(f'Cannot inspect {directory}: {type(exc).__name__}')
    return Catalog(tuple(sorted(found,key=lambda s:s.id)),tuple(warnings))

def snapshot(store,config):
    """Called only on the engine thread at session creation. Pins exact bytes."""
    if not config.active:return []
    catalog=discover(config.roots);selected=[];total=0;instructions=0;seen=set()
    for id in config.active:
        s=catalog.resolve(id)
        if s.id in seen:continue
        seen.add(s.id);files={}
        for base,dirs,names in os.walk(s.directory,followlinks=False):
            root=Path(base);dirs[:]=sorted(x for x in dirs if _safe_name(x) and not (root/x).is_symlink())
            for name in sorted(names):
                path=root/name;relative=path.relative_to(s.directory).as_posix()
                if not _safe_name(name) or path.is_symlink() or not path.is_file():continue
                if path.suffix.casefold() not in TEXT_EXTENSIONS:continue
                if len(files)>=MAX_FILES:raise ValueError(f'Skill {s.id} exceeds resource count limit')
                # O_NOFOLLOW prevents swapping a resource for a symlink at open.
                fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
                with os.fdopen(fd,'rb') as f:
                    import stat
                    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):continue
                    raw=f.read(MAX_FILE+1)
                if len(raw)>MAX_FILE:raise ValueError(f'Skill resource too large: {s.id}/{relative}')
                try:raw.decode('utf-8')
                except UnicodeDecodeError:continue
                total+=len(raw)
                if total>MAX_TOTAL:raise ValueError('Active skills exceed total snapshot size limit')
                files[relative]=store.put(raw)
                if relative=='SKILL.md':instructions+=len(raw)
        if 'SKILL.md' not in files:raise ValueError(f'Skill {s.id} has no readable SKILL.md')
        if instructions>MAX_INSTRUCTIONS:raise ValueError('Active skill instructions exceed 128 KB; enable fewer skills')
        selected.append({'id':s.id,'name':s.name,'description':s.description,'files':files})
    return selected

def pin(store,config):
    skills=snapshot(store,config)
    store.set_meta('skills',skills)
    if skills:store.event('skills.pinned',skills=[{'id':s['id'],'instructions_sha':s['files']['SKILL.md'],'resources':len(s['files'])-1} for s in skills])
    return skills

def instruction_packets(store,paged=False):
    if paged:
        packets=[]
        for s in store.meta('skills',[]):
            raw=store.get(s['files']['SKILL.md']);text=raw.decode('utf-8')
            if len(raw)<=6000:
                packets.append({'id':s['id'],'name':s['name'],'instructions':text,'resource_count':len(s['files'])-1});continue
            sections=[];offset=0
            for line in text.splitlines(keepends=True):
                if line.startswith('#') and len(sections)<100:sections.append({'heading':line.strip()[:180],'byte_offset':offset})
                offset+=len(line.encode())
            packets.append({'id':s['id'],'name':s['name'],'instructions_excerpt':raw[:3000].decode(errors='ignore'),'instructions_sha':s['files']['SKILL.md'],'bytes':len(raw),'sections':sections,'resource_count':len(s['files'])-1,'loading_notice':'Paged mode explicitly enabled by user. This is not the full skill. Retrieve relevant exact SKILL.md pages via skill_read before applying guidance; do not claim complete skill coverage.'})
        return packets
    return [{'id':s['id'],'name':s['name'],'instructions':store.get(s['files']['SKILL.md']).decode('utf-8'),'resource_count':len(s['files'])-1} for s in store.meta('skills',[])]

def listing(catalog,active,query=''):
    lines=['Installed skills · active skills apply to the next task.','/skills use ID · /skills off ID · /skills clear · /skills refresh · /skills show ID','Only explicitly selected skills are sent to your model.','']
    matches=catalog.search(query);resolved=set()
    for value in active:
        try:resolved.add(catalog.resolve(value).id)
        except ValueError:resolved.add(value)
    active=resolved
    if not matches:lines.append('No matching skills found.')
    for s in matches:
        lines.append(f'{"●" if s.id in active else "○"} {s.id} — {s.name}'+(f'\n    {s.description}' if s.description else ''))
    missing=active-{s.id for s in catalog.skills}
    if missing:lines+=["", "Unavailable enabled IDs: "+", ".join(sorted(missing))+"; /skills clear or off ID before starting a new task."]
    if catalog.warnings:lines+=['','Discovery warnings:',*catalog.warnings]
    return '\n'.join(lines)
