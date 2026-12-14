"""The page's commands as ismail ops, one per command the stage page runs (generated from the Crossroads stubs,
songs/crossroads/video/vr/ops_draft.py, 2026-10-04; the docstrings are theirs, checked against the page code).

Each op queues the command on the stage server's live link for `scene`, waits for the page's cmd_done, and replies
with what the page answered (positions in Blender metres, z up). A page that is not showing the scene, or a command
the page refuses, raises OpError with the next step. Coordinates on the wire are Blender world space.
"""
import json
import time

from ..api import OpError, op
from .. import guards
from .link import page_cmd


@op(mutates=True)
def stage_object_set(scene: str, object: str, location: list = None, offset: list = None, quaternion: list = None,
               scale: list = None, trial: bool = False) -> str:
    """Move, turn or scale one object on the open page as one undoable edit (page command: set), saved to edits.json,
    which the build reads. Reach for it to place a thing exactly; stage_object_drop sets it down on what is below,
    stage_keys_set moves it over time, stage_edit_undo takes the edit back. Each call is a new edit of the fields it
    gives (at least one of location, offset, quaternion, scale). Errors: no object of that name (matched by exact name,
    then case insensitive). Replies with the page's JSON {object, location, quaternion, scale} (the transform after the
    edit), plus trial: true after a trial move. Emits: transform_end (via claude).

    Args:
        object: the object's name.
        location: the new Blender world position [x, y, z], metres, z up; None keeps it.
        offset: [x, y, z] metres added to location, or to where the object is now when location is None.
        quaternion: the new world rotation [w, x, y, z]; None keeps it.
        scale: the new scale [x, y, z]; ignored for aimed objects (cameras and lights that track a target).
        trial: True for a test move that never saves: edits.json keeps where it was before the first trial move until it
            is edited for real (by hand, or a set without trial).
    """
    return page_cmd(scene, 'set', {'object': object, 'location': location, 'offset': offset, 'quaternion': quaternion, 'scale': scale,
                                   'trial': trial or None}, timeout=30)


@op(mutates=True)
def stage_object_select(scene: str, object: str = None) -> str:
    """Select one object on the page, or clear the selection when object is None (page command: select). Changes the
    selection only, not the scene. In VR, selecting a movable thing opens its action menu beside the person (Move, Take,
    Key, Pin, Drop, and so on: actions.js), which is a panel. stage_object_deselect is the same as object=None;
    stage_view_focus frames the object on the desktop instead. Replies with the page's JSON description of the object
    {object, object_type, group, is_group, children, path}, or {selected: null}. Emits: select (or deselect), and in VR
    panel_shown for the menu.

    Args:
        object: the object or group name; None clears the selection.
    """
    return page_cmd(scene, 'select', {'object': object}, timeout=30)


@op(mutates=True)
def stage_object_deselect(scene: str) -> str:
    """Clear the selection on the page (page command: deselect), the same as stage_object_select(object=None). In VR
    this also closes the open action menu and locks again a thing unlocked with Move. Changes nothing in the scene.
    Replies with the page's JSON {selected: null}. Emits: deselect (only when something was selected), panel_closed (in
    VR, when its menu was open)."""
    return page_cmd(scene, 'deselect', {}, timeout=30)


@op(mutates=True)
def stage_object_highlight(scene: str, objects: list, color: str = '#38bdf8', seconds: float = 6) -> str:
    """Put a pulsing box outline, drawn over everything, around each named object or group on the page (page command:
    highlight). Only marks things for the eye; the scene does not change. A highlight already on an object is replaced.
    Reach for it to show the person which thing you mean; stage_marker_set pins a point instead, stage_markers_clear()
    with no ids removes every highlight. Errors: any name not found. Replies with the page's JSON {objects, seconds}
    (seconds null when it stays). Emits: nothing.

    Args:
        objects: the object or group names to outline, a list.
        color: the outline colour, a CSS colour.
        seconds: how long it pulses; 0 keeps it until stage_markers_clear.
    """
    return page_cmd(scene, 'highlight', {'objects': objects, 'color': color, 'seconds': seconds}, timeout=30)


@op(mutates=True)
def stage_object_drop(scene: str, object: str) -> str:
    """Set an object down: stand it back up (its tilt as Blender had it, heading kept) and let it fall under gravity
    onto the highest surface under its footprint, as one undoable edit (page command: drop). Reach for it to set a thing
    down on a table or the floor; stage_object_set puts it exactly where you say. The reply comes before the fall
    animation ends. Lights, aimed objects and big building parts do not drop, and nothing under it means no drop: both
    give onto_y_up null and no error. Replies with the page's JSON {object, onto_y_up} (the landing height, three Y =
    Blender Z, metres). Emits: transform_end once it lands (via claude).

    Args:
        object: the object's name.
    """
    return page_cmd(scene, 'drop', {'object': object}, timeout=30)


@op(mutates=True)
def stage_marker_set(scene: str, marker_id: str, position: list, label: str = '', color: str = '#d97757') -> str:
    """Put a pin (ball and stem, drawn on top) with an HTML label at a Blender position on the page (page command:
    marker). A pointer for the eye only: kept in the page's memory, never saved, never seen by the Blender cameras. The
    same marker_id moves and relabels that pin; a new id adds one. The label is drawn only on the desktop (hidden in
    look-through and in VR). Reach for it to point at a spot for now; stage_waypoint_set leaves a saved note the person
    sees in VR, stage_object_highlight outlines a whole object. A label naming a private term is refused. Replies with
    the page's JSON {id}. Emits: nothing.

    Args:
        marker_id: your id for the pin.
        position: where, [x, y, z] Blender world metres.
        label: the text beside the pin (desktop only); '' for none.
        color: the pin's CSS colour.
    """
    return page_cmd(scene, 'marker', {'marker_id': marker_id, 'position': position, 'label': label, 'color': color}, timeout=30)


@op(mutates=True)
def stage_markers_clear(scene: str, ids: list = None) -> str:
    """Remove markers from the page (page command: clear_markers): only the ids given, or with none every marker AND
    every highlight (stage_object_highlight). Replies with the page's JSON {cleared} (the number of markers removed).
    Emits: nothing.

    Args:
        ids: the marker ids (stage_marker_set's marker_id) to remove; None removes every marker and every highlight.
    """
    return page_cmd(scene, 'clear_markers', {'ids': ids}, timeout=30)


@op(mutates=True)
def stage_edit_undo(scene: str) -> str:
    """Undo the last edit on the page (an object move or drop, a light, a material), whoever made it, the person or an
    agent (page command: undo). One edit per call; call again to go further back. Reach for it to take back a move just
    made; stage_object_set(trial=True) makes a test move that never saves in the first place. Replies with the page's
    JSON {undone, undo_depth} (undone false when there was nothing to undo). Emits: undo {objects, lights, materials,
    depth} when there was something to undo."""
    return page_cmd(scene, 'undo', {}, timeout=30)


@op(mutates=True)
def stage_person_goto(scene: str, position: list, target: list, seconds: float = 1.2) -> str:
    """Move the person to a position, facing a target (page command: goto). Desktop: the view camera flies there in
    `seconds` (walk mode is turned off first). VR: the person is placed at once, standing on the floor below position (a
    floor found from 30 cm above it), turned so they face target (yaw only), with a whoosh. Moves only the person, not
    the scene; the op waits for the flight. Reach for it to show them a spot; stage_waypoint_go goes to a saved pin,
    stage_camera_goto looks through a camera, stage_view_focus frames an object. Errors: position or target missing.
    Replies with the page's JSON {arrived} on the desktop, {arrived, xr: true, floor} in VR (floor is three Y = Blender
    Z, null when no floor was found). Emits: mode (desktop, when walk was on).

    Args:
        position: where to put them, [x, y, z] Blender world metres (in VR, the floor below it).
        target: the point they face, [x, y, z] Blender world metres.
        seconds: the desktop flight time; ignored in VR.
    """
    return page_cmd(scene, 'goto', {'position': position, 'target': target, 'seconds': seconds}, timeout=((60 if seconds is None else seconds) + 30))


@op(mutates=True)
def stage_camera_goto(scene: str, camera: str, seconds: float = 1.2) -> str:
    """Move the desktop view to a Blender camera in a short flight and look through it (page command: goto_camera).
    Desktop only; changes the view, not the scene, and the op waits for the flight. Reach for it to see a camera's shot;
    stage_view_look_through switches without the flight (and back with camera None). Errors: in VR ("not in XR"), no
    such object, or the object is not a CAMERA. Replies with the page's JSON {arrived, camera}. Emits: mode
    (look-through), and mode first when walk was on.

    Args:
        camera: the camera object's name.
        seconds: the flight time.
    """
    return page_cmd(scene, 'goto_camera', {'camera': camera, 'seconds': seconds}, timeout=((60 if seconds is None else seconds) + 30))


@op(mutates=True)
def stage_view_focus(scene: str, object: str, seconds: float = 1.0) -> str:
    """Fit an object in the desktop view: fly to frame its bounds, keeping the viewing direction, never from below the
    floor (page command: focus). Desktop only; changes the view, not the scene. Reach for it to look at one thing;
    stage_camera_goto looks through a camera, stage_person_goto flies to a point. Errors: in VR, no such object. Replies
    with the page's JSON {arrived, object, object_type, group, is_group, children, path}. Emits: focus.

    Args:
        object: the object or group name.
        seconds: the flight time.
    """
    return page_cmd(scene, 'focus', {'object': object, 'seconds': seconds}, timeout=30)


@op(mutates=True)
def stage_view_walk(scene: str, on: bool) -> str:
    """Turn desktop walk mode (eye height over the floor, WASD, mouse look) on or off (page command: walk). Desktop
    only; changes how the view moves, not the scene. Errors: in VR. Replies with the page's JSON {mode} (orbit, walk or
    look-through). Emits: mode.

    Args:
        on: True walks, False ends walk mode.
    """
    return page_cmd(scene, 'walk', {'on': on}, timeout=30)


@op(mutates=True)
def stage_view_look_through(scene: str, camera: str = None) -> str:
    """Look through a Blender camera on the desktop, or go back to the editor view when camera is None (page command:
    look_through). Changes the view, not the scene. Reach for it to switch views; stage_camera_goto flies there first,
    stage_view_snapshot then saves the 16:9 frame. Errors: no object of that name, or an object that is not a camera.
    Replies with the page's JSON {mode, camera}. Emits: mode.

    Args:
        camera: the camera object's name; None returns to the editor view.
    """
    return page_cmd(scene, 'look_through', {'camera': camera}, timeout=30)


@op(mutates=False)
def stage_view_snapshot(scene: str) -> str:
    """Save a PNG of what the person sees now to scenes/<scene>/snapshots/ (page command: snapshot), one new file a
    call; nothing in the scene changes. Desktop: the screen (the 16:9 frame when looking through a camera), tag = camera
    name or 'editor'. VR: what the left eye sees, 1024 px square, tag 'eye'. Reach for it for one still;
    stage_view_eyecam records a timelapse of the eye, stage_gallery_add shows a picture to the person. Errors: desktop
    view with no size (hidden or minimised tab). Replies with JSON {path} on the desktop (the server's reply) and {path,
    eye, frame, canvas, pose} in VR (canvas is a browser object and does not survive JSON; pose is unset for an eye
    shot). Emits: nothing."""
    return page_cmd(scene, 'snapshot', {}, timeout=30)


@op(mutates=False)
def stage_view_eyecam(scene: str, fps: float = 1, seconds: float = 10) -> str:
    """Record a timelapse of the left eye in VR, one PNG per frame, up to 600 frames (page command: eyecam). Writes
    files only. It blocks the page's command queue while it runs, and the op waits until it ends. Outside VR it records
    nothing and replies frames 0 (no error). Reach for it to watch what the person sees over time; stage_view_snapshot
    takes one frame. Replies with the page's JSON {frames, first, last} (paths). Emits: nothing.

    Args:
        fps: frames a second; 0 is read as 1.
        seconds: how long to record; fps x seconds frames, at most 600.
    """
    return page_cmd(scene, 'eyecam', {'fps': fps, 'seconds': seconds}, timeout=((60 if seconds is None else seconds) + 30))


@op(mutates=True)
def stage_say(scene: str, text: str, seconds: float = 8, voice: bool = False, voice_name: str = None,
              sender: str = None, aloud: bool = False) -> str:
    """Tell the person something: a caption, and in VR also a spoken line (page command: say). Desktop: a caption, one
    at a time, queued, shown only while the tab is visible. VR (or voice=True on the desktop): spoken by Kokoro too, and
    shown for min(120, 25 + 0.8 x words) seconds as a caption panel that rides with them. Each call adds a line; the op
    replies at once, without waiting for the speech. Reach for it to inform; stage_ask waits for a yes or no,
    stage_panel_show offers buttons. A line that waited 20 s or more in the queue is captioned, not spoken; 60 s or
    more, no VR panel either. While the person performs (someone follows them) the line is shown, not spoken, since it
    would be in the recording (the reply says held: ...). Text naming a private term is refused. Replies with the page's
    JSON {captions_ahead}, plus {spoken: false, stale_s} for a stale line. Emits: voice_spoken, voice_hushed (the person
    started a voice note mid-line), voice_dropped, voice_error, and in VR panel_shown and panel_closed.

    Args:
        text: the line to show and speak.
        seconds: how long the desktop caption stays (at least 1).
        voice: True speaks it on the desktop too (VR always speaks).
        voice_name: the Kokoro voice; None takes the server default, af_heart.
        sender: your name as the person should see it (e.g. "crossroads film"): the caption and its VR card show it in
            that name's colour, on that name's side of their body.
        aloud: True speaks it even while the person performs (an answer they asked for).
    """
    return page_cmd(scene, 'say', {'text': text, 'seconds': seconds, 'voice': voice, 'voice_name': voice_name, 'from': sender,
                                   'aloud': aloud or None}, timeout=30)


@op(mutates=True)
def stage_ask(scene: str, text: str, seconds: float = 60, sender: str = None, override_grant: str = None) -> str:
    """Ask the person a yes/no question out loud and wait for a RIGHT thumbs up (yes) or down (no) held 400 ms (page
    command: ask). Use it for every sign-off in the headset (a reload, a re-export). Only answerable in VR (the thumbs
    are hand gestures). The op waits until answered or `seconds` pass; other page commands go on meanwhile. While it
    waits, the question shows over the person's right hand (the hand that answers) with what up and down mean. Reach for
    it for one yes/no; stage_panel_show offers more answers, stage_say only informs. A second ask while one is open
    raises (already asking). Refused when a standing grant already answers it (~/.ismail/standing_grants.json): act on
    the grant and say what you did. Text naming a private term is refused. Replies with the page's JSON {question,
    answer: yes | no | 'no answer', seconds}. Emits: answer, voice_spoken, voice_error.

    Args:
        text: the question, spoken and shown.
        seconds: how long to wait for an answer before 'no answer'.
        sender: your name as the person knows it, shown with the question.
        override_grant: why a standing grant that covers this question does not fit; asks anyway and logs the reason.
    """
    guards.check_private(text, where='the stage')     # first, so an override is never logged for text that cannot go
    g = guards.check_grant(text, True, override_grant, 'stage_ask', sender)
    return guards.with_note(page_cmd(scene, 'ask', {'text': text, 'seconds': seconds, 'from': sender},
                                     timeout=((60 if seconds is None else seconds) + 30)), g)


@op(mutates=True)
def stage_voice_ack(scene: str) -> str:
    """Play a recorded "got it" in the headset at once, so the person knows their voice note arrived (page command:
    ack). Plays only if the command is under 10 s old (by its server time), and not over a line already playing; changes
    nothing else. Reach for it the moment a voice note comes in; stage_say answers in words. Replies with the page's
    JSON {played}. Emits: nothing."""
    return page_cmd(scene, 'ack', {}, timeout=30)


@op(mutates=True)
def stage_voice_note(scene: str, action: str = 'start') -> str:
    """Open or close the headset mic for a voice note, as the phone gesture does (page command: voice_rec). A note
    records up to 90 s; on stop it is uploaded and transcribed on the laptop, and its text arrives as voice_message
    (stage_listen hears it). Reach for it to take a note for the person; stage_perform handles the mic during a
    performance. Raises when the page has no mic permission (no mic). Replies with the page's JSON {recording: true} |
    {already: true} on start, {sent, seconds} | {dropped: true} | {recording: false} on stop. Emits: voice_note_start,
    voice_note_dropped, voice_error; the server then emits voice_in and voice_message (the transcript).

    Args:
        action: 'start' or 'stop' (anything but 'stop' starts).
    """
    return page_cmd(scene, 'voice_rec', {'action': action}, timeout=30)


@op(mutates=True)
def stage_panel_show(scene: str, panel_id: str = None, title: str = '', text: str = '', image: str = None,
               buttons: list = None, width: float = None, seconds: float = None, quiet: bool = False,
               wait: bool = None, near: list = None, anchor: str = 'world', side: str = None,
               sender: str = None, override_grant: str = None) -> str:
    """Open a panel in VR with a title, text, an image and buttons, and by default wait for the person's answer (page
    command: panel). Reach for it for a question with several answers or a message to read; stage_ask is a spoken
    yes/no, stage_say a caption, stage_cue_set opens a panel later, when they do something. It never opens while they
    are talking (a note recording, the phone gesture, 3 s after a note): it waits, and emits panel_held. The person
    answers by poking a button, pointing and pinching, or a right thumbs up / down held 450 ms (first / last button);
    the X closes it. While it waits for an answer it BLOCKS the page's command queue; the op gives up after seconds +
    120 s (180 s with no seconds). A yes/no panel (its buttons are yes and no words) whose title or text a standing
    grant covers is refused: act on the grant and say what you did. Text naming a private term is refused. Replies with
    the page's JSON {id, answer, via, seconds}, {id, answer: null, why} when closed unanswered, or {id, shown: true}
    with wait=False. Emits: panel_shown, panel_answer, panel_closed.

    Args:
        panel_id: the panel's id; the same id replaces an open panel; None makes a new one.
        title: the heading.
        text: the body text.
        image: an image URL the page can load, shown in the panel.
        buttons: the answers, a list of labels; None for no buttons.
        width: the panel's width in metres; None: 0.56 (world) or 0.42 (body).
        seconds: close it by itself after this many seconds; None keeps it until answered or closed.
        quiet: True skips the chime.
        wait: True waits for the answer, False replies at once; None: True for a world panel, False for a body panel.
        near: used by the page's own modules as a three.js vector; from here (a JSON list has no x/y/z) it is unclear:
            do not rely on it.
        anchor: 'world' fixes it 0.7 m in front of the person (a note about a place); 'body' rides with them just out of
            view, so they turn their head to read it (a message).
        side: for a body panel, 'right' or 'left' of where their body faces; None: the sender's side.
        sender: your name as the person should see it (e.g. "crossroads film"): a chip and border in that name's colour,
            and a body panel on its side.
        override_grant: why a standing grant that covers this yes/no does not fit; shows it anyway and logs the reason.
    """
    if anchor not in ('world', 'body') or side not in (None, 'right', 'left'):
        raise OpError(f"anchor is 'world' or 'body' and side 'right' or 'left' (got {anchor!r}, {side!r})")
    guards.check_private(title, text, buttons, where='the stage')
    g = guards.check_grant([title, text], guards.is_yes_no(buttons, None, f'{title} {text}'), override_grant,
                           'stage_panel_show', sender)
    if wait is None:
        wait = anchor == 'world'
    return guards.with_note(page_cmd(scene, 'panel', {'panel_id': panel_id, 'title': title, 'text': text, 'image': image, 'buttons': buttons, 'width': width, 'seconds': seconds, 'quiet': quiet, 'wait': wait, 'near': near, 'anchor': anchor, 'side': side, 'from': sender}, timeout=((60 if seconds is None else seconds) + 120)), g)


@op(mutates=True)
def stage_panel_close(scene: str, panel_id: str) -> str:
    """Close an open panel by id (page command: panel_close). A stage_panel_show waiting on it then resolves with answer
    null. Replies with the page's JSON {closed}. Emits: panel_closed (why 'closed by Claude').

    Args:
        panel_id: the id stage_panel_show was given or replied.
    """
    return page_cmd(scene, 'panel_close', {'panel_id': panel_id}, timeout=30)


@op(mutates=True)
def stage_gallery_add(scene: str, url: str, open: bool = False) -> str:
    """Add a picture to the person's in-VR gallery and set it as the wrist thumbnail (page command: gallery_add). Each
    call adds one more picture. Reach for it to hand them a render or a snapshot to browse; stage_panel_show(image=)
    shows one picture in a panel. Replies with the page's JSON {n} (the number of pictures). Emits: panel_shown when
    opened.

    Args:
        url: a URL the page can load, e.g. scenes/<scene>/snapshots/render_<time>_<what>.png.
        open: True also opens the gallery panel on it after 600 ms.
    """
    return page_cmd(scene, 'gallery_add', {'url': url, 'open': open}, timeout=30)


@op(mutates=True)
def stage_cue_set(scene: str, on: str, title: str = None, cue: str = None, text: str = '', buttons: list = None,
            match: dict = None, near: dict = None, then: dict = None, once: bool = True, ttl_s: float = None,
            width: float = 0.4) -> str:
    """Attach a menu ahead of time to something the person will do: when that event happens on the page, a panel opens
    at its spot (page command: cue). Reach for it to prepare a question for later; stage_panel_show opens one now,
    stage_cues_list lists what waits. When it fires the panel opens beside the thing the event names, or at its point,
    else in front of the person. One cue fires at a time. Kept per scene in cues.json, so it waits across reloads; the
    same cue id replaces that cue, a new id adds one. Text naming a private term is refused. Replies with the page's
    JSON {id, waiting} (waiting: how many cues wait now). Emits (later, when it fires): cue_fired, panel_shown,
    panel_answer, panel_closed, cue_answer, voice_error.

    Args:
        on: the page event type to wait for (touch, menu, drop, teleport, waypoint_done, gesture, ...), or 'near'.
        title: the panel's heading; None shows the cue id.
        cue: the cue's id; None makes a new one.
        text: the panel's body text.
        buttons: the answers, a list of labels; None gives ['OK'].
        match: {field: value} that must hold on the event (strings match by substring, other values exactly); None: any.
        near: for on='near': {position: Blender [x, y, z], radius: metres on the floor plane, default 1.5}.
        then: {button: command}: picking that button runs that page command (a dict with "type") on the page directly,
            with no cmd_done for it.
        once: True drops the cue once it fires; False keeps it.
        ttl_s: seconds until it expires. The page drops expired cues only when it loads them (a reload, a scene switch).
        width: the panel's width in metres.
    """
    return page_cmd(scene, 'cue', {'on': on, 'title': title, 'cue': cue, 'text': text, 'buttons': buttons, 'match': match, 'near': near, 'then': then, 'once': once, 'ttl_s': ttl_s, 'width': width}, timeout=30)


@op(mutates=True)
def stage_cue_remove(scene: str, cue: str) -> str:
    """Remove one waiting cue by id, from the page and its cues.json (page command: cue_remove); stage_cues_clear
    removes them all. Replies with the page's JSON {removed} (a count, 0 when there was no such cue: no error). Emits:
    nothing.

    Args:
        cue: the cue's id (stage_cues_list lists them).
    """
    return page_cmd(scene, 'cue_remove', {'cue': cue}, timeout=30)


@op(mutates=True)
def stage_cues_clear(scene: str) -> str:
    """Remove every waiting cue of the scene, from the page and its cues.json (page command: cues_clear);
    stage_cue_remove removes one. Replies with the page's JSON {cleared} (how many). Emits: nothing."""
    return page_cmd(scene, 'cues_clear', {}, timeout=30)


@op(mutates=False)
def stage_cues_list(scene: str) -> str:
    """List the cues waiting on the page for this scene (set with stage_cue_set, kept in cues.json) (page command:
    cues_list). Read only: it changes nothing. Reach for it before setting or removing cues, to find a cue's id;
    stage_cue_remove and stage_cues_clear remove them, stage_waypoints_list lists the pins instead. Replies with the
    page's JSON list, one entry per cue in the order set (a replaced cue moves to the end): [{id, on, title, match}]
    (on: the event type or 'near'; title and match only when set), or [] when none wait; cut at 2000 characters. It
    leaves out text, buttons, near, then, once and the expiry, and still lists a cue whose ttl_s has passed until the
    page next loads the cues. Needs a page showing the scene. Emits: nothing."""
    return page_cmd(scene, 'cues_list', {}, timeout=30)


@op(mutates=True)
def stage_waypoint_set(scene: str, position: list, wp: str = None, label: str = None, note: str = None,
                 kind: str = 'note', target: list = None, stand: list = None) -> str:
    """Pin a note at a place in the scene that the person sees in VR (page command: waypoint): a thin stem whose label
    shows within 4.5 m or when looked at, its note within 2.2 m; poking it opens the note with Done / Go / Close. Kept
    per scene in waypoints.json, so it stays across reloads. An existing wp updates that pin (the fields given merge
    into it); none makes a new one (wp_<time>). The page adds by, at, object, was. Reach for it to leave a note or a
    todo at a spot; stage_marker_set is a quick unsaved pointer, stage_waypoint_go sends the person to a pin. Replies
    with the page's JSON {id, kind}. Emits: waypoint_set.

    Args:
        position: the pin's place, [x, y, z] Blender world metres.
        wp: the pin's id: an existing id updates that pin; None makes a new one.
        label: the short title on the pin; None shows the id.
        note: the longer text shown up close.
        kind: note | todo | done | look (amber, red-orange, green, cyan). An update sends it too, so pass the pin's own
            kind to keep it.
        target: the point the person faces when sent there (stage_waypoint_go), [x, y, z]; None: the pin.
        stand: where they stand when sent there, [x, y, z]; None: 1.6 m from the pin on their side.
    """
    return page_cmd(scene, 'waypoint', {'position': position, 'wp': wp, 'label': label, 'note': note, 'kind': kind, 'target': target, 'stand': stand}, timeout=30)


@op(mutates=True)
def stage_waypoint_remove(scene: str, wp: str) -> str:
    """Remove one waypoint pin from the scene and its waypoints.json (page command: waypoint_remove);
    stage_waypoints_clear removes many. Replies with the page's JSON {removed} (false when there was no such pin: no
    error). Emits: nothing.

    Args:
        wp: the pin's id (stage_waypoints_list lists them).
    """
    return page_cmd(scene, 'waypoint_remove', {'wp': wp}, timeout=30)


@op(mutates=True)
def stage_waypoints_clear(scene: str, kind: str = None) -> str:
    """Remove every waypoint pin of the scene, or only those of one kind, from the page and its waypoints.json (page
    command: waypoints_clear); stage_waypoint_remove removes one. Replies with the page's JSON {cleared} (how many).
    Emits: nothing.

    Args:
        kind: only pins of this kind (note | todo | done | look); None removes all.
    """
    return page_cmd(scene, 'waypoints_clear', {'kind': kind}, timeout=30)


@op(mutates=False)
def stage_waypoints_list(scene: str) -> str:
    """List the scene's waypoint pins with every field (page command: waypoints_list). Read only. Reach for it to find a
    pin's id or what is still todo; stage_cues_list lists cues instead. Replies with the page's JSON list of pin records
    [{id, position, label, note, kind, target, stand, by, at, ...}], cut at 2000 characters. Emits: nothing."""
    return page_cmd(scene, 'waypoints_list', {}, timeout=30)


@op(mutates=True)
def stage_waypoint_go(scene: str, wp: str = None, next: bool = False, distance: float = 1.6) -> str:
    """Send the person to a waypoint pin: stand at its `stand`, else `distance` metres from it on the side they are on,
    facing its target (else the pin) (page command: waypoint_go). Runs the same move as stage_person_goto (it flies on
    the desktop and places at once in VR); nothing in the scene changes. Errors: no such pin, no open pin. Replies with
    what stage_person_goto replies ({arrived} or {arrived, xr, floor}). Emits: waypoint_go.

    Args:
        wp: the pin's id; None with next=True picks one.
        next: with no wp, go to the first todo pin, else the first note pin.
        distance: metres from the pin to stand, when it has no stand.
    """
    return page_cmd(scene, 'waypoint_go', {'wp': wp, 'next': next, 'distance': distance}, timeout=600)


@op(mutates=True)
def stage_take_start(scene: str, name: str = '') -> str:
    """Start recording a take on the page: head and both hands (25 joints each, three.js space) and the WebXR body when
    granted, at 30 Hz, plus the mic, to scenes/<scene>/takes/<id>/ (page command: take_start). Frames are only sampled
    while the page is in VR. It records until stage_take_stop; a start while one runs changes nothing. Reach for it to
    record on purpose; stage_take_keep_recent saves what the person just did with no start, stage_take_keep_last saves
    the last Follow. Replies with the page's JSON {id} (the start time plus the name), or {id, already: true} when one
    is running. Emits: take_start, body_tracking (first body frame), voice_error (no mic: the take has no audio).

    Args:
        name: a word added to the take's id; '' for none.
    """
    return page_cmd(scene, 'take_start', {'name': name}, timeout=30)


@op(mutates=True)
def stage_take_stop(scene: str) -> str:
    """Stop the take being recorded and flush its frames (page command: take_stop); the op waits for that, up to 10
    minutes. Replies with the page's JSON {id, frames, seconds}, or {stopped: false} when none was running. Emits:
    take_stop; the server then emits take_audio."""
    return page_cmd(scene, 'take_stop', {}, timeout=600)


@op(mutates=True)
def stage_take_view(scene: str, take: str, n: int = 8, layout: str = 'strip') -> str:
    """Show a take in 4D in the room: the paths of the head and both wrists and n ghost poses coloured blue to orange
    (page command: take_view). A drawing only: the take and the scene do not change. A new view replaces the old one;
    stage_take_view_clear removes it. Reach for it to look at a recorded motion; stage_actor_play plays it on a body,
    stage_take_replay replays it as input. Errors: no take, no frames. Replies with the page's JSON {id, poses, seconds,
    frames}. Emits: take_view.

    Args:
        take: the take's id, a folder in scenes/<scene>/takes/ (stage_takes lists them).
        n: how many ghost poses, 2..24.
        layout: 'strip' (a filmstrip, the first pose a metre in front of the person, the rest 40 cm apart to their
            right) or 'place' (where it happened).
    """
    return page_cmd(scene, 'take_view', {'take': take, 'n': n, 'layout': layout}, timeout=30)


@op(mutates=True)
def stage_take_view_clear(scene: str) -> str:
    """Remove the 4D take view (stage_take_view) from the room (page command: take_view_clear). Replies with the page's
    JSON {cleared: true}. Emits: nothing."""
    return page_cmd(scene, 'take_view_clear', {}, timeout=30)


@op(mutates=True)
def stage_take_replay(scene: str, take: str, takes: str = None, start: float = None, end: float = None, rate: float = 1,
                      grab: bool = None, show: bool = True, wait: bool = True) -> str:
    """Play a take back as input: its head drives the page's camera and its tracked hands drive the page's hands,
    through the same hands.js, touch.js and grab.js a real hand goes through, so gestures, pinches, grabs and drops
    happen again offline (page command: replay_input, page/replay.js). The test for "he reached for the ball and took
    the table": replay his take and read what the page grabbed. Whatever the hands do happens on the page, as a real
    hand's would. Reach for it to test grab and gesture code; stage_actor_play shows a take on a body, stage_take_view
    draws it. Hands only: a controller take, a runtime select or a stick does not replay; the target ray is approximated
    from the shoulder through the palm. Refused while someone is in VR on that page: run it on a page nobody wears (a
    private stage, or the live one while stage_presence says nobody is in VR). With wait it replies with what the page
    did, one line per event with the take's time, then what the take itself recorded (its own grab and drop marks) to
    compare. stage_take_replay_stop ends it early. Emits: replay_start, replay_done, and whatever the hands do (gesture,
    hand_rest, grab_counting, grabbed, grab_releasing, grab_released, grab_landed).

    Args:
        take: the take's id (stage_takes lists them).
        takes: the scene the take is in; None: `scene`.
        start: where to start, in the take's seconds; None: its start.
        end: where to end, in the take's seconds; None: its end.
        rate: playback speed; keep 1 for grab verdicts (grab counts use wall time).
        grab: True turns grab by touch on for the replay and back after; None leaves it as it is.
        show: True draws the replayed joints as small balls (left blue, right orange).
        wait: True waits for the take to finish and replies with the verdict; False replies at once, and the result
            comes as the replay_done event.
    """
    from . import link
    rec = link.server_for(scene)
    last = link.http(rec, f'live/events?{link.q(scene=scene, limit=1)}')['last']
    e = link.send(scene, 'replay_input', {'take': take, 'takes': takes, 'from': start, 'to': end, 'rate': rate,
                                          'grab': grab, 'show': show}, timeout=60)
    head = link.reply('replay_input', e) if not isinstance(e, str) else e
    if not wait or isinstance(e, str):
        return head
    res = e.get('result') or {}
    deadline = time.time() + float(res.get('seconds') or 0) + 30
    while time.time() < deadline:
        got = link.http(rec, f'live/events?{link.q(scene=scene, since=last, wait=min(25, max(1, deadline - time.time())), limit=1000)}',
                        timeout=40)
        last = got['last']
        done = next((x for x in got['events'] if x.get('type') == 'replay_done' and x.get('take') == take), None)
        if done:
            return head + '\n' + _replay_verdict(done)
    raise OpError(f'the replay of {take} did not finish in time; stage_events(types=["replay_done"]) shows it when it '
                  'does, stage_take_replay_stop ends it')


def _replay_verdict(done: dict) -> str:
    """replay_done as text: what happened (one line per event), what the take recorded, what was still held."""
    def line(x):
        rest = {k: v for k, v in x.items() if k not in ('t', 'type')}
        return f'  {x.get("t", 0):7.2f} s  {x.get("type")}  ' + json.dumps(rest, separators=(', ', ': '), default=str)[:300]
    evs = done.get('events') or []
    out = [f'replayed {done.get("take")}: {done.get("frames")} frames in {done.get("seconds")} s ({done.get("why")}); '
           f'{len(evs)} events']
    out += [line(x) for x in evs]
    grabbed = [x.get('object') for x in evs if x.get('type') == 'grabbed']
    landed = [f'{x.get("object")} onto {x.get("onto")}' for x in evs if x.get('type') == 'grab_landed']
    out.append(f'grabbed: {", ".join(map(str, grabbed)) or "nothing"}; landed: {", ".join(landed) or "nothing"}'
               + (f'; still held at the end (let go): {", ".join(done["held"])}' if done.get('held') else ''))
    rec = done.get('recorded') or []
    out.append(f'the take recorded {len(rec)} marks' + (':' if rec else ''))
    out += [line(x) for x in rec]
    return '\n'.join(out)


@op(mutates=True)
def stage_take_replay_stop(scene: str) -> str:
    """End a take replay (stage_take_replay) early (page command: replay_input {stop: true}); the head and hands go back
    to the desktop view. Replies with the page's JSON replay_done result, or {stopped: false} when none was running.
    Emits: replay_done."""
    return page_cmd(scene, 'replay_input', {'stop': True}, timeout=30)


@op(mutates=True)
def stage_actor_play(scene: str, person: str, take: str, actor: str = None, loop: bool = True, rate: float = 1,
               trim: list = None, in_place: bool = False, assets: str = None, takes: str = None, voice: bool = None,
               mirror: bool = None, at_music: float = None) -> str:
    """Play a take on a person: their skinned body replaces the statue and is driven by the take's head and hands,
    scaled to their height (page command: actor_play). A take already on them stops first; nothing is saved. One clip
    sounds once however many bodies play the take. Reach for it to see a recorded motion on a body; stage_actor_follow
    drives the body live from the person in VR, stage_take_replay replays a take as input, stage_actor_stop ends it.
    Errors: no actor for that person, no take, no frames. Replies with the page's JSON {person, actor, frames, scale}.
    Emits: actor_stop (a take already on them), actor_play.

    Args:
        person: the person to play it on (a body in the scene, as world.json's actors name them).
        take: the take's id (stage_takes lists them).
        actor: the body to use; None takes the person's own (a fixed table in actors.js).
        loop: True loops; False plays once, then stops (the statue comes back).
        rate: playback speed; 1 is as recorded.
        trim: [t0, t1] in the take's seconds; None: the take's saved trim ("no trim" cannot be sent from here).
        in_place: True plays it where it was recorded instead of where the person stands.
        assets: another scene to read the body from; None: this one.
        takes: another scene to read the take from; None: this one.
        voice: None plays a performance take's voice only on the person it was recorded for; True on this body too;
            False keeps it silent.
        mirror: None plays it mirrored as recorded (meta.mirror, from the Follow's mirror); True or False overrides.
        at_music: a song second: the take's first frame (after trim) sits there and every frame follows the song as
            heard, so a beat-warped loop stays on the beat (stage_music; no music: wall clock).
    """
    return page_cmd(scene, 'actor_play', {'person': person, 'take': take, 'actor': actor, 'loop': loop, 'rate': rate, 'trim': trim, 'in_place': in_place, 'assets': assets, 'takes': takes, 'voice': voice, 'mirror': mirror, 'at_music': at_music}, timeout=30)


@op(mutates=True)
def stage_actor_stop(scene: str, person: str, why: str = 'stopped') -> str:
    """Stop a played take or a live follow on one person; the statue comes back (page command: actor_stop). Reach for it
    to end one body; stage_perform(action='stop') ends a whole performance, its take included. Replies with the page's
    JSON {stopped} (false when nothing was playing: no error). Emits: actor_stop {person, why, live}.

    Args:
        person: the person to stop.
        why: the reason carried on the actor_stop event.
    """
    return page_cmd(scene, 'actor_stop', {'person': person, 'why': why}, timeout=30)


@op(mutates=True)
def stage_actor_follow(scene: str, person: str, actor: str = None, mode: str = None, mirror: bool = False,
                 assets: str = None, countdown: int = 0) -> str:
    """Make a person move with the person in VR, live, from where they stand (page command: actor_follow). This starts a
    Follow, which is a performance (stage_perform). A standing body keeps its hips while the user's head moves within 12
    cm of above them and turns only when the head turns more than 35 degrees from it, so a lean or a look aside bends
    the spine instead of moving the feet. It stops by itself when the user goes more than 6 m away. Meant for VR (it
    reads the live head and hands). Reach for it to perform a body; stage_actor_play plays a recorded take, stage_embody
    steps the user inside the body, stage_follow makes an object (a camera) follow. Errors: no actor for that person, no
    live body source. Replies with the page's JSON {person, actor, following: true, scale, body (seated | standing),
    mode, says (the setup in a sentence, as the Follow panel shows it)}. Emits: actor_stop (anything already on them),
    follow_countdown (when a countdown begins), actor_follow; later actor_stop {why: walked_away}.

    Args:
        person: the person to drive (a body in the scene, as world.json's actors name them).
        actor: the body to use; None takes the person's own.
        mode: None takes it from the body: seated (hips pinned to a seat, stage_follow_anchor) stays on the seat,
            standing walks as the user walks; or 'place' (dances on the spot) | 'walk'.
        mirror: True reflects left and right.
        assets: another scene to read the body from; None: this one.
        countdown: seconds counted down in front of the user first (3, 2, 1, GO, with ticks) so they can take the
            person's pose; the Follow starts from their pose at GO. 0: none.
    """
    return page_cmd(scene, 'actor_follow', {'person': person, 'actor': actor, 'mode': mode, 'mirror': mirror, 'assets': assets,
                                            'countdown': countdown or None}, timeout=30 + (countdown or 0))


@op(mutates=True)
def stage_embody(scene: str, person: str = None, when: str = 'next', eyes: str = 'person', after: str = 'return',
                 countdown: int = 3) -> str:
    """Step the person in VR into a person in the scene (page command: embody): at GO their view moves inside, their
    eyes at the person's eyes and facing the way the person faces, so the body is exactly where theirs is and they see
    the person's hands as their own. The person's head, their own hand models and every panel, beam and label are hidden
    from the inside (a clean view, for filming); the Follow is a performance as usual, and both thumbs down held, saying
    "stop the performance" or stage_perform(action="stop") ends it. Then they are put back where they stood and a take
    made inside plays on the person for keep or redo. The person menu has the same as "Step in" (with a take). Needs the
    headset on: outside VR the Follow starts as a plain one (embody_skipped). Reach for it for a first-person
    performance; stage_actor_follow drives the body from outside it. Errors: no person, no body for that person. Replies
    with the page's JSON {armed, person, eyes, after} for next, the Follow's reply plus {inside: true} for now. Emits:
    embody_armed, embody_start {person, eyes, after}, embody_stop {person, why, take, after}, embody_skipped {person,
    why}.

    Args:
        person: the person to step into; needed unless when='off'.
        when: 'next' arms it (the next Follow or Take on that person steps in; nothing moves yet); 'now' counts down and
            steps in (a Follow without a take); 'off' disarms, and steps out if inside.
        eyes: 'person' (at the person's eye height) or 'floor' (the user's own height on the person's floor).
        after: 'return' (put back where they stood) or 'stay' (left where the person stands).
        countdown: seconds counted down before stepping in with when='now'.
    """
    if when not in ('next', 'now', 'off'):
        raise OpError("when is next, now or off")
    if eyes not in ('person', 'floor'):
        raise OpError("eyes is person or floor")
    if after not in ('return', 'stay'):
        raise OpError("after is return or stay")
    if when != 'off' and not person:
        raise OpError('person= is needed (the person to step into)')
    return page_cmd(scene, 'embody', {'person': person, 'when': when, 'eyes': eyes, 'after': after, 'countdown': countdown},
                    timeout=30 + (countdown or 0))


@op(mutates=True)
def stage_anchor_set(scene: str, object: str, hand: str = 'left', joint: str = 'thumb-metacarpal', at: str = 'keep') -> str:
    """Pin an object to a joint of a tracked hand for this session, so it moves with the hand (page command: anchor).
    Never saved: the edits file keeps the object where it was, and leaving VR or the scene releases it. Reach for it to
    put a prop in the person's hand; stage_anchor_release lets go, stage_follow makes an object trail a target softly.
    Errors: no such object, the hand is not tracked or has no such joint. Replies with the page's JSON {anchored, hand,
    joint}. Emits: anchor_released (when it was already pinned), anchored.

    Args:
        object: the object's name.
        hand: 'left' or 'right'.
        joint: a WebXR hand joint name (wrist, thumb-metacarpal, index-finger-tip, ...).
        at: 'keep' holds the pose it has now, relative to the joint; 'joint' puts its origin onto the joint.
    """
    return page_cmd(scene, 'anchor', {'object': object, 'hand': hand, 'joint': joint, 'at': at}, timeout=30)


@op(mutates=True)
def stage_anchor_release(scene: str, object: str = None) -> str:
    """Release an object pinned with stage_anchor_set back to where it was, or every pinned object when none is named
    (page command: anchor_release). Replies with the page's JSON {released} (the names). Emits: anchor_released, one per
    object.

    Args:
        object: the object to release; None releases every pinned object.
    """
    return page_cmd(scene, 'anchor_release', {'object': object}, timeout=30)


@op(mutates=True)
def stage_clock_set(scene: str, action: str = None, t: float = None, rate: float = None, span: list = None) -> str:
    """Set the scene's stage clock on the page: play, pause, seek, speed or span (page command: clock). The clock drives
    the keys (stage_key_set, stage_keys_set) and tree growth (stage_growth_set); playing loops at the end. Only the
    given fields change. Reach for it to play or scrub the animation; stage_timeline_show shows the bar in VR,
    stage_music_time reads the song's own clock. Replies with the page's JSON {t, playing, rate, span}. Emits: clock
    (when t is given).

    Args:
        action: 'play' or 'pause'; None changes neither (the clock.js header also names seek, rate and span: use t, rate
            and span).
        t: the second to seek to, clamped to the span.
        rate: the clock's speed; 1 is real time.
        span: [t0, t1], the timeline span in seconds.
    """
    return page_cmd(scene, 'clock', {'action': action, 't': t, 'rate': rate, 'span': span}, timeout=30)


@op(mutates=True)
def stage_key_set(scene: str, name: str, t: float = None) -> str:
    """Set a key on one object at time t: its current Blender world transform (page command: key). A key at the same
    time is replaced. Not saved until stage_anim_save. Reach for it after moving a thing to where it should be at t;
    stage_keys_set writes many keys from values without moving anything, stage_key_delete removes keys. Errors: no
    object. Replies with the page's JSON {name, t, keys}. Emits: keyed.

    Args:
        name: the object's name.
        t: the stage clock time in seconds; None: the playhead.
    """
    return page_cmd(scene, 'key', {'name': name, 't': t}, timeout=30)


@op(mutates=True)
def stage_keys_set(scene: str, keys: list, replace: list = None, interp: dict = None, save: bool = False) -> str:
    """Set many keys in one call, from values, on any objects (page command: key with keys): a camera move or an
    object's path without moving the thing to each spot first. A key's look [x, y, z] aims its -Z at that point, world Z
    up (cameras and lights; stored as a quaternion, so renders read it as any key). A key at the same t replaces the old
    one. Every key is checked before any is written; the clock's span grows to take keys past its end. Not saved unless
    save=True. Reach for it for a whole move at once; stage_key_set keys where a thing is now, stage_camera_record
    records a move by hand. Replies with the page's JSON {keyed, keys (per object, its key count), span}, then the
    save's reply with save=True. Emits: keyed.

    Args:
        keys: [{"name": "cam_a", "t": 0, "location": [x, y, z], "look": [x, y, z]}, {"name": "door", "t": 2,
            "quaternion": [w, x, y, z]}]: Blender world values, t in clock seconds; what a key leaves out is the
            object's transform now.
        replace: object names whose old keys are dropped first.
        interp: {object: 'stop' | 'smooth'}, as stage_key_interp sets it.
        save: True also saves anim.json (stage_anim_save).
    """
    if not isinstance(keys, list) or not keys:
        raise OpError('keys is a list of {"name", "t", "location"?, "quaternion"?, "scale"?, "look"?}')
    for i, k in enumerate(keys):
        if not isinstance(k, dict) or not k.get('name') or not isinstance(k.get('t'), (int, float)):
            raise OpError(f'key {i}: needs "name" and "t" (seconds)')
        extra = set(k) - {'name', 't', 'location', 'quaternion', 'scale', 'look'}
        if extra:
            raise OpError(f'key {i} ({k["name"]}): unknown fields {sorted(extra)}')
    if interp and any(m not in ('stop', 'smooth') for m in interp.values()):
        raise OpError("interp values are 'stop' or 'smooth'")
    r = page_cmd(scene, 'key', {'keys': keys, 'replace': replace or [], 'interp': interp or {}}, timeout=60)
    if save:
        r += '; ' + page_cmd(scene, 'anim_save', {}, timeout=30)
    return r


@op(mutates=True)
def stage_key_delete(scene: str, name: str, t: float = None) -> str:
    """Delete an object's key at time t, or all its keys when t is None (page command: key_delete). Not saved until
    stage_anim_save. Reach for it for one object's keys; stage_anim_clear clears every key of one object or of all.
    Replies with the page's JSON {deleted} (a count, 0 when it had none). Emits: nothing.

    Args:
        name: the object's name.
        t: the key's time in clock seconds; None deletes all its keys.
    """
    return page_cmd(scene, 'key_delete', {'name': name, 't': t}, timeout=30)


@op(mutates=True)
def stage_anim_save(scene: str) -> str:
    """Save the page's keys, interpolation modes and growth spans to scenes/<scene>/anim.json (the old one goes to
    history/), read by the Blender renders (page command: anim_save). Key edits (stage_key_set, stage_keys_set,
    stage_key_delete, stage_key_interp, stage_anim_clear, stage_growth_set) live only on the page until this. Errors:
    the server refused it. Replies with the server's JSON {ok, path}. Emits: anim_saved (from the page with {objects,
    path}, and from the server with {objects})."""
    return page_cmd(scene, 'anim_save', {}, timeout=30)


@op(mutates=True)
def stage_anim_clear(scene: str, name: str = None) -> str:
    """Clear one object's keys, or every object's keys when name is None; growth spans stay (page command: anim_clear).
    Not saved until stage_anim_save. stage_key_delete removes single keys instead. Replies with the page's JSON
    {cleared} (the name or 'all'). Emits: nothing.

    Args:
        name: the object whose keys to clear; None: every object.
    """
    return page_cmd(scene, 'anim_clear', {'name': name}, timeout=30)


@op(mutates=True)
def stage_timeline_show(scene: str, show: bool = True) -> str:
    """Show the timeline bar in front of the person (0.6 m ahead, 30 cm below the eyes), or hide it (page command:
    timeline). Only the view changes; stage_clock_set moves the clock itself. Replies with the page's JSON {shown}.
    Emits: nothing.

    Args:
        show: True shows the bar, False hides it.
    """
    return page_cmd(scene, 'timeline', {'show': show}, timeout=30)


@op(mutates=True)
def stage_growth_set(scene: str, name: str, t0: float, t1: float) -> str:
    """Map the stage clock onto one tree's growth: it grows from nothing at t0 to full at t1 (page command: growth). Not
    saved until stage_anim_save. Replies with the page's JSON {name, t0, t1, growers} (every tree that can grow). Emits:
    nothing.

    Args:
        name: the tree's top-level item (tree_<k>).
        t0: the clock second where it starts from nothing.
        t1: the clock second where it is full.
    """
    return page_cmd(scene, 'growth', {'name': name, 't0': t0, 't1': t1}, timeout=30)


@op(mutates=True)
def stage_trees_reload(scene: str) -> str:
    """Load (again) the grown trees, scenes/<scene>/trees/tree_<k>.glb, under their tree_<k> items, paced like the room
    (page command: trees_reload). A load already running is joined, not restarted. The page also runs this by itself
    after a scene reload; stage_scene_reload reloads the whole room. Replies with the page's JSON {trees, growers}.
    Emits: trees_loaded, voice_error (per tree that failed)."""
    return page_cmd(scene, 'trees_reload', {}, timeout=30)


@op(mutates=True)
def stage_music(scene: str, action: str = 'play', url: str = None, at: str = None, lift: float = 1.0,
                ref: float = 3, rolloff: float = 1, loop: bool = True, volume: float = 0.6, start: float = 0) -> str:
    """Play one audio file from a place in the room, positional (louder as the person walks up), or stop it, or set its
    volume (page command: music). One music source at a time: play replaces it. The song's time as heard is in the page
    state (`music`: {playing, url, t, duration, loop}) and from stage_music_time; takes can play on it (stage_actor_play
    at_music). Reach for it for a file; stage_stream plays a live ismail bus instead. Replies with the page's JSON
    {playing, at, seconds, from} | {stopped: true} | {volume}. Emits: music_start {url, from, seconds, at}, music_stop
    {url, at_s}.

    Args:
        action: 'play', 'stop' or 'volume' (any other value plays); volume with nothing playing falls through to play
            and needs url.
        url: the audio file, a URL the page can load; needed to play.
        at: an object to play from (its position, lifted by lift); None: the room origin.
        lift: metres above the object's origin.
        ref: the distance in metres within which it plays at full volume (Web Audio refDistance).
        rolloff: how fast it fades past ref (Web Audio rolloffFactor).
        loop: False plays it once.
        volume: the gain, 0..1; with action 'volume', the new volume.
        start: begin this many seconds into the song.
    """
    return page_cmd(scene, 'music', {'action': action, 'url': url, 'at': at, 'lift': lift, 'ref': ref, 'rolloff': rolloff, 'loop': loop, 'volume': volume, 'from': start}, timeout=30)


@op()
def stage_music_time(scene: str) -> str:
    """Show the song's time as the person hears it (page command: music_time). Read only. Read it to place a take on the
    beat (stage_actor_play at_music); stage_music starts the song, stage_clock_set is the animation clock. Replies with
    the page's JSON {playing, url, t (song seconds), duration, loop}, or {playing: false}."""
    return page_cmd(scene, 'music_time', {}, timeout=15)


@op(mutates=True)
def stage_stream(scene: str, action: str = 'play', name: str = 'master', stream_id: str = None, at: str = None,
                 lift: float = 0.5, port: int = None, stereo: bool = False, lead: float = 0.3, ref: float = 1.5,
                 rolloff: float = 1, volume: float = 0.7) -> str:
    """Stream an ismail live bus from the PC into the room, played from an object through an HRTF panner (page command:
    stream), or stop, move, re-level or list the streams. A stream is known by stream_id, else at, else name. Reach for
    it to hear a live set in the room; stage_music plays one audio file. Errors: bad name, no engine running, unknown
    stream for volume or move, no AudioWorklet. Replies with the page's JSON {stream, name, at, rate, mono, lead} on
    play, {stopped} (bool or count), {volume}, {at}, or a status list [{stream, name, at, seconds, under, skips,
    lead_s}]. Emits: stream_play, stream_end, stream_underrun.

    Args:
        action: play | stop | volume | move | status; stop without an id stops every stream, move re-places it at `at`.
        name: what to stream: master | bus:<name> | deck:<name>.
        stream_id: your id for the stream; None: at, else name.
        at: the object to play from, lifted by lift.
        lift: metres above the object's origin.
        port: the ismail live engine's port; None: the newest running one (server.py picks it).
        stereo: True streams stereo; default mono.
        lead: the jitter buffer in seconds.
        ref: the distance in metres within which it plays at full volume (Web Audio refDistance).
        rolloff: how fast it fades past ref (Web Audio rolloffFactor).
        volume: the gain, 0..1; with action 'volume', the new volume.
    """
    return page_cmd(scene, 'stream', {'action': action, 'name': name, 'stream_id': stream_id, 'at': at, 'lift': lift, 'port': port, 'stereo': stereo, 'lead': lead, 'ref': ref, 'rolloff': rolloff, 'volume': volume}, timeout=30)


@op(mutates=True)
def stage_sky_set(scene: str, mode: str = 'scene') -> str:
    """Set the sky the person sees (page command: sky). Remembered on that headset for 20 minutes; the scene's files do
    not change. Replies with the page's JSON {sky} (the sky now in use). Emits: nothing.

    Args:
        mode: 'day', 'night' or 'scene' (the scene's own).
    """
    return page_cmd(scene, 'sky', {'mode': mode}, timeout=30)


@op(mutates=False)
def stage_behaviours(scene: str, reload: bool = False) -> str:
    """Show what the things in a scene do on their own: the objects with a behaviour in scenes/<scene>/behaviours.js,
    what each can do (press, its menu items, its inputs), its state now, its sound, and every load error and warning
    (page command: behaviours). Read only, unless reload=True reads the file again first. Reach for it to check a
    behaviours.js you wrote; stage_behaviour_run presses one, stage_behaviour_state reads or sets one's state.
    The file is plain JavaScript, no imports: `export default { object_name: { sound, state, apply(s), press(s), menu:
    {label: (s) => ...}, inputs: {name: (s, value) => ...} } }`. The page runs these itself when the person pinches or
    triggers the object in VR (or picks a menu item), so the room answers with no agent in the loop: turn anything you
    did by hand (lights, moves, visibility, music, any page command through s.do) into such a function. `s` is the
    object's handle: get, set, state, send (wire to another object's input), light, show, move, sound, emit (a message
    to agents: object_message), do, after, every, clock, where (an object, 'person' or a body's joint '<person>:<bone>':
    location, rotation, forward), place (a pose at once) and follow (soft-follow a target every frame: a chase or drone
    camera; stage_follow tries one without code, and its options are the same). A `frame(s, dt)` in an object's
    definition runs every frame. apply(s) runs at load and after every state change: put the state-to-room mapping
    there, so a reload or a scene switch shows the right room. Every interaction needs its own sound (`sound`: a file
    under the scene folder, rendered with ismail); without one the page clicks and warns. Every error, at load or at run
    time, also goes out as behaviour_error {object, phase (load, apply, press, menu, input, after, every, frame,
    follow), action, error, line}; listen for it. In VR a press that fails buzzes and shows a short note at the object,
    and an object whose code did not load (`broken`) does the same instead of opening the edit menu. Replies with the
    page's JSON {file, objects: [{object, actions, state, sound}], errors, warnings, broken: {object: why}, following:
    [{object, target, by, waiting?}]}. Emits: behaviours_loaded, behaviour_error, behaviour_warning.

    Args:
        reload: True reads behaviours.js again first (after writing or changing it), then read the errors: each {object,
            phase, action, error, line}, line in behaviours.js.
    """
    return page_cmd(scene, 'behaviours', {'reload': reload or None}, timeout=60)


@op(mutates=True)
def stage_behaviour_run(scene: str, object: str, action: str = 'press', value=None, sound: bool = True) -> str:
    """Run what the person does in VR on an object with a behaviour: press it, pick one of its menu items, or send one
    of its inputs a value (page command: behaviour_run). The same function runs as for the person, so the room changes
    as it would for them, and its sound plays. Reach for it to test or trigger a behaviour; stage_behaviour_state sets
    the state directly, stage_behaviours lists what each object can do. Errors: no behaviour on that object, no such
    action (the error lists them); a function that fails raises with its error and emits behaviour_error. Replies with
    the page's JSON {object, action, via, state}. Emits: behaviour_run, behaviour_state when the state changed.

    Args:
        object: the object's name.
        action: 'press', a menu item's label, or an input's name.
        value: the value for an input; unused for press and menu items.
        sound: False for a silent test.
    """
    return page_cmd(scene, 'behaviour_run', {'object': object, 'action': action, 'value': value,
                                             'sound': None if sound else False}, timeout=30)


@op(mutates=True)
def stage_behaviour_state(scene: str, object: str, state: dict = None) -> str:
    """Read an object's behaviour state, or merge `state` into it (page command: behaviour_state). A change runs the
    object's apply(s), so the room follows, and is saved with the scene (behaviour_state.json), so it holds after a
    reload. Reach for it to set the room's state directly; stage_behaviour_run goes through the object's press, menu or
    input functions instead. Replies with the page's JSON state. Emits: behaviour_state.

    Args:
        object: the object's name.
        state: {key: value} to merge into its state; None only reads.
    """
    return page_cmd(scene, 'behaviour_state', {'object': object, 'state': state}, timeout=30)


@op(mutates=True)
def stage_follow(scene: str, object: str = None, target: str = None, offset: list = None, space: str = 'target',
                 lag: float = 0.5, look=None, look_offset: list = None, look_lag: float = 0.25, orbit: float = 0,
                 snap: bool = False, where: str = None) -> str:
    """Make an object (a camera, a light, a drone) soft-follow a target every frame, live on the page, with no code
    (page command: follow); the same follow a behaviour starts with s.follow. Three uses: object and target start a
    follow (target None stops it); object None lists what follows what; where= reads a target's pose and changes
    nothing. While it follows, its keys on the clock wait. Live only, never saved: bake it into keys for the render with
    stage_camera_record(source='follow'), then keep. A reload of behaviours.js ends agent follows. Reach for it for a
    chase or drone camera; stage_actor_follow makes a body follow the person, stage_anchor_set pins an object to a hand.
    Replies with the page's JSON {object, target, following, waiting?}; for where=, {location, rotation, quaternion,
    forward, facing} (Blender metres and degrees). Emits: follow {object, target, following, by?, why?}.

    Args:
        object: the object that follows; None lists the follows.
        target: an object's name, 'person' (the user's eyes: the headset in VR, the view on a desktop) or
            '<person>:<bone>' (e.g. dell:head, dell:hand_r; a wrong bone lists some); None stops the follow.
        offset: with space 'target', [right, forward, up] metres from the target, turning with where it faces (a body
            faces where its hips face); with 'world', [x, y, z] Blender metres.
        space: 'target' or 'world': how offset is read.
        lag: seconds to close most of the gap (0 = locked on; 0.3 to 1 reads as a camera operator).
        look: True aims at the target (the default for cameras and lights), False keeps its turn, a target name or an
            [x, y, z] point aims there.
        look_offset: [x, y, z] metres that move the aim point (aim at the chest, not the hips).
        look_lag: seconds that smooth the turn.
        orbit: degrees a second around the target (a drone circling); 0: none.
        snap: True starts on the spot instead of easing in.
        where: a target (as target=) whose pose to read; with it nothing else is done.
    """
    if where:
        return page_cmd(scene, 'follow', {'where': where}, timeout=30)
    if not object:
        return page_cmd(scene, 'follow', {}, timeout=30)
    if space not in ('target', 'world'):
        raise OpError("space is 'target' or 'world'")
    for name, v in (('offset', offset), ('look_offset', look_offset)):
        if v is not None and (not isinstance(v, (list, tuple)) or len(v) != 3):
            raise OpError(f'{name} must be [x, y, z]')
    opts = {'offset': offset, 'space': space, 'lag': lag, 'look': look, 'look_offset': look_offset,
            'look_lag': look_lag, 'orbit': orbit or None, 'snap': snap or None}
    return page_cmd(scene, 'follow', {'object': object, 'target': target,
                                      'options': {k: v for k, v in opts.items() if v is not None}}, timeout=30)


@op(mutates=True)
def stage_light_set(scene: str, light: str, energy: float = None, color: list = None) -> str:
    """Set a light's energy and / or colour on the open page as one undoable edit (page command: light). Reach for it
    for lighting; stage_material_set recolours a surface, stage_sky_set changes the sky. Errors: no such object, not a
    light. Replies with the page's JSON {light, energy, color}. Emits: light_change.

    Args:
        light: the light object's name.
        energy: Blender watts; None keeps it.
        color: linear RGB [r, g, b], 0..1; None keeps it.
    """
    return page_cmd(scene, 'light', {'light': light, 'energy': energy, 'color': color}, timeout=30)


@op(mutates=True)
def stage_material_set(scene: str, color: list, material: str = None, object: str = None) -> str:
    """Set a material's base colour on the open page now, as one undoable edit that saves like a hand edit (page
    command: material): in edits.json materials, which the build applies as base_color. Every mesh using that material
    changes, merged pieces included. Reach for it to recolour a surface; stage_surface shows an image, video or text on
    it instead. Errors: no such material (exact name, then case insensitive), no color, an object with more or fewer
    than one material. Replies with the page's JSON {material, color, color0, meshes}. Emits: material_change.

    Args:
        color: linear RGB [r, g, b], 0..1.
        material: the material's name.
        object: instead of material: that object's material, when it has exactly one.
    """
    return page_cmd(scene, 'material', {'color': color, 'material': material, 'object': object}, timeout=30)


@op(mutates=True)
def stage_surface(scene: str, material: str = None, object: str = None, image: str = None, video: str = None,
                  text: str = None, camera: str = None, clear: bool = False, fit: str = 'contain',
                  background: str = '#000000', glow: float = 1.0, px: int = 1024, lines: int = 8, scroll: float = 0,
                  line: float = 0, color: str = '#ffffff', align: str = 'left', font: str = 'sans-serif',
                  fps: int = 15, sound: bool = False, loop: bool = True, start: float = 0, aspect: float = None) -> str:
    """Show an image, a video, text or a live camera on every mesh of a material, now (page command: surface): slides on
    a whiteboard, a video backdrop, a teleprompter, a monitor with the camera on air, screens on desks. Give exactly one
    source (image, video, text or camera), or clear=True. The meshes draw flat and unlit (a screen glows) until clear
    gives them their own material back. Not saved to the scene: a re-exported room gets its surfaces back, another scene
    starts with none. The surface keeps its mesh's shape. Each camera feed costs a render of the room per frame: keep
    fps low in the headset. In a stage_capture setup (with at_song for timing) a video follows the film's time and a
    camera renders every frame. Reach for it to put content on a surface; stage_material_set only recolours it,
    stage_on_air puts a camera on the monitor and logs the cut. Errors: no such material or camera, a file that is not
    in the scene folder, no source. Replies with the page's JSON {surface, source, meshes, px, aspect, size?,
    text_lines?, on} or {cleared, on}. Emits: surface_set, surface_cleared, surface_lost (a reload could not put one
    back).

    Args:
        material: the material whose meshes show it.
        object: instead of material: that object's one material.
        image: an image file inside the scene folder, relative to it (e.g. "slides/s01.png").
        video: a video file inside the scene folder, relative to it.
        text: text to show, wrapped to the surface's width.
        camera: a camera in the scene, shown live at the surface's aspect with the camera's horizontal field of view.
        clear: True gives the meshes their own material back; with no material or object, every surface.
        fit: how an image or video is placed: 'contain' (whole, on background), 'cover' (filled, cropped) or 'stretch'.
        background: the CSS colour behind a contained image or video, and behind text.
        glow: brightness 0..1 (the surface is unlit; lower dims it).
        px: the long side of the drawn picture in pixels.
        lines: text lines on the surface at once.
        scroll: text lines a second it scrolls; 0: still.
        line: the text line to start at; 0: the top.
        color: the text's CSS colour.
        align: text alignment: left | center | right.
        font: the CSS font family for text.
        fps: camera frames rendered a second.
        sound: True plays a video's sound; default silent.
        loop: False plays a video once.
        start: seconds into the video to start from.
        aspect: the surface's width / height; None measures it from the mesh's UVs.
    """
    if not (material or object) and not clear:
        raise OpError('surface needs material= (or object=)')
    srcs = [k for k, v in (('image', image), ('video', video), ('text', text), ('camera', camera)) if v is not None]
    if not clear and len(srcs) != 1:
        raise OpError(f'pass one of image, video, text or camera (got {", ".join(srcs) or "none"})')
    if fit not in ('contain', 'cover', 'stretch'):
        raise OpError("fit is 'contain', 'cover' or 'stretch'")
    if align not in ('left', 'center', 'right'):
        raise OpError("align is 'left', 'center' or 'right'")
    for f in (image, video):
        if f is not None:
            _scene_file(scene, f)
    c = {'material': material, 'object': object, 'clear': clear}
    if not clear:
        c.update({'fit': fit, 'background': background, 'glow': glow, 'px': px, 'aspect': aspect})
        if image is not None:
            c['image'] = image
        elif video is not None:
            c.update({'video': video, 'sound': sound, 'loop': loop, 'from': start})
        elif text is not None:
            c.update({'text': text, 'lines': lines, 'scroll': scroll, 'line': line, 'color': color, 'align': align, 'font': font})
        else:
            c.update({'camera': camera, 'fps': fps})
    return page_cmd(scene, 'surface', c, timeout=120 if video else 30)


@op(mutates=True)
def stage_pointer(scene: str, person: str = None, hand: str = 'auto', when: str = 'point', size: float = 1.0,
                  style: str = 'foam_finger', off: bool = False) -> str:
    """Show a pointer only the cameras see: where a person's hand points, a giant foam finger lands on what it points
    at, so the edit shows what the speaker points at on a slide or a prop without a laser in the headset (page command:
    pointer). It follows a person on the stage (a body following the user live, stage_actor_follow, or playing a take).
    The ray runs from the shoulder through the index fingertip. Drawn on a layer the headset never shows: camera
    surfaces (stage_surface camera=) and stage_capture see it; in a capture it is a setup command ({"type": "pointer",
    ...}). Not saved. Reach for it in a filmed talk; stage_marker_set is a pin the person sees. Errors: unknown style or
    hand, a person who is not following or playing. Replies with the page's JSON {pointer, person, hand, when, size}.

    Args:
        person: the person whose hand points; None: the first one playing.
        hand: 'auto' (each hand that points), 'l' or 'r'.
        when: 'point': only while that hand points (index straight, middle and ring curled, the hand out from the
            shoulder); 'always': whenever the person moves.
        size: its scale; 1 is about 0.85 m.
        style: the pointer's look; only 'foam_finger' today.
        off: True hides the pointer (the other arguments are ignored).
    """
    if hand not in ('auto', 'l', 'r'):
        raise OpError("hand is 'auto', 'l' or 'r'")
    if when not in ('point', 'always'):
        raise OpError("when is 'point' or 'always'")
    if style not in ('foam_finger',):
        raise OpError("style is 'foam_finger' (a glove or a telescoping stick could join it)")
    if off:
        return page_cmd(scene, 'pointer', {'off': True}, timeout=30)
    return page_cmd(scene, 'pointer', {'person': person, 'hand': hand, 'when': when, 'size': size, 'style': style}, timeout=30)


@op(mutates=True)
def stage_on_air(scene: str, camera: str, monitor: str = 'monitor_screen', fps: int = 15, note: str = None) -> str:
    """Cut to a camera: it is on air from now (the crew's director calls it). Three effects: the monitor material shows
    that camera live (stage_surface camera=); the cut is appended with its UTC time to scenes/<scene>/on_air.jsonl, so
    the edit can cut the rendered angles on the same calls afterwards (stage_on_air_log reads it); and a page opened as
    ?onair (the stream's picture) cuts to the camera too (page command on_air; other pages keep their view). Each call
    is one more cut; none is undone. Needs a running stage server; with a monitor, also a page showing the scene, and
    when the monitor step fails nothing is logged. Reach for it to direct a live shoot; stage_view_look_through changes
    only the desktop view. Errors: a camera the scene does not have (when its manifest lists cameras), what
    stage_surface refuses. Replies 'on air: <camera> at <UTC time>', then the stage_surface reply line.

    Args:
        camera: the camera object to put on air.
        monitor: the material that shows it live; None logs the cut with no monitor (and needs no page).
        fps: the monitor feed's frames a second (each costs a render of the room).
        note: why, e.g. "he walks to the desks"; shown by stage_on_air_log.
    """
    import datetime
    d = _scene_root(scene)
    man = d / 'manifest.json'
    if man.is_file():
        objs = json.loads(man.read_text(encoding='utf-8')).get('objects', {})
        cams = sorted(k for k, v in objs.items() if isinstance(v, dict) and v.get('type') == 'CAMERA')
        if cams and camera not in cams:
            raise OpError(f'no camera {camera!r} in {scene} (cameras: {", ".join(cams)})')
    page = stage_surface(scene, material=monitor, camera=camera, fps=fps) if monitor else None
    now = datetime.datetime.now(datetime.timezone.utc)
    rec = {'utc': now.isoformat(timespec='milliseconds'), 't': round(now.timestamp(), 3), 'camera': camera}
    if note:
        rec['note'] = note
    with open(d / 'on_air.jsonl', 'a', encoding='utf-8') as f:
        f.write(json.dumps(rec) + '\n')
    try:                                     # the on-air page follows; no page, or an older one, leaves the cut logged
        page_cmd(scene, 'on_air', {'camera': camera}, timeout=10)
    except OpError:
        pass
    return f'on air: {camera} at {rec["utc"]}' + (f'\n{page}' if page else '')


@op()
def stage_on_air_log(scene: str, since: str = None, last: int = 50) -> str:
    """List the camera cuts called with stage_on_air in one scene, oldest first, one line per cut: time of day in UTC
    (HH:MM:SS.mmm, no date), camera, how long it stayed on air (until the next cut), and the note. The last line is the
    newest cut and says 'on air': it still is. Read only: it reads scenes/<scene>/on_air.jsonl and needs a running stage
    server that has the scene, but no page. Reach for it to cut the rendered angles to the director's calls;
    stage_on_air makes a cut. Replies 'no cuts yet in <scene>' when nothing was cut, 'no cuts in that window' when
    since= leaves none.

    Args:
        since: an ISO UTC time such as '2026-12-14T10:00:00': only cuts at or after it (compared as text, so start with
            the date); None: from the first.
        last: at most this many cuts, the newest (after since).
    """
    f = _scene_root(scene) / 'on_air.jsonl'
    if not f.is_file():
        return f'no cuts yet in {scene}'
    recs = [json.loads(x) for x in f.read_text(encoding='utf-8').splitlines() if x.strip()]
    if since:
        recs = [r for r in recs if r['utc'] >= since]
    recs = recs[-last:]
    out = []
    for i, r in enumerate(recs):
        dur = f'{recs[i + 1]["t"] - r["t"]:.1f} s' if i + 1 < len(recs) else 'on air'
        out.append(f'{r["utc"][11:23]}  {r["camera"]:<20} {dur:>9}' + (f'  {r["note"]}' if r.get('note') else ''))
    return '\n'.join(out) or 'no cuts in that window'


def _scene_root(scene):
    from pathlib import Path
    from .link import server_for
    d = Path(server_for(scene)['scenes']) / scene
    if not d.is_dir():
        raise OpError(f'no scene {scene!r}')
    return d.resolve()


def _scene_file(scene, rel):
    """A file inside the scene folder, the only place the page can load it from."""
    d = _scene_root(scene)
    f = (d / rel).resolve()
    if d not in f.parents or not f.is_file():
        raise OpError(f'{rel!r} is not a file in the scene folder {d}')
    return f


@op(mutates=True)
def stage_scene_go(scene: str, name: str, position: list = None, target: list = None, reload: bool = False) -> str:
    """Switch the page to another scene, under the construct (the grey void closes, the room is swapped, the void opens)
    (page command: scene_go). Unsaved edits are saved first, playing actors stop, anchors release. The person is placed
    at position when given, else where this headset last stood there, else at its start camera. After this the page
    listens on the NEW scene's bus: later ops must pass scene=name. The op waits for the switch (up to 10 minutes) and
    cannot run inside stage_batch. Reach for it to change rooms; stage_scene_reload brings in a fresh export of the same
    scene, stage_scene_list names the scenes. Errors: no scene given, a change already running, load failure (the old
    room comes back). Replies 'scene_go: switched to <name> (<objects> objects, <ms> ms); send further ops with
    scene="<name>"', the page's JSON {from, to, objects, ms}, or {from, to, already: true}. Emits: scene_leaving (old
    scene's bus), scene_switched (new scene's bus), and on the way save, actor_stop, anchor_released.

    Args:
        scene: the scene the page shows now (the one it leaves).
        name: the scene to go to (stage_scene_list names them).
        position: where to put the person there, [x, y, z] Blender world metres; None: where this headset last stood
            there, else its start camera.
        target: the point to face with position, [x, y, z]; None: position.
        reload: True with name = the current scene re-reads it; False: going to the current scene does nothing.
    """
    return page_cmd(scene, 'scene_go', {'name': name, 'position': position, 'target': target, 'reload': reload}, timeout=600)


@op(mutates=False)
def stage_scene_list(scene: str) -> str:
    """List the scenes the stage server has, as the page sees them: the folders of its scenes folder that hold a
    scene.glb, without the ones starting with '_' (page command: scene_list). Read only: nothing changes. Reach for it
    to pick where stage_scene_go goes; stage_status lists the running servers and their scenes without needing a page.
    Replies with the page's JSON {current (the scene the page shows now), scenes: [names]}. Needs a page showing
    `scene`. Emits: nothing.

    Args:
        scene: a scene a page is showing now; it answers for the whole server, not only that scene.
    """
    return page_cmd(scene, 'scene_list', {}, timeout=30)


@op(mutates=True)
def stage_scene_reload(scene: str) -> str:
    """Swap in a fresh export of this scene now, keeping the view and the unsaved edits it can (page command: reload).
    The page also does this by itself when scene.glb and manifest.json change (not mid drag, after VR edits end). Reach
    for it after a re-export, rather than waiting; stage_scene_go switches to another scene, stage_trees_reload reloads
    only the trees. Errors: a reload already running, the files cannot be read. Replies with the page's JSON {objects,
    kept_edits, dropped, selection, lost_selection, why, mode, selftest, checked, selftest_fails, version}. Emits:
    scene_reload or scene_reload_failed, then trees_loaded (the page reloads the trees 0.5 s later)."""
    return page_cmd(scene, 'reload', {}, timeout=30)


@op(mutates=True)
def stage_take_keep_last(scene: str, name: str = None) -> str:
    """Keep the person's last Follow as a take (page command: take_keep_last). Every Follow is recorded into the page's
    memory (the newest 180 s) whether or not it was a take; this saves the last one in scenes/<scene>/takes/, where
    stage_actor_play and the review can use it. Only the last Follow is held, until the next Follow or a page reload.
    Reach for it after a Follow the person liked; stage_take_keep_recent keeps the last seconds of plain VR motion,
    stage_take_start records on purpose. Replies with the page's JSON {id, person, frames, seconds}. Emits: follow_kept.

    Args:
        name: the take's name; None: the person followed.
    """
    return page_cmd(scene, 'take_keep_last', {'name': name}, timeout=60)


@op(mutates=True)
def stage_take_keep_recent(scene: str, seconds: float = 30, name: str = None, info: bool = False) -> str:
    """Keep what the person just did as a take ("keep that"), though nothing was recording (page command:
    take_keep_recent). While someone is in VR the page always holds their last 2 minutes of head and hands (and the body
    when tracked, and grab and drop marks) in memory, at 15 Hz; this saves the newest part as a new take (meta from:
    recent). No audio. The buffer lasts until a reload, across VR sessions, so it works after the headset comes off too.
    Then stage_take_note to say what it shows, and stage_take_replay to test with it; stage_take_keep_last keeps a whole
    Follow instead. Replies with the page's JSON {id, frames, seconds}, or {frames, seconds} for info. Errors: nothing
    in the buffer (nobody has been in VR on this page). Emits: recent_kept.

    Args:
        seconds: how much of the newest motion to keep, 1..120.
        name: the take's name; None: "recent".
        info: True only reports how much the buffer holds and saves nothing.
    """
    return page_cmd(scene, 'take_keep_recent', {'seconds': seconds, 'name': name, 'info': info or None}, timeout=120)


@op(mutates=True)
def stage_perform(scene: str, action: str = 'state', label: str = None) -> str:
    """Read or steer a performance (page command: perform). A Follow is a performance: while someone follows the person
    no gesture acts (pokes still press panels), your speech is shown and not spoken (stage_say aloud=True speaks), and
    the mic records from the first moment in clips on the Follow's clock (seconds since it began). Reach for it to stop
    a performance or cut its clips; stage_actor_stop stops one body, stage_performance reads a whole performance
    afterwards. What each action does:
    'state': {performing, perf, person, seconds, mic, clip, clips, markers, take};
    'stop': end the whole performance: the Follow, and a take recording with it (the person can too: both thumbs down
    held 1.5 s, saying "stop the performance", or Stop on the Follow panel, which opens however the Follow began);
    'stop_clip': end the clip now so it is transcribed (the person goes on; the mic waits for start_clip);
    'start_clip': record the next clip (turns the mic back on);
    'next_clip': stop_clip then start_clip in one step (read one part while recording the next);
    'mic_off': end the clip and leave the mic off (start_clip turns it on);
    'mark': a marker with label= at this moment on the Follow clock.
    Clips also cut themselves at the first pause after 6 s, or at 25 s, so the words arrive while they go on: each
    perform_clip with words also reaches stage_listen. A stopped clip arrives as event perform_clip {perf, clip, at,
    seconds, text, words: [[word, start, end]]} with word times on the Follow clock, snapped onto the measured voice.
    The Follow panel has Mic off / Mic on for the person. Replies with the page's JSON (for 'state', the fields above).
    Errors: nobody follows the person; the mic is not allowed. Emits: perform_clip_start, perform_clip_stop,
    perform_mic, perform_mark, perform_stop_asked, perform_stop (and from the server perform_clip_in, perform_clip).

    Args:
        action: 'state' (the default: report), 'stop', 'stop_clip', 'start_clip', 'next_clip', 'mic_off' or 'mark' (see
            above).
        label: for 'mark': what happens at this moment; needed then.
    """
    if action not in ('state', 'stop', 'stop_clip', 'start_clip', 'next_clip', 'mic_off', 'mark'):
        raise OpError("action is 'state', 'stop', 'stop_clip', 'start_clip', 'next_clip', 'mic_off' or 'mark'")
    if action == 'mark' and not label:
        raise OpError("mark needs label= (what happens at this moment)")
    return page_cmd(scene, 'perform', {'action': action, 'label': label}, timeout=30)


@op(mutates=True)
def stage_follow_anchor(scene: str, person: str, joint: str = 'hips', to: str | list = None, legs: str = 'keep_pose',
                        clear: bool = False) -> str:
    """Pin a person's joint for when the user follows (animates) them (page command: follow_anchor). Pinned hips stay on
    the seat facing the person's own way, the user's head only bends the spine and the hands drive the arms, and the
    feet plant in front of the seat unless they have pins of their own (a rung, the floor). The user walking clearly
    away from the seat lets go for that Follow. Pins last for the page's session and apply to every Follow of that
    person; a running Follow takes them at once. The Follow panel shows them and has Pin / Unpin hips. Reach for it to
    seat a body before a Follow; stage_control_set changes what drives one part, stage_anchor_set pins an object to a
    hand. Replies with the page's JSON {person, pinned: {joint: [x, y, z]}, legs, following}. Emits: anchored_joint,
    pin_released.

    Args:
        person: the person whose joint to pin.
        joint: 'hips', 'foot_l', 'foot_r' or 'feet' (both feet).
        to: an object (a seat: the hips sit just above its top), [x, y, z] Blender metres, or 'here' (where that joint
            is now, during a Follow); needed unless clear.
        legs: what the legs do; only 'keep_pose' (feet planted in front of the seat) has a meaning today.
        clear: True removes the pin on that joint (both feet for 'feet').
    """
    if joint not in ('hips', 'foot_l', 'foot_r', 'feet'):
        raise OpError("joint is 'hips', 'foot_l', 'foot_r' or 'feet'")
    if not clear and to is None:
        raise OpError("to= an object name (a seat), [x, y, z] in Blender metres, or 'here' during a Follow")
    return page_cmd(scene, 'follow_anchor', {'person': person, 'joint': joint, 'to': to, 'legs': legs, 'clear': clear}, timeout=30)


# page command type -> its typed op (stage_cmd refuses these and names the op)
@op(mutates=True)
def stage_key_interp(scene: str, object: str, mode: str) -> str:
    """Set how a keyed object moves between its keys (page command: key_interp). Saved in anim.json "interp" with
    stage_anim_save. The same curves are in ismail/stage/page/interp.js (the page) and ismail/stage/interp.py
    (sample_anim, for a render), held equal by a test; a render that turns anim.json into keyframes must sample through
    interp.py or it drifts from the stage again. stage_keys_set(interp=) sets it along with the keys. Errors: the object
    has no keys. Replies with the page's JSON {name, mode, keys}.

    Args:
        object: the keyed object's name.
        mode: 'stop' (it eases into and out of every key, so it stops at each; what an object with no mode does) or
            'smooth' (it glides through them: a camera move).
    """
    if mode not in ('stop', 'smooth'):
        raise OpError("mode is 'stop' or 'smooth'")
    return page_cmd(scene, 'key_interp', {'name': object, 'mode': mode}, timeout=30)


@op(mutates=True)
def stage_trail(scene: str, object: str | list = None, show: bool = True) -> str:
    """Draw a keyed object's path on the clock in the room, or hide it (page command: trail): a line through every place
    it passes, blue at the span's start to orange at its end, a small frustum at each key of a camera (where it looks),
    each key's time beside it and a bright ball where the playhead puts it now. The path redraws when its keys change.
    In VR a key is picked to scrub the clock there and grabbed to move it (the key keeps its time; the move is a new key
    value, saved with stage_anim_save). A drawing only: the keys do not change. Replies with the page's JSON {shown:
    [{name, keys, seconds}]}.

    Args:
        object: a name or a list of names; None with show=True draws every keyed camera, with show=False hides every
            path.
        show: True draws, False hides.
    """
    names = [object] if isinstance(object, str) else (list(object) if object else None)
    return page_cmd(scene, 'trail', {'show': bool(show), 'names': names}, timeout=30)


@op(mutates=True)
def stage_camera_record(scene: str, camera: str, action: str = 'start', source: str = None, t0: float = None,
                        t1: float = None, countdown: float = 3) -> str:
    """Record a camera move like a take, from the person's head, carried by hand, or baked from a follow (page command:
    cam_record). 'start' counts down, then the clock plays from t0 to t1 and the camera's pose is sampled every frame.
    The take ends at t1, at a loop back or with action 'stop'; the samples are thinned into smooth keys (every sample
    within 2 cm and 2 degrees of what the keys play back) that replace the camera's keys inside the recorded window, the
    path is drawn (stage_trail) and a panel asks Keep / Redo / Undo. A follow is snapped onto its target at t0 and
    stopped at the end so the new keys play (Undo and Redo start it again, Keep leaves it off), so a chase or drone move
    reaches the Blender render through anim.json. Reach for it for a hand-held or baked move; stage_keys_set writes a
    move from values. Replies with the page's JSON {state, name, keys?, err_m?, err_deg?, window?}.

    Args:
        camera: the camera (or object) to record.
        action: 'start', 'stop', 'keep' (saves anim.json), 'redo' (old keys back, record again), 'undo' (old keys back)
            or 'state' (report).
        source: 'head' (at the user's eyes, hidden while it records), 'hold' (wherever it is carried, unlocked with
            Move) or 'follow' (stage_follow, s.follow); None: follow when one runs, else head for a camera, else hold.
        t0: the clock second to start from; None: where the clock is.
        t1: the clock second to end at; None: the span's end.
        countdown: seconds counted down before it records.
    """
    if action not in ('start', 'stop', 'keep', 'redo', 'undo', 'state'):
        raise OpError("action is start, stop, keep, redo, undo or state")
    if source not in (None, 'head', 'hold', 'follow'):
        raise OpError("source is 'head', 'hold' or 'follow'")
    c = {'action': action, 'name': camera, 'countdown': countdown}
    if source:
        c['source'] = source
    if t0 is not None:
        c['t0'] = t0
    if t1 is not None:
        c['t1'] = t1
    return page_cmd(scene, 'cam_record', c, timeout=30 + (countdown or 0))


@op(mutates=True)
def stage_control_set(scene: str, person: str, part: str, mode: str = 'default', joint: str | list = None,
                      at: str | list = None, scale: float = None, touch: bool = False) -> str:
    """Change what drives one part of a person, now, during a Follow too (page command: control_set). The built-in map
    stays the base (the user's head drives head and spine, the wrists the arms, the fingers the fingers, legs step or
    sit); a drive takes one part over. Modes: 'effector' (arms and legs) reaches for a target that moves as joint=
    moves, relative to where both were when it bound (his feet acted by the user's hands: part 'leg_l', joint 'hand_l');
    'pin' (arms and legs) reaches for at= and stays; 'mimic' copies the turn of joint= since it bound, spread down the
    chain, or 1:1 with a list of joints, one per bone. A hand that drives another part lets go of its own arm and
    fingers (they hold). Drives last for the page's session; stage_control_map reads or applies a whole map,
    stage_follow_anchor pins hips and feet. Replies with the page's JSON {person, part, mode, joint, waiting, drives}.
    Emits: control_set, control_bound.

    Args:
        person: the person whose part to drive.
        part: a part of the actor's rig (stage_actor_profile(person) lists them; on people: head, spine, arm_l, arm_r,
            leg_l, leg_r, fingers_l, fingers_r, thumb_l, index_l, ...).
        mode: 'hold' (keeps its pose now, riding with the body), 'effector', 'pin', 'mimic' (see above) or 'default'
            (back to the built-in map).
        joint: for effector and mimic, the user's joint: 'head', 'hand_l', 'hand_r' or 'hand_r:<webxr joint>' (e.g.
            hand_r:index-finger-tip); for mimic also a list.
        at: for 'pin': an object, [x, y, z] Blender metres, or 'here'; the part reaches for it and stays.
        scale: for 'effector': multiplies the motion; None: 1:1.
        touch: for 'effector': True shows a ball in front of the user and binds when that hand reaches it.
    """
    from .rigs import MODES
    if mode not in MODES:
        raise OpError(f"mode is one of {MODES}")
    if mode in ('effector', 'mimic') and not joint:
        raise OpError(f"{mode} needs joint= 'head', 'hand_l', 'hand_r' or 'hand_r:<webxr joint>'")
    if mode == 'pin' and at is None:
        raise OpError("pin needs at= an object, [x, y, z] in Blender metres, or 'here'")
    return page_cmd(scene, 'control_set', {'person': person, 'part': part, 'mode': mode, 'joint': joint, 'at': at,
                                           'scale': scale, 'touch': touch or None}, timeout=30)


@op(mutates=True)
def stage_control_map(scene: str, person: str, preset: str = None, drives: list = None, clear: bool = False) -> str:
    """Read or set a person's whole control map (page command: control_map). With nothing else: the drives now, the
    presets saved in the actor's profile, and their pins. Applying a preset or drives changes how the person moves from
    now on (this page session); a map named "default" applies by itself when a Follow starts and nothing was set. Reach
    for it for many drives at once; stage_control_set sets one, stage_actor_map_save saves a map to the actor. Replies
    with the page's JSON {person, drives, presets, pins}. Emits: control_map, control_set, control_bound.

    Args:
        person: the person whose map to read or set.
        preset: a map saved in the actor's profile to apply (its pins and drives).
        drives: a list of {part, mode, joint, at, scale, touch} (as stage_control_set takes them), applied in order.
        clear: True first gives every part back to the built-in map.
    """
    return page_cmd(scene, 'control_map', {'person': person, 'preset': preset, 'drives': drives, 'clear': clear or None}, timeout=30)


@op()
def stage_actor_pose(scene: str, person: str, t: float = None) -> str:
    """Show where a person's joints are, in Blender metres (page command: actor_pose): pelvis, spine_03, head,
    lowerarm_l/r, hand_l/r, calf_l/r, foot_l/r. While the user follows them: now. While a take plays on them: at t
    seconds of the take. Otherwise: their start pose (stage_actor_start; 'rest' when none), i.e. frame 0 of the next
    Follow. Read only. Check contact numerically: the pelvis over the seat top, the hands on the bar top. `short` names
    the limb ends that could not reach their target in that pose and by how many metres (a hand driven past arm's length
    stops at full reach): {"hand_l": 0.04} means the left hand is 4 cm short of where it was sent. Replies with the
    page's JSON {person, joints, short, start, take, t}.

    Args:
        person: the person to read.
        t: for a playing take, the take's second; None: the frame playing.
    """
    return page_cmd(scene, 'actor_pose', {'person': person, 't': t}, timeout=30)


@op(mutates=True)
def stage_actor_part(scene: str, person: str, part: str = None, show: bool = True, move: list = None,
                     seconds: float = 0, reset: bool = False) -> str:
    """Show, hide or slide a worn part of a person's body (page command: actor_part): a piece of costume that is its own
    mesh in the body's file (glasses, a mask, a hat), skinned to one bone. A slid part keeps riding its bone, so it nods
    with the head. Glasses off, then the mask down: part='glasses', show=False, then part='mask', move=[0, -0.25, 0.05],
    seconds=1.2, show=False. Kept per person while the page is open, through rests and takes. Not saved with the scene
    and not in takes: give it again after a reload. Reach for it for costume changes on a body; stage_object_set moves
    whole objects. Replies with the page's JSON {person, part, meshes, show, seconds}. Emits: actor_part (when a slide
    ends).

    Args:
        person: the person wearing it.
        part: the piece's mesh name (a wrong one lists the body's meshes); needed unless reset.
        show: False hides it (after the slide, with move); True with no move puts it back.
        move: [side, up, front] metres in the person's frame (side to their right) to slide it from where it sits.
        seconds: how long the slide takes.
        reset: True puts every part back.
    """
    if not reset and not part:
        raise OpError('part: the mesh name of the piece (or reset=True)')
    return page_cmd(scene, 'actor_part', {'person': person, 'part': part, 'show': show, 'move': move,
                                          'seconds': seconds, 'reset': reset or None}, timeout=30)

TYPED = {'follow': 'stage_follow', 'replay_input': 'stage_take_replay', 'trail': 'stage_trail', 'cam_record': 'stage_camera_record', 'embody': 'stage_embody', 'behaviours': 'stage_behaviours', 'behaviour_run': 'stage_behaviour_run', 'behaviour_state': 'stage_behaviour_state', 'music_time': 'stage_music_time', 'load_set': 'stage_set_load', 'actor_pose': 'stage_actor_pose', 'actor_part': 'stage_actor_part', 'key_interp': 'stage_key_interp', 'control_set': 'stage_control_set', 'control_map': 'stage_control_map', 'perform': 'stage_perform', 'follow_anchor': 'stage_follow_anchor', 'take_keep_last': 'stage_take_keep_last', 'take_keep_recent': 'stage_take_keep_recent', 'ack': 'stage_voice_ack', 'actor_follow': 'stage_actor_follow', 'actor_play': 'stage_actor_play', 'actor_stop': 'stage_actor_stop', 'anchor': 'stage_anchor_set', 'anchor_release': 'stage_anchor_release', 'prop_pin': 'stage_prop_pin', 'grab_mode': 'stage_grab_mode', 'grab_rule': 'stage_grab_rule', 'anim_clear': 'stage_anim_clear', 'anim_save': 'stage_anim_save', 'ask': 'stage_ask', 'clear_markers': 'stage_markers_clear', 'clock': 'stage_clock_set', 'cue': 'stage_cue_set', 'cue_remove': 'stage_cue_remove', 'cues_clear': 'stage_cues_clear', 'cues_list': 'stage_cues_list', 'deselect': 'stage_object_deselect', 'drop': 'stage_object_drop', 'eyecam': 'stage_view_eyecam', 'focus': 'stage_view_focus', 'gallery_add': 'stage_gallery_add', 'goto': 'stage_person_goto', 'goto_camera': 'stage_camera_goto', 'growth': 'stage_growth_set', 'highlight': 'stage_object_highlight', 'key': 'stage_key_set', 'key_delete': 'stage_key_delete', 'light': 'stage_light_set', 'material': 'stage_material_set', 'surface': 'stage_surface', 'pointer': 'stage_pointer', 'on_air': 'stage_on_air', 'world_reload': 'stage_world', 'gestures_reload': 'stage_gesture_set', 'look_through': 'stage_view_look_through', 'marker': 'stage_marker_set', 'music': 'stage_music', 'panel': 'stage_panel_show', 'panel_close': 'stage_panel_close', 'reload': 'stage_scene_reload', 'say': 'stage_say', 'scene_go': 'stage_scene_go', 'scene_list': 'stage_scene_list', 'select': 'stage_object_select', 'set': 'stage_object_set', 'sky': 'stage_sky_set', 'snapshot': 'stage_view_snapshot', 'stream': 'stage_stream', 'take_start': 'stage_take_start', 'take_stop': 'stage_take_stop', 'take_view': 'stage_take_view', 'take_view_clear': 'stage_take_view_clear', 'timeline': 'stage_timeline_show', 'trees_reload': 'stage_trees_reload', 'undo': 'stage_edit_undo', 'voice_rec': 'stage_voice_note', 'walk': 'stage_view_walk', 'waypoint': 'stage_waypoint_set', 'waypoint_go': 'stage_waypoint_go', 'waypoint_remove': 'stage_waypoint_remove', 'waypoints_clear': 'stage_waypoints_clear', 'waypoints_list': 'stage_waypoints_list'}
