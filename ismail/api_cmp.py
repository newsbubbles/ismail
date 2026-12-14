"""Ops for stems, structure and stored comparisons (registered into api.OPS on import)."""
import glob
import os
import shutil
import time

import numpy as np

from . import audiofile
from .api import op, OpError, _load

STEMS = ('drums', 'bass', 'other', 'vocals')


@op(mutates=True)
def stem_map_set(project: str, mapping: dict) -> str:
    """Set which reference stem each of your tracks belongs to, saved in the project and merged into the map it
    already has. cmp_run(stems='tracks') builds your stems from these groups (no separation artefacts on your side);
    tracks left out are ignored in stem compares.

    Args:
        mapping: {track: stem}, e.g. {"kick": "drums", "riff": "other"}; stem is drums, bass, other or vocals.
    """
    P = _load(project)
    for t, s in mapping.items():
        P.track(t)
        if s not in STEMS:
            raise OpError(f"stem {s!r} must be one of {STEMS}")
    P.d['stem_map'] = dict(P.d.get('stem_map') or {}, **mapping)
    unmapped = [t for t in P.d['tracks'] if t not in P.d['stem_map']]
    P.save()
    return f"stem map: {P.d['stem_map']}" + (f"\nunmapped tracks (ignored in stem compares): {unmapped}" if unmapped else '')


def ref_stems(P):
    ref = P.d.get('reference') or {}
    out = {'mix': P.resolve_audio('ref')}
    sd = ref.get('stems_dir')
    if sd:
        for s in STEMS:
            p = audiofile.find(os.path.join(sd, s + '.wav'))
            if os.path.exists(p):
                out[s] = p
    return out


def render_stems(P, mode):
    """Your side: {'mix': latest.wav, stem: path}; stems from your tracks (mode 'tracks') or demucs ('demucs')."""
    import soundfile as sf
    mix = P.resolve_audio('render')
    out = {'mix': mix}
    if mode == 'none':
        return out
    if mode == 'demucs':
        from .separate import separate as sep
        od = os.path.join(P.root, 'renders', 'sep')
        sep(mix, od, 'htdemucs_ft')
        for s in STEMS:
            out[s] = os.path.join(od, s + '.wav')
        return out
    sm = P.d.get('stem_map') or {}
    if not sm:
        raise OpError("no stem map; call stem_map_set({track: stem}) or use stems='demucs' or 'none'")
    sd = os.path.join(P.root, 'renders', 'stems')
    info = sf.info(mix)
    groups = {}

    def add(stem, path):
        if P.render_window(path) != P.render_window(mix):
            raise OpError(f"{os.path.basename(path)} was rendered for a different window than latest.wav; render again"
                          " with stems=True")
        y, _ = sf.read(path, dtype='float32', always_2d=True)
        if abs(len(y) - info.frames) > info.samplerate:
            raise OpError(f"{os.path.basename(path)} length differs from latest.wav; re-render the FULL song with stems=True")
        g = groups.setdefault(stem, np.zeros((info.frames, 2), np.float32))
        m = min(len(g), len(y))
        g[:m] += y[:m]
    for t, s in sm.items():
        tr = P.d['tracks'].get(t)
        if tr is None or tr.get('mute'):
            continue
        if tr.get('output', 'master') != 'master':
            continue  # routed into a bus: the bus stem carries it (processed), don't count it twice
        p = audiofile.find(os.path.join(sd, t + '.wav'))
        if not os.path.exists(p):
            raise OpError(f"no rendered stem for {t!r}; render(stems=True) (full song) first")
        add(s, p)
    # buses: assign to the stem of the tracks feeding them (outputs count fully, sends by level)
    for bname in P.d.get('buses', {}):
        p = audiofile.find(os.path.join(sd, f"bus_{bname}.wav"))
        if not os.path.exists(p):
            continue
        weight = {}
        for t, tr in P.d['tracks'].items():
            if t not in sm:
                continue
            if tr.get('output') == bname:
                weight[sm[t]] = weight.get(sm[t], 0) + 1.0
            if bname in (tr.get('sends') or {}):
                weight[sm[t]] = weight.get(sm[t], 0) + 10 ** (tr['sends'][bname] / 20)
        add(max(weight, key=weight.get) if weight else 'other', p)
    gd = os.path.join(P.root, 'renders', 'groups')
    os.makedirs(gd, exist_ok=True)
    for s in STEMS:
        y = groups.get(s, np.zeros((info.frames, 2), np.float32))
        p = os.path.join(gd, s + '.wav')
        sf.write(p, y, info.samplerate, subtype='FLOAT')
        out[s] = p
    return out


@op()
def analyze_structure(project: str, source: str = None, stems: bool = True) -> str:
    """Show the macro view of one whole song: arrangement map (bands + stems, one char per bar), sections lettered
    by similar material, repeats, loop length. Reads one side only and changes nothing in the project (source='render'
    with a stem map rewrites the stem group wavs in renders/groups/); cmp_arrangement sets your map against the
    reference's from a stored comparison.

    Args:
        source: 'ref' (the reference and its stems), 'render' (your mix and stem groups) or any audio source (mix
            only); default the reference if the project has one, else your render.
        stems: True adds a row per stem; False reads the mix only.
    """
    from . import features as FE, structure as ST
    P = _load(project)
    source = P.auto_source(source)
    g = P.source(source)[1]
    cd = os.path.join(P.root, 'cache')
    if source == 'ref':
        srcs = ref_stems(P)
    elif source == 'render':
        try:
            srcs = render_stems(P, 'tracks' if P.d.get('stem_map') else 'none')
        except OpError:
            srcs = {'mix': P.resolve_audio('render')}
    else:
        srcs = {'mix': P.resolve_audio(source)}
    Fm = FE.extract(srcs['mix'], g, cache_dir=cd)
    Fs = {s: FE.extract(p, g, cache_dir=cd) for s, p in srcs.items() if s != 'mix'} if stems else {}
    return ST.describe(Fm, Fs)[1]


@op()
def analyze_roll(project: str, source: str = 'ref:other', bars: list = None, low: str = 'C1', high: str = 'C8',
                 rel_db: float = 18.0, floor_db: float = -40.0, as_notes: bool = False, min_steps: int = 1,
                 max_bars: int = 4) -> str:
    """Show a piano roll of one audio source from the same step features the comparisons score: one row per pitch,
    one char per 16th ('#' note starts, '=' sustains). Reads only. Reach for it to see the notes in a recording;
    notes_from_audio writes them into a track, cmp_zoom shows yours against the reference's.

    Args:
        source: audio to read: render, ref, ref:<stem>, track:<name>, sound:<name> or a file path.
        bars: [a, b] inclusive song bars; default the first bar. At most max_bars (16 with as_notes).
        low: lowest pitch kept, e.g. 'C1'. Use low/high to split bass / chords / lead that share a stem.
        high: highest pitch kept, e.g. 'C8'.
        rel_db: dB under the step's loudest note that still counts as a note.
        floor_db: absolute floor in dB; quieter is never a note.
        as_notes: True returns a notes_write list (beats relative to the first bar) instead: write it, then cmp to
            verify.
        min_steps: with as_notes, drop notes shorter than this many 16th steps.
        max_bars: most bars one call shows as a roll; page with bars=[a, b].
    """
    from . import features as FE
    from .notation import pitch_to_midi, midi_to_name, fmt_num
    P = _load(project)
    path, g = P.source(source, bars)
    F = FE.extract(path, g, cache_dir=os.path.join(P.root, 'cache'))
    spb = FE.steps_per_bar(F)
    b0, b1 = bars or [g.first_bar()] * 2
    if b1 - b0 + 1 > (16 if as_notes else max_bars):
        raise OpError(f"at most {16 if as_notes else max_bars} bars per call; page with bars=[a, b]")
    sl = slice((b0 - 1) * spb, b1 * spb)
    S = FE.note_sets(F, rel_db, floor_db)
    Aa = FE.note_attacks(F, S)
    lo, hi = pitch_to_midi(low) - FE.PITCH_BASE, pitch_to_midi(high) - FE.PITCH_BASE
    S, Aa, sal = S[sl, lo:hi + 1], Aa[sl, lo:hi + 1], F['sal'][sl, lo:hi + 1]
    n = S.shape[0]
    step_beats = 1 / (spb // P.bpb)
    if as_notes:
        notes = []
        for j in range(S.shape[1]):
            i = 0
            while i < n:
                if S[i, j]:
                    k = i + 1
                    while k < n and S[k, j] and not Aa[k, j]:
                        k += 1
                    if k - i >= min_steps:
                        vel = int(np.clip(127 + sal[i:k, j].max() * 2, 30, 127))
                        notes.append((i * step_beats, lo + j + FE.PITCH_BASE, (k - i) * step_beats, vel))
                    i = k
                else:
                    i += 1
        notes.sort()
        if not notes:
            return '(no notes in range)'
        return (f"# {len(notes)} notes, bars {b0}-{b1}, beats relative to bar {b0} (notes_write bar={b0})\n" +
                '\n'.join(f"{fmt_num(s)} {midi_to_name(p)} {fmt_num(d)} {v}" for s, p, d, v in notes))
    beat = spb // P.bpb
    L = [f"{source} bars {b0}-{b1} pitches {low}-{high}: '#' starts, '=' sustains",
         f"{'':>5}" + ''.join(str((i // beat) % P.bpb + 1) if i % beat == 0 else '.' for i in range(n))]
    for j in range(S.shape[1] - 1, -1, -1):
        if not S[:, j].any():
            continue
        L.append(f"{midi_to_name(lo + j + FE.PITCH_BASE):>5}" +
                 ''.join('#' if S[i, j] and Aa[i, j] else '=' if S[i, j] else '.' for i in range(n)))
    return '\n'.join(L)


def consensus_pattern(F, b0, b1, loop_bars, lo, hi, rel_db, floor_db, min_presence, min_steps, min_rel_db):
    """Notes of one loop cycle that are present in >= min_presence of the cycle's repetitions inside bars [b0, b1].
    Returns ([(step, pitch_index, n_steps, vel)], n_reps, stats)."""
    from . import features as FE
    spb = FE.steps_per_bar(F)
    Ls = loop_bars * spb
    S = FE.note_sets(F, rel_db, floor_db)[:, lo:hi + 1]
    A = FE.note_attacks(F, FE.note_sets(F, rel_db, floor_db))[:, lo:hi + 1]
    sal = F['sal'][:, lo:hi + 1]
    starts = [(b - 1) * spb for b in range(b0, b1 + 1, loop_bars) if b + loop_bars - 1 <= b1]
    starts = [s for s in starts if s + Ls <= len(S)]
    if len(starts) < 2:
        raise OpError(f"need at least 2 full {loop_bars}-bar repetitions inside bars {b0}-{b1}")
    Sr = np.stack([S[s:s + Ls] for s in starts]).astype(float)
    Ar = np.stack([A[s:s + Ls] for s in starts])
    At = Ar.copy()
    At[:, 1:] |= Ar[:, :-1]
    At[:, :-1] |= Ar[:, 1:]  # +-1 step tolerance when voting on attacks
    pres = Sr.mean(0)
    apres = At.astype(float).mean(0)
    salm = np.stack([sal[s:s + Ls] for s in starts]).mean(0)
    keep = pres >= min_presence
    notes = []
    for j in range(keep.shape[1]):
        i = 0
        while i < Ls:
            if not keep[i, j]:
                i += 1
                continue
            k = i + 1
            # split a run where a consensus re-attack peaks
            while k < Ls and keep[k, j] and not (apres[k, j] >= max(min_presence * 0.7, 0.34) and
                                                 apres[k, j] >= apres[max(k - 1, 0), j] and
                                                 apres[k, j] >= apres[min(k + 1, Ls - 1), j] and k - i >= 1):
                k += 1
            if k - i >= min_steps:
                notes.append([i, j, k - i, float(salm[i:k, j].max())])
            i = k
    if notes:
        top = max(n[3] for n in notes)
        notes = [n for n in notes if n[3] >= top - min_rel_db]
    out = [(s, j, d, int(np.clip(127 + v * 2, 30, 127))) for s, j, d, v in notes]
    stats = {'reps': len(starts), 'kept': len(out)}
    return sorted(out), stats


@op(mutates=True)
def notes_from_audio_loop(project: str, track: str, source: str, bars: list, loop_bars: int = 8,
                          low: str = 'C1', high: str = 'C8', min_presence: float = 0.6, rel_db: float = 15.0,
                          floor_db: float = -38.0, min_steps: int = 1, min_rel_db: float = 20.0,
                          write_bars: list = None, mode: str = 'replace', base_bars: list = None) -> str:
    """Transcribe a repeating loop into one track by consensus: average the step-note grid of `source` over every
    repetition of a loop_bars-long cycle inside `bars`, keep only notes present in enough repetitions (artefacts,
    echoes and leakage that don't repeat drop out), then tile the clean cycle over write_bars. Writes the track.
    Use for loop-based music; prefer it over notes_from_audio, which writes every bar as heard.
    Loop VARIANTS (the song alternates two versions of its loop): transcribe each variant from its own repetitions and
    pass base_bars = the whole span; notes the variant shares with the base consensus are written exactly as the
    base has them (same length and velocity), so variants differ only where the reference differs.

    Args:
        track: the track to write into (it must exist).
        source: audio to read: render, ref, ref:<stem>, track:<name>, sound:<name> or a file path.
        bars: [a, b] inclusive song bars to take repetitions from; needs at least 2 full cycles.
        loop_bars: length of one cycle in bars.
        low: lowest pitch kept, e.g. 'C1'.
        high: highest pitch kept, e.g. 'C8'.
        min_presence: share of repetitions (0..1) a note must sound in to be kept.
        rel_db: dB under the step's loudest note that still counts as a note.
        floor_db: absolute floor in dB; quieter is never a note.
        min_steps: drop notes shorter than this many 16th steps.
        min_rel_db: drop kept notes more than this many dB under the loudest kept note.
        write_bars: [a, b] song bars to tile the cycle over; default `bars`. A partial last cycle is written up to the end.
        mode: 'replace' clears the written span first; 'add' merges with the notes there.
        base_bars: [a, b] span of the base loop for a variant (see above); default none.
    """
    from . import features as FE, api
    from .notation import pitch_to_midi, midi_to_name, fmt_num
    P = _load(project)
    P.track(track)
    F = FE.extract(*P.source(source, bars), cache_dir=os.path.join(P.root, 'cache'))
    lo, hi = pitch_to_midi(low) - FE.PITCH_BASE, pitch_to_midi(high) - FE.PITCH_BASE
    pat, st = consensus_pattern(F, bars[0], bars[1], loop_bars, lo, hi, rel_db, floor_db, min_presence, min_steps,
                                min_rel_db)
    if not pat:
        return f"no notes reach presence {min_presence} over {st['reps']} repetitions; lower min_presence or check range"
    shared = 0
    if base_bars:
        base, _ = consensus_pattern(F, base_bars[0], base_bars[1], loop_bars, lo, hi, rel_db, floor_db,
                                    min_presence, min_steps, min_rel_db)
        twin = {(s, j): (s, j, d, v) for s, j, d, v in base}
        pat = [twin.get((s, j), (s, j, d, v)) for s, j, d, v in pat]
        shared = sum((s, j) in twin for s, j, _, _ in pat)
    spb = FE.steps_per_bar(F)
    sb = 1 / (spb // P.bpb)
    text = '\n'.join(f"{fmt_num(s * sb)} {midi_to_name(lo + j + FE.PITCH_BASE)} {fmt_num(d * sb)} {v}" for s, j, d, v in pat)
    wb = write_bars or bars
    n_loops = (wb[1] - wb[0] + 1) // loop_bars
    api.notes_write(project, track, wb[0], text, mode=mode, bars=loop_bars, repeat=max(n_loops, 1))
    rem = (wb[1] - wb[0] + 1) - n_loops * loop_bars
    if rem > 0:  # partial cycle at the end
        part = '\n'.join(l for l in text.split('\n') if float(l.split()[0]) < rem * P.bpb)
        if part:
            api.notes_write(project, track, wb[0] + n_loops * loop_bars, part, mode=mode, bars=rem)
    note = f"; {shared} shared with the base consensus" if base_bars else ''
    return (f"{track}: {st['kept']} consensus notes per {loop_bars}-bar cycle (from {st['reps']} repetitions of "
            f"{source} {low}-{high}), tiled over bars {wb[0]}-{wb[1]}{note}\n{text if len(pat) <= 60 else ''}").rstrip()


@op(mutates=True)
def notes_from_audio(project: str, track: str, source: str, bars: list, low: str = 'C1', high: str = 'C8',
                     rel_db: float = 18.0, floor_db: float = -40.0, min_steps: int = 1, mode: str = 'replace',
                     transpose: int = 0, max_notes_per_step: int = 8) -> str:
    """Transcribe a pitch range of an audio source into one track, bar by bar as heard, using the same step features
    the comparisons score (so writing them raises note_f1 by construction). Writes the track. For music built on a
    repeating loop notes_from_audio_loop is cleaner; analyze_roll only shows the notes. Check the result with
    notes_read(view='roll') and cmp_run.

    Args:
        track: the track to write into (it must exist).
        source: audio to read: render, ref, ref:<stem>, track:<name>, sound:<name> or a file path.
        bars: [a, b] inclusive song bars, any length.
        low: lowest pitch kept, e.g. 'C1'. Use low/high to route registers of one stem to different tracks.
        high: highest pitch kept, e.g. 'C8'.
        rel_db: dB under the step's loudest note that still counts as a note.
        floor_db: absolute floor in dB; quieter is never a note.
        min_steps: drop notes shorter than this many 16th steps.
        mode: 'replace' clears that range of the track first; 'add' merges.
        transpose: semitones added to every note written.
        max_notes_per_step: most notes kept starting on one step (the loudest win).
    """
    import json as _json
    from . import api
    P = _load(project)
    P.track(track)
    out, total = [], 0
    for a in range(bars[0], bars[1] + 1, 16):
        b = min(a + 15, bars[1])
        txt = analyze_roll(project, source, [a, b], low, high, rel_db, floor_db, as_notes=True, min_steps=min_steps)
        if txt.startswith('('):
            continue
        body = '\n'.join(l for l in txt.split('\n') if not l.startswith('#'))
        if transpose:
            from .notation import parse_notes, midi_to_name, fmt_num
            body = '\n'.join(f"{fmt_num(s)} {midi_to_name(p + transpose)} {fmt_num(d)} {v}" for s, p, d, v in parse_notes(body))
        # limit polyphony per start step: keep the loudest
        rows = [l.split() for l in body.split('\n') if l.strip()]
        by = {}
        for r in rows:
            by.setdefault(r[0], []).append(r)
        rows = [r for k in by for r in sorted(by[k], key=lambda r: -int(r[3]))[:max_notes_per_step]]
        total += len(rows)
        api.notes_write(project, track, a, '\n'.join(' '.join(r) for r in rows), mode=mode, bars=b - a + 1)
    return f"{track}: transcribed {total} notes from {source} ({low}-{high}) into bars {bars[0]}-{bars[1]}"


def _cmp_dir(P, cid=None):
    root = os.path.join(P.root, 'comparisons')
    if cid is None:
        ids = sorted(i for i in (os.listdir(root) if os.path.isdir(root) else [])
                     if os.path.exists(os.path.join(root, i, 'report.json')))  # complete runs only
        if not ids:
            raise OpError("no comparisons yet; run cmp_run first")
        cid = ids[-1]
    d = os.path.join(root, cid)
    if not os.path.exists(os.path.join(d, 'report.json')):
        raise OpError(f"no comparison {cid!r}; cmp_list shows them")
    return d, cid


def _rep(P, cid, stem=None):
    from . import cmp as C
    d, cid = _cmp_dir(P, cid)
    rep = C.load(d)
    if stem is not None and stem not in rep['stems']:
        raise OpError(f"stem {stem!r} not in comparison {cid}; have {list(rep['stems'])}")
    return rep, d, cid


@op()
def cmp_run(project: str, label: str = '', stems: str = 'tracks', b: str = 'ref') -> str:
    """Build and store a new comparison of your latest render (A) vs the reference (B): every stem (mix, drums,
    bass, other, vocals), every bar, every 16th step. The only cmp_* op that measures; it writes a run under the
    project's comparisons folder and returns its id and summary vs ceiling/floor baselines. Every other cmp_* op
    reads a stored run: cmp_summary repeats this summary, cmp_sections / cmp_bars / cmp_worst / cmp_zoom /
    cmp_arrangement drill in, cmp_list shows progress across runs. ear_pass runs this plus the drill-in in one call.

    Args:
        label: a short note stored with the run, shown by cmp_list.
        stems: 'tracks' (your stems from stem_map_set; needs a full render(stems=True)), 'demucs' (separate your
            render with the reference's model: apples to apples, slower) or 'none' (mix only).
        b: the B side: 'ref' (the reference and its stems) or any other audio source (mix only).
    """
    from . import cmp as C
    P = _load(project)
    a = render_stems(P, stems)
    bsrc = ref_stems(P) if b == 'ref' else {'mix': P.resolve_audio(b)}
    cid = time.strftime('%Y%m%d-%H%M%S')
    d = os.path.join(P.root, 'comparisons', cid)
    try:
        rep = C.build(d, a, bsrc, P.source('render')[1], P.source(b)[1], os.path.join(P.root, 'cache'), label,
                      extra_meta={'stems_mode': stems})
        shutil.copy(P.file, os.path.join(d, 'project.json'))
    except OSError as e:
        shutil.rmtree(d, ignore_errors=True)  # never leave a half-written run behind as the 'latest'
        raise OpError(f"comparison not stored ({e}); if the disk is full, free space and cmp_run again")
    from . import replies
    if replies.is_ref(b):
        replies.note_compared(P.root, 'cmp_run', cid)
    return f"comparison id {cid}\n" + C.view_summary(rep)


EAR_TOP_MAX = 6
EAR_ZOOM_ROWS = 18


@op()
def ear_pass(project: str, top: int = 3, stem: str = 'mix', stems: str = None, crops: bool = True) -> str:
    """Look before a draft goes out, in one call (ledger:M252): a full comparison of your latest render with the
    reference (cmp_run), its worst bars ranked as cmp_worst ranks them, and for each of the top ones the band that
    differs most (A-B dB, with the region_measure call that sizes it), the step-level zoom (cmp_zoom) and, with
    crops=True, a sound_zoom crop of yours and one of the reference at that bar, to read side by side. Stores a
    new comparison and writes the crop PNGs into it. This is the comparison the render reply asks for. Reach for it
    before each draft goes to the person, and when a note names a quality (muddy, too loud, fake) you cannot place
    by ear; cmp_run alone stores the comparison without the drill-in.

    Args:
        top: how many of the worst bars to look at, 1 to 6.
        stem: whose bars to rank: mix, drums, bass, other or vocals.
        stems: as cmp_run; default 'tracks' when the project has a stem map and a full render(stems=True), else
            'none' (the mix only).
        crops: True also writes a sound_zoom PNG of yours and of the reference at each bar.
    """
    from . import cmp as C
    from . import features as FE
    from . import replies
    from .analysis import BANDS
    from .api_zoom import sound_zoom
    P = _load(project)
    if not (P.d.get('reference') or {}).get('file'):
        raise OpError("ear_pass compares your render with the reference, and this project has none: "
                      "project_set(reference=<file>) sets one; without it, sound_zoom the window the person named")
    try:
        top = max(1, min(int(top), EAR_TOP_MAX))
    except (TypeError, ValueError):
        raise OpError(f"top={top!r}: how many of the worst bars to look at, 1 to {EAR_TOP_MAX}")
    mode, note = stems or ('tracks' if P.d.get('stem_map') else 'none'), ''
    try:
        summary = cmp_run(project, label='ear pass', stems=mode)
    except OpError as e:
        if stems or mode == 'none' or stem != 'mix':
            raise
        mode, note = 'none', f" (mix only: {e})"
        summary = cmp_run(project, label='ear pass', stems=mode)
    rep, d, cid = _rep(P, None, stem)
    st = rep['stems'][stem]
    rows = [r for r in st['rows'] if r['active_a'] or r['active_b']]
    if not rows:
        raise OpError(f"ear_pass: no bar of {stem} sounds in either side of comparison {cid}; pick another stem")
    worst = sorted(rows, key=lambda r: -C._score_row(r, st['pitched'], st['drums']))[:top]
    L = [f"ear pass: comparison {cid}, stems '{mode}'{note}", *summary.split('\n')[1:], '',
         f"the {len(worst)} worst bars of {stem}, worst first: {', '.join(str(r['bar']) for r in worst)}",
         C.view_bars_list(rep, stem, sorted(r['bar'] for r in worst))]
    yours = 'render' if stem == 'mix' else rep['a'][stem]
    theirs = 'ref' if stem == 'mix' else f"ref:{stem}"
    pngs = []
    for r in worst:
        b = r['bar']
        i = int(np.argmax(np.abs(r['dbands'])))
        name, lo, hi = BANDS[i] if len(BANDS) == len(r['dbands']) else (FE.BAND_NAMES[i], None, None)
        box = f", f_lo={lo}, f_hi={hi}" if lo is not None else ''
        L += ['', f"bar {b}: level A-B {r['dlevel']:+.1f} dB; most different band: {name} {r['dbands'][i]:+.0f} dB "
                  f"(region_measure(source='render', bars=[{b}, {b}]{box}, level_lufs=-25) and the same on 'ref' "
                  f"size it)"]
        z = C.view_zoom(rep, d, os.path.join(P.root, 'cache'), b, stem, ('level', 'hits', 'notes'), 1).split('\n')
        L += z[:EAR_ZOOM_ROWS]
        if len(z) > EAR_ZOOM_ROWS:
            L.append(f"   ... {len(z) - EAR_ZOOM_ROWS} more rows: cmp_zoom(bar={b}, stem='{stem}')")
        if crops:
            for side, src in (('yours', yours), ('ref', theirs)):
                outp = os.path.join(d, 'ear', f"bar{b}_{side}.png")
                try:
                    sound_zoom(project, source=src, bars=[b, b], out=outp)
                    pngs.append(outp)
                except OpError as e:
                    L.append(f"   no crop of {side}: {e}")
    replies.note_compared(P.root, 'ear_pass', f"{cid} bars {', '.join(str(r['bar']) for r in worst)}")
    if pngs:
        L += ['', "crops (yours above the reference, bar by bar: read each pair side by side; sound_zoom_diff and "
                  "region_measure on a box that differs):"] + [f"   {p}" for p in pngs]
    return '\n'.join(L)


@op()
def cmp_summary(project: str, id: str = None) -> str:
    """Show the whole-song summary of a stored comparison, the same text cmp_run returned: per stem, each metric
    against its ceiling and floor baselines, a closeness score, biases and clutter warnings. Reads only. Reach for
    it to reread a run or an older one; cmp_sections, cmp_bars, cmp_worst and cmp_zoom say where a stem is off.

    Args:
        id: a stored comparison's id (cmp_list lists them); default the latest.
    """
    from . import cmp as C
    rep, d, cid = _rep(_load(project), id)
    return f"comparison id {cid}\n" + C.view_summary(rep)


@op()
def cmp_sections(project: str, stem: str = 'mix', id: str = None) -> str:
    """Show one stem's comparison metrics per section of the reference (intro, drop, ...), one row each, with your
    level against the reference's. Reach for it when cmp_summary says a stem is off and you want to know which
    section; cmp_bars narrows that to single bars, cmp_worst ranks the worst bars, cmp_zoom shows the 16th steps of a
    bar. Reads a stored comparison (cmp_run makes one) and changes nothing.

    Args:
        stem: the stem to show: 'mix', or a stem the comparison holds (drums, bass, other, vocals).
        id: a stored comparison's id (cmp_list lists them); default the latest.
    """
    from . import cmp as C
    rep, _, _ = _rep(_load(project), id, stem)
    return C.view_sections(rep, stem)


@op()
def cmp_bars(project: str, stem: str = 'mix', bars: list = None, id: str = None) -> str:
    """Show one stem's comparison metrics bar by bar, one row per bar, at most 32 bars a page: your level and the
    reference's, A-B dB per band, note / pitch-class / attack F1 and note counts (pitched stems), hit F1 per drum
    lane (drum stems), shape. Reads a stored comparison. Reach for it to read a run of consecutive bars; cmp_worst
    picks the worst bars for you, cmp_sections averages per section, cmp_zoom goes inside a bar.

    Args:
        stem: the stem to show: 'mix', or a stem the comparison holds (drums, bass, other, vocals).
        bars: [a, b] inclusive bars; default the first 32. A span longer than 32 bars is cut to 32.
        id: a stored comparison's id (cmp_list lists them); default the latest.
    """
    from . import cmp as C
    rep, _, _ = _rep(_load(project), id, stem)
    return C.view_bars(rep, stem, bars)


@op()
def cmp_worst(project: str, stem: str = 'mix', metric: str = None, n: int = 10, id: str = None) -> str:
    """Find the n worst bars of one stem in a stored comparison and show their cmp_bars rows, in bar order. Only
    bars where either side sounds count. Reach for it when you want the bars to fix first without reading every
    bar; cmp_bars shows a span you pick, cmp_zoom shows the steps of one of them.

    Args:
        stem: the stem to rank: 'mix', or a stem the comparison holds (drums, bass, other, vocals).
        metric: rank by one metric: note_f1 pc_f1 attack_f1 hit_low hit_snare hit_hat shape (lowest first) or
            dlevel (largest level gap first); default a combined score of level, band, note, attack and hit errors.
        n: how many bars.
        id: a stored comparison's id (cmp_list lists them); default the latest.
    """
    from . import cmp as C
    rep, _, _ = _rep(_load(project), id, stem)
    return C.view_worst(rep, stem, metric, n)


@op()
def cmp_zoom(project: str, bar: int, stem: str = 'mix', bars: int = 1, layers: list = None, id: str = None) -> str:
    """Show one to four bars of a stored comparison step by step (one char per 16th), yours (A) against the
    reference (B): level digits (9 = the louder side's peak, 4 dB per digit), drum-lane hits, one row per pitch
    (b both, r reference only = you miss it, y yours only = extra, UPPERCASE = the note starts). The finest cmp_*
    view: reach for it once cmp_worst or cmp_bars has named a bar, to see which notes or hits differ.

    Args:
        bar: the first song bar to show.
        stem: the stem to show: 'mix', or a stem the comparison holds (drums, bass, other, vocals).
        bars: how many bars from `bar`, 1 to 4.
        layers: any of 'level', 'bands', 'hits', 'notes'; default level, hits and notes. Hits show on drum stems,
            notes on pitched stems.
        id: a stored comparison's id (cmp_list lists them); default the latest.
    """
    from . import cmp as C
    P = _load(project)
    rep, d, _ = _rep(P, id, stem)
    if bars > 4:
        raise OpError("zoom at most 4 bars at a time; page with bar=")
    return C.view_zoom(rep, d, os.path.join(P.root, 'cache'), bar, stem,
                       tuple(layers or ('level', 'hits', 'notes')), bars)


@op()
def cmp_arrangement(project: str, id: str = None) -> str:
    """Show the arrangement maps of a stored comparison, yours above the reference's, per stem, one char per bar
    across the whole song (9 = loudest, 4 dB per step): which parts play where. Reads only. Reach for it to check
    entries, drops and breaks line up; analyze_structure reads one side and letters its sections.

    Args:
        id: a stored comparison's id (cmp_list lists them); default the latest.
    """
    from . import cmp as C
    P = _load(project)
    rep, d, _ = _rep(P, id)
    return C.arrangement_compare(rep, d, os.path.join(P.root, 'cache'))


@op()
def cmp_list(project: str) -> str:
    """List every stored comparison of the project, oldest first, with its label and closeness per stem: progress
    over time. Reads only. The ids it shows are what the other cmp_* ops take as id."""
    from . import cmp as C
    P = _load(project)
    root = os.path.join(P.root, 'comparisons')
    if not os.path.isdir(root):
        return '(none)'
    L = []
    for cid in sorted(os.listdir(root)):
        try:
            rep = C.load(os.path.join(root, cid))
        except (OSError, ValueError):
            continue
        per = []
        for stem, st in rep['stems'].items():
            cl = C.closeness(st['summary'], st['baselines'], st.get('consistency_a'))
            per.append(f"{stem} {C.group_closeness(cl)[1]:.2f}" if cl else f"{stem} -")
        L.append(f"{cid}  {rep.get('label', ''):<24} " + '  '.join(per))
    return '\n'.join(L)
