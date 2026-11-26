"""Regression coverage for the V1.0.0 provider form and actual terminal input."""
import asyncio
import json
import os
import httpx
import pytest
from prompt_toolkit.data_structures import Size
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from aarsa.config import Config, ProviderConfig, BudgetConfig
from aarsa.provider_setup import ProviderSetupError, setup_custom_provider
from aarsa.providers import HTTPProvider
from aarsa.terminal import TerminalApp


@pytest.fixture(autouse=True)
def clean_session_keys():
    before = set(os.environ)
    yield
    for name in set(os.environ) - before:
        if name.startswith('AARSA_SESSION_KEY_'):
            del os.environ[name]


def test_three_field_setup_and_existing_model_config(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY', 'existing-openai-key')
    cfg = Config(provider=ProviderConfig(model='old', reasoning_effort='high'))
    new = setup_custom_provider(cfg, ' https://gateway.example/v1/ ', 'hy4-flash:free', ' new-fixture-key ')
    assert new.provider.kind == 'openai'
    assert new.provider.base_url == 'https://gateway.example/v1'
    assert new.provider.model == 'hy4-flash:free'
    assert new.provider.reasoning_effort is None
    assert new.provider.token_field == 'auto'
    assert new.provider.key_env.startswith('AARSA_SESSION_KEY_')
    assert os.environ[new.provider.key_env] == 'new-fixture-key'
    assert 'new-fixture-key' not in new.model_dump_json()
    assert os.environ['OPENAI_API_KEY'] == 'existing-openai-key'
    assert new.rsa == cfg.rsa and new.skills == cfg.skills and new.tools == cfg.tools
    assert setup_custom_provider(new, new.provider.base_url+'/', 'hy4-flash:free', '').provider.key_env == new.provider.key_env
    with pytest.raises(ProviderSetupError, match='own credential'):
        setup_custom_provider(new, 'https://other.example/v1', 'same-model', '')
    # A second key for the same endpoint won't change the key pinned to old sessions.
    replacement = setup_custom_provider(new, new.provider.base_url, new.provider.model, 'second-fixture-key')
    assert replacement.provider.key_env != new.provider.key_env
    assert os.environ[new.provider.key_env] == 'new-fixture-key'


@pytest.mark.parametrize('url,model,key,field', [
    ('', 'model', 'fixture', 'base_url'),
    ('https://gateway.example/v1/chat/completions', 'model', 'fixture', 'base_url'),
    ('https://gateway.example:bad/v1', 'model', 'fixture', 'base_url'),
    ('http://gateway.example/v1', 'model', 'fixture', 'base_url'),
    ('https://fixture-secret@gateway.example/v1', 'model', 'fixture-secret', 'base_url'),
    ('https://gateway.example/v1?key=fixture-secret', 'model', 'fixture-secret', 'base_url'),
    ('https://gateway.example/v1', '', 'fixture', 'model'),
    ('https://gateway.example/v1', 'model', '', 'secret'),
    ('https://gateway.example/v1', 'model', 'fixture\nsecret', 'secret'),
])
def test_safe_field_errors_no_environment_changes(url, model, key, field):
    cfg = Config()
    before = dict(os.environ)
    with pytest.raises(ProviderSetupError) as err:
        setup_custom_provider(cfg, url, model, key)
    assert err.value.field == field
    assert 'fixture-secret' not in str(err.value)
    assert os.environ == before
    assert not cfg.provider.model


def test_local_keyless_and_invalid_budget():
    cfg = Config()
    new = setup_custom_provider(cfg, 'http://127.0.0.1:8000/v1', 'local-model', '')
    assert not os.getenv(new.provider.key_env)
    before = dict(os.environ)
    cfg.budget = BudgetConfig(dollars=1)
    with pytest.raises(ProviderSetupError, match='pricing'):
        setup_custom_provider(cfg, 'https://gateway.example/v1', 'model', 'fixture-secret')
    assert os.environ == before


@pytest.mark.asyncio
async def test_three_field_config_reaches_http_adapter():
    new = setup_custom_provider(Config(), 'https://gateway.example/v1', 'hy4-flash:free', 'fixture-secret')
    provider = HTTPProvider(new.provider)
    await provider.client.aclose()
    def request(req):
        assert str(req.url) == 'https://gateway.example/v1/chat/completions'
        assert req.headers['Authorization'] == 'Bearer fixture-secret'
        body = json.loads(req.content)
        assert body['model'] == 'hy4-flash:free'
        assert body['max_tokens'] == 512
        assert 'reasoning_effort' not in body
        return httpx.Response(200, json={'choices':[{'message':{'content':'ok'}}]})
    provider.client = httpx.AsyncClient(transport=httpx.MockTransport(request))
    try:
        assert (await provider.complete('system','hello',512,5)).text == 'ok'
    finally:
        await provider.close()


class SizedOutput(DummyOutput):
    def __init__(self, rows, columns):
        self.size = Size(rows=rows, columns=columns)
    def get_size(self):
        return self.size


async def until(fn, timeout=3):
    async with asyncio.timeout(timeout):
        while not fn():
            await asyncio.sleep(.02)


def rendered(app, rows, cols):
    screen = app.app.renderer.last_rendered_screen
    if not screen:
        return ''
    return '\n'.join(''.join(screen.data_buffer[y][x].char for x in range(cols)) for y in range(rows))


@pytest.mark.asyncio
@pytest.mark.parametrize('rows,cols',[(35,110),(24,80),(16,55)])
async def test_rendered_provider_modal_and_cancel(tmp_path, rows, cols):
    root = tmp_path/'project'; root.mkdir()
    with create_pipe_input() as inp:
        app = TerminalApp(tmp_path/'sessions', root, Config(), input=inp, output=SizedOutput(rows, cols))
        task = asyncio.create_task(app.run_async())
        try:
            await until(lambda:app.app.is_running)
            inp.send_text('/provider\r')
            await until(lambda:app.modal=='provider' and 'Base URL' in rendered(app,rows,cols))
            screen_text = rendered(app, rows, cols)
            assert 'Custom provider' in screen_text
            assert 'Model ID' in screen_text and 'API key' in screen_text and 'Cancel' in screen_text
            assert 'Key environment variable' not in screen_text and 'Output token field' not in screen_text
            assert 'Window too small' not in screen_text
            # Enter on an incomplete form focuses the missing field with an actionable error.
            inp.send_text('https://gateway.example/v1\r'); await until(lambda:app.app.layout.has_focus(app.provider_fields['model']))
            inp.send_text('hy4-flash:free\r'); await until(lambda:app.app.layout.has_focus(app.provider_fields['secret']))
            inp.send_text('\r'); await until(lambda:'Enter your API key' in app.provider_error.text)
            inp.send_text('masked-fixture-secret'); await until(lambda:app.provider_fields['secret'].text=='masked-fixture-secret')
            await until(lambda:'********' in rendered(app,rows,cols))
            assert 'masked-fixture-secret' not in rendered(app,rows,cols)
            # Tab cycles through all controls, Shift+Tab reverses it.
            inp.send_text('\t'); await until(lambda:app.app.layout.has_focus(app.provider_buttons[0]))
            inp.send_text('\x1b[Z'); await until(lambda:app.app.layout.has_focus(app.provider_fields['secret']))
            old_secret = app.provider_fields['secret']
            inp.send_text('\x1b'); await until(lambda:app.modal is None)
            assert old_secret.text=='' and app.controller.config.provider.model==''
            assert 'masked-fixture-secret' not in app.log.text
            inp.send_text('\x11'); await asyncio.wait_for(task,3)
        finally:
            if not task.done():
                app.app.exit(); await asyncio.wait_for(task,3)
