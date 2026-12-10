"""List output devices or play a brief quiet test tone on one configured SQ channel."""
import argparse
import json
from pathlib import Path

from native_audio_bridge import config_path
from native_audio_service import devices, select_device
import numpy as np
import sounddevice as sd


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--channel", type=int, choices=range(1, 33))
    parser.add_argument("--config", type=Path, help="Override the active show configuration")
    options = parser.parse_args()
    if options.channel is None:
        print(json.dumps(devices(), indent=2))
        return
    configuration = json.loads((options.config or config_path()).read_text(encoding="utf-8-sig"))
    device = select_device(configuration, options.channel)
    rate = device["rate"]
    sd.check_output_settings(device=device["index"], channels=options.channel, samplerate=rate, dtype="float32")
    output = np.zeros((rate // 2, options.channel), dtype=np.float32)
    time = np.arange(len(output)) / rate
    envelope = np.minimum(1, np.minimum(time, time[::-1]) * 100)
    output[:, options.channel - 1] = 0.025 * envelope * np.sin(2 * np.pi * 440 * time)
    print(f"Playing SQ USB {options.channel} on {device['name']} / {device['host_api']} at {rate} Hz.")
    sd.play(output, samplerate=rate, device=device["index"], blocking=True)


if __name__ == "__main__":
    main()
