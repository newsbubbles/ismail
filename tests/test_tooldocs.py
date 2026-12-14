"""Every op as an agent reads it (hq:D-257, Glama TDQS): a description that leads with what the op does, and a
description on every argument, from the op's own Args block or tooldocs.COMMON."""
import asyncio
import inspect

import pytest

from ismail import tooldocs
from ismail.api import OPS

# ismail/stage is the VR Dev's (TEAM.md): its ops get their Args blocks from it, so they are counted, not held, here
OWNED = sorted(n for n in OPS if '/stage/' not in inspect.getsourcefile(inspect.unwrap(OPS[n])).replace('\\', '/'))

# the imperative verbs an op's description may open with; a new verb is added here, a noun or an article never is
VERBS = set('''
add adjust align analyze answer apply arm arpeggiate ask assign attach audition automate bake balance bounce build
buzz call cancel change check claim clear close compare compress connect copy count create cue cut delete describe
detect diff draw duck edit end estimate explain export extract feed fetch find fit fix follow freeze get give grant
group guard hand hear help hold import inspect install join keep label launch learn link list listen load lock log
look loop make map mark master measure merge mix model move mute name note offer open pan paste pause pick pin
place plan play post preview print pull put queue read record release remove rename render repeat replace report
request reset restart restore resume return roll route run save say scale score search seed select send separate
set shift show sketch slice solo speak split start step stop store stream suggest summarize swap switch sync
synthesize take tell test tie time trace transcribe transform transpose trim tune turn undo unpin update upload use
verify vibrate view wait warn watch write zoom
'''.split())


def _first_word(name):
    d = tooldocs.split(OPS[name])[0]
    return d.split(None, 1)[0].strip('.,:;').lower() if d else ''


def test_args_entries_name_real_arguments():
    bad = [f'{n}.{a}' for n, f in OPS.items() for a in tooldocs.split(f)[1]
           if a not in inspect.signature(f).parameters]
    assert not bad, f'Args entries for arguments the op does not take: {bad}'


def test_every_argument_is_described():
    bad = [f'{n}.{a}' for n in OWNED for a, d in tooldocs.params(OPS[n]).items() if not d]
    assert not bad, f'{len(bad)} arguments with no Args entry and no COMMON line: {bad[:40]}'


def test_argument_descriptions_stay_short():
    long_ = [f'{n}.{a} ({len(d)})' for n, f in OPS.items() for a, d in tooldocs.split(f)[1].items() if len(d) > 240]
    assert not long_, f'Args entries over 240 characters (move the detail into the description): {long_}'


def test_descriptions_lead_with_a_verb():
    bad = [f'{n}: {_first_word(n)!r}' for n in OWNED if _first_word(n) not in VERBS]
    assert not bad, f'{len(bad)} descriptions that do not open with what the op does: {bad[:40]}'


def test_the_schema_carries_the_descriptions_and_the_description_drops_the_block():
    from ismail.mcp_server import build
    t = asyncio.run(build(['cmp_sections']).list_tools())[0].to_mcp_tool()
    props = t.inputSchema['properties']
    assert all(props[a].get('description') for a in ('project', 'stem', 'id'))
    assert 'Args:' not in t.description


@pytest.mark.parametrize('doc, want', [
    ('Do it.', ('Do it.', {})),
    ('Do it.\n\nArgs:\n    a: the a.\n    b: the b,\n        on two lines.', ('Do it.', {'a': 'the a.', 'b': 'the b, on two lines.'})),
])
def test_split(doc, want):
    def f(a=None, b=None):
        pass
    f.__doc__ = doc
    assert tooldocs.split(f) == want


def test_hint_lists_name_real_ops_and_no_undoable_edit_is_read_only():
    from ismail.api import MUTATING
    assert not (tooldocs.READ_ONLY | tooldocs.OPEN_WORLD) - set(OPS)
    assert not tooldocs.READ_ONLY & MUTATING


@pytest.mark.parametrize('name, read_only, open_world', [
    ('cmp_sections', True, False), ('track_set', False, False), ('hub_say', False, True), ('chat_read', True, True)])
def test_the_tools_carry_their_hints(name, read_only, open_world):
    from ismail.mcp_server import build
    a = asyncio.run(build([name]).list_tools())[0].to_mcp_tool().annotations
    assert (a.readOnlyHint, a.openWorldHint) == (read_only, open_world)
