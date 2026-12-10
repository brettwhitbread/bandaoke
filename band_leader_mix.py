"""Render the saved song's stereo mix and request-sized waveform peaks."""
from array import array
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import wave

RATE = 44100
PEAK_STEP = 882  # 50 waveform buckets per second.
PROBE_RATE = 8000
CLICK_NAME = re.compile(r"\b(click|metronome|count[ -]?in)\b", re.I)
MAX_LENGTH = 60 * 60
LOCK = threading.Lock()
CACHE = tempfile.TemporaryDirectory(prefix="bandaoke-mix-")
cached = None


@dataclass(frozen=True)
class Mix:
    signature: str
    folder: Path
    duration: float
    origin: float
    peaks: list
    has_click: bool
    gain: str


def project_for(song):
    project = song.get("project") or song.get("preparation") or {}
    if isinstance(project, str):
        project = json.loads(project)
    return project


def project_audio(song, folder):
    project = project_for(song)
    entries = {Path(file["path"]).name: file for file in song["files"] if file["path"].startswith("audio/")}
    saved = project.get("tracks") or [{"fileName": name} for name in entries]
    has_solo = any(track.get("solo") for track in saved if track.get("fileName") in entries)
    tracks = []
    folder = folder.resolve()
    for track in saved:
        entry = entries.get(track.get("fileName"))
        if not entry:
            continue
        path = (folder / entry["path"]).resolve()
        if not path.is_relative_to(folder) or not path.is_file():
            raise ValueError("Saved audio is missing from the song folder")
        side = track.get("channel") if track.get("split") else None
        offset = float(track.get("offset", 0)) / 1000
        volume = float(track.get("volume", 100)) / 100
        if not math.isfinite(offset) or abs(offset) > MAX_LENGTH or not math.isfinite(volume):
            raise ValueError("Invalid saved audio offset or gain")
        tracks.append({
            "path": str(path), "hash": entry["sha256"], "source": entry["path"], "offset": offset,
            "side": side if side in ("L", "R") else None, "pan": track.get("panMode", "Mono"),
            "click_name": bool(CLICK_NAME.search(str(track.get("name") or path.stem).replace("_", " "))),
            "volume": max(0, min(1.5, volume)) if not track.get("mute") and (not has_solo or track.get("solo")) else 0,
        })
    if len(tracks) > 32:
        raise ValueError("Band Leader supports up to 32 prepared audio tracks")
    return tracks


def run(ffmpeg, args):
    options = {"capture_output": True, "timeout": 180}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    result = subprocess.run([str(ffmpeg), "-nostdin", "-v", "error", "-y", *args], **options)
    if result.returncode:
        message = result.stderr.decode("utf-8", "replace").strip().splitlines()
        raise ValueError("Audio render failed" + (": " + message[-1][:250] if message else ""))
    return result.stdout


def mono_samples(ffmpeg, track, rate, limit):
    args = ["-i", track["path"], "-t", str(limit)]
    if track["side"]:
        side = 0 if track["side"] == "L" else 1
        args.extend(("-af", f"aformat=channel_layouts=stereo,pan=mono|c0=c{side}"))
    pcm = array("h")
    pcm.frombytes(run(ffmpeg, [*args, "-ac", "1", "-ar", str(rate), "-f", "s16le", "-"]))
    if sys.byteorder != "little":
        pcm.byteswap()
    return pcm


def pulse_types(pulses):
    opening = pulses[:12]
    return {False: min(opening, key=lambda pulse: pulse[2]),
            True: max(opening, key=lambda pulse: pulse[2])}


def click_pulses(samples):
    """Recognize an isolated, repeating click without removing mixed audio."""
    frame = PROBE_RATE // 200
    pulses = []
    for i in range(0, len(samples), frame):
        chunk = samples[i:i + frame]
        peak = max(max(chunk), -min(chunk))
        if peak < 590:
            continue
        if pulses and i - pulses[-1][1] <= 4 * frame:
            start, _, maximum = pulses[-1]
            if i - start >= PROBE_RATE // 10:
                return []
            pulses[-1] = (start, i, max(maximum, peak))
        else:
            pulses.append((i, i, peak))
    if len(pulses) < 12 or pulses[0][0] > 6 * PROBE_RATE:
        return []
    gaps = [(b[0] - a[0]) / PROBE_RATE for a, b in zip(pulses, pulses[1:])]
    if min(gaps) < .15 or max(gaps) > 2:
        return []
    # Allow up to one analysis frame of alignment error when comparing
    # the same pulse shape at different sample positions.
    width = PROBE_RATE // 50
    templates = {}
    for accent, (start, _, peak) in pulse_types(pulses).items():
        reference = samples[start:start + width]
        templates[accent] = reference, math.sqrt(sum(value * value for value in reference)), peak
    threshold = (templates[False][2] + templates[True][2]) / 2
    for pulse in pulses[::max(1, len(pulses) // 32)]:
        reference, energy, _ = templates[pulse[2] > threshold]
        match = False
        for offset in range(max(0, pulse[0] - frame), pulse[0] + frame + 1):
            shape = samples[offset:offset + width]
            norm = energy * math.sqrt(sum(value * value for value in shape))
            if norm and sum(a * b for a, b in zip(reference, shape)) >= .95 * norm:
                match = True
                break
        if not match:
            return []
    return pulses


def contains_click(ffmpeg, tracks):
    audible = [track for track in tracks if track["volume"]]
    if any(track["click_name"] for track in audible):
        return True
    # Recognition only controls the optional browser count-in. The
    # original click always goes through the same mix as every other stem.
    return any(click_pulses(mono_samples(ffmpeg, track, PROBE_RATE, MAX_LENGTH))
               for track in audible if track["side"])


def render(ffmpeg, tracks, path, origin):
    args, filters = [], []
    for i, track in enumerate(tracks):
        args.extend(("-i", track["path"]))
        chain = [f"aresample={RATE}", "aformat=channel_layouts=stereo"]
        if track["side"]:
            channel = "c0" if track["side"] == "L" else "c1"
            left = "0*c0" if track["pan"] == "R" else channel
            right = "0*c0" if track["pan"] == "L" else channel
            chain.append(f"pan=stereo|c0={left}|c1={right}")
        delay = round(track["offset"] * RATE) - origin
        if delay:
            chain.append(f"adelay={delay}S:all=1")
        chain.append(f"volume={track['volume']}")
        filters.append(f"[{i}:a]" + ",".join(chain) + f"[a{i}]")
    joined = "".join(f"[a{i}]" for i in range(len(tracks)))
    filters.append(f"{joined}amix=inputs={len(tracks)}:normalize=0[mix]")
    run(ffmpeg, [*args, "-filter_complex", ";".join(filters), "-map", "[mix]",
                 "-t", str(MAX_LENGTH), "-c:a", "pcm_f32le", str(path)])


def waveform(path):
    with wave.open(str(path), "rb") as source:
        duration = source.getnframes() / RATE
        if duration <= 0:
            raise ValueError("No saved stem audio overlaps the song timeline")
        peaks = []
        while block := source.readframes(PEAK_STEP):
            samples = array("h", block)
            if sys.byteorder != "little":
                samples.byteswap()
            peaks.append(round(max(max(samples), -min(samples)) / 32768, 4))
    return duration, peaks


def headroom_filter(ffmpeg, path):
    options = {"capture_output": True, "timeout": 180}
    if os.name == "nt":
        options["creationflags"] = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS
    result = subprocess.run(
        [str(ffmpeg), "-nostdin", "-hide_banner", "-i", str(path),
         "-af", "astats=metadata=0:reset=0", "-f", "null", "-"],
        **options,
    )
    report = result.stderr.decode("utf-8", "replace")
    levels = re.findall(r"Peak level dB:\s*(-inf|[+-]?\d+(?:\.\d+)?)", report)
    if result.returncode or not levels:
        raise ValueError("Could not measure preview mix headroom")
    # A single gain preserves the balance and transients of the saved mix.
    gain = min(0, -3 - max(map(float, levels)))
    return f"volume={gain:.8f}dB"


def get_mix(ffmpeg, tracks):
    global cached
    signature = hashlib.sha256(json.dumps(tracks, sort_keys=True).encode()).hexdigest()
    if cached and cached.signature == signature:
        return cached
    if not tracks:
        raise ValueError("This song has no saved audio stems")
    folder = Path(CACHE.name) / signature
    folder.mkdir(exist_ok=True)
    origin = min(0, *(round(track["offset"] * RATE) for track in tracks))
    has_click = contains_click(ffmpeg, tracks)
    unscaled = folder / "float-mix.wav"
    path = folder / "mix.wav"
    try:
        render(ffmpeg, tracks, unscaled, origin)
        gain = headroom_filter(ffmpeg, unscaled)
        run(ffmpeg, ["-i", str(unscaled), "-af", gain,
                     "-c:a", "pcm_s16le", str(path)])
    finally:
        unscaled.unlink(missing_ok=True)
    duration, peaks = waveform(path)
    if cached:
        # The native player can still hold the prior WAV open on Windows.
        shutil.rmtree(cached.folder, ignore_errors=True)
    cached = Mix(signature, folder, duration, origin / RATE, peaks, has_click, gain)
    return cached


@lru_cache(maxsize=4)
def has_rubberband(ffmpeg):
    return bool(re.search(rb"^\s*[.A-Z]{3}\s+rubberband\s", run(ffmpeg, ["-filters"]), re.M))


def performance_filter(ffmpeg, semitones, rate):
    pitch = 2 ** (semitones / 12)
    if has_rubberband(ffmpeg):
        return (f"rubberband=tempo={rate:.12f}:pitch={pitch:.12f}:"
                "pitchq=quality:transients=crisp:channels=together")
    if not semitones:
        return f"atempo={rate:.12f}"
    shifted = round(RATE * pitch)
    return (f"asetrate={shifted},aresample={RATE}:filter_size=64,"
            f"atempo={rate * RATE / shifted:.12f}")


def open_audio(ffmpeg, mix, semitones, rate=1.0):
    path = mix.folder / f"preview-{semitones}-{rate:.9f}.flac"
    if not path.exists():
        source = mix.folder / "mix.wav"
        temporary = path.with_suffix(".tmp.flac")
        shifted = mix.folder / "processed.wav"
        filters = []
        try:
            if semitones or rate != 1:
                length = round(mix.duration * RATE / rate)
                process = performance_filter(ffmpeg, semitones, rate)
                run(ffmpeg, ["-i", str(source), "-af",
                             f"{process},apad=whole_len={length},atrim=end_sample={length}",
                             "-c:a", "pcm_f32le", str(shifted)])
                source = shifted
                filters = ["-af", headroom_filter(ffmpeg, source)]
            run(ffmpeg, ["-i", str(source), *filters, "-c:a", "flac", "-sample_fmt", "s16", str(temporary)])
            temporary.replace(path)
            # Tempo and key changes create sizeable variants. Keep the last
            # six files while allowing any open Windows response to finish.
            renders = sorted(mix.folder.glob("preview-*.flac"), key=lambda p: p.stat().st_mtime, reverse=True)
            for old in [item for item in renders if item != path][5:]:
                try:
                    old.unlink()
                except OSError:
                    pass
        finally:
            temporary.unlink(missing_ok=True)
            shifted.unlink(missing_ok=True)
    return path.open("rb")

def headphone_stem(ffmpeg, mix, tracks, index, key, rate):
    """Cache per-song, per-performance stem files outside the show library."""
    if not 0 <= index < len(tracks):
        raise ValueError("Unknown headphone stem")
    folder = mix.folder / f"stems-{key}-{rate:.9f}"
    folder.mkdir(exist_ok=True)
    if index == 0:
        os.utime(folder, None)
        variants = sorted(mix.folder.glob("stems-*"), key=lambda p: p.stat().st_mtime_ns, reverse=True)
        for stale in [p for p in variants if p != folder and p.name != "stems-0-1.000000000"][1:]:
            shutil.rmtree(stale, ignore_errors=True)
    path = folder / f"{index}.flac"
    if path.is_file():
        return path
    length = round(mix.duration * RATE / rate)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        source = Path(tmp) / "source.wav"
        if key or rate != 1:
            source = headphone_stem(ffmpeg, mix, tracks, index, 0, 1.0)
            chain = []
        else:
            render(ffmpeg, [tracks[index]], source, round(mix.origin * RATE))
            chain = [mix.gain]
        if key or rate != 1:
            chain.append(performance_filter(ffmpeg, key, rate))
        chain.extend([f"apad=whole_len={length}", f"atrim=end_sample={length}"])
        result = Path(tmp) / "stem.flac"
        run(ffmpeg, ["-i", str(source), "-af", ",".join(chain), "-sample_fmt", "s32", str(result)])
        result.replace(path)
    return path

# Bandaoke workspace update V34
