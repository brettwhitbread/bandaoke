"""Isolated Bandaoke show controller prototype; no hardware or production side effects."""
from dataclasses import dataclass, field
from enum import Enum

class Phase(str, Enum):
    QUEUE='queue'; INTRO='intro'; PLAYING='playing'; PAUSED='paused'

@dataclass
class ShowController:
    phase: Phase = Phase.QUEUE
    song_id: str | None = None
    position_ms: int = 0
    loaded: bool = False
    error: str | None = None
    events: list = field(default_factory=list)

    def activate(self, song_id: str):
        if self.phase in (Phase.PLAYING, Phase.PAUSED): raise ValueError('Stop current song before activation')
        self.song_id=song_id; self.phase=Phase.INTRO; self.position_ms=0; self.loaded=False; self.error=None
        self.events.append(('intro_loop',song_id))

    def preload_result(self, success: bool, error: str | None=None):
        if self.phase != Phase.INTRO: raise ValueError('Not preparing a song')
        self.loaded=success; self.error=None if success else (error or 'Media preload failed')

    def start_pause(self, force=False):
        if self.phase==Phase.INTRO:
            if not self.loaded and not force: raise ValueError(self.error or 'Media not ready')
            self.phase=Phase.PLAYING; self.events.append(('start',{'force':force}))
        elif self.phase==Phase.PLAYING:
            self.phase=Phase.PAUSED; self.events.append(('pause',self.position_ms))
        elif self.phase==Phase.PAUSED:
            self.phase=Phase.PLAYING; self.events.append(('resume',self.position_ms))
        else: raise ValueError('Activate singer first')

    def stop_return_zero(self):
        if self.phase != Phase.PAUSED or self.position_ms==0: raise ValueError('Stop allowed only when paused away from zero')
        self.position_ms=0; self.phase=Phase.INTRO; self.events.append(('reset',0))

    def advance(self, ms: int):
        if self.phase!=Phase.PLAYING: raise ValueError('Not playing')
        self.position_ms=max(0,self.position_ms+ms)

    def finish(self):
        if self.phase!=Phase.PLAYING: raise ValueError('Not playing')
        self.phase=Phase.QUEUE; self.song_id=None; self.position_ms=0; self.loaded=False
        self.events.append(('queue_hype_music',None))
