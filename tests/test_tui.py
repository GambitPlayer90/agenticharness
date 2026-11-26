"""Headless Textual integration test; runs when the optional TUI extra is installed."""
import asyncio
import pytest
pytest.importorskip('textual')
from aarsa.tui import AarsaApp
from aarsa.config import Config,ProviderConfig,with_mode
from textual.widgets import Input,DataTable

@pytest.mark.asyncio
async def test_tui_conversation_and_population(tmp_path):
    root=tmp_path/'workspace';root.mkdir(); cfg=with_mode(Config(provider=ProviderConfig(kind='demo',model='fixture')),'direct')
    app=AarsaApp(tmp_path/'home',root,cfg)
    async with app.run_test(size=(120,40)) as pilot:
        widget=app.query_one('#entry',Input); widget.value='Inspect workspace'; await pilot.press('enter')
        for _ in range(80):
            await pilot.pause(.05)
            if app.controller.task and app.controller.task.done():break
        assert app.controller.task and app.controller.task.done()
        await pilot.pause(.3)
        assert app.controller.store.info()['status']=='complete'
        assert app.query_one('#workers',DataTable).row_count==1
        await pilot.press('ctrl+q')

@pytest.mark.asyncio
async def test_tui_provider_modal_and_command_completion(tmp_path, monkeypatch):
    import os
    from aarsa.tui import ProviderScreen, Inspector
    from textual.widgets import Button
    root=tmp_path/'workspace'; root.mkdir()
    app=AarsaApp(tmp_path/'home',root,Config())
    async with app.run_test(size=(120,42)) as pilot:
        await pilot.pause()
        entry=app.query_one('#entry',Input)
        entry.value='/provi'; entry.cursor_position=len(entry.value)
        await pilot.press('tab')
        assert entry.value=='/provider '
        await pilot.press('enter'); await pilot.pause()
        assert isinstance(app.screen,ProviderScreen)
        screen=app.screen
        screen.query_one('#provider_url',Input).value='https://example.invalid/v1'
        screen.query_one('#provider_model',Input).value='custom-model'
        screen.query_one('#provider_secret',Input).value='secret-fixture-value'
        screen.query_one('#provider_save',Button).press(); await pilot.pause()
        try:
            assert app.controller.config.provider.model=='custom-model'
            assert os.environ[app.controller.config.provider.key_env]=='secret-fixture-value'
            assert 'secret-fixture-value' not in app.controller.config.model_dump_json()
            await pilot.press('ctrl+h'); await pilot.pause()
            assert isinstance(app.screen,Inspector)
            await pilot.press('escape'); await pilot.pause()
            assert not isinstance(app.screen,Inspector)
        finally:
            monkeypatch.delenv(app.controller.config.provider.key_env,raising=False)
        await pilot.press('ctrl+q')
