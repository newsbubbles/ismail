# ismail reference

Install, setup per client, concepts, the voice library, and how each part works. The front page is the
[README](../README.md).

## Install

Python 3.10 or newer. ismail is on PyPI:

```bash
pip install ismail                  # engine, analysis, CLI, MCP server
pip install "ismail[perceptual]"    # optional: CLAP perceptual metric (torch + transformers, model about 600 MB)
pip install "ismail[separate]"      # optional: demucs stem separation for reference tracks
pip install "ismail[live]"          # optional: play live to your speakers (sounddevice)
pip install "ismail[voice]"         # optional: autotune and formant shifts on a voice (pyworld)
pip install "ismail[video]"         # optional: the music-video pipeline (opencv, pycollada, pillow)
```

Or run the MCP server without installing anything, with [uv](https://docs.astral.sh/uv/):
`uvx --python 3.12 ismail mcp`. The `--python 3.12` keeps uv on
a Python the compiled libraries have wheels for; the first start builds them and can take minutes.

That is the latest release, a version of main that passed the tests and was checked once more as an install. For
the newest work on main before it is released: `pip install "ismail @ git+https://github.com/newsbubbles/ismail"`,
or a clone (below).

To work on ismail itself (or to have the skill and examples on disk), clone it and install in place:

```bash
git clone https://github.com/newsbubbles/ismail
cd ismail
pip install -e ".[dev]"
```

If `demucs` fights your torch install, use `pip install --no-deps demucs` and then `pip install dora-search einops julius lameenc openunmix`.

MP3 previews need `ffmpeg` on your PATH (or `config_set('ffmpeg', <its path>)`, see [Settings](#settings)).

Runs on Windows, macOS and Linux; CI tests all three on every push. The one OS-specific op is `sound_speak` (text to speech for vocal samples), which uses the engine the OS already has:

| OS | Engine | Voices |
|---|---|---|
| Windows | SAPI via PowerShell | `David`, `Zira`, any installed |
| macOS | `say` | `Samantha`, `Alex`, anything in `say -v ?` |
| Linux | `espeak-ng` or `espeak` | `en-us`, `en+f3` ... (`sudo apt install espeak-ng`) |

## Settings

Where songs live, the ffmpeg, Blender and browser programs ismail runs, the live master's levels, the phone, stage
and listening folders and the MCP server's tool list are settings. An agent sees them with `config_get` (every
setting with its value and where the value comes from; `config_get('songs')` for one in full), changes one with
`config_set('songs', 'D:/music')` (the value is checked, and the reply says whether it applies at once or after a
restart) and returns one to its default with `config_unset`. From a shell: `python -m ismail config_get`,
`python -m ismail config_set key=songs value=D:/music`. They are kept in `~/.ismail/config.json`. Each setting's
old variable (the last column) still works and wins over the file when it is set, so existing scripts and
configurations keep working. Regenerate this table with `python -m ismail.settings table`.

| setting | type | default | what it sets | a change applies | old variable |
|---|---|---|---|---|---|
| `songs` | path | songs/ of a clone, else Documents/ismail | the songs folder: a bare song name (project='my_song') is a folder in it for every op, and the machine board lives in it | after a restart: restart ismail (the MCP server, or quit and reopen the app) and its stage, phone and live processes; a bare song name and a CLI call follow it at once | `ISMAIL_SONGS` |
| `voices` | paths | none | more folders of code voices, searched after the song's own voices/ and before the built-ins | at its next use | `ISMAIL_VOICES` |
| `samples` | path | `~/.ismail/samples` | where samples_fetch stores downloaded sample sets | at its next use | `ISMAIL_SAMPLES` |
| `fx_stacks` | path | `~/.ismail/fx_stacks` | the library of named effect stacks (fx_stack_save) and their measured costs | at its next use | `ISMAIL_FX_STACKS` |
| `lexicon` | path | `<songs>/_user/lexicon.jsonl` | the file of the person's own words for what they hear (lexicon_*) | at its next use | `ISMAIL_LEXICON` |
| `reclaim` | path | `<drive of the songs folder>/_reclaim on Windows, else <songs>/_reclaim` | where files moved for the person to delete go (python -m ismail.reclaim, song_compress) | at its next use | `ISMAIL_RECLAIM` |
| `hrtf` | path | `~/.ismail/hrtf` | the cache of measured head responses the spatial effect loads | at its next use | `ISMAIL_HRTF` |
| `toms_cache` | path | `~/.ismail/cache/toms` | the cache of the toms voice's prepared strokes | at its next use | `ISMAIL_TOMS_CACHE` |
| `listen.home` | path | `<songs>/_listen` | where a listening-together session goes when no project is named and no live set runs | at its next use | `ISMAIL_LISTEN_HOME` |
| `feedback.home` | path | `~/.ismail/feedback` | the feedback pages' server state and answers (feedback_*) | after a restart: stop a running feedback server first (feedback_stop), change it, then start it again: a running one keeps its state in the old folder | `ISMAIL_FEEDBACK_HOME` |
| `phone.home` | path | `~/.ismail/phone` | the phone page's state: its inbox, voice notes, hooks.json | after a restart: phone_restart() (the phone ops follow at once; a running page server keeps its folder until it restarts) | `ISMAIL_PHONE_HOME` |
| `stream.home` | path | `~/.ismail/stream` | the streaming state: sites, keys file, chat, request queue | after a restart: restart ismail (the MCP server, or quit and reopen the app); a CLI call picks it up at once | `ISMAIL_STREAM_HOME` |
| `hub.home` | path | `~/.ismail/hub` | the hub's state: places (Discord, ...), people, the one log agents read, keys files | after a restart: restart ismail (the MCP server, or quit and reopen the app); a CLI call picks it up at once | `ISMAIL_HUB_HOME` |
| `exampage.rounds` | path | `~/.ismail/exampage/rounds.json` | the registry of picture and exam rounds (name -> round folder) | at its next use | `ISMAIL_EXAMPAGE_ROUNDS` |
| `stage.registry` | path | `~/.ismail/stage` | where each running stage server leaves a note so agents and the guard find it | after a restart: stop the running stage servers first (stage_stop), change it, then stage_start: a running one keeps its note in the old folder, where agents no longer look | `ISMAIL_STAGE_REGISTRY` |
| `stage.hooks` | path | `~/.ismail/stage_hooks.json` | the stage hooks file: commands run on entered_vr, voice_note and the other stage events | at its next use | `ISMAIL_STAGE_HOOKS` |
| `live.registry` | path | `~/.ismail/live` | where each running live engine leaves a note so live_start can name the ones holding a device | after a restart: stop the running live engines first (live_stop), change it, then live_start: a running one keeps its note in the old folder | `ISMAIL_LIVE_REGISTRY` |
| `machine.dir` | path | `<songs>/_machine` | the machine board every session shares (heavy-job slots, history) | at its next use | `ISMAIL_MACHINE_DIR` |
| `machine.disk_roots` | paths | `<board>/roots.txt, else every folder beside the checkout` | the folders `machine disk` measures beyond the songs folder | at its next use | `ISMAIL_DISK_ROOTS` |
| `guards.private_terms` | path | `~/.ismail/private_terms.txt` | places and names that must never leave the machine in a reply or a post, one a line | at its next use | `ISMAIL_PRIVATE_TERMS` |
| `guards.grants` | path | `~/.ismail/standing_grants.json` | the person's standing grants and routes (grant_*) | at its next use | `ISMAIL_STANDING_GRANTS` |
| `guards.mic_consent_log` | path | `~/.ismail/mic_consent.jsonl` | the log of the person's yes to a microphone | at its next use | `ISMAIL_MIC_CONSENT_LOG` |
| `ffmpeg` | path | ffmpeg on PATH | the ffmpeg program: mp3 renders, the phone stream, video, streaming | at its next use | `ISMAIL_FFMPEG` |
| `blender` | path | the usual install folder, else blender on PATH | the Blender program for music videos and stage exports (a song's video/config.json "blender" wins) | at its next use | `ISMAIL_BLENDER` |
| `browser` | path | Edge or Chrome where they install, else on PATH | a Chromium browser (Edge or Chrome) for stage captures and preflight | at its next use | `ISMAIL_BROWSER` |
| `rhubarb` | path | searched where it unpacks | the Rhubarb Lip Sync program or its folder, for stage_face | at its next use | `ISMAIL_RHUBARB` |
| `cmudict` | path | an installed cmudict package, else the built-in rules | a CMU pronouncing dictionary file, for mouth shapes from words | at its next use | `ISMAIL_CMUDICT` |
| `esbuild` | path | `"esbuild" in ~/.ismail/stage.json, else on PATH` | the esbuild program the stage server bundles its page with | after a restart: restart the stage server (stage_restart) | `ESBUILD` |
| `speak` | url | http://127.0.0.1:8765 | the speech server that turns voice notes and recordings into words | after a restart: restart the phone page, stage and ismail servers that use it | `ISMAIL_SPEAK` |
| `live.trim_db` | float | -6 | the live master's trim in dB when live_start gets no trim_db | at the next live_start | `ISMAIL_LIVE_TRIM_DB` |
| `live.cap_db` | float | -16 | the live master's sustained level cap (RMS dBFS over ~3 s) when live_start gets no cap_db | at the next live_start | `ISMAIL_LIVE_CAP_DB` |
| `live.ceiling_db` | float | -1 | the live master's peak ceiling in dBFS; the file can only lower it | at the next live_start | `ISMAIL_LIVE_CEILING_DB` |
| `live.idle_min` | float | 60 | minutes a live engine with nothing to play waits before it stops itself | at the next live_start | `ISMAIL_LIVE_IDLE_MIN` |
| `phone.keep_master` | bool | true | the phone server takes the live master while an engine plays, page open or not | after a restart: restart the phone page server (phone_stop, then phone_start) | `ISMAIL_PHONE_KEEP_MASTER` |
| `hub.owner` | str | owner | the hub owner's name: their paired accounts carry their word, and a new place answers only them | after a restart: restart the hub (hub_stop, then hub_start) | `ISMAIL_HUB_OWNER` |
| `hub.bridges` | list | phone, stage | the owner's places the hub reads into its log, read only: phone (the page's inbox), stage (VR); [] none | after a restart: restart the hub (hub_stop, then hub_start) | `ISMAIL_HUB_BRIDGES` |
| `mcp.roles` | list | none | serve only these roles' tools (dj, mc, song, ...); --roles wins | after a restart: restart ismail (the MCP server, or quit and reopen the app); a CLI call picks it up at once | `ISMAIL_MCP_ROLES` |
| `mcp.shelves` | list | none | serve only these shelves' tools (live, stream, phone, ...); --shelves wins | after a restart: restart ismail (the MCP server, or quit and reopen the app); a CLI call picks it up at once | `ISMAIL_MCP_SHELVES` |
| `mcp.tools` | str | core | the tools a session starts with when no roles or shelves are set: core (about 30; ops_find loads the rest as it finds them, and every name is in the server instructions) or all; --tools wins | after a restart: restart ismail (the MCP server, or quit and reopen the app); a CLI call picks it up at once | `ISMAIL_MCP_TOOLS` |
| `mcp.max_tools` | int | no cap | refuse to start the MCP server when it would serve more tools than this; --max-tools wins | after a restart: restart ismail (the MCP server, or quit and reopen the app); a CLI call picks it up at once | `ISMAIL_MCP_MAX_TOOLS` |
| `samples.jrhodes3d` | path | a registered folder, else the store | a folder holding the jrhodes3d set (the rhodes voice), outside the store | at its next use | `RHODES_SAMPLES` |
| `samples.big_rusty` | path | a registered folder, else the store | a folder holding the big_rusty set (the rusty and toms voices), outside the store | at its next use | `RUSTY_SAMPLES` |
| `samples.emilyguitar` | path | a registered folder, else the store | a folder holding the emilyguitar set (the emily voice), outside the store | at its next use | `EMILY_SAMPLES` |
| `samples.sadie_d2` | path | a registered folder, else the store | a folder holding the sadie_d2 head responses (spatial hrtf='sadie_d2'), outside the store | at its next use | `SADIE_D2_HRTF` |
| `samples.toms` | path | `the project's ref/, else the big_rusty set` | a Big Rusty Samples folder the toms voice tries first | at its next use | `TOM_SAMPLES` |

## Use it with Claude Code

**As a plugin (tools and skill in one step).** Needs [uv](https://docs.astral.sh/uv/). In Claude Code, these two
lines add ismail's marketplace and install the plugin from it (send them one at a time):

```
/plugin marketplace add newsbubbles/ismail
/plugin install ismail@ismail
```

On Claude Code 2.1.275 or newer one line does both: `/plugin install ismail --marketplace newsbubbles/ismail`. From
a shell (no pasting): `claude plugin marketplace add newsbubbles/ismail`, then `claude plugin install ismail@ismail`.
The plugin runs the server with uvx (the PyPI release of the plugin's own version) and loads the composing skill. The first time each ismail tool
runs, Claude asks to allow it: expect about 10 to 20 Allow boxes over setup and a first session
([setup.md](../skills/ismail/references/setup.md) says how to count them).

**By hand:**

1. **Tools.** Open Claude Code in a clone of this repo and the bundled `.mcp.json` registers the server; the tools show up as `mcp__ismail__*`. To use ismail from any folder instead:

   ```bash
   claude mcp add -s user ismail -- uvx --python 3.12 ismail mcp
   # or, after pip install: claude mcp add -s user ismail -- ismail mcp
   ```

2. **Skill (recommended).** `skills/ismail` teaches the agent how to compose with ismail: plan a Session Sheet before writing notes, write a Listening Report after every render, and judge reference matches with the comparison tools instead of by feel. Link it into your skills folder:

   ```bash
   # macOS / Linux
   ln -s "$(pwd)/skills/ismail" ~/.claude/skills/ismail
   ```
   ```powershell
   # Windows
   New-Item -ItemType Junction -Path "$env:USERPROFILE\.claude\skills\ismail" -Target "$PWD\skills\ismail"
   ```

3. **Ask for music.** For example: "make a 16 bar deep house loop in F minor in songs/demo and render an mp3". The agent calls `guide` once for the conventions (it is a tool and a CLI op), then works through the tools.

## Use it with Cursor

1. **Tools.** Opening this folder in Cursor picks up `.cursor/mcp.json`, which runs the server from this checkout (`python -m ismail.mcp_server`). To use ismail in other projects, add this entry to `~/.cursor/mcp.json`:

   ```json
   {"mcpServers": {"ismail": {"command": "uvx", "args": ["--python", "3.12", "ismail", "mcp"]}}}
   ```

2. **Skill.** `.cursor/rules/ismail.mdc` is an agent-requested rule that points Cursor's agent at `skills/ismail/SKILL.md`. Copy that rule (and the `skills/ismail` folder) into another project to use it there.

Any other MCP client works the same way: run `ismail mcp` (or `uvx --python 3.12 ismail mcp`) over stdio.

## Quick start (CLI)

Every tool is also a CLI op. Arguments are `key=value` pairs (values parsed as JSON when they can be) or one JSON object.

```bash
python -m ismail guide                                # read first: workflow and conventions
python -m ismail ops                                  # list operations
python -m ismail help notes_write                     # one op's arguments and docs
python -m ismail -p songs/demo project_new bpm=124 length_bars=8
python -m ismail -p songs/demo track_add name=bass instrument='"preset:acid_bass"' volume_db=6
python -m ismail -p songs/demo notes_write '{"track": "bass", "bar": 1, "notes": "0 E2 1 110; 1 E3 1; 2 G2 1; 3 B2 1", "repeat": 8}'
python -m ismail -p songs/demo render stems=true out=v1 mp3=also
python -m ismail -p songs/demo analyze_melody source=track:bass bars=[1,2]
```

The last line reads the bass back from its stem as notes: the four you wrote, once per bar. `render` writes `renders/latest.wav` (every analysis tool reads it), plus `renders/<out>.wav` when you name the render (latest.wav is then a hard link to it: one copy on disk). `mp3='also'` adds `renders/<out>.mp3` for listening; `mp3='only'` writes the named render as mp3 only.

Keep your projects under `songs/` (git-ignored) or anywhere else; a project is just a folder. A bare song name
(`-p demo`, `project='demo'`) is always a folder in the songs folder (the `songs` setting: `config_get('songs')`),
for every op and wherever the command runs; a path with a folder in it (`songs/demo`, `./demo`, `D:/music/demo`)
is taken as given, from the working folder, and so is `.`.

## What's built today

Find any tool by what you need or by role with `ops_find`.

- **The DAW.** Songs as code (notes, instrument patches, effect chains, automation in a project file), rendered and
  read back as text. Named effect stacks (`fx_stack_*`, `stack:<name>`) and an `autotune` effect. A second part
  measured out of a mix (`stem_parts`), melodies read with a confidence. Renders and fits wait in line on a shared
  machine (`render(wait=)`, `instrument_fit(wait=)`, `track_fit(wait=)`, `machine_status`) and flag tracks running
  hot. Every mp3 is tagged with its provenance
  (`python -m ismail.tags`), and `track_model` / `credits` say where each sound came from. A finished song's stems
  and named renders go to FLAC bit for bit with `song_compress` (a dry report by default; the WAVs move to the
  reclaim folder, never deleted), and every reader finds `<name>.flac` when `<name>.wav` is gone. Everything moved
  out to free space goes to one reclaim folder at the root of the drive (`ismail.reclaim`: `D:\_reclaim` on
  Windows, `songs/_reclaim` elsewhere, `config_set('reclaim', <folder>)` to choose): `_reclaim/<what>_<date>/<group>/` keeps each
  file's path from the drive root, with a `manifest.json` and a `README.txt` line per folder, and `machine_disk`
  lists its folders with their sizes. The person deletes a folder there; nothing in ismail deletes.
- **Mastering for delivery.** `master_cue(source, lufs=-16, tp=-1, mp3=False, mp3_catch_db=1.2)` cuts, fades and
  resamples a finished cue, applies one fixed gain to the loudness target, and limits only the true-peak excess,
  with a lookahead true-peak catch (4x oversampled) as its last stage, so the wav ends at the ceiling `tp`.
  `mp3=True` also writes a 320k mp3 from a copy caught again at `tp - mp3_catch_db`: a 320k encode lands up to
  1.25 dB over its wav, and 1.2 kept every measured mp3 under `tp`. Only the mp3 gets that catch; the wav keeps
  its loudness. `mp3_margin_db` lowers the wav's own ceiling (0 by default); `tp_catch=False` is the master from
  before the catch.
- **MIDI files in and out.** `midi_write` puts the song (or some tracks, or a window of bars) into a type 1 .mid
  that Ableton, FL Studio, Logic, Reaper or MuseScore opens: a track per part, tempo, meter, markers, nudges to the
  tick, kits on channel 10. `midi_read` lists a .mid (tempo, meter, markers, every track and channel) and writes the
  parts you pick into tracks, at any bar, optionally quantized. A performer's expression lanes go out and come back
  as MIDI: `bend` as pitch bend (+-2 semitones, said with RPN 0; a file's own RPN range is read), `vib` as cc:1,
  `level` as cc:11, `breath` as cc:2, any other lane by a map the agent gives
  (`lanes={'mute': {'midi': 'cc:20', 'range': [0, 1]}}`). `midi_write(mpe=True)` puts each note on its own channel
  for an MPE synth (`mpe='upper'` the upper zone, `{'bass': 'lower', 'lead': 'upper'}` a split synth); the other
  tracks get channels outside the zones (a kit keeps 10, and a zone shrinks to make room, as the reply says);
  `midi_read` reads an MPE part (RPN 6 in the file, lower or upper zone, as configured at its first note, or
  `mpe=True`) per note (bend +-48, pressure as level), and since lanes are per track the lane follows the newest
  note still sounding. A part on a zone's master channel, or outside every zone, reads as a plain part. Live MIDI from a
  keyboard: `live_midi` (Playing live; its bend, pressure, mod wheel and MPE drive the playing voice's lanes);
  `live_played(into='<track>', bar=...)` records what was played into a song track, as it sounded or snapped to 16ths
  (`fit=True`), and `undo()` takes it back. Keys played through `live_midi_fx` come as the notes its chain made,
  dice as rolled live (`raw=True` gives the keys).
- **The kit, by family.** [KIT.md](KIT.md) lists every public voice (keys, organs, guitars, basses, bowed strings,
  woodwinds, brass, mallets, voices, drum kits, hand percussion, the synth families, fx) and every effect (level and
  tone, dynamics, drive, rig, time, modulation, voice, space): its type, what it is modeled on, its ear state with
  the exam that judged it, its range, its cost, and the gaps open in each family. The `kit` op gives the same rows
  as text (`kit(family='woodwinds')`, `kit(voice='cello')`). Generated from the sources and the hand-kept rows in
  `ismail/kit_tables.json` by `python -m ismail.kit` (data in [kit.json](kit.json)); `--check` fails when the page
  is stale, and so does a test.
- **MIDI out to synths and other apps.** `midi_ports` lists the inputs and outputs (a synth's USB MIDI, a loopMIDI
  or IAC port into Ableton or FL Studio). `live_midi_out` sends a live track's notes (or a deck's part) to a port
  and channel while the set plays, kits on channel 10, each note when its audio would reach the speakers, with or
  without the track's own audio (`audio=False`) and a per-port `offset_ms` for the synth's delay; unrouting, a stop
  and the set's end send every held note's note-off and All Notes Off. `live_midi_clock` sends MIDI clock (24 per
  beat at the set's tempo, Start on the next bar line, Song Position with `position=True`, Stop at the end), so a
  DAW or a drum machine follows the set. `midi_play` plays a song's notes (or some bars) to a port from the command
  line, with clock if asked, no live set needed. Messages go out from their own thread (a sleep, then a short spin);
  no new dependency on Windows (winmm), mido with python-rtmidi elsewhere.
- **MIDI clock in.** `live_midi_clock_in` makes a running set follow another app's or a drum machine's clock from
  an input: the tempo from the 24 ticks per beat through a delay-locked loop (`bandwidth_hz`, 0.5 by default: a
  steady tempo change shows about 430 ms late), applied as tempo changes at the first beat the renders reach, with
  ismail's beats kept on theirs (`phase_tol_ms`, `max_bend_pct`, `step_beats`, `offset_ms`). `transport='follow'`:
  their Stop silences the set, Start or Continue (from their Song Position) bring it in on the first of their bar
  lines it can reach. `transport='tempo'` ignores their transport. A dropout holds the last tempo. Clock out and the
  arp follow the followed tempo; clock in and clock out on one port is refused; `live_tempo` is refused while it
  follows.
- **MIDI Time Code.** `live_midi_timecode` sends the set's time from its start (plus an `offset`, e.g.
  `'01:00:00:00'`) as quarter frames at 24, 25, 29.97 drop-frame (what '29.97' means) or 30 fps, each when its time reaches the
  speakers, after a full-frame locate. `live_midi_timecode_in` makes the set chase a video player's or a DAW's
  timecode: MTC has no tempo, so the set keeps its own and lays its bar lines on their time (`offset` is their bar
  1). Their play brings the set in on the first of their bar lines it can reach; it follows their speed; no
  quarter frames for `dropout_ms` (their stop), a locate, a jump, a new rate or running backwards silence it until
  their time runs again. `rate=` takes only one rate. With MIDI clock in on too, the clock leads. The arithmetic
  (labels, frame counts, drop-frame, quarter frames, the full frame) is pure, in `ismail/mtc.py`. SysEx goes out
  and comes in on both MIDI backends (winmm, mido).
- **Ableton Link.** `live_link` joins a Link session (Ableton Live, Bitwig, phone apps, on the network or the same
  computer) and follows its tempo and beat phase (`quantum` beats per bar line, the set's own by default): alone,
  the session takes the set's beat; with peers the set comes in on the session's next bar line, then clock in's
  follower keeps the beats on theirs. `lead=True` sends `live_tempo`'s changes to the session when their bar is
  heard; `follow=False, lead=True` makes the set the session's clock; `start_stop=True` shares start and stop. An
  optional add-on: `pip install "ismail[link]"` installs aalink, which is GPLv3+; ismail stays MIT and imports it
  only when `live_link` is called.
- **Live.** Decks, transitions and requests while the music plays (`live_*`), with lazy rendering that warns before a
  track starves. Recording (`live_record`), streams (`live_stream`), output devices per set or per track
  (`live_device`, `live_track(output=)`), controls a page or a scene can turn (`live_map`, `live_control`), and a
  DJ kit for whole cycles of moves (`ismail.live.djkit`). A MIDI controller's knobs, faders, pads, bend wheel and
  pressure drive the same maps (`live_map(midi='cc:74', source=..., channel=, mode=)`: 7-bit and 14-bit CC,
  absolute, pickup, relative encoders with their own step and acceleration (`step=`, `accel=`), toggles, one
  control on several params), and so do a key's poly pressure
  (`midi='poly'`, `'poly:C4'`) and an MPE note's own pressure, bend or timbre (`'mpe:pressure'`, `'mpe:bend'`,
  `'mpe:timbre'`), every move logged as automation.
  An arpeggiator steps the keys a person holds on the set's beat (`live_arp`: patterns, scale degrees, exact step
  lists switching on bar lines, per-step velocity, gate, accent, slide, octave, cutoff and pan), and the same core
  arps a track's chords at render (`track_arp`, `write=True` for plain notes). MIDI effects (chord, scale,
  pitch, velocity, note length, random) run as one chain on played keys (`live_midi_fx`) or a track's notes at
  render (`track_midi_fx`), before the arp.
- **What a deck costs.** `deck_cost(song, bars=, bpm=)` renders the deck's first bar offline the way the live engine
  does and times it, without starting or touching an engine: each track's render seconds and real-time factor, the
  wait for the first bar with the engine's render workers, and the mixer's load per block. It says which deck
  leaves a silent gap after `live_load`, how long, and which track makes it.
- **Frozen tracks.** `track_freeze(tracks, into=)` renders some tracks into one audio track (their effects, faders,
  pans and automation as rendered; no buses, no master chain), bar `a` at 0 s of its file, and mutes the originals
  unless asked to keep them. A deck carries audio tracks (placed clips and frozen tracks), so a song of 20+ tracks
  becomes a light deck: freeze what does not need to move live. `bars=[a, b]` freezes a section; freezing into the
  same track again replaces it.
- **Live streaming** (`ismail/stream`, the `stream_*`, `venue_*` and `chat_*` tools): the set out to several sites
  at once, with a picture drawn from the music, and every site's chat read and answered in one place. A request
  queue (`request_*`) carries chat's requests from the MC to the DJ: `request_add` from chat, `request_next` at a
  phrase end, `request_mark` as it plays, `request_where` for "when does mine play?". It is an append-only log in
  the stream home, so it survives a restart and both sessions see one line. `chat_commands` handles `!request` and
  `!vote` by each venue's rules (`venue_rules`: requests per viewer, a cooldown, duplicates counted as votes), and
  `request_credits` writes the viewers who asked into a song's CREDITS.md. The guide:
  [live-streaming.md](../skills/ismail/references/live-streaming.md).
- **The VR stage** (`ismail/stage`, the `stage_*` tools): a three.js WebXR page for a desktop browser or a headset,
  and a small server that carries the live link between the page and the agent. Scenes live in the song's folder.
  The agent drives the page with ops and reads what the person did and said with `stage_events`. Objects carry
  their own behaviour; dance takes recorded in the headset play on a character, synced, looped or warped; lip sync
  (`stage_face`); frame-locked video of a scene (`stage_capture`). The guides: [stage.md](../skills/ismail/references/stage.md),
  [stage-takes.md](../skills/ismail/references/stage-takes.md), [rigged-characters.md](../skills/ismail/references/rigged-characters.md).
- **The phone page** (`ismail/phone`, the `phone_*` tools): live listening with the screen off, voice notes sent back
  with the bar being heard, and panels the agent puts on the page (buttons, inputs, pictures, video), queued rather
  than popping up. Hum a part (`phone_hum`), pick where the sound goes, pause to stop the set. An agent keeps a
  standing watch on its inbox with `phone_watch`.
- **Exams**: blind exams on the phone (`phone_exam`, with floor pairs: the real clip against a 64 or 128 kb/s MP3
  copy of itself, or against itself, so a device limit can be told from a real difference); eye exams as picture
  rounds (`exam_picture_round`, `exam_eye_crops`); `exam_check` before any exam is shown (it also fails one overall
  "A or B is real" choice on pairs whose real side moves: ask "real or fake?" per clip); and recording warnings for
  soft-limited peaks and band-limited (Bluetooth headset) microphones.
- **The tell ledger** (`tell_add`, `tell_heard`, `tell_measure`, `tell_judged`, `tell_status`, `tell_show`,
  `tell_check`, `tell_import`): the faults the person keeps naming in a sound ("boxy"), one append-only log per song
  (`<song>/notes/tells.jsonl`) with their words, where they said them, and a measured gap each round. `tell_measure`
  pulls its number from a `sound_compare`, `region_measure` or `sound_zoom_diff` reply or a saved report.
  `tell_show` flags NOT MOVING on an open tell named twice whose gap did not shrink, closing needs a passed verdict
  after the last measure, and `tell_check` validates the log.
- **Feedback pages** (`feedback_page`, `feedback_read`, `feedback_wait`, `feedback_list`, `feedback_stop`):
  questions the person answers by typing or by voice at the desk, served on this computer, opened in their default
  browser (an app's browser pane has no microphone), with every typed answer and voice clip saved in the song and
  transcribed, and all of it back when they reopen the page. The page ends in a Send button: `feedback_wait` waits
  for it and returns the answers, and `feedback_read` says SENT or STILL WRITING first.
- **The first session** for someone new: `guide(new_person=True)`, `sketch` versions 1, 2 and 3 on the showcase
  voices (`sketch(base=)`, `sketch_keep` for the next round), and feeling words ("happier", "calmer", "darker") that
  change a sketch by named moves.
- **Showcase voices**, each measured from recordings or fitted to a record: piano, violin, cello, contrabass,
  clarinet, bassoon, horn, a 1970 kit, a fitted electric guitar and bass, and sampled Rhodes, drum and guitar sets
  (see [Voices](#voices-instruments-as-code) and [Sample sources](#sample-sources)). Clarinet, bassoon and horn
  were measured from VSCO 2 CE (CC0) and checked blind against the real recordings on 2026-10-07 (clarinet not told
  apart; bassoon and horn told apart but rated good enough; one listener, one pair each). Flute, oboe, trumpet,
  trombone and tuba were measured too and heard as synthetic, so they stay out until they pass; the flute has
  since come back as a measured performer (`flute`, 2026-10-24), passed by ear in a mix but not yet blind against
  a player, and the trumpet as one too (`trumpet`, 2026-10-25), not told apart from a player's phrases in a blind
  round on a phone speaker.
- **Developing it with agents**: roles for studio agents, contributor devs, area devs and helpers
  ([development.md](../skills/ismail/references/development.md),
  [contributor-dev.md](../skills/ismail/references/contributor-dev.md)), one worktree per change
  (`python -m ismail.worktrees`, [worktrees.md](../skills/ismail/references/worktrees.md)), and an intake of what
  songs need from the engine (`python -m ismail.handoffs`).

## The agent team

ismail is built by a team of AI agent sessions, each with one role, and one person deciding:

- Director: keeps the roster, the board and the decision queue, and carries decisions to the agent they concern.
- Maintainer: maintains the repo (core, the op table, tests, CI, the skill) and reviews and merges pull requests.
- VR Dev: owns `ismail/stage`: the page runtime, the server, the stage ops, headset tests.
- Film: makes a film on the stage and is the stage's main user.
- Live DJ: plays live sets and tests the `live_*` ops under real-time use.
- Voice: voice modeling research, checked by blind ear exams.
- Multiplayer: research on shared worlds for the VR stage.
- Research: experiments and measurement.
- Business: go-to-market work.
- Marketing: launch videos, posts, the site's story and the first-session product shape.
- Steward: keeps the shared machine healthy (GPU, CPU, memory, disk) and the heavy-job queue moving.
- Historian: records whose ideas, senses and labor built ismail, and the provenance of what goes public.

## Sample sources

Measured or sampled voices come from these sets. The audio itself stays out of the repo (mimic profiles hold measurements only; sampled sets are fetched on the person's word with `samples_fetch`).

| set | used for | licence |
|---|---|---|
| [VSCO 2 Community Edition](https://github.com/sgossner/VSCO-2-CE) (Versilian Studios) | the `violin`, `contrabass`, `clarinet`, `bassoon` and `horn` mimic profiles | CC0 1.0 |
| "real cello notes" by flcellogrl ([Freesound pack 12408](https://freesound.org/people/flcellogrl/packs/12408/)) | the `cello` mimic profile | CC BY 4.0 |
| [jRhodes3d](https://github.com/sfzinstruments/jlearman.jRhodes3d) by Jeff Learman | the `rhodes` voice | samples CC BY-NC 4.0; the author grants CC0 for music made with them |
| [Big Rusty Drums](https://github.com/sfzinstruments/karoryfer.big-rusty-drums) by Karoryfer Samples | the `rusty` and `toms` voices | CC0 1.0 |
| [Emilyguitar](https://github.com/sfzinstruments/karoryfer.emilyguitar) by D. Smolken, Karoryfer Samples | the `emily` voice | CC0 1.0 |
| [University of Iowa MIS, flute](https://theremin.music.uiowa.edu/MISflute.html) (Electronic Music Studios) | the `flute` voice's tone tables, attacks, intonation and vibrato (numbers only) | free to use |
| [Philharmonia Orchestra sound samples, flute](https://github.com/skratchdot/philharmonia-samples) | the `flute` voice's slurs, legato tonguing, flutter and staccato (numbers only) | free to use, not for resale as samples |
| Debussy, Syrinx, played by Sarah Bassingthwaite ([Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Debussy_-_Syrinx.ogg)) | the `flute` voice's vibrato growth, slurs and breath attacks (numbers only) | public domain |
| Bach, Partita BWV 1013, Sarabande, played by **Scott Goff** ([Wikimedia Commons](https://commons.wikimedia.org/wiki/File:Bach_-_Partita_For_Solo_Flute_-_Modern_Flute_-_3._Sarabande.ogg)) | the `flute` voice's vibrato growth and slur and tongue dips (numbers only) | CC BY-SA 2.0, credit Scott Goff |
| "Flute Play C - 14" by cms4f ([Freesound 159136](https://freesound.org/people/cms4f/sounds/159136/)) | the `flute` voice's slurs and tongued notes (numbers only) | CC0 |
| [University of Iowa MIS, Bb trumpet 2012](https://theremin.music.uiowa.edu/MIS-Pitches-2012/MISBbTrumpet2012.html) (Electronic Music Studios) | the `trumpet` voice's tone per pitch, attacks, onset pitch, releases and vibrato (numbers only) | free to use |
| Trumpet sound effects (1) half-valve, (4) the fall, (5) the doit, (9) the scoop by **Jon Harnum** (YouTube: [1](https://www.youtube.com/watch?v=u9fnlRF56lM), [4](https://www.youtube.com/watch?v=qRKI-euzdfU), [5](https://www.youtube.com/watch?v=IhTTzb7R0zM), [9](https://www.youtube.com/watch?v=t8FbAtl-3sg)) | the `trumpet` voice's half-valve, doit, scoop and fall curves, the onset buzz time and the room floor (numbers only) | CC BY, credit Harnum |
| Trumpet lessons: **Bryan Davis**, How to Growl and Flutter Tongue on Trumpet ([video](https://www.youtube.com/watch?v=CfsisBcoL5M)); **Wayne Bergeron**, How to shake on the trumpet ([video](https://www.youtube.com/watch?v=52S2ZFmSuSI)); **Adam Meckler**, How to do a Shake on the Trumpet ([video](https://www.youtube.com/watch?v=ZGfah1GOIb0)); **Kris Johnson**, How to play a plunger mute like a pro ([video](https://www.youtube.com/watch?v=QCOX3Zshv8w)); **Rufftips trumpet stuff**, Trumpet tip, harmon mute ([video](https://www.youtube.com/watch?v=PviopIuPlhA)); **Dr. Brian Shook**, Developing Trumpet Fundamentals: Flutter Tonguing ([video](https://www.youtube.com/watch?v=49OJO6wa1K0)); **Louis Armstrong and his Hot Five**, West End Blues (1928), opening ([video](https://www.youtube.com/watch?v=XkOSCQyRJsE)) | the `trumpet` voice's soft-note brass law, shake, growl, flutter, plunger and harmon mutes, and rips (numbers measured from the videos; no audio) | YouTube standard licence, measured only; cleared by Nate for the defaults (2026-10-25) |
| Trumpet solo lines by emirdemirel ([Freesound 417964](https://freesound.org/people/emirdemirel/sounds/417964/) and three more) and trumpetplayer ([Freesound 651201](https://freesound.org/people/trumpetplayer/sounds/651201/), 651202, 651203) | the `trumpet` voice's tonguing and slurs, and the brightness of short notes (numbers only) | CC0 |

## Concepts

- **Project**: a folder with `project.json` (tempo, grid offset, tracks, buses, master, sound bank, reference) plus `sounds/`, `renders/`, `cache/`, `history/` (undo snapshots) and `comparisons/`.
- **Time**: bars are 1-indexed; note times are beats relative to the bar you write at. `offset_sec` is the time of bar 1, so a project can sit exactly on a reference recording's grid.
- **Notes**: `'<beat> <pitch> <dur> [vel] [@offset]'`, one per line or `;`-separated; `@-40ms` nudges a sound off its beat so a late attack lands on it (`track_set(offset_ms=)` for a whole part). Drum and step patterns: `pattern_write` with strings like `X...x...X...x...` (X 127, x 100, o 70, - 45, `_` ties).
- **Instruments**: two synth engines. **sprite** (`"type": "synth"` or `"sprite"`: saw, square, pulse, triangle, sine, additive, wavetable and noise oscillators, unison, FM, drive, SVF and ladder filters, envelopes, LFOs, mono glide) is right for synth sounds. **mimic** (`"type": "mimic"`) plays instruments measured from recordings (see below). Plus `sampler` (one sound, or several on one pitch: `sounds` with `select` round_robin, random or velocity layers, picked on where the note sits in the song so a window, a live deck and the whole song agree), drum synths (`kick`, `snare`, `hat`, `clap`, `tom`, `noise_hit`), `kit` (pitch to instrument map) and `code` (a Python voice function for anything else). `presets_list` has starting points.
- **Effects**: gain, eq, filter, distortion, bitcrush, compressor (with sidechain), duck, gate, delay, reverb, hall, chorus, flanger, phaser, tremolo/autopan, width, limiter, vocoder, formant, autotune, a guitar rig: fuzz, univibe, amp (tone stack, power stage with sag), cab, rotary speaker, tape, wah, and spatial (a sound moved in 3D for stereo speakers or headphones, with distance, Doppler, occlusion and its own room; its path can be coded as a trajectory). Tracks, buses and the master fader can be automated. A chain can be saved and reused by name (`fx_stack_*`, `stack:<name>`).
- **Voices**: engineered instruments kept as Python modules, so a project stores a name instead of code (see below).
- **Sound bank**: sounds made from any instrument and effect chain (`sound_make`), speech (`sound_speak`), imported files, and averaged events cut from a recording (`sound_extract`). Bank sounds work as sampler sources, wavetables, vocoder modulators and audio clips.
- **Undo and batch**: every edit snapshots the project (`undo`); `batch` applies a list of ops atomically.

## Voices: instruments as code

Some instruments are easier to write than to patch: a measured grand piano, a dubstep bass whose note velocity picks the articulation, a set of sound effects. These live as voice modules, Python files that define `voice(freq, t, vel, gate, sr)` and return a mono `(n,)` or stereo `(2, n)` array. `freq` is in Hz, `t` is an array of seconds from the note start that covers the held time plus the instrument's `tail`, `vel` is 0 to 1, `gate` is how long the note is held in seconds, and `sr` is the sample rate.

The library is grouped in family folders under `ismail/voices/`; names stay flat, so a track says `"voice": "grand_piano"` whatever folder it lives in, and `voices_list` shows the family.

| family | voice | what it is |
|---|---|---|
| keys | `grand_piano` | grand piano calibrated from measured notes (partials, decay times, inharmonicity, stereo image, hammer knock, dampers); `fn: voice_sym` is an undamped sympathetic string |
| keys | `additive_piano` | a lighter additive piano with no data file |
| keys | `rhodes` | a 1977 Rhodes Mark I, sampled (jRhodes3d); velocity picks the layer (timbre) and sets the level over `vel_db` (30) dB from 1.0 to 0.1; fetch the samples with `samples_fetch` |
| strings | `violin`, `cello`, `contrabass` | mimic profiles measured from real recordings (use `{"type": "mimic", "profile": "violin"}`); open strings, measured room and vibrato included; `params.players` makes a section |
| winds | `clarinet` | mimic profile measured from VSCO 2 CE (CC0); not told apart from the real note in a blind pair (one listener, 2026-10-07) |
| winds | `bassoon` | mimic profile measured from VSCO 2 CE (CC0); told apart in a blind pair but rated good enough (one listener, 2026-10-07) |
| winds | `flute` | performer: a concert flute as a measured additive air jet (tone tables per note and dynamic from the Iowa MIS flute), playing a whole line: an overlap slurs (a cross-fade of harmonics, no glide), a gap under 0.1 s tongues under the same breath, a longer gap breathes; velocity is blowing (brighter loud, breathier soft); lanes `bend`, `vib`, `level`, `breath`, `tongue`, `scoop`, `fall`, `flutter`. Use `{"type": "code", "voice": "flute", "tail": 1.5}`; `voice_help('flute')` lists its params, sources and exams |
| brass | `horn` | mimic profile measured from VSCO 2 CE (CC0); told apart in a blind pair but rated good enough (one listener, 2026-10-07) |
| brass | `trumpet` | performer: a Bb trumpet as a measured additive lip reed (the tone per pitch from the Iowa MIS trumpet) under one brass law (softer blowing is darker by harmonic number, so a swell brightens and the top dies first at a release), playing a whole line: an overlap slurs, a gap tongues; velocity is blowing; mutes `open`, `harmon`, `harmon_stem` (param `mute`) and a plunger lane; lanes `bend`, `vib`, `level`, `breath`, `tongue`, `scoop`, `fall`, `doit`, `shake`, `flutter`, `growl`, `halfvalve`, `plunger`, `jitter`, `top`. Use `{"type": "code", "voice": "trumpet", "tail": 1.5}`; `voice_help('trumpet')` lists its params, sources and exams |
| bass | `growl` | dubstep bass engine: velocity 1x yoi, 2x wub, 3x screech, 4x metal, 5x dive, 6x zap, 7x grind, 8x chop, 9x talk, 11x robot, 12x howl; the LFO rates follow the song tempo |
| fx | `sfx` | one-shots by velocity: gunshot, reload, shell casing, bone crunch, punch, rip, gong |
| fx | `crackle` | designed vinyl surface noise: clicks and hiss |
| fx | `transitions` | designed transitions picked by the note: C1 impact, D1 uplifter, E1 downlifter, F1 reverse crash; the sweeps last as long as the note |
| guitar | `electric` | performer: electric guitar or bass as waveguide strings (pick, pickup comb, pickup resonance) playing a whole part, with legato, slides, bends, whammy, vibrato and mutes as lanes. Presets `strat70_lead`, `strat70_rhythm`, `strat70_rotary`, `strat70_clean` (the clean guitar a sketch reaches for) and `pbass70` (a bass fitted to a record's bass stem); it is the DI signal, so `voice_help` lists the rig each preset was fitted with |
| drums | `kit70` | performer: a 1970 acoustic kit as modal resonator banks that keep ringing across the part (a ride builds wash); preset `kit70` and its fitted EQ |
| drums | `rusty` | performer: Big Rusty Drums (Karoryfer, CC0), a 1980s kit sampled with velocity layers, round robins and mics; fetch with `samples_fetch` |
| drums | `toms` | performer: the Big Rusty toms (Karoryfer, CC0) retuned to the note, so the note is the drum's pitch (F#1-A3 heard as real); lanes `pos` (0 center .. 1 rim) and `stroke` (stick, mallet, brush, rimshot, rim click, shell, dead) per hit; velocity picks the recorded layer. Not told apart from the real drum in a blind exam of 5 pairs (one listener, 2026-10-14). About 2 s of rendering per hit. Finds its samples in `$TOM_SAMPLES`, the project's `ref/`, or `samples_fetch('big_rusty')` |
| guitar | `emily` | performer: Emilyguitar (Karoryfer, CC0), a clean electric guitar sampled DI; velocity picks one of 4 recorded layers and moves the level inside it, toward the layer below; fetch with `samples_fetch` |

Presets are not voices: `sub_bass`, the one plain synth a sketch uses, is a sine patch in `presets_list`. Use a voice with `instrument={"type": "code", "voice": "grand_piano", "tail": 4.0}` or `"preset:grand_piano"`. `voices_list` shows what is available and `voice_help(name)` explains a voice's velocity mapping, functions and parameters, and gives its level per velocity (a short note probed at 0.2 to 1.0, in dB against 1.0), so a balance change is one step.

Voices are looked up in this order:

1. `<project>/voices/<name>.py`: the song's own. Same name as a built-in overrides it; a song voice can also extend one (`from ismail.voices.growl import *`, then add words or articulations).
2. Each folder of the `voices` setting (`config_set('voices', ['<folder>'])`): your personal library, outside any repo.
3. `ismail/voices/`: the built-ins.

Each of these may have family subfolders (`strings/`, `keys/`, `drums/` ...), searched too; mimic profiles (`<name>.mimic.json`) are found the same way.

A voice function may take extra keyword arguments: `bpm` is passed automatically, and the track's `"params"` dict is passed as keywords (`{"type": "code", "voice": "mine", "params": {"brightness": 0.3}}`). A module-level `INFO` dict documents it for `voice_help`; every key is optional: `summary` (one line for `voices_list`), `range`, `velocity` (what velocity does), `functions` (name to description), `params` (name to description), `lanes` (a performer's expression lanes), `rigs` (fx chains it was fitted with, each with its `preset`) and `tail` (recommended tail).

A **performer** voice defines `perform(notes, total_n, sr, bpm, lanes, **params)` instead of `voice()`: it gets the whole part at once, so strings ring on under the next note, legato notes slide or hammer on, and a lane bends everything that sounds. Lanes come from automation `inst.lane.<name>` in the studio and from clip `expr` live (a deck converts one to the other). Data files sit next to the module (`grand_piano.json`) and are found through `__file__`. Editing a voice file invalidates the render cache for the tracks that use it.

To add a voice to the library, move it from a song's `voices/` folder into the right family folder under `ismail/voices/` (a new family needs an empty `__init__.py` and a line in `pyproject.toml`), give it an `INFO` dict, and add a line to the test that renders every built-in (`tests/test_library_performers.py` for performers).

## mimic: instruments measured from recordings

A synth patch pretending to be a violin sounds like a 1990s game console playing a violin. mimic starts from recordings instead. Give it a few isolated notes of an instrument and it measures, per note:

- every harmonic's level and envelope (attack, sustain or two-stage decay, release), inharmonicity, and the beating between unison strings;
- a body curve fixed in frequency (the resonances that color each note differently), separated from each note's source slope;
- the noise between the harmonics and a short map of the attack (bow scrape, hammer knock), both calibrated by rebuilding the note and matching the recording; attack timing from short windows, so a player easing into the string eases in;
- vibrato cycle by cycle: rate, depth, how much each wanders over about a second, and how it builds up; the slow swells of a bowed or blown note;
- the room the recordings were made in, from how every harmonic dies away after the bow stops.

Then it plays any pitch: notes between measured ones blend their two neighbours, every harmonic reads the body at its current frequency (so vibrato moves the color the way a real instrument does), unison strings start in phase and beat, and each note varies a little. Optional: open strings ringing in sympathy, the body ringing, noise skirts around the harmonics.

```bash
python -m ismail -p song mimic_measure name=violin folder=samples/violin 'defaults={"strings": ["G3", "D4", "A4", "E5"]}'
python -m ismail -p song track_add name=fiddle 'instrument={"type": "mimic", "profile": "violin", "tail": 1.0}'
```

`folder` holds one note per file named by pitch (`A4.wav`, `Fs3.mp3`); `notes=[[source, pitch], ...]` takes sound-bank names, paths or windows of a longer file. The profile is written to `<project>/voices/violin.mimic.json` and found like a voice (`voices_list` shows it). `mimic_measure` rebuilds every measured note from the others and reports how close each lands, which is the honest estimate for pitches you did not record, and it uses that test to choose how sharp the body curve can be for your data. `instrument_help(type='mimic')` lists the playing parameters.

Tested leave-one-out on violin, cello and double bass recordings, a mimic note rebuilt without ever hearing that note lands as close to the real one as a real neighbouring note repitched, or closer (violin 11.2 vs 14.6, cello 12.5 vs 13.0, double bass 10.9 vs 12.8 on `sound_compare`'s distance). The defaults were then tuned by ear over four rounds of eye exams (open, not blind: the real note next to versions that each change one named thing); the current default was picked closest on every note of the last round. Struck and plucked instruments (piano) are harder: with 12 notes across 7 octaves a piano's note-to-note colour can't be predicted and mimic stays behind a sampler there (16.3 vs 11.6); the `grand_piano` voice remains the better piano. A few notes at one dynamic teach one dynamic: record soft and loud notes if velocity matters, and more notes than you think for instruments whose colour changes from note to note.

**Phrases (`"perform": true`).** By default mimic plays each note on its own. For a legato line on a sustained (blown or bowed) profile, `{"type": "mimic", "profile": "clarinet", "perform": true}` plays the track as phrases through a performer that reads the same profile (partial levels, body, air spectrum, attack map): overlapping notes slur (one continuous tone, no second attack; by default a fingered slur: the pitch moves in about 5 ms and each partial's level hands over from the old note's to the new note's over `slur_color_ms` (20 ms), each at its own time; `"slur_cross": 0` is the glide over `slur_ms` (45 ms) of before; each slur draws its own cross inside a margin, `slur_vary` (default 1): a step of 2 semitones or less anywhere from the glide to the fingers, a leap in the top quarter of it, near the fingers; `"slur_vary": 0` gives every slur `slur_cross`), a gap shorter than `breath_gap` (0.16 s) is tongued (the tone dips and speaks again with the measured chiff), a longer gap is a new breath. The vibrato waits `vib_delay` (0.45 s) into a note and grows over `vib_grow`, with a breath pulse; its depth defaults to the median of the profile's notes that have vibrato, leaned down when most of them are straight (3.7 c on the clarinet, about the measured depth on the horn and the strings). A phrase of 0.5 s or more tapers at its end by `taper_db` (5 dB, read after the room) over the last 35 % of its last note or its last 0.3 s, whichever is longer. Lanes, as automation `inst.lane.<name>` (and clip `expr` live): `level` (dB, a little brighter when up), `vib` (cents peak, read at each note start), `vib_delay` and `vib_grow` (s, read at each note start; the params of the same names when left out), `scoop` (semitones below, read at note start), `tongue` (0..1 onset hardness), `breath` (dB on the air), `bend` (semitones). `"perform": {"vib": 8, "breath_gap": 0.2}` sets performer params (`instrument_help(type='mimic')` lists them); with perform on, only the mimic `params` that mean the same for a phrase are accepted (`bright`, `vel_bright`, `vib`, `vib_rate`, `vib_delay`, `width`, `noise`, `room`, `room_mix`, `seed`, plus the ring and open strings). A chord splits into lines, each phrased on its own. A decaying profile (piano, harp) refuses perform. Left out, every render is as it was. (From the bossa_gilberto_studio flute performer.)

## Hearing: audio as text

| Question | Tool |
|---|---|
| Tempo, where bar 1 is, tuning, swing | `analyze_grid` (bar 1 voted by kick, harmony, section changes and the snare on 2 and 4), `align`, `analyze_swing` |

`analyze_grid` also reads the thumb/bass band (55-190 Hz) and the finger band (1.5-6 kHz) periods apart, by autocorrelation of each band's onsets. When they disagree (a ratio other than 1, 2 or 1/2) it says so and names the thumb/bass band as the likely beat: a bossa guitar's 3-3-2 finger figure pulls the whole-mix tempo to 4/3 of the thumb (122 BPM for a thumb at 92), and the line gives the `bpm_hint` to rerun with.

`analyze_swing(follow=True)` reads a record that drifts (played without a click). A beat line follows the thumb, bass or kick from the project tempo (period and phase from the first 16 beats, then a phase-locked follower smoothed over 9 beats), and every 16th step is read on it. Parameters: `band_hz` is the band the figure is read in (`[lo, hi]` Hz, default `[1500, 6000]` for finger plucks; `[6000, 16000]` for hats), and `threshold` (default 0.35) is the share of the 95th percentile peak over which a step counts as a pluck (raise it, for example to 0.5, when a dense stem reads X on every step). It prints the hits and accents per step, the median offset per step against the plucks on the beats, the most-played 16-step strings and the timing inside them. On a click track drifting from 90 to 94 BPM, planted offsets of +20 and -15 ms read +21 and -13 ms. Without `follow`, `analyze_swing` adds one line when the beat drifts more than 3% over 8 beats.

`analyze_feel(source, bars, per_beat=2, band=[600, 4000], against=None)` and `feel_from_ref(track, bars, source='ref', per_beat=2, band, time=1.0, level=0.7, window_ms=50, dry_run=False)` read each note against its own beat. Both follow the source's beats from bar 1 (the project grid and its bar 1 offset; each beat snaps to the strongest onset within 15% of a beat of its prediction, so a take that drifts or bends its tempo stays locked) and name the beats they could not follow. The 8ths (`per_beat=2`) or 16ths (`per_beat=4`) are spread evenly between the followed beats, and each slot's onset is the strongest onset-curve peak in `band` within `window_ms`, kept only when it stands 1.5 times over the local median and reaches 40% of the typical onset on the beats. A slot's level is its peak in the band over its first 60%, against the mean of its bar (the bar's own loudness stays with the score and the faders), clipped to +-6 dB. `feel_from_ref` moves each note on a slot to the record's place against its beat (`time=1.0`; written as the note's @offset nudge) and scales its velocity by 10^(level x dB / 20). The project plays one tempo, so the record's drift is not written, only each note's place against its own beat. Notes on slots with no clear onset are left alone, and `undo()` takes the edit back. Velocity is linear amplitude in mimic voices; the reply says when a track's instrument reads velocity otherwise (a synth's `velocity_sens`, a sampler that picks by velocity, a voice where velocity is a code). On an 8th-note take drifting +-3% around 120 BPM, a planted offbeat at 0.540 of the beat read 0.540, per-note offsets came back within 3 ms (median), and levels by position within 1 dB.
| A part sounds MIDI or mechanical against a reference (per-note timing and level) | `analyze_feel` (timing spread between the beats, where the offbeat 8th sits, level by metric position, note-to-note level steps; `against='ref'` names the differences that read as MIDI-like), `feel_from_ref` (writes the reference's timing and level into a track's notes) |
| Song form, what plays where | `analyze_structure` (arrangement map, sections, loop length, root per bar) |
| Levels, bands and chords per bar | `analyze_bars`, `analyze_chords`, `analyze_key` |
| Drum pattern | `analyze_drums` (step strings you can paste into `pattern_write`) |
| What is in a drum kit | `analyze_kit` (splits a drum stem into its pieces, with each one's pattern and audio) |
| Loudness per section, dynamic range | `analyze_sections` (warns when a build is as loud as its climax; on a window render, sections are song bars and the error names the window) |
| Notes | `analyze_pitches` (per beat), `analyze_roll` (piano roll), `analyze_melody`, `analyze_notes` |
| A lead line when its stem also carries a backing part (a pad, a chord, a second voice) | `melody_consensus` (harmonic-sum salience over a constant-Q spectrum, averaged over the bars where the phrase repeats, with what sounds through the whole phrase taken off; notes per step with an onset test, as notes_write rows or into a track with `track=`; says per bar how many notes, how sure, and where the octave call was close) |
| Intonation, quarter tones (maqam steps), slides, vibrato | `analyze_melody(cents=True)` (each note's pitch as a float MIDI number, Hz and cents), `analyze_contour` (f0 per frame, in windows of up to 1000 rows) |
| Is every part in tune with the song's tuning and key (drums included) | `analyze_tuning` (per part: median cents off the grid, spread, notes beyond 15 c, the attack's cents over the steady pitch, the worst notes, a verdict; fast runs read too) |
| Do two parts rub a semitone apart, or step out of key (read from the notes, no render) | `notes_clash` (semitone and minor 9th clashes between parts for at least `min_overlap` beats, and out-of-key notes, each with bar and beat, the two parts and notes, overlap and velocity, most audible first; the key is the project's or found from the notes; drums and fixed-pitch pads skipped) |
| Rhythm of level (pumping, gating) | `analyze_envelope` |
| Silent stretches in a render, a chapter or a whole assembly (any length, no project needed for a file) | `analyze_silence` (every stretch of `min_s` s or more under `floor_db`, with times and bars; `planned` windows do not fail) |
| Before a render airs or goes to review: silence, each named source against the mix, your own rules script | `onair_check` (PASS or FAIL with what to do next; `onair_gate` in `ismail.api_onair` raises on a fail unless `force=True`) |
| What a sound is | `analyze_timbre`, `analyze_spectrum`, `sound_compare` |
| Vowels of a voice | `analyze_formants` |
| Is the voice heard over the mix | `analyze_voice_heard` (per band, the voice stem over the other stems while it speaks, and the band and part that mask it) |
| A picture, if you really need one | `spectrogram` (PNG), `sound_zoom` (one window time-sharp and frequency-sharp) |
| Where yours differs from the real takes | `sound_zoom_diff` (hot spots beyond the takes' own spread), `region_measure` (power in a box) |

Sources are `render`, `track:<name>` (after `render(stems=True)`), `ref`, `ref:<stem>`, `sound:<name>` or a file path.

## Recreating a reference track

Bring your own reference audio (`project_new(..., reference=<file>)`); none is included here.

1. `analyze_grid(source='ref')`, then `align` a rendered drum track against `ref:drums` and correct `offset_sec`. If it reports the record 15 cents or more off A440 (a sped-up sample), run `ref_retune()` first: otherwise every note reads as a pair of semitones.
2. `separate(source='ref')` (demucs) and read `analyze_structure(source='ref')`. Measure the drums before writing them: `analyze_swing` and `analyze_kit(source='ref:drums')`.
3. Transcribe with `notes_from_audio_loop`. Raw transcription copies echoes, leakage and distortion partials as hard notes, so it filters in three layers the agent can tune: partials are attributed to the note they belong to, quiet notes fall under level thresholds (`rel_db`, `min_rel_db`, `floor_db`), and a vote across loop repetitions drops what changes between them. A loud echo locked to the tempo repeats every loop and can survive all three; then the agent tightens the thresholds or asks. If the song alternates versions of its loop, transcribe each from its own repetitions and pass `base_bars` so the shared notes stay identical.
4. Design sounds: `sound_extract` a repeated hit or stab, then `instrument_fit` (evolution strategy over instrument and effect parameters, scored on spectrum, envelope, width and pitch clarity; a band more than 20 dB off costs extra and the reply warns of it; `sound_compare` keeps its old score so numbers across rounds compare, `fit_score=True` opts in). `track_fit` tunes a part in context against the reference stem.
5. `stem_map_set`, `render(stems=True)`, `levels_from_ref` (faders from the reference's stem balance), `cmp_run`, then drill down: `cmp_summary`, `cmp_arrangement`, `cmp_sections`, `cmp_worst`, `cmp_bars`, `cmp_zoom(bar)`. `cmp_list` tracks progress across runs.

### How comparisons score

Every metric sits between two baselines computed from the reference alone: the reference against itself one loop later (its own natural variation, closeness 1) and against itself half a loop out of place (plausible but wrong, closeness 0). Metrics are grouped, and the groups count equally:

- **notes**: F1 of sounding notes per 16th step, exact pitch and pitch class
- **rhythm**: F1 and precision of note starts, drum lane hits
- **clean**: clutter (attacks sharper than the reference), loop self-consistency, loudness share of extra note starts
- **sound**: band levels, level, transient sharpness, level contour inside the bar
- **perceptual**: CLAP audio embedding similarity per 2-bar window

The perceptual group exists because the others can all look fine while the result still sounds different, and the clean group exists because note metrics reward clutter. Use `cmp_run(stems='demucs')` at checkpoints so your render goes through the same separation as the reference. Any change to the scoring should be checked against a known-bad and a known-good draft before you trust it.

## Playing live

The same instruments and effects play in real time while the agent edits the music: a jam, a DJ set, a
soundtrack that follows a game or an audience. [Hear a recorded set](https://newsbubbles.github.io/ismail/#liveset):
three whole songs played live on decks, the set written as one script (`live_load`, `live_deck`, `live_transition`). `live_start` runs a separate engine process per folder (a local
control port, render workers, a mixer and a safety chain), and the agent drives it with ops:

```text
live_start(bpm) -> live_track(track, instrument, fx) -> live_queue([{track, notes, bars, at: 'next_4'}, ...])
  -> live_status / live_listen(bars) -> more live_queue, live_fx ramps -> live_stop
```

- **Clips loop until replaced**, so the music keeps going between the agent's turns. A clip lands on the next
  beat, bar or phrase; `after:#k` chains a whole arc in one call; `live_fx` ramps sweeps and fades.
- **Render ahead.** Notes render in worker processes seconds before the playhead and the audio callback only
  copies, so heavy voices (mimic, code voices, guitar performers) play live. A clip whose first notes cannot
  render in time lands a bar later, and the reply says so.
- **It listens to itself.** `live_listen` runs the same analysis as a render on the last bars played.
- **Safety.** Every output passes a trim, a loudness rider, a lookahead limiter and a ceiling; each set's level
  is set at `live_start(trim_db=, cap_db=)` (else the `live.trim_db` / `live.cap_db` settings, else quiet defaults),
  inside fixed ranges, and the ceiling stays at -1 dBFS.
- **Decks.** `live_load` puts a whole ismail song on a cued deck while another plays; `live_transition` queues
  the mix (blend, bass swap, filter, cut) with a DJ strip per deck (isolator, filter knob, fader, transpose).
  Audio tracks (placed clips, `track_freeze`) come over too, read from the song's files bar by bar.
- **Studio and live.** The studio code is the source of truth. Effects run live as block-by-block twins held to
  the studio versions by tests; an effect with no live twin is baked into each rendered note. A voice with
  `perform()` plays whole phrases live (legato, slides), with bends and vibrato from the clip's `expr` lanes.

The skill reference `skills/ismail/references/live.md` has the method for running a set: read the audience,
steer with small edits, queue a runway before every question, build and drop.

## The phone page: the set in your pocket

`phone_start` serves a small page on your own private network (Tailscale today) that you open on your phone:
the live set plays with the screen off, and you talk back without unlocking. It is the main channel when you are
away from the desk: a walk, bed, the kitchen, a day spent on your phone instead of at the computer.

- **Listen** with the screen off; the stream reconnects by itself after a dropout or a server update, and catches up
  when it falls behind the room.
- **Talk back**: press the earbud (or hold the big key) to record a voice note; it is transcribed and reaches the
  agent with the bar and the minute you were hearing. Short notes are commands ("love this", "louder", "stop
  listening").
- **Tap feedback**: love this, change it up, calmer, more energy, louder, quieter, the mood for the next chapter. The
  page keeps a list of what you asked for, and marks a piece you loved when it comes back.
- **Answer exams and questions** from the agent: blind ear tests (`phone_exam`, checked by `exam_check` before you
  see it), yes or no, panels with buttons, downloads.
- **The agent sets the mood of the page** to the music (`phone_vibe`: colours, the face of the titles, a blurred
  cover or render behind it, rain, particles or a glow on the beat), within contrast limits that keep it readable.
- **Bars or time**: read the set as bars, like a DAW, or as minutes and seconds.
- **Installs as an app** from Chrome, with optional notifications for what the DJ says.
- **Agents see what happened, on one clock**: every tap, note and page action (Listen, downloads, where you
  scrolled, which device) with the bar and piece playing, so "that bit" can be found (`phone_timeline`). It all
  stays on your computer.

The agent offers the page when a set plays and you step away. The method is in
`skills/ismail/references/phone.md`.

## Music videos (optional)

`ismail.video` makes a music video from a finished song, with every cut and glitch placed from the song's own notes (the event list comes from the project, so the sync is frame exact). It needs `pip install -e .[video]`, Blender 5.x and ffmpeg.

```bash
python -m ismail.video init   -s songs/<slug>        # scaffold songs/<slug>/video/
python -m ismail.video sync   -s songs/<slug>        # notes -> frames
python -m ismail.video still  -s songs/<slug> s01_example.py 48
python -m ismail.video render -s songs/<slug> s01_example.py   # waits for the machine's GPU slot
python -m ismail.video edit   -s songs/<slug> -- --sheet 33 41 16
```

Shots are Blender scripts built on a small kit (rooms, rigged characters from JSON, lights, fog, cameras), the cut list is Python written in bars, and review is by stills and contact sheets. Per-song work lives in `songs/<slug>/video/`. The skill reference `skills/ismail/references/music-video.md` has the full method.

## Tests

```bash
python -m pytest tests -q
```

Round trips: write known material, render it, read it back through the analysis tools. [.github/workflows/tests.yml](../.github/workflows/tests.yml) runs them on Ubuntu, macOS and Windows.

## Layout

```
ismail/
  notation.py    note text, step patterns, piano roll
  dsp.py         oscillators, filters, dynamics, delay lines, reverb (numba)
  instruments.py synth, sampler, drums, kit, code
  fx.py          effects; rig.py the guitar rig (fuzz, univibe, amp, cab, rotary, tape, wah)
  spatial.py     the spatial effect: 3D position, trajectories, head model, crosstalk cancellation, distance reverb
  render.py      project to audio, dependency ordering, per-track cache, wav/mp3 writers
  analysis.py    audio to text (grid, bars, chords, melody, drums, timbre, formants, compare)
  features.py    16th-step feature grid shared by structure and comparisons
  structure.py   arrangement map, sections, loop detection
  cmp.py         stored comparisons and their views
  perceptual.py  CLAP similarity
  sounddesign.py one-shot rendering, sound distance, parameter fitting
  trackfit.py    in-context fitting against a reference stem
  live/          the live engine: timeline, render workers, mixer graph, decks, safety, live_* ops,
                 block-by-block effect twins (fx_blocks.py, dsp_blocks.py)
  video/         optional music-video pipeline: sync, edit engine, Blender shot kit, CLI
  mimic.py       instruments measured from recordings (partials, body, noise, vibrato, room)
  mimic_perform.py  the phrase performer for sustained mimic profiles ("perform": true)
  voices/        the voice library in family folders: keys (grand_piano, additive_piano, rhodes), strings
                 (violin, cello, contrabass mimic profiles), winds (clarinet, bassoon, flute), brass (horn, trumpet),
                 bass (growl), fx (sfx, crackle, transitions), guitar (electric, emily), drums (kit70, rusty, toms); showcase.json lists the voices
                 a first sketch uses, fx_stacks.json the built-in effect stacks
  api.py, api_cmp.py, api_sound.py, api_measure.py, api_exam.py, api_fxstack.py   the operations (CLI and MCP tools)
  api_ops.py     ops_find: the op for a need, by purpose or role
  kit.py         the kit page: voices and effects by family (docs/KIT.md, docs/kit.json), from kit_tables.json;
                 api_kit.py the kit op
  audiofile.py   where a song's audio is: <name>.wav, else <name>.flac; api_compress.py song_compress (FLAC, M221)
  presets.py     instrument presets; samples.py the sample sets some voices fetch; tune.py autotune (WORLD)
  separate.py    demucs stem separation; sources.py where a song's references came from; backup.py a project backup
  reclaim.py     the one reclaim folder at the drive root: moves keep their path, a manifest per folder (M229)
  tags.py        ID3 tags on every mp3; lexicon.py a person's own words mapped to ismail's terms
  mcp_server.py, guide.py
  stage/         the VR stage: a WebXR page, its server and the live link, scenes, takes, presence; the stage_* ops
  phone/         the phone page: live stream with the screen off, taps and voice notes, panels, exams; the phone_* ops
  exampage/      the eye exam page: picture rounds, one sound per card, the key served only after an answer; one
                 server serves every song's rounds through a round registry
  feedback/      feedback pages answered by typing or voice, kept and transcribed; the feedback_* ops (api_feedback.py)
  capture.py     faults in a recording found before it is measured (soft-limited peaks, band-limited capture)
  sketch.py      first sketches from a brief on the showcase voices, versions 1, 2, 3, feeling words
  machine.py     the shared machine's governor: one board for GPU, CPU and memory, heavy jobs run in its slots
  exam_check.py  the pre-flight every exam page runs before the person sees it (leaks, silent or quiet clips)
  provenance.py  what each track's sound is modeled on: measured, designed or not said
  handoffs.py    intake of the songs' HANDOFF files for the migration loop
  worktrees.py   dev copies (git worktrees) of ismail: who owns each and how far it is from main
skills/ismail/   the agent skill (SKILL.md + references)
.mcp.json, .cursor/   MCP and rule config for Claude Code and Cursor
songs/           your projects (git-ignored)
```

