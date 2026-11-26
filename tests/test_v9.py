"""V9 semantic-security, finding lifecycle and frontend/backend acceptance tests."""
from __future__ import annotations

import asyncio
import json
from collections import Counter
from types import SimpleNamespace

import pytest
from prompt_toolkit.input import create_pipe_input

from aarsa.budget import Budget
from aarsa.cartridges import load_cartridge
from aarsa.config import BudgetConfig, Config, PolicyConfig, ProviderConfig, with_mode
from aarsa.engine import new_session
from aarsa.evaluation_readiness import assess
from aarsa.investigation_v7 import empty_ledger, frontier
from aarsa.runtime import ThreadedSessionController
from aarsa.schema import Action
from aarsa.security_graph import build
from aarsa.session import inspect
from aarsa.store import Store
from aarsa.terminal import TerminalApp
from aarsa.tools import ToolRunner
from aarsa.workspace import Workspace
from test_terminal_v11 import Output, rendered, until


SOURCE = """contract Vault {
    uint256 balance;
    function withdraw(address payable to) external {
        to.call{value: 1}("");
        balance = 0;
    }
}
"""


def ast_node(node_type, ident, start, length=1, **fields):
    return {"nodeType": node_type, "id": ident, "src": f"{start}:{length}:0", **fields}


def build_info():
    call_at = SOURCE.index("to.call")
    write_at = SOURCE.index("balance =")
    state_at = SOURCE.index("balance;")
    call_member = ast_node("MemberAccess", 9, call_at, 7, memberName="call", referencedDeclaration=-1,
                           expression=ast_node("Identifier", 10, call_at, 2, name="to", referencedDeclaration=5))
    options = ast_node("FunctionCallOptions", 8, call_at, 17, names=["value"], options=[ast_node("Literal", 11, call_at + 15)], expression=call_member)
    call = ast_node("FunctionCall", 7, call_at, 22, kind="functionCall", expression=options, arguments=[ast_node("Literal", 12, call_at + 20)])
    assignment = ast_node("Assignment", 13, write_at, 11, operator="=",
                          leftHandSide=ast_node("Identifier", 14, write_at, 7, name="balance", referencedDeclaration=3),
                          rightHandSide=ast_node("Literal", 15, write_at + 10))
    body = ast_node("Block", 6, SOURCE.index("{" , SOURCE.index("withdraw")), 60,
                    statements=[ast_node("ExpressionStatement", 16, call_at, 23, expression=call),
                                ast_node("ExpressionStatement", 17, write_at, 12, expression=assignment)])
    function_at=SOURCE.index("function")
    function = ast_node("FunctionDefinition", 4, function_at, len(SOURCE)-function_at, name="withdraw", visibility="external", modifiers=[], body=body)
    state = ast_node("VariableDeclaration", 3, state_at, 7, name="balance", stateVariable=True)
    contract = ast_node("ContractDefinition", 2, 0, len(SOURCE), name="Vault", nodes=[state, function])
    ast = ast_node("SourceUnit", 1, 0, len(SOURCE), nodes=[contract])
    return {"input":{"sources":{"Vault.sol":{"content":SOURCE}}},
            "output":{"sources":{"Vault.sol":{"id":0,"ast":ast}},"contracts":{}}}


def security_session(tmp_path):
    root=tmp_path/"project";root.mkdir();(root/"Vault.sol").write_text(SOURCE)
    cfg=with_mode(Config(cartridge="security",provider=ProviderConfig(kind="demo",model="v9-fixture"),
        budget=BudgetConfig(calls=20,tokens=200000,seconds=20,output_tokens=1024)),"adaptive")
    cfg.policy=PolicyConfig(kind="contextual_v9",lookahead=3,max_rollouts=2)
    cfg.verify.enabled=False;cfg.selection.comparative=False;cfg.tools.execution="trusted";cfg.tools.allowed_commands=["python3"]
    store=new_session(tmp_path/"state","Review the authorized vault",cfg,root)
    raw=json.dumps(build_info()).encode();store.set_meta("generated_inputs",{"artifacts":{"out/build-info/v9.json":{"sha":store.put(raw)}}})
    return root,cfg,store


def test_semantic_surfaces_feed_v9_frontier(tmp_path):
    root,cfg,store=security_session(tmp_path)
    try:
        adapter=SimpleNamespace(store=store,workspace=SimpleNamespace(baseline=lambda:store.meta("baseline")))
        graph=build(adapter)
        kinds={x["kind"] for x in graph["security_surfaces"]}
        target_kinds={x["kind"] for x in graph["semantic_targets"]}
        assert "interaction_before_state_write" in kinds
        assert {"interaction_before_state_write","asset_flow_boundary","authority_review_surface"}<=target_kinds
        assert all(x["authority"].endswith("not a vulnerability finding") for x in graph["semantic_targets"])
        provider=SimpleNamespace(config=cfg.provider)
        proposals=frontier(store,cfg,[],{},[provider],{},empty_ledger(),{},Counter(),1)
        semantic=[p for p in proposals if p.context and p.context[0]=="semantic_surface"]
        assert semantic and any("negative control" in p.action.target for p in semantic)
        view=inspect(store,"semantics")
        assert view["semantic_targets"] and view["security_surfaces"]
    finally:store.close()


@pytest.mark.asyncio
async def test_finding_requires_paired_reproduction(tmp_path):
    root,cfg,store=security_session(tmp_path)
    try:
        actual=Config.model_validate(store.info()["config"]);workspace=Workspace(store,actual.tools);checkout=store.path/"finding";workspace.checkout(checkout)
        runner=ToolRunner(store,workspace,checkout,"researcher",Budget(store,cfg.budget),domain_tools=load_cartridge("security").tools)
        source=await runner.action(Action(name="read",args={"path":"Vault.sol","start":1,"end":7}))
        finding=await runner.action(Action(name="research_record",args={"kind":"finding","title":"Interaction precedes accounting update","details":{
            "root_cause":"External value transfer is ordered before the balance update.","preconditions":"The recipient can call back into an applicable path.",
            "impact":"Potential repeated withdrawal; impact remains unproven.","affected_state":"Vault.balance.","uncertainty":"Reachability and effective guards require validation."},"evidence":[source["id"]]}))
        assert "error" not in finding
        positive=await runner.action(Action(name="run",args={"argv":["python3","-c","print('positive-reproduction')"]}))
        negative=await runner.action(Action(name="run",args={"argv":["python3","-c","print('negative-control')"]}))
        bad=await runner.action(Action(name="research_record",args={"kind":"reproduction","title":"Incomplete reproduction","details":{
            "finding":finding["id"],"method":"local fixture","positive_control":"candidate path","negative_control":"guarded path","observed":"different outputs","limitations":"synthetic"},"commands":[positive["id"]]}))
        assert "error" in bad
        reproduction=await runner.action(Action(name="research_record",args={"kind":"reproduction","title":"Paired local reproduction","details":{
            "finding":finding["id"],"method":"local fixture","positive_control":"candidate path","negative_control":"guarded path","observed":"different outputs","limitations":"synthetic; not an exploit proof"},"commands":[positive["id"],negative["id"]]}))
        assert "error" not in reproduction
        body=json.loads(store.get(reproduction["artifact"]));assert body["control_distinct"] and [x["role"] for x in body["executions"]]==["positive","negative"]
        rows=inspect(store,"findings");assert {r["kind"] for r in rows}=={"finding","reproduction"}
    finally:store.close()


@pytest.mark.asyncio
async def test_terminal_semantics_inspector_uses_backend_read_model(tmp_path):
    root,cfg,store=security_session(tmp_path);path=store.path;store.close()
    controller=ThreadedSessionController(path.parent,root,cfg);controller.store=Store(path,readonly=True)
    with create_pipe_input() as inp:
        app=TerminalApp(path.parent,root,cfg,controller=controller,input=inp,output=Output(40,120));task=asyncio.create_task(app.run_async())
        try:
            await until(lambda:app.app.is_running)
            inp.send_text("/semantics\r")
            await until(lambda:app.modal=="inspect",8)
            await until(lambda:"Security semantics" in rendered(app) and "SECURITY SEMANTICS" in rendered(app),3)
            inp.send_text("\x1b");await until(lambda:app.modal is None)
            inp.send_text("\x11");await task
        finally:
            if not task.done():app.app.exit();await task


def test_empirical_readiness_rejects_fixtures_and_requires_clusters():
    fixture=[{'task':'one','mode':'contextual_v9','environment_id':'x','selected':'c','stop':'complete','estimated_calls':0,'tokens':10,
              'config':{'offline':True,'provider':{'kind':'demo'}},'grade':{'security':{'root_causes_expected':0,'reported_claims':0,'unresolved_claims':0}}}]
    assert assess(fixture)['status']=='insufficient_empirical_evidence'
    rows=[]
    for task in range(10):
        for mode in ('contextual_v9','rsa'):
            rows.append({'task':str(task),'mode':mode,'environment_id':'same','selected':'c','stop':'complete','estimated_calls':0,'tokens':100,
                'config':{'offline':False,'provider':{'kind':'openai'}},
                'grade':{'security':{'root_causes_expected':0,'root_causes_found':0,'reported_claims':0,'rejected_claims':0,'unresolved_claims':0}}})
    result=assess(rows)
    assert result['status']=='ready_for_cautious_interpretation' and result['task_clusters']==10
    assert 'performance score' in result['limitation']

