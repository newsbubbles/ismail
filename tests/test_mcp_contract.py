"""The MCP contract every client already relies on, pinned: each tool's name, its arguments (type, default, which are
required) and its output schema, with descriptions left out. A docs change can never change what a call takes or
returns; a real signature change shows up here, and the fixture is rewritten on purpose:

    python tests/test_mcp_contract.py --write      (from the repo root)

The fixture was first written from main before hq:D-257's docs pass, so the pass is proven to change only words."""
import asyncio
import json
import os
import sys
from pathlib import Path

import pytest

FIXTURE = Path(__file__).parent / 'fixtures' / 'mcp_contract.json'


def _strip(x):
    if isinstance(x, dict):
        return {k: _strip(v) for k, v in x.items() if k not in ('description', 'title')}
    if isinstance(x, list):
        return [_strip(v) for v in x]
    return x


def contract():
    from ismail.mcp_server import build
    tools = asyncio.run(build().list_tools())
    out = {}
    for t in tools:
        m = t.to_mcp_tool()
        out[m.name] = {'in': _strip(m.inputSchema), 'out': _strip(m.outputSchema)}
    return dict(sorted(out.items()))


def _dump(c):
    return '{\n' + ',\n'.join(f'{json.dumps(k)}: {json.dumps(v, sort_keys=True)}' for k, v in c.items()) + '\n}\n'


def test_every_tool_takes_and_returns_what_it_always_did():
    want = json.loads(FIXTURE.read_text(encoding='utf-8'))
    got = contract()
    assert sorted(got) == sorted(want), (f'tools added: {sorted(set(got) - set(want))}, '
                                         f'removed: {sorted(set(want) - set(got))}')
    changed = [n for n in want if got[n] != want[n]]
    assert not changed, (f'{len(changed)} tools take or return something different: {changed[:20]}. If that is meant, '
                         'rewrite the fixture: python tests/test_mcp_contract.py --write')


@pytest.mark.parametrize('name', ['cmp_sections', 'phone_route', 'track_set', 'stage_status'])
def test_descriptions_ride_on_the_contract_without_changing_it(name):
    from ismail.mcp_server import build
    m = asyncio.run(build([name]).list_tools())[0].to_mcp_tool()
    assert _strip(m.inputSchema) == json.loads(FIXTURE.read_text(encoding='utf-8'))[name]['in']


if __name__ == '__main__':
    if '--write' in sys.argv:
        sys.path.insert(0, os.getcwd())
        FIXTURE.parent.mkdir(exist_ok=True)
        c = contract()
        FIXTURE.write_text(_dump(c), encoding='utf-8')
        print(f'wrote {len(c)} tools to {FIXTURE}')
