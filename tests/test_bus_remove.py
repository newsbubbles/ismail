"""bus_remove (Glama's completeness review: no way to remove a bus): refused while a track feeds it, reroute=True
moves those tracks to the master first, undo brings it all back, and the song still renders."""
import pytest

from ismail.api import OPS, OpError


@pytest.fixture
def song(tmp_path):
    p = str(tmp_path)
    OPS['project_new'](p, 120.0, 2)
    OPS['track_add'](p, 'lead', instrument='preset:pluck')
    OPS['track_add'](p, 'pad', instrument='preset:pluck')
    OPS['bus_add'](p, 'verb', fx=[{'type': 'reverb'}])
    OPS['track_set'](p, 'lead', sends={'verb': -12})
    OPS['track_set'](p, 'pad', output='verb')
    OPS['notes_write'](p, 'lead', 1, '0 A3 1')
    return p


def _buses(p):
    from ismail.api import _load
    return _load(p).d


def test_a_fed_bus_is_refused_and_named_with_the_way_out(song):
    with pytest.raises(OpError, match=r"still fed.*pad.*lead.*reroute=True"):
        OPS['bus_remove'](song, 'verb')
    assert 'verb' in _buses(song)['buses']


def test_reroute_moves_outputs_to_the_master_drops_sends_and_deletes_it(song):
    out = OPS['bus_remove'](song, 'verb', reroute=True)
    d = _buses(song)
    assert 'verb' not in d['buses']
    assert d['tracks']['pad']['output'] == 'master' and 'verb' not in d['tracks']['lead'].get('sends', {})
    assert "['pad'] now output to the master" in out and "dropped from ['lead']" in out


def test_undo_restores_the_bus_and_its_routing(song):
    OPS['bus_remove'](song, 'verb', reroute=True)
    OPS['undo'](song)
    d = _buses(song)
    assert 'verb' in d['buses'] and d['tracks']['pad']['output'] == 'verb' and d['tracks']['lead']['sends'] == {'verb': -12}


def test_an_unknown_bus_names_the_buses_there_are(song):
    with pytest.raises(OpError, match=r"no bus 'room'; buses: \['verb'\]"):
        OPS['bus_remove'](song, 'room')


def test_an_unfed_bus_goes_and_the_song_still_renders(song):
    OPS['track_set'](song, 'lead', sends={})
    OPS['track_set'](song, 'pad', output='master')
    assert OPS['bus_remove'](song, 'verb') == "removed bus 'verb'"
    assert 'rendered' in OPS['render'](song, wait='0')
