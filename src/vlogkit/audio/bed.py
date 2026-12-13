"""`vlogkit ses-ekle VIDEO SES`: the user's own song or voice recording laid into a finished video.

Song (default):
The song plays from `start` (or from where its drop lands on a given second of the video), loops
with a crossfade when it is shorter than the video, fades in and out and sits at a bed level. A
video without sound of its own (or with `sound=False`) gets the song as its whole soundtrack at
the delivery loudness. A video with sound keeps it, brought to the delivery loudness first: the
music sits `level` LUFS under it and ducks under speech (its loud stretches that whisper hears as
speech; all of them without whisper). The picture is copied, not encoded, into a new file next
to the video; the original is never touched.

The license note and the studio's license card name the song as the user's own file, next to the
library media the video already used.

Voice recording (`narrate`, `--konusma`): the recording becomes the video's speech at the delivery
loudness, from a second of the video on (`at`). The video's own sound, if kept, sits `level` LUFS
under it and ducks while the voice talks. A recording longer than the video is cut at its end:
the picture is copied, so editing the shots to the voice is a project's job (CLAUDE.md). The new
video has speech of its own, so captions, word cuts and the studio's word strip work on it.
"""

from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from pathlib import Path

from vlogkit.analysis.loudness import Loudness, measure
from vlogkit.audio.level import duck_keys, gain_expr
from vlogkit.audio.loudness import normalize
from vlogkit.audio.mix import AudioGraph
from vlogkit.export import licenses
from vlogkit.ff import MediaInfo, PathLike, ffmpeg, probe

TARGET = -14.0  # delivery loudness (`vlogkit check`)
SILENT = -60.0  # integrated LUFS below this: the video's sound track is empty
FADE_IN = 1.0
FADE_OUT = 2.0
LOOP_FADE = 2.0  # crossfade where the song starts over
MIN_SONG = 4.0  # s of song left after the start: less is not a bed


@dataclass(frozen=True)
class Bed:
    video: Path  # the new file
    song: Path
    start: float  # second of the song at the video's start (negative: the music enters later)
    plays: int  # times the song runs (2+: looped)
    drop: float | None  # the song's drop and the video second it lands on
    drop_at: float | None
    alone: bool  # the music is the whole soundtrack
    ducked: int  # speech stretches the music ducks under
    speech_from: str  # "konuşma" (whisper) | "ses" (audible stretches) | ""
    loudness: Loudness
    duration: float
    license: Path | None


@dataclass(frozen=True)
class Voiceover:
    video: Path  # the new file
    voice: Path
    start: float  # second of the recording the video hears first
    at: float  # second of the video where the voice starts
    cut: float  # s of the recording past the video's end (not in the new file)
    alone: bool  # the voice is the whole soundtrack
    ducked: int  # voice stretches the video's own sound ducks under
    loudness: Loudness
    duration: float
    license: Path | None


def seconds(text: str | float | None) -> float | None:
    """Seconds from "42", "42,5", "0:42" or "1:02.5"."""
    if text is None or isinstance(text, int | float):
        return text
    m = re.fullmatch(r"\s*(?:(\d+):)?(\d+(?:[.,]\d+)?)\s*", str(text))
    if not m:
        raise ValueError(f"{text}: süre anlaşılmadı (42, 0:42 ya da 1:02.5)")
    return int(m.group(1) or 0) * 60 + float(m.group(2).replace(",", "."))


def output_for(video: Path, tag: str = "muzikli") -> Path:
    """<ad>_muzikli.mp4 (a voice: _sesli) next to the video; an earlier one stays (_muzikli2...)."""
    out = video.with_name(f"{video.stem}_{tag}.mp4")
    n = 2
    while out.exists():
        out = video.with_name(f"{video.stem}_{tag}{n}.mp4")
        n += 1
    return out


def pick_drop(drops: list[float], at: float) -> float:
    """The song's first drop that needs no silent lead-in to land on `at`, else its first."""
    if not drops:
        raise ValueError("şarkıda drop bulunamadı: --drop ile şarkıdaki saniyesini ver")
    return next((d for d in drops if d >= at), drops[0])


def song_drops(song: Path) -> list[float]:
    from vlogkit.analysis.beats import BeatsUnavailable
    from vlogkit.analysis.music import analyze

    try:
        return analyze(song).drops
    except (BeatsUnavailable, ValueError) as e:
        raise ValueError(f"şarkının vuruşları okunamadı ({e}): --drop ile ver") from e


def plays(left: float, need: float, xfade: float = LOOP_FADE) -> int:
    """How many runs of the song (`left` s each, joined by `xfade` s crossfades) cover `need` s."""
    if left >= need:
        return 1
    return 1 + math.ceil((need - left) / (left - xfade))


def loud_spans(
    momentary: list[tuple[float, float]], floor: float, bridge: float = 0.3
) -> list[tuple[float, float]]:
    """Stretches whose momentary loudness (400 ms windows ending at t) reaches `floor`."""
    spans: list[list[float]] = []
    for t, v in momentary:
        if v < floor:
            continue
        a = max(0.0, t - 0.4)
        if spans and a - spans[-1][1] <= bridge:
            spans[-1][1] = t
        else:
            spans.append([a, t])
    return [(a, b) for a, b in spans]


def overlap(
    a: list[tuple[float, float]], b: list[tuple[float, float]]
) -> list[tuple[float, float]]:
    return [(max(x0, y0), min(x1, y1)) for x0, x1 in a for y0, y1 in b if min(x1, y1) > max(x0, y0)]


def speech_spans(video: PathLike, level: float) -> tuple[list[tuple[float, float]], str]:
    """Where the video talks. Its loud stretches (within 10 LU of its own `level`) say where;
    whisper says which of them are speech (its line times are too coarse to duck by: one line
    ran 7-20 s over 3 s of words). Without whisper every loud stretch counts."""
    from vlogkit.analysis.loudness import momentary
    from vlogkit.analysis.transcribe import transcribe

    loud = loud_spans(momentary(video), level - 10)
    try:
        segs = transcribe(video)
    except (RuntimeError, OSError):
        return loud, "ses"
    lines = [(s.start, s.end) for s in segs if not s.suspicious and s.text.strip()]
    return overlap(loud, lines), "konuşma"


def music_chain(
    g: AudioGraph, song: Path, start: float, runs: int, gain: float, keys: list[tuple[float, float]]
) -> str:
    """The song from `start` (a negative start delays it), `runs` times with crossfades, faded,
    cut to the graph's length, at `gain` dB and ducked by `keys`."""
    delay = max(0.0, -start)
    start = max(0.0, start)
    need = g.duration - delay
    parts = []
    for k in range(runs):
        i = g.input(song)
        parts.append(
            f"[{i}:a]atrim=start={start:.4f},asetpts=PTS-STARTPTS,aresample=48000,"
            f"aformat=sample_fmts=fltp:channel_layouts=stereo[bed{k}]"
        )
    last = "bed0"
    for k in range(1, runs):
        parts.append(f"[{last}][bed{k}]acrossfade=d={LOOP_FADE}:c1=tri:c2=tri[bedx{k}]")
        last = f"bedx{k}"
    fade_out = min(FADE_OUT, need / 4)
    ms = round(delay * 1000)
    parts.append(
        f"[{last}]atrim=end={need:.4f},volume={gain:.2f}dB,afade=t=in:d={min(FADE_IN, need / 4):.3f},"
        f"afade=t=out:st={need - fade_out:.4f}:d={fade_out:.3f},adelay={ms}|{ms},"
        f"volume='{gain_expr(keys)}':eval=frame"
    )
    return g.chain(";".join(parts), "music", stem="music")


def lay(
    video: PathLike,
    song: PathLike,
    out: Path | None = None,
    start: float | None = None,
    drop_at: float | None = None,
    drop: float | None = None,
    level: float = -20.0,
    duck: float = -10.0,
    sound: bool = True,
    work: Path | None = None,
) -> Bed:
    video, song, info, length = _open(video, song)
    song_len = probe(song).duration
    if drop is not None and drop_at is None:
        raise ValueError("--drop yalnız --drop-at ile: drop'un videoda nereye geleceğini söyle")
    if drop_at is not None:
        if start is not None:
            raise ValueError("--start ile --drop-at birlikte olmaz: başlangıcı drop belirler")
        if not 0 <= drop_at < length:
            raise ValueError(f"--drop-at {drop_at:g} sn videonun dışında ({length:.1f} sn)")
        drop = drop if drop is not None else pick_drop(song_drops(song), drop_at)
        start = drop - drop_at
    start = start or 0.0
    left = song_len - max(0.0, start)
    if left < MIN_SONG:
        raise ValueError(f"şarkı {start:g} sn'den sonra {left:.1f} sn kalıyor ({song_len:.0f} sn)")
    runs = plays(left, length - max(0.0, -start))

    own_level = _own_level(video, info, sound)
    own = own_level > SILENT
    spans, source = speech_spans(video, own_level) if own and duck else ([], "")
    keys = duck_keys(spans, duck, length) if spans else []
    g = AudioGraph(length)
    if own:
        _own_chain(g, video, TARGET - own_level)
    music_chain(g, song, start, runs, level - measure(song).integrated if own else 0.0, keys)
    out = out or output_for(video)
    got = _render(g, video, song, out, work)
    marks = [(drop_at, "drop")] if drop_at is not None else []
    lic = record(video, out, own, length, float(info.fps), licenses.own_music(song), marks)
    return Bed(out, song, start, runs, drop, drop_at, not own, len(spans), source, got, length, lic)


def narrate(
    video: PathLike,
    voice: PathLike,
    out: Path | None = None,
    start: float | None = None,
    at: float | None = None,
    level: float = -20.0,
    duck: float = -10.0,
    sound: bool = True,
    work: Path | None = None,
) -> Voiceover:
    """The user's voice recording as the video's speech (see the module text)."""
    from vlogkit.analysis.loudness import momentary

    video, voice, info, length = _open(video, voice)
    start, at = start or 0.0, at or 0.0
    if not 0 <= at < length:
        raise ValueError(f"--at {at:g} sn videonun dışında ({length:.1f} sn)")
    voice_len = probe(voice).duration
    if start >= voice_len:
        raise ValueError(f"kayıt {voice_len:.1f} sn: {start:g} sn'den başlayamaz")
    voice_level = measure(voice).integrated
    if voice_level <= SILENT:
        raise ValueError(f"{voice.name}: kayıt sessiz")
    room = length - at
    cut = max(0.0, voice_len - start - room)
    own_level = _own_level(video, info, sound)
    own = own_level > SILENT
    spans = [
        (a - start + at, b - start + at)
        for a, b in loud_spans(momentary(voice), voice_level - 10)
        if b > start
    ]
    g = AudioGraph(length)
    if own:
        keys = duck_keys(spans, duck, length) if duck else []
        i = _own_chain(g, video, level - own_level)
        g.append(i, f"volume='{gain_expr(keys)}':eval=frame")
    i = g.input(voice)
    ms = round(at * 1000)
    end = min(room, voice_len - start)
    g.chain(
        f"[{i}:a]atrim=start={start:.4f},asetpts=PTS-STARTPTS,aresample=48000,"
        f"aformat=sample_fmts=fltp:channel_layouts=stereo,volume={TARGET - voice_level:.2f}dB,"
        f"atrim=end={end:.4f},afade=t=in:d=0.02,afade=t=out:st={max(0.0, end - 0.3):.4f}:d=0.3,"
        f"adelay={ms}|{ms}",
        "voice",
        "voice",
    )
    out = out or output_for(video, "sesli")
    got = _render(g, video, voice, out, work)
    lic = record(video, out, own, length, float(info.fps), None, [(at, "seslendirme")])
    return Voiceover(
        out, voice, start, at, cut, not own, len(spans) if own else 0, got, length, lic
    )


def _open(video: PathLike, audio: PathLike) -> tuple[Path, Path, MediaInfo, float]:
    """Both files resolved, the video's info and its exact length (whole frames)."""
    video, audio = Path(video).expanduser().resolve(), Path(audio).expanduser().resolve()
    for p in (video, audio):
        if not p.is_file():
            raise FileNotFoundError(p)
    info = probe(video, count_frames=True)
    if info.fps is None:
        raise ValueError(f"{video.name}: görüntü yok")
    return video, audio, info, float(info.frames / info.fps if info.frames else info.duration)


def _own_level(video: Path, info: MediaInfo, sound: bool) -> float:
    return measure(video).integrated if sound and info.has_audio else -math.inf


def _own_chain(g: AudioGraph, video: Path, gain: float) -> str:
    i = g.input(video)
    return g.chain(
        f"[{i}:a]aresample=48000,aformat=channel_layouts=stereo,volume={gain:.2f}dB,apad",
        "video",
        "main",
    )


def _render(g: AudioGraph, video: Path, audio: Path, out: Path, work: Path | None) -> Loudness:
    """The mix at the delivery loudness under the copied picture."""
    from vlogkit.config import BUILD_DIR

    tag = hashlib.sha1(f"{video}|{audio}".encode()).hexdigest()[:6]
    work = work or BUILD_DIR / "ses-ekle" / f"{video.stem}-{tag}"
    work.mkdir(parents=True, exist_ok=True)
    wav = work / "ses.wav"
    got = normalize(g, wav, target=TARGET, verbose=False)
    out.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg(
        [
            *("-y", "-i", video, "-i", wav, "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy"),
            *("-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-movflags", "+faststart", out),
        ]
    )
    return got


def record(
    video: Path,
    out: Path,
    keep_audio: bool,
    duration: float,
    fps: float,
    own: dict | None = None,
    marks: list[tuple[float, str]] = (),
) -> Path | None:
    """The new video's license note and studio timeline: the source's timeline (same picture,
    same shots) with the user's song (`own`) added to its licenses and `marks` to its notes.
    Without the source's sound, its library music and effects are not in the new video anymore."""
    from vlogkit.export import timeline

    src = timeline.load(video)
    data = {k: v for k, v in (src or {}).items() if k not in ("stale", "stamp", "licenses")}
    if not src or src.get("stale"):
        data = {"version": timeline.VERSION, "project": None, "variant": None, "tracks": []}
        data |= {"duration": round(duration, 3), "fps": fps}
    items = ((src or {}).get("licenses") or {}).get("items") or []
    if not keep_audio:
        items = [e for e in items if e["kind"] not in ("music", "sfx")]
    items = [*([own] if own else []), *(e for e in items if not (own and e.get("own")))]
    if items:
        data["licenses"] = {
            "items": items,
            "dispute": licenses.dispute_text(out.name, items),
            "file": str(licenses.sidecar(out)),
        }
    if marks:
        notes = timeline.track(data, "notes")
        if notes is None:
            notes = {"id": "notes", "label": "Notlar", "items": []}
            data["tracks"] = [*data.get("tracks", []), notes]
        notes["items"] = [*notes["items"], *(timeline.item(t, t, label) for t, label in marks)]
    timeline.write(data, out)
    return licenses.write_items(out, items) if items else None
