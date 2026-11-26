import os,subprocess,sys
import pytest

from aarsa.cartridges import load_cartridge
from aarsa.config import Config
from aarsa.exploit_synthesis import synthesize
from aarsa.security.adaptive import allocate
from aarsa.security.evaluation import BenchmarkCase,RunScore,compare
from aarsa.security.models import SecurityHypothesis


def hypothesis(ident,lane,novelty=.5):
    return SecurityHypothesis(id=ident,lane=lane,operator="state-cycle",
        property="assets reconcile",expected_delta="none",falsifier="positive delta",
        novelty=novelty)


def test_general_registry_is_security_lazy():
    code="import sys;import aarsa.cartridges as c;c.load_cartridge('general');print('aarsa.security' in sys.modules)"
    env=dict(os.environ);env['PYTHONPATH']=str(__import__('pathlib').Path(__file__).resolve().parents[1]/'src')
    assert subprocess.check_output([sys.executable,"-c",code],text=True,env=env).strip()=="False"


def test_security_activation_and_command_boundary():
    general=load_cartridge("general");security=load_cartridge("security")
    assert not general.tools and not general.views
    assert "/findings" not in {x.name for x in general.commands}
    cfg=security.activate(Config(),"audit")
    assert cfg.cartridge=="security" and cfg.security.full_review and cfg.rsa.population==8


def test_faithful_full_population_rsa():
    graph={"semantic_obligations":[{"id":str(i),"kind":kind,"target":"x","priority":4,"evidence":{}}
        for i,kind in enumerate(("derived_state_consistency","repeated_precision_amplification","incomplete_input_binding"))]}
    plan=synthesize(graph,width=7,parents=3,rounds=4,seed=91)
    assert len(plan["generation_populations"])==5
    assert all(len(population)==7 for population in plan["generation_populations"])
    assert len(plan["generated_children"])==28
    assert "no static" in plan["selection"]


def test_adaptive_minority_reserve():
    rows=[hypothesis("a","accounting"),hypothesis("b","accounting"),
          hypothesis("c","governance",1),hypothesis("d","identity",.9)]
    result=allocate(rows,3,.34)
    primary={row["id"] for row in result["primary"]}
    assert result["reserve"] and result["reserve"][0]["id"] not in primary


def test_benchmark_leakage_and_matched_budget():
    case=BenchmarkCase(id="x",repository="local",revision="abcdef1",scope=["src"],
        excluded=["test/oracle"],label_artifact="labels.json",oracle_command=["pytest"],
        budget_calls=10,budget_tokens=1000,budget_seconds=60)
    packet=case.discovery_packet()
    assert "label_artifact" not in packet and "oracle_command" not in packet
    rows=[RunScore(case="x",condition=x,calls=10,tokens=1000,seconds=60,
        true_findings=1,reported_findings=1,reproduced_findings=1) for x in ("single","cartridge")]
    assert compare(rows)["matched_budget"]
    with pytest.raises(ValueError):
        BenchmarkCase(id="x",repository="local",revision="abcdef1",scope=["labels.json"],
            label_artifact="labels.json",oracle_command=["pytest"],budget_calls=1,
            budget_tokens=1,budget_seconds=1)
