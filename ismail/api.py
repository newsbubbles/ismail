"""Agent-facing operations. Every op takes the project directory first and returns text.

Conventions (repeated in every tool description so an agent never has to guess):
  * bars are 1-indexed; bar ranges [a, b] are inclusive.
  * note times inside a write are beats (quarter notes) relative to the target bar's beat 1, e.g. "0 E2 0.5 100".
  * pitches are names (C4 = 60, F#2, Bb3) or MIDI numbers.
  * audio sources for analysis: 'render' (last render), 'ref' (reference), 'ref:drums|bass|other|vocals' (reference
    stems), 'track:<name>' (last rendered stem of a track), 'sound:<name>' (sound bank), or a file path.
"""
import copy
import glob
import json
import math
import os
import re
import shutil
import time

import numpy as np

from . import analysis as A
from . import audiofile
from . import machine
from . import provenance
from . import settings
from . import sources as sourcesmod
from . import fx as fxmod
from . import rig as rigmod
from . import instruments as inst_mod
from .notation import (fmt_offset, parse_notes, parse_steps, pitch_to_midi, midi_to_name, format_notes, piano_roll, fmt_num,
                       NotationError)
from .presets import PRESETS

OPS = {}
MUTATING = set()
WINDOWS_FILE = 'windows.json'  # renders/: {file relative to renders/: window} for files written by a bars=[a, b] render


class OpError(ValueError):
    """Raised with a message that says what to do next."""


ARG_ALIASES = {'name': 'track', 'track': 'name', 'map': 'mapping', 'stem_map': 'mapping'}


def _alias_args(sig, kw):
    """Accept the names agents reach for: name/track for each other, map for mapping, and bars=[a, b] (inclusive)
    where an op takes span=[a, b) (fractional bars, end exclusive)."""
    params = sig.parameters
    for k in list(kw):
        if k in params:
            continue
        alt = ARG_ALIASES.get(k)
        if alt and alt in params and alt not in kw:
            kw[alt] = kw.pop(k)
        elif k == 'bars' and 'span' in params and 'span' not in kw and isinstance(kw[k], (list, tuple)):
            b = kw.pop(k)
            kw['span'] = [b[0], b[-1] + 1]
    return kw


# the arguments that name a project folder: a bare song name in one is a folder in the songs setting, for every op
# and every way in (MCP, the CLI's -p, a library call); live_load and live_parity resolve their `song` themselves
PROJECT_ARGS = ('project', 'derived_from')


def op(mutates=False):
    def deco(fn):
        import functools
        import inspect
        sig = inspect.signature(fn)
        project_args = [n for n in PROJECT_ARGS if n in sig.parameters]

        @functools.wraps(fn)
        def wrapped(*a, **kw):
            kw = _alias_args(sig, kw)
            try:
                bound = sig.bind(*a, **kw)
            except TypeError as e:
                raise OpError(f"bad arguments for {fn.__name__}: {e}. Signature: {fn.__name__}{sig}")
            bare = [n for n in project_args if settings.is_bare_name(bound.arguments.get(n))]
            if bare:                                 # ledger:M375: 'my_song' is <songs>/my_song, never the cwd's
                new = '' if fn.__name__.startswith('live_') else 'proj'      # a new set's folder is the song's (M376)
                for n in bare:
                    bound.arguments[n] = settings.project_dir(bound.arguments[n], new=new)
                a, kw = bound.args, bound.kwargs
            try:
                return fn(*a, **kw)
            except machine.MachineBusy as e:
                raise OpError(str(e))
        OPS[fn.__name__] = wrapped
        if mutates:
            MUTATING.add(fn.__name__)
        return wrapped
    return deco


BUSY_SAY = ("BUSY: the computer is busy with other work. Say to the person: \"the computer is busy, I'll try again "
            "in a moment\", then call this again in a minute or two (wait='10m' stands in line longer). The "
            "details, for you only: ")
# ledger:M313: an op with no `wait` argument must not be told to pass one; it can stand in line from a shell instead
BUSY_SAY_NO_WAIT = ("BUSY: the computer is busy with other work. Say to the person: \"the computer is busy, I'll try "
                    "again in a moment\", then call this again in a minute or two ({op} has no wait argument; to "
                    "stand in line, run it from a shell as `python -m ismail.machine run --cpu --wait 10m -- python "
                    "-m ismail -p <project> {op} ...`). The details, for you only: ")


def wait_seconds(wait):
    """An op's `wait` argument ('10m', '600s', a bare number is minutes) as seconds; None for '', '0' or 'none'
    (refuse at once when the machine is busy). render, heavy() and track_freeze read it this one way."""
    if wait is None or str(wait).strip() in ('', '0', 'none', 'None'):
        return None
    try:
        return machine.duration_s(wait)
    except ValueError as e:
        raise OpError(f"wait: {e}")


def heavy(kind='cpu'):
    """An op that runs in one of the machine's heavy-job slots (ismail.machine) for its whole length; it refuses
    with the reason when the machine is busy or hot. An op with a `wait` argument ('2m') stands in line that long
    first. Goes under @op()."""
    def deco(fn):
        import functools
        import inspect
        dflt = inspect.signature(fn).parameters.get('wait')
        say = BUSY_SAY if dflt is not None else BUSY_SAY_NO_WAIT.format(op=fn.__name__)

        @functools.wraps(fn)
        def wrapped(*a, **kw):
            proj = str(kw.get('project', a[0] if a else '')).replace(os.sep, '/').rstrip('/')
            wait_s = wait_seconds(kw.get('wait', dflt.default if dflt is not None else None))
            try:
                with machine.slot(kind, f"{fn.__name__} {os.path.basename(proj)}", disk_path=proj or None,
                                  wait=wait_s):
                    return fn(*a, **kw)
            except machine.MachineBusy as e:     # ledger:M181: a newcomer's agent read a CPU table as the answer
                raise machine.MachineBusy(say + str(e))
        return wrapped
    return deco


# ------------------------------------------------------------------ project state

class Project:
    def __init__(self, root):
        self.root = settings.project_dir(root)     # a bare song name: a folder in the songs setting (ledger:M375)
        self.file = os.path.join(self.root, 'project.json')
        if not os.path.exists(self.file):
            bare = (f" (a bare song name is a folder in the songs folder, {settings.get('songs')}: "
                    f"config_get('songs'); a path with a folder in it, './{root}', is taken from the working folder)"
                    if settings.is_bare_name(root) else '')
            raise OpError(f"no project at {self.root}{bare}; create one with project_new(project='{root}', bpm=..., "
                          f"length_bars=...)")
        with open(self.file, encoding='utf8') as f:
            self.d = json.load(f)

    @property
    def bpb(self):
        return self.d.get('beats_per_bar', 4)

    def bar_to_beat(self, bar):
        return (bar - 1) * self.bpb

    def track(self, name):
        if name not in self.d['tracks']:
            raise OpError(f"no track {name!r}; tracks: {list(self.d['tracks']) or 'none'} (track_add to create)")
        return self.d['tracks'][name]

    def save(self, snapshot=True):
        if snapshot and os.path.exists(self.file):
            hd = os.path.join(self.root, 'history')
            os.makedirs(hd, exist_ok=True)
            shutil.copy(self.file, os.path.join(hd, f"{time.time():.3f}.json"))
            old = sorted(glob.glob(os.path.join(hd, '*.json')))
            for f in old[:-100]:
                os.remove(f)
        tmp = self.file + '.tmp'
        with open(tmp, 'w', encoding='utf8') as f:
            json.dump(self.d, f, indent=1)
        os.replace(tmp, self.file)

    def grid(self, bpm=None, offset_sec=None):
        return A.Grid(bpm or self.d['bpm'], self.d.get('offset_sec', 0.0) if offset_sec is None else offset_sec, self.bpb)

    def render_window(self, path):
        """None if `path` is not a windowed render, else {'bars': [a, b], 'start_sec': song time of the file's t=0}."""
        rd = os.path.join(self.root, 'renders')
        try:
            rel = os.path.relpath(os.path.abspath(path), rd).replace(os.sep, '/')
            with open(os.path.join(rd, WINDOWS_FILE), encoding='utf8') as f:
                w = json.load(f)
            if rel.lower().endswith('.flac') and rel not in w:     # song_compress made it from the .wav (M221)
                rel = rel[:-5] + '.wav'
            return w.get(rel)
        except (OSError, ValueError):
            return None

    def source(self, src, bars=None, span=None):
        """(path, grid) for an analysis source. A windowed render gets a grid shifted by where its file starts, so
        song bar numbers land on the right samples; bars [a, b] (inclusive) or span [a, b) (fractional) outside the
        window raise."""
        path = self.resolve_audio(src)
        g = self.grid()
        w = self.render_window(path)
        if not w:
            return path, g
        w0, w1 = w['bars']
        asked = ([(bars[0], bars[1] + 1, f"bars {list(bars)}")] if bars else []) +                 ([(span[0], span[1], f"span {list(span)}")] if span else [])
        for lo, hi, shown in asked:
            if lo < w0 or hi > w1 + 1:
                raise OpError(f"{shown} is outside {src!r}, which holds only bars {w0}-{w1} (render(bars=[{w0}, {w1}]));"
                              f" pick bars inside that window, or render those bars / the full song first")
        return path, A.Grid(g.bpm, g.offset - w['start_sec'], g.bpb)

    def auto_source(self, src):
        """None means: the reference if the project has one, else your latest render."""
        if src:
            return src
        return 'ref' if (self.d.get('reference') or {}).get('file') else 'render'

    def resolve_audio(self, src):
        src = self.auto_source(src)
        ref = self.d.get('reference') or {}
        if src == 'render':
            p = audiofile.find(os.path.join(self.root, 'renders', 'latest.wav'))
            if not os.path.exists(p):
                raise OpError("nothing rendered yet; call render first")
            return p
        if src == 'ref':
            if not ref.get('file'):
                raise OpError("project has no reference track. To analyse your own audio pass source='render' (the mix) "
                              "or source='track:<name>' (after render(stems=True)); to compare against a recording, "
                              "set one with project_set(reference='path/to.wav')")
            return ref['file']
        if src.startswith('ref:'):
            if not ref.get('file'):
                raise OpError(f"project has no reference track, so there is no {src!r}. For your own parts pass "
                              f"source='track:<name>' (after render(stems=True)) or 'render' (the mix)")
            stem = src[4:]
            sd = ref.get('stems_dir')
            if not sd:
                raise OpError("reference has no stems yet; run separate(source='ref') first")
            p = audiofile.find(os.path.join(sd, stem + '.wav'))
            if not os.path.exists(p):
                raise OpError(f"no reference stem {stem!r}; have: {list(audiofile.listing(sd))}")
            return p
        if src.startswith('track:'):
            p = audiofile.find(os.path.join(self.root, 'renders', 'stems', src[6:] + '.wav'))
            if not os.path.exists(p):
                raise OpError(f"no rendered stem for track {src[6:]!r}; render(stems=True) first")
            return p
        if src.startswith('sound:'):
            meta = self.d.get('sounds', {}).get(src[6:])
            if not meta:
                raise OpError(f"no sound {src[6:]!r}; sound_list to see the bank")
            return os.path.join(self.root, meta['file'])
        p = audiofile.find(src if os.path.isabs(src) else os.path.join(self.root, src))
        if not os.path.exists(p):
            raise OpError(f"audio source {src!r} not found. Use render | ref | ref:<stem> | track:<name> | sound:<name> | a path")
        return p


def _load(project):
    return Project(project)


def _span_bars(notes_rel, bpb):
    end = max((n[0] + n[2] for n in notes_rel), default=bpb)
    return max(1, math.ceil(end / bpb - 1e-9))


def _clear(tr, b0, b1):
    """Remove notes starting in [b0, b1) beats."""
    before = len(tr['notes'])
    tr['notes'] = [n for n in tr['notes'] if not (b0 <= n[0] < b1)]
    return before - len(tr['notes'])


def _resolve_instrument(spec, P=None):
    """dict | 'preset:<name>' | 'track:<name>' (a copy of that track's instrument; needs the project)."""
    if isinstance(spec, str) and spec.startswith('track:'):
        if P is None:
            raise OpError("'track:<name>' instruments need a project context")
        inst = P.track(spec[6:]).get('instrument')
        if not inst:
            raise OpError(f"track {spec[6:]!r} has no instrument")
        return copy.deepcopy(inst)
    if isinstance(spec, str):
        if spec.startswith('preset:'):
            spec = spec[7:]
        if spec not in PRESETS:
            raise OpError(f"unknown preset {spec!r}; presets: {', '.join(PRESETS)}")
        return copy.deepcopy(PRESETS[spec])
    try:
        inst_mod.normalize(spec)
    except inst_mod.InstrumentError as e:
        raise OpError(f"instrument invalid: {e}")
    _check_voices(spec, P)
    return spec


def _check_voices(spec, P):
    """Fail at edit time, not render time, when a code instrument names a voice that does not exist."""
    from . import voices
    if not isinstance(spec, dict):
        return
    if spec.get('type') == 'code' and spec.get('voice'):
        try:
            mod = voices.load(spec['voice'], P.root if P else None)
            # fn 'voice' (the old help text's default) on a performer voice plays it with perform, as a missing fn does
            if spec.get('fn') not in (None, 'voice') or not callable(getattr(mod, 'perform', None)):
                voices.function(spec['voice'], spec.get('fn', 'voice'), P.root if P else None)
        except voices.VoiceError as e:
            raise OpError(f"instrument invalid: {e}")
    for v in (spec.get('map') or {}).values():
        _check_voices(v, P)


# ------------------------------------------------------------------ project ops

@op()
def project_new(project: str, bpm: float, length_bars: int, name: str = None, beats_per_bar: int = 4,
                offset_sec: float = 0.0, reference: str = None, objective: str = None,
                derived_from: str = None, master_limiter: bool = True) -> str:
    """Create a new song project (project.json and a sounds/ folder); refuses when one is already there. A bare song
    name ('my_song') makes it in the songs folder (config_get('songs')), as <songs>/my_song/proj, the song layout with
    build.py beside proj/ (every op opens a bare name there, or in the song's own folder for an older song with
    project.json there); a path ('./my_song', 'D:/elsewhere/my_song') is taken as given. project_set changes these
    settings later.

    Args:
        bpm: tempo in quarter-note beats per minute.
        length_bars: song length in bars.
        name: display name (and mp3 title tag); default the song folder's name.
        beats_per_bar: beats per bar (default 4).
        offset_sec: time of bar 1 in seconds; match a reference's grid with analyze_grid.
        reference: an audio file this song is measured against (project_set(reference=) says more).
        objective: what this piece is for, in the person's words ("keep a listener asleep for 3 hours"); see
            project_set.
        derived_from: the project this one is a version of; its objectives and lineage carry over (intent provenance).
        master_limiter: start the master chain with a safety limiter (-0.3 dB); False for a build that writes its own
            master chain, so the default does not sit ahead of it.
    """
    root = os.path.abspath(project)
    if os.path.exists(os.path.join(root, 'project.json')):
        raise OpError(f"project already exists at {root}; use project_info / project_set")
    os.makedirs(os.path.join(root, 'sounds'), exist_ok=True)
    d = {"version": 1, "name": name or settings.song_name(root), "bpm": bpm, "beats_per_bar": beats_per_bar,
         "sr": 44100, "offset_sec": offset_sec, "length_bars": length_bars, "tail_sec": 2.0,
         "tracks": {}, "buses": {}, "master": {"fx": [{"type": "limiter", "ceiling_db": -0.3, "gain_db": 0.0}] if master_limiter else [],
                    "volume_db": 0.0},
         "sounds": {}, "reference": None}
    if reference:
        d['reference'] = {"file": os.path.abspath(reference)}
    if derived_from:
        src = os.path.join(os.path.abspath(derived_from), 'project.json')
        if not os.path.exists(src):
            raise OpError(f"derived_from {derived_from!r} has no project.json; give the folder of the project this "
                          f"one is a version of")
        with open(src, encoding='utf8') as f:
            parent = json.load(f)
        d['lineage'] = [{"project": os.path.abspath(derived_from), "name": parent.get('name'),
                         "objectives": parent.get('objectives', [])}] + parent.get('lineage', [])
    if objective:
        d['objectives'] = [_objective(objective, 'user')]
    with open(os.path.join(root, 'project.json'), 'w', encoding='utf8') as f:
        json.dump(d, f, indent=1)
    out = f"created project {d['name']} at {root}: {bpm} BPM, {length_bars} bars, bar 1 at {offset_sec}s"
    if reference:
        from . import replies
        out += '\n' + '\n'.join(replies.reference_next())
    return out


@op()
def project_info(project: str) -> str:
    """Show a summary of the whole project: grid, objective and lineage, reference, tracks (instrument, note count, bars
    used, mixer, fx, flags), buses, master, sounds and sources. Reads only; notes_read and instrument_show give one
    track's detail."""
    P = _load(project)
    d = P.d
    L = [f"{d['name']}: {d['bpm']} BPM, {d['beats_per_bar']}/4, {d['length_bars']} bars, bar 1 at {d['offset_sec']}s, "
         f"song {(d['length_bars'] * d['beats_per_bar'] * 60 / d['bpm'] + d['offset_sec']):.1f}s"]
    if d.get('objectives'):
        o = d['objectives'][-1]
        L.append(f"objective: {o['text']!r} (by {o['by']}, {o['date'][:10]})"
                 + (f"; {len(d['objectives']) - 1} earlier" if len(d['objectives']) > 1 else ''))
    else:
        L.append("objective: none stated (project_set(objective=...) in the person's words: what is this piece for?)")
    for anc in d.get('lineage', [])[:3]:
        last = (anc.get('objectives') or [{}])[-1].get('text')
        L.append(f"derived from {anc.get('name')}" + (f", whose objective was {last!r}" if last else ''))
    if d.get('listen_pref'):
        L.append(f"how they hear drafts (listen_pref): {d['listen_pref']!r}")
    if d.get('reference'):
        L.append(f"reference: {d['reference'].get('file')}" + (f" (stems: {d['reference']['stems_dir']})" if d['reference'].get('stems_dir') else ''))
    L.append(f"tracks ({len(d['tracks'])}):")
    for name, tr in d['tracks'].items():
        ns = tr.get('notes', [])
        inst = tr.get('instrument') or {}
        bars_used = sorted({int(n[0] // P.bpb) + 1 for n in ns})
        flags = ' '.join(f for f, on in (('MUTE', tr.get('mute')), ('SOLO', tr.get('solo')),
                                          ('MIDI FX (track_midi_fx: the render plays the processed notes)',
                                           tr.get('midi_fx')),
                                          ('ARP (track_arp: the render plays its steps)', tr.get('arp'))) if on)
        fxs = ', '.join(f"{i}:{f['type']}" for i, f in enumerate(tr.get('fx', [])))
        L.append(f"  {name:<14} {inst.get('type', 'audio'):<8} {len(ns):>4} notes bars {_ranges(bars_used) or '-'}"
                 f" | vol {tr.get('volume_db', 0):+.1f} pan {tr.get('pan', 0):+.2f} -> {tr.get('output', 'master')}"
                 + (f" sends {tr['sends']}" if tr.get('sends') else '') + (f" | fx [{fxs}]" if fxs else '')
                 + (f" | auto {list(tr['automation'])}" if tr.get('automation') else '')
                 + (f" | offset {tr['offset_ms']:+g} ms" if tr.get('offset_ms') else '')
                 + (f" | {sum(1 for n in ns if len(n) > 4 and n[4])} notes nudged" if any(len(n) > 4 and n[4] for n in ns) else '')
                 + (f" | {len(tr['audio'])} audio clips" if tr.get('audio') else '') + (f" {flags}" if flags else ''))
    for b, bus in d.get('buses', {}).items():
        L.append(f"bus {b}: fx [{', '.join(f['type'] for f in bus.get('fx', []))}] vol {bus.get('volume_db', 0):+.1f}")
    L.append(f"master: fx [{', '.join(f['type'] for f in d['master'].get('fx', []))}] vol {d['master'].get('volume_db', 0):+.1f}")
    if d.get('sounds'):
        L.append(f"sounds: {', '.join(d['sounds'])}")
    L += provenance.summary(d, P.root)[0]
    L += sourcesmod.summary(P.root, d)[0]
    return '\n'.join(L)


def _objective(text, by):
    return {"text": text.strip(), "by": by, "date": time.strftime('%Y-%m-%dT%H:%M:%S')}


def _ranges(xs):
    if not xs:
        return ''
    out = []
    a = b = xs[0]
    for x in xs[1:]:
        if x == b + 1:
            b = x
        else:
            out.append(f"{a}-{b}" if a != b else str(a))
            a = b = x
    out.append(f"{a}-{b}" if a != b else str(a))
    return ','.join(out)


@op(mutates=True)
def project_set(project: str, bpm: float = None, length_bars: int = None, offset_sec: float = None,
                reference: str = None, tail_sec: float = None, name: str = None, reference_stems: str = None,
                objective: str = None, objective_by: str = 'user', artist: str = None,
                listen_pref: str = None) -> str:
    """Change project settings (tempo, length, bar 1, the reference, the objective, the artist tag, how they hear
    drafts); only the arguments given change. Reach for it when a reference arrives, even partway through a song, as a
    target or as inspiration. Earlier objectives are kept as history; project_info shows the current one, and every
    version made from this one carries them (derived_from).

    Args:
        bpm: tempo; notes keep their beats, so the song gets faster or slower.
        length_bars: song length in bars.
        offset_sec: time of bar 1 in seconds (analyze_grid and align measure it).
        reference: the recording this song is measured against, to match it or as inspiration; the reply says what to
            run next.
        tail_sec: seconds rendered after the last bar, for reverb and release tails (new projects: 2).
        name: display name, also the title tag of render's mp3s.
        reference_stems: a folder of already-separated stems (drums.wav, bass.wav, ...) for the reference; set reference
            first.
        objective: what the piece is for, in the words of whoever set it: a sleep set's "stay asleep", a cover's "sound
            like the 1970 record".
        objective_by: who set the objective (default 'user', the person).
        artist: the artist tag render writes into its mp3s (default 'ismail'); '' writes none, for a copy whose artist
            is added later, by hand.
        listen_pref: their standing choice of how they hear a draft, in their words ("send every draft to my phone");
            render's and sketch's "hear it" block follows it. '' clears it.
    """
    P = _load(project)
    ch = []
    for k, v in (('bpm', bpm), ('length_bars', length_bars), ('offset_sec', offset_sec), ('tail_sec', tail_sec),
                 ('name', name), ('artist', artist)):
        if v is not None:
            P.d[k] = v
            ch.append(f"{k}={v}")
    if reference is not None:
        p = os.path.abspath(reference)
        if not os.path.exists(p):
            raise OpError(f"reference file {reference!r} not found")
        P.d['reference'] = dict(P.d.get('reference') or {}, file=p)
        ch.append(f"reference={p}")
    if objective is not None:
        if not objective.strip():
            raise OpError("objective: say what the piece is for, in the person's words")
        P.d.setdefault('objectives', []).append(_objective(objective, objective_by))
        ch.append(f"objective={objective!r} (by {objective_by})")
    if reference_stems is not None:
        if not P.d.get('reference'):
            raise OpError("set reference first")
        P.d['reference']['stems_dir'] = os.path.abspath(reference_stems)
        ch.append(f"reference_stems={reference_stems}")
    if listen_pref is not None:
        if str(listen_pref).strip():
            P.d['listen_pref'] = str(listen_pref).strip()
            ch.append(f"listen_pref={P.d['listen_pref']!r}")
        else:
            P.d.pop('listen_pref', None)
            ch.append("listen_pref cleared")
    P.save()
    out = "set " + (', '.join(ch) if ch else 'nothing')
    if reference is not None:
        from . import replies
        out += '\n' + '\n'.join(replies.reference_next())
    return out


@op(mutates=True)
def undo(project: str, steps: int = 1) -> str:
    """Restore the project to its state `steps` mutations ago (every mutating op snapshots project.json first; the last
    100 are kept). Only project.json goes back: sounds and renders stay. The snapshots it steps back over are used up,
    so an undo cannot be redone.

    Args:
        steps: how many mutations to go back (default 1).
    """
    P = _load(project)
    hd = os.path.join(P.root, 'history')
    snaps = sorted(glob.glob(os.path.join(hd, '*.json')))
    if len(snaps) < steps:
        raise OpError(f"only {len(snaps)} snapshots available")
    target = snaps[-steps]
    shutil.copy(target, P.file)
    for s in snaps[-steps:]:
        os.remove(s)
    return f"restored snapshot from {time.ctime(float(os.path.basename(target)[:-5]))}"


# ------------------------------------------------------------------ tracks

@op(mutates=True)
def track_add(project: str, name: str, instrument=None, volume_db: float = 0.0, pan: float = 0.0,
              output: str = 'master') -> str:
    """Add a track to the project. track_set and instrument_set change an existing one.

    Args:
        name: the new track's name, unique in the project.
        instrument: a dict (instrument_help), 'preset:<name>' (presets_list), 'track:<name>' (a copy of that track's),
            or None for an audio-only track.
        volume_db: fader level in dB (0 = unity).
        pan: stereo position, -1 left to 1 right.
        output: where the track goes: 'master' (default) or a bus name (bus_add first).
    """
    P = _load(project)
    if name in P.d['tracks']:
        raise OpError(f"track {name!r} exists; use track_set / instrument_set")
    inst = _resolve_instrument(instrument, P) if instrument is not None else None
    P.d['tracks'][name] = {"instrument": inst, "notes": [], "fx": [], "volume_db": volume_db, "pan": pan,
                           "mute": False, "solo": False, "output": output, "sends": {}, "automation": {}, "audio": []}
    P.save()
    return f"added track {name!r} ({inst['type'] if inst else 'audio'})"


@op(mutates=True)
def track_set(project: str, track: str, volume_db: float = None, pan: float = None, mute: bool = None,
              solo: bool = None, output: str = None, sends: dict = None, rename: str = None,
              offset_ms: float = None) -> str:
    """Set one track's mixer settings: level, pan, mute, solo, output, sends, name and timing offset; only the arguments
    given change. Notes keep their beats under offset_ms (notes_read shows them on the grid); automation stays on the
    song's time. instrument_set changes the sound; notes_transform(offset_ms=) nudges single notes.

    Args:
        track: the track to change.
        volume_db: fader level in dB (0 = unity).
        pan: stereo position, -1 left to 1 right.
        mute: True silences the track; False plays it again.
        solo: True plays only soloed tracks; False lifts it.
        output: where the track goes: 'master' or a bus name (bus_add first).
        sends: {bus: level_db}; replaces all sends, {} removes them.
        rename: a new name; fx that name the track (sidechain, source, modulator, notes_from) and the stem map follow.
        offset_ms: move every sound of the track (notes and audio clips) off its beat, negative = earlier (-35 for a
            part whose attacks come late); at most 2000; 0 removes it.
    """
    P = _load(project)
    tr = P.track(track)
    if offset_ms is not None:
        from .notation import MAX_OFFSET_MS
        if abs(offset_ms) > MAX_OFFSET_MS:
            raise OpError(f"offset_ms {offset_ms:g}: at most {MAX_OFFSET_MS:g} ms either way; a larger move is a "
                          f"different start (notes_transform shift_beats)")
        if offset_ms:
            tr['offset_ms'] = float(offset_ms)
        else:
            tr.pop('offset_ms', None)
    for k, v in (('volume_db', volume_db), ('pan', pan), ('mute', mute), ('solo', solo), ('output', output),
                 ('sends', sends)):
        if v is not None:
            tr[k] = v
    if output and output != 'master' and output not in P.d['buses']:
        raise OpError(f"no bus {output!r}; bus_add first. buses: {list(P.d['buses'])}")
    for b in (sends or {}):
        if b not in P.d['buses']:
            raise OpError(f"no bus {b!r}; bus_add first. buses: {list(P.d['buses'])}")
    if rename:
        if rename in P.d['tracks']:
            raise OpError(f"a track named {rename!r} already exists")
        P.d['tracks'] = {(rename if k == track else k): v for k, v in P.d['tracks'].items()}
        # keep every reference to the old name valid
        sm = P.d.get('stem_map') or {}
        if track in sm:
            sm[rename] = sm.pop(track)
        for tr in P.d['tracks'].values():
            for f in tr.get('fx', []):
                for key in ('sidechain', 'source', 'modulator', 'notes_from'):
                    if f.get(key) == track:
                        f[key] = rename
    P.save()
    return f"updated track {track!r}"


@op(mutates=True)
def track_remove(project: str, track: str) -> str:
    """Delete one track with its notes, fx, automation and audio clips; undo restores it. Fx on other tracks that name
    it (a sidechain, a duck source, notes_from) are not changed: fx_set or fx_remove them. track_set(mute=True) silences
    a track without deleting it.

    Args:
        track: the track to delete.
    """
    P = _load(project)
    P.track(track)
    del P.d['tracks'][track]
    P.save()
    return f"removed track {track!r}"


@op(mutates=True)
def bus_add(project: str, name: str, fx: list = None, volume_db: float = 0.0) -> str:
    """Add an effect-return bus (e.g. reverb) to the project. Route with track_set(sends={name: -12}) or
    track_set(output=name); fx_add(target='bus:<name>') adds effects later.

    Args:
        name: the bus name, unique among buses.
        fx: its effect chain, a list of fx dicts as fx_add takes (fx_help); default empty.
        volume_db: the bus fader in dB (0 = unity).
    """
    P = _load(project)
    if name in P.d['buses']:
        raise OpError(f"bus {name!r} exists; use fx_add/fx_set with target='bus:{name}'")
    for f in fx or []:
        try:
            fxmod.normalize(f)
        except fxmod.FxError as e:
            raise OpError(str(e))
    P.d['buses'][name] = {"fx": list(fx or []), "volume_db": volume_db}
    P.save()
    return f"added bus {name!r}"


@op(mutates=True)
def bus_remove(project: str, name: str, reroute: bool = False) -> str:
    """Delete one bus with its fx chain, fader and automation; undo restores it. Refused while a track still outputs
    or sends to it, naming those tracks, unless reroute=True. Reach for it to drop a return or group bus you no longer
    use. bus_add makes one, track_set(output=, sends=) changes what feeds it, and track_remove deletes a track.

    Args:
        name: the bus to delete (project_info lists the buses).
        reroute: True first moves every track that outputs to it to the master and drops every send to it.
    """
    P = _load(project)
    if name not in P.d.get('buses', {}):
        raise OpError(f"no bus {name!r}; buses: {list(P.d.get('buses', {})) or 'none'}")
    outs = [t for t, tr in P.d['tracks'].items() if tr.get('output') == name]
    sends = [t for t, tr in P.d['tracks'].items() if name in (tr.get('sends') or {})]
    if (outs or sends) and not reroute:
        raise OpError(f"bus {name!r} is still fed: " + '; '.join(x for x in (
            f"output of {outs} (track_set(output='master'))" if outs else '',
            f"sends from {sends} (track_set(sends=...) without it)" if sends else '') if x)
            + ". Or bus_remove(reroute=True) does both, then deletes it")
    for t in outs:
        P.d['tracks'][t]['output'] = 'master'
    for t in sends:
        del P.d['tracks'][t]['sends'][name]
    del P.d['buses'][name]
    P.save()
    return f"removed bus {name!r}" + (f"; {outs} now output to the master" if outs else '') + \
        (f"; sends to it dropped from {sends}" if sends else '')


# ------------------------------------------------------------------ instruments

@op()
def guide(project: str = None, first_answer: str = None, new_person: bool = False) -> str:
    """Read this first: how to use this DAW as an agent (workflow, conventions, which tool for which question). For a
    person who has made nothing with ismail yet it opens with how to run their first session.

    Args:
        project: the song being made, once it has a folder (a guest's words are kept beside it).
        first_answer: the person's first answer, verbatim; the reply is then only which words to use with them from now
            on (musician, when they name an instrument they play, a style they trained in or reading music; else plain
            words).
        new_person: True when the person is new to ismail on a machine where someone else made songs ("I'm new", a
            friend at the owner's computer): their first session opens, and keeping their sketch marks nothing for the
            owner.
    """
    from .guide import GUIDE, FIRST_SESSION, PLAIN_STEPS, vocabulary_text
    from . import sketch as SK
    if first_answer is not None:
        from .guide import vocabulary
        kind, said, _ = vocabulary(first_answer)
        SK.remember_words(kind, said, project)
        return vocabulary_text(first_answer)
    if new_person or SK.is_new(project):
        own = ("\n\nThis machine has an owner: this person's words and lexicon are kept apart from theirs, beside "
               "the new song. Pass project= to guide(first_answer=...) and to every lexicon op once the song has a "
               "folder." if not SK.is_new() else '')
        return FIRST_SESSION.format(marker=SK.marker_path(), showcase=SK.showcase_text(),
                                    plain_steps=PLAIN_STEPS) + own + '\n\n' + GUIDE + _where_text()
    return ("Someone new to ismail at this computer (they say so, or have never made a song with it)? "
            "guide(new_person=True) opens with their first session.\n\n" + GUIDE + _where_text())


def _where_text():
    """The guide's last lines: the songs folder this ismail uses, where the playbook is, and files an older install
    left beside the package."""
    from .handoffs import SONGS, old_songs
    L = [f"\n\nWHERE\n- Songs folder: {SONGS} (songs/<slug>/ above means a folder in it; config_set('songs', "
         "<folder>) moves it, after a restart)."
         "\n- The playbook (the method and its rules): the playbook op, or playbook(page='live') for a reference page "
         "it names. Skip it if you loaded the ismail skill already."]
    old = old_songs()
    if old:
        L.append(f"\n- An older ismail kept its own files in {old}, inside the Python install, where an update can "
                 f"remove them. Tell the person, and with their yes move what is there into {SONGS}.")
    return ''.join(L)


def _install_info(pkg_dir=None):
    """(version, kind, where, git): kind is 'checkout' (a git clone or worktree of the repository) or 'release' (an
    installed package, from PyPI or a wheel); git is 'branch @ commit' for a checkout, else None."""
    import subprocess
    from importlib.metadata import PackageNotFoundError, version as _v
    from pathlib import Path
    pkg = Path(pkg_dir) if pkg_dir else Path(__file__).resolve().parent
    root = pkg.parent
    ver = None
    pp = root / 'pyproject.toml'
    if (root / '.git').exists() and pp.is_file():
        m = re.search(r'^version = "([^"]+)"', pp.read_text(encoding='utf-8'), re.M)
        ver = m.group(1) if m else None
        git = None
        try:
            out = [subprocess.run(['git', '-C', str(root)] + a, capture_output=True, text=True, timeout=10).stdout.strip()
                   for a in (['rev-parse', '--abbrev-ref', 'HEAD'], ['rev-parse', '--short', 'HEAD'])]
            if out[1]:
                git = f'{out[0]} @ {out[1]}'
        except (OSError, subprocess.SubprocessError):
            pass
        return ver or '?', 'checkout', str(root), git
    try:
        ver = _v('ismail')
    except PackageNotFoundError:
        ver = '?'
    return ver, 'release', str(pkg), None


@op()
def version() -> str:
    """Show which ismail this is: its version, and whether it runs from a source checkout (a clone of the repository:
    the code is right there, at main or a branch) or from an installed release (PyPI, the Claude Code or Codex plugin:
    read-only, never edit it). Reach for it before changing or reporting a problem in ismail itself, and when the person
    asks what version they have. development.md, "Starting from an installed ismail", says what to do next."""
    ver, kind, where, git = _install_info()
    L = [f'ismail {ver}']
    if kind == 'checkout':
        L.append(f'source checkout: {where}' + (f' ({git})' if git else ''))
        L.append('changes go on a branch here (development.md); main may be ahead of the latest release')
    else:
        L.append(f'installed release: {where} (read-only: a package cache, never edit it)')
        L.append(f'its source is the GitHub tag v{ver}: git clone --branch v{ver} https://github.com/newsbubbles/ismail')
        L.append('to change ismail, clone the repository and work from main (development.md, "Starting from an '
                 'installed ismail"); first check CHANGELOG.md "Unreleased" on main: the fix may already be there')
    return '\n'.join(L)


@op()
def playbook(page: str = None) -> str:
    """Show the playbook: how to make music with ismail, its method and its rules (the ismail skill, the same text as
    skills/ismail/SKILL.md in a clone). Read it before making anything if you did not load the ismail skill. To keep it
    loaded as a skill: python -m ismail.playbook export <skills folder>.

    Args:
        page: one of its reference pages by name ('live', 'mastering', 'recreate', ...), when the playbook names one;
            default the main page; a wrong name lists them.
    """
    from . import playbook as PB
    try:
        return PB.read(page)
    except LookupError as e:
        raise OpError(str(e))


@op()
@heavy()
def sketch(project: str, brief: str, base: str = None, n: int = None, styles: list = None, key: str = None,
           bpm: float = None, bars: int = None, progression: str | list = None, seed: int = 0,
           background: bool = True, wait: str = '2m') -> str:
    """Make a new song's first sound in one call: short sketches on the showcase voices, each a project in
    <project>/sketches/<letter>-<label>/, rendered to mp3 (wav without ffmpeg). Three readings of the brief come back
    (as asked, sparser, busier); a brief naming no genre or instrument gets three contrasting styles (piano, chamber,
    band). Whatever has no voice yet is named first in the reply ("asked for Rhodes: ... grand_piano plays its part"):
    tell the person. Every sketch is mixed (the tune sits 4-6 LU over the rest: it rises at most 8 dB and the other
    parts come down for the rest, and the reply gives the level measured in the final mix) and mastered for its style.
    Versions are numbered across rounds (a next round's first is version 4 after three), so every number names one
    sketch; a next round's reply names the version to play as "before".

    The reply opens with SAY TO THE PERSON, written for them: read it out as it is. Play each to the person, ask which
    is closest or what each is missing, then sketch_keep(project, '<version>'). For a person on plain words it is
    different: play version 1 at once (the rest are spares), offer the 2 or 3 everyday-word choices in SAY TO THE PERSON
    plus "or tell me anything", and play each change new version first. The first sketch comes back as soon as it is
    rendered and the others render in the background: play the first while they land, and sketch_wait(project) says when
    they are ready.

    Args:
        brief: the person's words. A tempo ('90 BPM'), a key ('A minor'), a genre (trip-hop, house, jazz, rock, ambient,
            a hymn ...), gentle or soft words, instruments and a form (intro, groove, breakdown, fade) shape it.
        base: a version number or letter, for the next round: that sketch's tune and chords, changed only as the brief
            says ("slower, no guitar, add a pad"), then with the change taken further.
        n: how many sketches, 1 to 4 (default 3, or 2 with base).
        styles: force fixed styles instead of reading the brief: one to four of piano, chamber, band (a list, or 'piano,
            band').
        key: a key that overrides the brief's, e.g. 'A minor'.
        bpm: a tempo that overrides the brief's.
        bars: each sketch's length in bars; default 4 per section of the form (a next round keeps the base's).
        progression: chords that override the brief's: roman numerals ('i VI III VII') or chord names.
        seed: a number that varies the written parts; another seed gives other tunes for the same brief.
        background: True (default) returns once the first is rendered and renders the rest in the background; False
            waits for all.
        wait: when the machine is busy, stand in line this long ('2m' default, '0' refuses at once). A bare number is
            minutes: wait='10' is ten minutes; for seconds write wait='600s'.
    """
    import sys
    from . import sketch as SK
    from . import voices as V
    root = os.path.abspath(project)
    sd = os.path.join(root, 'sketches')
    have = sorted(f for f in os.listdir(sd) if os.path.isdir(os.path.join(sd, f))) if os.path.isdir(sd) else []
    if not have:
        SK.adopt_pending(root)                       # ledger:M175: a new person's words move into their song
    n = n or (2 if base else 3)
    if not 1 <= n <= 4:
        raise OpError("n: 1 to 4 sketches")
    try:
        if styles:
            if isinstance(styles, str):
                styles = [x for x in re.split(r'[\s,]+', styles) if x]
            bad = [x for x in styles if x not in SK.STYLES]
            if bad or not 1 <= len(styles) <= 4:
                raise OpError(f"styles: one to four of {', '.join(SK.STYLES)} (got {styles})")
            todo, said = [], []
            for st in styles:
                spec = SK.style_spec(st)
                got = SK.read_brief(brief)
                spec.update({'key': key or got['key'], 'bpm': bpm or got['bpm'], 'form': got['form'],
                             **{k: got[k] for k in SK.BRIEF_FEEL}})
                todo.append((st, spec))
        else:
            base_spec = base_dir = None
            if base:
                base = _sketch_ref(sd, base)
                hits = [f for f in have if f == base or f.split('-')[0] == base]
                if len(hits) != 1 or not os.path.exists(os.path.join(sd, hits[0], 'sketch.json')):
                    raise OpError(f"base={base!r}: no single sketch with that letter in {sd} (have: "
                                  f"{', '.join(have) or 'none'})")
                base_dir = hits[0]
                with open(os.path.join(sd, hits[0], 'sketch.json'), encoding='utf8') as f:
                    got = json.load(f)
                base_spec = got['spec']
                brief_all = (got.get('objective') or got.get('brief') or '') + '; then: ' + brief
            todo, said = SK.specs_for(brief, key, bpm, n, base_spec)
    except SK.SketchError as e:
        raise OpError(str(e))
    sc = {v['name']: v for v in SK.showcase()['voices']}
    kept = base_dir is not None and base_spec.get('tune') is not None if not styles else False
    objective = brief_all if not styles and base_dir else brief
    used = {f.split('-')[0] for f in have}
    letters = [c for c in 'abcdefghijklmnopqrstuvwxyz' if c not in used]
    mp3 = 'also' if _ffmpeg_ok() else 'none'
    L = [f"sketches for: {brief}" + (f" (from sketch {base})" if base else '')]
    L += [f"FOR YOU: {SK.plain_words(x) if SK.words_for(project) == 'plain' else x}" for x in said]
    t0 = time.time()
    built, plans = [], []
    for i, (label, spec) in enumerate(todo):
        for role, voice in list(spec['parts'].items()):     # spec S-5: only the showcase plays a first sketch
            if voice not in sc:
                spec['parts'].pop(role)
                spec.setdefault('subs', []).append({'asked': role, 'role': role, 'plays': None})
        try:
            pl = SK.plan_spec(spec, brief, seed, i + len(used), bars, progression, label)
        except SK.SketchError as e:
            raise OpError(str(e))
        letter = letters[i]
        slug = re.sub(r'[^a-z]+', '-', label.split(',')[0].lower()).strip('-')
        sp = os.path.join(sd, f"{letter}-{slug}")
        project_new(sp, pl['bpm'], pl['bars'], name=f"sketch {letter} ({label})", objective=objective)
        ops = []
        for role, part in pl['parts'].items():
            v = sc[part['voice']]
            ops.append({'op': 'track_add', 'name': role, 'instrument': v['instrument'], 'volume_db': part['level']})
            if v.get('rig'):
                rig = V.info(v['voice'], None)[2].get('rigs', {}).get(v['rig'])
                if rig:
                    ops += [{'op': 'fx_add', 'target': role, 'fx': fx} for fx in rig['fx']]
            ops += [{'op': 'fx_add', 'target': role, 'fx': fx} for fx in v.get('fx', [])]
            for b in range(pl['bars']):
                t = SK.note_text(part['notes'], b)
                if t:
                    ops.append({'op': 'notes_write', 'track': role, 'bar': b + 1, 'notes': t, 'mode': 'add'})
        batch(sp, ops)
        for role, part in pl['parts'].items():                # a sketch states its sounds: no "unstated" nag
            v = sc[part['voice']]
            track_model(sp, role, on='designed' if not v.get('needs') and v['name'] in ('sub_bass', 'crackle')
                        else f"showcase voice {v['name']} ({v['why']})", by='sketch')
        spec['tune'] = pl['tune']                          # ledger:M181: a next round from this one keeps it
        with open(os.path.join(sp, 'sketch.json'), 'w', encoding='utf8') as f:
            json.dump({'brief': brief, 'objective': objective, 'label': label, 'spec': spec, 'key': pl['key'],
                       'bpm': pl['bpm'], 'form': pl['form'], 'progression': pl['progression']}, f, indent=1)
        prod = SK.production(spec, list(pl['parts']))             # a first impression is mixed and mastered
        P = _load(sp)
        P.d['master']['fx'] = prod['master']
        P.save()
        bus_add(sp, 'room', fx=[prod['room']])
        for role, db in prod['sends'].items():
            track_set(sp, role, sends={'room': db})
        for role, fxs in prod['track_fx'].items():
            for fx in fxs:
                fx_add(sp, role, fx)
        for f_ in ('sketch_ready.json',):
            try:
                os.remove(os.path.join(sp, f_))
            except OSError:
                pass
        built.append({'sp': sp, 'letter': letter, 'lufs': prod['lufs'], 'mp3': mp3, 'why': prod['why'],
                      'version': _version_of(letter), 'root': root})
        plans.append((letter, pl, spec))
    _new_round(sd, root, {str(j['version']): j['letter'] for j in built})
    # spec S-2: the first is played as soon as it lands; the others render behind it
    rest = built[1:] if background and len(built) > 1 else []
    for job in (built[:1] if rest else built):
        got = _sketch_render(job)
        print(f"[sketch] {job['letter']} ready ({time.time() - t0:.0f} s): {got['file']}", file=sys.stderr, flush=True)
    if rest:
        _sketch_spawn(rest, sd)
    first = plans[0][1]
    plainw = SK.words_for(project) == 'plain'
    if plainw and len(plans) > 1:        # hq:D-82: version 1 is the idea; the others are spares, never a comparison
        spares = len(plans) - 1
        say = [f"Version 1 is ready now; the other{'s are spares' if spares > 1 else ' is a spare'} for when you want "
               f"something different."]
    else:
        say = [f"Here {'are' if len(plans) > 1 else 'is'} {len(plans)} short sketch{'es' if len(plans) > 1 else ''}"
               + (f"; the first is ready now and the other{'s land' if len(rest) > 1 else ' lands'} in a minute or two"
                  if rest else '') + '.']
    v1 = built[0]['version']
    for job, (letter, pl, spec) in zip(built, plans):
        v = job['version']
        sec = pl['bars'] * 4 * 60 / pl['bpm']
        diff = SK.contrast(first, pl, plainw) if pl is not first else []
        parts = SK.plain_parts({r: p['voice'] for r, p in pl['parts'].items()})
        if kept:                         # ledger:M181: the person's own tune, changed by their words, said back
            ch = [SK.plain_words(c) if plainw else c for c in spec.get('changed') or []]
            if pl is first:
                say.append(f"Version {v}: your version {_version_of(base)} with the same tune and chords, "
                           + (', '.join(ch) if ch else 'unchanged: the words named nothing to change')
                           + f", about {sec:.0f} seconds.")
            else:
                say.append(f"Version {v}: the same tune with that change taken further"
                           + (f" ({', '.join(diff)} than version {v1})" if diff else '') + '.')
        elif plainw:                     # ledger:M170 G-2b: no keys, BPM or bars for someone who wants plain words
            mood = SK.plain_mood(pl)     # ledger:M181: said once; a later version says only how it differs
            same = pl is not first and (parts, mood) == (SK.plain_parts({r: p['voice'] for r, p in
                                                                         first['parts'].items()}), SK.plain_mood(first))
            say.append(f"Version {v}: " + ('the same sound' if same else f"{parts}, {mood}")
                       + f", about {sec:.0f} seconds" + (f"; unlike version {v1}: {', '.join(diff)}" if diff else '')
                       + '.')
        else:
            say.append(f"Version {v}: {parts}, in {pl['key']} at {pl['bpm']:g} BPM, about {sec:.0f} seconds"
                       + (f"; unlike version {v1}: {', '.join(diff)}" if diff else '') + '.')
    if kept and plainw:                  # hq:D-82: the new version plays first; the old one only if they ask
        say.append(f"Play version {v1} now.")
    elif kept:
        say.append(f"Play version {_version_of(base)}, then version {v1}: before and after.")
    seen = []
    for _, _, spec in plans:
        for x in SK.say_plain(spec):
            if x not in seen:
                seen.append(x)
    say += [x[0].upper() + x[1:] + '.' for x in seen]
    choices = SK.playful_choices(plans[0][2], plans[0][1]) if plainw else []
    if plainw:                           # hq:D-82: delight first, then 2 or 3 things to try, never a blank page
        say.append("Here's the new one, have a listen." if kept else "Here's the first one, have a listen.")
        if not kept:                     # Nate 10-08: say it is a first try, and ask for their taste
            say.append("It's a first try: I don't know your taste yet, so it's a starting point. What would you "
                       "change? Or name a song you love and I'll aim for that.")
        say.append(SK.choices_line(choices))
    elif not kept:
        say.append("These are first tries: I don't know your taste yet. Which is closest, what would you change, or "
                   "name a song you love and I'll aim for that.")
    L[1:1] = ['SAY TO THE PERSON (read it out as it is):'] + ['  ' + x for x in say]
    for (letter, pl, spec), job in zip(plans, built):
        sec = pl['bars'] * 4 * 60 / pl['bpm']
        form = f"; form {' > '.join(pl['form'])} (4 bars each)" if pl['form'] else ''
        L += [f"{letter}) version {job['version']}: {pl['what']}",
              f"   {pl['key']}, {pl['bpm']:g} BPM, {pl['bars']} bars (~{sec:.0f} s){form}; chords "
              f"{' '.join(pl['progression'])}" + (f", closing {pl['cadence']}" if pl.get('cadence') else '') +
              (f"; feel {pl['feel']}" if pl['feel'] else '') + ('; soft' if pl.get('soft') else '')]
        if job in rest:
            L.append(f"   rendering in the background: sketch_wait(project) says when it is ready")
        else:
            r = job['done']
            L.append(f"   {r['lufs']:.1f} LUFS, peak {r['peak']:.1f} dBFS; {r['balance']}; {job['why']}; listen: "
                     f"{r['file']}")
    if rest:
        L.append(f"PLAY VERSION {v1} NOW (open its file); while it plays, sketch_wait(project) waits for "
                 f"the others.")
    L.append(f"Each is also at the top of the song folder as 'version {v1}' ... ({root}); every round adds its own "
             f"numbers and nothing is replaced.")
    top = next((os.path.join(root, f"version {v1}{e}") for e in ('.mp3', '.wav')
                if os.path.isfile(os.path.join(root, f"version {v1}{e}"))), None)
    L.append(f"HAND IT OVER: your reply gives them the song itself, not only a sound through the speakers: attach "
             f"{top or 'its file'} where your app shows a player, else a clickable link with its full path. "
             f"play_file(path) opens it in their own player (say first that it will play out loud). End on the song "
             f"and the SAY block's question: no setup report, tool counts or devices unless they ask.")
    first_file = top or (built[0].get('done') or {}).get('file')
    if first_file:                       # ledger:M247: what is up right now to hear it on, and one option
        from . import replies
        L.append(replies.hear_it(root, first_file, what='sketch'))
    song = _kept_version(root)
    keep_line = (f"The song is version {song} (kept); sketch_keep(project, '<version number>', replace=True) makes a "
                 f"new pick the song." if song else
                 f"sketch_keep(project, '<version number>') makes the pick the song (it is the song's example); until "
                 f"then {root} holds only sketches/, each its own project.")
    if plainw:
        L.append(f"NEXT: play version {v1} at once (open its file) and read the SAY block as it is: one line of delight, "
                 f"no test. Do not ask them to judge it or to compare anything; the other "
                 f"versions are spares, played only if they want something different. Then offer the choices in "
                 f"that SAY block ({'; '.join(choices)}) and 'or tell me anything'. Whatever they pick or say is the "
                 f"next round: sketch(project, '<their words, or the choice as written>', base='{v1}') plays the new "
                 f"version first, with one plain line on what changed. Now and then slip in one small thing they did "
                 f"not ask for (one of the choices you did not offer, run the same way) and name it after it plays. "
                 f"When they like it: 'Want to keep this as your song?' and then sketch_keep(project, '<version "
                 f"number>'). " + keep_line + " Say what changed in plain words: never keys, BPM or bars. These are "
                 f"sketches: do not polish one (no Listening Report, no section fixes) before they pick.")
    else:
        L.append("NEXT: play them to the person one at a time (open each file), ask which is closest or what each is "
                 "missing. Their correction is the next round: sketch(project, '<their words>', base='<version "
                 "number>') keeps that version's tune and changes only what the words name. " + keep_line
                 + " These are sketches: do not polish one (no Listening Report, no section fixes) before the person "
                 "picks.")
    return '\n'.join(L)


@op()
def play_file(path: str) -> str:
    """Open a sound file (a sketch, a version, a render) in the person's own music player, so they hear it and can play
    it again: Windows its default app, macOS `open`, Linux `xdg-open`. Say first that it will play out loud, and also
    give them the file as a link in your reply: a sound played once is easy to miss.

    Args:
        path: the file to open, as a sketch, sketch_wait or render reply names it; a relative path is from the working
            folder.
    """
    import subprocess
    import sys
    p = os.path.abspath(path)
    if not os.path.isfile(p):
        raise OpError(f"no file at {p}: sketch, sketch_wait and render name each file they write ('listen:', 'play:')")
    try:
        if sys.platform == 'win32':
            os.startfile(p)
        else:
            subprocess.Popen(['open' if sys.platform == 'darwin' else 'xdg-open', p],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError as e:
        raise OpError(f"could not open a player here ({e}): give them the file as a clickable link instead: {p}")
    return f"opened in their player: {p}\nlink it in your reply as well, so they can play it again."


@op()
def samples_list() -> str:
    """List the sample sets some built-in voices play from (a sampled Rhodes, a sampled kit, a clean guitar): whether
    each is on this machine, its size and its licence. Reads only. A voice whose set is missing raises an error that
    says what to fetch (samples_fetch); sketch uses a stand-in and says so."""
    from . import samples
    return samples.status() + f"\nstore: {samples.root()}"


@op()
def samples_fetch(name: str, path: str = None) -> str:
    """Fetch a sample set into the store (~/.ismail/samples; the samples setting moves it), a download, only after the
    person says yes: tell them its size and licence first (samples_list shows both).

    Args:
        name: the set's name as samples_list shows it (jrhodes3d, big_rusty, emilyguitar, sadie_d2).
        path: a folder that already holds the set: register it instead of downloading (nothing is copied).
    """
    from . import samples
    try:
        p = samples.fetch(name, register=path, log=lambda m: None)
    except samples.SampleError as e:
        raise OpError(str(e))
    s = samples.SETS[name]
    return (f"{name} {'registered' if path else 'fetched'}: {p}\n{samples.user(s)} plays it now. Credit: "
            f"{s['credit']} ({s['licence']})")


def _lufs_peak(path):
    try:
        import pyloudnorm as pyln
        import soundfile as sf
        y, sr = sf.read(path)
        return float(pyln.Meter(sr).integrated_loudness(y)), float(20 * np.log10(np.max(np.abs(y)) + 1e-12))
    except Exception:
        return float('nan'), float('nan')


@op(mutates=True)
def sketch_keep(project: str, sketch: str, replace: bool = False) -> str:
    """Make a sketch the song: its project (tempo, tracks, notes, fx, sounds, voices) is copied to <project>, with the
    sketch as its lineage, and the first session is marked done for this person (guide stops opening with it).

    Args:
        sketch: the version the person heard ('2', 'version 2'), or the sketch's letter ('b') or folder name.
        replace: True only when the person says to drop the song <project> already holds; False refuses when it has
            tracks.
    """
    from . import sketch as SK
    root = os.path.abspath(project)
    sd = os.path.join(root, 'sketches')
    sketch = _sketch_ref(sd, sketch)
    hits = [f for f in (os.listdir(sd) if os.path.isdir(sd) else []) if (f == sketch or f.split('-')[0] == sketch)
            and os.path.isdir(os.path.join(sd, f))]
    if len(hits) != 1:
        have = ', '.join(sorted(f for f in os.listdir(sd) if f != 'round.json')) if os.path.isdir(sd) else 'none: run sketch first'
        raise OpError(f"no single sketch {sketch!r} in {sd} (have: {have})")
    src = os.path.join(sd, hits[0])
    dst = os.path.join(root, 'project.json')
    if os.path.exists(dst) and not replace:
        with open(dst, encoding='utf8') as f:
            if json.load(f).get('tracks'):
                raise OpError(f"{root} already holds a song with tracks; sketch_keep(..., replace=True) only if the "
                              f"person says to drop it, or keep the sketch into a new folder")
    with open(os.path.join(src, 'project.json'), encoding='utf8') as f:
        d = json.load(f)
    d['lineage'] = [{"project": src, "name": d.get('name'), "objectives": d.get('objectives', []),
                     "kept": "the person picked this sketch"}] + d.get('lineage', [])
    d['name'] = settings.song_name(root)
    for sub in ('sounds', 'voices'):
        if os.path.isdir(os.path.join(src, sub)):
            shutil.copytree(os.path.join(src, sub), os.path.join(root, sub), dirs_exist_ok=True)
    os.makedirs(os.path.join(root, 'sounds'), exist_ok=True)
    with open(dst, 'w', encoding='utf8') as f:
        json.dump(d, f, indent=1)
    if SK.is_new():                    # only a machine whose owner is new: a guest's keep marks nobody (M170 G-3)
        SK.mark_done()
        done = f"First session marked done ({SK.marker_path()})."
    else:
        done = "First session over for this person (nothing marked: this computer's owner already makes songs)."
    heard = sorted(f for f in (os.listdir(os.path.join(src, 'renders')) if os.path.isdir(os.path.join(src, 'renders'))
                                else []) if f.startswith('sketch_') and f.endswith(('.mp3', '.wav', '.flac')))
    song = ''
    v = _version_of(hits[0])
    if heard:                                        # ledger:M170 U-5: the kept song plays at once
        pick = next((f for f in heard if f.endswith('.mp3')), heard[0])
        # ledger:M181: it was <folder>.mp3 ("proj.mp3"); the person knows it by its version
        song = os.path.join(root, f"song (version {v}){os.path.splitext(pick)[1]}")
        shutil.copyfile(os.path.join(src, 'renders', pick), song)
        song = f" Play it now: {song}."
    if SK.words_for(project) == 'plain':
        nxt = (f"NEXT: offer 2 or 3 playful choices in everyday words (the kind the last round offered: 'a bit "
               f"spookier', 'add a beat you can nod to'), plus 'or tell me anything': "
               f"sketch(project, '<their words>', base='{v}') keeps this tune and changes only that; play the new "
               f"version first and say in one plain line what changed. If they prefer it, "
               f"sketch_keep(project, '<its version>', replace=True). Say what changed in plain words: never keys, "
               f"BPM or bars. Offer live play once, in one line: 'Want me to play it live and change it while it "
               f"plays? Call out more bass, a break, anything.' Then grow it a part at a time.")
    else:
        nxt = ("NEXT: offer one deliberate change ('change just one thing': a warmer bass from bar 5, drums out for "
               "two bars), make only that, render a window, play before and after. Offer live play once: it plays "
               "and changes while they listen. Then the normal loop: extend the form in a Session Sheet, a part at a "
               "time.")
    return (f"kept version {v} ({hits[0]}) as the song in {root} ({d['bpm']} BPM, {d['length_bars']} bars, tracks: "
            f"{', '.join(d['tracks'])}). {done}{song}\n" + nxt)


def _version_of(sketch):
    """A sketch's version number, the one the person hears: its letter's place ('c-busier' -> 3). Letters are never
    reused in a song, so a number names one sketch for good (ledger:M181: numbers restarted each round, and
    "version 3", the pick, was gone from the top of the folder)."""
    c = str(sketch).split('-')[0].strip().lower()
    return ord(c) - 96 if len(c) == 1 and 'a' <= c <= 'z' else None


def _sketch_ref(sd, ref):
    """A sketch named by the person's version number ('2', 'version 2') -> its letter."""
    m = re.fullmatch(r'\s*(?:version|v|number|no\.?)?\s*(\d+)\s*', str(ref), re.I)
    if not m:
        return ref
    try:
        with open(os.path.join(sd, 'round.json'), encoding='utf8') as f:
            got = json.load(f)['versions'].get(m.group(1))
        if got:
            return got
    except (OSError, ValueError, KeyError):
        pass
    return chr(96 + int(m.group(1))) if 1 <= int(m.group(1)) <= 26 else ref


def _new_round(sd, root, versions):
    """A new round of sketches: its versions join the song's list (round.json); the copies at the top of the song
    folder stay, so every number still plays."""
    try:
        with open(os.path.join(sd, 'round.json'), encoding='utf8') as f:
            old = json.load(f).get('versions', {})
    except (OSError, ValueError):
        old = {}
    os.makedirs(sd, exist_ok=True)
    with open(os.path.join(sd, 'round.json'), 'w', encoding='utf8') as f:
        json.dump({'versions': {**old, **versions}, 'latest': sorted(versions, key=int)}, f)


def _kept_version(root):
    """The version number the song was kept from, or None (no song kept yet)."""
    try:
        with open(os.path.join(root, 'project.json'), encoding='utf8') as f:
            src = (json.load(f).get('lineage') or [{}])[0].get('project') or ''
    except (OSError, ValueError):
        return None
    return _version_of(os.path.basename(src)) if os.path.basename(os.path.dirname(src)) == 'sketches' else None


def _ffmpeg_ok():
    return bool(settings.get('ffmpeg'))


HOT_DB = -0.5          # a track stem peaking over this is a part at full scale on its own (ledger:M170 S-1)
TUNE_PEAK_DB = -1.0    # the sketch balance never pushes the tune's own peak over this
TUNE_RISE_DB = 8.0     # nor raises the tune more than this: the other parts come down for the rest
TUNE_MOVE_DB = 20.0    # a gap further out than this is a part gone wrong, not a balance to make


def _tune_gap(project):
    """From the last stems render: (the tune's loudness over the other parts together in LU, the tune stem's peak
    dBFS, the parts' stem files), or a line saying why it cannot be weighed."""
    try:
        import pyloudnorm as pyln
        import soundfile as sf
    except ImportError:
        return 'balance not measured (no pyloudnorm)'
    sd = os.path.join(os.path.abspath(project), 'renders', 'stems')
    have = audiofile.listing(sd)
    tune = have.get('melody', os.path.join(sd, 'melody.wav'))
    others = [p for n, p in have.items() if n != 'melody' and not n.startswith('bus_')]
    if not os.path.exists(tune) or not others:
        return 'balance: no tune and parts to weigh'
    y, sr = sf.read(tune)
    rest = None
    for f in others:
        z, _ = sf.read(f)
        rest = z if rest is None else rest[:len(z)] + z[:len(rest)]
    m = pyln.Meter(sr)
    lt, lr = m.integrated_loudness(y), m.integrated_loudness(rest)
    if not (np.isfinite(lt) and np.isfinite(lr)):
        return 'balance: a part is silent'
    return lt - lr, float(20 * np.log10(np.max(np.abs(y)) + 1e-12)), others


def _tune_balance(project, target=5.0):
    """ledger:M150: the tune sat +1 LU over a contrabass in one sketch and 7-13 LU over the others, because the
    faders are fixed. From a stems render: set the faders so the melody sits `target` LU (4-6) over the other parts
    together. The tune rises at most TUNE_RISE_DB and never past its peak ceiling; the parts come down for the rest
    (ledger:M213: a tune 5.5 LU under the parts rose 8 dB and stopped at +2.5). -> a line saying where it sits."""
    got = _tune_gap(project)
    if isinstance(got, str):
        return got
    gap, peak, others = got
    if target - 1.0 <= gap <= target + 1.0:
        return f"the tune sits {gap:+.1f} LU over the parts"
    need = float(np.clip(target - gap, -TUNE_MOVE_DB, TUNE_MOVE_DB))
    up = min(need, TUNE_RISE_DB, max(0.0, TUNE_PEAK_DB - peak)) if need > 0 else need
    rest_down = need - up
    P = _load(project)
    track_set(project, 'melody', volume_db=round(P.track('melody').get('volume_db', 0.0) + up, 1))
    if rest_down > 0.05:            # the tune at its rise or its ceiling: the parts come down instead (M170 S-1)
        for f in others:
            name = os.path.basename(f)[:-4]
            if name in P.d.get('tracks', {}):
                track_set(project, name, volume_db=round(P.track(name).get('volume_db', 0.0) - rest_down, 1))
        return (f"the tune sat {gap:+.1f} LU over the parts; moved it {up:+.1f} dB (at most "
                f"{TUNE_RISE_DB:+.0f} dB, its peak under {TUNE_PEAK_DB:.0f} dB) and the parts {-rest_down:+.1f} dB, "
                f"to about {gap + need:+.1f}")
    return f"the tune sat {gap:+.1f} LU over the parts; moved it {up:+.1f} dB to about {gap + need:+.1f}"


def _sketch_render(job):
    """One sketch, mixed and mastered: a stems render to weigh the tune, the balance, the loudness trim, the
    final render. Writes sketch_ready.json in the sketch's folder (sketch_wait reads it)."""
    sp, letter, mp3 = job['sp'], job['letter'], job['mp3']
    ready = os.path.join(sp, 'sketch_ready.json')
    try:
        render(sp, stems=True)
        bal = _tune_balance(sp)
        if 'moved it' in bal:
            render(sp)
        _loudness_trim(sp, job['lufs'])
        render(sp, out=f"sketch_{letter}", mp3=mp3, stems=True)
        down = 0.0
        for _ in range(2):    # ledger:M181: the trim drove the tune to full scale (moved +3.0 dB, then -0.0 dB)
            cut = _tune_hot(sp)
            if cut <= 0:
                break
            down += _limiter_gain(sp, -cut)
            render(sp, out=f"sketch_{letter}", mp3=mp3, stems=True)
        if down < -0.05:
            bal += f"; master {down:+.1f} dB so the tune is not flattened by the limiter"
        final = _tune_gap(sp)        # ledger:M213: what the person hears, measured, not the plan
        if not isinstance(final, str) and ('moved it' in bal or down < -0.05 or not 4.0 <= final[0] <= 6.0):
            bal += f"; in the final mix it sits {final[0]:+.1f} LU" + (
                '' if 4.0 <= final[0] <= 6.0 else ", outside the 4-6 LU a sketch aims for")
        lufs, peak = _lufs_peak(audiofile.find(os.path.join(sp, 'renders', 'latest.wav')))
        f = os.path.join(sp, 'renders', f"sketch_{letter}.{'mp3' if mp3 == 'also' else 'wav'}")
        got = {'letter': letter, 'file': f, 'lufs': lufs, 'peak': peak, 'balance': bal, 'at': time.time(),
               'tune_lu': None if isinstance(final, str) else round(final[0], 1)}
        if job.get('version') and job.get('root') and os.path.exists(f):      # ledger:M170 U-5
            top = os.path.join(job['root'], f"version {job['version']}{os.path.splitext(f)[1]}")
            shutil.copyfile(f, top)
            got['top'] = top
    except Exception as e:                        # said by sketch_wait, never lost
        got = {'letter': letter, 'error': f"{type(e).__name__}: {e}", 'at': time.time()}
    with open(ready, 'w', encoding='utf8') as fh:
        json.dump(got, fh)
    job['done'] = got
    if 'error' in got:
        raise OpError(f"sketch {letter} did not render: {got['error']}")
    return got


def _tune_hot(project):
    """A tune stem over HOT_DB in the last stems render: how far (dB) to bring it down to TUNE_PEAK_DB; else 0."""
    try:
        import soundfile as sf
        y, _ = sf.read(audiofile.find(os.path.join(os.path.abspath(project), 'renders', 'stems', 'melody.wav')))
    except Exception:
        return 0.0
    pk = float(20 * np.log10(np.max(np.abs(y)) + 1e-12))
    return pk - TUNE_PEAK_DB if pk > HOT_DB else 0.0


def _limiter_gain(project, db):
    """Move the master limiter's gain by db; -> the move made (0 without a limiter)."""
    P = _load(project)
    lim = [fx for fx in P.d['master']['fx'] if fx.get('type') == 'limiter']
    if not lim:
        return 0.0
    db = round(db - 0.05, 1) if db < 0 else round(db, 1)
    lim[0]['gain_db'] = round(lim[0].get('gain_db', 0.0) + db, 1)
    P.save()
    return db


def _sketch_finish(jobs):
    """The background child: render the sketches after the first, one by one (each waits its turn on the machine)."""
    for job in jobs:
        try:
            _sketch_render(job)
        except OpError:
            pass


def _sketch_spawn(jobs, sd):
    """Start the background child that renders `jobs`; its output goes to <sketches>/render.log."""
    import subprocess
    import sys
    os.makedirs(sd, exist_ok=True)
    log = open(os.path.join(sd, 'render.log'), 'a', encoding='utf8')
    flags = (subprocess.CREATE_NEW_PROCESS_GROUP | 0x00000008) if os.name == 'nt' else 0   # detached on Windows
    code = 'import json, sys; from ismail import api; api._sketch_finish(json.loads(sys.argv[1]))'
    subprocess.Popen([sys.executable, '-c', code, json.dumps(jobs)], cwd=os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), stdout=log, stderr=subprocess.STDOUT, creationflags=flags,
        start_new_session=os.name != 'nt')


@op()
def sketch_wait(project: str, wait: float = 180) -> str:
    """Wait for the sketches still rendering in the background (sketch returns the first as soon as it lands). -> each
    sketch: its file to play, or still rendering, or what went wrong.

    Args:
        wait: the most seconds to wait (default 180; a number of seconds, unlike render's '10m'); 0 reports at once.
    """
    sd = os.path.join(os.path.abspath(project), 'sketches')
    if not os.path.isdir(sd):
        raise OpError(f"no sketches in {project}: sketch(project, '<their words>') makes them")
    end = time.time() + max(0.0, float(wait))
    while True:
        rows = []
        for d in sorted(os.listdir(sd)):
            if not os.path.exists(os.path.join(sd, d, 'sketch.json')):
                continue
            r = os.path.join(sd, d, 'sketch_ready.json')
            rows.append((d, json.load(open(r, encoding='utf8')) if os.path.exists(r) else None))
        if all(x for _, x in rows) or time.time() >= end:
            break
        time.sleep(1.0)
    L = []
    for d, r in rows:
        if r is None:
            L.append(f"version {_version_of(d)} ({d}): still rendering (the machine may be busy; sketch_wait "
                     f"again, or read {sd}/render.log)")
        elif r.get('error'):
            L.append(f"version {_version_of(d)} ({d}): did not render: {r['error']}")
        else:
            L.append(f"version {_version_of(d)} ({d}): ready, {r['lufs']:.1f} LUFS; {r['balance']}; play: {r['file']}")
    return '\n'.join(L) or 'no sketches yet'


def _loudness_trim(project, target):
    """Set the master limiter's gain so the render sits near `target` LUFS (a first listen should not be quiet);
    -> the gain change in dB (0 when already close)."""
    try:
        import pyloudnorm as pyln
        import soundfile as sf
        y, sr = sf.read(audiofile.find(os.path.join(os.path.abspath(project), 'renders', 'latest.wav')))
        lufs = pyln.Meter(sr).integrated_loudness(y)
    except Exception:
        return 0.0
    if not np.isfinite(lufs) or abs(lufs - target) < 1.0:
        return 0.0
    P = _load(project)
    lim = [fx for fx in P.d['master']['fx'] if fx.get('type') == 'limiter']
    if not lim:
        return 0.0
    g = float(np.clip(target - lufs, -6.0, 15.0))
    lim[0]['gain_db'] = round(lim[0].get('gain_db', 0.0) + g, 1)
    P.save()
    return g


@op()
def lexicon_note(project: str = None, said: str = None, means=None, craft: str = None, where: str = None,
                 outcome: str = None, why: str = None, who: str = 'user', id: str = None, track: str = None,
                 heard: str = None) -> str:
    """Record what the person called something, and what it means in ismail, in their lexicon. Update an entry with
    id=... (means, craft, outcome, why); the words themselves never change. Words about the work only: never record
    emotion, mood or health. The file is local and shared by every session (lexicon_view shows where). Returns the entry
    and what the same words meant before. A part's name is confirmed only with heard=; a name you inferred stays
    unconfirmed: ask them. lexicon_find looks words up both ways.

    Args:
        project: the song the words are about; a guest's words stay in a lexicon beside their song.
        said: their words, verbatim ("too clean", "the snare is boxy").
        means: the system terms it maps to, a list or ';'-separated ("fx eq peak 400 Hz -3 dB on snare; analyze_timbre
            centroid").
        craft: the role the word belongs to: composer, arranger, performer, sound designer, recording/mixing/mastering
            engineer, producer, dj, director, cinematographer, colourist, editor, choreographer, listener.
        where: where it was said, free text ('exam 7, bar 33').
        outcome: open (default) | worked | partly | missed: whether the change it led to worked; with why.
        why: what the outcome rests on ('exam 8: snare passed').
        who: whose words (default 'user', the person).
        id: an entry's id ('L0007') to update instead of noting a new entry.
        track: the part their words name ("the answer bass" is the track 'reese').
        heard: the feedback round where they named that part after hearing it alone (feedback_page(parts=...)); the name
            is checked against what they typed there and confirmed.
    """
    from . import lexicon as LX
    from . import sketch as SK
    song = settings.song_name(project) if project else None
    confirmed = _heard_name(project, track, said, heard, id) if heard else None
    with LX.scoped(SK.lexicon_file(project)):        # ledger:M175: a guest's words stay theirs
        before = LX.find(said, who) if said and not id else []
        try:
            e = LX.note(said, means, craft, song, where, outcome, why, who, id, track=track, confirmed=confirmed)
        except ValueError as ex:
            raise OpError(str(ex))
    L = [("updated " if id else "noted ") + LX.line(e)]
    if before:
        L.append("the same words before:")
        L += ['  ' + LX.line(b) for _, b, _ in before[:5]]
    if not e.get('means'):
        L.append(f"not mapped yet: when you know what it meant, lexicon_note(id={e['id']!r}, means=[...])")
    return '\n'.join(L)


def _heard_name(project, track, said, heard, id):
    """'feedback <round>' when the person named `track` `said` on that round's parts block, else an OpError that says
    what they did name it (ledger:M253: a part's name is confirmed only by the person)."""
    from . import api_feedback as AF
    from . import feedback as FB
    if not project or not track:
        raise OpError("heard= confirms a part's name: pass project= (the song) and track= (the part) with it")
    if id and not said:
        raise OpError("heard= checks their words: pass said= with them (an entry's words never change, so note a new "
                      "entry)")
    d, _ = AF._round_dir(project, AF._round(heard))
    names = FB.names(d)
    if track not in names:
        raise OpError(f"round {heard!r} has no name for {track!r} from them" + (
            f" (they named {', '.join(f'{t}: {n!r}' for t, n in names.items())})" if names else
            "; feedback_page(project, round, parts=[...]) lets them hear each part and name it"))
    if FB._norm(names[track]) != FB._norm(said):
        raise OpError(f"in round {heard!r} they called {track!r} {names[track]!r}, not {said!r}: note their words "
                      f"verbatim")
    return f"feedback {heard}"


@op()
def lexicon_find(project: str = None, text: str = None, who: str = 'user') -> str:
    """Look up the person's words in both directions: from their word to the system ("what did 'crisp' mean last time?")
    and from a system term to their word (text='high shelf' finds what they call it, so you can say it their way). Best
    matches first, with whether the change worked. Reads only; lexicon_view reads the whole lexicon.

    Args:
        project: the song, for a guest's own lexicon; default this machine's.
        text: the person's words, or a system term (an op, param or effect name).
        who: whose entries to search (default 'user', the person).
    """
    from . import lexicon as LX
    if not text:
        raise OpError("text: the person's words, or a system term (an op, param or effect name)")
    from . import sketch as SK
    with LX.scoped(SK.lexicon_file(project)):
        hits = LX.find(text, who)
    if not hits:
        return (f"no entries share words with {text!r}. If the person just used it, lexicon_note it; "
                f"lexicon_view lists everything")
    return '\n'.join(f"[{side}] " + LX.line(e) for _, e, side in hits)


@op()
def lexicon_view(project: str = None, who: str = 'user', craft: str = None, since: str = None) -> str:
    """Show the person's vocabulary as a readout: entries by craft and outcome, the share of trade words in what they
    say by month (description moving toward technique), new entries per week, entries not mapped yet, the newest ten.
    Read it at the start of a session to speak the person's language.

    Args:
        project: the song, for a guest's own lexicon; default this machine's.
        who: whose entries (default 'user', the person).
        craft: only one craft's entries (lexicon_note lists the crafts).
        since: only entries first noted on or after this date, e.g. '2026-10-01'.
    """
    from . import lexicon as LX
    try:
        from . import sketch as SK
        with LX.scoped(SK.lexicon_file(project)):
            return '\n'.join(LX.view(who, craft, since))
    except ValueError as ex:
        raise OpError(str(ex))


@op()
def presets_list(project: str = None) -> str:
    """List the instrument presets with their type (voice presets name their voice module). Reads only. Use one as
    instrument='preset:<name>' in track_add or instrument_set; voices_list lists the voice modules, kit every voice and
    effect by family.

    Args:
        project: not used: the presets are the same for every project.
    """
    return '\n'.join(f"{k:<16} {v['type']}" + (f" voice={v['voice']}" + (f" fn={v['fn']}" if v.get('fn') else '')
                                                 if v.get('voice') else '') for k, v in PRESETS.items())


def _voice_root(project):
    if project and os.path.isfile(os.path.join(project, 'project.json')):
        return os.path.abspath(project)
    return None


@op()
def voices_list(project: str = None) -> str:
    """List voice modules (code instruments kept as Python files) and mimic profiles (instruments measured from
    recordings): the song's own (<project>/voices/), those in the voices setting's folders, and the built-ins. Use one as {"type": "code", "voice": "<name>"} or its preset; voice_help(name)
    shows its velocity mapping, functions and parameters."""
    from . import voices
    rows = voices.available(_voice_root(project))
    prof = voices.mimic_profiles(_voice_root(project))
    if not rows and not prof:
        return '(no voices)'
    from . import sketch as SK
    sc = {v.get('voice') or v['name'] for v in SK.showcase()['voices']}
    mark = lambda n: '*' if n in sc else ' '
    def fn(n):
        try:
            return (voices.entry_fns(n, _voice_root(project)) or ['?'])[0]
        except Exception:
            return '?'
    L = [f"{mark(n)}{n:<16} {o:<9} fn={fn(n):<8} {s}" for n, o, s in rows]
    L.append("use: instrument={'type': 'code', 'voice': '<name>', 'fn': '<its fn= above>', 'params': {}, "
             "'tail': <seconds>} (voice_help(name) lists every function and its params)")
    if prof:
        L += [''] + [f"{mark(n)}{n:<16} {o:<9} {s}" for n, o, s in prof]
        L.append("use: instrument={'type': 'mimic', 'profile': '<name>', 'params': {}, 'tail': <seconds>} "
                 "(instrument_help(type='mimic') lists the params)")
    L.append("* showcase: measured voices a first sketch uses (ismail/voices/showcase.json; sketch builds from them)")
    return '\n'.join(L)


VEL_PROBE = (0.2, 0.4, 0.6, 0.8, 1.0)
_VEL_CACHE = {}


def _probe_pitch(meta):
    """C4, or the middle of the voice's INFO range when C4 is outside it ('Db2-D6 (...)')."""
    from .notation import pitch_to_midi, NotationError
    m = re.match(r'\s*([A-Ga-g][#b]?-?\d)\s*-\s*([A-Ga-g][#b]?-?\d)', str(meta.get('range') or ''))
    if not m:
        return 60
    try:
        lo, hi = pitch_to_midi(m.group(1)), pitch_to_midi(m.group(2))
    except NotationError:
        return 60
    return 60 if lo <= 60 <= hi else (lo + hi) // 2


def vel_levels(name, root=None, pitch=None, dur=0.15):
    """A code voice's level per velocity: one short note at each of VEL_PROBE, RMS dB against velocity 1.0 (bossa
    10-21: velocity x1.3 / x0.78 moved a balance +2.2 dB, not the +4.3 a linear map gives). Cached per voice files.
    -> (pitch, {vel: dB or None when silent})."""
    from . import voices
    from . import sounddesign as SD
    from .notation import midi_to_name
    _, _, meta, _ = voices.info(name, root)
    pitch = _probe_pitch(meta) if pitch is None else pitch
    inst = inst_mod.normalize({'type': 'code', 'voice': name, 'fn': (voices.entry_fns(name, root) or ['voice'])[0],
                               'params': {}, 'tail': 0.25})
    key = (name, voices.fingerprint(inst, root), root, pitch, dur)
    if key not in _VEL_CACHE:
        rms = {}
        for v in VEL_PROBE:
            y = SD.render_oneshot(inst, [(0.0, pitch, dur, v * 127)], dur + 0.25, root=root)
            rms[v] = float(np.sqrt(np.mean(y ** 2)))
        top = rms[VEL_PROBE[-1]]
        _VEL_CACHE[key] = {v: (20 * np.log10(r / top) if r > 1e-9 and top > 1e-9 else None) for v, r in rms.items()}
    return midi_to_name(pitch), _VEL_CACHE[key]


def _vel_line(name, root):
    try:
        at, lv = vel_levels(name, root)
    except Exception as e:                 # a sampled voice without its samples, a performer that needs lanes
        return f"level per velocity: not probed ({type(e).__name__}: {str(e)[:120]})"
    if all(d is None for d in lv.values()):
        return f"level per velocity: silent on {at} (a voice that plays only some pitches, like a kit)"
    vs = list(lv)
    steps = [f"{lv[b] - lv[a]:+.1f}" for a, b in zip(vs, vs[1:]) if lv[a] is not None and lv[b] is not None]
    return (f"level per velocity ({at}, a short note, RMS against velocity 1.0): "
            + ', '.join(f"{v:.1f} {'silent' if d is None else f'{d:+.1f} dB'}" for v, d in lv.items())
            + f"; steps of 0.2: {' '.join(steps)} dB. A balance change is one step: read the dB you want off this "
              "curve, not velocity x ratio as if level were linear in velocity")


@op()
def voice_help(project: str = None, name: str = 'grand_piano') -> str:
    """Show everything about one voice module: where it comes from, what velocity does, its functions, parameters and
    fitted rigs, and its level per velocity (a short note probed at velocity 0.2 to 1.0, in dB against 1.0), so a
    balance change is one step. Reads only; voices_list lists the modules, instrument_help the other instrument types.

    Args:
        project: a song whose own voices (<project>/voices/) are looked in too.
        name: the voice module (voices_list lists them); default grand_piano.
    """
    from . import voices
    try:
        origin, path, meta, doc = voices.info(name, _voice_root(project))
    except voices.VoiceError as e:
        raise OpError(str(e))
    L = [f"{name} ({origin}: {path})", meta.pop('summary', '')]
    rigs = meta.pop('rigs', None)
    for k, v in meta.items():
        L.append(f"{k}: " + (json.dumps(v, indent=1) if isinstance(v, dict) else str(v)))
    if rigs:
        # the fx chains the voice was fitted with, one line each, ready to paste into fx
        L.append("rigs (instrument='preset:<preset>', then these fx in order):")
        for rn, r in rigs.items():
            L.append(f"  {rn} [preset:{r.get('preset', '')}] {r.get('note', '')}\n    fx: {json.dumps(r['fx'])}")
    L.append(_vel_line(name, _voice_root(project)))
    if doc and doc.split('\n')[0] != L[1]:
        L.append(doc)
    return '\n'.join(L)


@op()
def instrument_help(project: str = None, type: str = 'synth') -> str:
    """Show the full parameter reference (with defaults) for one instrument type. Reads only; voice_help covers one
    voice module, fx_help the effects, instrument_show what a track has now.

    Args:
        project: not used: the reference is the same for every project.
        type: synth (= sprite, the default), sampler, kit, code, mimic, or a drum synth: kick, snare, hat, clap, tom,
            noise_hit.
    """
    if type in ('synth', 'sprite'):
        return ("sprite, the oscillator synth (type 'synth' or 'sprite'; right for synth sounds, not for acoustic "
                "instruments: use mimic or a voice for those). params (defaults):\n" +
                json.dumps(inst_mod.SYNTH_DEFAULT, indent=1) +
                "\nosc params (defaults):\n" + json.dumps(inst_mod.OSC_DEFAULT, indent=1) +
                "\nnotes: waves " + ', '.join(inst_mod.OSC_WAVES) +
                "; fine/detune in cents; filter.type lp12 lp24 hp12 hp24 bp notch ladder; env_amount/keytrack/vel_amount"
                " in octaves; drive dB pre-filter; lfo = {target: pitch|cutoff|amp|pw|fm|oscs.N.pw, rate (Hz) or"
                " rate_beats (period in beats), shape sine|triangle|saw|ramp_down|square|sh, depth (semitones for pitch,"
                " octaves for cutoff, 0..1 for amp), delay s, retrigger}; fm_from=earlier osc index (phase mod, amount ~0.1-3);"
                " mono+glide(s) = legato slides on overlapping notes; additive needs partials [h1,h2,...]; table needs a"
                " single-cycle sound name. Automatable (automation_set param 'inst.X'): filter.cutoff filter.res drive"
                " gain_db noise pitch oscs.N.level oscs.N.pw oscs.N.fm_amount")
    if type == 'sampler':
        return "sampler params (defaults):\n" + json.dumps(inst_mod.SAMPLER_DEFAULT, indent=1) + \
            "\nroot = pitch at which the sound plays unshifted; one_shot plays the whole sample regardless of note length;" \
            " start/end/loop_* in seconds; filter = {type, cutoff, res} (cutoff automatable as inst.filter.cutoff)." \
            "\nseveral sounds on one pitch (round robin, velocity layers): 'sounds': ['a', 'b', 'c'] in place of" \
            " 'sound', with 'select': round_robin (default: in turn, carrying on from bar to bar) | random | velocity" \
            " (each sound {'sound': 'a', 'vel': [0, 80], 'gain_db': 0}; without vel ranges they split 0-127 evenly," \
            " softest first). The pick is keyed on where the note sits in the song, so a window render, a live deck" \
            " and the whole song play the same sound for the same note."
    if type == 'kit':
        return 'kit: {"type":"kit","map":{"C1":{"type":"kick",...},"D1":{"type":"sampler","sound":"snare1","one_shot":true}}}' \
               " - maps pitches to any instrument. GM-ish names: kick C1, snare D1, clap D#1, hat F#1, open hat A#1." \
               "\nnote names follow C4 = 60, so C1 = MIDI 24 (GM drum charts number C1 as 36): a voice that maps" \
               " pieces by MIDI number adds 12 to the note before looking it up in a GM chart, or maps by name."
    if type == 'code':
        return ('code: {"type":"code","voice":"<name>","fn":"voice","params":{},"tail":1.0} plays a voice module '
                "(voices_list, voice_help; a song's own voices go in <project>/voices/<name>.py). Inline form: "
                '{"type":"code","code":"def voice(freq, t, vel, gate, sr):\\n    return np.sin(2*np.pi*freq*t)*np.exp(-t*4)",'
                ' "tail":0.3}. t is a time array (s) covering gate+tail, vel 0..1; return mono or (2,n); np and dsp '
                'are available inline. Prefer a voice module for anything you will reuse. Note names follow C4 = 60, '
                'so C1 = MIDI 24 (GM drum charts number C1 as 36): a drum voice that picks its piece by MIDI number '
                '(69 + 12*log2(freq/440)) adds 12 before looking it up in a GM chart, or maps by name.')
    if type == 'mimic':
        from . import mimic, mimic_perform
        return ('mimic: {"type":"mimic","profile":"<name>","params":{},"tail":1.0} plays an instrument measured from '
                'recordings (mimic_measure makes <project>/voices/<name>.mimic.json; voices_list shows the profiles). '
                'Partials with their own envelopes read a body curve at their current frequency, plus measured noise; '
                'unmeasured pitches blend the two nearest measured notes. params (defaults): ' +
                json.dumps(mimic.DEFAULT_PARAMS) + '. Velocity 0..1 against the measured velocity: louder and brighter '
                '(vel_bright dB per octave of partial number). For sustained kinds the note length is the bow/breath '
                'length; decaying kinds ring and are damped `damp` s after the note ends (null = let ring). '
                '"perform": true plays a sustained (blown or bowed) profile as phrases, for legato lines: overlapping '
                'notes slur, a gap under breath_gap tongues, a longer gap is a new breath, the vibrato waits and grows; '
                'lanes (automation inst.lane.<name>): ' + json.dumps(mimic_perform.INFO['lanes']) + '. "perform": '
                '{...} sets performer params (defaults): ' + json.dumps(mimic_perform.DEFAULTS) + '; with perform on, '
                'params takes only ' + ', '.join(mimic_perform.MIMIC_OK) + '. Decaying profiles refuse perform.')
    if type in inst_mod.DRUM_DEFAULTS:
        return f"{type} params (defaults): " + json.dumps(inst_mod.DRUM_DEFAULTS[type]) + \
            " (times in s, freqs in Hz, drive in dB). A drum synth ignores note pitch (any pitch triggers it; put" \
            " several in a kit to map pitches). Velocity scales level gently: 127 = 0 dB, 100 = -1.4, 70 = -3.2," \
            " 45 = -5.2, 1 = -10.5 dB, so analyze_drums reads pattern o/- hits as x or X; for audible ghost notes" \
            " use a separate quieter kit entry or gain_db."
    raise OpError(f"unknown type {type!r}; types: synth sampler kit code " + ' '.join(inst_mod.DRUM_DEFAULTS))


@op(mutates=True)
def instrument_set(project: str, track: str, instrument, merge: bool = True) -> str:
    """Set a track's instrument (its sound). A change of type clears the track's model record (track_model).
    instrument_show shows the current one; track_set changes the mixer.

    Args:
        track: the track to change.
        instrument: a dict (instrument_help), 'preset:<name>' (presets_list) or 'track:<name>' (a copy of that track's).
        merge: True (default) deep-merges a dict's keys into the current instrument of the same type (an oscs list is
            replaced whole); False, a string or a new type replaces it.
    """
    P = _load(project)
    tr = P.track(track)
    if isinstance(instrument, str):
        new = _resolve_instrument(instrument, P)
    elif merge and tr.get('instrument') and instrument.get('type', tr['instrument']['type']) == tr['instrument']['type']:
        new = inst_mod.deep_merge(tr['instrument'], instrument)
        if 'oscs' in instrument:
            new['oscs'] = instrument['oscs']
        if 'map' in instrument:
            new['map'] = inst_mod.deep_merge(tr['instrument'].get('map', {}), instrument['map'])
        new = _resolve_instrument(new, P)
    else:
        new = _resolve_instrument(instrument, P)
    old = tr.get('instrument') or {}
    dropped = tr.get('model') and old.get('type') != new['type']
    if dropped:
        tr.pop('model')
    tr['instrument'] = new
    P.save()
    return f"instrument of {track!r} is now {new['type']}" + (
        f" (its model record no longer applies and was cleared: {provenance.of_track(tr, P.d, P.root)[1]})"
        if dropped else '')


@op(mutates=True)
def track_model(project: str, track: str, on=None, by: str = None) -> str:
    """Record what a track's sound is modeled on, shown by project_info and render, and read by `credits` to tell the
    sources a piece uses from the ones only consulted. Fits record it themselves (instrument_fit apply_to_track,
    track_fit apply=True); mimic profiles, measured library voices and imported samples need nothing.

    Args:
        track: the track whose model to record.
        on: what it was measured from: 'ref', 'ref:<stem>', 'sound:<name>', a file or folder path (a note after it in
            brackets), or a note; a list for several sources; 'designed' for a sound made on purpose; '' clears.
        by: how it was modeled (an op, a song script, 'ear exam').
    """
    P = _load(project)
    tr = P.track(track)
    ons = [str(x).strip() for x in on if str(x).strip()] if isinstance(on, (list, tuple)) else [(on or '').strip()]
    ons = [x for x in ons if x]
    if not ons:
        tr.pop('model', None)
        P.save()
        return f"cleared; {track!r} is now {' '.join(provenance.of_track(tr, P.d, P.root))}"
    if 'designed' in ons and len(ons) > 1:
        raise OpError("on='designed' stands alone: a designed sound has no sources (or list the sources it was "
                      "measured from, without 'designed')")
    for o in ons:
        if o.startswith('sound:') and o[6:] not in (P.d.get('sounds') or {}):
            raise OpError(f"no sound {o[6:]!r} in the bank (sound_list); sound_import the example first")
        is_ref = o == 'ref' or o.startswith('ref:')
        if is_ref and not P.d.get('reference'):
            raise OpError("the project has no reference; project_set(reference=<file>) or give the example's path")
        path = o.split(' (')[0].strip()                 # 'ref/birds/x.mp3 (a call profile)': the path, then a note
        looks_path = os.sep in path or '/' in path or os.path.splitext(path)[1].lower() in sourcesmod.MEDIA
        if looks_path and not is_ref and not o.startswith('sound:') and not any(
                os.path.exists(os.path.join(base, path)) for base in (P.root, sourcesmod.song_root(P.root))) \
                and not os.path.exists(path):
            raise OpError(f"{path!r} not found (looked in the project and the song folder); give an existing file "
                          f"or folder, 'ref', 'ref:<stem>', 'sound:<name>' or 'designed'")
    tr['model'] = {'on': ons[0] if len(ons) == 1 else ons, **({'by': by} if by else {})}
    P.save()
    return f"{track!r}: {' '.join(provenance.of_track(tr, P.d, P.root))}"


@op()
def credits(project: str, out: str = None, overwrite: bool = False, consulted: bool = False,
            format: str = 'md') -> str:
    """Write the piece's credits (CREDITS.md at the song root) from its SOURCES files (the recording, who made or played
    it, the licence, the link; columns about approval, local paths, dates and notes are left out), each track's model
    (measured from what, or designed) and its lineage (derived_from). Only the sources the piece uses are credited: a
    row is used when a track's model names its file, its folder or its id (track_model), a mimic profile or a sample
    came from it, or its table has an 'in the song' column saying yes. A plain list that repeats a table's rows (a
    SOURCES.txt of video ids) is left out. It says whether the piece holds any recorded audio (imported samples, audio
    clips) or only measurements rebuilt by synthesis. Files in ref/ with no SOURCES row are not credited: the reply
    lists them. Review the file before it goes public.

    The footer (format='footer', ledger:M254): made with ismail, the link, and how the sound was made, by counts only
    (no names, no paths), as text and as HTML. Reach for it whenever you build a listening page or post by hand: every
    page a person may pass on ends with it.

    Args:
        out: a path to write instead of CREDITS.md at the song root.
        overwrite: True replaces an existing file (it may have been edited by hand); False refuses.
        consulted: True adds the sources the piece does not use under 'Also consulted'.
        format: 'md' (default) writes CREDITS.md; 'footer' writes nothing and returns the footer a page people may share
            ends with.
    """
    P = _load(project)
    if format == 'footer':
        f = sourcesmod.footer(P.root, P.d)
        return '\n'.join([f"footer text: {f['text']}", f"footer html: {f['html']}",
                          "end every page a person may share with it (feedback_page adds it on its own)"])
    if format != 'md':
        raise OpError(f"format={format!r}: 'md' writes CREDITS.md, 'footer' returns the footer for a shared page")
    path = os.path.abspath(out) if out else os.path.join(sourcesmod.song_root(P.root), 'CREDITS.md')
    if os.path.exists(path) and not overwrite:
        raise OpError(f"{path} exists (it may have been edited by hand): pass overwrite=True to replace it, or "
                      f"out=<another path> to compare")
    text, warn = sourcesmod.credits_md(P.root, P.d, consulted=consulted)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf8', newline='\n') as f:
        f.write(text)
    s = sourcesmod.scan(P.root, P.d)
    L = [f"wrote {path}: {len(s['sources'])} SOURCES files, {len(s['files'])} files in ref/, "
         f"{len(P.d.get('tracks', {}))} parts" + (f", lineage {len(P.d.get('lineage', []))}" if P.d.get('lineage') else '')]
    audio = sourcesmod.plays_source_audio(P.d)
    L.append("  recorded audio in the piece: " + ('; '.join(f"{t} ({w})" for t, w in audio) if audio else
                                                 "none (it says the piece holds only measurements)"))
    L += [f"  {'NOT CREDITED' if not w.startswith('credited') else 'note'}: {w}" for w in warn]
    L.append("  review it before it goes public: credits name people and licences (CC BY and BY-SA require them)")
    return '\n'.join(L)


@op()
def instrument_show(project: str, track: str, full: bool = False) -> str:
    """Show one track's instrument as JSON. Reads only; instrument_set changes it, instrument_help explains its
    parameters, project_info lists every track's instrument type.

    Args:
        track: the track whose instrument to show (an audio-only track has none).
        full: True fills in every default parameter; False (default) shows only what was set.
    """
    P = _load(project)
    inst = P.track(track).get('instrument')
    if inst is None:
        return "(audio-only track, no instrument)"
    return json.dumps(inst_mod.normalize(inst) if full else inst, indent=1)


# ------------------------------------------------------------------ notes

@op(mutates=True)
def notes_write(project: str, track: str, bar: int, notes: str, mode: str = 'replace', bars: int = None,
                repeat: int = 1) -> str:
    """Write notes into one track starting at `bar`. One note per line or ';'-separated: '<beat> <pitch> <dur_beats>
    [vel] [@offset]', beat relative to the bar's beat 1 (0, 0.5, 1/3 ...), vel 1-127 (default 100). Chords: 'C4,E4,G4'.
    @offset nudges the sound off its beat in milliseconds ('@-40ms' = 40 ms early, so a late attack lands on the beat);
    the note still belongs to its beat. Warns when a kit track gets pitches its map lacks. pattern_write is quicker for
    drum steps; notes_copy repeats bars already written.

    Args:
        track: the track to write into.
        bar: the bar the block starts at (1-indexed).
        notes: the notes, in the format above.
        mode: 'replace' (default) first clears every note in the written span; 'add' merges with what is there.
        bars: the span's length in bars, for clearing and tiling; default the bars the notes cover.
        repeat: tile the block this many times, one span after another (default 1).
    """
    P = _load(project)
    tr = P.track(track)
    try:
        rel = parse_notes(notes, offsets=True)
    except NotationError as e:
        raise OpError(str(e))
    if not rel:
        raise OpError("no notes parsed; format '<beat> <pitch> <dur> [vel]' e.g. '0 E2 0.5 110; 0.5 E3 0.5'")
    span = bars or _span_bars(rel, P.bpb)
    base = P.bar_to_beat(bar)
    removed = 0
    written = 0
    for r in range(repeat):
        b0 = base + r * span * P.bpb
        if mode == 'replace':
            removed += _clear(tr, b0, b0 + span * P.bpb)
        for s, p, d, v, off in rel:
            tr['notes'].append([round(b0 + s, 6), p, d, v] + ([off] if off else []))
            written += 1
    tr['notes'].sort()
    P.save()
    msg = f"{track}: wrote {written} notes in bars {bar}-{bar + span * repeat - 1}" + (f", replaced {removed}" if removed else '')
    return msg + _kit_warning(tr, rel)


def _kit_warning(tr, rel):
    inst = tr.get('instrument') or {}
    if inst.get('type') == 'kit':
        mapped = {pitch_to_midi(k) for k in inst['map']}
        miss = sorted({n[1] for n in rel if n[1] not in mapped})
        if miss:
            return f"\nWARNING: pitches {[midi_to_name(m) for m in miss]} are not in the kit map (silent). mapped: " \
                   f"{[midi_to_name(m) for m in sorted(mapped)]}"
    return ''


@op(mutates=True)
def pattern_write(project: str, track: str, bar: int, lanes: dict, step: float = 0.25, repeat: int = 1,
                  mode: str = 'replace', dur: float = None) -> str:
    """Write a step pattern (drums, a rhythm) into one track: one lane of step characters per pitch. Pattern length
    (characters x step) sets the span; repeat tiles it. Warns when the span is not whole bars or a kit lacks a pitch.
    Reach for it for drum grooves (analyze_drums prints lanes to paste here); notes_write writes lines and chords.

    Args:
        track: the track to write into.
        bar: the bar the pattern starts at (1-indexed).
        lanes: {pitch: 'x...x...X...x..o'}: '.' rest, X accent 127, x 100, o 70, - 45, '_' ties onto the hit before;
            spaces and | are ignored.
        step: beats per character (0.25 = 16ths, the default).
        repeat: tile the pattern this many times (default 1).
        mode: 'replace' (default) first clears notes on the lanes' pitches over the span; 'add' merges.
        dur: every hit's length in beats; default one step (each '_' adds a step).
    """
    P = _load(project)
    tr = P.track(track)
    rel = []
    span_beats = 0
    for pitch, pat in lanes.items():
        try:
            m = pitch_to_midi(pitch)
            hits, length = parse_steps(pat, step, dur)
        except NotationError as e:
            raise OpError(str(e))
        span_beats = max(span_beats, length)
        rel += [(s, m, d, v) for s, d, v in hits]
    span = max(1, math.ceil(span_beats / P.bpb - 1e-9))
    base = P.bar_to_beat(bar)
    removed = 0
    pitches = {pitch_to_midi(p) for p in lanes}
    for r in range(repeat):
        b0 = base + r * span_beats
        if mode == 'replace':
            before = len(tr['notes'])
            tr['notes'] = [n for n in tr['notes'] if not (b0 <= n[0] < b0 + span_beats and n[1] in pitches)]
            removed += before - len(tr['notes'])
        for s, p, d, v in rel:
            tr['notes'].append([round(b0 + s, 6), p, d, v])
    tr['notes'].sort()
    P.save()
    end_bar = bar + math.ceil(span_beats * repeat / P.bpb - 1e-9) - 1
    odd = abs(span_beats / P.bpb - round(span_beats / P.bpb)) > 1e-6
    return f"{track}: {len(rel) * repeat} hits in bars {bar}-{end_bar} (lanes {list(lanes)})" + \
        (f", replaced {removed} on those pitches" if removed else '') + _kit_warning(tr, rel) + \
        (f"\nWARNING pattern is {span_beats:g} beats, not a whole number of bars ({P.bpb} beats each): it spills "
         f"into bar {end_bar} and a later write there will overwrite it" if odd else '')


@op()
def notes_read(project: str, track: str, bars: list = None, view: str = 'list', step: float = 0.25) -> str:
    """Read one track's notes. Reads only. A track offset is named on the first line.

    Args:
        track: the track to read.
        bars: [a, b], 1-indexed and inclusive; default the whole song.
        view: 'list' (default: bar, beat in the bar, pitch, dur, vel, @offset when nudged; 300 notes at most), 'roll'
            (ASCII piano roll on the beats, 8 bars at most), or 'rel' (notes_write format relative to bar a: copy, edit,
            write back).
        step: beats per character of the roll view (default 0.25).
    """
    P = _load(project)
    tr = P.track(track)
    a, b = bars or [1, P.d['length_bars']]
    b0, b1 = P.bar_to_beat(a), P.bar_to_beat(b + 1)
    sel = [n for n in tr['notes'] if b0 <= n[0] < b1]
    toff = (f"(track offset {tr['offset_ms']:+g} ms: every sound of {track} lands that far from its beat)\n"
            if tr.get('offset_ms') else '')
    if view == 'roll':
        if b - a + 1 > 8:
            raise OpError("roll view is limited to 8 bars; narrow `bars`")
        head = f"{track} bars {a}-{b} (one char per {step:g} beat; # = note start, = = held)"
        return toff + head + '\n' + piano_roll(sel, b0, b1 - b0, step, P.bpb)
    if view == 'rel':
        return toff + ('\n'.join(f"{fmt_num(n[0] - b0)} {midi_to_name(n[1])} {fmt_num(n[2])} {n[3]}"
                                 + (f" {fmt_offset(n[4])}" if len(n) > 4 and n[4] else '') for n in sel) or '(empty)')
    if len(sel) > 300:
        return toff + format_notes(sel[:300], P.bpb) + f"\n... {len(sel) - 300} more; narrow `bars`"
    return toff + (format_notes(sel, P.bpb) or '(no notes in range)')


@op(mutates=True)
def notes_clear(project: str, track: str, bars: list, pitches: list = None) -> str:
    """Delete the notes that start in bars [a, b] of one track, optionally only some pitches; undo restores them. A note
    that starts earlier and rings into the span stays. notes_write(mode='replace') clears and writes in one call.

    Args:
        track: the track to clear.
        bars: [a, b], 1-indexed and inclusive.
        pitches: only these pitches (names or MIDI numbers); default every pitch.
    """
    P = _load(project)
    tr = P.track(track)
    b0, b1 = P.bar_to_beat(bars[0]), P.bar_to_beat(bars[1] + 1)
    ps = {pitch_to_midi(p) for p in pitches} if pitches else None
    before = len(tr['notes'])
    tr['notes'] = [n for n in tr['notes'] if not (b0 <= n[0] < b1 and (ps is None or n[1] in ps))]
    P.save()
    return f"{track}: removed {before - len(tr['notes'])} notes from bars {bars[0]}-{bars[1]}"


@op(mutates=True)
def notes_copy(project: str, track: str, from_bars: list, to_bar: int, times: int = 1, to_track: str = None,
               transpose: int = 0, mode: str = 'replace') -> str:
    """Copy the notes in bars [a, b] of one track to start at another bar, on the same track or another, tiled `times`;
    nudges (@offset) come along. Changes the destination track. notes_transform edits notes in place instead.

    Args:
        track: the track to copy from.
        from_bars: [a, b], 1-indexed and inclusive.
        to_bar: the bar the first copy starts at.
        times: how many copies, end to end (default 1).
        to_track: the track to copy into; default the source track.
        transpose: semitones to shift the copies (default 0).
        mode: 'replace' (default) clears each copy's span on the destination first; 'add' merges.
    """
    P = _load(project)
    src = P.track(track)
    dst = P.track(to_track or track)
    a, b = from_bars
    b0, b1 = P.bar_to_beat(a), P.bar_to_beat(b + 1)
    block = [n for n in src['notes'] if b0 <= n[0] < b1]
    span = b1 - b0
    for r in range(times):
        d0 = P.bar_to_beat(to_bar) + r * span
        if mode == 'replace':
            _clear(dst, d0, d0 + span)
        for n in block:
            dst['notes'].append([round(d0 + n[0] - b0, 6), n[1] + transpose, n[2], n[3]] + list(n[4:5]))
    dst['notes'].sort()
    P.save()
    return f"copied {len(block)} notes x{times} from {track} bars {a}-{b} to {to_track or track} bar {to_bar}" \
           f"-{to_bar + (b - a + 1) * times - 1}"


@op(mutates=True)
def notes_transform(project: str, track: str, bars: list, transpose: int = 0, velocity: int = None,
                    vel_scale: float = None, shift_beats: float = 0.0, quantize: float = None, dur_scale: float = None,
                    dur_set: float = None, legato: bool = False, pitches: list = None,
                    offset_ms: float = None) -> str:
    """Edit the notes that start in bars [a, b] of one track, in place: pitch, velocity, timing, length and nudge in one
    call. quantize runs before shift_beats, and legato last. notes_copy copies notes elsewhere; track_set(offset_ms=)
    moves a whole track.

    Args:
        track: the track to edit.
        bars: [a, b], 1-indexed and inclusive.
        transpose: semitones up, negative down (default 0).
        velocity: set every velocity to this (1-127).
        vel_scale: multiply every velocity by this (kept within 1-127).
        shift_beats: move the notes by this many beats, negative = earlier.
        quantize: snap starts to this grid in beats (0.25 = 16ths); a note's @offset is kept, so a nudge survives.
        dur_scale: multiply every length by this.
        dur_set: set every length to this many beats.
        legato: True sets each note's length to reach the next start among the edited notes (the last keeps its own).
        pitches: edit only these pitches (names or MIDI numbers); default every pitch.
        offset_ms: set each note's nudge in ms, negative = earlier; 0 removes it.
    """
    P = _load(project)
    tr = P.track(track)
    b0, b1 = P.bar_to_beat(bars[0]), P.bar_to_beat(bars[1] + 1)
    ps = {pitch_to_midi(p) for p in pitches} if pitches else None
    sel = [n for n in tr['notes'] if b0 <= n[0] < b1 and (ps is None or n[1] in ps)]
    for n in sel:
        n[1] += transpose
        if quantize:
            n[0] = round(round(n[0] / quantize) * quantize, 6)
        n[0] = round(n[0] + shift_beats, 6)
        if velocity is not None:
            n[3] = velocity
        if vel_scale:
            n[3] = int(np.clip(round(n[3] * vel_scale), 1, 127))
        if dur_scale:
            n[2] *= dur_scale
        if dur_set:
            n[2] = dur_set
        if offset_ms is not None:
            from .notation import parse_offset
            try:
                parse_offset(f"@{offset_ms}")
            except NotationError as e:
                raise OpError(str(e))
            del n[4:]
            if offset_ms:
                n.append(float(offset_ms))
    if legato:
        starts = sorted({n[0] for n in sel})
        for n in sel:
            nxt = [s for s in starts if s > n[0]]
            if nxt:
                n[2] = nxt[0] - n[0]
    tr['notes'].sort()
    P.save()
    return f"{track}: transformed {len(sel)} notes in bars {bars[0]}-{bars[1]}"


# ------------------------------------------------------------------ fx & automation

def _fx_list(P, target):
    if target == 'master':
        return P.d['master'].setdefault('fx', [])
    if target.startswith('bus:'):
        b = target[4:]
        if b not in P.d['buses']:
            raise OpError(f"no bus {b!r}; buses: {list(P.d['buses'])}")
        return P.d['buses'][b].setdefault('fx', [])
    return P.track(target).setdefault('fx', [])


@op(mutates=True)
def fx_add(project: str, target: str, fx: dict, index: int = None) -> str:
    """Add an effect to one chain: a track's, a bus's or the master's. Warns when the master gets a second limiter.
    fx_set changes an effect's params; fx_remove drops one.

    Args:
        target: '<track>', 'bus:<name>' or 'master'.
        fx: {'type': ..., params}; fx_help lists the types and their defaults.
        index: position in the chain, 0 first; default the end.
    """
    P = _load(project)
    lst = _fx_list(P, target)
    try:
        fxmod.normalize(fx)
    except fxmod.FxError as e:
        raise OpError(str(e))
    if fx['type'] == 'compressor' and fx.get('sidechain'):
        P.track(fx['sidechain'])
    if fx['type'] == 'duck' and fx.get('source'):
        P.track(fx['source'])
    if fx['type'] == 'autotune' and fx.get('notes_from'):
        P.track(fx['notes_from'])
    i = len(lst) if index is None else index
    lst.insert(i, fx)
    P.save()
    chain = ', '.join(f"{j}:{f['type']}" for j, f in enumerate(lst))
    out = f"{target}: fx chain now [{chain}]"
    lims = [j for j, f in enumerate(lst) if f['type'] == 'limiter']
    if target == 'master' and fx['type'] == 'limiter' and len(lims) > 1:
        out += (f"\nnote: the master has {len(lims)} limiters (#{', #'.join(map(str, lims))}); #{lims[0]} is likely the "
                f"project's default safety limiter, ahead of the rest of the chain. fx_remove target='master' "
                f"index={lims[0]} drops it (or start with project_new(master_limiter=False))")
    return out


@op(mutates=True)
def fx_set(project: str, target: str, index: int, params: dict) -> str:
    """Set params of one effect already in a chain, merged into what it has (the rest stay). fx_add adds an effect,
    fx_remove drops one, automation_set moves a param over time.

    Args:
        target: '<track>', 'bus:<name>' or 'master'.
        index: the effect's position in that chain, 0 first (project_info shows 'index:type').
        params: {param: value} to change; fx_help(type=) lists each type's params.
    """
    P = _load(project)
    lst = _fx_list(P, target)
    if not 0 <= index < len(lst):
        raise OpError(f"{target} has fx indices 0..{len(lst) - 1}: {[f['type'] for f in lst]}")
    new = dict(lst[index], **params)
    try:
        fxmod.normalize(new)
    except fxmod.FxError as e:
        raise OpError(str(e))
    lst[index] = new
    P.save()
    return f"{target} fx {index} ({new['type']}) updated"


@op(mutates=True)
def fx_remove(project: str, target: str, index: int) -> str:
    """Remove one effect from a chain. On a track, automation on later fx indices is re-pointed automatically and the
    removed effect's own automation is dropped.

    Args:
        target: '<track>', 'bus:<name>' or 'master'.
        index: the effect's position in that chain, 0 first.
    """
    P = _load(project)
    lst = _fx_list(P, target)
    if not 0 <= index < len(lst):
        raise OpError(f"{target} has fx indices 0..{len(lst) - 1}")
    removed = lst.pop(index)
    if target in P.d['tracks']:
        auto = P.d['tracks'][target].get('automation', {})
        newauto = {}
        for k, v in auto.items():
            if k.startswith('fx.'):
                _, i, p = k.split('.', 2)
                i = int(i)
                if i == index:
                    continue
                k = f"fx.{i - 1 if i > index else i}.{p}"
            newauto[k] = v
        P.d['tracks'][target]['automation'] = newauto
    P.save()
    return f"removed {removed['type']} from {target}"


@op()
def fx_help(project: str = None, type: str = None) -> str:
    """Show the effect types with their default params and the params automation_set can move. Reads only; fx_add adds
    one.

    Args:
        project: not used: the effects are the same for every project.
        type: one effect type; default every type.
    """
    types = [type] if type else list(fxmod.FX_DEFAULTS)
    out = []
    for t in types:
        if t not in fxmod.FX_DEFAULTS:
            raise OpError(f"unknown fx {t!r}; types: {', '.join(fxmod.FX_DEFAULTS)}")
        out.append(f"{t}: {json.dumps(fxmod.FX_DEFAULTS[t])}  automatable: {list(fxmod.AUTOMATABLE.get(t, ()))}")
        if t in rigmod.DOCS:
            out.append(f"    {rigmod.DOCS[t]}")
        if t in fxmod._spatial.DOCS:
            out.append(f"    {fxmod._spatial.DOCS[t]}")
    out.append("notes: compressor.sidechain = track name; duck.source = track name (ducks on its note-ons) or every_beats;"
               " gate.pattern uses step chars; vocoder.modulator = track name or 'sound:<name>'; "
               "autotune: on a vocal track, pitch onto key + scale (major, minor, chromatic, dorian, blues ...), or "
               "notes_from = a track whose notes it follows; speed_ms 0 = hard robot snap, 20-60 firm, 100+ keeps "
               "vibrato; formant = semitones to move the voice's character without its pitch (needs pyworld); eq.bands = "
               "[{type: peak|lowshelf|highshelf|lowcut|highcut|notch|bandpass, freq, gain_db, q, slope 12|24}]")
    return '\n'.join(out)


INST_CONTINUOUS = ('filter.cutoff', 'filter.res', 'drive', 'gain_db', 'noise', 'pitch')


@op(mutates=True)
def automation_set(project: str, track: str, param: str, points: list, mode: str = 'replace') -> str:
    """Automate one parameter over time on a track, a bus or the master: linear between points (log for Hz params), held
    before the first and after the last. automation_read shows the lanes, automation_clear removes them; fx_set sets a
    fixed value instead.

    Args:
        track: a track, 'master' (volume_db only: a fade) or 'bus:<name>' (volume_db or fx.<index>.<param>, e.g. a
            filter sweep on a drum bus).
        param: 'volume_db' (a dB OFFSET on the fader: 0 unchanged, -30 a fade out), 'pan', 'inst.<path>'
            (instrument_help), 'inst.lane.<name>' (a performer voice's lane, voice_help) or 'fx.<index>.<param>'.
        points: [[bar, value], ...]; fractional bars allowed (17.5 = beat 3 of bar 17).
        mode: 'replace' (default) rewrites the lane; 'merge' keeps existing points outside the new points' span.
    """
    P = _load(project)
    if track == 'master':
        if param != 'volume_db':
            raise OpError("the master accepts only 'volume_db' automation (a dB offset, e.g. a fade out)")
        tr = P.d['master']
    elif track.startswith('bus:'):
        tr = _bus(P, track)
        if not (param == 'volume_db' or param.startswith('fx.')):
            raise OpError("a bus accepts 'volume_db' or 'fx.<index>.<param>' automation")
    else:
        tr = P.track(track)
    if param in ('volume_db', 'pan'):
        pass
    elif param.startswith('inst.'):
        pp = param[5:]
        if pp.startswith('lane.') and len(pp) > 5:
            pass  # expression lane of a performer voice (bend, vib, mute ...): see voice_help(<voice>)
        elif not (pp in INST_CONTINUOUS or (pp.startswith('oscs.') and pp.split('.')[-1] in ('level', 'pw', 'fm_amount'))):
            raise OpError(f"inst param {pp!r} is not automatable; use one of {INST_CONTINUOUS} or oscs.N.level|pw|fm_amount")
    elif param.startswith('fx.'):
        try:
            _, i, pname = param.split('.', 2)
            f = tr['fx'][int(i)]
        except (ValueError, IndexError):
            raise OpError(f"bad fx param {param!r}; track fx: {[(j, f['type']) for j, f in enumerate(tr.get('fx', []))]}")
        if pname not in fxmod.AUTOMATABLE.get(f['type'], ()):
            raise OpError(f"{f['type']}.{pname} not automatable; automatable: {fxmod.AUTOMATABLE.get(f['type'], ())}")
    else:
        raise OpError("param must be volume_db, pan, inst.<path> or fx.<index>.<param>")
    beats = [[round(P.bar_to_beat(b), 6), float(v)] for b, v in points]
    auto = tr.setdefault('automation', {})
    if mode == 'merge' and param in auto:
        lo, hi = min(b for b, _ in beats), max(b for b, _ in beats)
        beats = sorted([p for p in auto[param] if not lo <= p[0] <= hi] + beats)
    auto[param] = sorted(beats)
    P.save()
    return f"{track}.{param}: {len(beats)} points from bar {points[0][0]} to {points[-1][0]}"


def _bus(P, track):
    b = track[4:]
    if b not in P.d.get('buses', {}):
        raise OpError(f"no bus {b!r}; buses: {list(P.d.get('buses', {})) or 'none'} (bus_add to create)")
    return P.d['buses'][b]


@op(mutates=True)
def automation_clear(project: str, track: str, param: str = None) -> str:
    """Remove automation from a track, a bus or the master: one param's lane, or every lane.

    Args:
        track: a track, 'master' or 'bus:<name>'.
        param: the lane to remove ('volume_db', 'fx.0.cutoff' ...); default every lane.
    """
    P = _load(project)
    tr = P.d['master'] if track == 'master' else _bus(P, track) if track.startswith('bus:') else P.track(track)
    if param:
        tr.get('automation', {}).pop(param, None)
    else:
        tr['automation'] = {}
    P.save()
    return f"cleared automation {param or '(all)'} on {track}"


@op()
def automation_read(project: str, track: str) -> str:
    """List the automation lanes on a track, a bus or the master as [bar, value] points. Reads only.

    Args:
        track: a track, 'master' or 'bus:<name>'.
    """
    P = _load(project)
    tr = P.d['master'] if track == 'master' else _bus(P, track) if track.startswith('bus:') else P.track(track)
    auto = tr.get('automation', {})
    return '\n'.join(f"{k}: " + ' '.join(f"[{fmt_num(b / P.bpb + 1)}, {fmt_num(v)}]" for b, v in pts)
                     for k, pts in auto.items()) or '(none)'


# ------------------------------------------------------------------ sounds

def _write_sound(P, name, y, sr, note=''):
    from .render import write_wav
    rel = os.path.join('sounds', f"{name}.wav")
    write_wav(os.path.join(P.root, rel), y, sr)
    P.d.setdefault('sounds', {})[name] = {"file": rel.replace('\\', '/'), "note": note,
                                          "sec": round(y.shape[1] / sr, 3)}


@op(mutates=True)
def sound_make(project: str, name: str, instrument, notes: str = '0 C4 1', fx: list = None, tail_sec: float = 1.0,
               normalize: bool = True, describe: bool = True) -> str:
    """Synthesize a sound into the project's bank: play `notes` on `instrument` through `fx`. Use it as a sampler
    source, a wavetable, a vocoder modulator or an audio clip (audio_place); sound_import brings in recorded audio
    instead. Returns a timbre description of the result.

    Args:
        name: the bank name (sound:<name>); a sound of that name is replaced.
        instrument: a dict (instrument_help), 'preset:<name>' or 'track:<name>'.
        notes: notes_write format, beats at the project tempo (default '0 C4 1': one beat of C4).
        fx: an fx chain to play it through, a list of fx dicts (fx_help).
        tail_sec: seconds kept after the last note ends; trailing silence is cut.
        normalize: True (default) scales the peak to about -1 dBFS.
        describe: True (default) adds the timbre description to the reply.
    """
    from .render import Renderer
    P = _load(project)
    inst = _resolve_instrument(instrument, P)
    tmp = {"bpm": P.d['bpm'], "beats_per_bar": P.bpb, "sr": 44100, "offset_sec": 0.0, "tail_sec": tail_sec,
           "tracks": {"x": {"instrument": inst, "notes": [], "fx": fx or []}}, "buses": {}, "master": {"fx": []},
           "sounds": P.d.get('sounds', {})}
    try:
        rel = parse_notes(notes)
    except NotationError as e:
        raise OpError(str(e))
    tmp['tracks']['x']['notes'] = [[s, p, d, v] for s, p, d, v in rel]
    end = max(s + d for s, _, d, _ in rel)
    tmp['length_bars'] = max(1, math.ceil(end / P.bpb))
    R = Renderer(tmp, P.root, cache=False)
    y, _ = R.run()
    # trim to notes + tail and strip trailing silence
    n = int((end * 60 / P.d['bpm'] + tail_sec) * 44100)
    y = y[:, :n]
    a = np.max(np.abs(y), axis=0)
    nz = np.nonzero(a > 1e-4)[0]
    if len(nz) == 0:
        raise OpError("the sound rendered silent; check instrument levels/notes")
    y = y[:, :nz[-1] + 1]
    if normalize:
        y = y / (np.max(np.abs(y)) + 1e-12) * 0.891
    _write_sound(P, name, y, 44100, note=f"made from {inst['type']}")
    P.save()
    msg = f"sound {name!r}: {y.shape[1] / 44100:.2f}s"
    if describe:
        _, txt = A.timbre(os.path.join(P.root, P.d['sounds'][name]['file']), 0, y.shape[1] / 44100)
        msg += '\n' + txt
    return msg


@op(mutates=True)
def sound_import(project: str, name: str, source: str, start_sec: float = None, end_sec: float = None,
                 bars: list = None, normalize: bool = False) -> str:
    """Import audio into the project's bank from a file or any analysis source, whole or a slice. Warns on capture
    faults (peaks flattened by a browser mic or a limiter, nothing above 8 kHz from a Bluetooth mic) before the sound is
    measured or played as a sample. sound_make synthesizes one instead.

    Args:
        name: the bank name (sound:<name>); a sound of that name is replaced.
        source: an analysis source (render, ref, ref:vocals, track:<name>, sound:<name>) or a file path.
        start_sec: the slice's start, in seconds into the source; default its start.
        end_sec: the slice's end, in seconds into the source; default its end.
        bars: [a, b] inclusive on the project grid, in place of start_sec/end_sec.
        normalize: True scales the peak to about -1 dBFS; False (default) keeps the level.
    """
    import soundfile as sf
    P = _load(project)
    path, g = P.source(source, bars)
    y, sr = sf.read(path, dtype='float64', always_2d=True)
    y = y.T
    if bars:
        start_sec, end_sec = g.bar_time(bars[0]), g.bar_time(bars[1] + 1)
    a = int((start_sec or 0) * sr)
    b = int(end_sec * sr) if end_sec else y.shape[1]
    y = y[:, a:b]
    if y.shape[0] == 1:
        y = np.vstack([y, y])
    from . import capture
    warn = capture.check(y, sr)['warnings']                 # before normalizing, which would move the plateau
    if normalize:
        y = y / (np.max(np.abs(y)) + 1e-12) * 0.891
    _write_sound(P, name, y, sr, note=f"imported from {source}")
    P.save()
    return f"sound {name!r}: {y.shape[1] / sr:.2f}s from {source}" + ''.join(f"\nRECORDING WARNING: {w}" for w in warn)


@op()
def sound_list(project: str) -> str:
    """List the project's sound bank: each sound's name, length in seconds and where it came from. Reads only. Use a
    sound as 'sound:<name>' (analysis, a sampler's sound) or with audio_place; sound_make and sound_import add to it."""
    P = _load(project)
    s = P.d.get('sounds', {})
    return '\n'.join(f"{k:<20} {v.get('sec', '?')}s  {v.get('note', '')}" for k, v in s.items()) or '(empty bank)'


@op(mutates=True)
def audio_place(project: str, track: str, sound: str, bar: float, gain_db: float = 0.0, offset_sec: float = 0.0,
                length_beats: float = None) -> str:
    """Place a bank sound on a track's timeline as an audio clip. It plays at render, moved by the track's offset_ms.

    Args:
        track: the track the clip goes on.
        sound: a bank sound's name (sound_list).
        bar: where it starts, in bars; fractional ok (5.5 = beat 3 of bar 5 in 4/4).
        gain_db: the clip's level in dB (default 0).
        offset_sec: seconds skipped at the sound's start (default 0).
        length_beats: play at most this many beats of it; default the whole sound.
    """
    P = _load(project)
    tr = P.track(track)
    if sound not in P.d.get('sounds', {}):
        raise OpError(f"no sound {sound!r}; sound_list")
    tr.setdefault('audio', []).append({"sound": sound, "at_beat": P.bar_to_beat(bar), "gain_db": gain_db,
                                       "offset_sec": offset_sec, "length_beats": length_beats})
    P.save()
    return f"{track}: placed {sound} at bar {bar}"


# ------------------------------------------------------------------ render

@op()
def render(project: str, bars: list = None, tracks: list = None, stems: bool = False, out: str = None,
           cache: bool = True, mp3: str = 'none', wait: str = '10m') -> str:
    """Render the project to renders/latest.wav (and renders/<out>.wav). Analysis of a windowed render and its stems
    still uses song bar numbers (bars outside the window raise). Returns levels, clipping and timing; with a reference,
    whether it was compared since this render; after an mp3 or a named render, a "hear it" block: the file's full path,
    what is up now to hear it on (the phone page, the stage, a live engine, a feedback round) and one option chosen from
    that state.

    Args:
        bars: [a, b] inclusive: render only that window (fast iteration); default the whole song.
        tracks: render only these tracks (+ their sidechain sources, which stay silent); default every track.
        stems: True also writes a file per track and bus to renders/stems/, for analysis as 'track:<name>'.
        out: a name for a kept copy, renders/<out>.wav (or .mp3).
        cache: True (default) reuses unchanged tracks from the track cache; False renders all and skips the cache (less
            disk).
        mp3: 'none' (default), 'also' (renders/<out or latest>.mp3 next to the wav) or 'only' (the named render as mp3
            only; latest.wav is always written); needs ffmpeg (on PATH, or the ffmpeg setting).
        wait: when the machine is busy, stand in line this long ('10m' default, '0' refuses at once). A bare number is
            minutes: wait='10' is ten minutes; for seconds write wait='600s'.
    """
    if mp3 not in ('none', 'also', 'only'):
        raise OpError("mp3 must be 'none', 'also' (wav + mp3) or 'only' (the named render as mp3 only)")
    from .render import Renderer, write_wav, write_renders, prune_cache, RenderError
    wait_s = wait_seconds(wait)
    P = _load(project)
    if tracks:
        for t in tracks:
            P.track(t)
    try:
        R = Renderer(P.d, P.root, bars[0] if bars else None, (bars[1] + 1) if bars else None, tracks, cache)
        cache_gb, out_gb = _render_disk_gb(P.d, R.n, tracks, cache, stems, out and mp3 != 'only')
        t_line = time.time()
        with machine.slot('cpu', f"render {os.path.basename(P.root)}" + (f" bars {bars[0]}-{bars[1]}" if bars else ''),
                          mem_gb=_render_gb(P.d, R.n, tracks), disk_gb=cache_gb + out_gb, disk_path=P.root,
                          disk_hint=(f"cache=False skips the track cache ({cache_gb:.1f} GB of it)" if cache_gb else
                                     '') + (", a shorter window (bars=) writes less" if not bars else ''),
                          wait=wait_s):     # a newcomer's agent stands in line, as sketch's renders do (ledger:M152)
            waited = time.time() - t_line
            y, st = R.run()
    except (RenderError, fxmod.FxError, inst_mod.InstrumentError) as e:
        raise OpError(f"render failed: {e}")
    rd = os.path.join(P.root, 'renders')
    written = ['latest.wav'] + ([out + '.wav'] if out and mp3 != 'only' else [])
    write_renders(rd, y, R.sr, out if out and mp3 != 'only' else None)
    # stems and the window record first: a failed mp3 must not lose them (ledger:M373)
    if stems:
        sd = os.path.join(rd, 'stems')
        os.makedirs(sd, exist_ok=True)
        for k, v in st.items():
            write_wav(os.path.join(sd, k.replace(':', '_') + '.wav'), v, R.sr)
            written.append('stems/' + k.replace(':', '_') + '.wav')
    _record_window(rd, written, None if R.full else
                   {'bars': [bars[0], min(bars[1], P.d['length_bars'])], 'start_sec': R.offset + R.win_b0 * R.spb})
    mp3_note = ''
    if mp3 != 'none':
        from .render import write_mp3
        name = (out or 'latest') + '.mp3'
        try:
            write_mp3(os.path.join(rd, 'latest.wav'), os.path.join(rd, name))
        except RuntimeError as e:
            raise OpError(f"render finished (renders/latest.wav{', stems/' if stems else ''}) but the mp3 failed: {e}")
        from .tags import tag_mp3
        song = P.d.get('name') or settings.song_name(P.root)
        tag_mp3(os.path.join(rd, name), title=song if not out or out == 'latest' else f"{song} ({out})",
                artist=P.d.get('artist'), album=P.d.get('album') or song)
        mp3_note = f" + renders/{name} (tagged: {song}, made with ismail)"
    prune_cache(P.root)
    peak = 20 * np.log10(np.max(np.abs(y)) + 1e-12)
    clip = float(np.mean(np.abs(y) >= 0.999)) * 100
    from .master import true_peak_db
    tp = true_peak_db(y.T)      # 4x oversampled: a sample-peak limiter lets bright sounds over between samples
    try:
        import pyloudnorm as pyln
        lufs = pyln.Meter(R.sr).integrated_loudness(y.T)
    except Exception:
        lufs = float('nan')
    L = [f"rendered {y.shape[1] / R.sr:.1f}s" + (f" (bars {bars[0]}-{bars[1]})" if bars else '') +
         f" in {R.elapsed:.1f}s -> renders/latest.wav{' + renders/' + out + '.wav' if out and mp3 != 'only' else ''}{mp3_note}",
         f"master: {lufs:.1f} LUFS, peak {peak:.1f} dBFS, true peak {tp:.1f} dBTP"
         + (f", CLIPPING {clip:.2f}% of samples (lower levels or add limiter)" if clip > 0.001 else
            ", over -1 dBTP: an mp3 of it can clip (the master limiter with true_peak=True and ceiling_db -1.5, or "
            "master_cue for delivery)" if tp > -1.0 else '')]
    if waited >= 5:
        L.append(f"  waited {waited / 60:.1f} min in line for the machine (wait='0' refuses at once instead)")
    if R.full and lufs < -20:
        L.append(f"  QUIET: {lufs:.1f} LUFS is under every genre target (classical and ambient sit at -18 to -16): raise "
                 f"the master (limiter gain_db) or the faders; at low playback volume this reads as nothing")
    L.append("  per track, post-fader (after its fx and its fader, then scaled by the master chain's gain; buses listed"
             " as bus:<name>; a track routed to a bus is read before the bus's fader, and is in the bus's line too):")
    for k, v in st.items():
        pk = 20 * np.log10(np.max(np.abs(v)) + 1e-12)
        rms = 10 * np.log10(np.mean(v ** 2) + 1e-12)
        s = R.stats.get(k, {})
        src = P.d.get('buses', {}).get(k[4:], {}) if k.startswith('bus:') else P.d['tracks'].get(k, {})
        fader = f"  fader {src.get('volume_db', 0.0):+.1f}" + (' (automated)' if (src.get('automation') or {}).get('volume_db') else '')
        # stems carry the master chain's gain; HOT reads the track before it, so a master gain ahead of a clipper
        # does not make every part look hot (ledger:M337)
        pre = R.pre_master_peak.get(k, pk)
        L.append(f"  {k:<14} peak {pk:6.1f} rms {rms:6.1f} dB{fader}" + (f"  ({'cached' if s.get('cached') else 'rendered in ' + str(s['sec']) + 's'})" if s else '')
                 + (f"  (peak {pre:.1f} before the master chain)" if abs(pre - pk) >= 1.0 else '')
                 + ('  SILENT - check notes/instrument/mute' if pk < -90 else '')
                 + (f"  HOT: this part alone reaches full scale; lower it {pre + 3:.1f} dB (track_set volume_db) so "
                    f"it peaks near -3 and the limiter is not flattening it" if pre > HOT_DB and k != 'master'
                    and not k.startswith('bus:') else ''))
    for (trk, i), gr in R.gain_reduction.items():
        if gr < -0.5:
            L.append(f"  {trk} fx {i}: max gain reduction {gr:.1f} dB")
    for trk, lines in R.notes_report.items():
        for ln in lines[:3]:
            L.append(f"  {trk}: {ln}")
    for trk, k in R.early.items():
        L.append(f"  {trk}: {k} nudged notes would sound before 0 s and start at 0 s instead; "
                 f"project_set(offset_sec=...) a little later than now gives their lead-in room")
    mfx = [f.get('type') for f in P.d.get('master', {}).get('fx', [])]
    if 'limiter' not in mfx:
        L.append("  master: no limiter (fx_add target='master' fx={'type': 'limiter', 'ceiling_db': -0.3} catches peaks)")
    elif not any(t == 'master' and gr < -0.5 for (t, _), gr in R.gain_reduction.items()):
        L.append("  master limiter: idle (gain reduction under 0.5 dB)")
    else:
        L.append("  master limiter is working, so the peaks above carry its reduction: lowering one fader also eases the"
                 " limiter, and that part's peak drops by less than the fader moved. A part over 0 dB here would reach"
                 " the limiter on its own; it is not a clip")
    short = provenance.summary(P.d, P.root, tracks)[1]
    if short:
        L.append(short)
    short = sourcesmod.summary(P.root, P.d)[1]
    if short:
        L.append(short)
    from . import replies                # ledger:M245 B, M247: lines read from the live state, never "at step 8"
    ref_line = replies.reference_line(P.root, P.d)
    if ref_line:
        L.append(ref_line)
    if stems:
        L += replies.balance_lines(P)
    if not bars and len(P.d.get('tracks') or {}) >= 3:
        mv = replies.moves_line(P.d)
        if mv:
            L.append(mv)
    heard = (os.path.join(rd, (out or 'latest') + '.mp3') if mp3 != 'none' else
             os.path.join(rd, out + '.wav') if out else None)
    if heard:
        L.append(replies.hear_it(P.root, heard, P.d))
    return '\n'.join(L)


def _render_gb(d, n, only=None):
    """Peak memory estimate of one render of n samples (ismail.machine.render_memory_gb)."""
    from .render import Renderer
    tracks = [t for k, t in d['tracks'].items() if only is None or k in only]
    deps = set().union(*(Renderer.deps(None, t) for t in d['tracks'].values()))
    chains = [t.get('fx', []) for t in d['tracks'].values()] + [b.get('fx', []) for b in d.get('buses', {}).values()]
    tp = any(f.get('type') == 'limiter' and f.get('true_peak') for c in chains + [d['master'].get('fx', [])] for f in c)
    return machine.render_memory_gb(n, len(tracks), len(d.get('buses', {})), len(deps), tp)


def _render_disk_gb(d, n, only, cache, stems, named):
    """-> (GB the track cache may write: float32 per track, at most every track; GB of wav: 24-bit latest.wav, the
    named copy, the stems)."""
    k = len([t for t in d['tracks'] if only is None or t in only])
    cache_gb = k * n * 2 * 4 / 2 ** 30 if cache else 0.0
    wavs = 1 + bool(named) + ((k + len(d.get('buses', {}))) if stems else 0)
    return cache_gb, wavs * n * 2 * 3 / 2 ** 30


def _record_window(rd, files, window):
    """Remember where each written file starts in the song (full renders start at song t=0 and are not listed)."""
    wf = os.path.join(rd, WINDOWS_FILE)
    try:
        with open(wf, encoding='utf8') as f:
            d = json.load(f)
    except (OSError, ValueError):
        d = {}
    for k in files:
        d.pop(k, None)
        if window:
            d[k] = window
    with open(wf, 'w', encoding='utf8') as f:
        json.dump(d, f, indent=1)


# ------------------------------------------------------------------ analysis

def _grid(P, bpm, offset_sec):
    return P.grid(bpm, offset_sec)


@op()
def analyze_grid(project: str, source: str = None, bpm_hint: float = None) -> str:
    """Estimate tempo, the time of bar 1 (kick, harmony, section changes and snare on 2 and 4 vote), the tuning offset
    from A440 and, with a reference drum stem, the swing. Use the result in project_new/project_set. It also reads the
    thumb/bass band (55-190 Hz) and the finger band (1.5-6 kHz) periods apart and says when they disagree and which is
    likely the beat: a bossa guitar's 3-3-2 finger figure pulls the whole-mix tempo to 4/3 of the thumb (122 BPM for
    92).

    Args:
        source: audio to read: render, ref, ref:<stem>, track:<name>, sound:<name> or a file; default ref, else your
            last render.
        bpm_hint: a tempo to fit instead of estimating one (e.g. 92 when the estimate says 122).
    """
    P = _load(project)
    path = P.resolve_audio(source)
    g, txt = A.beat_grid(path, bpm_hint, P.bpb)
    txt += '\n' + A.band_periods(path, g['bpm'])[1]
    ref = P.d.get('reference') or {}
    drums = audiofile.find(os.path.join(ref.get('stems_dir') or '', 'drums.wav'))
    # bar 1 two beats off (a snare on 2 and 4 reads the same): the harmony changes vote, from the bass stem on a ref
    bass = audiofile.find(os.path.join(ref.get('stems_dir') or '', 'bass.wav'))
    on_ref = P.auto_source(source).split(':')[0] == 'ref' and ref.get('stems_dir') and os.path.exists(bass)
    g, txt = A.downbeat_by_harmony(P.resolve_audio(source), g, txt, bass if on_ref else None)
    if P.auto_source(source) in ('ref', 'ref:drums') and ref.get('stems_dir') and os.path.exists(drums):
        txt += '\n' + A.swing(drums, g['bpm'], g['offset_sec'])[1]
    else:
        txt += "\nswing: not measured (needs a drum stem: separate(source='ref'), then analyze_swing)"
    return txt


@op()
def analyze_overview(project: str, source: str = None) -> str:
    """Show an audio source's loudness, key and section map (bars, level, dominant bands, chroma) on the project grid.
    Reach for it when you meet a reference or a render and want the whole song's shape; analyze_bars gives per-bar
    numbers, analyze_key and analyze_chords the harmony.

    Args:
        source: audio to read: render, ref, ref:<stem>, track:<name>, sound:<name> or a file; default ref, else your
            last render.
    """
    P = _load(project)
    return A.overview(*P.source(source))[1]


@op()
def analyze_bars(project: str, source: str = None, bars: list = None) -> str:
    """Show a per-bar table of an audio source, 32 bars at most: level dB, 6 band energies (sub to air), spectral
    centroid, onset count, chroma chord. Reach for it when a stretch needs numbers bar by bar; analyze_overview maps the
    whole song, compare scores against the reference, analyze_envelope looks inside a bar.

    Args:
        source: audio to read: render, ref, ref:<stem>, track:<name>, sound:<name> or a file; default ref, else your
            last render.
        bars: [a, b] inclusive, at most 32; default the first 32 bars.
    """
    P = _load(project)
    return A.bar_table(*P.source(source, bars), bars)[1]


@op()
def analyze_chords(project: str, source: str = None, bars: list = None, per_bar: int = 2) -> str:
    """Show the chord and the bass note (from under 200 Hz) in each 1/per_bar of a bar, from chroma, 32 bars at most.
    Reach for it to read a progression; analyze_pitches lists every sounding pitch with its level, analyze_key gives the
    key, analyze_notes transcribes the notes.

    Args:
        source: audio to read: render, ref, ref:<stem>, track:<name>, sound:<name> or a file; default ref, else your
            last render.
        bars: [a, b] inclusive, at most 32; default the first 32 bars.
        per_bar: cells per bar (default 2 = half bars; 4 = each beat in 4/4).
    """
    P = _load(project)
    return A.chords(*P.source(source, bars), bars, per_bar)[1]


@op()
def analyze_melody(project: str, source: str = 'ref:other', bars: list = None, fmin: str = 'C1', fmax: str = 'C7',
                   quant: float = 0.25, min_conf: float = 0.0, cents: bool = False, vibrato_ms: float = None) -> str:
    """Transcribe a monophonic line to a note list in notes_write format (max 16 bars). Best on a stem or a soloed line.
    Ends with its confidence: pYIN voicing over the notes, and a WARNING when another pitch sits within 6 dB on a
    quarter of the notes or more (a backing in the source: the reading can follow it, so restrict fmin/fmax). For the
    pitch moving inside a note (slides, vibrato, ornaments) read analyze_contour; for chords, analyze_notes. On a full
    mix the loudest line wins (usually the bass): read a stem, or raise fmin over the bass.

    Args:
        source: audio to read (default 'ref:other'): render, ref, ref:<stem>, track:<name>, sound:<name> or a file.
        bars: [a, b] inclusive, at most 16; default the first 16 bars.
        fmin: the lowest pitch to look for (default 'C1').
        fmax: the highest pitch to look for (default 'C7').
        quant: the grid in beats that starts and lengths snap to (default 0.25).
        min_conf: drop frames whose pYIN voicing probability is at or under this, 0-1 (default 0 keeps every voiced
            frame).
        cents: True gives every note's measured pitch as numbers, for intonation and quarter tones (maqam steps):
            tab-separated rows start, note, dur, vel, midi (float), hz, cents from the named note.
        vibrato_ms: average the pitch over this window before rounding, so a wide vibrato near a half step stays one
            note (190 = one 5 Hz cycle); it also merges faster trills (compare analyze_roll).
    """
    P = _load(project)
    notes, txt = A.melody(*P.source(source, bars), bars, fmin, fmax, quant, min_conf=min_conf, vibrato_ms=vibrato_ms)
    return A.melody_cents_text(notes, txt) if cents else txt


@op()
def stem_parts(project: str, source: str = 'ref:other', bars: list = None) -> str:
    """Check whether a source holds one part or several (max 16 bars). Per band: level, the share of its envelope's
    movement at the source's note rate, and the rate it moves at most; the strongest pitch under 250 Hz per beat; and
    how many onsets are strums. A loud band that barely moves at the note rate is another player or another stem's
    bleed: read this before matching tone to a stem or trusting a "solo" stretch.

    Args:
        source: audio to read (default 'ref:other'): render, ref, ref:<stem>, track:<name>, sound:<name> or a file.
        bars: [a, b] inclusive, at most 16; default the first 16 bars.
    """
    P = _load(project)
    return A.stem_parts(*P.source(source, bars), bars)[1]


@op()
def analyze_notes(project: str, source: str = 'ref:other', bars: list = None, quant: float = 0.25,
                  threshold: float = 0.35, fmin: str = 'C1', max_poly: int = 6) -> str:
    """Transcribe polyphonic notes (chords, riffs) to notes_write format, 16 bars at most. Good on synth riffs and
    chords, rough on dense mixes: run it on a stem. analyze_melody is more exact on a single line; analyze_pitches shows
    the levels of what sounds, for pads and drones.

    Args:
        source: audio to read (default 'ref:other'): render, ref, ref:<stem>, track:<name>, sound:<name> or a file.
        bars: [a, b] inclusive, at most 16; default the first 16 bars.
        quant: the grid in beats that starts and lengths snap to (default 0.25).
        threshold: the salience a note needs, 0-1 of the strongest pitch in the window (default 0.35); raise it to drop
            weak or ghost notes.
        fmin: the lowest pitch to look for (default 'C1').
        max_poly: the most notes sounding at once (default 6).
    """
    P = _load(project)
    return A.transcribe(*P.source(source, bars), bars, quant, threshold=threshold, fmin=fmin,
                        max_poly=max_poly)[1]


@op()
def analyze_pitches(project: str, source: str = 'ref:other', bars: list = None, per_bar: int = 4,
                    max_notes: int = 6, fmin: str = 'C1', floor_db: float = -30) -> str:
    """List the pitches sounding in each 1/per_bar of a bar, loudest first with dB against the loudest in range (a
    partial of a louder lower note is not listed), 16 bars at most. Best view for pads, drones, sustained basses and
    chords; use analyze_melody for fast monophonic lines.

    Args:
        source: audio to read (default 'ref:other'): render, ref, ref:<stem>, track:<name>, sound:<name> or a file.
        bars: [a, b] inclusive, at most 16; default the first 16 bars.
        per_bar: cells per bar (default 4 = each beat in 4/4).
        max_notes: the most pitches listed per cell (default 6).
        fmin: the lowest pitch to look for (default 'C1').
        floor_db: leave out pitches quieter than this, in dB under the loudest in range (default -30).
    """
    P = _load(project)
    return A.pitches(*P.source(source, bars), bars, per_bar, max_notes, fmin, floor_db)[1]


@op()
def analyze_drums(project: str, source: str = 'ref:drums', bars: list = None, steps_per_beat: int = 4,
                  sens: float = 1.0) -> str:
    """Transcribe drum hits as step strings per bar in 3 lanes (low 30-120 Hz, snare 1-5 kHz, hat 7-16 kHz), 16 bars at
    most; paste them into pattern_write. On a full mix ('render', 'ref') the lanes are band activity, so bass, pads and
    leads also register as hits.

    Args:
        source: audio to read (default 'ref:drums'); best an isolated drum source: 'track:<drum track>' after
            render(stems=True), or 'ref:drums'.
        bars: [a, b] inclusive, at most 16; default the first 16 bars.
        steps_per_beat: characters per beat (default 4 = 16ths; 3 for triplets).
        sens: onset sensitivity (default 1.0); higher catches softer hits, lower keeps only strong ones.
    """
    P = _load(project)
    txt = A.drums(*P.source(source, bars), bars, steps_per_beat, sens=sens)[1]
    if source in ('render', 'ref'):
        txt = (f"NOTE {source!r} is a full mix: lanes show band activity, not just drums (other parts leak in); "
               f"use source='track:<drum track>' for your drums\n") + txt
    return txt


@op()
def analyze_envelope(project: str, source: str = None, bars: list = None, steps_per_beat: int = 4,
                     band: str = None) -> str:
    """Show the level per step as digits 0-9 (9 = loudest in range), one line per bar, 8 bars at most. Reveals sidechain
    pumping, gating, note rhythm. analyze_bars gives one level per bar; analyze_drums turns onsets into hits.

    Args:
        source: audio to read: render, ref, ref:<stem>, track:<name>, sound:<name> or a file; default ref, else your
            last render.
        bars: [a, b] inclusive, at most 8; default the first 8 bars.
        steps_per_beat: steps per beat (default 4 = 16ths).
        band: read one range only: sub (20-60 Hz), bass (60-250), lowmid (250-500), mid (500-2k), himid (2k-6k), air
            (6k-16k); default the whole spectrum.
    """
    P = _load(project)
    return A.envelope(*P.source(source, bars), bars, steps_per_beat, band=band)[1]


def _window(g, span, t0, t1):
    if span:
        return g.bar_time(span[0]), g.bar_time(span[1])
    if t0 is None or t1 is None:
        raise OpError("give span=[start_bar, end_bar] (fractional bars, end exclusive, e.g. [17, 17.25] = first beat"
                      " of bar 17) or t0/t1 in seconds")
    return t0, t1


@op()
def analyze_spectrum(project: str, source: str = None, span: list = None, t0: float = None, t1: float = None) -> str:
    """Show 1/3-octave levels and the strongest peaks (with note names) over one window of a source. Reach for it to see
    where the energy sits in one moment (a bump in the low mids, a missing top); analyze_timbre describes a sound's
    character, analyze_bars gives band levels per bar. The window: span, or bars=[a, b] inclusive like the other
    analysis tools, or t0/t1.

    Args:
        source: audio to read: render, ref, ref:<stem>, track:<name>, sound:<name> or a file; default ref, else your
            last render.
        span: [a, b] in fractional bars, end exclusive ([5, 6] = all of bar 5, [5, 5.25] = its first beat).
        t0: the window's start in seconds into the source file (used with t1 when there is no span).
        t1: the window's end in seconds into the source file.
    """
    P = _load(project)
    path, g = P.source(source, span=span)
    a, b = _window(g, span, t0, t1)
    return A.spectrum(path, a, b)[1]


@op()
def analyze_timbre(project: str, source: str = None, span: list = None, t0: float = None, t1: float = None) -> str:
    """Describe the sound in a window: envelope, pitch, harmonic profile -> waveform guess, brightness/filter,
    noisiness, stereo width. Use on isolated sounds (stems, sound bank, soloed tracks) for sound design;
    analyze_spectrum gives the band levels alone. The window: span, or bars=[a, b] inclusive like the other analysis
    tools, or t0/t1.

    Args:
        source: audio to read: render, ref, ref:<stem>, track:<name>, sound:<name> or a file; default ref, else your
            last render.
        span: [a, b] in fractional bars, end exclusive ([5, 6] = all of bar 5, [5, 5.25] = its first beat).
        t0: the window's start in seconds into the source file (used with t1 when there is no span).
        t1: the window's end in seconds into the source file.
    """
    P = _load(project)
    path, g = P.source(source, span=span)
    a, b = _window(g, span, t0, t1)
    return A.timbre(path, a, b)[1]


@op()
def analyze_formants(project: str, source: str = 'ref:vocals', bars: list = None, steps_per_beat: int = 2) -> str:
    """Show the vowels of a voice: LPC formants F1/F2/F3 per step and the nearest vowel, 8 bars at most. Use it to see
    what a vocal part is saying/singing and to match a vocoder / formant sound to it.

    Args:
        source: audio to read (default 'ref:vocals'): render, ref, ref:<stem>, track:<name>, sound:<name> or a file.
        bars: [a, b] inclusive, at most 8; default the first 8 bars.
        steps_per_beat: cells per beat (default 2 = eighths).
    """
    P = _load(project)
    return A.formants(*P.source(source, bars), bars, steps_per_beat)[1]


@op()
def analyze_key(project: str, source: str = None, bars: list = None) -> str:
    """Estimate the key (Krumhansl profiles on chroma) of a source, with two runners-up. analyze_chords reads the chords
    bar by bar.

    Args:
        source: audio to read: render, ref, ref:<stem>, track:<name>, sound:<name> or a file; default ref, else your
            last render.
        bars: [a, b] inclusive; default the whole source.
    """
    P = _load(project)
    path, g = P.source(source, bars)
    if bars:
        return A.key_estimate(path, g.bar_time(bars[0]), g.bar_time(bars[1] + 1))[1]
    return A.key_estimate(path)[1]


@op()
def compare(project: str, a: str = 'render', b: str = 'ref', bars: list = None, offset_b: float = 0.0,
            detail: int = 8) -> str:
    """Compare two sources bar by bar on the project grid (default: your render vs the reference). Scores: chroma_sim,
    rhythm_corr, band dB deltas, log-mel L1, plus the worst bars and advice. Reach for it when a reference is set (as a
    target or as inspiration) and a draft is about to go to the person, or they say it is not like the reference;
    render's reply says when it last ran. cmp_run stores a deeper comparison (every stem, every 16th) to drill into;
    align measures timing.

    Args:
        a: the source scored (default 'render'); any analysis source, e.g. 'track:bass'.
        b: what it is scored against (default 'ref'), e.g. 'ref:bass'.
        bars: [a, b] inclusive; default from the first bar, 200 bars at most.
        offset_b: seconds that B's bar 1 sits later than A's (default 0), when B starts at another time.
        detail: how many of the worst bars to list (default 8).
    """
    P = _load(project)
    (pa, ga), (pb, gb) = P.source(a, bars), P.source(b, bars)
    out = A.compare(pa, pb, ga, bars, offset_b + gb.offset - ga.offset, detail=detail)[1]
    from . import replies
    if replies.is_ref(a) or replies.is_ref(b):
        replies.note_compared(P.root, 'compare', f"{a} vs {b}" + (f" bars {bars[0]}-{bars[1]}" if bars else ''))
    return out


@op()
def align(project: str, a: str = 'render', b: str = 'ref', bars: list = None, band: str = None) -> str:
    """Measure the timing lag between two sources (onset cross-correlation, within 300 ms either way). Use it to line a
    render up with the reference: project_set(offset_sec = offset_sec + lag). compare scores the content instead.

    Args:
        a: the source taken as the timing base (default 'render').
        b: the source whose lag is measured (default 'ref'); negative = B earlier.
        bars: [a, b] inclusive window; default the whole files.
        band: measure one band only: sub, bass, lowmid, mid, himid or air (band='sub' for kicks); default the whole
            spectrum.
    """
    P = _load(project)
    (pa, g), (pb, gb) = P.source(a, bars), P.source(b, bars)
    t0, t1 = (g.bar_time(bars[0]), g.bar_time(bars[1] + 1)) if bars else (None, None)
    r = A.align(pa, pb, t0, t1, band, shift_b=gb.offset - g.offset)
    return (f"B is {r['lag_ms']:+.1f} ms relative to A (negative = B earlier); xcorr {r['corr']:.3f} at best lag, "
            f"{r['corr_at_0']:.3f} at 0. To match B, set offset_sec to {P.d.get('offset_sec', 0) + r['lag_ms'] / 1000:.4f}"
            " if A is your render.")


@op()
def spectrogram(project: str, source: str = None, bars: list = None, out: str = None, seconds: list = None,
                f_lo: float = None, f_hi: float = None, words: list = None, ruler: bool = False) -> str:
    """Write a mel spectrogram PNG with bar lines (the one non-text view). Returns the PNG path. A picture for the
    person to look at AND mark is exam_picture_round, not a PNG: they flip between the two and pin what differs. Any of
    f_lo, f_hi, words or ruler gives the picture for eyes (zoomed on one sound, to compare two by picture): it sits on a
    fixed plot box, so two of the same window line up pixel for pixel, and a .json beside it maps a pixel to (s, Hz).
    Zoom early, not as a last resort, when: the person names a texture (robotic, digital, bitcrushed, smeared, gargle,
    old TTS, cut off, pre-delay, reversed, phaser); the numbers say close but the ear says no; the sound is a voice,
    sung words or a played instrument; two rounds passed without progress; or to see that a fix made its spot fade. Draw
    the reference and yours on the same window, two ways (a few ms around an edge; a whole word or note for texture;
    sound_zoom draws both in one picture), and read them one above the other (references/listening.md, "When to zoom").
    Where yours differs beyond the reference's own spread: sound_zoom_diff.

    Args:
        source: audio to read: render, ref, ref:<stem>, track:<name>, sound:<name> or a file; default ref, else your
            last render.
        bars: [a, b] inclusive; default the whole source.
        out: the PNG's path, relative to the project; default renders/spec_<source>_<first bar or all>.png.
        seconds: [t0, t1] in seconds from the start of bars (or of the source): zoom on one sound.
        f_lo: the lowest Hz drawn, for the eye picture (default 0).
        f_hi: the highest Hz drawn, for the eye picture (default 16000).
        words: [{'w', 't0', 't1'}] in s: each word's start drawn and named (eye picture).
        ruler: True draws a ruler in ms from the window's start (eye picture).
    """
    P = _load(project)
    path, g = P.source(source, bars)
    a, b = (g.bar_time(bars[0]), g.bar_time(bars[1] + 1)) if bars else (0.0, None)
    if seconds:
        a, b = a + float(seconds[0]), a + float(seconds[1])
    outp = out or os.path.join('renders', f"spec_{source.replace(':', '_').replace('/', '_')}_{bars[0] if bars else 'all'}.png")
    if not os.path.isabs(outp):
        outp = os.path.join(P.root, outp)  # relative paths are relative to the project
    os.makedirs(os.path.dirname(outp), exist_ok=True)
    try:
        return A.spectrogram_png(path, outp, a, b, g, f_lo=f_lo, f_hi=f_hi, words=words, ruler=ruler)
    except ValueError as e:
        raise OpError(f"spectrogram: {e}")


@op(mutates=True)
def separate(project: str, source: str = 'ref', model: str = 'htdemucs_ft') -> str:
    """Split a source into drums/bass/other/vocals stems with demucs (GPU if available), into <project>/stems/<file
    name>/. For 'ref' the stems become 'ref:drums' etc.; project_set(reference_stems=) takes stems separated elsewhere.

    Args:
        source: the audio to split (default 'ref'); any analysis source or a file.
        model: a demucs model name (default 'htdemucs_ft', four fine-tuned models; 'htdemucs' is one, faster).
    """
    from .separate import separate as sep, uses_gpu
    P = _load(project)
    path = P.resolve_audio(source)
    outdir = os.path.join(P.root, 'stems', os.path.splitext(os.path.basename(path))[0])
    with machine.slot('gpu' if uses_gpu() else 'cpu', f"separate {os.path.basename(path)}", threads=4):  # demucs on 4
        names = sep(path, outdir, model)
    if source == 'ref':
        P.d['reference']['stems_dir'] = outdir
        P.save()
    return f"stems {names} in {outdir}" + (" (available as ref:<stem>)" if source == 'ref' else '')


# ------------------------------------------------------------------ the shared machine

@op()
def machine_status(project: str = None) -> str:
    """Show the shared machine before anything heavy (a render over a minute, separate, mimic_measure, a fit, Blender,
    whisper): GPU heat and throttling, CPU, free memory, every heavy job running now in any session, and whether a new
    GPU or CPU job may start, free commit and disk (each running job's memory, OVER when past what it declared). Heavy
    ops check it themselves and refuse with the reason; run commands outside ismail through `python -m ismail.machine
    run --gpu|--cpu [--mem GB] [--disk GB] -- <command>` so they take a slot too.

    Args:
        project: not used: the board covers the whole machine.
    """
    return machine.board()


@op()
def machine_disk(top: int = 12) -> str:
    """Show where the disk went, when the board says disk LOW or a heavy job waits on disk: each drive's free space and
    pagefile, the biggest folders under songs/ with their growth since the last daily snapshot, the reclaim folder at
    the root of the drive (D:\\_reclaim on Windows) with each of its folders and their sizes, any old per-song
    songs/*/_reclaim folders, and the folders beyond songs/ with their daily growth (a call walks them for 20 s at most
    and the next call carries on, so the first look at a whole drive can take a few calls). To free space, move a
    project's finished intermediates (caches, old renders, uncut takes) with ismail.reclaim.move(path, what) or `python
    -m ismail.reclaim move <path> <what>`: they land in <root>/_reclaim/<what>_<date>/, keeping their path from the
    drive root, with a manifest.json (ledger:M229). Tell the user; never delete: the user deletes the folder.

    Args:
        top: how many of the biggest folders under songs/ to list (default 12).
    """
    return machine.disk_text(top)


# ------------------------------------------------------------------ batch

@op()
def batch(project: str, ops: list, stop_on_error: bool = True) -> str:
    """Run many ops in order on one project, in one call. Returns each op's output.

    Args:
        ops: [{"op": "notes_write", "track": ..., ...}, ...]; the project is implied, and batch cannot hold a batch.
        stop_on_error: True (default) makes it atomic: at the first failure the project is restored to its state before
            the batch; False runs on and lists each error.
    """
    P = _load(project)
    backup = json.dumps(P.d)
    out = []
    for i, spec in enumerate(ops):
        spec = dict(spec)
        name = spec.pop('op', None)
        if name not in OPS or name == 'batch':
            msg = f"op #{i}: unknown op {name!r}"
            if stop_on_error:
                _restore(P, backup)
                raise OpError(msg + f"; batch rolled back. valid ops: {', '.join(sorted(OPS))}")
            out.append(msg)
            continue
        try:
            out.append(f"[{i}] {name}: " + OPS[name](project, **spec))
        except (OpError, TypeError, ValueError, KeyError) as e:
            if stop_on_error:
                _restore(P, backup)
                done = '\n'.join(out)
                raise OpError(f"{done}\nop #{i} ({name}) failed: {e}\nbatch rolled back; fix op #{i} and resend the whole batch")
            out.append(f"[{i}] {name}: ERROR {e}")
    return '\n'.join(out)


def _restore(P, backup):
    with open(P.file, 'w', encoding='utf8') as f:
        f.write(json.dumps(json.loads(backup), indent=1))


def call(name, /, **kw):
    if name not in OPS:
        raise OpError(f"unknown op {name!r}; find one by purpose with ops_find(need='<what you want to do>'). "
                      f"ops: {', '.join(sorted(OPS))}")
    return OPS[name](**kw)


from . import api_cmp  # noqa: E402,F401  (registers stem/structure/comparison ops)
from . import api_sound  # noqa: E402,F401  (registers sound_compare / instrument_fit)
from . import api_measure  # noqa: E402,F401  (registers tuning, swing, kit, section and level ops)
from . import api_zoom  # noqa: E402,F401  (registers sound_zoom, sound_zoom_diff, region_measure, ledger:M193)
from . import api_exam  # noqa: E402,F401  (registers exam_check, the exam pre-flight)
from . import api_fxstack  # noqa: E402,F401  (registers fx_stack_save/load/list/measure, ledger:M177)
from . import api_ops  # noqa: E402,F401  (registers ops_find, the op index by purpose and role, ledger:M210)
from . import api_config  # noqa: E402,F401  (registers config_get/set/unset: ismail's settings, ledger:M368)
from . import api_listen  # noqa: E402,F401  (registers the listen_* ops: listening together)
from . import api_feedback  # noqa: E402,F401  (registers the feedback_* ops: voice and typed answer pages)
from . import api_midi  # noqa: E402,F401  (registers midi_write, midi_read, midi_ports, midi_play: ledger:M113)
from . import api_freeze  # noqa: E402,F401  (registers track_freeze: tracks into one audio track a deck plays, ledger:M292)
from . import api_kit  # noqa: E402,F401  (registers kit: every public voice and effect by family, ledger:M295)
from . import api_guards  # noqa: E402,F401  (registers the grant_* ops: standing grants and routes, ledger:M209)
from . import api_compress  # noqa: E402,F401  (registers song_compress: finished songs as FLAC, ledger:M221)
from . import api_clash  # noqa: E402,F401  (registers notes_clash: semitone rubs and out-of-key notes, ledger:M282)
from . import api_tells  # noqa: E402,F401  (registers the tell_* ops: the tell ledger, ledger:M305)
from . import api_melody  # noqa: E402,F401  (registers melody_consensus: a lead over a backing, ledger:M314)
from . import api_feel  # noqa: E402,F401  (registers analyze_feel, feel_from_ref: per-note feel, ledger:M364)
from . import api_arp  # noqa: E402,F401  (registers track_arp: the arpeggiator at render, MIDI parity step 7)
from . import api_midifx  # noqa: E402,F401  (registers track_midi_fx: MIDI effects at render, MIDI parity step 7b)
from . import api_onair  # noqa: E402,F401  (registers analyze_silence, onair_check: the on-air check, ledger:M432)
from .live import ops as _live_ops  # noqa: E402,F401  (registers the live_* ops)
from .stage import ops as _stage_ops  # noqa: E402,F401  (registers the stage_* ops)
from .phone import ops as _phone_ops  # noqa: E402,F401  (registers the phone_* ops)
from .stream import ops as _stream_ops  # noqa: E402,F401  (registers the stream_*, venue_*, chat_* ops)
from .stream import request_queue as _stream_requests  # noqa: E402,F401  (registers the request_* ops, ledger:M290)
from .stream import venue_rules as _stream_rules  # noqa: E402,F401  (registers venue_rules, chat_commands, ledger:M291)
from .hub import ops as _hub_ops  # noqa: E402,F401  (registers the hub_* ops: every place in one log, ledger:M429)


def __getattr__(name):
    """Every op is an attribute of ismail.api, also those registered by the modules above (api.live_parity,
    api.sound_speak, api.master_cue ...), as they are in api.OPS (ledger:M277(e), M285(e))."""
    if name in OPS:
        return OPS[name]
    raise AttributeError(f"module 'ismail.api' has no attribute {name!r}; ops_find(need='...') finds an op by purpose")
