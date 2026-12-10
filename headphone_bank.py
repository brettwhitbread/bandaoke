"""Sample-aligned stereo stem reader for the native headphone transport."""
from contextlib import ExitStack
import numpy as np
import soundfile as sf

class HeadphoneBank:
    channels = 2

    def __init__(self, paths, mask, level):
        self.level=level
        self.stack = ExitStack()
        try:
            self.files = [self.stack.enter_context(sf.SoundFile(p)) for p in paths]
            self.samplerate = self.files[0].samplerate
            self.frames = self.files[0].frames
            if any(f.samplerate != self.samplerate or f.frames != self.frames or f.channels != 2 for f in self.files):
                raise ValueError("Inconsistent rendered stem lengths or formats")
            self.mask = mask
        except BaseException:
            self.close()
            raise

    def close(self):
        self.stack.close()

    def tell(self):
        return self.files[0].tell()

    def seek(self, frame):
        for f in self.files:
            f.seek(frame)

    def read(self, frames, **options):
        count = min(frames, self.frames - self.tell())
        block = np.zeros((count, 2), dtype=np.float32)
        muted = self.mask()
        for i, f in enumerate(self.files):
            if i in muted:
                f.seek(count, 1)
            else:
                block += f.read(count, **options)*self.level(i)
        return block

# Bandaoke workspace update V35
