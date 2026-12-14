"""live_* ops: the agent's controls for the live engine (registered into api.OPS on import).

Each op talks to the engine process of a project over local HTTP; live_start launches it."""
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

from ..api import OpError, heavy, op
from .. import analysis as A
from .. import settings

VIEWS = {'bars': A.bar_table, 'envelope': A.envelope, 'pitches': A.pitches, 'drums': A.drums, 'chords': A.chords}


def _info_path(project):
    return os.path.join(os.path.abspath(project), 'live', 'engine.json')


def _call(project, name, /, timeout=30, **args):     # positional-only: an op argument may be called name
    try:
        with open(_info_path(project), encoding='utf8') as f:
            port = json.load(f)['port']
    except (OSError, ValueError, KeyError):
        raise OpError(f"no live engine for {project}; start one with live_start(project='{project}', bpm=...)")
    # agent=True: the engine's news is for these calls, not for the pages and listeners that poll it
    req = urllib.request.Request(f"http://127.0.0.1:{port}/", data=json.dumps({'op': name, 'args': args,
                                                                              'agent': True}).encode(),
                                 headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read())
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        raise OpError(f"the live engine for {project} does not answer ({e}); it may have stopped. live_start again "
                      f"(its log is {os.path.join(os.path.abspath(project), 'live', 'engine.log')})")
    if not res.get('ok'):
        raise OpError(res.get('error', 'engine error'))
    if res.get('news') and isinstance(res['result'], dict):
        return dict(res['result'], news=res['news'])
    return res['result']


def _news(r, text):
    """text, with the engine's news after it when a reply that is data carried some (_call puts it in r['news'])."""
    news = r.get('news') if isinstance(r, dict) else None
    return '\n'.join([text, "NEW since your last call:"] + ['  ' + x for x in news]) if news else text


def _alive(project):
    try:
        _call(project, 'status', timeout=3)
        return True
    except OpError:
        return False


def _pid_alive(pid):
    if os.name == 'nt':
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))         # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259               # STILL_ACTIVE
    try:
        os.kill(int(pid), 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def _kill_tree(pid):
    """The engine and its render workers."""
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(int(pid)), '/T', '/F'], capture_output=True)
    else:
        import signal
        try:
            os.killpg(os.getpgid(int(pid)), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass


def _engine_record(project):
    try:
        with open(_info_path(project), encoding='utf8') as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def _other_engines(project):
    """Engines still running for other folders (a forgotten set can hold the speakers for hours)."""
    from .engine import registry_path
    d = registry_path()
    out = []
    try:
        names = os.listdir(d)
    except OSError:
        return out
    me = os.path.abspath(project)
    for n in names:
        p = os.path.join(d, n)
        try:
            with open(p, encoding='utf8') as f:
                rec = json.load(f)
        except (OSError, ValueError):
            continue
        if not _pid_alive(rec.get('pid', -1)):
            try:
                os.remove(p)                                 # a note left by an engine that died
            except OSError:
                pass
            continue
        if os.path.abspath(rec.get('project', '')) != me:
            out.append(rec)
    return out


@op()
def live_start(project: str, bpm: float, beats_per_bar: int = 4, device: str = 'default', workers: int = None,
               follow_device: bool = True, trim_db: float = None, cap_db: float = None,
               priority: str = 'above_normal') -> str:
    """Start the live engine for one set (one background process per folder) and return its status. It plays from bar 1
    immediately, silent until you queue clips, and keeps playing between your calls: clips loop until replaced. Reach
    for it to perform, jam or DJ in real time. render makes a song's audio offline, and deck_cost measures a song
    without starting anything. An engine already running for the folder is left as it is (the reply says so and shows
    its status).
    Output always passes the safety chain: trim, loudness cap, limiter, ceiling -1 dBFS. A set for listeners: trim_db=4,
    cap_db=-12 (about -16 LUFS). The reply names any other live engine still running on this machine (two on one device
    can freeze both). Next: live_track, then live_queue.

    Args:
        project: the set's folder: a song name or any folder; a project.json there lends its sound bank, song voices and
            'track:<name>' instruments.
        bpm: the starting tempo in BPM; live_tempo changes it while it plays.
        beats_per_bar: beats in a bar for the whole set (default 4).
        device: 'default' (speakers), a device name or index, or 'none' (no audio out; for testing and listen-only
            analysis).
        workers: render processes; default cores - 4, from 2 to 4 (more for many mimic voices).
        follow_device: True (default) follows the system's default output when it changes, with device 'default'; False
            stays on it.
        trim_db: this set's trim, -30 to +12 dB; default the live.trim_db setting (config_set), else -6.
        cap_db: the sustained RMS cap, -40 to -8 dBFS; default the live.cap_db setting, else -16 (with trim -6: quiet,
            about -22 LUFS).
        priority: the engine process's priority: 'above_normal' (default), 'high' or 'normal'; its render workers stay
            normal ('high' can starve them).
    """
    from .engine import PRIORITIES
    from .safety import CAP_RANGE, TRIM_RANGE
    if priority not in PRIORITIES:
        raise OpError(f"priority {priority!r}: one of {', '.join(PRIORITIES)} (render workers stay normal)")
    level = {}
    for name, v, (lo, hi) in (('trim_db', trim_db, TRIM_RANGE), ('cap_db', cap_db, CAP_RANGE)):
        if v is None:
            continue
        try:
            level[name] = float(v)
        except (TypeError, ValueError):
            level[name] = None
        if isinstance(v, bool) or level[name] is None or not lo <= level[name] <= hi:
            raise OpError(f"{name} {v!r}: a number from {lo:g} to {hi:g} dB")
    root = os.path.abspath(project)
    if workers is None:
        workers = min(4, max(2, (os.cpu_count() or 4) - 4))
    if _alive(project):
        return ("already running (live_tempo changes the tempo, live_device the output)\n"
                + _call(project, 'status'))
    others = []
    for rec in _other_engines(project):
        mins = (time.time() - rec.get('started', time.time())) / 60
        others.append(f"another live engine is still running: {rec.get('project')} on device {rec.get('device')!r}, "
                      f"started {mins:.0f} min ago (pid {rec.get('pid')}). Two engines on one device can freeze "
                      f"both: live_stop(project='{rec.get('project')}') unless it is meant to play")
    if str(device).lower() not in ('none', 'null'):
        try:
            import sounddevice  # noqa: F401
        except (ImportError, OSError) as e:
            raise OpError(f"playing to speakers needs sounddevice ({e}): pip install -e \".[live]\" (on Linux also "
                          f"PortAudio: sudo apt install libportaudio2), or start with device='none' to run without "
                          f"audio out")
    os.makedirs(os.path.join(root, 'live'), exist_ok=True)
    try:
        os.remove(_info_path(project))
    except OSError:
        pass
    pkg_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    env = dict(os.environ, PYTHONPATH=pkg_root + os.pathsep + os.environ.get('PYTHONPATH', ''))
    log = open(os.path.join(root, 'live', 'engine.log'), 'w', encoding='utf8')
    flags = 0
    if os.name == 'nt':
        # a hidden console, not none: the render workers inherit it instead of each opening a window
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
    subprocess.Popen([sys.executable, '-m', 'ismail.live.engine', '--project', root, '--bpm', str(bpm),
                      '--bpb', str(beats_per_bar), '--device', str(device), '--workers', str(workers),
                      '--priority', priority]
                     + ([] if follow_device else ['--no-follow'])
                     + [x for k, v in level.items() for x in ('--' + k.replace('_', '-'), repr(v))],
                     cwd=pkg_root, env=env, stdout=log, stderr=subprocess.STDOUT, creationflags=flags,
                     start_new_session=os.name != 'nt')
    t0 = time.time()
    while time.time() - t0 < 60:
        if os.path.exists(_info_path(project)) and _alive(project):
            prio = (_engine_record(project) or {}).get('priority') or f"priority {priority}: not reported"
            return '\n'.join(others + [f"live engine started ({time.time() - t0:.1f} s, {prio}, render workers normal)",
                                        _call(project, 'status')])
        time.sleep(0.3)
    raise OpError(f"the live engine did not come up in 60 s; read {os.path.join(root, 'live', 'engine.log')}")


@op()
def live_stop(project: str, fade_sec: float = 1.0) -> str:
    """Stop one set's live engine: fade out, close any recording, and wait until the process has gone; an engine that
    does not stop (a dead audio device, a hung process) is killed with its render workers. Reach for it at the end of a
    set or to start again with other settings. live_track(remove=True) and live_deck(remove=True) take out one part and
    keep the set playing.

    Args:
        fade_sec: the fade-out in seconds (default 1).
    """
    rec = _engine_record(project)
    if rec is None:
        raise OpError(f"no live engine for {project} (nothing to stop)")
    try:
        msg = _call(project, 'stop', timeout=5, fade_s=fade_sec)
    except OpError as e:
        msg = f"the engine did not answer ({str(e).split(';')[0]})"
    pid = rec.get('pid')
    t0 = time.time()
    while pid and _pid_alive(pid) and time.time() - t0 < float(fade_sec) + 8:
        time.sleep(0.2)
    if pid and _pid_alive(pid):
        _kill_tree(pid)
        time.sleep(0.5)
        msg += f"; it did not exit, so it was killed (pid {pid}, with its render workers)"
        try:
            os.remove(_info_path(project))
        except OSError:
            pass
    else:
        msg += f"; stopped ({time.time() - t0:.1f} s)"
    return msg


@op()
def live_status(project: str, deck: str = None) -> str:
    """Show where a running set is, changing nothing in it: bar heard, each deck (on air or cued, fader, eq, filter,
    level, song), each track not on a deck (instrument, fader, level now and the loudest over the last 10 s,
    playing/next clip, render cost, errors), the maps of live_map, the safety chain's gain reduction since the last
    status, runway (the last scheduled change and what loops after it) and render health (backlog, late events,
    underruns). Reach for it to check the set's state and health. live_view shows the queue bar by bar, live_listen
    analyses the audio, live_rejects lists every rejected render.
    A STALLED line means the audio device stopped asking for audio. `mixer:` is the time a block takes to mix against
    its length (it climbs when other programs load the machine); `headroom:` is the real risk: the mixed audio still
    waiting when the device pulled, at its thinnest since the previous status, out of the 500 ms kept ahead (0 = a
    dropout, THIN under 125 ms). Judge a pause by headroom, not by the mixer %. Problems that arrive between calls (a
    dropped note, a stall) are added to the next reply of any live op. Under the render line: the newest rejected
    renders (bar, track, clip, what and why, and the call that fixes it) and the last burst of underruns with what was
    sent just before it. The last line is the machine's free commit and disk (takes are written to disk; a full disk
    stops the recording).

    Args:
        deck: a deck's name ('B') to list that deck's tracks and buses instead; default the whole set.
    """
    out = _call(project, 'status', deck=deck)
    try:
        from .. import machine
        out += '\n' + machine.pressure_line()
    except Exception:
        pass
    return out


def _project_fx(project, spec):
    """'track:<name>' | 'bus:<name>' -> that chain from the folder's project.json."""
    try:
        with open(os.path.join(os.path.abspath(project), 'project.json'), encoding='utf8') as f:
            d = json.load(f)
    except (OSError, ValueError):
        raise OpError(f"fx={spec!r} copies a chain from project.json, but {project} has none")
    kind, name = spec.split(':', 1)
    src = d.get('tracks' if kind == 'track' else 'buses', {}).get(name)
    if src is None:
        raise OpError(f"fx={spec!r}: project.json has no {kind} {name!r}")
    return src.get('fx', [])


def _mark_performer(inst, project):
    """A code voice the studio plays with perform() (fn='perform', or a module with perform() and no function named
    fn: instruments.performer_fn) plays whole phrases: flag it so the engine groups overlapping notes into one event
    and passes clip expr lanes (the module is imported here, in the op process, never in the engine). A mimic with
    perform on plays phrases the same way."""
    if isinstance(inst, dict) and inst.get('type') == 'mimic' and inst.get('perform'):
        return dict(inst, performer=True)
    if not isinstance(inst, dict) or inst.get('type') != 'code' or not inst.get('voice'):
        return inst
    from .. import instruments, voices
    try:
        mod = voices.load(inst['voice'], os.path.abspath(project))
    except Exception:
        return inst
    if instruments.performer_fn(mod, inst.get('fn')) is not None:
        return dict(inst, performer=True)
    return inst


def _performer_gaps(inst, project, where):
    """Warnings for the performers the live engine cannot play as the studio does: a kit pad whose code voice is a
    performer gets the pad's whole part in the studio, but live renders a kit hit by hit (ledger:M284)."""
    if not isinstance(inst, dict) or inst.get('type') != 'kit':
        return []
    pads = [k for k, v in (inst.get('map') or {}).items() if _mark_performer(v, project) is not v]
    if not pads:
        return []
    return [f"warning: {where}: kit pad(s) {', '.join(map(str, pads))} play a performer voice (perform()); the studio "
            f"gives such a pad its whole part, live plays it hit by hit and will not match. Put that voice on a "
            f"track of its own to play it live as in the studio."]


@op()
def live_track(project: str, track: str, instrument=None, volume_db: float = None, pan: float = None,
               fx=None, sends: dict = None, remove: bool = False, at: str = 'next_bar', deck: str = None,
               output: str = None) -> str:
    """Create, change or remove one track of a running set: its instrument, fader, pan, effect chain, sends and output.
    Reach for it to add or reshape a live part. live_queue gives it notes, live_fx moves one effect param (a sweep, a
    fade) without resending the chain, and track_add / track_set change a song's track offline. Sidechain/duck/vocoder
    sources must be live tracks.
    A new instrument or chain on a playing track takes over at `at`; a replaced chain's tail rings out. New instruments
    warm up off the air first (live_status shows WARMING; a kit plays every pad on every worker). A new instrument on a
    playing track adds a 'burst:' line: what it renders again at once, against the workers' time, and what to do when
    that is heavy. A chain's reply says what it costs on this machine. A stream of the bus a track plays into (output=,
    live_stream(name='bus:<b>')) carries only the tracks routed to it, which a send cannot do (the dry track stays on
    the master).

    Args:
        track: the live track's name; a new name creates it.
        instrument: a dict (instrument_help), 'preset:<name>' (presets_list), {'type': 'code', 'voice': '<name>'}
            (voices_list) or 'track:<name>' (copied from the folder's project.json); None keeps it.
        volume_db: the fader in dB, at most +6; None keeps it (a new track starts at 0).
        pan: -1 (left) to 1 (right); None keeps it (a new track starts centred).
        fx: the whole chain: a list of effect dicts (fx_help), 'stack:<name>' (fx_stack_list), or 'track:<name>' /
            'bus:<name>' copied from project.json; [] removes all; None keeps it.
        sends: {bus: dB} (each at most +6), post-fader; replaces the track's sends (live_bus creates buses).
        remove: True silences and deletes the track now.
        at: when a new instrument or chain takes over: a live_queue `at` value or 'now' (default next_bar).
        deck: a deck ('B') for a new track, created if needed: the track then plays through that deck's strip and cue.
        output: a bus a new track plays into instead of straight into the master (or its deck); the bus still reaches
            the master. Set at creation: to move a track, remove it and create it again.
    """
    stack = None
    if isinstance(fx, str) and fx.startswith('stack:'):            # a saved effect stack (ledger:M177)
        from .. import api_fxstack as X
        stack = fx[6:]
        fx = X.find(stack, project)[1]['chain']
    elif isinstance(fx, str):
        if not fx.startswith(('track:', 'bus:')):
            raise OpError("fx: a list of effect dicts, 'stack:<name>' (fx_stack_list), or 'track:<name>' / "
                          "'bus:<name>' to copy from project.json")
        fx = _project_fx(project, fx)
    if instrument is not None:
        from .. import api
        P = api.Project(project) if os.path.exists(os.path.join(os.path.abspath(project), 'project.json')) else None
        if isinstance(instrument, str) and instrument.startswith('track:') and P is None:
            raise OpError(f"instrument {instrument!r} copies a project track, but {project} has no project.json; "
                          f"pass a dict or 'preset:<name>'")
        # a folder without project.json still has song voices in <folder>/voices: check against that root
        instrument = api._resolve_instrument(instrument, P or type('Root', (), {'root': os.path.abspath(project)})())
        instrument = _mark_performer(instrument, project)
    gaps = _performer_gaps(instrument, project, f"track {track!r}") if instrument is not None else []
    if output is not None and not (isinstance(output, str) and output):
        raise OpError(f"output {output!r}: the name of a live bus (live_bus creates one)")
    out = _call(project, 'track', track=track, instrument=instrument, volume_db=volume_db, pan=pan, remove=remove,
                at=at, fx=fx, sends=sends, deck=deck, output=output)
    if fx:
        from .. import api_fxstack as X
        cost = X.chain_costs([stack or fx])
        if cost:
            out = str(out) + '\n' + '\n'.join(cost)
    if gaps:
        out = str(out) + '\n' + '\n'.join(gaps)
    return out


@op()
def live_deck(project: str, deck: str, volume_db: float = None, low_db: float = None, mid_db: float = None,
              high_db: float = None, filter: float = None, transpose: int = None, cue: bool = None,
              ramp_beats: float = 0, at: str = 'now', remove: bool = False) -> str:
    """Set one deck's channel strip in a running set (a deck = a group of tracks, e.g. a song live_load put there):
    fader, 3-band isolator, one-knob filter, transpose and cue, or remove the deck. Reach for it to shape, cue or bring
    in one deck by hand. live_transition queues a whole mix from one deck to another, live_fx moves an effect param of
    one track or bus. The fader, eq and filter glide over ramp_beats from `at`, like live_fx; transpose lands at `at`. A
    setting left out keeps its value.

    Args:
        deck: the deck's name ('A', 'B'); a new name creates an empty deck.
        volume_db: the deck fader in dB, at most +6; -60 or less = off.
        low_db: the isolator's band below 250 Hz in dB, at most +6 (-40 or less kills it).
        mid_db: the band from 250 Hz to 2.5 kHz in dB, as low_db.
        high_db: the band above 2.5 kHz in dB, as low_db.
        filter: one knob, -1 (low-pass closed) .. 0 (off) .. +1 (high-pass closed).
        transpose: semitones for the deck's pitched tracks (drums stay).
        cue: True takes the deck off the air (live_listen(deck=...) still hears it: prepare the next part there); False
            puts it on air.
        ramp_beats: beats the fader, eq and filter glide over (default 0: at once).
        at: when the change starts: 'now' (default) or a live_queue `at` value.
        remove: True deletes the deck with its tracks and buses.
    """
    return _call(project, 'deck', deck=deck, volume_db=volume_db, low_db=low_db, mid_db=mid_db, high_db=high_db,
                 filter=filter, transpose=transpose, cue=cue, ramp_beats=ramp_beats, at=at, remove=remove)


@op()
def live_load(project: str, deck: str, song: str, bars: list = None, at: str = 'next_bar', loop: bool = True,
              cue: bool = None) -> str:
    """Load an ismail song (its project folder: tracks, instruments, effects, buses, notes) onto a deck of a running
    set; every track starts on the same bar. Reach for it to DJ or play whole songs live. live_queue plays clips you
    write, and deck_cost says beforehand how long the song's first bar takes to render here, and which track makes the
    wait. It plays at the house tempo (re-rendered, not time-stretched). Cued (off air) by default while another deck is
    on air: listen with live_listen(deck=...), then bring it in with live_transition.
    The song's mix comes over as rendered: its automation (effect params and volume as ramps, instrument params rendered
    with the notes, the master fade; repeated every pass on a looping deck) and its group buses (a reverb on a drum bus
    keeps the dry drums). Audio tracks (placed clips, track_freeze) play from the song's files bar by bar at the song's
    own speed; audio placed on a track that also has notes does not (the reply lists what was left out). The song's
    master chain (its limiter) runs on the deck.
    Loading replaces what a cued deck held; a deck on air and playing is refused. A cued deck plays from `at` (off air),
    so a song loaded early with at='next_bar' is already bars into itself when the transition brings it in: load it with
    at='bar:<the transition's bar>' to start it from its top on air.

    Args:
        deck: the deck to load onto ('A', 'B'), created if needed.
        song: the song's project folder: a path, a folder inside the set's folder, or a bare song name (the songs
            folder).
        bars: [a, b], the song bars to take (inclusive); default the whole song.
        at: when its first bar plays, a live_queue `at` value (default next_bar).
        loop: True (default) loops it; False plays it once.
        cue: True loads it off air, False on air; default cued while another deck is on air, else on air.
    """
    if not os.path.isabs(song):
        cand = os.path.join(os.path.abspath(project), song)
        song = cand if os.path.exists(cand) else settings.project_dir(song, new='')   # bare: songs folder (M375)
    out = _call(project, 'load', deck=deck, song=song, bars=bars, at=at, loop=loop, cue=cue,
                performers=_song_performers(song), timeout=120)
    gaps = _song_performer_gaps(song)
    if gaps:
        out = str(out) + '\n' + '\n'.join(gaps)
    try:                                                    # its saved stacks, and what they cost here (ledger:M177)
        from .. import api_fxstack as X
        with open(os.path.join(song, 'project.json'), encoding='utf8') as f:
            d = json.load(f)
        cost = X.chain_costs([t.get('fx') for t in d.get('tracks', {}).values() if t.get('fx')])
        if cost:
            out = str(out) + '\n' + '\n'.join(cost)
    except (OSError, ValueError):
        pass
    return out


@op()
@heavy()
def deck_cost(project: str, bars: list = None, bpm: float = None, workers: int = None, wait: str = '10m') -> str:
    """Measure what a song costs as a deck before it plays: its first bar rendered offline the way the live engine
    renders it, timed (no live_start, nothing played, no engine touched). Reach for it when planning a set or a reset:
    which deck leaves a silent gap after live_load, how long, and which track makes it. live_parity checks instead
    whether a deck sounds like the studio render.
    The report: each track's render seconds for that bar and its real-time factor (render seconds / the bar's seconds;
    above 1 that track alone renders slower than it plays), its slowest event, its first note (first-use cost), its
    effects' ms per mixer block; the total, the wait for the first bar with `workers` render workers, and the mixer's
    load for this deck alone. Then: load a heavy deck that many bars ahead and keep it cued, pick a lighter section, or
    track_freeze its heavy parts. The numbers are this machine as it is now: a busy machine reads slower.

    Args:
        project: the song to measure, as live_load takes it: a song name or its project folder.
        bars: [a, b], the deck window live_load will get (inclusive); its first bar is measured. Default bar 1.
        bpm: the house tempo the set plays at; default the song's own.
        workers: render workers for the first-bar wait; default live_start's (cores - 4, from 2 to 4).
        wait: when the machine is busy, stand in line this long ('10m', the default) before giving up.
    """
    from . import cost
    song = os.path.abspath(project)
    if bars is not None and (not isinstance(bars, (list, tuple)) or len(bars) != 2):
        raise OpError("bars=[first, last], the deck window (inclusive), e.g. [17, 32]")
    try:
        r = cost.run(song, bars, bpm, workers, _song_performers(song))
    except cost.CostError as e:
        raise OpError(str(e))
    return cost.report(r)


def _song_performers(song):
    """Names of a song's tracks whose voice is a performer (checked here, in the op process, like live_track)."""
    try:
        with open(os.path.join(song, 'project.json'), encoding='utf8') as f:
            tracks = json.load(f).get('tracks', {})
    except (OSError, ValueError):
        return []
    return [n for n, t in tracks.items() if isinstance(t.get('instrument'), dict) and
            _mark_performer(t['instrument'], song).get('performer')]


def _song_performer_gaps(song):
    """_performer_gaps for each of a song's tracks, as live_load says them."""
    try:
        with open(os.path.join(song, 'project.json'), encoding='utf8') as f:
            tracks = json.load(f).get('tracks', {})
    except (OSError, ValueError):
        return []
    return [w for n, t in tracks.items() for w in _performer_gaps(t.get('instrument'), song, f"track {n!r}")]


@op()
def live_transition(project: str, to: str, from_deck: str = None, at: str = 'next_8', bars: int = 16,
                    style: str = 'blend', stop_from: bool = True) -> str:
    """Queue a mix from one deck to another in a running set as ramps on their strips, starting at `at` (a phrase
    boundary). Reach for it to hand over from one song to the next. live_deck moves one deck's strip by hand. The `to`
    deck must be playing by then (live_load or live_queue it first, cued); it goes on air at the start. The reply is the
    timeline of every move.
    Styles: blend (new deck fades up without bass, bass swap half-way, old fades out) | bass_swap (both full, one bass
    at a time, old leaves in the last quarter) | filter (old thins out through a rising high-pass while the new opens
    from a low-pass) | cut (switch on the boundary; bars is ignored, and the old deck stops and goes off air on that
    same boundary).

    Args:
        to: the incoming deck ('B').
        from_deck: the deck to leave; default the one deck on air (refused when several are).
        at: where the mix starts, a live_queue `at` value (default next_8).
        bars: the mix's length in bars (default 16).
        style: 'blend' (default), 'bass_swap', 'filter' or 'cut' (above).
        stop_from: True (default): the old deck's tracks stop when the mix ends and it goes off air (cued), ready for
            the next live_load; False keeps them playing.
    """
    return _call(project, 'transition', to=to, from_deck=from_deck, at=at, bars=bars, style=style,
                 stop_from=stop_from)


@op()
def live_bus(project: str, bus: str, fx=None, volume_db: float = None, remove: bool = False, at: str = 'now') -> str:
    """Create, change or remove a send bus in a running set: a shared effect such as one hall for many tracks, which
    tracks feed with live_track(sends={bus: dB}). Reach for it for a shared reverb or delay. live_track(fx=...) sets one
    track's own chain, live_fx moves one param of a bus's chain (target='bus:<name>'). Reverbs and delays on a bus
    output only the wet signal unless given 'dry'. A replaced chain's tail rings out.

    Args:
        bus: the bus's name; a new name creates it.
        fx: its whole chain: a list of effect dicts (fx_help), or 'bus:<name>' / 'track:<name>' copied from
            project.json; None keeps it.
        volume_db: the bus fader in dB, at most +6 (a new bus starts at 0).
        remove: True deletes the bus and the sends into it (tracks that played into it go to the master).
        at: when a new chain takes over: 'now' (default) or a live_queue `at` value.
    """
    if isinstance(fx, str):
        if not fx.startswith(('track:', 'bus:')):
            raise OpError("fx: a list of effect dicts, or 'track:<name>' / 'bus:<name>' to copy from project.json")
        fx = _project_fx(project, fx)
    return _call(project, 'bus', bus=bus, fx=fx, volume_db=volume_db, remove=remove, at=at)


def _older_engine(call):
    """A running engine started before section= and cancel_section= refuses them: say what to do."""
    try:
        return call()
    except OpError as e:
        if 'unexpected keyword' not in str(e):
            raise
        raise OpError(f"{e}. This engine was started before section= and cancel_section=: live_stop and live_start "
                      f"again to use them (a plain live_queue or live_fx still works on it)") from None


@op()
def live_fx(project: str, target: str = None, index=None, params: dict = None, ramp_beats: float = 0,
            at: str = 'now', clear: bool = False, moves: list = None, section: str = None) -> str:
    """Change params of one effect in a running set's chain, at once or as a glide, or cancel scheduled moves. Reach for
    it for a sweep, a fade or a build on a live track or bus. live_track(fx=...) replaces a whole chain, fx_set changes
    a song's effect offline. Automatable params (fx_help lists them: cutoff, mix, gain_db, depth ...) glide from their
    current value to the new one over ramp_beats, starting at `at`: one call = a filter sweep over 8 bars, a fade, a
    build. Frequencies glide in log space. Other params rebuild that chain at `at` (the old tail rings out).
    A chain scheduled with live_track(fx=..., at=...) can be swept before it plays: an `at` at or after its swap targets
    the new chain, and a swap drops the sweeps written for the old one. Clear a track before a section reuses it while
    its old choreography is still scheduled.

    Args:
        target: a live track, or 'bus:<name>'; needed unless moves is given.
        index: the effect: its 0-based position in the chain (live_status lists chains), or its type ('filter';
            'filter:2' = the second filter), which survives edits to the chain.
        params: {param: new value}, e.g. {'cutoff': 800}; needed unless clear=True.
        ramp_beats: beats an automatable param glides over (default 0: at once).
        at: when the change starts: 'now' (default) or a live_queue `at` value.
        clear: True cancels the target's scheduled moves from `at` on (one effect with index, else every effect and the
            volume): each param holds where it is.
        moves: many of these calls as dicts, [{target, index, params, ramp_beats, at, clear}, ...], applied in order (a
            bad one stops the rest); ismail.live.djkit builds them.
        section: a set section's name on the glides (or 'section' in each move): live_queue(cancel_section=) then takes
            them back with that section's clips.
    """
    if moves is not None:
        if section:
            moves = [dict(m, section=section) if isinstance(m, dict) and 'section' not in m else m for m in moves]
        return _call(project, 'moves', moves=moves)
    if target is None:
        raise OpError("live_fx needs a target (or moves=[...])")
    if not clear and (index is None or not params):
        raise OpError("live_fx needs index and params (or clear=True to cancel scheduled moves)")
    # section is sent only when given: an engine started before it existed still takes every other call
    return _older_engine(lambda: _call(project, 'fx', target=target, index=index, params=params,
                                       ramp_beats=ramp_beats, at=at, clear=clear,
                                       **({'section': section} if section else {})))


@op()
def live_tempo(project: str, bpm: float, at: str = 'next_bar', ramp_beats: float = 0) -> str:
    """Change a running set's tempo, with no restart and no gap. Reach for it to speed up or slow down the set.
    project_set(bpm=) changes a song's tempo offline. Refused while live_midi_clock_in, or live_link only following,
    sets the tempo.
    Clips are written in beats, so every part keeps its notes on the beat: from the change bar on they render again at
    the new tempo, while the notes before it keep playing up to it. When those renders cannot be ready in time, the
    change moves to a later bar and the reply names it. Beat-synced effects (delays in beats, gates, ducks every_beats,
    LFOs in beats) follow at the same bar; played keys (live_midi) keep their sounds. A change replaces any change
    queued at or after its bar. The reply says what changes at which bar and what renders again; live_status lists the
    tempo changes still to come.

    Args:
        bpm: the new tempo, 20 to 400 BPM.
        at: when, a live_queue `at` value (next_bar, the default, next_4, bar:N, now ...).
        ramp_beats: not built, so anything but 0 is refused; for a gradual change queue a few step changes at successive
            bars.
    """
    return _call(project, 'tempo', bpm=bpm, at=at, ramp_beats=ramp_beats)


@op()
def live_queue(project: str, clips: list = None, section: str = None, cancel_section: str = None,
               cancel_at: str = None) -> str:
    """Queue clips on a running set's tracks (a batch; all or nothing), stop tracks, or cut a section over. Reach for it
    to give live tracks notes, parts and whole arcs. notes_write and pattern_write write a song's notes offline,
    live_cancel removes a clip not started yet, live_view shows the queue. Each clip: {track, notes and/or lanes, bars,
    loop, at}.
      notes: '<beat> <pitch> <dur_beats> [vel]; ...' with beats from the clip start (same as notes_write).
      lanes: {pitch: 'x...x...'} step strings (same as pattern_write), step = beats per char (0.25).
      bars (or beats, for odd lengths): clip length; default = whole bars covering the notes. It repeats every length.
      loop: repeats before it ends (default 'forever': it plays until something replaces it).
      expr: {lane: [[beat, value], ...]} expression for a performer voice (bend in semitones, vib in cents ...), beats
          from the clip start; the voice's INFO lists its lanes.
      at: next_bar (default) | next_beat | next_2 | next_4 | next_8 | next_16 (phrase boundaries counted from bar 1) |
          asap | bar:<n> | after:<clip id> (when that clip ends; chain clips to pre-program an arc) | after:#<k> (when
          item k of this same batch ends: a whole arc in one call, no ids needed).
    A clip on a track replaces whatever that track would play from its start (a playing clip is cut there; its last
    notes ring out). {track, stop: true, at} silences a track. The reply gives each clip's id and the exact bar it lands
    on (moved later when its first notes cannot render in time) and the runway: how long until the queue stops changing.
    Before a long job (sound design, fitting), queue enough that the runway covers it.
    A cut-over (cancel_section) takes back what that section still has to do from cancel_at: its clips that start then
    or later are removed, the ones still playing are cut there (last notes ring out), its stops after it and its effect
    moves sent with section= are dropped (a glide in progress holds where it is). The batch's own clips are kept even
    when they reuse the name. Clips queued without a section are never touched.

    Args:
        clips: a list of clips and stops (above); may be left out only with cancel_section.
        section: a name for the set section (chapter) these clips and stops belong to; a clip's own 'section' key wins.
        cancel_section: a section to take back from cancel_at on, to cut over mid-chapter (above).
        cancel_at: where the cut-over starts, a clip `at` value; default where this batch's first clip lands, or the
            next bar with no clips.
    """
    args = {'clips': clips if clips is not None else []}
    # the new arguments go only when given: an engine started before them still takes a plain queue
    args.update({k: v for k, v in (('section', section), ('cancel_section', cancel_section),
                                   ('cancel_at', cancel_at)) if v is not None})
    return _older_engine(lambda: _call(project, 'queue', **args))


@op()
def live_rejects(project: str, since: int = None) -> str:
    """List every rejected render a running set kept (its last 50) and its underrun bursts (its last 20), changing
    nothing. For each render: the bar, deck, track, clip, the note or kit pad, the reason, and the next step (a missing
    sound: sound_import it, then live_track(track, instrument=<the same>) renders the silent notes again). For each
    burst: how many, at which bar, and the ops sent and clips started just before (a swap of a big kit, a drop landing
    on many tracks). Reach for it when notes go silent or the sound breaks up. live_status shows only the newest few.

    Args:
        since: a set bar: keep only the renders and bursts from that bar on; default all kept.
    """
    return _call(project, 'rejects', since=since)


@op()
def live_cancel(project: str, clips: list) -> str:
    """Remove queued clips of a running set that have not started yet. Reach for it to take back a clip you queued. A
    playing clip cannot be cancelled (queue {track, stop: true} or a replacement instead), and
    live_queue(cancel_section=) takes back a whole section.

    Args:
        clips: the clip ids to remove (['c3', 'c4']), from live_queue's reply or live_view.
    """
    return _call(project, 'cancel', clips=clips)


@op()
def live_view(project: str, bars: int = 8, clip: str = None) -> str:
    """Show a running set's queue ahead, changing nothing: which clip each track plays at each bar, plus the runway (how
    long until the queue stops changing). Reach for it to check what is scheduled. live_status shows levels and health,
    live_listen what was heard.

    Args:
        bars: how many bars ahead to show, 1 to 64 (default 8).
        clip: a clip id ('c3') to show that clip's notes and timing instead.
    """
    return _call(project, 'view', bars=bars, clip=clip)


@op()
def live_listen(project: str, bars=4, view: str = 'bars', band: str = None, recording: str = None,
                deck: str = None) -> str:
    """Hear a running set's output: analyse its last complete bars as text, in the live set's bar numbers. This is the
    audio after the safety chain. Reach for it to judge how the set sounds now, or a finished take. live_status reports
    levels and health without analysing, and the analyze_* ops read a song's render offline.

    Args:
        bars: how many of the last complete bars (default 4, at most 32); with recording=, [a, b] in the set's bar
            numbers.
        view: bars (level, bands, centroid, onsets, chord per bar, the default) | envelope (level per 16th, max 8 bars)
            | pitches | drums | chords.
        band: with view='envelope', one band: sub, bass, lowmid, mid, himid or air; default the full range.
        recording: a finished live_record take, 'rec_<time>.wav' in <project>/live/ (or a path), analysed instead; works
            after live_stop too.
        deck: a deck ('B') to hear alone, after its strip, even while it is cued (off the air): the headphones for
            preparing the next part.
    """
    if view not in VIEWS:
        raise OpError(f"view={view!r}; use one of {', '.join(VIEWS)}")
    if recording:
        path = recording if os.path.isabs(recording) else os.path.join(os.path.abspath(project), 'live', recording)
        try:
            with open(path[:-4] + '.json', encoding='utf8') as f:
                meta = json.load(f)
        except (OSError, ValueError):
            raise OpError(f"no recording {path} with its .json sidecar; recordings: " + ', '.join(
                sorted(x for x in os.listdir(os.path.join(os.path.abspath(project), 'live')) if x.endswith('.wav'))))
        bpb, first = meta['beats_per_bar'], meta['first_bar']
        if not isinstance(bars, (list, tuple)) or len(bars) != 2:
            raise OpError(f"with recording=, bars is [first, last] in set bars; this take starts at bar {first}")
        # tempo segments [bar, bpm, seconds into the file]; the analysis grid has one tempo, so bars stay in one
        segs = [[first, meta['bpm'], 0.0]] + [x for x in meta.get('tempo', []) if x[0] > first]
        cross = [x for x in segs[1:] if bars[0] < x[0] <= bars[1]]
        if cross:
            c = cross[0][0]
            raise OpError(f"bars {bars[0]}-{bars[1]} cross the tempo change at bar {c:g} (to {cross[0][1]:g} BPM): "
                          f"ask for [{bars[0]}, {c - 1:g}] and [{c:g}, {bars[1]}] separately")
        bar0, bpm, sec = [x for x in segs if x[0] <= bars[0]][-1] if bars[0] >= first else segs[0]
        g = A.Grid(bpm, sec - (bar0 - 1) * bpb * 60.0 / bpm, bpb)
        kw = {'band': band} if view == 'envelope' else {}
        head = f"{os.path.basename(path)} bars {bars[0]}-{bars[1]} ({view})"
        return head + '\n' + VIEWS[view](path, g, list(bars), **kw)[1]
    d = _call(project, 'listen', bars=bars, deck=deck)
    bar_sec = d['bpb'] * 60.0 / d['bpm']
    g = A.Grid(d['bpm'], -(d['first'] - 1) * bar_sec, d['bpb'])
    rng = [d['first'], d['last']]
    kw = {'band': band} if view == 'envelope' else {}
    txt = VIEWS[view](d['path'], g, rng, **kw)[1]
    return _news(d, f"live bars {d['first']}-{d['last']} ({view})\n" + (f"note: {d['note']}\n" if d.get('note') else '')
                 + txt)


@op()
def live_record(project: str, on: bool = True) -> str:
    """Start or stop recording a running set's output (after the safety chain) to <project>/live/rec_<time>.wav, from
    the next full bar, with a .json beside it (bpm, first bar, tempo changes) for live_listen(recording=). Reach for it
    to keep the set as audio. live_played keeps what someone played on their keys as notes, render makes a song's audio
    offline. live_stop closes a take still open.

    Args:
        on: True (default) starts a take; False stops it.
    """
    return _call(project, 'record', on=on)


@op()
@heavy()
def live_parity(song: str, bars: list, tracks: list = None) -> str:
    """Check whether a song plays on a deck as it renders in the studio. Renders the bars in the studio and plays them
    on a silent engine of its own (no live_start needed, nothing is late), then compares each track, each bus and the
    mix: level, envelope, octave bands, and the residual (how close to sample for sample; -100 dB and below is
    identical; under -80 dB nobody can tell). Reach for it when a song may sound different on a deck than in its render.
    deck_cost times a deck's first bar instead.
    Judged from the second bar: in the first, the studio rings in what came before the window and a deck starts clean
    (its own line, 'edge'). Each part is judged at its best lag: within 3 ms it reads 'ok (same, offset N samples ...)',
    further off it DIFFERS (looked for up to 100 ms either way). Each track says how fast it renders live (x realtime,
    in one process, a worker's pace). Takes about as long as rendering the bars twice. Also api.live_parity.

    Args:
        song: the song: a bare song name (the songs folder) or its project folder.
        bars: [a, b], the song bars to compare (inclusive), e.g. [9, 16].
        tracks: track names to limit both sides to (the mix is then theirs alone); default every track.
    """
    from . import parity
    song = settings.project_dir(song, new='')             # a bare song name: the songs folder (ledger:M375)
    if not os.path.exists(os.path.join(song, 'project.json')):
        raise OpError(f"no project at {song}")
    if not isinstance(bars, (list, tuple)) or len(bars) != 2:
        raise OpError("bars=[first, last], song bars (inclusive), e.g. [9, 16]")
    try:
        res, _, head = parity.run(song, [int(bars[0]), int(bars[1])], tracks)
    except ValueError as e:
        raise OpError(str(e))
    bad = [k for k, m in res.items() if not parity.verdict(m).startswith('ok') and not k.endswith('(edge)')]
    L = [f"studio vs live, {os.path.basename(song)} bars {bars[0]}-{bars[1]}: "
         + (f"{len(bad)} of {len(res)} differ ({', '.join(bad)})" if bad else f"all {len(res)} match")]
    L.append(parity.report(res, head))
    if bad:
        L.append("  a part that DIFFERS sounds different on a deck than in a render: that is an engine gap. Say so "
                 "(the song's HANDOFF.md, for the dev agent) instead of changing the song to hide it.")
    return '\n'.join(L)


@op()
def live_device(project: str, device: str = 'default', follow: bool = None, reopen: bool = True) -> str:
    """Move a running set to another audio output without stopping it: the timeline, the queue and the audio mixed ahead
    carry on, with a gap of about a second. Reach for it after connecting a Bluetooth speaker, or to turn the room
    speaker off mid-set and back on. live_stream sends the set over the network instead. With device 'default' the
    engine also follows the system default by itself (checked every few seconds), and a device that stops taking audio
    (a speaker switched off) falls back to the default. device='none' turns the room speaker off (listening on the phone
    instead): the clock, the queue, streams, recording and live_listen carry on, and device='default' (or a name) turns
    it back on, no restart.

    Args:
        device: 'default' (the system's default output now), a name or part of one ('JBL'), an index, or 'none' (no room
            speaker).
        follow: False stops following the system default, True follows it again; None keeps the setting.
        reopen: False only sets follow and stays on the output it has (no gap), as the phone page's Output switch does.
    """
    if not reopen:
        return _call(project, 'device', follow=follow, reopen=False, timeout=20)
    return _call(project, 'device', device=device, follow=follow, timeout=20)


@op()
def live_stream(project: str, name: str = 'master') -> str:
    """Show where to listen to a running set over the network: the master, a bus or a deck as raw PCM (int16
    little-endian, stereo, 44.1 kHz) on the engine's localhost port, GET /stream?name=.... Reach for it to feed a VR
    stage or a page. live_device changes the room output, live_record writes the set to a file. A bus streamed on its
    own lets a VR stage play each object's sound at its place (route Lucy's tracks to bus 'lucy'); each stream has its
    own safety limiter. The engine listens on localhost only: a page on another device reaches it through its own
    server, which relays the stream. A stream plays sound wherever it is received: tell the user first.

    Args:
        name: 'master' (default), 'bus:<name>' or 'deck:<name>'.
    """
    r = _call(project, 'stream', name=name)
    with open(_info_path(project), encoding='utf8') as f:
        port = json.load(f)['port']
    return _news(r, f"stream {name}: http://127.0.0.1:{port}{r['path']} | {r['format']} {r['channels']} ch "
                    f"{r['rate']} Hz | {r['listening']} listening")


@op()
def live_map(project: str, control: str, target: str = None, param: str = 'volume_db', range: list = None,
             curve: str = 'linear', at: str = 'now', remove: bool = False, midi: str = None, source: str = None,
             channel: int = None, mode: str = 'absolute', action: dict = None, step: float = None,
             accel=None) -> str:
    """Map a named control to a live parameter or to a command, so its moves apply in the running set at once with no
    agent in the loop: a knob, slider or switch on the VR stage or any client, or a MIDI controller's knob, fader, pad,
    bend wheel, footswitch or key pressure. Reach for it when the person wants a knob, fader, pad, footswitch, the
    pressure on a key (aftertouch) or an MPE note's own slide or pressure on their controller to move something in the
    set. live_fx moves a param once from the agent, live_control moves a mapped control by value, live_controls finds
    what a knob sends.
    Every move is logged by bar: live_controls reads them back as automation. Several maps may share one MIDI control
    (one knob, several params; reverse a range to move one the other way). A bound message is a control, not a key: it
    is not played or logged by live_midi. Mute a track from a pad with a param map: target=<track>, param='volume_db',
    range=[0, -120], curve='switch', mode='toggle'.
    MIDI messages (midi=): 'cc:<0-127>' (a knob or fader, 0..127 as 0..1), 'cc14:<0-31>' (a 14-bit pair, MSB n and LSB
    n+32), 'bend' (the wheel; centre = 0.5), 'pressure' (channel aftertouch), 'note:<36 or C2>' (a pad: held = 1,
    released = 0), 'program:<1-128>' (a program change, numbered from 1 as a GM list or the controller's screen shows
    it: a footswitch or a preset button; it fires an action, or with mode='toggle' flips a param), 'poly' (polyphonic
    aftertouch: the hardest-pressed key held) or 'poly:<60 or C4>' (that key's), or 'mpe:pressure', 'mpe:bend',
    'mpe:timbre' (an MPE note's own pressure, bend or cc:74, the newest note held winning, on the member channels of the
    zone the input plays in: live_midi(mpe=...) or the controller's own MPE configuration, else the lower zone; no
    channel=). A poly or mpe map takes that expression only: the keys still play. Not sure what a knob sends?
    live_controls(source=<input>) listens.
    Modes (mode=): 'absolute' (the param jumps to the knob), 'pickup' (it moves only once the knob reaches the param's
    value, so nothing jumps after the agent or the stage moved it), 'relative' (an endless encoder sending two's
    complement steps, 1..63 up, 127..65 down) or 'relative64' (64 = still, 65 up, 63 down), each step a share of the
    range (step=) from the param's value now (fast steps add up; accel= makes a fast turn go further, for one encoder
    that must both sweep the range quickly and set it finely), 'toggle' (a pad or a button flips between the range's
    ends on each press: 64 or more after a release, or a repeat 0.1 s or more after the last with no release).
    Actions (action=), as data with the arguments of the op they mirror: {'op': 'live_queue', 'clips': [...], 'section':
    ..., 'cancel_section': ...} (a scene or a part: the clips, stops and section cut-over queue on each press, each clip
    at its own 'at', default the next bar), {'op': 'live_tempo', 'bpm': 128, 'at': 'next_bar'}, {'op':
    'live_transition', 'to': 'B', 'bars': 16, 'style': 'blend'}. A press is a note-on, a 'cc:<n>' button reaching 64, or
    that program change; the release does nothing. The tracks and decks it names are checked when it is mapped; the
    reply of each press comes in the engine's news, and live_controls lists the presses by bar. live_control(value=1)
    fires an action map too.

    Args:
        control: the control's name, your choice ('filter_knob'); mapping a name again replaces its map (a failed remap
            keeps the old one).
        target: a track, 'bus:<name>' or 'deck:<name>'; left out with action=.
        param: 'volume_db' (default), 'pan' (tracks), a deck's 'low_db'/'mid_db'/'high_db'/'filter'/'volume_db', or an
            effect param 'fx:<index or type>.<param>' ('fx:filter.cutoff', 'fx:delay.mix').
        range: [value at 0, value at 1] (the control sends 0..1); needed unless curve='raw'.
        curve: 'linear' (default), 'log' (Hz, ratios; a range above 0), 'switch' (below 0.5 = the first value), or 'raw'
            (the value passes in the param's own units; not for MIDI).
        at: when a move lands for effect and deck params: 'now' (default) or 'next_bar'.
        remove: True unmaps the control.
        midi: the MIDI message that moves it (above), e.g. 'cc:74'; None for a control the stage or an agent moves.
        source: the MIDI input (midi_sources; optional when there is one), opened by the map even when no keys are
            patched.
        channel: the MIDI channel, 1 to 16; default every channel.
        mode: how a MIDI control moves the param: 'absolute' (default), 'pickup', 'relative', 'relative64' or 'toggle'
            (above).
        action: a command fired on each press, instead of target and param (above).
        step: a relative encoder's step as a share of the range (default 1/128; 1/32 for a coarse encoder, 1/512 for a
            fine one).
        accel: a fast turn moves further: a tick 0.1 s or more after the last moves one step, a faster one more (twice
            as fast, twice as far), up to accel steps (above 1, at most 16; True = 4). Off by default.
    """
    return _call(project, 'map', control=control, target=target, param=param, range=range, curve=curve, at=at,
                 remove=remove, midi=midi, source=source, channel=channel, mode=mode,
                 **{k: v for k, v in (('action', action), ('step', step), ('accel', accel)) if v is not None})


@op()
def live_control(project: str, control: str, value: float) -> str:
    """Move a mapped control of a running set by value, as if its knob turned: the map live_map made applies at once,
    and the move is logged with its bar (live_controls reads it back as automation). This is what the VR stage sends
    when a knob turns; an agent can turn one the same way. Reach for it to drive a mapped knob, fader or pad from the
    agent, or to try a map. live_fx changes an effect param directly (with a glide), live_map makes or changes the map.
    A map with an action fires it on a value of 0.5 or more (below does nothing), and the reply is the action's;
    otherwise the reply gives the value applied in the param's units and the bar.

    Args:
        control: the control's name, as live_map named it (live_status lists the maps).
        value: the control's position, 0..1 (the map's range and curve turn it into the param's value), or the param's
            own units for a 'raw' map.
    """
    r = _call(project, 'control', control=control, value=value)
    if 'fired' in r:
        return _news(r, f"{control} fired at {r['bar']}: {r['fired']}")
    return _news(r, f"{control} = {value:g} -> {r['applied']:g} at {r['bar']}")


@op()
def live_controls(project: str, control: str = None, last: int = 20, source: str = None) -> str:
    """Show the control moves of a running set as automation, changing nothing in the set: for each control, its target
    and [bar, value] points in this engine's bars, ready to become automation_set points in a studio project, and the
    bars where an action map fired. MIDI moves are logged the same way. It also lists what the open MIDI inputs sent
    that no map takes (input, 'cc:74' or 'note:36' or 'bend', channel, last value): the numbers live_map(midi=...)
    needs. Reach for it when you need to know what a knob or pad on the person's controller sends (its cc or note number
    and channel) before live_map, or to keep a set's moves. live_control moves one control, midi_sources lists the
    inputs.

    Args:
        control: one control's name; default every control (and the unmapped MIDI heard).
        last: how many of each control's newest points or presses to show (default 20).
        source: a MIDI input to listen to for 120 s (a controller with nothing mapped yet; each call restarts it, a map
            on it keeps it open): ask the person to move the knob, then call again.
    """
    return _call(project, 'controls', control=control, last=last, source=source)


def _check_instrument(project, instrument):
    """An instrument as live_track takes it, checked here (voice modules are imported in this process, never in
    the engine)."""
    from .. import api
    P = api.Project(project) if os.path.exists(os.path.join(os.path.abspath(project), 'project.json')) else None
    if isinstance(instrument, str) and instrument.startswith('track:') and P is None:
        raise OpError(f"instrument {instrument!r} copies a project track, but {project} has no project.json; "
                      f"pass a dict or 'preset:<name>'")
    instrument = api._resolve_instrument(instrument, P or type('Root', (), {'root': os.path.abspath(project)})())
    return _mark_performer(instrument, project)


@op()
def midi_sources() -> str:
    """List the MIDI inputs this computer has now (keyboards, pads, loopMIDI ports), by name, changing nothing; no live
    set needed. Reach for it for the source name live_midi, live_map and live_midi_clock_in take. midi_ports lists the
    outputs (live_midi_out, live_midi_clock). A running live engine also notices an input plugged in and says so."""
    from .. import midi
    names = midi.sources()
    if not names:
        return ("no MIDI inputs. A keyboard plugged in over USB shows up here; on Windows, loopMIDI makes a "
                "virtual one (a port named for it, e.g. 'ismail keys'). With no instrument at all, live_keys_page "
                "puts keys on a screen.")
    return "MIDI inputs:\n" + '\n'.join(f"  {n}" for n in names)


@op()
def live_midi(project: str, source: str = None, track: str = None, instrument=None, volume_db: float = None,
              transpose: int = None, channel: int = None, remove: bool = False, lanes: dict = None,
              mpe=None) -> str:
    """Play a MIDI input (a keyboard, a pad, a loopMIDI port, the on-screen keys) through a running set, so the person
    plays along from the same speakers; or unpatch it. Reach for it when the person wants to play their MIDI keyboard,
    pads or MPE keyboard through the set, its pitch bend wheel, pressure and mod wheel included. live_map makes a knob
    or pad move a param instead, live_arp and live_midi_fx change what the keys play, live_played reads back what was
    played.
    With no source, it says what is plugged in and what is patched. Call again with another track or instrument to swap:
    the old sound plays until the new notes land. The notes render once on the render workers (C2 to C7, or a kit's
    pads; a few seconds to a minute); a key then sounds one output buffer after the press (live_status says how long).
    Played keys skip the track's effects and the safety limiter (a soft clip guards them). Every key is logged with the
    beat it sounded against to <project>/live/midi/<source>.jsonl (live_played reads it back as notes).
    Expression: when the sound is a performer voice with lanes (voice_help lists them), pitch bend drives its bend lane
    (+-2 semitones), the mod wheel (cc:1) its vib lane (0..50 cents) and channel pressure (and poly pressure, per key)
    its level lane (0..+6 dB), on the notes of that channel. A lane named in lanes= is driven even when the sound does
    not have it (e.g. {'bend': {'midi': 'bend', 'range': 12}} on a synth). Live, a key plays a note rendered ahead, so
    lanes move it only as pitch and gain: bend, vib and level.
    MPE: each note on its own channel with its own bend (+-48) and pressure, and a master channel whose values add to
    every note of its zone. The controller's own MPE Configuration Message (RPN 6, sent when it connects) sets the zones
    and their sizes, both zones of a split keyboard included (a zone you named shrinks to make room, as the MPE spec
    says), and the news says so. A message bound with live_map stays that map's control. Tell the person before their
    keys first sound.

    Args:
        source: the input's name or a unique part of it (midi_sources), or 'screen keys' (live_keys_page); None reports
            what is plugged in and patched.
        track: a live track whose sound the keys play, its baked effects included.
        instrument: a sound for the keys instead of a track, as live_track takes it: 'preset:<name>', a dict, a code
            voice.
        volume_db: the keys' level, at most +6; default the track's fader, or -6 dB for an instrument.
        transpose: semitones added to every key.
        channel: the channel to take, 1 to 16; 0 or None = every channel (the default).
        remove: True unpatches the input.
        lanes: the expression map as data, as midi_write takes it: {lane: {'midi': 'bend' | 'pressure' | 'cc:<n>',
            'range': [lo, hi]}}, or {lane: None} to turn one off.
        mpe: an MPE controller: True (the zones it configured, else the lower), 'lower' (ch 1 the master, 2-16 a note
            each), 'upper' (ch 16 the master, 15 down to 1); False plays each channel as its own part.
    """
    if instrument is not None:
        instrument = _check_instrument(project, instrument)
    return _call(project, 'midi', source=source, track=track, instrument=instrument, volume_db=volume_db,
                 transpose=transpose, channel=channel, remove=remove, lanes=lanes, mpe=mpe)


@op()
def live_arp(project: str, source: str = None, pattern=None, degrees: list = None, notes: str = None, rate=None,
             octaves: int = None, gate=None, velocity=None, accent: list = None, slide: list = None,
             octave: list = None, cutoff=None, pan=None, transpose: int = None, key: str = None, scale=None,
             restart: str = None, swing: float = None, latch: bool = None, at: str = 'next_bar',
             off: bool = False) -> str:
    """Turn on, change or stop an arpeggiator on a patched input of a running set (live_midi: a keyboard, a loopMIDI
    port or 'screen keys'): its keys stop sounding as they are pressed and drive steps on the set's beat instead,
    landing on the beat the person hears. Reach for it when the person plays keys live and wants the chords they hold
    played as steps. track_arp does the same to a song track's written chords at render, with the same core: same
    settings, same notes. Any subset of settings changes only those; the first call starts it with the defaults for the
    rest. With no source, it says which arps are on; live_status shows their state. live_played still logs the keys
    pressed, not the steps. Not yet: the input's bend, pressure and mod wheel (live_midi lanes) do not move the steps.
    Per-step settings (gate, velocity, accent, slide, octave, cutoff, pan) take a number, or a list cycling on its own
    length; [] clears one.

    Args:
        source: the patched input (its name or a unique part); None reports the arps that are on.
        pattern: 'up' (default), 'down', 'updown', 'downup', 'order' (as pressed), 'random', 'chord', or held-key
            numbers ([1, 3, 2, 4]; 1 = the lowest held, past the last goes up an octave, 0 = a rest).
        degrees: instead of pattern, scale steps above the lowest held key ([0, 2, 4, 7], None = a rest); needs key and
            scale.
        notes: instead of pattern, an exact step list 'A3 C4 E4 A4 | F3 A3 C4 F4', one bar per '|' group, each cycling
            inside its bar ('.' a rest, 'C4,E4' two at once); plays with no keys held.
        rate: beats per step, 1/64 to 4 (default 0.25 = 16ths; 1/3 = 8th triplets).
        octaves: octaves the pattern climbs through, 1 to 4 (default 1).
        gate: per step, the note's length as a fraction of a step (default 0.5).
        velocity: per step, 1 to 127; default the key's own.
        accent: per step, 0 or 1 (1 = velocity 127).
        slide: per step, 0 or 1: the step ties into the next (live it re-attacks; the studio's mono synths glide).
        octave: per step, an octave shift, -3 to 3.
        cutoff: per step, a low-pass cutoff in Hz on that step's note.
        pan: per step, -1 to 1.
        transpose: semitones added to every step.
        key: the key's root ('A', 'F#'), with scale: held keys snap onto the scale; on a step list, key= moves it from
            the key it was given with, each note kept on its scale degree.
        scale: 'minor', 'major', 'dorian' ... or semitones [0, 2, 3, ...]; goes with key.
        restart: 'key' (default: a key pressed starts the pattern again at the next step), 'bar' or 'off'.
        swing: 0 to 0.5 of a step, on every second step.
        latch: True keeps the keys playing after release until a new chord is pressed.
        at: when it starts or changes: 'next_bar' (default), 'now', 'next_4', 'bar:17'.
        off: True stops it (at= a bar line too).
    """
    return _call(project, 'arp', source=source, pattern=pattern, degrees=degrees, notes=notes, rate=rate,
                 octaves=octaves, gate=gate, velocity=velocity, accent=accent, slide=slide, octave=octave,
                 cutoff=cutoff, pan=pan, transpose=transpose, key=key, scale=scale, restart=restart, swing=swing,
                 latch=latch, at=at, off=off)


@op()
def live_midi_fx(project: str, source: str = None, chain: list = None, at: str = 'next_bar',
                 off: bool = False) -> str:
    """Set, change or take off a chain of MIDI effects on a patched input's keys in a running set (live_midi: a
    keyboard, a loopMIDI port or 'screen keys'): each key plays what a chain of Ableton-style effects makes of it,
    Chord, Scale, Pitch, Velocity, Note Length and Random. Reach for it when the person plays keys live and wants
    chords, a scale or random notes from them. track_midi_fx sets the same chain on a song track offline, and the same
    key on the same beat makes the same notes live and rendered, dice included.
    A recorded take (live_played) keeps the notes the chain made, dice as rolled live, so written into a song it plays
    what was heard (raw=True there gives the keys). A key's release ends exactly the notes it started, even when the
    chain changed while it was held. With live_arp on the same input the chain runs first: the arp steps the notes it
    makes. live_status shows the chains. Tell the person what their keys will do before it lands.
    Effects (as track_midi_fx takes them): {'type': 'chord', 'intervals': [0, 4, 7], 'velocity': 0.8}; {'type': 'scale',
    'key': 'A', 'scale': 'minor', 'mode': 'nearest' | 'up' | 'down' | 'drop'}; {'type': 'pitch', 'transpose': 12,
    'lowest': 'C3', 'highest': 'C6', 'fold': False}; {'type': 'velocity', 'out': [40, 110], 'curve': 0.5, 'random': 10}
    or {'fixed': 100}; {'type': 'length', 'beats': 0.5} (every note the key starts ends that many beats after it
    sounded, on the set's clock, whatever the key does) or {'scale': 2} (that multiple of how long the key was held;
    below 1 a note ends at its key's release live, since the length is known only then); {'type': 'random', 'chance':
    0.5, 'choices': 2, 'interval': 12, 'sign': 'up' | 'down' | 'both', 'seed': 0} (key + scale makes the moves scale
    steps).

    Args:
        source: the patched input (its name or a unique part); given alone, shows its chain; None with no chain lists
            every chain on.
        chain: a list of effects (above), applied in order; a new chain replaces the old one.
        at: when it starts, changes or stops: 'next_bar' (default), 'now', 'next_4', 'bar:17'; keys pressed from that
            beat use it.
        off: True takes the chain off.
    """
    return _call(project, 'midi_fx', source=source, chain=chain, at=at, off=off)


@op()
def live_midi_out(project: str, track: str = None, port: str = None, channel: int = None, audio: bool = None,
                  offset_ms: float = None, at: str = 'now', remove: bool = False, program: int = None) -> str:
    """Send a live track's notes out as MIDI to a port: a hardware synth, or a loopMIDI port (Windows) or the IAC bus
    (Mac) into Ableton, FL Studio or any DAW, whose instrument then plays the part. Reach for it when the person wants a
    set's part played by their own synth or plugin, or ismail's notes in their DAW while the set plays. live_midi_clock
    sends the tempo only, midi_write writes a song's notes to a file.
    Every note its clips play from `at` goes out with its velocity and length, transposed with its deck, at the moment
    its audio would reach the speakers, so the synth lines up with the set. Call again to change channel, audio, offset
    or program; another port moves it. A stop or the set's end sends each held note its note-off, then All Notes Off (CC
    123). With no track: the outputs, the routes and the clock. A program change goes just before the notes of its beat,
    and again to a new port when the route moves.

    Args:
        track: a live track, or a deck's part ('A.bass'); None reports the outputs, the routes and the clock.
        port: an output's name or a unique part of it (midi_ports lists them).
        channel: 1 to 16; default 10 for a kit or drum, else the lowest free one on that port.
        audio: False takes the track off the speakers and the render workers (the synth is its sound); True brings it
            back (from its next renders, a few seconds).
        offset_ms: moves every message on that port later, or earlier when negative, -500 to 2000, to meet a synth's or
            DAW's own delay (set it by ear against the kick).
        at: when notes start going out: 'now' (default: the first beat the mixer has not mixed) or a live_queue `at`
            value.
        remove: True stops the route: each held note gets its note-off, then All Notes Off (CC 123) on its channel.
        program: a program change, 1 to 128 as GM or the synth's screen numbers them (1 piano, 33 acoustic bass, 81
            square lead in GM): on a new route at its start, else at `at`.
    """
    return _call(project, 'midi_out', track=track, port=port, channel=channel, audio=audio, offset_ms=offset_ms,
                 at=at, remove=remove, **({'program': program} if program is not None else {}))


@op()
def live_midi_clock(project: str, port: str = None, on: bool = True, position: bool = False,
                    offset_ms: float = None) -> str:
    """Send MIDI clock from a running set to a port, so Ableton, FL Studio or a drum machine plays at the set's tempo
    and starts on its bar line; or stop it. Reach for it when another app or a hardware box should play in time with the
    set. live_midi_clock_in makes the set follow another app's clock instead, live_midi_timecode sends its position
    (MTC), live_link syncs over the network.
    24 pulses per quarter note at the set's tempo (one tempo per set) start at once, so the receiver can lock to it;
    Start goes out right before the first pulse of the next bar line, which becomes the other app's bar 1. The set's end
    sends Stop too. The other app must take clock in from that port: in Ableton, the port's Sync on (Preferences,
    Link/Tempo/MIDI), then EXT; in FL Studio, the port enabled as an input in MIDI settings with its sync on, then
    external sync. With no port: what is sending (live_status says it too).

    Args:
        port: an output's name or a unique part of it (midi_ports); None reports what is sending.
        on: True (default) sends clock; False sends Stop.
        position: True sends that bar's Song Position Pointer first and Continue instead of Start, for a DAW that
            follows song position (it lands on the same bar number).
        offset_ms: as live_midi_out's, -500 to 2000 ms, shared by the port.
    """
    return _call(project, 'midi_clock', port=port, on=on, position=position, offset_ms=offset_ms)


@op()
def live_midi_clock_in(project: str, source: str = None, on: bool = True, transport: str = None,
                       offset_ms: float = None, bandwidth_hz: float = None, tempo_tol_bpm: float = None,
                       phase_tol_ms: float = None, max_bend_pct: float = None, step_beats: int = None,
                       dropout_ms: float = None) -> str:
    """Follow another app's MIDI clock in: a DAW or a drum machine sets the running set's tempo and beat, and with
    transport='follow' its Start, Stop and Continue. Reach for it when the set should follow, sync to or slave to an
    external clock, the tempo of my drum machine or my DAW, when something else leads and ismail plays in time with it
    (the other way round, the set leading: live_midi_clock).
    The tempo comes from the 24 ticks per beat through a loop filter. The set changes tempo the way live_tempo does (its
    notes render again from the change), at the first beat its renders can reach, in steps the settings below bound, to
    land ismail's beats on theirs. A dropout (no tick for dropout_ms) holds the last tempo and says so; the set plays
    on.
    transport='follow': their Stop silences the set at once (its time and queue run on), Start or Continue bring it back
    in on the first of their bar lines it can reach (ismail mixes ahead, so not their very first beat): it runs through
    the silent stretch at the tempo that lands its own bar line there, and the reply's news says "their bar 3 = ismail
    bar 17". Start counts from their bar 1, Continue from their Song Position. A Start while the set plays silences it
    until that bar (one to two bars).
    Clock out (live_midi_clock) and the arp follow the followed tempo. Clock in and clock out on one port is refused
    (the set would chase its own clock). While it is on, live_tempo is refused. Call again to change a setting (one left
    out keeps its value); with no source: the inputs and the follow; live_status shows it too. A video or a DAW's
    timecode: live_midi_timecode_in; an Ableton Link session: live_link. Not yet: their meter (ismail's beats per bar is
    assumed), forwarding their Start/Stop to clock out.

    Args:
        source: an input's name or a unique part of it (midi_sources; Ableton or FL Studio send it through a loopMIDI
            port); None reports the inputs and the follow.
        on: True (default) follows; False lets go (the tempo holds).
        transport: 'follow' (default): their Start, Stop and Continue drive the set (above); 'tempo': tempo and beats
            only, their transport ignored.
        offset_ms: positive lands ismail later, for an app whose sound comes out late (-500 to 2000; set it by ear
            against their kick).
        bandwidth_hz: the loop filter, 0.05 to 5 (default 0.5): a steady tempo change shows about 0.215 / bandwidth_hz s
            late; higher follows sooner and wobbles more on a jittery clock.
        tempo_tol_bpm: the smallest tempo difference the set changes for, 0.01 to 5 BPM (default 0.25).
        phase_tol_ms: the largest beat offset left alone, 0.5 to 50 ms (default 4).
        max_bend_pct: the most one step may bend the tempo, 0.5 to 25 % (default 3).
        step_beats: beats between tempo changes, 1 to 64 (default one bar).
        dropout_ms: ms with no tick before the clock counts as lost, 50 to 5000 (default 300).
    """
    return _call(project, 'midi_clock_in', source=source, on=on, transport=transport, offset_ms=offset_ms,
                 bandwidth_hz=bandwidth_hz, tempo_tol_bpm=tempo_tol_bpm, phase_tol_ms=phase_tol_ms,
                 max_bend_pct=max_bend_pct, step_beats=step_beats, dropout_ms=dropout_ms)


@op()
def live_midi_timecode(project: str, port: str = None, on: bool = True, rate=None, offset=None,
                       offset_ms: float = None) -> str:
    """Send MIDI Time Code (MTC) from a running set to a port: the set's time from its start, so a DAW, an editor or a
    tape machine that chases timecode follows the set's position; or stop it. Reach for it when the set leads and
    another app takes its time from it: send timecode to my DAW or my video editor (for tempo and beats,
    live_midi_clock; the other way round, live_midi_timecode_in).
    Quarter frames go out four a frame, each when its time reaches the speakers (as live_midi_out's notes), after a
    full-frame message of the first frame, so the receiver locates there first. The time is the set's seconds: a tempo
    change does not move it. Call again with another offset or rate to locate there. The set's end stops it, and after
    it the call is refused (nothing would go out). Another port: the old one stops, and the reply says so. Timecode out
    and timecode in on one port is refused. With no port: what is sending (live_status says it too).

    Args:
        port: an output's name or a unique part of it (midi_ports); None reports what is sending.
        on: True (default) sends; False stops the quarter frames, which a receiver takes as a stop.
        rate: frames per second, as the receiver is set: 24, 25 (default), 29.97 (drop-frame, MTC's own code for it;
            '30df' says the same) or 30; 29.97 non-drop is not yet.
        offset: the timecode the set's start reads as, 'hh:mm:ss:ff' (e.g. '01:00:00:00') or seconds (default 0).
        offset_ms: as live_midi_out's, -500 to 2000 ms, shared by the port.
    """
    return _call(project, 'midi_timecode', port=port, on=on, rate=rate, offset=offset, offset_ms=offset_ms)


@op()
def live_midi_timecode_in(project: str, source: str = None, on: bool = True, rate=None, offset=None,
                          offset_ms: float = None, bandwidth_hz: float = None, tempo_tol_bpm: float = None,
                          phase_tol_ms: float = None, max_bend_pct: float = None, step_beats: int = None,
                          dropout_ms: float = None) -> str:
    """Follow another app's MIDI Time Code (MTC) in: a video player, a DAW or a tape machine leads the running set's
    position, its play, stop and locate. Reach for it when the set should sync to video timecode, chase or follow their
    timecode or SMPTE time, play when the video plays and stop when it stops (a tempo and beat to follow:
    live_midi_clock_in; the set leading: live_midi_timecode).
    MTC carries no tempo, so the set keeps its own (live_tempo works) and lays its bar lines on their time: their bars
    run from offset at the set's tempo. When their time runs (eight quarter frames in order, two frames after they
    start) the set goes silent and comes in on the first of their bar lines it can reach (one to two bars; the news says
    "their 01:00:04:00 = ismail bar 33"), then keeps its beats on theirs and follows their speed (a varispeed or a tape
    1% fast) with tempo changes as live_midi_clock_in makes them. No quarter frame for dropout_ms (under it the set
    plays through the gap): their transport stopped, and the set is silent until their time runs again. A full-frame
    message (a locate), a jump in their time, or a new rate relocks the same way; running backwards silences it.
    An offset their rate has no label for (00:01:00:00 at drop-frame, frame 24 at 24 fps) is not followed: the news and
    live_status name the label that exists (pin rate= to have it checked when given). A grid live_tempo moved holds
    through their stops, locates and relocks; a new offset or rate starts it again from offset. A sender that holds
    quarter frames and lets them out at once plays through: their numbering runs on, so it is no jump. With MIDI clock
    in on too, the clock leads (it carries the tempo) and timecode only reads their time. Call again to change a setting
    (one left out keeps its value); with no source: the inputs and the chase; live_status shows their time, the lock and
    the phase. Not yet: placing the set at their exact time (a live set cannot jump), their tempo map, 29.97 non-drop.

    Args:
        source: an input's name or a unique part of it (midi_sources); None reports the inputs and the chase.
        on: True (default) follows; False lets go.
        rate: 24, 25, 29.97 (drop-frame) or 30 to take only that rate (another is not followed, and the news says so);
            'any' (the default) takes what they send.
        offset: their time that is their bar 1, 'hh:mm:ss:ff' or seconds (default 0).
        offset_ms: positive lands ismail later, for an app whose sound is late (-500 to 2000).
        bandwidth_hz: the loop filter, 0.05 to 5 (default 0.5): lower is steadier, higher follows a speed change sooner.
        tempo_tol_bpm: the smallest tempo difference the set changes for, 0.01 to 5 BPM (default 0.25).
        phase_tol_ms: the largest beat offset left alone, 0.5 to 50 ms (default 4).
        max_bend_pct: the most one step may bend the tempo, 0.5 to 25 % (default 3).
        step_beats: beats between tempo changes, 1 to 64 (default one bar).
        dropout_ms: ms with no quarter frame before their time counts as stopped, 100 to 5000 (default 250).
    """
    return _call(project, 'midi_timecode_in', source=source, on=on, rate=rate, offset=offset, offset_ms=offset_ms,
                 bandwidth_hz=bandwidth_hz, tempo_tol_bpm=tempo_tol_bpm, phase_tol_ms=phase_tol_ms,
                 max_bend_pct=max_bend_pct, step_beats=step_beats, dropout_ms=dropout_ms)


@op()
def live_link(project: str, on: bool = True, follow: bool = None, lead: bool = None, quantum: float = None,
              start_stop: bool = None, offset_ms: float = None, tempo_tol_bpm: float = None,
              phase_tol_ms: float = None, max_bend_pct: float = None, step_beats: int = None) -> str:
    """Join, change or leave an Ableton Link session with a running set: Ableton Live, Bitwig, a phone or tablet app, or
    any other Link app on the same network or computer, all at one tempo and on one beat. Reach for it when the set
    should sync with Link, play in time with Ableton Live over the network, jam with a Link app, or share its tempo with
    other apps (MIDI cables and ports instead: live_midi_clock_in, live_midi_clock).
    live_link(project) joins and follows: the session's tempo and beat phase lead the set. Their bar lines are where
    Link's phase is 0 (quantum beats apart). Joining waits 1 s for peers. Alone, the session takes the set's beat and
    nothing is heard to change; with peers the set stays as it is when it already plays on their beat and bar lines,
    else it goes silent and comes in on the session's next bar line it can reach (one to two bars), then keeps its beats
    on theirs with tempo changes as live_midi_clock_in makes them. A peer's tempo change is heard about 1.5 s later (the
    set's notes render again from it); their beat jumping, or the set more than a beat off, relocks the same way. While
    it only follows, live_tempo is refused. A second leader that keeps putting its own tempo back is not fought (the
    news names live_link(follow=True) and live_link(lead=True)).
    Call again to change a setting (one left out keeps its value): it relocks only when it moves their bar lines off the
    set's (the news says which). live_status shows the peers, the session's tempo and beat, the lock and the phase.
    Refused while MIDI clock in or timecode in is on (one leader). Needs the aalink add-on (pip install "ismail[link]",
    or under uvx the line the error names; GPLv3+, while ismail stays MIT): without it the call says what to install and
    installs nothing. Not yet: bridging clock in or timecode in into a Link session.

    Args:
        on: True (default) joins or stays; False leaves the session.
        follow: True (on joining) lets the session's tempo and beat lead the set; False, with lead=True, makes ismail
            the session's clock.
        lead: True: live_tempo works and each change reaches the session when its bar is heard; with follow=False, the
            set's tempo and bar lines go to the session at once and a peer's change is set back.
        quantum: beats from one of the session's bar lines to the next, 1 to 64; default the set's beats per bar.
        start_stop: True turns on Link's start/stop sync: following, the session's stop silences the set and its start
            brings it in on the next bar line; leading, joining starts the session and leaving stops it.
        offset_ms: positive lands ismail later, for an app whose sound is late (-500 to 2000).
        tempo_tol_bpm: the smallest tempo difference the set changes for, 0.01 to 5 BPM (default 0.25).
        phase_tol_ms: the largest beat offset left alone, 0.5 to 50 ms (default 4).
        max_bend_pct: the most one step may bend the tempo, 0.5 to 25 % (default 3).
        step_beats: beats between tempo changes, 1 to 64 (default one bar).
    """
    return _call(project, 'link', on=on, follow=follow, lead=lead, quantum=quantum, start_stop=start_stop,
                 offset_ms=offset_ms, tempo_tol_bpm=tempo_tol_bpm, phase_tol_ms=phase_tol_ms,
                 max_bend_pct=max_bend_pct, step_beats=step_beats)


@op(mutates=True)
def live_played(project: str, source: str = None, bars=8, fit: bool = False, from_bar: int = None, into: str = None,
                bar: int = 1, mode: str = 'replace', placement: str = 'A', lanes=None, mpe=None,
                raw: bool = False) -> str:
    """Show what the person played on their keys in a running set as notes text, or write it into a song track (into=).
    The lines: 'bar | +beat | pitch | d= | v=' in this engine's bars, the same notes format tracks take (note-offs held
    while the sustain pedal was down). Read it to answer what they played or to quote a phrase back. Reach for it when
    the person wants to know or keep what they played on their MIDI keyboard: record a take into a track of the song
    (keep a take, the random rolls of its effects as played) instead of copying the lines into notes_write. live_record
    keeps the set's audio instead, midi_read imports a MIDI file.
    Clock: each note is where it sounded against the beat the player heard (the press plus the keys' delay to the
    speakers, which the header names in ms), because a player by ear lines up what they hear with the kick.
    To loop a take back, use fit=True rather than rounding the lines to the grid: it groups the hits (keys within 0.15
    beat are one), fits a 16th grid with a free offset, says the offset, the rms error in ms, the drift per bar and the
    rhythm's shape in 16ths (3-3-2), and prints the snapped notes twice as live_queue notes (beats from the clip start,
    bar 1 = the take's first bar, or from_bar): A as played, B with the first hit on a downbeat. Where the take sits
    against the kick is a musical choice the data cannot make: play both and let the player pick by ear. When every key
    has the same velocity (a keyboard that sends one), the reply says so and suggests an accent shape; the lines keep
    the velocity.
    Recording into the song: into= writes one input's take into an existing track of the project in this folder. Without
    fit it writes the take as it sounded: off the grid where it was played, each note's velocity and length, the pedal's
    holds. With fit=True it writes the snapped notes at placement. The reply says what was written, how to hear it, and
    undo() takes it back.
    The played expression goes in too: the take's pitch bend, pressure and controllers (the key log keeps them, whether
    or not the sound took them live) become the track's lanes (automation inst.lane.<name>) over the take, by
    live_midi's map: bend <- pitch bend (+-2, or +-48 per note with MPE), vib <- cc:1 (0..50 cents), level <- pressure
    (0..+6 dB), or the patch's own lanes= while the input is patched. Poly pressure goes onto the channel's pressure by
    the newest key held (a key that sends none is at 0), since a song's lanes are per track. The lanes run to the take's
    last bar line, so a wheel let go after the last note springs back, and a bend or pressure still off rest there goes
    back to rest on that line. They replace the track's points over the take's bars, and on to the last point when a
    note is held past them; the song's own point on the bar line after stays (mode='add' merges only notes). With fit
    they move with the notes.
    MIDI effects: keys played through live_midi_fx come as the notes its chain made of them, as they sounded (its random
    choices as rolled live, its note lengths), so a take written into a song plays what was heard and does not roll the
    dice again. With live_arp on too, they are the notes the arp held, not its steps. The reply says whether it gave the
    chain's notes or the keys.

    Args:
        source: one input (its name, a unique part, or its log's name, which reads after unplugging); default every
            input (into= needs one when several played).
        bars: the last `bars` bars that had keys (default 8), or [a, b] for those engine bars; ask the player which
            part, never guess.
        fit: True snaps the take to a 16th grid (above) and prints placements A and B as live_queue notes.
        from_bar: with fit=True or into=, the engine bar that counts as the take's bar 1; default the first bar with a
            note.
        into: a track of the project in this folder to write the take into; it must exist (track_add first, with the
            sound to keep). None only reads.
        bar: with into=, the song bar the take's first bar lands on (default 1).
        mode: with into=, 'replace' (default) clears the bars the take covers on the track first; 'add' merges.
        placement: with into= and fit=True, 'A' (as played, the default) or 'B' (the groups from beat 1), as the reply
            named them; ask the player first.
        lanes: with into=, the expression map ({lane: {'midi': 'bend' | 'pressure' | 'cc:<n>', 'range': [lo, hi]}}, any
            lane the song's voice has; {lane: None} leaves one out), or False for notes only.
        mpe: with into=, read each note's own channel: True or 'lower', 'upper', or False; default as the input is
            patched, else the MPE configuration the log holds.
        raw: True gives the keys pressed instead of what live_midi_fx made of them (for a track whose own track_midi_fx
            makes the notes).
    """
    rw = {'raw': True} if raw else {}                # an older engine takes the rest
    if into is None:
        if bar != 1 or mode != 'replace' or str(placement).upper() != 'A' or lanes is not None or mpe is not None:
            raise OpError("bar, mode, placement, lanes and mpe say where and how into='<track>' writes the take; add "
                          "into=, or leave them out to read the lines")
        return _call(project, 'played', source=source, bars=bars, fit=fit, from_bar=from_bar, **rw)
    return _record(project, into, source, bars, fit, from_bar, bar, mode, placement, lanes, mpe, raw)


def _record(project, into, source, bars, fit, from_bar, bar, mode, placement, lanes=None, mpe=None, raw=False):
    """live_played(into=...): the engine's take written into a song track, as midi_read writes a file's notes and
    lanes."""
    from .. import midilanes as ML
    from ..api import _clear, _kit_warning, _load
    from ..notation import fmt_num, midi_to_name
    if mode not in ('replace', 'add'):
        raise OpError(f"mode {mode!r}: 'replace' (clears the take's bars on the track first) or 'add' (merges)")
    try:
        bar = int(bar)
    except (TypeError, ValueError):
        bar = 0
    if bar < 1:
        raise OpError("bar: the song bar the take's first bar lands on, from 1")
    P = _load(project)
    if into not in P.d['tracks']:
        raise OpError(f"no track {into!r} in {P.root}: track_add(project={project!r}, name={into!r}, instrument=...) "
                      f"first, with the sound the take should keep (tracks now: {list(P.d['tracks']) or 'none'})")
    tr = P.track(into)
    extra = {k: v for k, v in (('lanes', lanes), ('mpe', mpe)) if v is not None}   # an older engine takes the rest
    if raw:
        extra['raw'] = True
    t = _call(project, 'take', source=source, bars=bars, fit=fit, from_bar=from_bar, placement=placement, **extra)
    bpb = P.bpb
    base = P.bar_to_beat(bar)
    rows = [[round(base + s, 6), int(p), d, int(v)] for s, p, d, v in t['notes']]
    last = bar + int((max(r[0] for r in rows) - base) // bpb)
    removed = _clear(tr, base, P.bar_to_beat(last + 1)) if mode == 'replace' else 0
    tr['notes'] = sorted(tr['notes'] + rows)
    auto = tr.setdefault('automation', {}) if t.get('lanes') else {}
    for lane, pts in (t.get('lanes') or {}).items():
        pts = [[round(base + b, 6), v] for b, v in pts]
        key = 'inst.lane.' + lane
        if mode == 'replace':        # the take's bars, and on to its last point when a note is held past them
            auto[key] = ML.splice(auto.get(key, []), pts, base, max(P.bar_to_beat(last + 1), pts[-1][0]))
        else:
            a, z = pts[0][0], pts[-1][0]
            auto[key] = sorted([q for q in auto.get(key, []) if not a <= q[0] <= z] + pts)
    P.save()
    pitches, vels = [r[1] for r in rows], [r[3] for r in rows]
    eng = (t['first_bar'], t['first_bar'] + last - bar)
    L = [f"{into}: wrote {len(rows)} notes from {t['source']} (the engine's bars {eng[0]}-{eng[1]}) into bars "
         f"{bar}-{last} ({mode}" + (f", replaced {removed} notes" if removed else '') + f"), "
         f"{midi_to_name(min(pitches))}-{midi_to_name(max(pitches))}, v={min(vels)}-{max(vels)}"]
    L += ['  ' + x for x in t['lines']]
    if t.get('lanes'):
        have = ML.voice_lanes(tr.get('instrument'), P.root)
        miss = [x for x in t['lanes'] if x not in have]
        if miss:
            L.append(f"{into} plays a sound with no {'/'.join(miss)} lane: the points are kept as automation "
                     f"(automation_read shows them) and sound once the track plays a performer voice that has "
                     f"{'it' if len(miss) == 1 else 'them'} (voice_help lists a voice's lanes)")
    fx = t.get('fx') or {}
    if tr.get('midi_fx') and fx.get('keys') and not fx.get('raw'):
        L.append(f"{into} has its own MIDI effects (track_midi_fx): they run again on these notes at render, which "
                 f"the chain live already made. raw=True writes the keys instead, or track_midi_fx(project="
                 f"{project!r}, track={into!r}, off=True) plays these as written")
    elif fx.get('raw') and fx.get('keys') and not tr.get('midi_fx'):
        L.append(f"raw: {into} has no MIDI effects, so it plays the keys as pressed, not what the chain made of them "
                 f"live: leave raw out to write the chain's notes")
    if abs(t['bpm'] - P.d['bpm']) > 0.01:
        L.append(f"the set plays at {fmt_num(round(t['bpm'], 2))} BPM, the song at {fmt_num(P.d['bpm'])}: the notes "
                 f"keep their beats, so the take plays at the song's tempo")
    if t['bpb'] != bpb:
        L.append(f"the set has {t['bpb']} beats a bar, the song {bpb}: the notes keep their beats, so bar numbers "
                 f"differ")
    if last > P.d.get('length_bars', last):
        L.append(f"the song is {P.d['length_bars']} bars long and the take ends in bar {last}: "
                 f"project_set(length_bars={last}) to hear it all in a full render")
    L.append(f"hear it: render(project={project!r}, bars=[{bar}, {last}]), then play_file the render (say first that "
             f"it plays out loud); notes_read(project={project!r}, track={into!r}, bars=[{bar}, {last}]) shows the "
             f"lines")
    L.append(f"undo: undo(project={project!r}) puts {into} back as it was before this write")
    return _news(t, '\n'.join(L)) + _kit_warning(tr, rows)


@op()
def live_keys_page(project: str, phone: bool = False, sender: str = None) -> str:
    """Give the addresses of an on-screen keyboard that plays into a running set, for someone with no MIDI instrument
    who wants to play a part (a jam, a lead over the set); optional. Reach for it when there is no keyboard to play. A
    real keyboard needs none of this (midi_sources, live_midi). The page plays straight into this project's running
    engine as the input 'screen keys', with no virtual MIDI port: patch it like any input, live_midi(source='screen
    keys', track=... or instrument=...), and live_played(source='screen keys') reads back what they played.
    It has two to three octaves (two rows on a phone held upright), octave shift, a sustain toggle, velocity from where
    the key is pressed (near the top is soft), multi-touch chords, the mouse, and the computer keyboard (Z and Q rows,
    arrows for octave, Space for the pedal); it says whether it is connected and what it plays. The reply gives the
    address on this computer (the engine serves it) and, while the phone server runs, the phone's. The keys sound from
    this computer's speakers, not in the phone's stream, and opening them leaves the phone page (its stream stops): for
    someone in the room. Tell the person before their keys first sound.

    Args:
        phone: True also puts a panel on the phone page with a button that opens the keys (the phone server must run:
            phone_start).
        sender: your name on that panel, as phone_panel_show takes it.
    """
    st = _call(project, 'keys')
    port = (_engine_record(project) or {}).get('port')
    L = [f"keys page here: http://127.0.0.1:{port}/keys (this computer's browser: mouse, touch screen or the "
         f"computer keyboard)"]
    from ..phone import ops as PO
    pport = PO._port()
    if pport is None:
        if phone:
            raise OpError("the phone server is not running: phone_start() first, then live_keys_page(phone=True)")
        L.append("on a phone: phone_start(), then live_keys_page(phone=True)")
    else:
        url, hint = PO._tailnet(pport)
        L.append(f"on the phone: {url}keys" if url else f"on the phone: not reachable yet ({hint})")
        if phone:
            PO._call('panel_show', title='Play along', link='/keys?from=phone', link_label='Open the keys',
                     text='Keys on the screen that play into the set from the speakers in the room. Near the top '
                          'of a key is soft, near the bottom is loud.', who=sender)
            L.append("posted a panel on the phone page with a button that opens the keys")
    if st.get('patched'):
        ready = '' if st['ready'] >= st['of'] else f" ({st['ready']} of {st['of']} notes ready)"
        L.append(f"the keys play {st['what']}{ready}")
    else:
        L.append(f"the keys play nothing yet: live_midi(project={project!r}, source='screen keys', track='<a live "
                 f"track>' or instrument=...) first; until then the page says no sound is chosen")
    L.append("they sound from this computer's speakers; live_played(source='screen keys') reads what was played")
    return '\n'.join(L)
