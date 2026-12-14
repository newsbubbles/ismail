"""track_arp: the arpeggiator in the studio (MIDI parity step 7; live_arp is its live twin, both on the core in arp.py).
A track's held chords, or a step list over its bars, go through the arp at render; write=True writes the result
into the track as plain notes to edit. Registered into api.OPS on import."""
from . import arp as A
from . import midifx as MF
from .api import OpError, op, _load


@op(mutates=True)
def track_arp(project: str, track: str, pattern=None, degrees: list = None, notes: str = None, rate=None,
              octaves: int = None, gate=None, velocity=None, accent: list = None, slide: list = None,
              octave: list = None, cutoff=None, pan=None, transpose: int = None, key: str = None, scale=None,
              restart: str = None, swing: float = None, bars: list = None, write: bool = False,
              off: bool = False) -> str:
    """Set one track's arpeggiator: at render its held chords (the notes written on it) play as steps, or an exact
    step list over bars. Changes the track's arp settings (with write, its notes). The same core and settings as
    live_arp, so a part sounds the same played live and rendered; track_midi_fx shapes notes without stepping them.
    Any subset of settings changes only those; the first call starts with the defaults for the rest. The track's
    notes stay as written (notes_read shows the chords); the render plays the arp in their place within its bars.
    One note source at a time: pattern, degrees or notes. The per-step settings (gate, velocity, accent, slide,
    octave, cutoff, pan) take a number, or a list cycling on its own length; [] clears. After write, outside the
    arp's bars a written lane holds the value the track had at the write (an automation lane is held to the song's
    ends), so a later track_set pan or filter change does not show there until that lane is changed
    (automation_set) or cleared; the reply says which.

    Args:
        track: the track to arpeggiate; it needs an instrument.
        pattern: 'up' (default), 'down', 'updown', 'downup', 'order' (as the notes start, low first in a chord),
            'random', 'chord', or held-note numbers ([1, 3, 2, 4]; 1 = the lowest, 0 = a rest).
        degrees: scale steps above the lowest held note ([0, 2, 4, 7]); needs key and scale.
        notes: an exact step list 'A3 C4 E4 A4 | F3 A3 C4 F4', one bar per '|' group from bars[0], cycling (needs
            bars when the track has no notes).
        rate: beats per step, 1/64 to 4 (default 0.25 = 16ths, 1/3 = 8th triplets).
        octaves: how many octaves up the pattern walks, 1 to 4 (default 1).
        gate: per step: the note's length as a fraction of a step, 0.05 to 4 (default 0.5).
        velocity: per step: 1-127; default each note's own.
        accent: per step: 0/1; 1 plays at velocity 127.
        slide: per step: 0/1; 1 overlaps the next step, so a synth with mono and glide glides.
        octave: per step: octave shift, -3 to 3.
        cutoff: per step: Hz (20 to 20000), written as the instrument's filter.cutoff on a synth or a sampler with
            a filter, else the track's first filter effect.
        pan: per step: -1 to 1, as the track's pan automation over the arp's bars.
        transpose: semitones, -48 to 48 (default 0).
        key: with scale, held notes snap onto the scale; on a step list, key moves it from the key it was given
            with, each note kept on its scale degree.
        scale: a scale name ('minor', 'dorian') or a list of semitones; used with key.
        restart: 'key' (default: each chord starts the pattern again), 'bar' or 'off'.
        swing: how late every second step comes, 0 to 0.5 of a step (default 0).
        bars: [a, b]: the first and last bar it plays; default the bars of the track's notes.
        write: True writes the arp's notes into the track in place of the chords (cutoff and pan as automation) and
            turns the arp off: plain notes to edit (undo brings the chords back).
        off: True turns the arp off and keeps the chords.
    """
    P = _load(project)
    tr = P.track(track)
    bpb = P.bpb
    settings = dict(pattern=pattern, degrees=degrees, notes=notes, rate=rate, octaves=octaves, gate=gate,
                    velocity=velocity, accent=accent, slide=slide, octave=octave, cutoff=cutoff, pan=pan,
                    transpose=transpose, key=key, scale=scale, restart=restart, swing=swing)
    old = tr.get('arp')
    if off:
        if not old:
            raise OpError(f"track {track!r} has no arp; track_arp(project, track, pattern='up') starts one")
        del tr['arp']
        P.save()
        return f"{track}: arp off; the track plays its notes as written ({len(tr.get('notes') or [])} notes)"
    if not (tr.get('instrument')):
        raise OpError(f"track {track!r} has no instrument to play the arp; instrument_set first")
    try:
        cfg, changed = A.configure({k: v for k, v in (old or {}).items() if k != 'bars'}, settings)
    except A.ArpError as e:
        raise OpError(str(e))
    if bars is not None:
        if not (isinstance(bars, (list, tuple)) and len(bars) == 2 and 1 <= int(bars[0]) <= int(bars[1])):
            raise OpError(f"bars=[a, b]: the first and last bar the arp plays, a <= b, from 1 (got {bars!r})")
        cfg['bars'] = [int(bars[0]), int(bars[1])]
        changed.append('bars')
    elif old and old.get('bars'):
        cfg['bars'] = old['bars']
    if cfg.get('notes') is None and not tr.get('notes'):
        raise OpError(f"track {track!r} has no notes to arpeggiate: write the chords to hold (notes_write, e.g. "
                      f"'0 A3,C4,E4 4'), or give a step list with notes='A3 C4 E4 A4 | F3 A3 C4 F4' and bars=[a, b]")
    if cfg.get('notes') is not None and not cfg.get('bars') and not tr.get('notes'):
        raise OpError("a step list on a track with no notes needs bars=[a, b]: where it plays")
    full = dict(A.DEFAULTS, **cfg)
    st, sp = A.track_steps(MF.expand(tr, bpb), full, bpb)      # a track's MIDI effects run before the arp
    L = []
    target = A.cutoff_target(tr)
    if full.get('cutoff') is not None and target is None:
        L.append("cutoff: this voice exposes no filter cutoff (not a synth, no sampler filter, no filter effect on "
                 "the track), so the cutoff steps are not heard; add one with fx_add(..., {'type': 'filter', "
                 "'mode': 'lp', 'cutoff': 2000}) and the steps move it")
    span = f"bars {int(sp[0] // bpb) + 1}-{int((sp[1] - 1e-6) // bpb) + 1}" if sp else "no bars"
    if write:
        if tr.get('midi_fx'):
            raise OpError(f"track {track!r} has MIDI effects that run before the arp ({MF.describe(tr['midi_fx'])}): "
                          f"track_midi_fx(project, {track!r}, write=True) writes them into the chords first, then "
                          f"track_arp(project, {track!r}, write=True) writes the steps")
        had = set(tr.get('automation') or {})
        tr['arp'] = cfg
        ex = A.expand(tr, bpb)
        n_old = len(tr.get('notes') or [])
        tr['notes'] = ex['notes']
        tr['automation'] = ex.get('automation', tr.get('automation', {}))
        del tr['arp']
        P.save()
        moved = [k for k, on in (((target or 'cutoff'), full.get('cutoff') is not None and target),
                                 ('pan', full.get('pan') is not None)) if on]
        return '\n'.join([f"{track}: wrote the arp as {len(st)} steps ({len(ex['notes'])} notes now, {n_old} "
                          f"before) over {span}" + (f"; {', '.join(moved)} written as automation" if moved else '')
                          + ". The arp is off: these are plain notes to edit (undo brings the chords back)"]
                         + A.preview(st, bpb) + L + [
            f"outside {span} the {k} lane holds {A.fmt_num(A._static(tr, k))} (the track's value now): a later "
            f"{'track_set pan' if k == 'pan' else 'filter cutoff'} change does not show there; change the lane with "
            f"automation_set(..., param='{k}', mode='merge') or clear it with automation_clear(..., param='{k}')"
            for k in moved if k not in had and k != 'cutoff'])
    tr['arp'] = cfg
    P.save()
    head = (f"{track}: arp " + ("on" if not old else f"{', '.join(changed) or 'nothing'} changed") +
            f": {A.describe(full)} | {span}, {len(st)} steps")
    return '\n'.join([head] + A.preview(st, bpb) + L +
                     ["the notes stay as written; render plays the arp. write=True makes the steps plain notes"])
