"""Deterministic local ledger demo. No API, no chain, no generated commands.
Run with an installed AARSA package or PYTHONPATH=src from the source root.
"""
import asyncio
import json
import shutil
import tempfile
from pathlib import Path
from aarsa.config import Config, ProviderConfig, BudgetConfig, with_mode
from aarsa.engine import Engine, new_session
from aarsa.providers import Completion
from aarsa.result_report import report_details

FIXTURE = Path(__file__).resolve().parent.parent / 'examples' / 'v5-local'

class FixtureProvider:
    def __init__(self, config): self.config = config
    async def complete(self, system, prompt, max_tokens, timeout):
        data = json.loads(prompt)
        turn = data['turn']
        def last(kind): return [x['id'] for x in data.get('observations', []) if x['kind'] == kind][-1]
        if turn == 1:
            reply = {'actions': [{'name': 'read', 'args': {'path': 'Counter.sol', 'start': 1, 'end': 6}}]}
        elif turn == 2:
            reply = {'actions': [{'name': 'research_record', 'args': {'kind': 'property', 'title': 'Read-only observation consistency', 'details': {'statement': 'Before and after observations agree.', 'specification': 'A view operation does not modify the counter.', 'conditions': 'Synthetic fixture only; no EVM execution.', 'units': 'counter units'}, 'evidence': [last('source')], 'relation': {'operator': 'equal', 'left': 'before', 'right': 'after'}}}]}
        elif turn == 3:
            reply = {'actions': [{'name': 'run', 'args': {'argv': ['python3', 'trace_fixture.py']}}]}
        elif turn == 4:
            reply = {'actions': [{'name': 'property_check', 'args': {'property': last('research_record'), 'command': last('command')}}]}
        else:
            reply = {'answer': 'A synthetic local trace satisfies the recorded relation. This is not an EVM test or audit proof.', 'done': True}
        return Completion(json.dumps(reply), 40, 30)
    async def close(self): pass

async def main():
    with tempfile.TemporaryDirectory(prefix='aarsa-v5-demo-') as tmp:
        root = Path(tmp) / 'project'; root.mkdir()
        for name in ('Counter.sol', 'trace_fixture.py'):
            shutil.copyfile(FIXTURE / name, root / name)
        cfg = with_mode(Config(cartridge='security', provider=ProviderConfig(kind='demo', model='v5-local-fixture'), budget=BudgetConfig(calls=12, tokens=300000, seconds=30, output_tokens=1024)), 'direct')
        cfg.interactive.min_request_interval = 0
        cfg.context.max_turns = 8
        cfg.verify.enabled = False; cfg.verify.adversarial = False
        cfg.selection.comparative = False; cfg.scouts = False; cfg.interventions = False
        # This fixed local fixture intentionally exercises the command runner.
        # Do not use trusted mode for arbitrary repositories or model output.
        cfg.tools.execution = 'trusted'; cfg.tools.allowed_commands = ['python3']
        cfg.security.review_scope = ['Counter.sol']
        store = new_session(Path(tmp) / 'state', 'Review the local synthetic fixture', cfg, root)
        try:
            result = await Engine(store, lambda p, _: FixtureProvider(p)).run()
            print(result.answer)
            print(report_details(result, store))
            progress = result.diagnostics['property_progress']
            assert progress['source_linked_properties'] == 1 and progress['trace_holds'] == 1
            assert result.usage['calls'] == 5
            print('PASS: 5 fixture calls, one source-linked property, one checked synthetic trace.')
        finally: store.close()

if __name__ == '__main__': asyncio.run(main())
