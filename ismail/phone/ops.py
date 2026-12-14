"""phone_* ops: agents drive the phone page and read what the person sends from it (server.py says how it works)."""
import hashlib
import json
import re
import os
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from ..api import OpError, op
from .. import guards, machine
from . import server as S


def _running():
    """(the phone folder of the running server, its server.json record), or (the phone folder now, None). The folder
    now comes first; a server started before config_set('phone.home') moved it is found in the old one."""
    hs = S.homes()
    for h in hs:
        try:
            rec = json.loads((h / 'server.json').read_text(encoding='utf8'))
            int(rec['port'])
            return h, rec
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return hs[0], None


def _port():
    rec = _running()[1]
    return int(rec['port']) if rec else None


# the fields of each server op that the person reads on the page: guards.check_private scans them before they go
SHOWN = {'say': ('text',), 'panel_show': ('title', 'text', 'buttons', 'inputs', 'link_label'), 'ask': ('text',),
         'exam': ('title', 'question', 'chips', 'choices', 'clips'), 'offer': ('label', 'title', 'album', 'artist'),
         'buttons': ('buttons',), 'now': ('now', 'next', 'recording_why', 'sections'), 'restarting': ('why',)}


def _shown(op_name, args):
    vals = []
    for f in SHOWN.get(op_name, ()):
        v = args.get(f)
        if f == 'clips':                                  # a clip's label and note are shown, never its path
            v = [{'label': c.get('label'), 'note': c.get('note')} for c in v or [] if isinstance(c, dict)]
        vals.append(v)
    return vals


def _call(op_name, timeout=30, **args):
    note = guards.check_private(*_shown(op_name, args)) if op_name in SHOWN else ''
    port = _port()
    if port is None:
        raise OpError("the phone server is not running: phone_start() first (it relays the live set to the phone)")
    req = urllib.request.Request(f'http://127.0.0.1:{port}/agent', headers={'Content-Type': 'application/json'},
                                 data=json.dumps({'op': op_name, 'args': {k: v for k, v in args.items()
                                                                          if v is not None}}).encode())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read())
    except urllib.error.HTTPError as e:
        res = json.loads(e.read() or b'{}')
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        raise OpError(f"the phone server does not answer ({e}): phone_start() again "
                      f"(log: {_running()[0] / 'server.log'})")
    if not res.get('ok'):
        raise OpError(res.get('error', 'phone server error'))
    return guards.with_note(res['result'], note)


def _tailnet(port):
    """The tailnet https address for the port, when `tailscale serve` proxies it; else the command that would."""
    try:
        flags = 0x08000000 if os.name == 'nt' else 0
        st = json.loads(subprocess.run(['tailscale', 'status', '--json'], capture_output=True, text=True, timeout=10,
                                       creationflags=flags).stdout or '{}')
        host = (st.get('Self') or {}).get('DNSName', '').rstrip('.')
        sv = subprocess.run(['tailscale', 'serve', 'status'], capture_output=True, text=True, timeout=10,
                            creationflags=flags).stdout
    except (OSError, ValueError, subprocess.SubprocessError):
        return None, "tailscale is not installed or not running: the phone can only reach the page on this machine"
    if host and f'{host}:{port} ' in sv + ' ' and f'127.0.0.1:{port}' in sv:
        return f'https://{host}:{port}/', ''
    return None, (f"the tailnet does not reach it yet: run `tailscale serve --bg --https={port} http://127.0.0.1:{port}` "
                  f"once (it stays; tailnet only, never public), then the phone opens https://{host or '<this pc>'}:{port}/")


@op()
def phone_start(port: int = 8870, inbox: str = None) -> str:
    """Start the phone page server (idempotent): the live set in the person's pocket over the tailnet. It relays the
    newest live engine's master as an mp3 stream that keeps playing with the phone's screen off, and takes the
    person's taps and voice notes back, each stamped with the bar they heard. Never starts a set or plays sound here.
    Returns the address to give them. Read what they send with phone_watch or phone_listen; phone_restart reloads
    new page code without dropping them, phone_stop ends it.

    Args:
        port: the local port to serve on; already running, the running server is kept.
        inbox: also copy what they send to this file, as phone_route does; default only the playing engine's
            <project>/notes/phone_inbox.jsonl.
    """
    if _port():
        try:
            st = _call('status', timeout=5)
            if inbox:
                _call('route', inbox=inbox)
            url, hint = _tailnet(_port())
            h = _running()[0]
            moved = '' if h == S.home() else (f"\nit keeps its phone folder {h} until phone_restart(): the phone.home "
                                              f"setting now names {S.home()}")
            return f"already running: {url or hint}{moved}\n{st}"
        except OpError:
            pass
    home = S.home()
    home.mkdir(parents=True, exist_ok=True)
    if not S.ffmpeg():
        raise OpError("ffmpeg is not on PATH (or config_set('ffmpeg', <path>)): the phone stream needs it "
                      "(winget install -e --id Gyan.FFmpeg)")
    log = open(home / 'server.log', 'a', encoding='utf8')
    args = [sys.executable, '-m', 'ismail.phone.server', '--port', str(port)] + (['--inbox', inbox] if inbox else [])
    flags = (0x00000008 | 0x00000200 | 0x08000000) if os.name == 'nt' else 0   # detached, own group, no window
    subprocess.Popen(args, stdout=log, stderr=log, stdin=subprocess.DEVNULL, creationflags=flags,
                     cwd=os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                     start_new_session=os.name != 'nt')
    for _ in range(50):
        time.sleep(0.2)
        try:
            with urllib.request.urlopen(f'http://127.0.0.1:{port}/health', timeout=2) as r:
                if json.loads(r.read()).get('ok'):
                    break
        except (OSError, ValueError):
            continue
    else:
        raise OpError(f"the phone server did not come up on {port}: read {home / 'server.log'}")
    url, hint = _tailnet(port)
    return (f"phone page up: http://127.0.0.1:{port}/ here" + (f", {url} on the tailnet" if url else '') +
            (f"\n{hint}" if hint else '') +
            "\nTell the person: open it, press play, put the phone away; hold the mic to talk. Then phone_listen "
            "(or watch the inbox) for what they send.")


@op()
def phone_stop() -> str:
    """Stop the phone page server: the person's stream ends and the page goes quiet. phone_restart keeps them on."""
    home, rec = _running()
    if rec is None:
        return 'the phone server was not running'
    pid = rec.get('pid')
    try:
        if os.name == 'nt':
            subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True, timeout=10)
        else:
            os.kill(int(pid), 15)
    except (OSError, subprocess.SubprocessError):
        pass
    try:
        (home / 'server.json').unlink()
    except OSError:
        pass
    return f'stopped the phone server (pid {pid})'


@op()
def phone_restart(why: str = 'updating', when_idle: bool = False) -> str:
    """Restart the phone server (after a merge: it serves the new page code) without dropping the person: the page
    is told first ("updating, back in a few seconds"), reconnects the stream as soon as the server answers, and
    reloads itself into the new page code when it is next on screen and idle. Not running, it just starts it.

    Args:
        why: the few words the page shows while it restarts (cut at 80 characters).
        when_idle: True restarts only when nobody is on the stream; otherwise it says so and does nothing.
    """
    if _port() is None:
        return phone_start()
    st = _call('status', timeout=10)
    m = re.match(r'phone server: (\d+) listening', st)
    listening = int(m.group(1)) if m else 0
    if when_idle and listening:
        return f"not restarted: {listening} on the stream; try again later or without when_idle (the page reconnects)"
    told = _call('restarting', back_in_s=5, why=why)
    time.sleep(2.0)                                      # the page's long poll picks the notice up first
    stopped = phone_stop()
    started = phone_start()
    return f"{told}; {stopped}; {started.splitlines()[0]}"


@op()
def phone_status() -> str:
    """Show the phone server's state (it only reads, except that a watcher alarm already due may post a few seconds
    early): who is listening, the bar they hear and how far behind the room,
    the engine, the inbox, voice notes waiting for transcription, and what the page shows. Also: the open panels
    (id, sender, priority, kind), the panel the page shows now and since when, "exam in progress: <panel> for
    <sender> since <UTC time>" or "none", and the last inbox line number (the `since` for phone_listen).
    phone_presence lists the agents, devices and unclaimed notes."""
    return _call('status')


@op()
def phone_listen(who: str, since: int = None, wait: float = 25, page: bool = False, lead: bool = False) -> str:
    """Read what the person sent from the phone after a cursor, once: every inbox line, never filtered by owner; the
    agent decides what is its own, and exam_round lines (state started / finished, with the panel id, `for` and
    title) say when to keep quiet. Reach for it for a one-off look; phone_watch is the standing watcher (it loops
    this and keeps your cursor on disk), phone_timeline lays a session out on one clock.
    Returns oldest first, as JSON {since, lines}: taps (love = cut a highlight, change = change it up now,
    energy_up/energy_down, louder/quieter, pause/resume, start_set), mood (calm, steady, lift, peak), voice (then
    voice_text with the words, same id), answer / exam (to phone_ask, phone_panel_show, phone_exam), button
    (phone_buttons). Every line carries heard {bar, beat, of} (what they actually heard, not the engine's now),
    behind_s, room {bar, of} (the engine's bar then, there even when the page is off the stream) and now (the piece).

    Args:
        who: your name; the page shows who is listening while you call at least every 90 s.
        since: the inbox line to read after (the last call's `since`); default only lines that arrive from now.
        wait: seconds to wait for a line when there is none yet; 0 returns at once.
        page: True also returns the page's own actions (kind 'page': open, listen, stop, hidden/visible, scroll,
            download, clip play, panel open/close, note start/end).
        lead: True: you are the team lead, so the heartbeat's alarms (an agent's watcher down while the person is
            live) are addressed to you.
    """
    return _call('listen', timeout=float(wait or 0) + 15, who=who, since=since, wait=wait, page=page,
                 lead=lead or None)


@op()
def phone_claim(n: int, by: str, why: str = None) -> str:
    """Say you are the one passing on (or answering) the person's note `n`, BEFORE you do it. The first agent to call
    it owns the note; the server decides who was first, so two agents claiming at once cannot both win. Returns
    "yours: ..." (go ahead) or "taken: <agent> claimed note n at HH:MM: leave it to them" (do nothing with it).
    Every phone_listen and phone_watch line of a claimed note carries claimed {by, at}, and the person's page says
    "taken by <by>" under the note ("nobody has it yet" before anyone does). Claim the untagged notes
    (no `for`) you will act on; a note with a `for` is already that agent's. An untagged note nobody claims for 3
    minutes is the team lead's by default. phone_presence lists the unclaimed ones; hub_claim is the same for hub lines.

    Args:
        n: the note's inbox line number (its 'n' in the phone_watch or phone_listen line).
        by: your name, the same `who` your phone_watch uses.
        why: a few words shown with the claim, e.g. 'passing to Marketing'.
    """
    return _call('claim', n=n, by=by, why=why)


@op()
def phone_presence(minutes: float = 60) -> str:
    """Show who is here on the phone server, both sides, many to many (it only reads, except that a watcher alarm
    already due may post a few seconds early). Agents: every agent that called the
    phone server in the last 90 s, and whether its phone_watch is waiting now (watching) or it is busy between wakes.
    The person's devices: each page (phone, computer, tablet, Quest) with its browser, open or asleep, last seen, and
    whether it is on the stream. Then the person's untagged notes nobody has claimed (LEAD marks one past 3 minutes:
    the team lead's by default), the expected watchers, any WATCHER DOWN, and the recent claims. Read it before
    deciding whether a note is yours to pass on; phone_status is the server and stream, hub_presence the hub places.

    Args:
        minutes: how far back to list unclaimed notes and claims, in minutes.
    """
    return _call('presence', minutes=minutes)


@op()
def phone_expect(who: str, why: str, minutes: float = 180, by: str = None) -> str:
    """Say that `who`'s phone watcher must stay up for the next `minutes` (a set, a VR session, a jam): if it stops
    polling for 2 minutes, one alarm line goes to the lead's watcher (phone_watch lead=true) and the page tells the
    person who is not hearing them. Without it, an agent that watched in the last 30 min is expected anyway while the
    person is in VR (the Quest page open) or on the stream. Call it at the start of the set or session;
    phone_signoff(who) ends it.

    Args:
        who: the agent whose watcher must stay up (its phone_watch `who`).
        why: what it is for, a few words: 'a set', 'VR session', 'a jam'.
        minutes: how long, 1 to 1440 minutes.
        by: who set it; default `who`.
    """
    return _call('expect', who=who, why=why, minutes=minutes, by=by)


@op()
def phone_signoff(who: str, why: str = None) -> str:
    """Stop watching the phone on purpose (your work is done, the set is over): no alarm goes out when your watcher
    stops, and your phone_expect ends. Watching again later counts as before.

    Args:
        who: your name, the `who` your phone_watch used.
        why: a few words for the reply, e.g. 'set over'.
    """
    return _call('signoff', who=who, why=why)


# phone_watch: the standing watcher every agent runs. It used to live in one song folder and in the Live DJ's memory;
# after a context reset the DJ hand-rolled a script that kept no cursor and missed six of the person's notes in 36
# minutes. Now the cursor lives on disk per agent, so a reset or a killed watcher resumes where the last return left.
KEEP_PAGE = {'panel_close'}            # the only page action that wakes: 'Later' taps and panel opens woke for nothing
_RETRY_S = 10                          # the phone server restarting: look again after this
_ROUND_QUIET_S = 90                    # a held round is over this long after its last line
_LINE_CHARS = 1500


def _cursor_path(who):
    safe = re.sub(r'[^a-z0-9_-]+', '_', str(who).lower()).strip('_') or 'agent'
    return S.home() / 'cursors' / f'{safe}.json'


def _cursor_load(who):
    try:
        return int(json.loads(_cursor_path(who).read_text(encoding='utf8'))['since'])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _cursor_save(who, since):
    p = _cursor_path(who)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + f'.{os.getpid()}.tmp')
    tmp.write_text(json.dumps({'who': who, 'since': since, 'saved': time.time()}), encoding='utf8')
    os.replace(tmp, p)


def _wanted(d):
    """phone.md, 'Watching the phone' step 1: nothing filtered by owner; only page telemetry and the 'voice' line that
    says a note is being transcribed (its words follow as voice_text) stay out."""
    k = d.get('kind')
    if k == 'page':
        return d.get('what') in KEEP_PAGE
    return k != 'voice'


def _of_round(d, rnd):
    return bool(rnd) and (str(d.get('id', '')).startswith(rnd) or str(d.get('panel', '')).startswith(rnd))


def _clip(d, limit=_LINE_CHARS):
    """One line at most about `limit` characters as JSON: the longest text is cut, the rest kept whole."""
    d = dict(d)
    over = len(json.dumps(d, ensure_ascii=False)) - limit
    if over > 0:
        k = max((k for k, v in d.items() if isinstance(v, str)), key=lambda k: len(d[k]), default=None)
        if k is not None:
            d[k] = d[k][:max(40, len(d[k]) - over - 60)] + f" ... (cut; inbox line {d.get('n')} has it all)"
    return d


@op()
def phone_watch(who: str, since: int = None, wait_min: float = 100, round: str = None, lead: bool = False) -> str:
    """Watch the phone as the standing watcher: blocks until the person sends something, returns it, and remembers
    its place. Run it in the background (`python -m ismail phone_watch "who=<your role>"`), act on what it returns,
    and re-arm it FIRST after every wake, before any other work. Never write your own watcher. phone_listen is one
    look without a saved cursor; hub_watch watches the hub's places.
    It loops phone_listen(who, page=True) and returns every wanted line (a burst gathered with one more short look),
    oldest first, as JSON {lines, since, next}: nothing filtered by owner; only page telemetry (every page action but
    panel_close) and the 'voice' transcribing line (its words follow as voice_text) stay out.
    The cursor is saved per `who` (~/.ismail/phone/cursors/) only when it returns, so a killed watcher never
    skips a line and a re-arm resumes where the last return left off. With no saved cursor and no since it starts at
    the end of the inbox (history is never replayed) and says so. A phone server restart is waited out (it looks
    again every 10 s). An alarm addressed to another watcher does not wake you.

    Args:
        who: your role's name; it keys the saved cursor and shows on the page as listening.
        since: start after this inbox line instead of the saved cursor.
        wait_min: minutes with nothing before it returns {alive: true}, so you re-arm and read phone_status (a
            background task may be stopped at 2 hours).
        round: a card id prefix: you let a round of someone else's cards run; its lines are held (counted, not
            returned) and it wakes on anything else, or 90 s after the round's last line.
        lead: true: you are the team lead; the heartbeat's alarms (an agent's watcher down while the person is live)
            come to you, and you wake that agent.
    """
    notes = []
    if since is None:
        since = _cursor_load(who)
    hits, held, err, others = [], [], None, []
    t0 = last = time.time()

    def look(wait):
        nonlocal since, last
        res = json.loads(phone_listen(who, since=since, wait=wait, page=True, lead=lead))
        got = int(res.get('since', since or 0))
        if since is not None and got < since:              # the inbox is shorter than the cursor: never replay
            notes.append(f"the saved cursor ({since}) was past the inbox's end ({got}): now from {got}")
        if since is None:
            notes.append(f"no saved cursor for {who}: started at the end of the inbox (line {got}); history is not "
                         f"replayed (pass since=<n> to read from a line)")
        since = got
        if res.get('watching') is not None:
            others[:] = res['watching']
        for d in res.get('lines', []):
            if round and d.get('kind') in ('page', 'voice'):     # clip plays, a note recording: they are still at it
                last = time.time()
            if _of_round(d, round):
                held.append(d)
                last = time.time()
            elif _wanted(d) and not (d.get('kind') == 'alarm'                # another's alarm, or about you
                                     and (d.get('agent') == who or d.get('for') not in (None, who))):
                hits.append(_clip(d))

    def done(**extra):
        _cursor_save(who, since)
        arm = (f'python -m ismail phone_watch "who={who}"' + (' lead=true' if lead else '')
               + (f' round={round}' if extra.pop('_keep_round', False) else ''))
        out = {'who': who, 'since': since, 'lines': hits, **extra}
        if hits:
            out['also_watching'] = others
        if held:
            out['held'] = {'round': round, 'lines': len(held), 'answered': sum(d.get('kind') == 'exam' for d in held)}
        if notes:
            out['note'] = '; '.join(notes)
        open_notes = [d['n'] for d in hits if d.get('kind') in S.NOTE_KINDS and not d.get('for')
                      and not d.get('claimed')]
        downs = [d['agent'] for d in hits if d.get('kind') == 'alarm' and d.get('what') == 'watcher_down']
        then = (('act on these lines' + (f"; WATCHER DOWN {downs}: wake each (a message to its session) so it "
                                         f"re-arms phone_watch" if downs else '') + (f"; untagged notes {open_notes}: phone_claim(n, by='{who}') before you pass "
                                         f"one on or answer it, and leave it if the answer is taken"
                                         if open_notes else '')) if hits else 'read phone_status (is the server up, is anyone listening?)'
                if extra.get('alive') else 'the round is over: bring the sound back and start a fresh pass')
        out['next'] = (f"re-arm FIRST, in the background, before anything else: {arm} (the cursor is saved at "
                       f"{since}); then {then}")
        return json.dumps(out, ensure_ascii=False)

    while True:
        try:
            look(25)
            err = None
        except Exception as e:                                   # the phone server restarting: try again
            err = str(e)[:200]
            time.sleep(_RETRY_S)
        if hits:
            if len(hits) < 40:                                   # a burst (open + answer): one more short look
                try:
                    look(5)
                except Exception:
                    pass
            return done(_keep_round=bool(round))
        if round and held and time.time() - last > _ROUND_QUIET_S:
            return done(round_over=f"round {round} quiet {_ROUND_QUIET_S} s: "
                                   f"{sum(d.get('kind') == 'exam' for d in held)} cards answered")
        if time.time() - t0 >= float(wait_min) * 60:
            if since is None:                                    # never reached the server: nothing to save
                return json.dumps({'who': who, 'since': None, 'lines': [], 'alive': True,
                                   'error': err, 'next': f"the phone server does not answer: phone_status, then "
                                   f'phone_start if it is down, then python -m ismail phone_watch "who={who}"'})
            return done(alive=True, **({'error': err} if err else {}))


@op()
def phone_timeline(minutes: float = 15, kinds: list = None, limit: int = 200) -> str:
    """Show a take of the phone session, read only: everything from the phone in the last `minutes` on one clock,
    oldest first, one line each: the time, the bar in the room (and what the phone heard), then what happened: the
    page's own actions (opened, on which device; Listen and Stop; hidden and back; which section they scrolled to;
    downloads; clips played; panels), taps, moods, voice notes with their length and what they said. A line
    '-- <piece>' marks where the piece changed. Use it to lay what they said over what they did; phone_listen and
    phone_watch return the raw lines to act on.

    Args:
        minutes: how far back to look, in minutes.
        kinds: only these line kinds (page, tap, mood, voice, voice_text, answer, exam, button); default all.
        limit: at most this many lines, the newest kept.
    """
    return _call('timeline', minutes=minutes, kinds=kinds, limit=limit)


@op()
def phone_say(text: str, speak: bool = False, pin: bool = False, buzz: bool = False, voice: str = None,
              sender: str = None, priority: str = None, override_grant: str = None) -> str:
    """Show a caption on the phone page (the last 20 are kept). Reach for it for anything the person only needs to
    read; phone_ask and phone_panel_show are for something to decide, phone_unsay takes captions back.
    Spoken, they hear it in their pocket: only to answer something they said, never unprompted. With nobody on the
    stream it goes to the open page as a spoken clip instead.
    Refused: text naming a place or personal detail from the local private terms (rephrase it), and a yes/no
    question ("should I merge ...?") that a standing grant already answers (act on the grant and say what you did).
    phone.md, "Nothing personal on the page" and "Don't ask for what is granted".

    Args:
        text: the caption's words.
        speak: True also says it into the stream (Kokoro, the music ducked under it).
        pin: True keeps it at the top of the page (a "since you left" summary).
        buzz: True vibrates the phone if the page is open.
        voice: the Kokoro voice for speak; default af_heart.
        sender: your name, shown with the caption and used to match standing grants.
        priority: 'needs you' (sorts first, lights the corner key in the accent colour), 'normal' (default) or 'low'.
        override_grant: '<why the standing grant does not fit>': asks anyway and logs the reason.
    """
    guards.check_private(text)                    # first, so an override is never logged for text that cannot go
    g = guards.check_grant(text, guards.asks_yes_no(text), override_grant, 'phone_say', sender)
    return guards.with_note(_call('say', text=text, speak=speak, pin=pin, buzz=buzz, voice=voice, who=sender,
                                  priority=priority), g)


@op()
def phone_now(now: str = None, next: str = None, recording_why: str = None, mood: str = None,
              now_mark: str = None, next_mark: str = None, length: float = None, sections: list = None,
              into: float = None, now_of: list = None, sender: str = None) -> str:
    """Set what the phone page shows as now playing and next up (default: read from the engine), and why recording
    is on or off (the page always shows whether it is). Only the fields you pass change; '' clears one. Set the marks
    on every chapter change; without one the page shows a heart when they tapped Love this while that piece played.
    With length and sections the page keeps a position line on screen (elapsed / length, the next section).
    The now label expires when what it names stops, so a later script that never calls phone_now cannot leave a
    stale name up: by default it is tied to the clips playing as it goes up and those that start in the next 2 bars.

    Args:
        now: the now playing label.
        next: the next up label.
        recording_why: why recording is on or off, a few words.
        mood: the mood chip: calm, steady, lift or peak.
        now_mark: a mark beside the now piece: 'loved' (loved before, played again), 'replay' (played earlier, back
            again) or 'new' (just made); '' clears it.
        next_mark: the same mark for the next piece.
        length: the piece's length in seconds.
        sections: [{'at_s': 0, 'label': 'intro'}, {'at_s': 64, 'label': 'drop'}, ...], at most 24.
        into: seconds into the piece now, when it did not start as its name went up.
        now_of: clip, track or deck names the now label is tied to; [] leaves it up until replaced or cleared.
        sender: your name; accepted, but the page does not show it for now playing.
    """
    return _call('now', now=now, next=next, recording_why=recording_why, mood=mood, now_mark=now_mark,
                 next_mark=next_mark, length=length, sections=sections, into=into, now_of=now_of, who=sender)


VIDEO_MAX_H = 720
VIDEO_AS_IS_MB = 25


def _ffprobe_codec(path):
    """The video codec name of a file, or None when ffprobe is missing or cannot tell."""
    ff = S.ffmpeg()
    probe = None
    if ff:
        cand = os.path.join(os.path.dirname(ff), 'ffprobe' + ('.exe' if os.name == 'nt' else ''))
        probe = cand if os.path.isfile(cand) else shutil.which('ffprobe')
    if not probe:
        return None
    try:
        r = subprocess.run([probe, '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=codec_name',
                            '-of', 'csv=p=0', str(path)], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return (r.stdout or '').strip() or None


def phone_video_copy(video, video_wait='10m'):
    """A phone-sized copy of a video (H.264 + AAC MP4, faststart, at most 720 px tall), made here in the agent's
    process inside the machine's cpu slot, and kept in the phone's videos/ folder keyed by source path, size and
    mtime so one video is converted once. A small H.264 MP4 (25 MB or less) is used as it is."""
    src = Path(str(video)).expanduser().resolve()
    if not src.is_file():
        raise OpError(f'no video file {video}')
    st = src.stat()
    if src.suffix.lower() == '.mp4' and st.st_size <= VIDEO_AS_IS_MB * 1024 * 1024 and _ffprobe_codec(src) == 'h264':
        return str(src)
    key = hashlib.sha1(f'{src}|{st.st_size}|{st.st_mtime_ns}'.encode('utf8')).hexdigest()[:16]
    out_dir = S.home() / 'videos'
    out = out_dir / f'{re.sub(r"[^A-Za-z0-9_-]+", "_", src.stem)[:40]}_{key}.mp4'
    if out.is_file() and out.stat().st_size:
        return str(out)
    ff = S.ffmpeg()
    if not ff:
        raise OpError("a video needs ffmpeg to make a phone-sized copy, and none was found: install ffmpeg and put it "
                      "on PATH, or config_set('ffmpeg', <its path>), then send the video again")
    try:
        wait_s = machine.duration_s(video_wait) if str(video_wait).strip() not in ('', '0', 'none', 'None') else None
    except ValueError as e:
        raise OpError(str(e))
    out_dir.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix('.part.mp4')
    cmd = [ff, '-y', '-hide_banner', '-loglevel', 'error', '-i', str(src), '-map', '0:v:0', '-map', '0:a:0?',
           '-vf', f"scale=-2:'min({VIDEO_MAX_H},ih)'", '-c:v', 'libx264', '-crf', '28', '-preset', 'veryfast',
           '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '96k', '-movflags', '+faststart', str(tmp)]
    try:
        with machine.slot('cpu', f'phone video {src.name}', wait=wait_s, disk_gb=0.2, disk_path=str(out_dir)):
            r = subprocess.run(cmd, capture_output=True, text=True, creationflags=0x08000000 if os.name == 'nt' else 0)
    except machine.MachineBusy as e:
        raise OpError(f"the computer is busy; try again in a few minutes, or video_wait='30m' to stand in line "
                      f"longer. Detail: {e}")
    if r.returncode != 0 or not tmp.is_file():
        tmp.unlink(missing_ok=True)
        raise OpError(f"ffmpeg could not make a phone copy of {src.name}: {(r.stderr or '').strip()[-400:]}")
    os.replace(tmp, out)
    return str(out)


@op()
def phone_panel_show(panel_id: str = None, title: str = '', text: str = '', image: str = None, buttons: list = None,
                     inputs: list = None, wait: float = 0, sender: str = None, video: str = None,
                     video_wait: str = '10m', priority: str = None, link: str = None,
                     link_label: str = 'Open', override_grant: str = None) -> str:
    """Show a panel on the phone page (the stage_panel_show shape): title, text, an image, a video, buttons and
    inputs for a fuller answer. Send one only for something to decide; say everything else in a caption (phone_say).
    phone_ask is a plain yes/no, phone_exam a blind listening exam, phone_panel_close takes any of them down.
    A panel never pops up: it shows as a message on the page's corner key (a short buzz), and the person opens it
    when they choose, switches between open messages, or puts one back with Later. Any agent that controls the
    phone may use it.
    A tap arrives as kind 'answer' {id, answer, values: {input id: value}, for: sender}; Not now (on every panel)
    arrives as kind 'answer' with dismissed: true and answer null, which is not an answer. Every panel has a record
    button: what they say on it arrives as kind 'voice' and 'voice_text' with panel=<id> and for=<sender>.
    A video plays inline next to the buttons, inputs and voice reply (it pauses when they start to record), so they
    can watch and then ask about it. A phone-sized copy (H.264 + AAC MP4, at most 720 px tall) is made first, once
    per file and kept, inside the machine's cpu slot like any heavy job; it needs ffmpeg. A tap on the image opens
    it full screen, where they can pinch to zoom and move around it.
    Refused: a title, text, button or input naming a place or personal detail from the local private terms
    (rephrase it), and a yes/no or approve/deny panel (its buttons, or a choice's options, are yes and no words)
    whose title or text a standing grant covers: act on the grant, then post a caption saying what you did (phone.md).

    Args:
        panel_id: the panel's id; the same id replaces that panel; default a new id (in the reply).
        title: the panel's heading.
        text: the panel's body text.
        image: a local picture file shown in the panel.
        buttons: button labels; default ['Send'] with inputs, else ['OK'].
        inputs: [{'id', 'kind': 'choice' (one of options) | 'check' (any of) | 'toggle' | 'text', 'label', 'options',
            'optional'}]; a choice must be picked before a button sends unless 'optional': true.
        wait: seconds to block for the answer; 0 returns at once (the answer comes in the inbox).
        sender: your name; pass it so the answer and the voice reply come back marked for you.
        video: a local video file to play inline in the panel.
        video_wait: how long to stand in line for the machine to make the video copy ('10m'; '0' refuses at once
            when it is busy).
        priority: 'needs you' (sorts first, the corner key takes the accent colour while open), 'normal' (default) or
            'low' (sorts last).
        link: a path on this server, starting with one '/', for a big button that opens it in the same tab; the
            picture round is '/eye/<round>?from=phone' (exam_picture_round).
        link_label: the link button's words.
        override_grant: '<why the standing grant does not fit>': shows it anyway and logs the reason.
    """
    guards.check_private(title, text, buttons, inputs, link_label)   # before an override is logged or a video copied
    g = guards.check_grant([title, text], guards.is_yes_no(buttons, inputs, f'{title} {text}'), override_grant,
                           'phone_panel_show', sender)
    if video:
        video = phone_video_copy(video, video_wait)
    return guards.with_note(_call('panel_show', timeout=float(wait or 0) + 15, panel_id=panel_id, title=title, text=text, image=image,
                 buttons=buttons, inputs=inputs, wait=wait, who=sender, video=video, priority=priority,
                 link=link, link_label=link_label), g)


@op()
def phone_panel_close(panel_id: str) -> str:
    """Close one open panel, question or exam on the phone page (phone_panel_show, phone_ask or phone_exam), so the
    person no longer sees it; an answer already sent stays in the inbox. Says so when no open panel has that id.

    Args:
        panel_id: the id the panel was shown with: phone_panel_show's panel_id, phone_exam's exam_id, or the id in
            the show reply (phone_status lists the open ones).
    """
    return _call('panel_close', panel_id=panel_id)


@op()
def phone_ask(text: str, wait: float = 0, sender: str = None, override_grant: str = None) -> str:
    """Ask the person a yes/no question on the phone, as a panel with yes and no buttons; the answer arrives as kind
    'answer'. Reach for it for one plain yes/no; phone_panel_show takes other buttons, inputs, a picture or video.
    Refused when a standing grant already answers it (act on the grant, then say what you did in a caption), or when
    it names a private term.

    Args:
        text: the question.
        wait: seconds to block for the answer; 0 returns at once (the answer comes in the inbox).
        sender: your name; the answer comes back marked for you.
        override_grant: '<why the standing grant does not fit>': asks anyway and logs the reason.
    """
    guards.check_private(text)
    g = guards.check_grant(text, True, override_grant, 'phone_ask', sender)
    return guards.with_note(_call('ask', timeout=float(wait or 0) + 15, text=text, wait=wait, who=sender), g)


FLOORS = ('64k', '128k', 'same')      # floor pairs: the real clip against a 64 or 128 kb/s MP3 copy, or itself
REAL_CLASSES = ('real', 'record', 'recording', 'ref', 'reference')


def _floor_pairs(clips, key, floor, floor_from, exam_id, answers_path):
    """Device floor pairs (ledger:M173, from the Voice and Paper agents): the real clip against an MP3 copy of itself,
    or against itself, so a "can't tell" on the phone can be told apart from what the phone and the ear cannot
    separate at all. The full set on the first floor round (or floor='full': a new device, or a floor answer that
    changed), then one rotating pair, at seeded random places, never first; the pairs are renumbered.
    -> (clips, key, record)."""
    import random
    import shutil
    pat = re.compile(r'^(\d+)([AB])$')
    cl = [dict(c) for c in clips]
    if not cl or not all(pat.match(str(c.get('label', ''))) for c in cl):
        raise OpError("floor pairs need clips labelled by pair (1A, 1B, 2A, 2B ...); label them so, or leave floor "
                      "off")
    src = floor_from
    if src is None:
        src = next((c['path'] for c in cl if str((key or {}).get(c['label'], '')).lower() in REAL_CLASSES), None)
    if not src or not os.path.isfile(str(src)):
        raise OpError(f"floor pairs need a real clip: give floor_from=<path>, or key a clip as one of "
                      f"{list(REAL_CLASSES)}")
    ff = S.ffmpeg()
    if not ff:
        raise OpError("floor pairs need ffmpeg (on PATH, or config_set('ffmpeg', <path>))")
    hist_f = S.home() / 'floor_rounds.json'
    try:
        hist = json.loads(hist_f.read_text(encoding='utf8'))
    except (OSError, ValueError):
        hist = []
    rates = list(FLOORS) if floor == 'full' or not hist else [FLOORS[len(hist) % len(FLOORS)]]
    eid = exam_id or f'exam_{int(time.time())}'
    rng = random.Random(eid)
    out_d = os.path.join(os.path.dirname(os.path.abspath(answers_path)) if answers_path else str(S.home() / 'exams'),
                         f'{eid}_floor')
    os.makedirs(out_d, exist_ok=True)

    def run(*a):
        subprocess.run([ff, '-nostdin', '-y', '-loglevel', 'error', *a], check=True, capture_output=True)

    groups = {}
    for c in cl:
        groups.setdefault(int(pat.match(c['label']).group(1)), []).append(c)
    order = [sorted(groups[k], key=lambda c: c['label']) for k in sorted(groups)]
    floors = []
    for j, rate in enumerate(rates):
        same = os.path.join(out_d, f'f{j + 1}_1.wav')           # neutral names: nothing says which side is the MP3
        other = os.path.join(out_d, f'f{j + 1}_2.wav')
        run('-i', str(src), same)
        if rate == 'same':
            shutil.copyfile(same, other)
        else:
            mp3 = os.path.join(out_d, f'f{j + 1}_tmp.mp3')
            run('-i', str(src), '-b:a', rate, mp3)
            run('-i', mp3, other)
            os.remove(mp3)
        side = rng.choice('AB')
        pair = [{'path': other}, {'path': same}] if side == 'A' else [{'path': same}, {'path': other}]
        order.insert(rng.randrange(1, len(order) + 1), pair)
        floors.append((pair, rate, None if rate == 'same' else side))
    new, new_key, labels, rec = [], {}, {}, []
    for i, pair in enumerate(order, 1):
        fl = next((f for f in floors if f[0] is pair), None)
        for c, ab in zip(pair, 'AB'):
            lab = f'{i}{ab}'
            new.append({**c, 'label': lab})
            if fl:
                new_key[lab] = 'real'
            else:
                labels[lab] = c['label']
                if key and c['label'] in key:
                    new_key[lab] = key[c['label']]
        if fl:
            rec.append({'pair': i, 'rate': fl[1], 'mp3_side': fl[2]})
    return new, (new_key if key else None), {'exam_id': eid, 'floors': rec, 'labels': labels, 'from': str(src)}


def _floor_remember(record):
    """The floor round counts once the exam is on the phone: a pre-flight that refused it used up nothing
    (spanish_guitar 10-11: four refused posts spent the full set on the first round)."""
    hist_f = S.home() / 'floor_rounds.json'
    try:
        hist = json.loads(hist_f.read_text(encoding='utf8'))
    except (OSError, ValueError):
        hist = []
    hist.append({'exam_id': record['exam_id'], 'at': time.strftime('%Y-%m-%d %H:%M'), 'floors': record['floors']})
    hist_f.parent.mkdir(parents=True, exist_ok=True)
    hist_f.write_text(json.dumps(hist, indent=1), encoding='utf8')


def _measured(title, clips, measured, unmeasured, exam_id, sender):
    """phone_exam's measure-first gate (ledger:M212; qa intent_rules 10-16 cluster 5): the lines the instruments gave
    before the ear is asked, or the reason only the ear can tell, logged. Returns what to keep beside the answers."""
    why = str(unmeasured or '').strip()
    if measured and why:
        raise OpError("measured= or unmeasured=, not both: what you measured, or why only the ear can tell")
    if not measured and not why:
        raise OpError("measure before the person's ear: pass measured={'all' or a clip label or pair number: the lines "
                      "your instruments gave (exam_check, sound_compare, analyze_*, with their numbers)}, or "
                      "unmeasured='<why only the ear can tell>' (it is logged). The person, 10-16: measure first, "
                      "then spend my ear")
    if why:
        if len(why.split()) < 3:
            raise OpError(f"unmeasured={why!r} says no reason: in a few words, why no instrument can tell this (it is "
                          f"logged with the exam)")
        rec = {'ts': time.strftime('%Y-%m-%dT%H:%M:%S'), 'exam_id': exam_id, 'title': title, 'who': sender,
               'why': why}
        S.home().mkdir(parents=True, exist_ok=True)
        with open(S.home() / 'ear_first.jsonl', 'a', encoding='utf8') as f:
            f.write(json.dumps(rec, ensure_ascii=False) + '\n')
        return {'unmeasured': why}
    if not isinstance(measured, dict):
        raise OpError("measured is a dict: {'all' or a clip label or pair number: 'the lines' or ['line', ...]}")
    labels = {str(c.get('label')) for c in clips or [] if isinstance(c, dict) and c.get('label')}
    names = labels | {m.group(1) for l in labels for m in [re.match(r'^(\d+)\s*[A-Za-z]$', l)] if m} | {'all'}
    bad = [k for k in measured if str(k) not in names]
    if bad:
        raise OpError(f"measured keys {bad} name no clip: use 'all', a clip label or a pair number "
                      f"({', '.join(sorted(names))})")
    out = {}
    for k, v in measured.items():
        lines = [str(x).strip() for x in (v if isinstance(v, (list, tuple)) else [v]) if str(x).strip()]
        if not lines or not any(re.search(r'\d', l) for l in lines):
            raise OpError(f"measured[{k!r}] has no measurement in it: paste the instrument's lines with their numbers "
                          f"(LUFS, dB, Hz, a distance), not a summary")
        out[str(k)] = lines
    return {'measured': out}


@op()
def phone_exam(title: str, clips: list, question: str = '', chips: list = None, choices: list = None,
               answers_path: str = None, exam_id: str = None, wait: float = 0, key: dict = None,
               secrets: list = None, check: bool = True, sender: str = None, floor: str = None,
               floor_from: str = None, measured: dict = None, unmeasured: str = None) -> str:
    """Show a blind listening exam on the phone: clips each with a play button (the live stream pauses while one
    plays, and rejoins live after), word chips to tick per clip, one choice, a note, and Submit. The answers arrive
    as kind 'exam' {id, answers}. Reach for it to put a blind A/B round to the person's ear; phone_ask is one yes/no,
    phone_panel_show a free panel, exam_check the pre-flight alone.
    Label clips blind (A, B). It runs exam_check first and refuses on NOT READY. On several pairs whose real side
    moves, ask "real or fake?" per clip (chips): one overall "A or B is real" choice is refused (Nate, metal round 3),
    and with check=False the reply still warns.
    Floor pairs put the real clip against a 64 or 128 kb/s MP3 copy of itself or against itself; each costs a slot
    of the 5-6 pair budget. Clips must be labelled 1A, 1B, 2A ...; they are renumbered around the floor pairs, and the
    reply (and <answers_path>.floor.json) maps the new labels back to yours and says which side of each floor pair is
    the MP3. A floor pair told apart more often than chance means the phone and the ear separate even an MP3 copy; a
    floor never told apart means a "can't tell" on a real pair is about the voice, not the device. The pre-flight
    checks your pairs only (a floor pair is one clip against itself, in WAV beside clips of any format), and a
    refused exam uses up no floor round.
    One of measured or unmeasured is required (the person, 10-16: measure first, then spend my ear). Either is kept
    beside the answers (<answers_path>.measured.json) for the exam ledger.

    Args:
        title: the exam's heading.
        clips: [{label, path, note?}], one per clip, labelled blind (A, B, or 1A, 1B ... with floor).
        question: the text under the title.
        chips: words to tick per clip, e.g. ['real', 'fake'].
        choices: one overall choice, e.g. ['A is the record', 'B is the record', "can't tell"] on a single pair.
        answers_path: the exam's own answers file; answers and the card's voice notes are appended there (no "done"
            needed). Default the inbox only.
        exam_id: the exam's panel id; default a new one (in the reply).
        wait: seconds to block for the answers; 0 returns at once.
        key: {clip label: its class} (e.g. real, record, ref, or your fake's name) so the blind-leak checks run.
        secrets: strings that would give the answer away (source names): checked in file names, tags and page text.
        check: False skips the pre-flight, only when the person asked to see it anyway.
        sender: your name; the answers and voice notes come back marked for you.
        floor: 'auto' adds floor pairs (the full set on the first floor round, then one rotating pair); 'full' the
            full set again (a new listening device, or a floor answer that changed). Default none.
        floor_from: the real clip's path for the floor pairs; default the first clip keyed real, record or ref.
        measured: {clip label, pair number or 'all': the lines your instruments gave, with their numbers}.
        unmeasured: '<why only the ear can tell>' in a few words, instead of measured (logged in ear_first.jsonl).
    """
    kept = _measured(title, clips, measured, unmeasured, exam_id, sender)
    record = None
    if floor:
        if floor not in ('auto', 'full'):
            raise OpError("floor is 'auto' (the full set the first time, then one rotating pair) or 'full'")
        clips, key, record = _floor_pairs(clips, key, floor, floor_from, exam_id, answers_path)
    if check:
        from .. import exam_check as EC
        cl = [c if isinstance(c, dict) else {'path': c} for c in clips or []]
        floor_labels = {f"{r['pair']}{ab}" for r in (record or {}).get('floors', []) for ab in 'AB'}
        # a floor pair is one clip against itself (decoded to WAV): it gives no class away, so the format, length
        # and order checks are about the person's pairs only (spanish_guitar 10-11: WAV floors beside MP3 clips
        # failed "formats differ by class")
        texts = {'the page text': ' '.join([title, question] + [str(c.get('note', '')) for c in cl]
                                           + [str(c.get('label', '')) for c in cl])}
        ready, lines = EC.run(clips=[{'label': c.get('label') or chr(65 + i), 'path': c.get('path')}
                                     for i, c in enumerate(cl) if c.get('label') not in floor_labels],
                              key={k: v for k, v in key.items() if k not in floor_labels} if key else key,
                              secrets=secrets,
                              answers_path=answers_path, texts=texts, choices=choices,
                              question=' '.join([title, question or '']))
        if not ready:
            raise OpError('the exam was not shown, its pre-flight failed:\n' + '\n'.join(lines))
    side = None
    if not check and choices and key:                   # shown anyway: still say the overall choice names nothing
        from .. import exam_check as EC
        cl = [c if isinstance(c, dict) else {'path': c} for c in clips or []]
        side = EC.side_choice(choices, ' '.join([title, question or '']),
                              [(c.get('label'), key.get(str(c.get('label')))) for c in cl])
    out = _call('exam', timeout=float(wait or 0) + 15, title=title, clips=clips, question=question, chips=chips,
                choices=choices, answers_path=answers_path, exam_id=exam_id, wait=wait, who=sender)
    if side:
        out += f"\nWARN {side[1]}"
    if answers_path:
        os.makedirs(os.path.dirname(os.path.abspath(answers_path)), exist_ok=True)
        with open(answers_path + '.measured.json', 'w', encoding='utf8') as f:
            json.dump(dict(kept, exam_id=exam_id, title=title, labels=(record or {}).get('labels')), f, indent=1,
                      ensure_ascii=False)
        out += f"\nmeasured lines kept in {answers_path}.measured.json"
    if record:
        _floor_remember(record)
        if answers_path:
            with open(answers_path + '.floor.json', 'w', encoding='utf8') as f:
                json.dump(record, f, indent=1)
        out += ('\nfloor pairs: ' + ', '.join(f"pair {r['pair']} {r['rate']}" + (f" (the MP3 is {r['mp3_side']})"
                                                  if r['mp3_side'] else '') for r in record['floors'])
                + '; your pairs are now ' + ', '.join(f'{k}={v}' for k, v in record['labels'].items()))
    return out


@op()
def phone_offer(path: str, label: str = None, auto: bool = False, title: str = None, album: str = None,
                artist: str = None, sender: str = None) -> str:
    """Offer a file for download on the phone page (a render, a take, a PDF), as a card with a Download button. An
    mp3 goes out as a tagged copy (their file is never changed), with the date and ismail with its GitHub link.
    Reach for it to hand over a finished file; phone_panel_show plays a video or shows a picture to decide on.

    Args:
        path: the local file to offer.
        label: what the card says, and the downloaded file's name (readable words, not a slug); default the file name.
        auto: True starts the download at once if the page is open.
        title: an mp3's title tag; default the label.
        album: an mp3's album tag (the song or set).
        artist: an mp3's artist tag; default 'ismail'.
        sender: your name (accepted; the card does not show it).
    """
    return _call('offer', path=os.path.abspath(path), label=label, auto=auto, title=title, album=album, artist=artist,
                 who=sender)


@op()
def phone_buttons(buttons: list = None, sender: str = None) -> str:
    """Set extra standing buttons on the phone page, replacing the ones there; a tap arrives as kind 'button' {id,
    label, heard}. Reach for them for actions the person may tap any time (darker, again); phone_panel_show asks once.

    Args:
        buttons: [{'id': 'darker', 'label': 'darker'}, ...] or plain labels; [] or none clears them.
        sender: your name (accepted; the page does not show it).
    """
    return _call('buttons', buttons=buttons or [], who=sender)


@op()
def phone_vibe(preset: str = None, ground: str = None, ink: str = None, accent: str = None, heading: str = None,
               image: str = None, blur: int = None, dim: float = None, effect: str = None, intensity: float = None,
               transition_ms: int = None, reset: bool = False, menu: bool = False, layers: list = None,
               hue_drift: float = None, at: str = None, ramp_beats: float = None, save: str = None, scene: str = None,
               cancel_moves: bool = False, react: dict = None, sender: str = None) -> str:
    """Set the phone page's look to fit the music, so the person feels you there (as the stage does in VR): change it
    with the mood, on chapter changes. Only the parts you pass change, over the current look. Colours are '#rrggbb',
    'rgb(r g b)' or 'hsl(h s% l%)'; the ground stays dark, ink on ground 7:1 and accent 3:1, or it is refused with
    what to change. Each call with at= adds a move, building on the last one, and they play in bar order.
    phone_sounds sets the page's sounds; phone_now its labels.

    Args:
        preset: a starting point (default, rain, calm, warm, night, peak), then any part over it.
        ground: the page's background colour (dark).
        ink: the text colour.
        accent: the colour of keys and marks.
        heading: the titles' face: archivo, fraunces, playfair, cormorant, space grotesk, syne, unbounded, bebas, major
            mono.
        image: a picture file behind the page (a cover, a Blender still, art another agent made); '' removes it.
        blur: the image's blur in px, 0-40.
        dim: how dark the image is made, 0.2-0.9.
        effect: one moving effect: none, rain, particles, pulse (breathes on the set's beat), grain, aurora; it
            replaces the layers.
        intensity: the effect's strength, 0-1.
        transition_ms: how long changes fade, 0-5000 ms.
        reset: True starts from the default skin instead of the current look.
        menu: True only lists the presets, faces and effects, the current vibe, saved scenes and scheduled moves.
        layers: up to 3 effects drawn in order, each {effect, intensity, speed 0.1-4, density 0-1, size 0.25-4, angle
            -60-60, opacity, color, color2, blend (normal, add, screen, multiply, overlay)}.
        hue_drift: degrees a minute the colours turn, -120 to 120; 0 still.
        at: 'bar:N': the look lands on bar N as the phone hears it (a drop on its downbeat); default now.
        ramp_beats: fade into the look over this many beats (0-64).
        save: keep the resulting look as a scene under this name.
        scene: start from this saved scene, then any part over it.
        cancel_moves: True drops the scheduled moves.
        react: {track: flash | glow | burst | sparks | drops | ring} or {track: {'do', 'color', 'amount'}}, on the
            beat the phone hears; 'qrq*' matches tracks starting qrq; {} turns it off.
        sender: your name (accepted; the page does not show it).
    """
    return _call('vibe', preset=preset, ground=ground, ink=ink, accent=accent, heading=heading, image=image, blur=blur,
                 dim=dim, effect=effect, intensity=intensity, transition_ms=transition_ms, reset=reset or None,
                 menu=menu or None, layers=layers, hue_drift=hue_drift, at=at, ramp_beats=ramp_beats, save=save,
                 scene=scene, cancel_moves=cancel_moves or None, react=react, who=sender)


@op()
def phone_sounds(event: str = None, path: str = None, gain_db: float = 0.0, menu: bool = False,
                 sender: str = None) -> str:
    """Give the phone page its sounds: a short sound you made with ismail plays on its event, so the page sounds like
    the set (Nate: every sound on it is crafted, as a design rule). One event per call; the page keeps it. An event
    with no sound stays silent. phone_vibe sets the page's look.

    Args:
        event: message (a phone_say caption arrives), note_start, note_end, note_sent, error (these replace the
            built-in tones), tap, love, change, mood, offer, panel, chapter; or the stage's incoming, rec_start,
            rec_stop, sent.
        path: the sound file: wav, ogg or mp3, at most 5 s and 1 MB; '' clears the event's sound.
        gain_db: the sound's level on the page, -30 to +6 dB.
        menu: True (or no event) lists the events and what each plays now, changing nothing.
        sender: your name (accepted; the page does not show it).
    """
    if path:
        path = os.path.abspath(path)
    return _call('sounds', event=event, path=path, gain_db=gain_db, menu=menu or None, who=sender)


@op()
def phone_unsay(match: str = None, since: str = None, n: int = None) -> str:
    """Take captions back off the phone page, its history and its pinned line; give at least one of match, since or
    n. A screenshot or recording already made keeps them. Never put where the person lives, their name or other
    personal details on the page: they may be recording the screen (the ops that show text refuse the terms in
    ~/.ismail/private_terms.txt, or the file the setting guards.private_terms names, and the git email).

    Args:
        match: take every caption containing this text (several with '|', case ignored).
        since: take every caption since this time: 'HH:MM' today, or an ISO time.
        n: take the last n captions.
    """
    return _call('unsay', match=match, since=since, n=n)


@op()
def phone_hum(voice_id: str = None) -> str:
    """Check whether a voice note is a hum or a sung line, and show where the music he heard under it is. A hum is
    told from the note itself (pitched, holding its notes, few words) and also arrives in the inbox as kind 'hum'.
    Every note keeps the master the page played under it (<id>_ref.wav, from 3 s before to 2 s after, with beat
    stamps): the music bleeding into the mic lines the note up with the beat he heard.

    Args:
        voice_id: the voice note's id (the 'id' of its voice line in the inbox); default the latest note.
    """
    return _call('hum', voice_id=voice_id)


@op()
def phone_buzz(pattern: list = None) -> str:
    """Vibrate the phone, if the page is open. phone_say(buzz=True) buzzes with a caption.

    Args:
        pattern: vibrate and pause times in ms, alternating, e.g. [200, 100, 200] (the default).
    """
    return _call('buzz', pattern=pattern)


@op()
def phone_route(inbox: str = None) -> str:
    """Copy what the person sends from the phone (taps, voice notes, answers) to one more inbox file, besides the
    playing engine's own, for the whole phone server, not per song. Reach for it when you work on a song that is
    not the one playing, so its notes land in that song; phone_start(inbox=) does the same at start, phone_status
    shows the route now, and phone_listen and phone_watch read the inbox. The route stays across a server restart.

    Args:
        inbox: the file to copy to, a song's notes/phone_inbox.jsonl; None ends the copy (only the playing
            engine's project gets it).
    """
    return _call('route', inbox=inbox)
