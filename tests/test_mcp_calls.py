"""Calls through the MCP server do what the same calls on the ops do: the arguments arrive as given, the ones left
out take their defaults, and a bad call comes back as the op's own error. The rest of the suite calls the ops
directly, so this is what proves the server's wrapper (mcp_server._wrap, with its described arguments) hands
everything through unchanged."""
import asyncio
import re

import pytest
from fastmcp import Client
from fastmcp.exceptions import ToolError

from ismail.api import OPS
from ismail.mcp_server import build

SONG = [
    ('project_new', {'bpm': 120.0, 'length_bars': 4, 'name': 'Twin'}),
    ('track_add', {'name': 'bass', 'instrument': 'preset:pluck'}),
    ('bus_add', {'name': 'verb'}),
    ('notes_write', {'track': 'bass', 'bar': 1, 'notes': '0 A1 0.5; 1.5 A1 0.5; 2.5 C2 0.5', 'repeat': 2}),
    ('track_set', {'track': 'bass', 'volume_db': -3.0, 'pan': 0.2, 'sends': {'verb': -12}}),
    ('notes_read', {'track': 'bass'}),
    ('notes_read', {'track': 'bass', 'bars': [2, 2], 'view': 'grid'}),
    ('undo', {}),
    ('project_info', {}),
]


async def _through(project):
    out = []
    async with Client(build()) as c:
        for name, kw in SONG:
            r = await c.call_tool(name, {'project': str(project), **kw})
            out.append(r.content[0].text)
    return out


def test_a_song_built_through_the_server_matches_the_same_song_built_on_the_ops(tmp_path):
    a, b = tmp_path / 'direct', tmp_path / 'served'
    direct = [OPS[name](str(a), **kw) for name, kw in SONG]
    served = asyncio.run(_through(b))
    def norm(text, p):          # the project's own folder, and the clock time an undo snapshot was taken
        return re.sub(r'\w{3} \w{3} +\d+ [\d:]+ \d{4}', '<time>', text.replace(str(p), '<p>'))
    assert [norm(s, b) for s in served] == [norm(d, a) for d in direct]


async def _call(name, args):
    async with Client(build([name])) as c:
        return await c.call_tool(name, args)


def test_an_unknown_argument_is_refused_by_name(tmp_path):
    with pytest.raises(ToolError, match='nonsense'):
        asyncio.run(_call('project_info', {'project': str(tmp_path), 'nonsense': 1}))


def test_a_missing_required_argument_is_refused(tmp_path):
    with pytest.raises(ToolError, match='track'):
        asyncio.run(_call('track_remove', {'project': str(tmp_path)}))


def test_an_ops_own_error_comes_back_with_its_words(tmp_path):
    OPS['project_new'](str(tmp_path), 120, 4)
    with pytest.raises(ToolError, match="no track 'ghost'|'ghost'"):
        asyncio.run(_call('track_remove', {'project': str(tmp_path), 'track': 'ghost'}))
