"""Durable human approval broker for risky tool operations.

Configured permissions remain the hard outer boundary.  Interactive approval is
an additional, action-specific gate; it can never authorize an operation that
the task configuration already forbids.
"""
from __future__ import annotations

import asyncio
import json
import time
import uuid
from typing import Any

from .store import Store, digest, dumps


TERMINAL = {"denied", "cancelled", "expired", "consumed"}


def fingerprint(tool: str, args: dict[str, Any]) -> str:
    return digest(dumps({"tool": tool, "args": args}).encode())


def needs_approval(tool: str, args: dict[str, Any]) -> bool:
    if tool in {"write", "delete", "import_changes", "run", "bash", "mcp", "runtime_job", "predicate_relation"}:
        return True
    if tool == "experiment":
        return args.get("op", "run") not in {"list", "inspect", "diagnose", "catalog"}
    if tool == "security_scale":
        return args.get("op", "plan") in {"harness", "execute"}
    if tool == "security_experiment":
        return args.get("op") == "replay"
    return False


def list_requests(store: Store, *, pending_only: bool = False, limit: int = 200) -> list[dict]:
    if not store.has_table("approval_requests"):
        return []
    where = " WHERE status='pending'" if pending_only else ""
    rows = store.db.execute(
        "SELECT id,worker,tool,fingerprint,status,scope,created,resolved,body "
        f"FROM approval_requests{where} ORDER BY created DESC,id DESC LIMIT ?", (max(1, min(limit, 1000)),)
    )
    return [{"id": r[0], "worker": r[1], "tool": r[2], "fingerprint": r[3],
             "status": r[4], "scope": r[5], "created": r[6], "resolved": r[7],
             **json.loads(r[8])} for r in rows]


def resolve_path(path, ident: str, decision: str) -> dict:
    if decision not in {"once", "session", "deny"}:
        raise ValueError("decision must be once, session or deny")
    store = Store(path)
    try:
        with store.transaction():
            row = store.db.execute(
                "SELECT id,worker,tool,fingerprint,status,scope,created,resolved,body "
                "FROM approval_requests WHERE id=?", (ident,)
            ).fetchone()
            if not row:
                raise KeyError(ident)
            if row[4] != "pending":
                raise ValueError("approval request is no longer pending")
            status = {"once": "allowed_once", "session": "allowed_session", "deny": "denied"}[decision]
            scope = "session" if decision == "session" else "once"
            store.db.execute("UPDATE approval_requests SET status=?,scope=?,resolved=? WHERE id=?",
                             (status, scope, time.time(), ident))
            store.event("approval.resolved", approval=ident, worker=row[1], tool=row[2],
                        decision=decision, status=status)
        return {"id": ident, "status": status, "scope": scope}
    finally:
        store.close()


async def authorize(runner: Any, tool: str, args: dict[str, Any]) -> None:
    """Wait for an explicit UI decision without consuming the task clock."""
    if runner.cfg.approval_mode != "interactive" or not needs_approval(tool, args):
        return
    store = runner.store
    if not store.has_table("approval_requests"):
        raise RuntimeError("interactive approvals require a V13 session")
    mark = fingerprint(tool, args)
    grant = store.db.execute(
        "SELECT id FROM approval_requests WHERE fingerprint=? AND status='allowed_session' "
        "ORDER BY resolved DESC LIMIT 1", (mark,)
    ).fetchone()
    if grant:
        store.event("approval.reused", worker=runner.worker, tool=tool, approval=grant[0], fingerprint=mark)
        return
    ident = "AP-" + uuid.uuid4().hex
    detail = runner.describe(type("ApprovalAction", (), {"name": tool, "args": args})())
    body = {"detail": detail, "args": args}
    with store.transaction():
        store.db.execute("INSERT INTO approval_requests VALUES(?,?,?,?,?,?,?,?,?)",
                         (ident, runner.worker, tool, mark, "pending", "once", time.time(), None, dumps(body)))
        store.event("approval.requested", approval=ident, worker=runner.worker, tool=tool,
                    fingerprint=mark, detail=detail)
    runner.budget.pause_clock()
    deadline = time.monotonic() + runner.cfg.approval_timeout
    try:
        while True:
            row = store.db.execute("SELECT status FROM approval_requests WHERE id=?", (ident,)).fetchone()
            if not row:
                raise RuntimeError("approval request disappeared")
            status = row[0]
            if status in {"allowed_once", "allowed_session"}:
                if status == "allowed_once":
                    with store.transaction():
                        changed = store.db.execute(
                            "UPDATE approval_requests SET status='consumed' WHERE id=? AND status='allowed_once'", (ident,)
                        ).rowcount
                        if not changed:
                            continue
                        store.event("approval.consumed", approval=ident, worker=runner.worker, tool=tool)
                return
            if status in {"denied", "cancelled", "expired"}:
                raise PermissionError(f"operation {status} by approval broker")
            if time.monotonic() >= deadline:
                with store.transaction():
                    store.db.execute("UPDATE approval_requests SET status='expired',resolved=? WHERE id=? AND status='pending'",
                                     (time.time(), ident))
                    store.event("approval.expired", approval=ident, worker=runner.worker, tool=tool)
                raise TimeoutError("interactive approval expired")
            await asyncio.sleep(.2)
    except asyncio.CancelledError:
        with store.transaction():
            store.db.execute("UPDATE approval_requests SET status='cancelled',resolved=? WHERE id=? AND status='pending'",
                             (time.time(), ident))
            store.event("approval.cancelled", approval=ident, worker=runner.worker, tool=tool)
        raise
    finally:
        runner.budget.resume_clock()
