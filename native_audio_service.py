"""Local native Rubber Band transport for headphones or an explicitly selected SQ device."""
import argparse
from concurrent.futures import Future
import json
import math
import os
from pathlib import Path
import queue
import shutil
import subprocess
import tempfile
import threading
import time
from urllib.parse import urlsplit, parse_qs
import sys
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from collections import deque

import numpy as np
import sounddevice as sd
import soundfile as sf
from headphone_bank import HeadphoneBank

from bandaoke_native_audio import RubberBand

BLOCK = 512
OWNER_TIMEOUT = 2.5
SERVER_OWNER = "show-server"


def devices():
    apis = sd.query_hostapis()
    return [
        {"index": index, "name": info["name"], "host_api": apis[info["hostapi"]]["name"],
         "outputs": info["max_output_channels"], "rate": int(info["default_samplerate"])}
        for index, info in enumerate(sd.query_devices()) if info["max_output_channels"] > 0
    ]


def select_device(config, channels):
    name, api = config.get("sq_device_name"), config.get("sq_host_api")
    if not name or not api:
        raise ValueError("Set sq_device_name and sq_host_api in native_audio_config.json")
    matches = [entry for entry in devices() if entry["name"] == name and entry["host_api"] == api]
    if len(matches) != 1:
        raise ValueError("Configured SQ output device was not found uniquely")
    device = matches[0]
    if device["outputs"] < channels:
        raise ValueError(f"Configured SQ device exposes {device['outputs']} outputs, but channel {channels} is required")
    return device


class DeskCapture:
    """Read a shared Windows recording endpoint independently of song playback."""
    def __init__(self, player):
        self.player = player
        self.lock = threading.RLock()
        self.feeds = {}
        self.devices = {}

    def enumerate(self):
        def list_devices():
            apis = sd.query_hostapis()
            return [dict(name=d['name'], index=i, channels=min(32, d['max_input_channels']),
                         rate=round(d['default_samplerate']))
                    for i,d in enumerate(sd.query_devices())
                    if d['max_input_channels'] and apis[d['hostapi']]['name']=='Windows WASAPI']
        entries = self.player.call_audio(list_devices)
        # Refuse ambiguous endpoint names instead of reopening a different USB device.
        with self.lock:
            self.devices = {d['name']:d for d in entries if sum(x['name']==d['name'] for x in entries)==1}
            return list(self.devices.values())

    def sample(self, name, lanes):
        if name not in self.devices:
            self.enumerate()
        with self.lock:
            device = self.devices.get(name)
            if not device:
                raise ValueError('Recording endpoint unavailable. Choose the SQ input in Windows.')
            if (not isinstance(lanes,list) or len(lanes) not in (1,2) or
                    any(type(n) is not int or not 0<=n<device['channels'] for n in lanes)):
                raise ValueError('USB return is outside this endpoint.')
            now = time.monotonic()
            feed = self.feeds.get(name)
            if feed is None:
                feed = self.feeds[name] = dict(until=now+3, blocks=deque(maxlen=8),stamp=0,seq=0,error='')
                threading.Thread(target=self.capture,args=(device,feed),daemon=True).start()
            feed['until'] = now+3
            blocks = list(feed['blocks'])
            seq,stamp,error = feed['seq'],feed['stamp'],feed['error']
        if error or len(blocks)<8 or now-stamp>0.65:
            return dict(bins=[],axis=[],note=error or 'Waiting for fresh show-PC audio',frames=seq)
        signal = np.concatenate([b[:,lanes] for b in blocks],axis=0)
        bins,axis = self.analyse(signal, device['rate'])
        return dict(bins=bins,axis=axis,note='Live',frames=seq)

    @staticmethod
    def analyse(signal, rate):
        count=len(signal)
        window=np.hanning(count)
        fft=np.abs(np.fft.rfft(signal*window[:,None],axis=0))*(2/window.sum())
        # Take the strongest lane in each band to preserve stereo peaks of either polarity.
        levels=20*np.log10(np.maximum(1e-6,np.max(fft,axis=1)))
        axis=20*np.power(1000,np.arange(121)/120)
        axis=axis[axis<rate/2]
        scale=count/rate
        bins=[]
        for hz in axis:
            lo=min(len(levels)-1,max(1,round(hz/1.0292*scale)))
            hi=min(len(levels),max(lo+1,1+round(hz*1.0292*scale)))
            bins.append(round(float(np.max(levels[lo:hi])),1))
        return bins,axis.tolist()

    def capture(self,device,feed):
        stream=None
        try:
            stream=self.player.call_audio(sd.InputStream,device=device['index'],
                channels=device['channels'],samplerate=device['rate'],dtype='float32',blocksize=1024)
            self.player.call_audio(stream.start)
            while time.monotonic()<feed['until']:
                block,overflow=stream.read(1024)
                with self.lock:
                    if overflow:feed['blocks'].clear()
                    feed['blocks'].append(block.copy())
                    feed['seq']+=1
                    feed['stamp']=time.monotonic()
        except Exception as exc:
            with self.lock:feed.update(error='SQ capture: '+str(exc),stamp=0)
            # Give clients the concrete driver error and throttle re-open attempts.
            time.sleep(2)
        finally:
            try:
                if stream is not None:self.player.call_audio(stream.close)
            finally:
                with self.lock:
                    if self.feeds.get(device['name']) is feed:self.feeds.pop(device['name'],None)



class Player:
    def __init__(self, dll, config):
        self.dll = dll
        self.config = config
        self.audio_calls = queue.SimpleQueue() if os.name == "nt" and config.get("sq_host_api") == "ASIO" else None
        self.pause_deadline = None
        self.lock = threading.RLock()
        self.files = []
        self.stream = self.rb = self.converted = None
        self.song_id = self.error = self.device = None
        self.entry_id = None
        self.performed = False
        self.mix_controls = {}
        self.transport_delay = 0
        self.owner = None
        self.owner_seen = 0
        self.external_revision = 0
        self.intro_owner = None
        self.intro_seen = 0
        self.intro_stream = None
        self.intro_audio = None
        self.desk_capture = DeskCapture(self)
        self.intro_cache = None
        self.intro_frame = 0
        self.intro_gain = self.intro_target = 0
        self.intro_output = 0
        self.intro_device = None
        self.original = self.bpm = 121
        self.rendered_rate = None
        self.blend = None
        self.output_anchors = deque(maxlen=128)
        self.key = 0
        self.rate = 44100
        self.start = self.duration = self.position = self.read_position = 0.0
        self.mode = "headphones"
        self.channels = 2
        self.playing = self.eof = False
        self.queue = queue.SimpleQueue()
        self.frames_written = self.frames_read = 0
        self.buffer_gaps = self.device_underflows = self.clipped_blocks = 0
        self.pending = None
        self.drained = threading.Event()
        threading.Thread(target=self.loop, daemon=True).start()

    def call_audio(self, operation, **kwargs):
        if self.audio_calls is None or threading.current_thread() is threading.main_thread():
            return operation(**kwargs)
        result = Future()
        self.audio_calls.put((operation, kwargs, result))
        return result.result()

    def run_audio_calls(self):
        # PortAudio initializes ASIO on this thread. Keep the stream lifecycle here too.
        while True:
            operation, kwargs, result = self.audio_calls.get()
            try:
                result.set_result(operation(**kwargs))
            except Exception as error:
                result.set_exception(error)

    def close_intro_stream(self):
        if self.intro_stream is not None:
            stream, self.intro_stream = self.intro_stream, None
            try:
                self.call_audio(stream.abort)
            finally:
                self.call_audio(stream.close)

    def ensure_intro_stream(self):
        if self.intro_owner is None or self.intro_stream is not None:
            return
        if self.stream is not None and self.mode == "sq":
            return
        device = self.intro_device
        stream = self.call_audio(
            sd.OutputStream,
            device=device["index"], samplerate=device["rate"],
            channels=min(32, device["outputs"]), dtype="float32",
            blocksize=0, callback=self.intro_callback,
        )
        try:
            self.call_audio(stream.start)
        except Exception:
            self.call_audio(stream.close)
            raise
        self.intro_stream = stream

    def intro_callback(self, outdata, frames, time_info, status):
        outdata.fill(0)
        self.mix_intro(outdata)

    def mix_intro(self, outdata):
        audio = self.intro_audio
        port = self.intro_output
        if audio is None or self.intro_owner is None or not 1 <= port <= outdata.shape[1]:
            return
        frames = len(outdata)
        cursor = self.intro_frame
        self.intro_frame = (cursor + frames) % len(audio)
        gain, target = self.intro_gain, self.intro_target
        if not (gain or target):
            return
        samples = audio[(cursor + np.arange(frames)) % len(audio)]
        if gain != target:
            # Ramp fader changes across one device buffer.
            samples *= np.linspace(gain, target, frames, dtype=np.float32)
            self.intro_gain = target
        else:
            samples *= gain
        output = outdata[:, port - 1]
        np.clip(output + samples, -1, 1, out=output)

    def start_intro(self, request):
        usb = request["usb"]
        device = select_device(self.config, usb)
        position = request["position"]
        gain = request["gain"]
        if type(position) not in (int, float) or not math.isfinite(position) or position < 0:
            raise ValueError("Invalid intro playback position")
        if type(gain) not in (int, float) or not 0 <= gain <= 1:
            raise ValueError("Invalid intro volume")
        key = request["path"], device["rate"]
        cached = self.intro_cache
        if cached is not None and cached[0] == key:
            audio = cached[1]
        else:
            result = subprocess.run(
                [request["ffmpeg"], "-nostdin", "-v", "error", "-i", request["path"],
                 "-vn", "-ac", "1", "-ar", str(device["rate"]),
                 "-f", "f32le", "pipe:1"],
                capture_output=True, timeout=30,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            if result.returncode or not result.stdout:
                raise ValueError("Could not decode the shared intro audio")
            audio = np.frombuffer(result.stdout, dtype="<f4")
        with self.lock:
            self.intro_cache = (key, audio)
            same_loop = request["reroute"] and self.intro_owner == request["owner"] and self.intro_audio is audio
            self.intro_owner = None
            self.intro_device, self.intro_audio, self.intro_output = device, audio, usb
            if not same_loop:
                self.intro_frame = round(position * device["rate"]) % len(audio)
                self.intro_gain = gain
            self.intro_target = gain
            self.intro_seen = time.monotonic()
            self.intro_owner = request["owner"]
            try:
                self.ensure_intro_stream()
            except Exception:
                self.stop_intro()
                raise
            return {"position": self.intro_frame / device["rate"], "duration": len(audio) / device["rate"]}

    def stop_intro(self):
        self.intro_owner = None
        self.close_intro_stream()
        return {"position": self.intro_frame / self.intro_device["rate"] if self.intro_device else 0}

    def close_stream(self):
        self.pause_deadline = None
        if self.stream is not None:
            stream, self.stream = self.stream, None
            try:
                self.call_audio(stream.abort)
            finally:
                self.call_audio(stream.close)

    def clear(self):
        self.playing = False
        self.close_stream()
        if self.rb:
            self.rb.close()
            self.rb = None
        for file in self.files:
            file.close()
        self.files.clear()
        if self.converted:
            self.converted.cleanup()
            self.converted = None
        self.song_id = None
        self.entry_id = None
        self.performed = False
        self.mix_controls = {}
        self.transport_delay = 0

    def reset_processor(self, position):
        if self.rb:
            self.rb.close()
        self.rb = None
        self.queue = queue.SimpleQueue()
        self.frames_written = self.frames_read = 0
        self.buffer_gaps = self.device_underflows = self.clipped_blocks = 0
        self.pending = None
        self.drained.clear()
        self.eof = False
        self.delay_remaining = 0
        self.delay_applied = self.delay_target = 0
        self.position = self.read_position = position
        self.output_anchors.clear()
        self.blend = None
        for file, track in zip(self.files, self.tracks):
            frame = max(0, round((position - track["offset"]) * self.rate / (self.rendered_rate or 1)))
            file.seek(min(file.frames, frame))
        if self.rendered_rate is None:
            self.rb = RubberBand(self.rate, 2 if self.stereo_mix else len(self.files), self.dll,
                                 fine_pitch=self.stereo_mix)
            self.rb.settings(self.original, self.bpm, self.key)

    def open_tracks(self, tracks, rate):
        converted = {}
        for track in tracks:
            if track.get("stems"):
                self.files.append(HeadphoneBank(track["stems"], lambda: self.live_muted,self.level))
                continue
            path = track["path"]
            if rate and path not in converted and sf.info(path).samplerate != rate:
                ffmpeg = self.config.get("ffmpeg") or shutil.which("ffmpeg")
                if not ffmpeg:
                    installed = Path(r"C:\Program Files\Bandaoke\FFmpeg\bin\ffmpeg.exe")
                    if installed.is_file():
                        ffmpeg = str(installed)
                if not ffmpeg:
                    raise ValueError("FFmpeg is required to convert the stem sample rate for the SQ device")
                if self.converted is None:
                    self.converted = tempfile.TemporaryDirectory(prefix="bandaoke-sq-")
                output = str(Path(self.converted.name) / f"{len(converted)}.wav")
                result = subprocess.run(
                    [str(ffmpeg), "-nostdin", "-v", "error", "-i", path, "-vn",
                     "-ar", str(rate), "-c:a", "pcm_f32le", output],
                    capture_output=True, timeout=20, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if result.returncode:
                    raise ValueError(f"Could not convert {Path(path).name} for the SQ device")
                converted[path] = output
            self.files.append(sf.SoundFile(converted.get(path, path)))

    def load(self, request):
        self.clear()
        self.error = None
        try:
            self.mode = request.get("mode", "headphones")
            if self.mode not in ("headphones", "sq"):
                raise ValueError("Unknown native output mode")
            self.channels = request.get("channels", 2) if self.mode == "sq" else 2
            if type(self.channels) is not int or not 1 <= self.channels <= 32:
                raise ValueError("Invalid output channel count")
            self.device = select_device(self.config, self.channels) if self.mode == "sq" else None
            if self.device:
                self.channels = min(32, self.device["outputs"])
            self.set_levels(request.get("levels",[]))
            self.tracks = request["tracks"]
            self.set_live_mutes(request.get("muted", []))
            self.stereo_mix = self.mode == "headphones" and len(self.tracks) == 1 and bool(self.tracks[0].get("stereo"))
            if not 1 <= len(self.tracks) <= (32 if self.device else 8):
                raise ValueError("Invalid stem count")
            self.original = float(request["original_bpm"])
            self.bpm = float(request.get("bpm", self.original))
            self.key = int(request.get("key", 0))
            self.validate_settings(self.bpm, self.key)
            self.rendered_rate = request.get("rendered_rate")
            if self.rendered_rate is not None and (
                not self.stereo_mix or not .5 <= self.rendered_rate <= 2
            ):
                raise ValueError("Invalid rate for the rendered stereo mix")
            self.open_tracks(self.tracks, self.device["rate"] if self.device else None)
            rates = {file.samplerate for file in self.files}
            if len(rates) != 1:
                raise ValueError("Stems have different sample rates")
            self.rate = rates.pop()
            # Opening the ASIO stream validates its format. A separate probe can
            # try to reload the driver while the intro stream is already open.
            if not self.device or self.device["host_api"] != "ASIO":
                sd.check_output_settings(device=self.device_index, samplerate=self.rate,
                                         channels=self.channels, dtype="float32")
            self.count_beats=request.get('count_beats',[])
            self.count_outputs=(request.get('count_outputs',[]) if self.mode=='sq' else [1,2])
            self.count_on=request.get('count_on',True)
            self.start = min(request.get('pre_roll',0),0, *(track["offset"] for track in self.tracks))
            self.duration = max(0, *(file.frames / self.rate * (self.rendered_rate or 1) + track["offset"]
                                     for file, track in zip(self.files, self.tracks)))
            self.reset_processor(max(self.start, min(self.duration, float(request.get("position", 0)))))
            if self.mode == "headphones":
                self.open_stream()
            self.song_id = str(request["song_id"])
        except Exception:
            self.clear()
            raise

    @property
    def device_index(self):
        return self.device["index"] if self.device else None

    def validate_settings(self, bpm, key):
        if not math.isfinite(self.original) or self.original <= 0 or not (
            max(1, round(self.original) - 10) <= bpm <= round(self.original) + 10 and -6 <= key <= 6
        ):
            raise ValueError("Invalid tempo or key")

    def set_levels(self, values):
        if not isinstance(values,list) or len(values)>512 or any(type(v) not in (float,int) or not 0<=v<=1 for v in values):
            raise ValueError('Invalid output volume')
        self.levels=tuple(values)

    def level(self,index):
        return self.levels[index] if index<len(self.levels) else .9

    def set_live_mutes(self, values):
        allowed = (set(range(1,self.channels+1)) if self.mode=="sq"
                   else set(range(len(self.tracks[0].get("stems") or self.tracks))))
        if not isinstance(values,list) or len(values)>32 or any(type(i) is not int or i not in allowed for i in values):
            raise ValueError("Invalid playback channel selection")
        self.live_muted = frozenset(values)

    def command(self, request):
        if request["action"] == "desk-capture-devices":
            return {"devices": self.desk_capture.enumerate()}
        if request["action"] == "desk-capture-spectrum":
            return self.desk_capture.sample(request.get("device"),request.get("lanes"))

        if request["action"] == "intro-start":
            return self.start_intro(request)
        if request["action"] in ("intro-level", "intro-stop"):
            with self.lock:
                if self.intro_owner is None or self.intro_owner != request.get("owner"):
                    if request["action"] == "intro-stop":
                        return {}
                    raise ValueError("SQ intro playback is no longer active")
                if request["action"] == "intro-stop":
                    return self.stop_intro()
                gain = request["gain"]
                if type(gain) not in (int, float) or not 0 <= gain <= 1:
                    raise ValueError("Invalid intro volume")
                self.intro_target = gain
                self.intro_seen = time.monotonic()
                return {}
        if request["action"] == "pause" and request.get("fade"):
            with self.lock:
                stream = self.stream
                fading = stream is not None and self.playing and self.owner == request.get("owner")
                if fading:
                    if self.pause_deadline is None:
                        self.pause_deadline = time.perf_counter() + float(stream.latency) + .2
                    deadline = self.pause_deadline
            if fading:
                # The producer must continue filling the device queue during the fade.
                time.sleep(max(0, deadline - time.perf_counter()))
                with self.lock:
                    if self.stream is not stream or self.pause_deadline != deadline:
                        return self.status()
                    return self.command({**request, "fade": False})
        with self.lock:
            action = request["action"]
            if action == "devices":
                return {"devices": devices()}
            owner = request.get("owner")
            if action == "release":
                if owner and owner == self.owner:
                    self.clear()
                    self.owner = None
                    return {"released": True}
                return {"released": False}
            if request.get("expected_entry") is not None and (
                not self.performed or self.entry_id != request["expected_entry"]
            ):
                raise ValueError("The active performance changed")
            if action == "load":
                if self.playing:
                    raise ValueError("Pause the active performance before loading another song")
                try:
                    self.load(request)
                finally:
                    if self.intro_owner == owner:
                        self.intro_seen = time.monotonic()
                self.mix_controls = request.get("mix_controls", {})
                self.owner = owner
                self.owner_seen = time.monotonic()
                return self.status()
            if self.owner != owner:
                raise ValueError("Native Audio belongs to another Band Leader page. Enable it again here.")
            self.owner_seen = time.monotonic()
            if self.song_id is None:
                raise ValueError("Load a song first")
            if action == "live-delay":
                if request.get("song_id") != self.song_id:
                    raise ValueError("The current song changed")
                self.transport_delay = request["delay_ms"]
                self.delay_target = round(self.rate * self.transport_delay / 1000)
                return self.status()
            if action == "live-levels":
                if request["song_id"] != self.song_id:
                    raise ValueError("Song changed")
                self.set_levels(request["levels"])
                self.mix_controls.update(request.get("mix_controls", {}))
                return self.status()
            if action == "live-mutes":
                if request["song_id"] != self.song_id or (self.stereo_mix and not self.tracks[0].get("stems")):
                    raise ValueError("The active channel layout has changed")
                self.set_live_mutes(request["muted"])
                self.count_on=request.get("count_on", True)
                self.mix_controls.update(request.get("mix_controls", {}))
                return self.status()
            if action == "replace":
                if not self.rendered_rate or request["song_id"] != self.song_id:
                    raise ValueError("The active headphone mix has changed")
                bpm, key = request["bpm"], request["key"]
                self.validate_settings(bpm, key)
                if self.playing and not self.eof:
                    self.replace_rendered(request)
                    return {**self.status(), "pending": {"bpm": bpm, "key": key}}
                resume, position = self.playing, self.audible_position()
                self.load({**request, "position": position})
                if resume and self.position < self.duration:
                    self.start_stream()
                return self.status()
            if action == "play" and not self.playing:
                if self.position >= self.duration:
                    self.reset_processor(self.start)
                self.transport_delay = request.get("delay_ms", self.transport_delay)
                self.delay_remaining = round(self.rate * self.transport_delay / 1000)
                self.delay_applied = self.delay_target = self.delay_remaining
                self.start_stream()
                self.performed = True
                if "entry_id" in request:
                    self.entry_id = request["entry_id"]
            elif action == "play":
                pass
            elif action in ("pause", "stop", "seek"):
                resume = self.playing and action == "seek"
                position = self.audible_position()
                self.playing = False
                self.pause_deadline = None
                if action == "stop" or self.mode == "sq":
                    self.close_stream()
                elif self.stream is not None and not self.stream.stopped:
                    self.call_audio(self.stream.abort)
                position = position if action == "pause" else request.get("position", self.start)
                self.reset_processor(max(self.start, min(self.duration, float(position))))
                if resume and self.position < self.duration:
                    self.start_stream()
            elif action == "settings":
                bpm, key = float(request["bpm"]), int(request["key"])
                self.validate_settings(bpm, key)
                if self.rendered_rate is not None:
                    raise ValueError("Re-render the headphone mix to change its key or tempo")
                self.rb.settings(self.original, bpm, key)
                self.bpm, self.key = bpm, key
            else:
                raise ValueError("Unknown native audio action")
            if "expected_entry" in request:
                self.external_revision += 1
            result = self.status()
            if action == "play" and self.playing:
                result["start_timing"] = getattr(self, "start_timing", None)
            return result

    def open_stream(self):
        if self.stream is None:
            self.stream = self.call_audio(
                sd.OutputStream, device=self.device_index, samplerate=self.rate,
                channels=self.channels, dtype="float32", blocksize=0, callback=self.callback,
            )

    def start_stream(self):
        self.error = None
        started = time.perf_counter()
        reused = self.stream is not None
        try:
            if self.mode == "sq" and self.intro_stream is not None:
                # Keep the loop audible while the song's first blocks are prepared.
                self.prime_stream()
                self.close_intro_stream()
            opening = time.perf_counter()
            self.open_stream()
            opened = time.perf_counter()
            self.prime_stream()
            primed = time.perf_counter()
            self.call_audio(self.stream.start)
            active = time.perf_counter()
            self.start_timing = dict(reused_stream=reused, open_ms=round((opened-opening)*1000),
                                     prime_ms=round(((opening-started)+(primed-opened))*1000),
                                     start_ms=round((active-primed)*1000))
            self.playing = True
        except Exception:
            self.close_stream()
            self.reset_processor(self.position)
            raise

    def prime_stream(self):
        while not self.eof and self.frames_written-self.frames_read < self.rate*.14:
            self.produce()

    def replace_rendered(self, request):
        self.count_on=request.get("count_on",True)
        track, = request["tracks"]
        rate = request["rendered_rate"]
        if not .5 <= rate <= 2 or track["offset"] != self.tracks[0]["offset"]:
            raise ValueError("The new headphone mix has a different timeline")
        replacement = (HeadphoneBank(track["stems"], lambda: self.live_muted,self.level) if track.get("stems")
                       else sf.SoundFile(track["path"]))
        try:
            if replacement.samplerate != self.rate or replacement.channels != 2:
                raise ValueError("The new headphone mix has a different sample format")
            frame = min(replacement.frames, max(0, round(
                (self.read_position-track["offset"])*self.rate/rate)))
            if frame == replacement.frames:
                raise ValueError("The new headphone mix ends before the current playhead")
            replacement.seek(frame)
            old = self.files[0]
            # Peek at the old mix's continuation, then blend it into
            # the first replacement block. Earlier queued audio stays intact.
            old_frame = old.tell()
            try:
                blend = old.read(min(BLOCK, round(self.rate*.009)), dtype="float32", always_2d=True)
            finally:
                old.seek(old_frame)
        except Exception:
            replacement.close()
            raise
        self.files[0] = replacement
        old.close()
        self.tracks = [track]
        self.bpm, self.key = request["bpm"], request["key"]
        self.rendered_rate = rate
        self.duration = replacement.frames/self.rate*rate+track["offset"]
        self.blend = blend

    def audible_sample(self):
        anchors = self.output_anchors.copy()
        if not self.playing or not anchors:
            return self.position, self.bpm, self.key
        now = time.perf_counter()
        when, position, step, count, bpm, key = next(
            (anchor for anchor in reversed(anchors) if anchor[0] <= now), anchors[0])
        frames = max(0, min(count, (now - when) * self.rate))
        return min(self.duration, position + frames * step), bpm, key

    def audible_position(self):
        return self.audible_sample()[0]

    def status(self):
        position, bpm, key = self.audible_sample()
        return dict(ready=self.song_id is not None, song_id=self.song_id, playing=self.playing,
                    position=position, start=self.start, duration=self.duration,
                    external_revision=self.external_revision, entry_id=self.entry_id, performed=self.performed, transport_delay=self.transport_delay,
                    bpm=bpm, key=key, error=self.error, output=self.mode,
                    buffer_gaps=self.buffer_gaps, device_underflows=self.device_underflows,
                    clipped_blocks=self.clipped_blocks,
                    delay_ms=1000*getattr(self,"delay_applied",0)/max(1,getattr(self,"rate",0) or 1), count_routed=bool(getattr(self,"count_outputs",[])), intro_usb=self.intro_output if self.intro_owner else None, intro_device=(self.intro_device or {}).get("name") if self.intro_owner else None, output_device=self.device, output_channels=self.channels, sample_rate=self.rate,
                    rendered=self.rendered_rate is not None, clock="output-sample")

    def add_count(self, block, position, step):
        if not self.count_beats or position>self.count_beats[-1]+.2:
            return
        for index,beat in enumerate(self.count_beats):
            start=round((beat-position)/step)
            first=max(0,start)
            end=min(len(block),start+round(self.rate*.075))
            if first>=end:continue
            age=(np.arange(first,end)-start)/self.rate
            pulse=(.25 if index%4==0 else .18)*np.sin(2*np.pi*(1320 if index%4==0 else 880)*age)*np.minimum(1,age/.003)*np.exp(-age*65)
            for channel in self.count_outputs:
                block[first:end,channel-1]=np.clip(block[first:end,channel-1]+pulse,-1,1)

    def callback(self, outdata, frames, time_info, status):
        if status and status.output_underflow:
            self.device_underflows += 1
        outdata.fill(0)
        used = min(frames,self.delay_remaining)
        self.delay_remaining -= used
        now = time.perf_counter()
        lead = (time_info.outputBufferDacTime - time_info.currentTime) if time_info is not None else 0
        while used < frames:
            if self.pending is None:
                try:
                    self.pending = self.queue.get_nowait()
                except queue.Empty:
                    if not self.eof and not self.drained.is_set():
                        self.buffer_gaps += 1
                    break
            block, step, bpm, key = self.pending
            if block is None:
                self.pending = None
                self.drained.set()
                break
            count = min(frames - used, len(block))
            # Slew all outputs together. At steady delay the original samples pass through.
            delta = self.delay_target - self.delay_applied
            adjustment = min(abs(delta), count // 16)
            taken = count
            if delta > 0:
                taken -= adjustment
            elif delta < 0:
                taken += min(adjustment, len(block) - count)
                if taken == count and count == len(block) and adjustment:
                    count -= adjustment
            if taken == count:
                outdata[used:used + count] = block[:count]
            else:
                phase = np.arange(count) * (taken / count)
                left = phase.astype(np.intp)
                right = np.minimum(left + 1, taken - 1)
                weight = (phase - left)[:, None]
                outdata[used:used + count] = block[left] + (block[right] - block[left]) * weight
                self.delay_applied += count - taken
            output_step = step * taken / count
            if self.count_on and self.count_outputs:
                self.add_count(outdata[used:used+count],self.position,output_step)
            if self.mode=="sq":
                for index in range(self.channels):
                    outdata[used:used+count,index]*=self.level(index)
                for channel in self.live_muted:
                    outdata[used:used + count, channel-1]=0
            when = now + max(0, lead) + used / self.rate
            self.output_anchors.append((when, self.position, output_step, count, bpm, key))
            self.frames_read += taken
            used += count
            self.position = min(self.duration, self.position + taken * step)
            self.pending = (block[taken:], step, bpm, key) if taken < len(block) else None

        deadline = self.pause_deadline
        if deadline is not None:
            # Scale the final device buffer, including count-in and all routed channels.
            first = deadline - now - max(0, lead)
            gains = np.clip(first - np.arange(frames) / self.rate, 0, 1)
            outdata *= gains[:, None]
        if self.mode == "sq":
            self.mix_intro(outdata)

    def produce(self):
        rate = self.rendered_rate or 1
        remaining = max(0, round((self.duration - self.read_position) * self.rate / rate))
        count = min(BLOCK, remaining)
        blocks = []
        for file, track in zip(self.files, self.tracks):
            silence = min(count, max(0, round((track["offset"] - self.read_position) * self.rate / rate)))
            if self.stereo_mix:
                stereo = np.zeros((count, 2), dtype=np.float32)
                if count > silence:
                    samples = file.read(count - silence, dtype="float32", always_2d=True)
                    stereo[silence:silence + len(samples)] = samples
                blocks.extend(stereo.T)
                continue
            column = np.zeros(count, dtype=np.float32)
            if count > silence:
                samples = file.read(count - silence, dtype="float32", always_2d=True)
                side = track.get("side")
                if side == "L":
                    mono = samples[:, 0]
                elif side == "R":
                    mono = samples[:, min(1, file.channels - 1)]
                else:
                    mono = samples.mean(axis=1)
                column[silence:silence + len(mono)] = mono * track["volume"]
            blocks.append(column)
        final = count == remaining
        processed = np.column_stack(blocks)
        if self.rb:
            processed = self.rb.process(processed, final=final)
        if self.blend is not None:
            blend_length = min(len(processed),len(self.blend))
            if blend_length:
                alpha = np.linspace(0,1,blend_length,dtype=np.float32)[:,None]
                processed[:blend_length] = self.blend[:blend_length]*(1-alpha)+processed[:blend_length]*alpha
            self.blend = None
        self.read_position += count * rate / self.rate
        if len(processed):
            if self.mode == "sq":
                output = np.zeros((len(processed), self.channels), dtype=np.float32)
                for index, track in enumerate(self.tracks):
                    for channel in track["outputs"]:
                        output[:, channel - 1] += processed[:, index]
            elif self.stereo_mix:
                output = processed
            else:
                for index in self.live_muted:
                    processed[:,index]=0
                for index in range(processed.shape[1]):
                    processed[:,index]*=self.level(index)
                output = np.repeat(processed.mean(axis=1, keepdims=True), 2, axis=1)
            if np.max(np.abs(output))>1.0:
                self.clipped_blocks += 1
            self.frames_written += len(output)
            self.queue.put_nowait((np.clip(output, -1, 1), (self.rendered_rate or (self.bpm / self.original)) / self.rate, self.bpm, self.key))
        if final:
            self.eof = True
            self.queue.put_nowait((None, 0, self.bpm, self.key))

    def loop(self):
        while True:
            try:
                with self.lock:
                    if self.intro_owner and time.monotonic()-self.intro_seen > 4:
                        self.stop_intro()
                    if self.owner and self.owner != SERVER_OWNER and time.monotonic()-self.owner_seen > OWNER_TIMEOUT:
                        self.clear()
                        self.owner = None
                    if self.intro_owner is not None:
                        try:
                            self.ensure_intro_stream()
                        except Exception:
                            self.stop_intro()
                    if self.playing:
                        if self.drained.is_set():
                            self.playing = False
                            self.position = self.duration
                            self.call_audio(self.stream.stop)
                            self.close_stream()
                        elif not self.eof and self.frames_written-self.frames_read < self.rate*.16:
                            self.produce()
                            continue
            except Exception as error:
                with self.lock:
                    self.error = str(error)
                    self.playing = False
                    self.close_stream()
                    self.reset_processor(self.position)
            time.sleep(0.005)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, data):
        raw = json.dumps(data).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def authorized(self):
        import hmac
        supplied = self.headers.get("Authorization", "").encode()
        return hmac.compare_digest(supplied, ("Bearer " + token).encode())

    def do_GET(self):
        if not self.authorized():
            return self.reply(403, {"error": "Local audio authorization required"})
        address = urlsplit(self.path)
        if address.path != "/status":
            return self.reply(404, {"error": "Not found"})
        with player.lock:
            owner = parse_qs(address.query).get("owner", [None])[0]
            if owner and owner == player.owner:
                player.owner_seen = time.monotonic()
            result = player.status()
            if "attach" in parse_qs(address.query):
                result["mix_controls"] = player.mix_controls
            self.reply(200, {**result, "owned": bool(owner and owner == player.owner)})

    def do_POST(self):
        if not self.authorized():
            return self.reply(403, {"error": "Local audio authorization required"})
        if self.path != "/command":
            return self.reply(404, {"error": "Not found"})
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 2 <= size <= 65536:
                raise ValueError("Invalid audio request length")
            self.reply(200, player.command(json.loads(self.rfile.read(size))))
        except Exception as error:
            self.reply(400, {"error": str(error)})


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--dll", required=True)
    parser.add_argument("--port", type=int, default=18765)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--ready-file", type=Path)
    parser.add_argument("--parent-pipe", action="store_true")
    args = parser.parse_args()
    token = os.environ.pop("BANDAOKE_AUDIO_SESSION")
    player = Player(str(Path(args.dll).resolve()), json.loads(args.config.read_text(encoding="utf-8-sig")))
    with ThreadingHTTPServer(("127.0.0.1", args.port), Handler) as http:
        if args.ready_file:
            temporary = args.ready_file.with_suffix(".tmp")
            temporary.write_text(str(http.server_port), encoding="ascii")
            temporary.replace(args.ready_file)
        if args.parent_pipe:
            def watch_parent():
                sys.stdin.buffer.read(1)
                # The host owns the only write handle. A forced host exit
                # closes it too, so Windows releases the audio device.
                os._exit(0)
            threading.Thread(target=watch_parent, daemon=True).start()
        if player.audio_calls is None:
            http.serve_forever()
        else:
            threading.Thread(target=http.serve_forever, daemon=True).start()
            player.run_audio_calls()
# Bandaoke transport V13
# Bandaoke transport V14
# Bandaoke transport V16
# Bandaoke transport V17

# Bandaoke workspace update V35

# Bandaoke workspace update V36

# Bandaoke workspace update V37

# Bandaoke workspace update V38

# Bandaoke workspace update V39
