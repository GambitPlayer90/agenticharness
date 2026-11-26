"""Conversation-linked isolated working changes, never an implicit host edit.

Rebase only the latest linked primary patch against the fresh source snapshot.
Conflicts fail closed; earlier project conversations are not searched globally.
"""
from pathlib import Path
import re
from .store import Store
from .workspace import Workspace, WorkspaceError, safe_path
from .config import Config


def inherit(store, workspace, checkout, root, cfg):
    if not cfg.tools.allow_edits:return None
    seen=set()
    for message in reversed(store.meta('history',[])):
        sid=message.get('session')
        if not isinstance(sid,str) or not re.fullmatch(r'[0-9a-f]{32}',sid) or sid in seen or sid==store.path.name:continue
        seen.add(sid)
        if len(seen)>64:break
        path=store.path.parent/sid
        if path.is_symlink() or (path/'session.sqlite').is_symlink() or not (path/'session.sqlite').is_file():continue
        old=Store(path,readonly=True)
        try:
            info=old.info()
            if Path(info['root']).resolve()!=root.resolve() or old.meta('execution')!='unified' or old.meta('baseline') is None:continue
            if info['status'] not in ('complete','paused','blocked','interrupted'):continue
            try:candidate=old.candidate('primary')
            except KeyError:
                # A newer incomplete checkout is not permission to resurrect old edits.
                return None
            if not candidate.changes:return None
            source=Workspace(old,Config.model_validate(info['config']).tools)
            entries=source.manifest(candidate.changes)
            # Enforce current exclusions and path safety as well as old policy.
            for item in entries:safe_path(checkout,item['path'],workspace.cfg.ignore)
            try:source.merge(checkout,candidate.changes)
            except WorkspaceError as exc:
                raise WorkspaceError("Saved isolated changes conflict with current project. Resolve the earlier patch or use /new to start without it: "+str(exc)) from exc
            store.set_meta('working_origin',sid)
            store.event('primary.workspace_inherited',session=sid,paths=len(entries))
            return sid
        finally:old.close()
    return None
