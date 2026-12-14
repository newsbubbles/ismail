"""stage_* ops: run the VR stage for a song's scenes and drive it (registered into api.OPS on import).

The stage is a three.js WebXR page (desktop or a headset) plus a small server (ismail/stage/server.py) that serves a
song's scenes and carries the live link: the page posts its state and events, agents queue commands and read the
answers. stage_start runs the server; the per-command ops (ops_page.py) drive the page; stage_events reads what the
person did and said. Scenes stay in the song (<song>/video/vr/scenes/<name>/: scene.glb, manifest.json, edits.json,
world.json, takes, voice notes, snapshots); the engine never writes song files except through these ops.
"""
import json
import os
import subprocess
import sys
import time
from pathlib import Path

from ..api import OpError, op
from .. import machine
from . import link
from . import world as worldmod


def _scenes_dir(scenes):
    d = Path(scenes).resolve()
    if not d.is_dir():
        raise OpError(f'no folder {d}; pass the song\'s scenes folder, e.g. "<song>/video/vr/scenes"')
    return d


@op(mutates=True)
def stage_start(scenes: str, port: int = 8862, host: str = None, footage: str = None, esbuild: str = None) -> str:
    """Start the stage server for a song's scenes folder (each subfolder with a scene.glb is a scene) as a background
    process, wait up to 10 s until it answers, and reply with its address, pid, scenes, default scene and log path
    (open <address>?scene=<name> on the desktop or in the headset). A server already serving that folder is reused
    and nothing restarts. Reach for it to bring a stage up; stage_restart restarts a running one with its own
    settings, stage_status lists what runs. Session files (logs, the speech cache, the bundle, update notes) go to
    <scenes>/_stage/.

    Args:
        port: the port to serve on (default 8862); refused when another stage server holds it.
        host: the address to bind; default 127.0.0.1 (put `tailscale serve` in front for the headset).
        footage: the folder for headset recordings uploaded from upload.html; default <scenes>/_stage/footage.
        esbuild: a path to the esbuild package, so the page boots as one bundle; default none (separate modules).
    """
    d = _scenes_dir(scenes)
    for r in link.servers():
        if Path(r['scenes']) == d:
            return f'already serving {d} on {r["url"]} (pid {r["pid"]}); scenes: {", ".join(_scene_names(d))}'
        if int(r['port']) == int(port):
            raise OpError(f'port {port} is taken by the stage server for {r["scenes"]}; stage_stop(port={port}) or pick '
                          f'another port')
    state = d / '_stage'
    state.mkdir(exist_ok=True)
    args = [sys.executable, '-m', 'ismail.stage.server', '--scenes', str(d), '--port', str(port)]
    if host:
        args += ['--host', host]
    if footage:
        args += ['--footage', footage]
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[2]) + os.pathsep + os.environ.get('PYTHONPATH', '')}
    if esbuild:
        env['ESBUILD'] = esbuild
    log = open(state / 'server.log', 'a', encoding='utf-8')
    flags = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS) if os.name == 'nt' else 0
    p = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, env=env, creationflags=flags,
                         start_new_session=os.name != 'nt')
    for _ in range(50):
        time.sleep(0.2)
        if p.poll() is not None:
            tail = (state / 'server.log').read_text(encoding='utf-8', errors='replace')[-600:]
            raise OpError(f'the stage server did not start: {tail.strip()}')
        rec = next((r for r in link.servers() if int(r['port']) == int(port)), None)
        if rec:
            try:
                info = link.http(rec, 'stage', timeout=3)
                return (f'stage on {rec["url"]} (pid {rec["pid"]}) for {d}; scenes: {", ".join(info["scenes"]) or "none"}; '
                        f'default {info["default"] or "none"}. Open {rec["url"]}?scene=<name>; log {state / "server.log"}')
            except OpError:
                pass
    raise OpError(f'the stage server started (pid {p.pid}) but did not answer within 10 s; see {state / "server.log"}')


def _scene_names(d):
    return sorted(p.name for p in Path(d).iterdir() if (p / 'scene.glb').is_file())


@op(mutates=True)
def stage_stop(port: int = None, scenes: str = None) -> str:
    """Stop a stage server process and remove its registry record; replies one 'stopped the stage on port ...' line
    per server, or that none matched. A page left open keeps its scene on screen but loses the live link until a
    server starts again. It does not check whether the person is in VR: to come back on the same settings use
    stage_restart, which waits for them to leave VR.

    Args:
        port: the server's port; default the only server running (refused when several run).
        scenes: stop the server serving this scenes folder instead of picking by port.
    """
    srv = link.servers()
    if scenes:
        d = Path(scenes).resolve()
        srv = [r for r in srv if Path(r['scenes']) == d]
    elif port:
        srv = [r for r in srv if int(r['port']) == int(port)]
    elif len(srv) > 1:
        raise OpError('several stage servers run: pass port= (' + ', '.join(f'{r["port"]}: {r["scenes"]}' for r in srv) + ')')
    if not srv:
        return 'no matching stage server is running'
    from ..live.ops import _kill_tree, _pid_alive
    out = []
    for r in srv:
        _kill_tree(r['pid'])
        for _ in range(25):
            if not _pid_alive(r['pid']):
                break
            time.sleep(0.2)
        try:
            (link.registry_dir() / f'{r["port"]}.json').unlink()
        except OSError:
            pass
        out.append(f'stopped the stage on port {r["port"]} ({r["scenes"]})')
    return '; '.join(out)


def _pages_in_vr(rec):
    """The scenes on this server whose page is in VR now (a fresh page whose state says xr, or presence's headset)."""
    out = []
    try:
        for p in link.http(rec, 'live', timeout=5):
            if p.get('age_s', 1e9) <= link.PAGE_FRESH_S and (link.page_state(rec, p['scene']).get('state') or {}).get('xr'):
                out.append(p['scene'])
        pr = link.http(rec, 'live/presence', timeout=5)
        if pr.get('in_vr') and pr.get('scene') and pr['scene'] not in out:
            out.append(pr['scene'])
    except (OpError, KeyError, TypeError):
        pass                                               # a server that does not answer has no page to protect
    return out


@op(mutates=True)
def stage_restart(port: int = None, scenes: str = None, now: bool = False, who: str = None) -> str:
    """Stop the stage server and start it again the way it was started (the same scenes folder, port, host, footage
    folder and esbuild), then wait until it answers. Use it after changing the server's code; never kill the
    process by hand (Stop-Process, taskkill, kill), which loses the registry and the listeners. Picks the server by
    port or scenes, or the only one. Refused while a page on that server is in VR, unless now=True: the person hears
    "<who> wants to restart the room server; it waits until you leave VR" in the headset, and you wait for vr_exit
    (stage_listen or stage_events) and call again, or ask them (stage_ask) and pass now=True on a yes. Every listener
    reconnects by itself (stage_listen again; the ear does it). Refused for an https (--tls) server. Replies the
    stop and start lines and the server's health. stage_stop only stops; stage_start starts a new one.

    Args:
        port: the server's port; default the only server running (refused when several run).
        scenes: restart the server serving this scenes folder instead of picking by port.
        now: True restarts even while the person is in VR (only after they said yes); default False refuses.
        who: your name as the headset shows it, in the line they hear when it is refused (default "An agent").
    """
    srv = link.servers()
    if scenes:
        d = Path(scenes).resolve()
        srv = [r for r in srv if Path(r['scenes']) == d]
    elif port:
        srv = [r for r in srv if int(r['port']) == int(port)]
    if not srv:
        raise OpError('no matching stage server is running; stage_start(scenes="<song>/video/vr/scenes") starts one')
    if len(srv) > 1:
        raise OpError('several stage servers run: pass port= (' + ', '.join(f'{r["port"]}: {r["scenes"]}' for r in srv) + ')')
    rec = srv[0]
    start = rec.get('start')
    if (start or {}).get('tls') or rec.get('scheme') == 'https':
        raise OpError(f'the stage on port {rec["port"]} runs https (--tls), which stage_start cannot start; restart it '
                      'by hand the way it was started')
    in_vr = _pages_in_vr(rec)
    if in_vr and not now:
        line = f'{who or "An agent"} wants to restart the room server; it waits until you leave VR.'
        try:
            link.page_cmd(in_vr[0], 'say', {'text': line, 'seconds': 8, 'from': who}, timeout=15)
            told = 'they were told in the headset'
        except Exception:                                  # noqa: BLE001  (the page did not answer: the refusal stands)
            told = 'the headset did not take the line'
        raise OpError(f'the person is in VR in {", ".join(in_vr)}; not restarted ({told}). Wait for vr_exit '
                      f'(stage_listen or stage_events) and call stage_restart again, or ask them with '
                      f'stage_ask(scene="{in_vr[0]}", text="Restart the room server now?") and on a yes call '
                      f'stage_restart(port={rec["port"]}, now=True)')
    if start is None:                                      # recorded by a server from before start args were kept
        start = {'host': rec['host'] if rec.get('host') not in (None, '127.0.0.1') else None}
        note = '; the old server did not record footage= or esbuild=, so they are the defaults now'
    else:
        note = ''
    stopped = stage_stop(port=int(rec['port']))
    started = stage_start(scenes=rec['scenes'], port=int(rec['port']), host=start.get('host'),
                          footage=start.get('footage'), esbuild=start.get('esbuild'))
    health = '; /health did not answer within 10 s (stage_status)'
    for _ in range(20):                                    # stage_start waited for /stage; wait for /health too
        try:
            h = link.http(next(r for r in link.servers() if int(r['port']) == int(rec['port'])), 'health', timeout=5)
            health = f'; health: {"well" if h.get("ok") else "UNWELL"}, pid {h.get("pid")}'
            break
        except (OpError, StopIteration):
            time.sleep(0.5)
    return (f'restarted the stage on port {rec["port"]} for {rec["scenes"]}'
            + (' (the person was in VR: now=True)' if in_vr else '') + f'{note}\n{stopped}\n{started}{health}')


@op()
def stage_status(scene: str = None) -> str:
    """Show the running stage servers, one line each: address, pid, scenes folder, scenes, default scene, the live
    pages (scene, mode, seconds since the page last posted its state) and the server's health (workers, requests,
    free disk). Reads only. Reach for it to see what runs and which pages are open; stage_presence says whether the
    person is in VR and who listens, stage_events reads what happened on a page.

    Args:
        scene: also show that page's state: VR or desktop, camera position and heading, selection, captions
            queued; default none.
    """
    srv = link.servers()
    if not srv:
        return 'no stage server is running (stage_start(scenes="<song>/video/vr/scenes"))'
    lines = []
    for r in srv:
        try:
            info = link.http(r, 'stage', timeout=5)
            live = link.http(r, 'live', timeout=5)
        except OpError as e:
            lines.append(f'port {r["port"]}: not answering ({e}); stage_stop(port={r["port"]}) and stage_start again')
            continue
        try:
            h = link.http(r, 'health', timeout=5)
            health = (f'{"well" if h["ok"] else "UNWELL"}: {h["busy"]}/{h["workers"]} workers busy, {h["long_polls"]} '
                      f'long-polls, {h["threads"]} threads, {h["served"]} requests in {h["uptime_s"]} s, '
                      f'{h["state_free_mb"]} MB free' + (f', a write failed {h["disk_warned_s_ago"]} s ago'
                                                       if h.get('disk_warned_s_ago') is not None else ''))
        except OpError:
            health = 'no /health (an older server)'
        pages = ', '.join(f'{p["scene"]} ({p.get("mode") or "?"}, {p["age_s"]} s ago)' for p in live) or 'no page open'
        lines.append(f'{r["url"]} pid {r["pid"]}: {r["scenes"]}; scenes {", ".join(info["scenes"])}; default '
                     f'{info["default"] or "none"}; pages: {pages}; {health}')
    if scene:
        rec = link.server_for(scene)
        st = link.page_state(rec, scene)
        s = st.get('state')
        if not s:
            lines.append(f'{scene}: no page has posted its state')
        else:
            cam = s.get('camera') or {}
            lines.append(f'{scene}: {"in VR" if s.get("xr") else "desktop"}, state {st["age_s"]} s old; camera '
                         f'{[round(v, 2) for v in cam.get("position", [])]} heading {cam.get("heading_deg")}; selection '
                         f'{s.get("selection") or "none"}; captions queued {s.get("captions_queued", 0)}')
    return '\n'.join(lines)


def _event_line(e):
    skip = {'id', 'ts', 'type', 'page'}
    rest = {k: v for k, v in e.items() if k not in skip}
    txt = json.dumps(rest, separators=(',', ':'), default=str)
    return f'{e.get("id")} {str(e.get("ts", ""))[11:19]} {e.get("type")} {txt[:300]}'


@op()
def stage_events(scene: str, since: int = 0, types: list = None, limit: int = 100, wait: float = 0,
                 who: str = None) -> str:
    """List what happened on one scene's page (gestures, edits, voice notes, cmd_done answers, errors), oldest first,
    one line each: id, time, type, details. Reads only. The first line gives the newest id to pass as since= next
    time. Voice notes arrive as voice_in (audio landed) then voice_message (its text); commands answer with cmd_done.
    Following a scene with since= counts as listening to the person there. Reach for it to follow one scene;
    stage_listen follows the person across every scene, stage_performance reads a whole Follow.

    Args:
        since: an event id: only newer events (long-polls with wait=); 0 (default) the most recent `limit`, no wait.
        types: only these event types, e.g. ["voice_message", "gesture"]; default every type.
        limit: at most this many events, the newest kept (default 100).
        wait: with since=, seconds to wait for a newer event (long poll, up to 60); default 0 answers at once.
        who: with since=, your name as the headset shows it (e.g. "crossroads film"); without it "an unnamed agent".
    """
    rec = link.server_for(scene)
    path = (f'live/events?{link.q(scene=scene, since=since, wait=min(float(wait or 0), 60), limit=1000, who=who)}' if since
            else f'live/events?{link.q(scene=scene, limit=1000)}')
    got = link.http(rec, path, timeout=(wait or 0) + 15)
    evs = got['events']
    if types:
        evs = [e for e in evs if e.get('type') in set(types)]
    evs = evs[-int(limit):]
    return '\n'.join([f'last {got["last"]}; {len(evs)} events'] + [_event_line(e) for e in evs])


@op()
def stage_listen(who: str, since: int = None, wait: float = 25, port: int = None) -> str:
    """Listen to the person in the headset across every scene: their voice notes (voice_in, then voice_message with
    the text), whether a note was heard (voice_heard), entering and leaving VR (headset, vr_exit), scene switches, and
    what goes wrong in the room (behaviour_error, page_error) or an object says (object_message), oldest first. Replies
    a first line with the `last` id to pass as since= next, then one line per event: [scene] id, time, type, details.
    It long-polls (waits up to wait seconds) and changes no scene. While you call this at least every 40 s you count
    as listening, and a note you were handed is announced as "handed to <who>" if you do not answer it within 6 s (a
    note nobody was handed gets "nobody is listening" said out loud). Answer a note with stage_say or
    stage_voice_ack on its scene. The headset shows "heard by <who>" the moment you are handed a note; if no agent
    answers it (say, ask or panel) within 2 minutes and you set no busy line (stage_busy), it says out loud that you
    may be stuck (event session_stuck). Reach for it to hear the person wherever they are; stage_events reads one
    scene's page events. To keep listening while you work, run `python -m ismail.stage.ear --who "<who>"` in the
    background and read its lines as they come.

    Args:
        who: your name as the headset shows it ("Claude is listening": e.g. "crossroads film").
        since: the `last` from the previous call; default none starts now (only what comes next).
        wait: seconds to wait for something new before replying (default 25, up to 60).
        port: the stage server's port; default the only (or newest) one.
    """
    rec = link.server_for(port=port)
    if since is None:
        since = link.http(rec, f'live/inbox?{link.q(who=who)}')['last']
    got = link.http(rec, f'live/inbox?{link.q(who=who, since=since, wait=min(float(wait or 0), 60))}',
                    timeout=(wait or 0) + 15)
    lines = [f'last {got["last"]}; {len(got["events"])} events (pass since={got["last"]} next)']
    for e in got['events']:
        lines.append(f'[{e.get("scene")}] ' + _event_line({k: v for k, v in e.items() if k not in ('seq', 'scene')}))
    return '\n'.join(lines)


@op(mutates=True)
def stage_pair(name: str = None, kind: str = 'headset', person: str = None, port: int = None) -> str:
    """Pair a device with the stage (the security floor part B1): a six-digit code, good once for two minutes, that the
    device's page enters to get its key (kind: headset | phone | desktop; name: what to call it, e.g. "Quest 3";
    person: whose device it is, default ~/.ismail/stage.json "person"). Only this PC or an agent can start a pairing,
    never someone on the tailnet. Say the code to the person; the page sends it to /pair/claim. stage_devices lists
    paired devices, stage_unpair revokes one."""
    rec = link.server_for(port=port)
    r = link.http(rec, 'pair/start', {'name': name or kind, 'kind': kind, 'person': person})
    return f"code {r['code']} for {r['name']} ({r['kind']}), good for {r['expires_s']} s, once"


@op()
def stage_devices(port: int = None) -> str:
    """The devices paired with the stage (name, kind, whose, when) and the auth mode: report (everyone accepted,
    unpaired requests stamped and counted in /health) or enforce (unpaired requests refused); ~/.ismail/stage.json
    "auth" sets it, and enforce comes only after the headset and the phone are paired."""
    rec = link.server_for(port=port)
    r = link.http(rec, 'pair/devices')
    devs = r.get('devices') or []
    head = f"auth {r['mode']}, person {r['person']}: " + (f'{len(devs)} paired' if devs else 'nothing paired')
    return '\n'.join([head] + [f"  {d['device']} ({d['kind']}) for {d['person']}, paired {d['paired']}" for d in devs])


@op(mutates=True)
def stage_unpair(device: str, port: int = None) -> str:
    """Revoke a paired device by its name (stage_devices): its key is refused from its next request, and any open
    long-poll with it closes at once."""
    rec = link.server_for(port=port)
    try:
        r = link.http(rec, 'pair/unpair', {'device': device})
    except OpError as e:
        raise OpError(f'{e}; stage_devices lists the paired devices')
    return f"unpaired {r['device']} ({r['unpaired']} key)"


@op()
def stage_busy(who: str, text: str = '', minutes: float = None, port: int = None) -> str:
    """Say what you are busy with, in one line, so the person in the headset knows why an answer is slow
    ("rendering Dell's drums, in line behind 2 jobs, about 5 min"), for the whole server. The headset shows it beside
    the "heard by" receipts, and while it runs a note you have not answered is not called stuck. Calling again
    replaces your line. Set it before anything that can wait on something you do not control (a queue, the GPU, the
    network). Replies 'busy: <who>: <text> (for N min)' or 'cleared'. A line naming a private term is refused
    (ismail.guards). stage_say speaks to the person instead; stage_presence shows every busy line.

    Args:
        who: your name as the headset shows it (the stage_listen who).
        text: the one line, up to 120 characters; '' (default) clears your line when you are free.
        minutes: how long the line holds off the stuck warning (default 10, 0.5 to 60).
        port: the stage server's port; default the only (or newest) one.
    """
    from .. import guards
    guards.check_private(text, who, where='the stage')
    rec = link.server_for(port=port)
    got = link.http(rec, 'live/busy', {'who': who, 'text': text, 'minutes': minutes})
    b = got.get('busy')
    return f'busy: {who}: {b["text"]} (for {round(b["left_s"] / 60)} min)' if b else f'busy: {who}: cleared'


@op()
def stage_presence(port: int = None) -> str:
    """Show whether the person is in the headset, in which scene and since when; their last voice note and whether it
    was heard; who is listening (stage_listen, or following a scene with stage_events since=); unread notes; the
    newest note's receipt (heard by, answered, looks stuck); busy lines; the hooks set up
    (~/.ismail/stage_hooks.json; a song's _stage/hooks.json only when that file trusts its scenes folder: commands
    run on entered_vr, left_vr, voice_note, voice_unheard; {event_file} in a command is the path of a JSON file with
    the event: event, scene, text, file, event_id, url, scenes, who). Replies one line per item and changes nothing.
    Reach for it before speaking to the person or changing what they see; stage_status shows servers and pages.

    Args:
        port: the stage server's port; default the only (or newest) one.
    """
    rec = link.server_for(port=port)
    p = link.http(rec, 'live/presence')
    lv = p.get('last_voice') or {}
    lines = [f"{'IN VR' if p['in_vr'] else 'not in VR'}" + (f" in {p['scene']}" if p.get('scene') else '')
             + (f" for {p['since']} s" if p['in_vr'] and p.get('since') else '')
             + (f"; page seen {p['page_age_s']} s ago" if p.get('page_age_s') is not None else '; no page yet'),
             'listening: ' + (', '.join(p['listening']) or 'NOBODY'),
             f"unread notes: {p['unread']}" + (f" ({rec['scenes']}/_stage/unread.jsonl)" if p['unread'] else '')]
    if lv:
        lines.append(f"last note [{lv.get('scene')}] {lv.get('ts', '')[11:19]} {lv.get('heard') or ''}: {lv.get('text')}")
    rc = p.get('receipt')
    if rc:
        lines.append(f"newest note #{rc['note_id']} [{rc['scene']}]: heard by {', '.join(rc['by']) or 'nobody'}; "
                     + ('answered' if rc['answered'] else 'not answered yet')
                     + (f"; looks stuck: {', '.join(rc['stuck'])}" if rc['stuck'] else ''))
    for w, b in (p.get('busy') or {}).items():
        lines.append(f"busy: {w}: {b['text']} ({b['age_s']} s ago, {round(b['left_s'] / 60)} min left)")
    lines.append('hooks: ' + (', '.join(f'{k} x{n}' for k, n in p['hooks'].items()) or 'none'))
    return '\n'.join(lines)


@op(mutates=True)
def stage_cmd(scene: str, type: str, fields: dict = None, timeout: float = 30) -> str:
    """Send one raw command to the open page showing a scene, for a page command that has no op of its own (the escape
    hatch), and wait for the page's answer. Reach for it only when no stage_* op covers the command: a type that has
    a typed op (say, set, focus, load_set, actor_play, ...) is refused with that op's name, so use the op instead.
    The page commands with no op today are actor_rest {person?} (re-pose a resting person, or all), face_now {person}
    (the mouth shape now), face_reload {faces?} and load_sets {} (the load sets' state). Needs a page showing the
    scene (else it is refused with the address to open). Its effect is the command's own, on the open page only: none
    of these four writes a scene file. Replies '<type> (<ms> ms):
    <the page's result as JSON>', or 'done' when the page returns nothing; a page error comes back as an error. In
    a stage_batch it joins the batch's page commands.

    Args:
        type: the page command's type, e.g. "actor_rest" (a typed command is refused).
        fields: the command's fields as an object, e.g. {"person": "body_a"}; default none. None values are dropped.
        timeout: seconds to wait for the page's answer (default 30); past it the call fails, the command may still run.
    """
    from .ops_page import TYPED
    if type in TYPED:
        raise OpError(f'{type} has its own op: use {TYPED[type]} (its arguments are typed and documented)')
    return link.page_cmd(scene, type, fields or {}, timeout=timeout)


@op(mutates=True)
def stage_world(scene: str, scenes: str = None, world: dict = None, update: dict = None) -> str:
    """Read a scene's world.json (who plays whom, facings, partners, floor, keep-out boxes, spawn, credits, build),
    or change it. With neither update= nor world= it only reads and replies the file as JSON. update= changes only
    the keys it names and keeps the rest of the file. world= replaces the whole file: every key left out goes back
    to its default (load sets, props, faces, grab, gestures and the build are lost), so use update= to change a key.
    Not both. Either is checked first, and the old file is kept in the scene's history/. A change replies the new
    file as JSON, then the page's answer. An open page takes it at once (page command world_reload: facings,
    partners, floor, grab and actors apply now; unloaded sets, props, faces and keep-out boxes are redone; the reply
    lists what changed and what was redone); with no page open it applies at the next load. Never edit world.json
    by hand. Reach for it for any world.json key; the narrower ops own theirs (stage_set_define, stage_prop_pin,
    stage_grab_mode, stage_gesture_set, stage_face).

    Args:
        scenes: the scenes folder, to work with no server running; default the running server's folder.
        world: the whole new world.json as an object; replaces the file (see above).
        update: the keys to change, e.g. {"floor": 0.1}; a key's value is replaced whole (give the whole actors
            map), null removes the key, which goes back to its default.
    """
    d = _scenes_dir(scenes) if scenes else Path(link.server_for(scene)['scenes'])
    if not (d / scene).is_dir():
        raise OpError(f'no scene {scene!r} in {d}')
    if world is not None and update is not None:
        raise OpError('give update= (only the keys to change) or world= (the whole file), not both')
    if world is None and update is None:
        return json.dumps(worldmod.load_world(d, scene), indent=1)
    if update is not None:
        if not isinstance(update, dict) or not update:
            raise OpError('update= is an object of the keys to change, e.g. {"floor": 0.1}; stage_world(scene) reads '
                          'the keys there are')
        f = worldmod.world_path(d, scene)
        try:
            cur = json.loads(f.read_text(encoding='utf-8')) if f.is_file() else {}
        except ValueError as e:
            cur = e
        if not isinstance(cur, dict):
            raise OpError(f'{f} is not a JSON object ({cur}); stage_world(world=...) writes a whole new one (the broken '
                          'one is kept in history/)')
        world ={k: v for k, v in {**cur, **update}.items() if not (k in update and update[k] is None)}
    try:
        f = worldmod.save_world(d, scene, world)
    except ValueError as e:
        raise OpError(str(e))
    head = f'updated {", ".join(update)} in {f}: ' if update is not None else f'wrote {f}: '
    return head + json.dumps(worldmod.load_world(d, scene), separators=(', ', ': ')) + _world_now(scene)


def _world_now(scene):
    """Tell an open page world.json changed (best effort: with no page open it applies at the next load). In a
    stage_batch the command joins the batch's page commands, in order, and the batch replies for it."""
    if link.pending() is not None:
        link.page_cmd(scene, 'world_reload', {}, timeout=30)
        return ''
    try:
        r = link.page_cmd(scene, 'world_reload', {}, timeout=30)
        return '\nthe page: ' + (r if isinstance(r, str) else json.dumps(r, separators=(', ', ': ')))
    except Exception:                                      # noqa: BLE001  (no page open, or an older page)
        return '\nthe page takes it at its next load'


# what stage_asset_install can put in a scene: kind -> (where it goes, the file types it takes, the page command
# that picks it up on an open page, or None)
ASSET_KINDS = {
    'scene': ('scene.glb', ('.glb',), 'reload'),
    'manifest': ('manifest.json', ('.json',), 'reload'),
    'actor': ('actors/<name>.glb (in the scene world.json "assets" names, else this one)', ('.glb',), None),
    'tree': ('trees/tree_<k>.glb or trees/tree_<k>.json', ('.glb', '.json'), 'trees_reload'),
}


def _keep_in_history(f, hdir, prefix=''):
    """Move a scene file into its scene's history/ under a time stamp (the save_world idiom); where it went."""
    hdir.mkdir(exist_ok=True)
    stamp = time.strftime('%Y%m%d_%H%M%S')
    to = hdir / f'{prefix}{f.stem}_{stamp}{f.suffix}'
    n = 2
    while to.exists():
        to = hdir / f'{prefix}{f.stem}_{stamp}_{n}{f.suffix}'
        n += 1
    f.replace(to)
    return to


@op(mutates=True)
def stage_asset_install(scene: str, file: str, kind: str, name: str = None, scenes: str = None) -> str:
    """Copy a file into a scene where the stage reads it (never cp, Copy-Item or a script into scenes/). A derived
    scene's bodies go to its world.json "assets" scene. A prop is not a file: it is a node of scene.glb, pinned
    with stage_prop_pin. A file already there is kept in the scene's history/ (nothing is deleted); installing
    again replaces the current one the same way. An open page takes it best effort: scene and manifest reload the
    room (page command reload; the page also does it by itself when both files changed), a tree reloads the trees
    (trees_reload); a body is read when a person is first cast to it (stage_world update={"actors": {...}}), and a
    body the page already showed changes at the next page load. In VR a room reload is felt: ask first (stage_ask).
    Replies where it went, its size, where the old one was kept, and the page's answer. stage_scene_export makes
    scene.glb from the build script instead.

    Args:
        file: the path of the file to install: a .glb (binary glTF), or a .json object for a manifest or tree.
        kind: "scene" (scene.glb, a new export of the room), "manifest" (manifest.json, its piece list), "actor"
            (a body, actors/<name>.glb), "tree" (trees/tree_<k>.glb or tree_<k>.json).
        name: for an actor, the body name (default the file's name); for a tree, tree_<k> with k 1 to 24.
        scenes: the scenes folder, to work with no server running; default the running server's folder.
    """
    import shutil
    if kind not in ASSET_KINDS:
        raise OpError(f'kind is one of {", ".join(ASSET_KINDS)} (got {kind!r}); a prop is a node of scene.glb, not a file '
                      '(stage_prop_pin pins it to a person)')
    where, exts, page = ASSET_KINDS[kind]
    src = Path(file).expanduser()
    if not src.is_file():
        raise OpError(f'no file {src}; give file= the path of the {"/".join(exts)} to install')
    if src.suffix.lower() not in exts:
        raise OpError(f'a {kind} is a {" or ".join(exts)} file ({where}); {src.name} is not')
    if src.suffix.lower() == '.glb':
        with open(src, 'rb') as fh:
            if fh.read(4) != b'glTF':
                raise OpError(f'{src} is not a binary glTF (it does not start with "glTF"); export it as .glb')
    else:
        try:
            ok = isinstance(json.loads(src.read_text(encoding='utf-8')), dict)
        except (ValueError, UnicodeDecodeError):
            ok = False
        if not ok:
            raise OpError(f'{src} is not a JSON object; a {kind} file must be one')
    d = _scenes_dir(scenes) if scenes else Path(link.server_for(scene)['scenes'])
    # _preflight: stage_preflight's own scratch scene (hidden names start with _; it hot-swaps its room there)
    if not (worldmod.NAME_OK(scene) or scene == '_preflight') or not (d / scene).is_dir():
        raise OpError(f'no scene {scene!r} in {d} (stage_scenes or stage_status lists them; stage_scene_new makes one)')
    if kind in ('scene', 'manifest'):
        if name:
            raise OpError(f'name= is for an actor or a tree; a {kind} is always {where}')
        home, target, prefix = d / scene, d / scene / where, ''
    elif kind == 'actor':
        name = name or src.stem
        if not worldmod.NAME_OK(name):
            raise OpError(f'name {name!r}: a body name is letters, digits, _ and - only (it is what world.json actors names)')
        try:
            home = d / (worldmod.load_world(d, scene).get('assets') or scene)
        except ValueError as e:
            raise OpError(str(e))
        if not home.is_dir():
            raise OpError(f'{scene} takes its bodies from {home.name!r} (world.json assets), which is not a scene in {d}')
        target, prefix = home / 'actors' / f'{name}.glb', 'actors_'
    else:
        name = name or src.stem
        import re
        if not re.fullmatch(r'tree_([1-9]|1[0-9]|2[0-4])', name):
            raise OpError(f'name {name!r}: a tree is tree_<k>, k from 1 to 24 (the page loads trees/tree_1 to tree_24)')
        home, target, prefix = d / scene, d / scene / 'trees' / f'{name}{src.suffix.lower()}', 'trees_'
    if target.exists() and target.resolve() == src.resolve():
        raise OpError(f'{src} is already that file in the scene; install a new copy from elsewhere')
    target.parent.mkdir(exist_ok=True)
    kept = None
    try:
        if target.exists():
            kept = _keep_in_history(target, home / 'history', prefix)
        shutil.copy2(src, target)
    except OSError as e:
        if kept is not None and kept.exists():
            try:
                kept.replace(target)                       # put the old one back
            except OSError:
                pass
        raise OpError(f'could not install {src.name} into {target} ({e}); the file may be open in another program: '
                      'try again in a moment')
    out = (f'installed {src.name} as {target.relative_to(d)} ({target.stat().st_size} bytes)'
           + (f'; the old one is in {kept.relative_to(d)}' if kept else ''))
    if kind == 'actor':
        if home.name != scene:
            out += f' ({scene} takes its bodies from {home.name})'
        return out + ('; the page reads a body when a person is first cast to it (stage_world update={"actors": '
                      '{...}}), and a body it already showed changes at the next page load')
    if link.pending() is not None:
        link.page_cmd(scene, page, {}, timeout=30)
        return out
    try:
        r = link.page_cmd(scene, page, {}, timeout=30)
        return out + '\nthe page: ' + (r if isinstance(r, str) else json.dumps(r, separators=(', ', ': ')))
    except Exception as e:                                 # noqa: BLE001  (no page open, an older page, a reload running)
        return out + f'\nthe page takes it at its next load ({str(e)[:160]})'


def _set_members(d, scene, items):
    """The scene's node names (manifest.json) and people (world.json actors) each pattern of a load set matches."""
    import fnmatch
    names = []
    m = d / scene / 'manifest.json'
    if m.is_file():
        try:
            names = list((json.loads(m.read_text(encoding='utf-8')) or {}).get('objects') or {})
        except ValueError:
            names = []
    people = list(worldmod.load_world(d, scene).get('actors') or {})
    return {p: sorted({n for n in names + people if fnmatch.fnmatchcase(n, p)}) for p in items}


@op()
def stage_sets(scene: str, scenes: str = None) -> str:
    """List a scene's load sets (world.json sets) as JSON: per set its items (node names or globs), what they match
    in the scene (nodes from manifest.json, people from world.json actors), its note, and whether it is unloaded.
    Reads files only; no page needed. stage_set_define makes or drops a set, stage_set_load unloads or loads one.

    Args:
        scenes: the scenes folder, to work with no server running; default the running server's folder.
    """
    d = _scenes_dir(scenes) if scenes else Path(link.server_for(scene)['scenes'])
    w = worldmod.load_world(d, scene)
    un = set(w.get('unloaded') or [])
    out = {n: {'unloaded': n in un, 'note': s.get('note'), 'items': s['items'],
               'matches': _set_members(d, scene, s['items'])} for n, s in (w.get('sets') or {}).items()}
    return json.dumps(out, indent=1) if out else f'no load sets in {scene} (stage_set_define makes one)'


@op(mutates=True)
def stage_set_define(scene: str, name: str, items: list = None, note: str = None, remove: bool = False,
                     scenes: str = None) -> str:
    """Name a load set: a group of the room (the dancers, the band, the bar people) that can be unloaded to keep the
    Quest light while work goes on elsewhere, and loaded again (stage_set_load). A matched group carries its
    children, and matched people (world.json actors) neither play, follow nor rest while unloaded. Every item must
    match a node or a person. Saved in world.json sets (the old one kept in history/); defining a name again
    replaces that set. It does not unload anything: stage_set_load does. Replies the set's members and the file.

    Args:
        name: the set's name.
        items: node names or globs, e.g. ["person_couple_*"] (Blender object names); needed unless remove=True.
        note: what the set is in the film, shown on its placeholder; default 'unloaded: N in the film'.
        remove: True drops the set (loading it first on the page if it was unloaded); default False.
        scenes: the scenes folder, to work with no server running; default the running server's folder.
    """
    d = _scenes_dir(scenes) if scenes else Path(link.server_for(scene)['scenes'])
    if not (d / scene).is_dir():
        raise OpError(f'no scene {scene!r} in {d}')
    w = worldmod.load_world(d, scene)
    sets = dict(w.get('sets') or {})
    un = list(w.get('unloaded') or [])
    if remove:
        if name not in sets:
            raise OpError(f'no load set {name!r} in {scene} (sets: {", ".join(sets) or "none"})')
        was = name in un
        sets.pop(name)
        w['sets'], w['unloaded'] = sets, [x for x in un if x != name]
        worldmod.save_world(d, scene, w)
        return f'removed the load set {name} from {scene}' + (_set_now(scene, name, True) if was else '')
    if not items:
        raise OpError('items: the node names or globs in the set, e.g. ["person_couple_*"]')
    items = [items] if isinstance(items, str) else list(items)
    got = _set_members(d, scene, items)
    none = [p for p, v in got.items() if not v]
    if none:
        raise OpError(f'{", ".join(none)} match no node and no person in {scene} (stage_sets lists the sets; node '
                      'names are the Blender object names)')
    sets[name] = {'items': items, **({'note': note} if note else {})}
    w['sets'] = sets
    try:
        f = worldmod.save_world(d, scene, w)
    except ValueError as e:
        raise OpError(str(e))
    n = sorted({x for v in got.values() for x in v})
    more = ', ...' if len(n) > 12 else ''
    return f'load set {name} in {scene}: {len(n)} ({", ".join(n[:12])}{more}); saved in {f}'


@op(mutates=True)
def stage_set_load(scene: str, name: str, loaded: bool = True, scenes: str = None) -> str:
    """Load or unload a load set (stage_set_define names one). Unloaded: its meshes are not drawn, cast no shadow,
    and at the next load are never compiled or uploaded (on an open page, what only the set used is freed on the GPU
    now); the people in it stop and neither play, follow nor rest; a ghost box around each member and a label with
    the set's name stand in its place. Loaded: it comes back a piece at a time. Saved in world.json unloaded, so it
    holds across reloads; an open page changes now (page command load_set) and replies with what it hid or showed
    ({name, items, persons, meshes, tris, freed}). Emits: set_unloaded / set_loaded {name, items, persons, meshes,
    tris}.

    Args:
        name: the load set's name (stage_sets lists them).
        loaded: True (default) loads it again; False unloads it.
        scenes: the scenes folder, to work with no server running; default the running server's folder.
    """
    d = _scenes_dir(scenes) if scenes else Path(link.server_for(scene)['scenes'])
    w = worldmod.load_world(d, scene)
    sets = w.get('sets') or {}
    if name not in sets:
        raise OpError(f'no load set {name!r} in {scene} (sets: {", ".join(sets) or "none"}; stage_set_define makes one)')
    was = list(w.get('unloaded') or [])
    un = [x for x in was if x != name] + ([] if loaded else [name])
    if un != was:
        w['unloaded'] = un
        worldmod.save_world(d, scene, w)
    return f'{name} {"loaded" if loaded else "unloaded"} in {scene}' + _set_now(scene, name, loaded, sets[name])


def _set_now(scene, name, loaded, spec=None):
    """Tell an open page (best effort: with no page open it applies at the next load)."""
    try:
        r = link.page_cmd(scene, 'load_set', {'name': name, 'loaded': loaded, **({'set': spec} if spec else {})},
                          timeout=20)
        return '; the page: ' + (r if isinstance(r, str) else json.dumps(r, separators=(', ', ': ')))
    except Exception:                                      # noqa: BLE001  (no page open, or an older page)
        return '; the page takes it at its next load'


BRIDGE = Path(__file__).resolve().parent / 'bridge' / 'blender_bridge.py'
# run in Blender before the room script, so the room, its passes and the bridge read the job as sys.vr_job
JOB_EXPR = 'import json, sys; sys.vr_job = json.load(open({path!r}, encoding="utf-8"))'


def export_plan(d, scene):
    """What stage_scene_export runs for a scene (its lineage resolved), without running it: (build, env, job). The
    job is the file Blender reads as sys.vr_job: export (the scene folder), bridge, scene, scenes, passes, edits, diet
    and switches (world.json build.switches plus every pass_switches in the line). env holds the same values under
    their old VR_* / STAGE_* names, set until 0.5 (ledger:M382)."""
    try:
        b = worldmod.build_of(d, scene)
    except ValueError as e:
        raise OpError(str(e))
    if not b:
        raise OpError(f'scene {scene!r} has no build in its world.json, and derives from no scene that has one (add '
                      f'"build": {{"script": "video/rooms/<room>.py"}}, or "derives_from": "<scene>", with stage_world)')
    if not b['script'].is_file():
        raise OpError(f'the build script {b["script"]} does not exist (world.json build.script / build.root of '
                      f'{b["line"][-1]})')
    for p in b['passes']:
        if not p.is_file():
            raise OpError(f'the pass {p} does not exist (world.json "pass", relative to the build root)')
    job = {'export': str(d / scene), 'bridge': str(BRIDGE), 'scene': scene, 'scenes': str(d), 'passes': [],
           'edits': None, 'diet': False, 'switches': dict(b['env'])}
    env = {**b['env'], 'VR_EXPORT': job['export'], 'VR_BRIDGE': job['bridge'], 'STAGE_SCENE': scene,
           'STAGE_SCENES': job['scenes']}
    if len(b['line']) > 1:                         # a derived scene: passes, merged edits, the diet in the bridge
        merged = d / '_stage' / f'edits_{scene}_merged.json'
        merged.parent.mkdir(exist_ok=True)
        merged.write_text(json.dumps(worldmod.merged_edits(b['edits']), indent=1), encoding='utf-8')
        job.update(passes=[str(p) for p in b['passes']], edits=str(merged), diet=True)
        env.update({'VR_PASS': os.pathsep.join(job['passes']), 'VR_EDITS': str(merged), 'VR_DIET': '1'})
    return b, env, job


@op(mutates=True)
def stage_scene_export(scene: str, scenes: str = None, args: list = None, wait_min: float = 30) -> str:
    """Build a scene's scene.glb again in Blender, in one of the machine's CPU heavy-job slots, and wait until done:
    its world.json "build" script (script, root, switches), with the export's job readable in Blender as
    sys.vr_job (also saved as <scenes>/_stage/job_<scene>.json). A derived scene (world.json "derives_from") is
    built from its ancestor's full build, then its line's passes ("pass", oldest first), then the edits of its line
    merged (its own win), then the Quest diet. Room scripts end with exec(open(sys.vr_job["bridge"]).read()) (the
    engine's bridge, which runs the passes and the diet). Scripts can scope their outputs by sys.vr_job["scene"]
    (renders/<scene>/...). An open page swaps the new room in under the construct (never while
    the person is in VR). Replies with the export's object count, seconds, lineage, passes run and the log path.
    Reach for it after changing a room script or a pass; stage_asset_install installs a .glb made elsewhere.

    Args:
        scenes: the scenes folder, to work with no server running; default the running server's folder.
        args: extra arguments for the build script, passed after "--" on Blender's command line; default none.
        wait_min: minutes to stand in line for a slot when the machine is busy (default 30), then fail.
    """
    d = _scenes_dir(scenes) if scenes else Path(link.server_for(scene)['scenes'])
    b, env, job = export_plan(d, scene)
    from ..video import blender_exe
    exe = blender_exe()
    log = d / '_stage' / f'export_{scene}.log'
    log.parent.mkdir(exist_ok=True)
    jf = d / '_stage' / f'job_{scene}.json'
    jf.write_text(json.dumps(job, indent=1), encoding='utf-8')
    cmd = ([exe, '-b', '--factory-startup', '--python-expr', JOB_EXPR.format(path=str(jf)), '-P', str(b['script'])]
           + (['--'] + [str(a) for a in args] if args else []))
    t0 = time.time()
    with machine.slot('cpu', f'stage_scene_export {scene}', est_s=600, wait=wait_min * 60):
        with open(log, 'w', encoding='utf-8') as fh:
            r = subprocess.run(cmd, cwd=b['cwd'], stdout=fh, stderr=subprocess.STDOUT, env={**os.environ, **env})
    text = log.read_text(encoding='utf-8', errors='replace')
    done = [ln for ln in text.splitlines() if ln.startswith('VR EXPORT')]
    if r.returncode != 0 or not done:
        raise OpError(f'the export failed (exit {r.returncode}); the end of {log}: ' + text[-800:].strip())
    passes = [ln for ln in text.splitlines() if ln.startswith('VR PASS')]
    line = ' <- '.join(b['line'])
    if len(b['line']) > 1 and len(passes) < len(b['passes']):
        raise OpError(f'exported, but {len(passes)} of {len(b["passes"])} passes ran: the build script {b["script"]} '
                      f'does not exec the engine bridge (exec(open(sys.vr_job["bridge"]).read()) at its end); {log}')
    return f'{done[-1]} in {time.time() - t0:.0f} s (lineage {line}, {len(passes)} passes); log {log}'


@op(mutates=True)
def stage_scene_new(name: str, source: str, scenes: str = None, pass_script: str = None, export: bool = False) -> str:
    """Make a new scene folder derived from an existing one (a remodel, another era, the same place at dawn):
    world.json says derives_from=source (so its room is built from the source's full build, never from a blockout),
    with pass=pass_script, assets=source (the actors' bodies), and the source's people, facings, partners, floor,
    keep-out boxes, spawn, credits and sky. The page's own pieces are copied: trees, names, cues, waypoints. The
    person's takes, voice notes and snapshots stay with the source. Refused when the name exists. Without export
    the scene appears after its first stage_scene_export. Replies what was copied and the new world.json. Before
    showing it to the person, look at the variant beside its source from the same camera.

    Args:
        name: the new scene's name: letters, digits, _ and - only.
        source: the scene it derives from.
        scenes: the scenes folder, to work with no server running; default the server serving source.
        pass_script: the variant's changes on the built room, a script path relative to the build root; default none.
        export: True runs stage_scene_export right away (a heavy job, it waits); default False.
    """
    import shutil
    d = _scenes_dir(scenes) if scenes else Path(link.server_for(source)['scenes'])
    if not worldmod.NAME_OK(name):
        raise OpError('a scene name is letters, digits, _ and - only')
    if not (d / source).is_dir():
        raise OpError(f'no scene {source!r} in {d}')
    if (d / name).exists():
        raise OpError(f'{d / name} exists already; pick another name or edit its world.json with stage_world')
    src = worldmod.load_world(d, source)
    w = {k: src[k] for k in ('actors', 'facings', 'partners', 'floor', 'keep_out', 'spawn', 'credits', 'sky') if src.get(k)}
    w.update({'derives_from': source, 'assets': src.get('assets') or source})
    if pass_script:
        w['pass'] = pass_script
    (d / name).mkdir()
    copied = []
    for piece in worldmod.COPY_FROM_PARENT:
        f = d / source / piece
        if f.is_dir():
            shutil.copytree(f, d / name / piece)
            copied.append(piece + '/')
        elif f.is_file():
            shutil.copy2(f, d / name / piece)
            copied.append(piece)
    try:
        worldmod.save_world(d, name, w)
        worldmod.lineage(d, name)
        export_plan(d, name)
    except (ValueError, OpError) as e:
        raise OpError(f'made {d / name} but its world.json is not ready: {e}')
    out = (f'scene {name} derives from {source} (pass {pass_script or "none yet"}); copied {", ".join(copied) or "nothing"}; '
           f'world.json: {json.dumps(w, separators=(", ", ": "))}')
    if export:
        out += '\n' + stage_scene_export(scene=name, scenes=str(d))
    else:
        out += f'\nnext: stage_scene_export(scene="{name}", scenes="{d}") builds it'
    return out


@op(mutates=True)
def stage_note(scenes: str, title: str, level: str = 'normal') -> str:
    """Log a change to the stage for the "updates ready" card in the headset (appends to updates.json in
    <scenes>/_stage; no server needed): the card counts the notes newer than the code the page runs and shows the
    most important. Write it when the change lands. Replies the note count and the note. stage_say tells the
    person something now instead.

    Args:
        scenes: the scenes folder whose _stage/updates.json takes the note (no server needed).
        title: the change in one short line, as the person reads it on the card.
        level: normal (green, default), important (amber: something the person asked for or will notice), critical
            (orange: a fix for something broken or sickening).
    """
    if level not in ('normal', 'important', 'critical'):
        raise OpError('level is normal, important or critical')
    f = _scenes_dir(scenes) / '_stage' / 'updates.json'
    f.parent.mkdir(exist_ok=True)
    d = json.loads(f.read_text(encoding='utf-8')) if f.is_file() else {'updates': []}
    d['updates'].append({'t_ms': int(time.time() * 1000), 'title': title, 'level': level})
    f.write_text(json.dumps(d, indent=1), encoding='utf-8')
    return f'{len(d["updates"])} notes; {level}: {title}'


from . import ops_page  # noqa: E402,F401  (registers the page command ops)
from . import preflight  # noqa: E402,F401  (registers stage_preflight)


@op()
def stage_performance(scene: str, perf: str = None) -> str:
    """Read one recorded performance (a Follow: someone followed the person while the mic recorded) from its files
    and reply as text: a head line (id, person, seconds, '(still going)' while it runs, the take recorded with it and
    its shift), a line per marker (second, label, by whom), a line per voice clip (start second, length, by whom,
    its words or ERROR) with each word@second on the Follow clock (seconds since the Follow began), snapped onto the
    measured voice; with no perf=, a last line names up to 5 earlier performances. Reads only: no page needed, it
    sends nothing to the headset. A take kept from it plays its voice with it (meta: performance, perf_shift = take
    time 0 on the Follow clock). Files: <scenes>/<scene>/performances/<perf>/perf.json and clip_<n>.<ext>. Reach for
    it after a Follow to read what was said and when; stage_perform acts on the running performance (state, clips,
    marks, stop), stage_takes searches takes by what was said, stage_listen hears clips as they land.

    Args:
        scene: the scene the performance was recorded in, on a running stage server.
        perf: a performance id (its folder name, <time stamp>_<person>, from stage_perform or the earlier list);
            default the newest.
    """
    from . import perform
    d = Path(link.server_for(scene)['scenes'])
    out = perform.summary(d, scene, perf)
    if out is None:
        raise OpError(f'no performance {perf!r} in {scene}' if perf else f'no performances in {scene} yet (a Follow makes one)')
    return out



def _body_of(scene, person):
    """(actors folder, body name) for a person in a scene: world.json actors says which body plays them; a derived
    scene's bodies are in its assets scene."""
    from .world import load_world
    d = Path(link.server_for(scene)['scenes'])
    w = load_world(d, scene)
    who = (w.get('actors') or {}).get(person)
    if not who:
        raise OpError(f'no body for {person!r} in {scene}: world.json actors casts {sorted(w.get("actors") or {})}')
    return d / (w.get('assets') or scene) / 'actors', who


@op()
def stage_actor_profile(scene: str, person: str) -> str:
    """Show a person's actor profile as JSON: the rig type read from the body, its named parts (bone chains, parents
    first; arms and legs can reach) and the control maps saved for it. Reads files only; no page needed. The profile
    lives beside the body (actors/<body>.json next to <body>.glb), so it goes wherever the body goes, to whoever it
    plays. stage_actor_map_save stores a map; stage_control_map(preset=) applies one; stage_actor_pose reads the
    joints the page shows now.

    Args:
        person: the scene's person, as for stage_control_set; world.json actors says which body plays them.
    """
    from . import rigs
    adir, who = _body_of(scene, person)
    try:
        return json.dumps(rigs.profile(adir, who), indent=1)
    except FileNotFoundError:
        raise OpError(f'{person} is played by {who}, but there is no {adir.parent.name}/actors/{who}.glb')


@op(mutates=True)
def stage_actor_map_save(scene: str, person: str, name: str, pins: dict = None, drives: list = None) -> str:
    """Save a control map on a person's actor (in the body's profile, actors/<body>.json; the previous file kept as
    .json.prev), to apply later with stage_control_map(preset=name). Saving a name again replaces that map. It
    changes nothing on the page now; stage_control_set and stage_control_map drive the session. A map named
    "default" applies by itself when a Follow of anyone this body plays starts and nothing was set in the session.
    Replies the drive count, the pins and the body's presets now.

    Args:
        person: the scene's person; world.json actors says which body plays them.
        name: the map's name; "default" applies by itself (see above).
        pins: {"hips": "<seat object>" | [x, y, z], "foot_l": ..., "foot_r": ..., "feet": ...}; pins= or drives=.
        drives: [{part, mode, joint, at, scale, touch}] as for stage_control_set, each checked against the body's
            parts.
    """
    from . import rigs
    adir, who = _body_of(scene, person)
    if not (pins or drives):
        raise OpError('a map needs pins= or drives= (or both)')
    try:
        prof = rigs.profile(adir, who)
        checked = [rigs.check_drive(x, prof['parts']) for x in drives or []]
    except FileNotFoundError:
        raise OpError(f'{person} is played by {who}, but there is no {adir.parent.name}/actors/{who}.glb')
    except ValueError as e:
        raise OpError(str(e))
    if set(pins or {}) - {'hips', 'foot_l', 'foot_r', 'feet'}:
        raise OpError("pins are hips, foot_l, foot_r or feet")
    f = rigs.save_map(adir, who, name, {**({'pins': pins} if pins else {}), **({'drives': checked} if checked else {})})
    return (f'saved map {name!r} on {who} (plays {person}) in {f}: {len(checked)} drives, pins: {", ".join(pins or {}) or "none"}; '
            f'presets now: {", ".join(rigs.profile(adir, who)["maps"])}')



def _scene_dir(scene):
    d = Path(link.server_for(scene)['scenes']) / scene
    if not d.is_dir():
        raise OpError(f'no scene {scene!r}')
    return d


@op()
def stage_takes(scene: str, query: str = None, person: str = None, kept: bool = None, limit: int = 30) -> str:
    """List or search a scene's takes, newest first, with what the person said while recording each (the take's own
    audio, or the voice clips of the performance it came from), its label and notes. Reads files only; no page
    needed. Lines: id, person, seconds, kept, label, what was said (shortened), hits, then a line per note.
    stage_take_note names a take or adds a note; stage_take_transcribe fills in an older take's words;
    stage_performance reads a whole Follow.

    Args:
        query: words that must all appear in what was said, the label or the notes (case-insensitive); hits show
            each word and its second in the take. Default none lists all.
        person: only this person's takes; default everyone.
        kept: True only the kept takes, False only the unkept; default both.
        limit: at most this many takes (default 30).
    """
    from . import takes
    rows = takes.listing(_scene_dir(scene), query=query, person=person, kept=kept, limit=limit)
    if not rows:
        return f'no takes in {scene}' + (f' matching {query!r}' if query else '') + (f' for {person}' if person else '')
    out = []
    for r in rows:
        said = (r['said'][:140] + '...') if len(r['said']) > 140 else r['said']
        line = (f"{r['id']}  {r['person'] or '-'}  {r['seconds'] or '?'} s{'  KEPT' if r['kept'] else ''}"
                + (f"  [{r['label']}]" if r['label'] else '') + (f'  said: "{said}"' if said else '  (nothing said)'))
        if r['hits']:
            line += '  hits: ' + ', '.join(f'{w}@{t:.1f}s' for w, t in r['hits'])
        for n in r['notes']:
            line += f"\n    note{' @' + str(n['at']) + 's' if 'at' in n else ''} ({n.get('by')}): {n.get('text')}"
        out.append(line)
    return '\n'.join(out)


@op(mutates=True)
def stage_take_note(scene: str, take: str, label: str = None, note: str = None, at: float = None, sender: str = None) -> str:
    """Name a take and/or add a note to it, kept in the take's meta.json and found by stage_takes(query=). A label
    replaces the old one; a note is added to the take's notes. Files only, no page needed. Replies the label and the
    note count.

    Args:
        take: the take id (stage_takes lists them).
        label: the take's name, e.g. what the person called it while recording; default unchanged.
        note: a note to add; default none (give label= or note=).
        at: the second on the take's clock the note is about; default none (the whole take).
        sender: who adds it (default "agent").
    """
    from . import takes
    if label is None and not note:
        raise OpError('give label= and/or note=')
    try:
        m = takes.note(_scene_dir(scene), take, label=label, text=note, at=at, by=sender or 'agent')
    except FileNotFoundError:
        raise OpError(f'no take {take!r} in {scene}; stage_takes lists them')
    return f"{take}: label {m.get('label')!r}, {len(m.get('notes') or [])} notes"


@op(mutates=True)
def stage_test_take(scene: str, ask: str, name: str, seconds: float = 15, countdown: float = 4, sender: str = None,
                    voice: bool = True) -> str:
    """Ask the person in VR to act something out for a test, and record it (the user, 2026-10-15: "prompt me for a
    take while I'm in there, start it and then I act it out, then you take that and roll with it"). Says the ask with
    "Start when you see Go.", waits the countdown after the line, records a take named test_<name> for `seconds`
    under a "Go." caption (shown, not spoken into the take), says it is done, and labels the take "test <name>"
    with the ask as a note, so stage_takes(query=<name>) finds it. The take's meta.json gets kind "test" and the ask.
    The call blocks for the whole recording. Replay it offline with stage_take_replay(scene, take=<id>) as often as
    a test needs. Frames are only sampled while the page is in VR: a take with 0 frames says so. Replies the take
    id, frames and seconds. stage_take_start / stage_take_stop record without the ask.

    Args:
        ask: one thing to do, said to the person, e.g. "Pick up the bottle on table two and put it on the bar."
        name: a short name for the test; the take is test_<name> (lowercased, other characters as _).
        seconds: how long to record (default 15, 1 to 120).
        countdown: seconds to wait after the ask before recording (default 4).
        sender: your name as the person sees it on the lines (stage_say sender=); the note's author (default "agent").
        voice: True (default) speaks the ask on a desktop page too and waits for it; in VR it is spoken either way.
    """
    from . import takes
    from .ops_page import stage_say
    seconds = max(1.0, min(float(seconds), 120.0))
    slug = ''.join(c if c.isalnum() else '_' for c in name.strip().lower()).strip('_') or 'take'
    stage_say(scene, f'{ask} Start when you see Go.', seconds=countdown + 6, voice=voice, sender=sender, aloud=True)
    time.sleep(countdown + (0.35 * len(ask.split()) if voice else 0))   # the line is queued, not yet spoken
    e = link.send(scene, 'take_start', {'name': f'test_{slug}'}, timeout=30)
    res = (e.get('result') if isinstance(e, dict) else None) or {}
    take = res.get('id')
    if not take:
        raise OpError(f'the take did not start: {e}')
    stage_say(scene, 'Go.', seconds=2, sender=sender)          # recording: shown, not spoken into the take
    time.sleep(seconds)
    e = link.send(scene, 'take_stop', {}, timeout=600)
    got = (e.get('result') if isinstance(e, dict) else None) or {}
    stage_say(scene, 'Got it, thanks.', seconds=3, sender=sender)
    d = _scene_dir(scene) / 'takes' / take
    for _ in range(20):                                    # the page posts meta.json at the start; wait for it
        if (d / 'meta.json').is_file():
            break
        time.sleep(0.25)
    if not (d / 'meta.json').is_file():
        raise OpError(f'take {take} has no meta.json on the server; stage_takes shows what landed')
    takes.note(_scene_dir(scene), take, label=f'test {name}', text=f'asked: {ask}', at=0, by=sender or 'agent')
    takes._write_meta(d, {'kind': 'test', 'ask': ask})
    frames = got.get('frames')
    out = f'{take}: {frames if frames is not None else "?"} frames, {got.get("seconds", "?")} s, labelled "test {name}"'
    if not frames:
        out += ('\nno frames: the page was not in VR while it recorded (takes sample only in VR); ask again when '
                'stage_presence shows the person in the headset')
    else:
        out += f'\nreplay it: stage_take_replay(scene={scene!r}, take={take!r})'
    return out


@op(mutates=True)
def stage_take_transcribe(scene: str, take: str) -> str:
    """Transcribe a take's own audio now (takes recorded before takes were transcribed as they land, or one whose
    transcription failed): writes takes/<id>/voice.json with the words on the take's clock, snapped onto the
    measured voice, replacing any there. Needs the speech server (speakwright) running; no page needed. Replies the
    text and the word count. stage_takes then searches the words.

    Args:
        take: the take id (stage_takes lists them).
    """
    from . import takes
    from .server import stt_words
    d = _scene_dir(scene) / 'takes' / take
    try:
        v = takes.transcribe(d, stt_words)
    except FileNotFoundError as e:
        raise OpError(f'{e}; stage_takes lists the takes')
    except OSError as e:
        raise OpError(f'the speech server did not answer ({e}); is speakwright running?')
    return f"{take}: \"{v['text']}\"" + (f" ({len(v['words'])} words)" if v.get('words') else f" ({v.get('words_missing')})")


def _take_dir(scene, take):
    d = _scene_dir(scene) / 'takes' / take
    if not (d / 'frames.jsonl').is_file():
        raise OpError(f'no take {take!r} in {scene}; stage_takes lists them')
    return d


@op()
def stage_take_sync(scene: str, takes: list, bpm: float, loops: bool = False, bars: list = None, top: int = 4) -> str:
    """Measure how takes keep time with a song and with each other, as text (reads files only; no page needed). Per
    take: its pulse (the period of its main repeating motion from the head and wrists, and how clear it is, 0 to
    1), its own BPM, the playback rate that puts the pulse on 1/2, 1, 2 or 4 beats of bpm and its length in bars at
    that rate, its first low point (the down of a bounce) in beats, and the seam when it wraps (jump in cm and in
    typical steps, per channel). Per pair: the lag of the second behind the first in beats, and how well their
    movement matches (0 to 1). With loops=True it lists loop windows instead; give one to stage_take_loop(start=,
    end=), or let stage_take_loop(bpm=) pick the best.

    Args:
        takes: the take ids to measure, e.g. ["t1", "t2"] (stage_takes lists them).
        bpm: the song's tempo.
        loops: True lists, per take, the best whole-bar windows to cut as loops, scored by a clear pulse on the
            beat, a small seam, enough movement and little travel; default False.
        bars: with loops=True, the window lengths in bars to try (default [2, 3, 4]).
        top: with loops=True, how many windows per take (default 4).
    """
    from . import takesync
    if isinstance(takes, str):
        takes = [takes]
    if not takes or not bpm or bpm <= 0:
        raise OpError('takes=[take id, ...] and bpm= the song tempo')
    dirs = [_take_dir(scene, t) for t in takes]
    try:
        if loops:
            res = {d.name: takesync.best_loops(d, bpm, bars=tuple(bars or (2, 3, 4)), top=top) for d in dirs}
            out = []
            for name, rows in res.items():
                out.append(f'{name}: ' + ('no window with a clear pulse' if not rows else ''))
                out += [f"  {r['start']}-{r['end']} s ({r['bars']} bars): score {r['score']}, pulse {r['pulse_beats']} beat "
                        f"{r['pulse_off_pct']}% off, clarity {r['clarity']}, seam {r['seam_x_step']}x a step, "
                        f"{r['energy_m_s']} m/s, drift {r['drift_m']} m" for r in rows]
            return '\n'.join(out)
        res = takesync.measure(dirs, bpm)
    except ValueError as e:
        raise OpError(str(e))
    out = [f'at {bpm} BPM:']
    for r in res['takes']:
        sm = r.pop('seam')
        out.append(f"{r.pop('take')}: " + ', '.join(f'{k} {v}' for k, v in r.items()))
        out.append('   seam: ' + '; '.join(f"{k} {v['jump_cm']} cm ({v['x_step']}x a step), speed jump {v['speed_jump_cm_s']} cm/s"
                                       for k, v in sm.items()))
    out += [f"pair {p['a']} / {p['b']}: lag {p['lag_beats']} beats, movement match {p['match']}" for p in res['pairs']]
    return '\n'.join(out)


@op(mutates=True)
def stage_take_loop(scene: str, take: str, name: str, start: float = None, end: float = None, bpm: float = None,
                    bars: list = None, blend: float = 0.4) -> str:
    """Cut a window of a take into a new silent take that loops without a jump: the last blend seconds cross-fade
    into the frames just before start, so the wrap is continuous in position and speed. The source is not changed.
    The new take is <timestamp>_<name> beside the source, without its performance link (no borrowed voice), its trim
    or its label; it plays with stage_actor_play(take=, loop=True). No page needed. Returns its id, the window and
    the seam after the blend. stage_take_warp then puts its hits on the beat.

    Args:
        take: the source take id (stage_takes lists them).
        name: a name for the new take (its id is <timestamp>_<name>).
        start: the window's start, in the take's seconds; with end=, or leave both out and give bpm=.
        end: the window's end, in the take's seconds.
        bpm: the song's tempo, to take the best whole-bar window that stage_take_sync(loops=True) would list first.
        bars: with bpm=, the window lengths in bars to try (default [2, 3, 4]).
        blend: seconds of cross-fade at the wrap (default 0.4, tuned with the user); 0 is a plain window.
    """
    from . import takesync
    src = _take_dir(scene, take)
    try:
        picked = None
        if start is None or end is None:
            if not bpm:
                raise OpError('give start= and end= (seconds), or bpm= to pick the best whole-bar window')
            rows = takesync.best_loops(src, bpm, bars=tuple(bars or (2, 3, 4)), top=1)
            if not rows:
                raise OpError(f'no whole-bar window of {take} has a clear pulse at {bpm} BPM; give start= and end=')
            picked = rows[0]
            start, end = picked['start'], picked['end']
        tid, m, sm = takesync.cut(src, name, float(start), float(end), blend=float(blend))
    except ValueError as e:
        raise OpError(str(e))
    why = f" (best window: {picked['bars']} bars, score {picked['score']})" if picked else ''
    return (f"{tid}: {take} {start}-{end} s{why}, {m['frames']} frames, {m['seconds']} s, blend {m['loop_blend_s']} s; "
            'seam ' + '; '.join(f"{k} {v['jump_cm']} cm ({v['x_step']}x a step)" for k, v in sm.items()))


@op(mutates=True)
def stage_take_warp(scene: str, take: str, name: str, bpm: float, bars: int = 2, sub: float = 1.0) -> str:
    """Put a take's hits on the beat: a new silent take of exactly bars bars at bpm (a loop), its time warped
    piecewise-linearly so each hit (an accent: a hand or the head stopping or turning hard, at least 0.6 beat apart)
    lands on the nearest grid point, no segment under 0.75x or over 1.33x speed, resampled at 30 Hz with the frames
    between samples mixed. The source is not changed; no page needed. Cut the window first (stage_take_loop) so the
    take is about bars long (refused when more than 2x off). Hits and knots go in its meta.beat_warp. To keep it on
    the song as it plays: stage_actor_play(take=, loop=True, at_music=<the song second of its first frame>).
    Returns its id and where the hits landed in grid units.

    Args:
        take: the source take id, about bars long.
        name: a name for the new take (its id is <timestamp>_<name>).
        bpm: the song's tempo.
        bars: the new take's length in bars of 4 beats (default 2).
        sub: the grid in beats the hits snap to: 1.0 (default) the beat, 0.5 the half beat.
    """
    from . import takesync
    src = _take_dir(scene, take)
    try:
        tid, m, bw = takesync.warp(src, name, float(bpm), bars=int(bars), sub=float(sub))
    except ValueError as e:
        raise OpError(str(e))
    snapped = len(bw['knots_src']) - 2
    return (f"{tid}: {take} -> {bars} bars at {bpm} BPM ({m['seconds']} s, {m['frames']} frames at 30 Hz); "
            f"{len(bw['hits_src_s'])} hits, {snapped} snapped; hits at grid units {bw['hits_on_grid_units']}")


@op(mutates=True)
def stage_actor_start(scene: str, person: str, pose: str | dict = 'rest', mode: str = 'relative', clear: bool = False,
                      idle: bool = True, hands: str = 'user') -> str:
    """Set a person's start pose, saved in their actor's profile (actors/<body>.json "start"; the previous file kept
    as .json.prev), used by every Follow and every playback of a take on them. Calling again replaces it. A pose
    exported from Blender is {"bones": {name: {"rest": {"head", "tail", "x"}, "pose": {"head", "tail", "x"}}}},
    Blender metres, rest in armature space (bone.head_local, bone.tail_local, bone.matrix_local x axis) and pose in
    world (armature.matrix_world @ pose_bone.head / .tail / x axis of armature.matrix_world @ pose_bone.matrix), the
    pelvis at least. Each bone takes the world turn from its rest frame to its posed frame, the pelvis goes where the
    pose has it. stage_actor_pose reads the joints back. The page reads it at the next Follow or playback, and
    re-poses the resting person now if the page is open (no page needed to save). Replies the pose, mode and file.

    Args:
        person: the scene's person; world.json actors says which body plays them.
        pose: 'rest' (default: the body's rest pose at the person's spot), {"take": id, "frame": n}, or a Blender pose.
        mode: 'relative' (default): at GO they hold the pose and the user's motion plays as changes from the user's
            pose at GO (head, spine and steps; hips and legs keep the pose); 'snap': they take the user's pose.
        clear: True removes the start pose (the other arguments are ignored); default False.
        idle: True (default): they rest in it whenever nothing plays on them, at load and after every stop, instead
            of the statue baked into the scene; False keeps the statue.
        hands: relative mode: 'user' (default) the user's own hands and fingers from GO, shoulders following the
            arms; 'pose' keeps the start pose's grip (sticks, a guitar neck) plus the user's hand motion.
    """
    from . import rigs
    adir, who = _body_of(scene, person)
    if not (adir / f'{who}.glb').is_file():
        raise OpError(f'{person} is played by {who}, but there is no {adir.parent.name}/actors/{who}.glb')
    if clear:
        f = rigs.save_start(adir, who, None)
        _rest_now(scene, person)
        return f'removed the start pose of {who} (plays {person}) in {f}'
    try:
        start = rigs.check_start(pose, mode, idle, hands)
    except ValueError as e:
        raise OpError(str(e))
    f = rigs.save_start(adir, who, start)
    rested = _rest_now(scene, person)
    what = 'rest' if start['pose'] == 'rest' else (f"take {start['pose']['take']} frame {start['pose']['frame']}"
                                                  if 'take' in start['pose'] else f"a Blender pose of {len(start['pose']['bones'])} bones")
    return (f"start pose of {who} (plays {person}): {what}, {mode}{', hands from the pose' if hands == 'pose' else ''}"
            f"{', rests in it' if idle else ''}; saved in {f}" + rested)


@op(mutates=True)
def stage_prop_pin(scene: str, object: str, person: str = None, bone: str = 'hand_r', clear: bool = False,
                   scenes: str = None) -> str:
    """Pin a prop to a bone of a person's body (sticks in a drummer's hands, a guitar on a player), where it stands
    now: it then rides whichever body the person shows, resting in a start pose, playing a take or following the
    user, and stands where it was when they show none. Place the prop and the person first (stage_object_set, a start
    pose), then pin; pinning again replaces the pin. Saved with the scene in world.json props (object -> {person,
    bone, rel}, rel the prop's matrix in the bone's frame), the old file kept in history/. The edits file keeps the
    prop where it stood before the pin. Pinning needs the scene open on a page (the page measures the prop against
    the body it shows); unpinning does not. Replies the offset from the bone and the file. stage_follow makes an
    object soft-follow a target live (a camera, a light), not saved as a pin; stage_grab_mode lets a hand take it in VR.
    Emits: prop_pinned / prop_unpinned.

    Args:
        object: the prop: a node name of scene.glb.
        person: who holds it, a person of the scene (world.json actors); needed unless clear=True.
        bone: a bone of the body (default hand_r; hand_l, lowerarm_r, spine_03, head, pelvis, ...; a wrong name
            lists them).
        clear: True unpins it and puts it back where it stood before the pin; default False.
        scenes: the scenes folder, to work with no server running (clear only); default the running server's folder.
    """
    d = _scenes_dir(scenes) if scenes else Path(link.server_for(scene)['scenes'])
    w = worldmod.load_world(d, scene)
    props = dict(w.get('props') or {})
    if clear:
        if object not in props:
            raise OpError(f'{object} is not pinned in {scene} (pinned: {", ".join(props) or "none"})')
        props.pop(object)
        w['props'] = props
        worldmod.save_world(d, scene, w)
        try:
            link.page_cmd(scene, 'prop_pin', {'object': object, 'clear': True}, timeout=20)
            now = '; the page put it back'
        except Exception:                                  # noqa: BLE001  (no page open)
            now = '; the page takes it at its next load'
        return f'unpinned {object} in {scene}' + now
    if not person:
        raise OpError('person: who holds the prop (a person of the scene, as in world.json actors)')
    if person not in (w.get('actors') or {}):
        raise OpError(f'{person!r} is not a person of {scene} (world.json actors: {", ".join(sorted(w.get("actors") or {}))})')
    e = link.send(scene, 'prop_pin', {'object': object, 'person': person, 'bone': bone}, timeout=30)
    if e.get('ok') is False or e.get('error'):
        raise OpError(f'prop_pin: {e.get("error") or "the page refused it"}')
    r = e.get('result')
    if not isinstance(r, dict) or len(r.get('rel') or []) != 16:
        raise OpError(f'the page did not measure the prop: {r}')
    props[object] = {'person': person, 'bone': bone, 'rel': r['rel']}
    w['props'] = props
    try:
        f = worldmod.save_world(d, scene, w)
    except ValueError as e:
        raise OpError(str(e))
    off = r['rel'][12:15]
    at = ', '.join(f'{x:+.2f}' for x in off)
    return (f"pinned {object} to {person}'s {bone}, {at} m from the bone in its frame; "
            f'saved in {f}')


def _grab_save(scene, scenes, change):
    d = _scenes_dir(scenes) if scenes else Path(link.server_for(scene)['scenes'])
    w = worldmod.load_world(d, scene)
    g = {'on': False, 'hold_s': 1.5, 'release_s': 1.0, 'objects': 'unlocked', 'rules': {}, **(w.get('grab') or {})}
    change(g)
    probs = worldmod.check_grab(g)
    if probs:
        raise OpError('; '.join(probs))
    w['grab'] = g
    try:
        f = worldmod.save_world(d, scene, w)
    except ValueError as e:
        raise OpError(str(e))
    return g, f


def _grab_page(scene, typ, fields):
    try:
        e = link.send(scene, typ, fields, timeout=20)
    except Exception:                                      # noqa: BLE001  (no page open)
        return None, 'the page takes it at its next load'
    if e.get('ok') is False or e.get('error'):
        raise OpError(f'{typ}: {e.get("error") or "the page refused it"}')
    return e.get('result') or {}, None


@op(mutates=True)
def stage_grab_mode(scene: str, on: bool = True, hold_s: float = None, release_s: float = None, objects=None,
                    scenes: str = None) -> str:
    """Turn grab by touch on or off for a scene and set how it works: in VR a hand takes a thing by resting on it (the
    palm or the finger bases touching it, the hand nearly still) for hold_s seconds (a ring fills), holds it, and
    lets go when the hand opens past half its grip for release_s seconds (a ring empties; closing again keeps it). A
    let-go thing falls under gravity onto what is under it, with the hand's speed (a toss flies). Inside a person
    (stage_embody) the person's hand holds it, and the grab and the drop go into the take. Fingertips alone stay the
    pinch for menus. Grabbed things are never saved: the edits file keeps them where they stood. Saved in world.json
    grab (arguments left out keep their saved value); an open page takes it now, else at its next load. Replies the
    settings, the file, and on a page what a hand can take now and what was let go. stage_grab_rule sets one object
    (a fixed bar, a big thing allowed, a thing never taken); stage_object_drop drops a thing as a saved edit. Emits:
    grab_counting, grabbed, grab_releasing, grab_released, grab_landed.

    Args:
        on: True (default) turns it on; False turns it off and lets go of everything held.
        hold_s: seconds a resting hand takes to grab (0.2 to 10; first default 1.5).
        release_s: seconds an open hand takes to let go (0.1 to 10; first default 1.0).
        objects: "unlocked" (every small thing the scene does not lock) or a list of names, globs allowed
            (["drum_stick_*", "bottle"]; a comma-separated string works too).
        scenes: the scenes folder, to work with no server running; default the running server's folder.
    """
    if isinstance(objects, str) and objects != 'unlocked':
        objects = [x.strip() for x in objects.split(',') if x.strip()]

    def change(g):
        g['on'] = bool(on)
        if hold_s is not None:
            g['hold_s'] = float(hold_s)
        if release_s is not None:
            g['release_s'] = float(release_s)
        if objects is not None:
            g['objects'] = objects
    g, f = _grab_save(scene, scenes, change)
    r, later = _grab_page(scene, 'grab_mode', {k: g[k] for k in ('on', 'hold_s', 'release_s', 'objects')})
    objs = g['objects'] if g['objects'] == 'unlocked' else ', '.join(g['objects'])
    head = (f'grab by touch {"on" if g["on"] else "off"} in {scene}: hold {g["hold_s"]} s to take, open for '
            f'{g["release_s"]} s to let go; objects {objs}; saved in {f}')
    if later:
        return f'{head}; {later}'
    can, let_go = r.get('takeable') or [], r.get('let_go')
    if g['on']:
        head += f'; a hand can take {len(can)} now' + (': ' + ', '.join(can[:20]) + (' ...' if len(can) > 20 else '') if can else '')
    return head + (f'; let go of {", ".join(let_go)}' if let_go else '')


@op(mutates=True)
def stage_grab_rule(scene: str, object: str, grab: bool = True, fixed: bool = False, clear: bool = False,
                    scenes: str = None) -> str:
    """Set or drop one object's grab-by-touch rule (stage_grab_mode sets the scene's grab as a whole). Saved in
    world.json grab.rules; setting it again replaces the object's rule; an open page takes it now, else at its next
    load. Replies the rule, the file, and a warning when grab by touch is off in the scene.

    Args:
        object: the object's name in the scene.
        grab: True (default) lets a hand take it even when it is big or locked; False never (a hand holding it lets go).
        fixed: True: a hand holds on to it but it does not move (a bar, a rail, a door frame); the hand model stays
            where it took hold, and pulling the hand 6 cm away lets go. Default False.
        clear: True drops the object's rule; default False.
        scenes: the scenes folder, to work with no server running; default the running server's folder.
    """
    def change(g):
        rules = dict(g.get('rules') or {})
        if clear:
            if object not in rules:
                raise OpError(f'{object} has no grab rule in {scene} (rules: {", ".join(rules) or "none"})')
            rules.pop(object)
        else:
            rules[object] = {'grab': bool(grab), 'fixed': bool(fixed)}
        g['rules'] = rules
    g, f = _grab_save(scene, scenes, change)
    if clear:
        _, later = _grab_page(scene, 'grab_rule', {'object': object, 'clear': True})
        return f'dropped the grab rule for {object} in {scene}; saved in {f}' + (f'; {later}' if later else '')
    _, later = _grab_page(scene, 'grab_rule', {'object': object, 'grab': bool(grab), 'fixed': bool(fixed)})
    what = 'never taken' if not grab else 'held on to, fixed' if fixed else 'taken by a hand'
    return (f'{object} in {scene}: {what}; saved in {f}' + (f'; {later}' if later else '')
            + ('' if g['on'] else '; grab by touch is off in this scene (stage_grab_mode turns it on)'))


def _words_of(words):
    """words= as given: a list of {word, start, end}, a JSON file of one ({"words": [...]} or the list), or None."""
    if words is None:
        return None
    if isinstance(words, str):
        p = Path(words)
        if not p.is_file():
            raise OpError(f'words: no file {p} (give a list of {{word, start, end}} or a JSON file of one)')
        words = json.loads(p.read_text(encoding='utf-8'))
        words = words.get('words') if isinstance(words, dict) else words
    if not isinstance(words, list) or not all(isinstance(w, dict) and {'word', 'start', 'end'} <= set(w) for w in words):
        raise OpError('words must be a list of {word, start, end} (seconds on the recording\'s clock)')
    return words


def _gesture_dir(scene, scenes):
    return _scenes_dir(scenes) if scenes else Path(link.server_for(scene)['scenes'])


def _gestures_now(scene):
    """Tell an open page the gesture map changed (best effort: with no page open it applies at the next load)."""
    try:
        r = link.page_cmd(scene, 'gestures_reload', {}, timeout=20)
    except Exception:                                      # noqa: BLE001  (no page open, or an older page)
        return 'the page takes it at its next load'
    return '' if r == link.QUEUED else 'the page has it now'


def _gesture_lines(scenes, scene):
    from . import gestures as gm
    rows, coll = gm.resolve(gm.layers(scenes, scene))
    out = []
    for intent, r in rows.items():
        tag = ', '.join(x for x in (r['owner'], r.get('lock'), 'off' if r.get('off') else None) if x)
        out.append(f'{intent}: {gm.describe(r)} ({gm.WHERE[r["where"]]}) means {r["means"]} [{tag}]')
    return out + [c if c.startswith('IGNORED') else f'COLLISION {c}' for c in coll]


@op()
def stage_gestures(scene: str, scenes: str = None) -> str:
    """List the gesture map in force in VR for this scene, one line per intent (what a gesture means): the hand shape
    and hand that do it, how long it is held, where it is read, and who owns the row (engine, person, scene; locked
    and fixed rows are the engine's), then any collisions and any saved value IGNORED because it cannot be used (the
    engine's value stands). Reads files only. Shapes: pinch, ok, pinch_middle, thumbs_up, thumbs_down, fist, open,
    gun, point, phone, peace, rock. Rebind with stage_gesture_set; stage_gesture_reset goes back to the defaults.

    Args:
        scenes: the scenes folder, to work with no server running; default the running server's folder.
    """
    return '\n'.join(_gesture_lines(_gesture_dir(scene, scenes), scene))


@op(mutates=True)
def stage_gesture_set(scene: str, intent: str, shape: str = None, hand: str = None, hold_ms: float = None,
                      off: bool = None, owner: str = 'person', scenes: str = None) -> str:
    """Set the gesture for an intent in the VR gesture map (stage_gestures lists them). Only the values given change;
    the rest of the row is kept. A rebind that would make two intents share a shape where both are read is refused,
    naming the row it collides with. Locked rows (vr_exit, stop, voice_note) never change; fixed rows (travel,
    frame_shot, select, hold) are wired to how the shape moves. The page takes it live. Replies the row now and the
    file. stage_gesture_reset goes back to the engine's gesture.

    Args:
        intent: what the gesture means, e.g. answer_yes (stage_gestures lists the intents).
        shape: a hand shape (pinch, ok, pinch_middle, thumbs_up, thumbs_down, fist, open, gun, point, phone, peace,
            rock); default unchanged.
        hand: left, right, either, or both (both at once); default unchanged.
        hold_ms: milliseconds held before it acts, 0 to 10000; default unchanged.
        off: True switches the intent off, False back on; default unchanged. answer_yes and answer_no never go off.
        owner: "person" (default): the person's own map, following them into every scene; "scene": this scene's rows
            (world.json gestures), which the person's rows win over.
        scenes: the scenes folder, to work with no server running; default the running server's folder.
    """
    from . import gestures as gm
    d = _gesture_dir(scene, scenes)
    lay = gm.layers(d, scene)
    try:
        rows = gm.check_binding(lay, owner, intent, shape=shape, hand=hand, hold_ms=hold_ms, off=off)
    except ValueError as e:
        raise OpError(str(e))
    f = _gesture_save(d, scene, owner, rows)
    r, _ = gm.resolve({**lay, owner: rows})
    return f'{intent}: {gm.describe(r[intent])}{" (off)" if r[intent].get("off") else ""}, {owner} row, saved in {f}; ' + _gestures_now(scene)


def _gesture_save(d, scene, owner, rows):
    from . import gestures as gm
    if owner == 'person':
        return gm.save_person(rows)
    w = worldmod.load_world(d, scene)
    w['gestures'] = rows
    try:
        return worldmod.save_world(d, scene, w)
    except ValueError as e:
        raise OpError(str(e))


@op(mutates=True)
def stage_gesture_reset(scene: str, intent: str = None, owner: str = 'person', scenes: str = None) -> str:
    """Reset gestures toward the engine's: drops saved rows of one owner's map, so the rows under them stand (the
    scene's under the person's, the engine's under both). The person's map counts in every scene. The page takes it
    live. Replies what was reset and the file. stage_gesture_set binds one instead.

    Args:
        intent: the one intent to reset; default every intent the owner's map sets.
        owner: "person" (default): the person's own map; "scene": this scene's rows (world.json gestures).
        scenes: the scenes folder, to work with no server running; default the running server's folder.
    """
    from . import gestures as gm
    if owner not in gm.LAYERS:
        raise OpError(f'owner is one of {", ".join(gm.LAYERS)}')
    d = _gesture_dir(scene, scenes)
    rows = dict(gm.layers(d, scene)[owner])
    if intent is not None and intent not in rows:
        raise OpError(f'the {owner} rows do not set {intent}' + (f' (they set {", ".join(rows)})' if rows else ' (they set nothing)'))
    gone = [intent] if intent else list(rows)
    for k in gone:
        rows.pop(k)
    f = _gesture_save(d, scene, owner, rows)
    return f'{owner} rows: reset {", ".join(gone) or "nothing (none were set)"}; saved in {f}; ' + _gestures_now(scene)



@op(mutates=True)
def stage_face(scene: str, person: str, at: float = None, audio: str = None, take: str = None, start: float = 0.0,
               end: float = None, words=None, transcribe: bool = False, clear: bool = False, file: str = None,
               engine: str = 'auto', scenes: str = None) -> str:
    """Put a stretch of a voice recording on a person's mouth at a song time (lip sync): the mouth moves with the
    words while the song plays, on the take, Follow or rest pose the person shows, and in captures. The voice is
    audio= or take=, one of them. Words shape the mouth per sound (closed lips on M B P, a pucker on OO); with none,
    the jaw follows loudness only. The track is saved in <scene>/faces/ and listed in world.json faces (person ->
    [{file, at}]); a new track replaces the person's tracks it overlaps; an open page takes it now. The person's
    body needs mouth shapes (mhx export with morphs="mouth"); the page says face_unsupported when it has none.
    Replies with the track as text: a mouth shape letter and a jaw digit per 0.1 s (A closed, B teeth, C open, D
    wide, E round, F pucker, G lip under teeth, H L-tongue, X rest).

    Args:
        person: the scene's person whose mouth moves (world.json actors).
        at: the song second where start plays; needed unless clear=True.
        audio: a recording (a sung vocal stem is best; wav, or webm/ogg with ffmpeg).
        take: a take id instead of audio=: its own mic audio and the words said in it.
        start: where the stretch starts, seconds on the recording's clock (default 0).
        end: where it ends, on the recording's clock; default the end of the recording.
        words: [{word, start, end}] on the recording's clock, or a JSON file of them; default none (a take's own).
        transcribe: True asks the speech server for the words of the stretch; default False.
        clear: True removes the person's tracks (the files stay); default False.
        file: the track's file name in faces/, ending .json (default <person>_<at in ms>.json); with clear=, only it.
        engine: 'auto' (default): Rhubarb Lip Sync when on this machine (hears the shapes, any language, singing
            too), else the words; 'rhubarb' (fails without it); 'rhubarb_english' (slower, guided by words); 'words'.
        scenes: the scenes folder, to work with no server running; default the running server's folder.
    """
    from . import face, perform
    d = _scenes_dir(scenes) if scenes else Path(link.server_for(scene)['scenes'])
    w = worldmod.load_world(d, scene)
    faces = {k: list(v) for k, v in (w.get('faces') or {}).items()}
    mine = faces.get(person, [])
    if clear:
        keep = [e for e in mine if file and e['file'] != file]
        if len(keep) == len(mine):
            raise OpError(f'{person} has no {"track " + file if file else "mouth tracks"} in {scene} '
                          f'(tracks: {", ".join(e["file"] for e in mine) or "none"})')
        faces[person] = keep
        if not keep:
            faces.pop(person)
        w['faces'] = faces
        worldmod.save_world(d, scene, w)
        return f'removed {len(mine) - len(keep)} mouth track(s) of {person} in {scene}' + _face_reload(scene, faces)
    if person not in (w.get('actors') or {}):
        raise OpError(f'{person!r} is not a person of {scene} (world.json actors: {", ".join(sorted(w.get("actors") or {}))})')
    if at is None:
        raise OpError('at: the song second where the stretch starts playing')
    if bool(audio) == bool(take):
        raise OpError('give the voice as audio= (a recording) or take= (a take id), one of them')
    if take:
        td = d / scene / 'takes' / take
        v = json.loads((td / 'voice.json').read_text(encoding='utf-8')) if (td / 'voice.json').is_file() else {}
        src = td / v['file'] if v.get('file') else next(iter(sorted(td.glob('audio.*'))), None)
        if not src or not src.is_file():
            raise OpError(f'take {take!r} in {scene} has no audio (takes/{take}/audio.*)')
        if words is None and not transcribe:
            words = v.get('words')
    else:
        src = Path(audio)
        if not src.is_file():
            raise OpError(f'audio: no file {src}')
    words = _words_of(words)
    try:
        x = perform.pcm(src)
    except Exception as e:                                 # noqa: BLE001  (no ffmpeg, a broken file)
        raise OpError(f'could not read {src}: {e}')
    if transcribe:
        import io
        import soundfile as sf
        from .server import stt_words
        a, b = int(start * perform.SR), int((end if end is not None else len(x) / perform.SR) * perform.SR)
        buf = io.BytesIO()
        sf.write(buf, x[a:b], perform.SR, format='WAV')
        try:
            got = stt_words(buf.getvalue(), 'stretch.wav')
        except Exception as e:                             # noqa: BLE001  (no speech server)
            raise OpError(f'transcribe: the speech server did not answer ({e}); pass words= instead')
        if got.get('words') is None:
            raise OpError('transcribe: the speech server gave no word times; pass words= instead')
        v = perform.voiced(x[a:b])
        words = [dict(ww, start=ww['start'] + start, end=ww['end'] + start)
                 for ww in perform.snap_words(got['words'], v)]
    try:
        tr = face.track(src, words, start=start, end=end, x=x, engine=engine)
    except ValueError as e:
        raise OpError(str(e))
    name = file or f'{person}_{int(round(at * 1000))}.json'
    if not name.endswith('.json') or '/' in name or '\\' in name:
        raise OpError('file: a plain name ending in .json (it goes in the scene\'s faces/ folder)')
    tr['source'].update(audio=src.name, take=take)
    fd = d / scene / 'faces'
    fd.mkdir(exist_ok=True)
    face.write(tr, fd / name)
    span = (at, at + tr['seconds'])
    gone = [e['file'] for e in mine if e['file'] == name or (e['at'] < span[1] and e['at'] + e.get('seconds', 0) > span[0])]
    faces[person] = sorted([e for e in mine if e['file'] not in gone] +
                           [{'file': name, 'at': round(at, 3), 'seconds': tr['seconds'], 'from': src.name,
                             'start': tr['start']}], key=lambda e: e['at'])
    w['faces'] = faces
    try:
        worldmod.save_world(d, scene, w)
    except ValueError as e:
        raise OpError(str(e))
    said = ' '.join(str(x['word']).strip() for x in words or [] if start <= float(x['start']) < start + tr['seconds'])
    replaced = [g for g in gone if g != name]
    return (f"{person}'s mouth: {tr['seconds']} s of {src.name} from {tr['start']} s, at song {at} s, "
            f"{_face_from(tr['source'])}"
            f"{'; said: ' + said[:200] if said else ''}{'; replaced ' + ', '.join(replaced) if replaced else ''}; "
            f"saved faces/{name}" + _face_reload(scene, faces) + '\n' + face.readout(tr))


def _face_from(src):
    eng, n = src.get('engine'), src.get('words')
    out = {'rhubarb': 'shapes heard by Rhubarb', 'rhubarb_english': 'shapes heard by Rhubarb (English, guided by '
           f'{n} words)', 'words': f"from {n} words ({src.get('phonemes')})"}.get(eng, 'from loudness only (no words)')
    return out + (f" (Rhubarb did not run: {src['rhubarb_error']})" if src.get('rhubarb_error') else '')


def _face_reload(scene, faces):
    try:
        link.page_cmd(scene, 'face_reload', {'faces': faces}, timeout=8)
        return '; the page has it'
    except Exception:                                      # noqa: BLE001  (no page open)
        return '; the page takes it at its next load'


def _rest_now(scene, person):
    """Re-pose a resting person on the open page (best effort: no page, no harm; it applies at the next load)."""
    try:
        from .link import page_cmd
        page_cmd(scene, 'actor_rest', {'person': person}, timeout=8)
        return '; the page shows it now'
    except Exception:                                      # noqa: BLE001  (no page open, or an older page)
        return '; the page shows it at its next load'


NOT_IN_BATCH = {'stage_batch', 'stage_start', 'stage_stop', 'stage_restart', 'stage_listen', 'stage_busy', 'stage_scene_export',
                'stage_scene_new', 'stage_scene_go'}


@op(mutates=True)
def stage_batch(scene: str, ops: list, stop_on_error: bool = True) -> str:
    """Run many stage ops in one call, in order, on one scene (each op's scene is implied). Reach for it for several
    changes at once, to save round trips and land page changes in the same frame; one op alone is just that op.
    Ops that are page commands go to the page together as one command and run back to back there (the ones that
    answer at once land in the same frame); an op that runs here (stage_world, stage_events, stage_performance, ...)
    first sends the page commands before it, so the order holds. On a stop, the scene folder's top-level .json files
    that the ops here changed (world.json and the like) go back to what they were; takes, performances and voice
    files are not put back, and what the page already did stays (the page cannot roll back; the reply says what
    ran). Not in a batch: stage_batch, stage_start, stage_stop, stage_restart, stage_listen, stage_busy,
    stage_scene_export, stage_scene_new, stage_scene_go. Replies one line per op: [i] op: its answer.

    Args:
        ops: a list of {"op": "stage_...", ...its arguments}, e.g. [{"op": "stage_follow_anchor", "person": ...,
            "joint": "hips", "to": "stool_3"}, {"op": "stage_perform", "action": "mark", "label": "legs"}].
        stop_on_error: True (default): the first failure stops the batch and puts files back (see above);
            False runs every op and reports each failure on its line.
    """
    import inspect
    from ..api import OPS
    if not isinstance(ops, list) or not ops:
        raise OpError('ops is a list of {"op": "stage_...", ...fields}')
    specs = []
    for i, spec in enumerate(ops):
        name = spec.get('op') if isinstance(spec, dict) else None
        if not name or not name.startswith('stage_') or name not in OPS:
            raise OpError(f'op #{i}: {name!r} is not a stage op (stage_* only)')
        if name in NOT_IN_BATCH:
            raise OpError(f'op #{i}: {name} cannot be in a batch; call it on its own')
        kw = {k: v for k, v in spec.items() if k != 'op'}
        if 'scene' in inspect.signature(OPS[name]).parameters:
            if kw.get('scene', scene) != scene:
                raise OpError(f'op #{i}: a batch drives one scene ({scene!r}); it asked for {kw["scene"]!r}')
            kw['scene'] = scene
        on_page = OPS[name].__module__.endswith('ops_page') or name == 'stage_cmd'
        specs.append((i, name, kw, on_page))
    sdir = Path(link.server_for(scene)['scenes']) / scene
    changed = {}                                   # file -> its bytes before the batch, for files the ops here changed
    out, queued = [], []
    failed = None

    def flush():
        nonlocal failed
        cmds, t = link.collected()
        if not cmds:
            return
        link.done_collecting()
        try:
            e = link.send(scene, 'batch', {'cmds': cmds, 'stop_on_error': stop_on_error}, timeout=t + 30)
        finally:
            link.collecting(scene)
        if e.get('ok') is False:
            raise OpError(f'the page refused the batch: {e.get("error")}')
        res = e.get('result') or []
        for (i, name), r in zip(queued, res):
            try:
                out.append(f'[{i}] {name}: ' + link.reply(r.get('type'), r))
            except OpError as err:
                out.append(f'[{i}] {name}: ERROR {err}')
                failed = failed or (i, name)
        for i, name in queued[len(res):]:
            out.append(f'[{i}] {name}: not run (an op before it failed)')
        queued.clear()

    link.collecting(scene)
    try:
        for i, name, kw, on_page in specs:
            if not on_page:
                flush()
            if failed and stop_on_error:
                break
            before = None if on_page else {f: f.read_bytes() for f in sdir.glob('*.json')}

            def note_changes():                        # a file this op changed here, failed or not
                for f in set(before) | set(sdir.glob('*.json')):
                    if f not in changed and (not f.exists() or f.read_bytes() != before.get(f)):
                        changed[f] = before.get(f)    # None: the op made it
            try:
                r = OPS[name](**kw)
            except Exception as err:                   # any failure rolls back, not only OpError
                if before is not None:
                    note_changes()
                if not isinstance(err, OpError):
                    err = f'{type(err).__name__}: {err}'
                if stop_on_error:                  # nothing queued after the last send has run: it does not run now
                    out.extend(f'[{j}] {n}: not run (an op after it failed first)' for j, n in queued)
                    queued.clear()
                    link.collected()
                out.append(f'[{i}] {name}: ERROR {err}')
                failed = failed or (i, name)
                continue
            if on_page:
                queued.append((i, name))
                continue
            queued.extend((i, f'{name} (page)') for _ in range(link.pending() or 0))   # page commands it sent
            note_changes()
            out.append(f'[{i}] {name}: {r}')
        if not (failed and stop_on_error):
            flush()
    finally:
        link.done_collecting()
    if failed and stop_on_error:
        for f, b in changed.items():                   # back to before the batch (a file it made goes again)
            if b is None:
                f.unlink(missing_ok=True)
            else:
                f.write_bytes(b)
        raise OpError('\n'.join(sorted(out, key=_batch_index)) + f'\nop #{failed[0]} ({failed[1]}) failed; the batch stopped there.'
                      + (f' Put back: {", ".join(f.name for f in changed)}.' if changed else ''))
    return '\n'.join(sorted(out, key=_batch_index))


def _batch_index(line):
    return int(line[1:line.index(']')])


@op(mutates=True)
def stage_capture(scene: str, t0: float, t1: float, camera: str = None, shot: str = None, cameras: str = None,
                  path: dict = None, view: dict = None, fps: int = 30, size: list = None, clock_at: float = None,
                  clock: bool = True, setup: list = None, audio: str = None, video: bool = True,
                  keep_frames: bool = False, sets: bool = True, scenes: str = None, name: str = None) -> str:
    """Render the stage to video on the PC, frame-locked: frame n shows the song at t0 + n / fps (takes and loops, keyed
    objects, tree growth, lights and behaviours all at that time), however long a frame takes to draw; nothing drops.
    Runs in the background with no headset and without touching the stage the person uses (its own server and a
    headless browser; nothing it does is saved to the scene or reaches the live link), on the GPU slot. Replies at
    once with the job id, frame count and folder; stage_capture_status(scene, job) follows it. Reach for it for
    footage of the room; stage_view_snapshot grabs one still of the open page, stage_on_air feeds a camera to a
    screen in the room. Give one camera: camera=, shot=, path= or view=, all in Blender coordinates (metres, Z up),
    lens in mm on a 36 mm sensor; "vfov" (degrees) in path or view overrides the lens.
    The stage clock is set to clock_at + (song t - t0) every frame. Setup commands are per-shot overrides; the scene
    files are not changed. Every load set is in the shot unless sets=False (setup can unload one: {"type":
    "load_set", "name": ..., "loaded": false}). A setup command with "at_song": <song seconds> waits for that frame
    and runs just before it is drawn, e.g. {"type": "behaviour_run", "object": "light_switch", "at_song": 255.0}
    (one at or before t0 runs at frame 0). {"type": "screen_key", "material": "screen", "color": "#00ff00"}
    (captures only) draws a material flat and unlit in a key colour so a comp in post finds what covers it exactly
    ("object": instead of "material": that object's one material; default material "screen"); "color": "off" puts
    it back, e.g. timed with at_song. Out: <scene>/captures/<job>/capture.mp4 (H.264, 4:2:0), frames/f_00000.png
    with keep_frames (or video=False).

    Args:
        t0: the song second of the first frame (0 or more).
        t1: the song second where the capture ends (after t0).
        camera: a camera object in the scene (keyed ones fly their keys on the stage clock).
        shot: a story path's id in cameras.json (keys evenly spaced, eased in and out over its seconds from t0).
        cameras: the cameras.json file, with shot=.
        path: {"keys": [{"pos", "look", "lens"}], "seconds", "at"?, "vfov"?}: a camera path inline.
        view: {"pos", "fwd", "up"?, "vfov"?}: a fixed camera.
        fps: frames per second, 1 to 120 (default 30).
        size: [width, height] in even pixels, 16 to 4096 (default [1920, 1080]; [1440, 1080] for 4:3).
        clock_at: the stage clock at t0 (default t0).
        clock: True (default) sets the stage clock every frame; False leaves it alone.
        setup: live commands run once before the first frame, e.g. [{"type": "sky", "mode": "night"}] (see above).
        audio: the song file, cut to t0..t1 under the video; default silent.
        video: True (default) encodes capture.mp4; False keeps the frames only.
        keep_frames: True keeps the PNG frames beside the video; default False.
        sets: True (default) shows every load set; False keeps the scene's unloaded sets out.
        scenes: the scenes folder, to capture with no server running; default the running server's folder.
        name: the job id (letters, digits, _ and -); default a time stamp. Refused when it exists.
    """
    import re
    import uuid
    d = (Path(scenes).resolve() / scene) if scenes else _scene_dir(scene)
    if not (d / 'scene.glb').is_file():
        raise OpError(f'no scene {scene!r} in {d.parent}')
    if not t1 > t0 >= 0:
        raise OpError('t0 and t1 are song seconds with t1 > t0 >= 0')
    size = list(size or [1920, 1080])
    if len(size) != 2 or not all(isinstance(v, int) and 16 <= v <= 4096 for v in size) or any(v % 2 for v in size):
        raise OpError('size is [width, height] in even pixels, 16 to 4096')
    if not 1 <= int(fps) <= 120:
        raise OpError('fps is 1 to 120')
    given = [k for k, v in (('camera', camera), ('shot', shot), ('path', path), ('view', view)) if v]
    if len(given) != 1:
        raise OpError('give one camera: camera=, shot= (with cameras=), path= or view=' + (f' (got {given})' if given else ''))
    if camera:
        cam = {'object': camera}
    elif shot:
        if not cameras or not Path(cameras).is_file():
            raise OpError('shot= needs cameras= (the cameras.json file)')
        shots = json.loads(Path(cameras).read_text(encoding='utf-8')).get('shots', [])
        s = next((x for x in shots if x.get('id') == shot), None)
        if not s:
            raise OpError(f'no shot {shot!r} in {cameras}; shots: {", ".join(x.get("id", "?") for x in shots)}')
        cam = {'path': {'keys': s['keys'], 'seconds': float(s['seconds']), 'at': float(t0)}}
    elif path:
        if not path.get('keys') or not path.get('seconds'):
            raise OpError('path is {"keys": [{"pos", "look", "lens"}, ...], "seconds", "at"?}')
        cam = {'path': {'at': float(t0), **path}}
        if path.get('vfov'):
            cam['vfov'] = path['vfov']
    else:
        if not view.get('pos') or not view.get('fwd'):
            raise OpError('view is {"pos": [x, y, z], "fwd": [x, y, z], "up"?, "vfov"?} in Blender coordinates')
        cam = {k: view[k] for k in ('pos', 'fwd', 'up', 'vfov') if view.get(k) is not None}
    if audio and not Path(audio).is_file():
        raise OpError(f'no audio file {audio}')
    for c in setup or []:
        if not isinstance(c, dict) or not c.get('type'):
            raise OpError('setup is a list of live commands: {"type": "actor_play", ...}')
        if c.get('at_song') is not None:
            if isinstance(c['at_song'], bool) or not isinstance(c['at_song'], (int, float)):
                raise OpError(f'setup {c["type"]}: at_song is song seconds (got {c["at_song"]!r})')
            if c['at_song'] >= t1:
                raise OpError(f'setup {c["type"]}: at_song {c["at_song"]:g} is after the shot ({t0:g} to {t1:g} s), so it would never run')
        if c['type'] == 'screen_key':
            col = c.get('color', '#00ff00')
            if not (col == 'off' or (isinstance(col, str) and re.match(r'^#[0-9A-Fa-f]{6}$', col))):
                raise OpError(f'screen_key color is "#rrggbb" or "off" (got {col!r})')
    job_id = name or time.strftime('%Y%m%d_%H%M%S_') + uuid.uuid4().hex[:4]
    if not re.match(r'^[A-Za-z0-9_\-]+$', job_id):
        raise OpError('name: letters, digits, _ and - only')
    jd = d / 'captures' / job_id
    if jd.exists():
        raise OpError(f'a capture {job_id!r} is already there ({jd}); pass another name')
    from . import capture
    if not capture.browser():
        raise OpError("no Edge or Chrome to draw with (config_set('browser', <path to one>))")
    if video and not capture.ffmpeg():
        raise OpError("no ffmpeg (on PATH, or config_set('ffmpeg', <path>)); or video=False with keep_frames")
    jd.mkdir(parents=True)
    job = {'id': job_id, 'scene': scene, 'scenes': str(d.parent), 't0': float(t0), 't1': float(t1), 'fps': int(fps),
           'size': size, 'camera': cam, 'clock': bool(clock), 'clock_at': float(t0 if clock_at is None else clock_at),
           'setup': setup or [], 'audio': str(Path(audio).resolve()) if audio else None, 'video': bool(video),
           'keep_frames': bool(keep_frames or not video), 'sets': bool(sets), 'made': time.strftime('%Y-%m-%d %H:%M:%S')}
    capture.write_json(jd / 'job.json', job)
    capture.write_json(jd / 'status.json', {'job': job_id, 'scene': scene, 'state': 'starting'})
    env = {**os.environ, 'PYTHONPATH': str(Path(__file__).resolve().parents[2]) + os.pathsep + os.environ.get('PYTHONPATH', '')}
    flags = (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS) if os.name == 'nt' else 0
    subprocess.Popen([sys.executable, '-m', 'ismail.stage.capture', str(jd / 'job.json')], env=env,
                     stdout=open(jd / 'worker.txt', 'w'), stderr=subprocess.STDOUT, creationflags=flags,
                     start_new_session=os.name != 'nt')
    frames = int(round((t1 - t0) * fps))
    return (f'capture {job_id}: {scene}, song {t0:g} to {t1:g} s, {frames} frames at {fps} fps, {size[0]}x{size[1]}; '
            f'started in the background (stage_capture_status(scene={scene!r}, job={job_id!r})). Out: {jd}')


@op()
def stage_capture_status(scene: str, job: str = None, scenes: str = None) -> str:
    """Show where a background capture (stage_capture) is, from its status file; reads only and does not wait. With
    job=, its status as JSON: state (waiting for the GPU, loading the room, rendering, done, failed), frames drawn of
    all, frames a second, time left, the video when done and the page's errors.

    Args:
        job: the capture's job id (stage_capture replies it); default a line each for the scene's 10 newest captures.
        scenes: the scenes folder, to look with no server running; default the running server's folder.
    """
    d = ((Path(scenes).resolve() / scene) if scenes else _scene_dir(scene)) / 'captures'
    if not job:
        js = sorted(d.glob('*/status.json'), key=lambda p: p.stat().st_mtime, reverse=True)[:10]
        if not js:
            return f'no captures in {d}'
        return '\n'.join(_capture_line(json.loads(p.read_text(encoding='utf-8'))) for p in js)
    f = d / job / 'status.json'
    if not f.is_file():
        raise OpError(f'no capture {job!r} in {d}')
    return json.dumps(json.loads(f.read_text(encoding='utf-8')), indent=1)


def _capture_line(s):
    bits = [s.get('job', '?'), s.get('state', '?'), f"{s.get('frame', 0)}/{s.get('frames', '?')} frames"]
    if s.get('eta_s') is not None and s.get('state') == 'rendering':
        bits.append(f"about {s['eta_s']} s left")
    if s.get('video'):
        bits.append(s['video'])
    if s.get('error'):
        bits.append('error: ' + str(s['error'])[:200])
    return ', '.join(bits)
