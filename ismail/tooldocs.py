"""What an agent reads about each op as an MCP tool, from the op's own docstring, in one place (hq:D-257).

An op documents its arguments in an `Args:` block at the end of its docstring, one `name: what it is` entry per
argument, a longer entry's further lines indented under it:

    Args:
        stem: the stem whose metrics to show: 'mix', or a stem the comparison holds (cmp_summary lists them).
        id: a stored comparison's id (cmp_list); default the latest.

The MCP server (mcp_server._wrap) puts each entry in that argument's schema description and leaves the block out of
the tool description, so an agent reads each fact once. An argument with no entry takes COMMON's line for its name;
COMMON holds only names that mean the same in every op. `python -m ismail help <op>` still prints the whole
docstring. tests/test_tooldocs.py holds the ops to it.
"""
import inspect
import re

COMMON = {
    'project': "Song name ('my_song', in the songs folder) or a project folder path.",
    'scene': "Scene name: a folder a running stage server serves (stage_status lists them).",
    'scenes': "A song's scenes folder, one subfolder per scene.",
}

# MCP tool hints (hq:D-257), from reading each op's code. READ_ONLY: the call changes nothing that lasts or that anyone
# sees (an analysis cache aside); an op that moves a shared cursor (the live news, listen_* news, a stage listener's
# since=) is not on it. OPEN_WORLD: the call reaches a service off this machine and its tailnet (Discord, stream
# sites, downloads). An op on neither list writes something, locally. Leave a new op off READ_ONLY until it is sure.
READ_ONLY = frozenset('''
    align analyze_bars analyze_chords analyze_contour analyze_drums analyze_envelope analyze_feel
    analyze_formants analyze_grid analyze_key analyze_melody analyze_notes analyze_overview analyze_pitches
    analyze_roll analyze_sections analyze_silence analyze_spectrum analyze_structure analyze_swing
    analyze_timbre analyze_tuning analyze_voice_heard automation_read chat_read cmp_arrangement cmp_bars
    cmp_list cmp_sections cmp_summary cmp_worst cmp_zoom compare config_get deck_cost exam_picture_score
    feedback_list feedback_read feedback_wait fx_help fx_stack_list fx_stack_load grant_check grant_list
    hub_presence hub_read hub_status instrument_help instrument_show kit lexicon_find lexicon_view listen_read
    live_parity machine_disk machine_status midi_ports midi_sources notes_clash notes_read ops_find phone_hum
    phone_presence phone_status phone_timeline playbook presets_list project_info region_measure request_list
    request_next request_where samples_list sketch_wait sound_compare sound_list stage_actor_pose
    stage_actor_profile stage_capture_status stage_cues_list stage_gestures stage_music_time stage_on_air_log
    stage_performance stage_presence stage_scene_list stage_sets stage_status stage_take_sync stage_takes
    stage_waypoints_list stem_parts stream_look stream_page stream_status tell_check tell_show venue_list
    version voice_help voices_list
'''.split())

OPEN_WORLD = frozenset('''
    batch chat_read chat_say chat_watch hub_edit hub_place hub_read hub_say hub_start hub_stop hub_watch
    request_mark samples_fetch stream_callout stream_end stream_go stream_panel stream_scene stream_start
    stream_stop stream_text stream_visual venue_remove venue_set
'''.split())

_ARGS = re.compile(r'^Args:\s*$', re.M)
_ENTRY = re.compile(r'^ {4}(\w+):\s*(.*)$')


def split(fn):
    """(tool description, {argument: its own description}) from fn's docstring. With no Args block the description
    is the whole docstring and the dict is empty."""
    doc = inspect.getdoc(fn) or ''
    m = None
    for m in _ARGS.finditer(doc):
        pass
    if m is None:
        return doc, {}
    args, cur = {}, None
    for line in doc[m.end():].splitlines():
        e = _ENTRY.match(line)
        if e:
            cur = e.group(1)
            args[cur] = e.group(2).strip()
        elif cur and line.startswith(' ' * 5):
            args[cur] += ' ' + line.strip()
        elif line.strip():
            cur = None
    return doc[:m.start()].rstrip(), args


def params(fn):
    """{argument: description or None} for every argument of fn, from its Args block, else COMMON."""
    _, args = split(fn)
    return {p: args.get(p) or COMMON.get(p) for p in inspect.signature(fn).parameters}


def hints(name):
    """The MCP ToolAnnotations fields for an op: whether it only reads, and whether it reaches off this machine."""
    return {'readOnlyHint': name in READ_ONLY, 'openWorldHint': name in OPEN_WORLD}
