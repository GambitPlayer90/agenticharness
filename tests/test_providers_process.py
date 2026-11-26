from __future__ import annotations
import asyncio,json,os,sys,time
from pathlib import Path
import httpx
import pytest
from aarsa.config import ProviderConfig,Config,BudgetConfig
from aarsa.providers import HTTPProvider,LocalPrefixProvider,call
from aarsa.process import execute
from aarsa.store import Store
from aarsa.budget import Budget

@pytest.mark.asyncio
@pytest.mark.parametrize('kind,endpoint,payload,expected',[
    ('openai','/chat/completions',{'choices':[{'message':{'content':'{}'}}],'usage':{'prompt_tokens':10,'completion_tokens':5}},(10,5)),
    ('responses','/responses',{'output':[{'content':[{'type':'output_text','text':'{}'}]}],'usage':{'input_tokens':10,'output_tokens':5}},(10,5)),
    ('anthropic','/messages',{'content':[{'type':'text','text':'{}'}],'usage':{'input_tokens':10,'output_tokens':5}},(10,5)),
])
async def test_http_adapter_contract(kind,endpoint,payload,expected,monkeypatch):
    monkeypatch.setenv('TEST_KEY','fake'); cfg=ProviderConfig(kind=kind,model='test',base_url='https://example.invalid/v1',key_env='TEST_KEY')
    p=HTTPProvider(cfg); await p.client.aclose()
    def handler(req):
        assert req.url.path.endswith(endpoint); body=json.loads(req.content); assert body['model']=='test'
        assert 'fake' in str(dict(req.headers)); return httpx.Response(200,json=payload)
    p.client=httpx.AsyncClient(transport=httpx.MockTransport(handler)); r=await p.complete('sys','user',512,10); await p.close(); assert r.text=='{}' and (r.input_tokens,r.output_tokens)==expected

@pytest.mark.asyncio
async def test_visible_prefix_restarts_and_budget(tmp_path):
    store=Store(tmp_path/'store'); budget=Budget(store,BudgetConfig(calls=8,tokens=100000,output_tokens=2048,seconds=10)); cfg=ProviderConfig(kind='local_prefix',model='local',base_url='http://127.0.0.1:8000/v1',min_reasoning_tokens=100,prefix_chunk_tokens=128,prefix_answer_tokens=256,prefix_interventions=2); p=LocalPrefixProvider(cfg); await p.client.aclose(); requests=[]
    def handler(req):
        body=json.loads(req.content); requests.append(body)
        if 'stop' in body: return httpx.Response(200,json={'choices':[{'text':'partial','finish_reason':'stop'}],'usage':{'prompt_tokens':20,'completion_tokens':50}})
        return httpx.Response(200,json={'choices':[{'text':'{"answer":"ok"}','finish_reason':'stop'}],'usage':{'prompt_tokens':100,'completion_tokens':20}})
    p.client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        r=await call(p,budget,'test','system','user'); assert 'ok' in r.text; assert len(requests)==3; assert 'Wait' in requests[1]['prompt'] and '</think>' in requests[2]['prompt']; assert store.usage()['calls']==3; assert any(e['kind']=='intervention.native_prefix' for e in store.events())
    finally:await p.close();store.close()

@pytest.mark.asyncio
async def test_process_capture_timeout_and_truncation(tmp_path):
    env=dict(os.environ); r=await execute([sys.executable,'-c','print("x"*10000)'],tmp_path,env,5,1024); assert r.code==0 and r.truncated and len(r.stdout)==1024
    r=await execute([sys.executable,'-c','import time;time.sleep(30)'],tmp_path,env,.2,1024); assert r.timed_out and r.code!=0

@pytest.mark.asyncio
async def test_cancel_kills_descendants(tmp_path):
    marker=tmp_path/'pid'; code='import subprocess,time,sys; p=subprocess.Popen([sys.executable,"-c","import time;time.sleep(30)"]);open(sys.argv[1],"w").write(str(p.pid));time.sleep(30)'
    task=asyncio.create_task(execute([sys.executable,'-c',code,str(marker)],tmp_path,dict(os.environ),30,1024))
    for _ in range(100):
        if marker.exists() and marker.read_text():break
        await asyncio.sleep(.02)
    assert marker.exists(); pid=int(marker.read_text()); task.cancel()
    with pytest.raises(asyncio.CancelledError):await task
    # A reparented zombie is no longer running; container PID 1 may delay reaping.
    status=Path(f'/proc/{pid}/stat'); assert not status.exists() or status.read_text().split()[2]=='Z'

@pytest.mark.asyncio
async def test_custom_gateway_token_field_and_credentials(monkeypatch):
    monkeypatch.setenv('CUSTOM_GATEWAY_KEY', 'test-secret-not-for-storage')
    cfg=ProviderConfig(kind='openai', model='vendor/model:free', base_url='https://gateway.example.invalid/api/v1/', key_env='CUSTOM_GATEWAY_KEY', reasoning_effort='high', token_field='max_tokens')
    provider=HTTPProvider(cfg); await provider.client.aclose()
    def handler(req):
        assert str(req.url)=='https://gateway.example.invalid/api/v1/chat/completions'
        assert req.headers['authorization']=='Bearer test-secret-not-for-storage'
        body=json.loads(req.content); assert body['model']=='vendor/model:free'; assert body['reasoning_effort']=='high'; assert body['max_tokens']==768; assert 'max_completion_tokens' not in body
        return httpx.Response(200,json={'choices':[{'message':{'content':'{"answer":"ok"}'}}],'usage':{'prompt_tokens':20,'completion_tokens':7}})
    provider.client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        result=await provider.complete('system','task',768,10); assert result.output_tokens==7; assert 'test-secret-not-for-storage' not in cfg.model_dump_json()
    finally:await provider.close()

def test_provider_config_environment_and_cli(tmp_path,monkeypatch):
    from aarsa.cli import parser, config_from
    config=tmp_path/'aarsa.toml'; config.write_text('[provider]\nmodel="file-model"\nbase_url="https://file.example/v1"\nkey_env="FILE_KEY"\n')
    monkeypatch.setenv('AARSA_BASE_URL','https://env.example/v1'); monkeypatch.setenv('AARSA_MODEL','env-model'); monkeypatch.setenv('AARSA_KEY_ENV','ENV_KEY')
    cfg=config_from(parser().parse_args(['--config',str(config),'--provider','openai','--base-url','https://cli.example/api/v1','--model','custom/model','--key-env','CLI_KEY','--effort','high','--token-field','max_tokens','doctor']))
    assert cfg.provider.base_url=='https://cli.example/api/v1' and cfg.provider.model=='custom/model' and cfg.provider.key_env=='CLI_KEY'
    assert cfg.provider.reasoning_effort=='high' and cfg.provider.token_field=='max_tokens'
    from aarsa.config import load_config
    c=load_config(config); assert c.provider.model=='env-model' and c.provider.key_env=='ENV_KEY'
    with pytest.raises(ValueError):ProviderConfig(key_env='sk-secret-key')
    with pytest.raises(ValueError):ProviderConfig(base_url='http://remote.example/v1')
