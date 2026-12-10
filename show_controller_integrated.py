"""Bandaoke integrated show-state controller (hardware-independent).

This is the coordination layer, NOT a real-time audio processor. The audio
engine must apply pitch changes at the requested media-frame boundary and
acknowledge them before Flow clients see a new sounding key.
"""
from dataclasses import dataclass, field
from enum import Enum
from typing import Optional
import re

class Phase(str, Enum):
    QUEUE='queue'; INTRO='intro'; PLAYING='playing'; PAUSED='paused'

NOTES_SHARP=('C','C#','D','D#','E','F','F#','G','G#','A','A#','B')
NOTES_FLAT=('C','Db','D','Eb','E','F','Gb','G','Ab','A','Bb','B')
PITCHES={n:i for i,n in enumerate(NOTES_SHARP)}
PITCHES.update({n:i for i,n in enumerate(NOTES_FLAT)})
CHORD_RE=re.compile(r'^([A-G](?:#|b)?)(.*)$')

def transpose_note(note: str, semitones: int, prefer_flats=False) -> str:
    match=re.fullmatch(r'([A-G](?:#|b)?)(-?\d+)?',note)
    if not match: raise ValueError('Invalid note: '+str(note))
    name,octave=match.groups()
    value=PITCHES[name]+semitones
    out=(NOTES_FLAT if prefer_flats else NOTES_SHARP)[value%12]
    if octave is not None:out+=str(int(octave)+value//12)
    return out

def transpose_chord(chord: str, semitones: int, prefer_flats=False) -> str:
    """Transpose root and slash bass, preserving chord quality/suffix."""
    match=CHORD_RE.fullmatch(chord)
    if not match:raise ValueError('Invalid chord: '+str(chord))
    root,suffix=match.groups()
    if '/' in suffix:
        quality,bass=suffix.rsplit('/',1)
        if bass not in PITCHES:raise ValueError('Invalid slash bass')
        suffix=quality+'/'+transpose_note(bass,semitones,prefer_flats)
    return transpose_note(root,semitones,prefer_flats)+suffix

@dataclass(frozen=True)
class MusicalEvent:
    bar: int
    fraction: float
    kind: str  # note or chord
    value: str
    instrument: str

@dataclass(frozen=True)
class MeterChange:
    bar: int
    numerator: int
    denominator: int

@dataclass(frozen=True)
class KeyChange:
    bar: int
    semitones: int  # cumulative modulation offset relative to song's starting key

@dataclass
class SongScore:
    """Imported concert-pitch score, aligned to the actual backing stems.

    bar_starts_ms must be calibrated to stems, not Ultimate Guitar timestamps.
    source_to_stems_semitones is the verified source-to-stem difference.
    """
    base_key: str
    bar_starts_ms: list[int]
    events: list[MusicalEvent] = field(default_factory=list)
    meters: list[MeterChange] = field(default_factory=lambda:[MeterChange(1,4,4)])
    key_changes: list[KeyChange] = field(default_factory=list)
    source_to_stems_semitones: int = 0
    default_capo: int = 0

    def validate(self):
        if self.base_key not in PITCHES:raise ValueError('Unknown base key')
        if not self.bar_starts_ms or self.bar_starts_ms[0]<0 or any(b<=a for a,b in zip(self.bar_starts_ms,self.bar_starts_ms[1:])):raise ValueError('Bar timestamps must increase')
        if not 0<=self.default_capo<=12:raise ValueError('Invalid default capo')
        for m in self.meters:
            if m.bar<1 or m.numerator<1 or m.denominator<1:raise ValueError('Invalid meter')
        for e in self.events:
            if e.bar<1 or e.bar>len(self.bar_starts_ms) or not 0<=e.fraction<1 or e.kind not in ('note','chord'):raise ValueError('Invalid musical event')
        for k in self.key_changes:
            if k.bar<1 or k.bar>len(self.bar_starts_ms):raise ValueError('Invalid key-change bar')

    def event_time_ms(self,event):
        idx=event.bar-1
        if idx+1>=len(self.bar_starts_ms):return self.bar_starts_ms[idx]
        start,end=self.bar_starts_ms[idx:idx+2]
        return round(start+(end-start)*event.fraction)

    def modulation(self,bar):
        result=0
        for change in sorted(self.key_changes,key=lambda c:c.bar):
            if change.bar<=bar:result=change.semitones
        return result

@dataclass
class MusicianSettings:
    no_capo: bool = True
    capo: Optional[int] = None  # None -> song default

@dataclass
class PendingKeyChange:
    request_id: int
    semitones: int
    effective_position_ms: int

@dataclass
class ShowController:
    phase: Phase = Phase.QUEUE
    song_id: Optional[str] = None
    position_ms: int = 0
    loaded: bool = False
    error: Optional[str] = None
    events: list = field(default_factory=list)
    score: Optional[SongScore] = None
    global_transpose: int = 0
    pending_key: Optional[PendingKeyChange] = None
    musicians: dict = field(default_factory=dict)
    revision: int = 0
    _request_counter: int = 0

    def activate(self,song_id: str,score: Optional[SongScore]=None):
        if self.phase in (Phase.PLAYING,Phase.PAUSED):raise ValueError('Stop current song before activation')
        if score is not None:score.validate()
        self.song_id=song_id;self.phase=Phase.INTRO;self.position_ms=0
        self.loaded=False;self.error=None;self.score=score;self.global_transpose=0
        self.pending_key=None;self.musicians={};self.revision+=1
        self.events.append(('intro_loop',song_id))

    def preload_result(self,success: bool,error: Optional[str]=None):
        if self.phase!=Phase.INTRO:raise ValueError('Not preparing a song')
        self.loaded=success;self.error=None if success else (error or 'Media preload failed')

    def start_pause(self,force=False):
        if self.phase==Phase.INTRO:
            if not self.loaded and not force:raise ValueError(self.error or 'Media not ready')
            self.phase=Phase.PLAYING;self.events.append(('start',{'force':force}))
        elif self.phase==Phase.PLAYING:
            self.phase=Phase.PAUSED;self.events.append(('pause',self.position_ms))
        elif self.phase==Phase.PAUSED:
            self.phase=Phase.PLAYING;self.events.append(('resume',self.position_ms))
        else:raise ValueError('Activate singer first')
        self.revision+=1

    def stop_return_zero(self):
        if self.phase!=Phase.PAUSED or self.position_ms==0:raise ValueError('Stop allowed only when paused away from zero')
        self.position_ms=0;self.phase=Phase.INTRO;self.pending_key=None
        self.events.append(('reset',0));self.revision+=1

    def advance(self,ms: int):
        """Simulation/test only; production position must come from audio clock."""
        if self.phase!=Phase.PLAYING:raise ValueError('Not playing')
        if ms<0:raise ValueError('Cannot advance backwards')
        self.position_ms+=ms

    def sync_audio_position(self,position_ms: int):
        """Set from authoritative audio playback clock, never a browser timer."""
        if self.phase not in (Phase.PLAYING,Phase.PAUSED):raise ValueError('Not active')
        if position_ms<0:raise ValueError('Invalid audio position')
        self.position_ms=position_ms

    def request_key_change(self,target_key: str,effective_position_ms: Optional[int]=None):
        """Queue an audio pitch-shift command; DO NOT update Flow yet.

        Caller must forward returned command to stem engine, then call
        confirm_key_change only after engine applies it at that media position.
        """
        if self.phase not in (Phase.PLAYING,Phase.PAUSED):raise ValueError('Song not active')
        if self.score is None:raise ValueError('Song score not loaded')
        if target_key not in PITCHES:raise ValueError('Unknown target key')
        if self.pending_key:raise ValueError('Key change already awaiting audio confirmation')
        base=(PITCHES[self.score.base_key]+self.score.source_to_stems_semitones)%12
        shift=(PITCHES[target_key]-base)%12
        if shift>6:shift-=12
        position=self.position_ms if effective_position_ms is None else int(effective_position_ms)
        if position<self.position_ms:raise ValueError('Effective position cannot be in the past')
        self._request_counter+=1
        self.pending_key=PendingKeyChange(self._request_counter,shift,position)
        cmd={'request_id':self._request_counter,'target_key':target_key,'transpose_semitones':shift,'effective_position_ms':position}
        self.events.append(('audio_key_change_requested',cmd))
        return cmd

    def confirm_key_change(self,request_id: int,applied_position_ms: int):
        """Called only after ALL stems have switched together.

        In production, effective key transitions must be timestamped by the
        audio engine; clients use that timestamp on the shared playback clock.
        """
        pending=self.pending_key
        if not pending or pending.request_id!=request_id:raise ValueError('Unknown/stale key-change acknowledgement')
        if applied_position_ms<pending.effective_position_ms:raise ValueError('Audio applied key change too early')
        self.global_transpose=pending.semitones
        self.pending_key=None;self.revision+=1
        self.events.append(('key_change_committed',{'revision':self.revision,'transpose_semitones':self.global_transpose,'effective_position_ms':applied_position_ms}))

    def reject_key_change(self,request_id: int,reason: str):
        if not self.pending_key or self.pending_key.request_id!=request_id:raise ValueError('Unknown key-change request')
        self.pending_key=None;self.error='Key change failed: '+reason
        self.events.append(('key_change_failed',self.error))

    def set_musician_capo(self,musician_id: str,no_capo: bool,capo: Optional[int]=None):
        if not musician_id:raise ValueError('Musician ID required')
        if capo is not None and not 0<=capo<=12:raise ValueError('Capo must be 0–12')
        self.musicians[musician_id]=MusicianSettings(no_capo,capo)
        self.revision+=1

    def displayed_event(self,event: MusicalEvent,musician_id: Optional[str]=None):
        if self.score is None:raise ValueError('Song score not loaded')
        offset=self.score.source_to_stems_semitones+self.global_transpose+self.score.modulation(event.bar)
        if event.kind=='note':return transpose_note(event.value,offset)
        if event.kind=='chord':
            settings=self.musicians.get(musician_id,MusicianSettings())
            if not settings.no_capo:offset-=self.score.default_capo if settings.capo is None else settings.capo
            return transpose_chord(event.value,offset)
        raise ValueError('Unknown event type')

    def flow_snapshot(self,musician_id: Optional[str]=None):
        if self.score is None:return {'phase':self.phase.value,'song_id':self.song_id,'position_ms':self.position_ms,'revision':self.revision,'cues':[]}
        cues=[{'at_ms':self.score.event_time_ms(e),'instrument':e.instrument,'kind':e.kind,'value':self.displayed_event(e,musician_id)} for e in self.score.events]
        return {'phase':self.phase.value,'song_id':self.song_id,'position_ms':self.position_ms,'revision':self.revision,'transpose_semitones':self.global_transpose,'pending_audio_key_change':self.pending_key is not None,'cues':cues}

    def finish(self):
        if self.phase!=Phase.PLAYING:raise ValueError('Not playing')
        self.phase=Phase.QUEUE;self.song_id=None;self.position_ms=0;self.loaded=False
        self.score=None;self.pending_key=None;self.global_transpose=0;self.musicians={}
        self.revision+=1;self.events.append(('queue_hype_music',None))
