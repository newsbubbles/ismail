"""exam_check: the pre-flight every exam runs before it reaches the person (ismail/exam_check.py has the checks)."""
from .api import OpError, op
from . import exam_check as EC


@op()
def exam_check(clips: list = None, page: str = None, key: dict = None, secrets: list = None,
               answers_path: str = None, submit_url: str = None, submit_body: dict = None,
               lufs_tol: float = 1.0, choices: list = None, question: str = '') -> str:
    """Check an exam before it goes to the person: run it on every exam page and show the page only on READY. Reads
    the clips and the page and changes nothing, except one test answer marked preflight when submit_url is given.
    Checks that every clip exists and decodes, that the clips sit within lufs_tol of one loudness, and that a blind
    exam cannot be told by anything but the sound: no class or secret in file names, URLs, metadata tags or the page
    source (or the scripts and styles it loads), no key file the page loads, no format, length, leading-silence or
    order that separates the classes. On pairs labelled 1A, 1B, 2A ... whose real side moves between pairs, a choice
    of sides about the key ('A is the real band' / 'B is the real band', or bare 'A' / 'B' under a "which is real?"
    question) fails, and other side choices warn: ask "real or fake?" per clip. exam_eye_crops is the picture gate
    you take yourself; this one checks the page and its files.

    Args:
        clips: clip paths or [{label, path}]; default the clips found in page.
        page: the exam's HTML file or its URL.
        key: {clip label, file name or path: its class}, for the blind-leak checks.
        secrets: words that must not show anywhere (source names ...).
        answers_path: the file you read answers from; checked to receive the test answer.
        submit_url: the page's Submit URL; a test answer marked preflight is POSTed to it.
        submit_body: the JSON body to POST; default {preflight: true, note: ...}.
        lufs_tol: the widest loudness spread allowed across clips, in LU (dB RMS for very short clips).
        choices: the exam's one overall single choice, as its option texts.
        question: the text of the question that choices answers.
    """
    try:
        ready, lines = EC.run(clips=clips, page=page, key=key, secrets=secrets, answers_path=answers_path,
                              submit_url=submit_url, submit_body=submit_body, lufs_tol=lufs_tol, choices=choices,
                              question=question)
    except (OSError, ValueError) as e:
        raise OpError(f"exam_check: {e}")
    return '\n'.join(lines)


@op()
def exam_eye_crops(pairs: list, out: str, windows: list = None, n_windows: int = 3, seed: int = 0) -> str:
    """Make the blind crop check, step 1 (a gate before a real-vs-made exam): writes the same time window cut from
    the real and the made clip of each pair as spectrogram images side by side ("1" and "2" in a random order) into
    out, with the key hidden in out/key.json. Look at every out/q*.png and pick the side that looks real, WITHOUT
    opening out/key.json, then exam_eye_score(out, {1: '2', 2: '1', ...}). If you can tell from the picture, so can
    they. Not only before an exam: it is a measurement you can run alone whenever spectrogram's zoom triggers fire (a
    texture word, numbers close but the ear says no, a voice or played instrument, two rounds without progress).
    exam_picture_round is the page for the person; this one is for your own eye.

    Args:
        pairs: [[real_path, made_path], ...], audio files.
        out: the folder to write q01.png ..., questions.json and key.json into (made if missing).
        windows: per pair, [[t0, t1], ...] in seconds (a word +-60 ms); default n_windows per pair.
        n_windows: windows of 0.35 s spread evenly over 15% to 85% of the shorter clip, used when windows is none.
        seed: the random seed for which side shows the real clip.
    """
    from . import exam_check as EC
    try:
        n = EC.eye_crops(pairs, out, windows, n_windows, seed=seed)
    except (OSError, ValueError, RuntimeError) as e:
        raise OpError(f"exam_eye_crops: {e}")
    return (f"{n} crop pairs in {out} (q01.png ... q{n:02d}.png; questions.json says each one's pair and window). "
            f"Do not open key.json. Look at each and pick the side that looks real, then exam_eye_score(out, "
            f"{{1: '1' or '2', ...}}).")


@op()
def exam_eye_score(out: str, answers: dict) -> str:
    """Score the blind crop check, step 2: your picks from exam_eye_crops against the hidden key (it saves them to
    out/answers.json first). NOT READY when you beat chance (p < 0.05): the picture gives the real side away, so the
    person will likely hear it too.

    Args:
        out: the folder exam_eye_crops wrote.
        answers: {question number: '1' or '2'}, the side that looks real to you.
    """
    from . import exam_check as EC
    try:
        ok, lines = EC.eye_score(out, answers)
    except (OSError, ValueError) as e:
        raise OpError(f"exam_eye_score: {e}")
    return '\n'.join(lines)


@op()
def exam_picture_round(out: str, items: list, title: str, intro: str = '', seed: int = 0, f_lo: float = 0.0,
                       f_hi: float = 16000.0, labels: dict = None, host: bool = True, port: int = 8871) -> str:
    """Build the eye exam page for the person in out and serve it (ledger:M165 step 2, vox's word-picture round):
    one sound per card, the real picture and ours of the same window stacked so one shows at a time (F flips, Shift
    peeks, B blinks: the eye reads a difference as movement), M / S / 0 answers about the picture showing, and
    comments pinned at a time and frequency (a click, or a dragged box). The key is served only after they answer.
    One card shows at a time, with Back and Next; on a phone a finger on a picture scrolls until Mark is on, and each
    mark has a Remove button. One server serves rounds from every song; a name another song's round holds gets the
    song's name in front, and the reply gives the URL and phone link to use. If the round can't be served it says
    why instead of giving a link. Read the answers with exam_picture_score(out).
    Reach for it whenever the person should see a difference and mark it ("show me the difference", my voice
    against the render, two takes side by side, where does it go wrong): a static spectrogram PNG they can look at
    but not mark is the wrong answer to that (Nate, 10-12).

    Args:
        out: the round's folder (its name is the round's name); its parent is what the page server serves.
        items: [{word, real: path, other: path, window: [t0, t1] s, other_window (default the same), words:
            [[t0, t1, text]] in the real file, other_label: what ours is, said after the answer, version, ask}].
        title: the page's title.
        intro: text shown above the cards.
        seed: the random seed for the real-first / real-second order (balanced across cards).
        f_lo: the pictures' lowest frequency, Hz.
        f_hi: the pictures' highest frequency, Hz.
        labels: the page's words {real, ours, play}; default "This one is the real one", "This one is ours", "Play
            the real sound".
        host: True starts the page server on 127.0.0.1:port unless it runs and registers the round; False only builds.
        port: the page server's port.
    """
    import os
    from . import exampage as X
    try:
        man = X.build(out, items, title, intro, seed=seed, f_lo=f_lo, f_hi=f_hi, labels=labels)
    except (OSError, KeyError, ValueError) as e:
        raise OpError(f"exam_picture_round: {e} (each item needs word, real, other and window)")
    rnd = man['round']
    if not X.SAFE.match(rnd):
        raise OpError(f"the round folder's name {rnd!r} must be letters, digits, '_', '-' or '.'")
    url = None
    if host:
        try:
            url = X.host(os.path.dirname(os.path.abspath(out)), port, rnd)
        except (OSError, X.CannotServe) as e:
            raise OpError(f"exam_picture_round: the round is built in {out}, but it can't be served: {e}")
        rnd = url.rsplit('/', 1)[1]      # the served name: the song's name in front when another round holds it
    return (f"round {rnd}: {len(man['items'])} cards in {out}" + (f"; open {url}" if url else
            f"; serve with python -m ismail.exampage register {os.path.abspath(out)}") +
            ". The key is served only after a submit; answers land in answers.jsonl; exam_picture_score(out) reads "
            f"the last one. On the phone: phone_panel_show(link='/eye/{rnd}?from=phone', link_label='Open the picture "
            f"round') (the phone server passes /eye/ through to this page; it works while the page server runs).")


@op()
def exam_picture_score(out: str) -> str:
    """Score the last answers of an exam_picture_round against its key: per card right, WRONG (ours fooled them),
    cant or none, with flips, blinks and plays, their note, and each pinned comment on the REAL picture or OURS,
    then the tally per version. Reads only; exam_eye_score scores your own crop picks instead.

    Args:
        out: the round's folder exam_picture_round built.
    """
    from . import exampage as X
    try:
        return X.score(out)
    except (OSError, KeyError, ValueError) as e:
        raise OpError(f"exam_picture_score: {e}")
