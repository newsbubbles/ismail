"""The MCP server that starts each session with the core tools: every op's name in its instructions, ops_find
loading what it lists into that one session, ops_call reaching any op by name, and --tools all as before."""
import asyncio

import pytest
from fastmcp import Client

from ismail import api
from ismail.api_ops import CATEGORIES, CORE, DISCOVERY


def _run(coro):
    return asyncio.run(coro)


def _core():
    from ismail.mcp_server import build
    return build(start=CORE)


def test_core_holds_discovery_and_real_ops():
    assert set(DISCOVERY) <= set(CORE) and set(CORE) <= set(api.OPS) and len(set(CORE)) == len(CORE)
    assert 'ops_call' in CORE and len(CORE) < 40


def test_a_session_starts_with_the_core_tools_and_every_name_in_the_instructions():
    async def go():
        async with Client(_core()) as c:
            # fastmcp 4 has Client.instructions; 3 has them only on the initialize result
            return {t.name for t in await c.list_tools()}, getattr(c, 'instructions', None) or \
                c.initialize_result.instructions
    from ismail.guide import GUIDE
    from ismail.mcp_server import HEAD_MAX
    tools, text = _run(go())
    assert tools == set(CORE)
    head = text[:HEAD_MAX]                                  # all a client that cuts the instructions sees
    named = set()
    for shelf, _, _ in CATEGORIES:
        line = next((x for x in head.split('\n') if x.startswith(f'{shelf}: ')), '')
        for word in line.split(': ', 1)[-1].split():
            p, _, rest = word.partition('{')
            named |= {p + x for x in rest.rstrip('}').split(',')} if rest else {word}
    assert named == set(api.OPS) - set(CORE)
    assert text.endswith(GUIDE) and text.index('\n\n' + GUIDE) < HEAD_MAX


def test_ops_find_loads_what_it_lists_into_that_client_only():
    # each stdio client starts its own server, so another client is another server here. (Two clients on one
    # in-memory server are two sessions on fastmcp 3, but one scope on fastmcp 4, whose stdio and in-memory
    # transports serve a single client; .github/scripts/mcp_handshake.py checks the stdio path itself.)
    async def go():
        async with Client(_core()) as a, Client(_core()) as b:
            out = (await a.call_tool('ops_find', {'need': 'queue a loop live'})).content[0].text
            seen_a = {t.name for t in await a.list_tools()}
            seen_b = {t.name for t in await b.list_tools()}
            with pytest.raises(Exception, match='[Uu]nknown tool'):
                await b.call_tool('live_queue', {'project': 'x'})
            return out, seen_a, seen_b
    out, seen_a, seen_b = _run(go())
    assert 'in your tool list now: live_queue' in out and 'ops_call(op, args)' in out
    assert 'live_queue' in seen_a and seen_b == set(CORE)


def test_ops_find_says_nothing_new_when_it_lists_only_core_tools():
    async def go():
        async with Client(_core()) as c:
            return (await c.call_tool('ops_find', {'role': 'dj'})).content[0].text
    assert 'in your tool list now' not in _run(go())


def test_ops_find_keeps_its_reply_and_its_refusal():
    async def go():
        async with Client(_core()) as c:
            out = (await c.call_tool('ops_find', {'need': 'formant track of a vowel', 'n': 3})).content[0].text
            with pytest.raises(Exception, match='nowhere'):
                await c.call_tool('ops_find', {'category': 'nowhere'})
            return out
    out = _run(go())
    assert out.startswith(api.OPS['ops_find'](need='formant track of a vowel', n=3))


def test_ops_call_reaches_a_tool_that_is_not_listed():
    async def go():
        async with Client(_core()) as c:
            return (await c.call_tool('ops_call', {'op': 'version'})).content[0].text
    assert _run(go()) == api.OPS['version']()


@pytest.mark.parametrize('op', ['nosuch', 'ops_call'])
def test_ops_call_refuses_an_unknown_op_and_itself(op):
    with pytest.raises(api.OpError, match='ops_find'):
        api.OPS['ops_call'](op=op)


def test_ops_call_passes_the_ops_own_refusal():
    with pytest.raises(api.OpError, match=r'bad arguments for version: .*nosuch.* Signature: version\('):
        api.OPS['ops_call'](op='version', args={'nosuch': 1})


def test_the_flag_and_the_setting_pick_the_start(monkeypatch):
    from ismail import mcp_server as M
    built = []
    monkeypatch.setattr(M, 'build', lambda names=None, start=None: built.append((names, start)) or
                        type('Srv', (), {'run': lambda self, **kw: None})())
    monkeypatch.setattr(M.mcp, 'run', lambda **kw: built.append('all'))
    monkeypatch.setattr(M, 'serve_only', lambda names, how: None)   # keeps ops_find's note out of later tests
    monkeypatch.setattr(M, '_setting', lambda key, ap: {'mcp.tools': 'core', 'mcp.max_tools': None}.get(key, []))
    M.main([])
    M.main(['--tools', 'all'])
    M.main(['--shelves', 'live'])                         # a filter serves its ops at start, as before
    assert built[0] == (None, CORE) and built[1] == 'all' and built[2][1] is None and 'live_queue' in built[2][0]
