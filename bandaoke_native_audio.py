"""Bandaoke experimental native Rubber Band headphone engine.

Run separately from server.py. Does not modify song files or database.
Requires: pip install numpy soundfile sounddevice
Requires Rubber Band C library (rubberband.dll on Windows, librubberband.so on Linux).
This is a bench prototype, NOT yet show-ready or integrated with the web transport.
"""
import argparse
import os
import ctypes as C
import ctypes.util
import json
import queue
import threading
import time
from pathlib import Path

import numpy as np


def rubberband_library(path=None):
    candidates = [path] if path else []
    candidates += [ctypes.util.find_library('rubberband'), 'rubberband.dll', 'librubberband.so.2']
    # On Windows, keep the native DLL directory registered for the lifetime of the process.
    global _dll_directory_handle
    if path and os.name == 'nt' and hasattr(os, 'add_dll_directory'):
        _dll_directory_handle = os.add_dll_directory(str(Path(path).resolve().parent))
    for candidate in candidates:
        if not candidate:
            continue
        try:
            return C.CDLL(candidate)
        except OSError:
            pass
    raise RuntimeError('Rubber Band C library not found. Supply --rubberband PATH to its DLL.')


class RubberBand:
    def __init__(self, rate, channels, library=None, *, fine_pitch=False):
        self.lib = rubberband_library(library)
        p = C.c_void_p
        self.lib.rubberband_new.argtypes = [C.c_uint, C.c_uint, C.c_uint, C.c_double, C.c_double]
        self.lib.rubberband_new.restype = p
        self.lib.rubberband_delete.argtypes = [p]
        self.lib.rubberband_set_time_ratio.argtypes = [p, C.c_double]
        self.lib.rubberband_set_pitch_scale.argtypes = [p, C.c_double]
        self.lib.rubberband_get_samples_required.argtypes = [p]
        self.lib.rubberband_get_samples_required.restype = C.c_uint
        self.lib.rubberband_available.argtypes = [p]
        self.lib.rubberband_available.restype = C.c_int
        pointers = C.POINTER(C.POINTER(C.c_float))
        self.lib.rubberband_process.argtypes = [p, pointers, C.c_uint, C.c_int]
        self.lib.rubberband_retrieve.argtypes = [p, pointers, C.c_uint]
        self.lib.rubberband_retrieve.restype = C.c_uint
        process_real_time = 0x00000001
        pitch_high_consistency = 0x04000000
        engine_finer = 0x20000000
        options = process_real_time
        if fine_pitch:
            options |= pitch_high_consistency | engine_finer
        self.handle = self.lib.rubberband_new(rate, channels, options, 1.0, 1.0)
        if not self.handle:
            raise RuntimeError('Rubber Band could not initialize')
        self.channels = channels

    def settings(self, original_bpm, bpm, semitones):
        self.lib.rubberband_set_time_ratio(self.handle, float(original_bpm) / bpm)
        self.lib.rubberband_set_pitch_scale(self.handle, 2 ** (semitones / 12))

    def process(self, frames, final=False):
        frames = np.ascontiguousarray(frames, dtype=np.float32)
        n = len(frames)
        planar = np.ascontiguousarray(frames.T)
        ptrs = (C.POINTER(C.c_float) * self.channels)(
            *[planar[i].ctypes.data_as(C.POINTER(C.c_float)) for i in range(self.channels)]
        )
        self.lib.rubberband_process(self.handle, ptrs, n, int(final))
        parts = []
        while True:
            available = self.lib.rubberband_available(self.handle)
            if available <= 0:
                break
            output = np.empty((self.channels, available), dtype=np.float32)
            outs = (C.POINTER(C.c_float) * self.channels)(
                *[output[i].ctypes.data_as(C.POINTER(C.c_float)) for i in range(self.channels)]
            )
            got = self.lib.rubberband_retrieve(self.handle, outs, available)
            if got:
                parts.append(output[:, :got].T.copy())
        return np.concatenate(parts) if parts else np.empty((0, self.channels), dtype=np.float32)

    def close(self):
        if self.handle:
            self.lib.rubberband_delete(self.handle)
            self.handle = None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--song-dir', help='data/songs/<song-id> folder')
    parser.add_argument('--audio-files', nargs='+', help='1 to 8 audio files for standalone headphone preview')
    parser.add_argument('--original-bpm', type=float, help='Original tempo when using --audio-files')
    parser.add_argument('--rubberband', help='Path to Rubber Band DLL')
    parser.add_argument('--bpm', type=float, help='Target BPM, defaults to original')
    parser.add_argument('--key', type=int, default=0, help='Transpose semitones -6 to +6')
    parser.add_argument('--seconds', type=float, default=20, help='Preview duration')
    args = parser.parse_args()
    if not -6 <= args.key <= 6:
        parser.error('--key must be between -6 and +6')
    import os
    if hasattr(os, 'add_dll_directory') and args.rubberband:
        os.add_dll_directory(str(Path(args.rubberband).resolve().parent))
    import soundfile as sf
    import sounddevice as sd
    if args.audio_files:
        paths = [Path(p) for p in args.audio_files]
        original = float(args.original_bpm or 121)
    elif args.song_dir:
        folder = Path(args.song_dir)
        if folder.parent.name == 'songs' and (folder.parent.parent / 'songs.sqlite').is_file():
            from song_storage import SongStorage
            song = SongStorage(folder.parent.parent).get(folder.name)
        else:
            song = json.loads((folder / 'song.json').read_text(encoding='utf-8'))
        project = song.get('project') or song.get('preparation') or {}
        if isinstance(project, str):
            project = json.loads(project)
        original = float((project.get('tempo') or {}).get('bpm') or project.get('bpm') or 121)
        audio_entries = [f for f in song.get('files', []) if f['path'].startswith('audio/')]
        paths = [folder / f['path'] for f in audio_entries]
    else:
        parser.error('Supply --audio-files or --song-dir')
    bpm = args.bpm or original
    if not original > 0 or not max(1, original - 10) <= bpm <= original + 10:
        parser.error('BPM outside +/-10 of original')
    if not 1 <= len(paths) <= 8:
        parser.error('Choose between 1 and 8 audio files')
    handles = []
    try:
        for item in paths:
            file = sf.SoundFile(item)
            handles.append(file)
        rates = {f.samplerate for f in handles}
        if len(rates) != 1:
            raise RuntimeError('Stem sample rates differ; convert stems to one sample rate first')
        rate = rates.pop()
        # Each stem is reduced to mono for this bench test; later SQ output will retain its channel map.
        rb = RubberBand(rate, len(handles), args.rubberband)
        rb.settings(original, bpm, args.key)
        print(f'Rubber Band native: {len(handles)} stems, {rate} Hz, {original:g} -> {bpm:g} BPM, key {args.key:+d}')
        print('Headphone bench test only. Not connected to Bandaoke server or Musician Flow.')
        remaining = int(args.seconds * rate)
        with sd.OutputStream(samplerate=rate, channels=2, dtype='float32', blocksize=1024) as stream:
            while remaining > 0:
                take = min(1024, remaining)
                chunks = []
                for f in handles:
                    block = f.read(take, dtype='float32', always_2d=True)
                    if len(block) < take:
                        block = np.pad(block, ((0, take-len(block)), (0, 0)))
                    chunks.append(block.mean(axis=1))
                processed = rb.process(np.column_stack(chunks))
                if len(processed):
                    stereo = np.repeat((processed.sum(axis=1, keepdims=True) / len(handles)), 2, axis=1)
                    stream.write(np.clip(stereo, -1, 1).astype('float32'))
                remaining -= take
            for i in range(10):
                processed = rb.process(np.zeros((1024, len(handles)), dtype='float32'), final=i==9)
                if len(processed):
                    stereo = np.repeat((processed.sum(axis=1, keepdims=True) / len(handles)), 2, axis=1)
                    stream.write(np.clip(stereo, -1, 1).astype('float32'))
        rb.close()
    finally:
        for f in handles:
            f.close()


if __name__ == '__main__':
    main()
