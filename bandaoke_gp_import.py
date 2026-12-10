"""Read-only Guitar Pro 7/8 GPIF (.gp ZIP) importer. No filesystem writes."""
import io, zipfile, xml.etree.ElementTree as ET
from fractions import Fraction

VALUES={'Whole':4,'Half':2,'Quarter':1,'Eighth':.5,'16th':.25,'32nd':.125,'64th':.0625,'128th':.03125}
NAMES=['C','C#','D','D#','E','F','F#','G','G#','A','A#','B']

def _ids(s):
 return [x for x in (s or '').split() if x!='-1']

def _text(e,path,default=''):
 return (e.findtext(path) or default).strip()

def _prop(e,name,path):
 p=e.find("./Properties/Property[@name='%s']"%name)
 return _text(p,path) if p is not None else ''

def _duration(r):
 if r is None:raise ValueError('Missing rhythm')
 v=_text(r,'NoteValue');base=VALUES.get(v)
 if base is None:raise ValueError('Unsupported note value: '+v)
 dot=r.find('AugmentationDot');n=int(dot.get('count','0')) if dot is not None else 0
 d=Fraction(str(base))*sum((Fraction(1,2**i) for i in range(n+1)),Fraction(0))
 tuplet=r.find('PrimaryTuplet')
 if tuplet is not None:
  a=int(tuplet.get('num','0') or _text(tuplet,'Num','0'));b=int(tuplet.get('den','0') or _text(tuplet,'Den','0'))
  if a and b:d*=Fraction(b,a)
 return d

def _playback_order(masters):
 """Expand GPIF repeat starts/ends and alternate endings into performed bars."""
 bars=list(masters);order=[];i=0;start=0;passes={};repeat_starts=[];steps=0;trailing_pass=None;ending_start=None
 while i<len(bars):
  steps+=1
  if steps>len(bars)*32:raise ValueError('Repeat structure exceeds safe expansion limit')
  bar=bars[i];rep=bar.find('Repeat');alt=_text(bar,'AlternateEndings')
  if rep is not None and rep.get('start')=='true' and i not in repeat_starts:
   repeat_starts.append(i)
  current_start=repeat_starts[-1] if repeat_starts else None
  pass_no=passes.get(current_start,1) if current_start is not None else (trailing_pass or 1)
  # A closing repeat after an alternate-ending marker belongs to
  # that ending even if its own AlternateEndings field is omitted.
  if alt and trailing_pass is None:ending_start=alt
  endings=alt or ending_start
  allowed=not endings or (str(pass_no) in endings.replace(',', ' ').split())
  if allowed:order.append(i)
  if not alt and trailing_pass is not None:trailing_pass=None
  if rep is not None and rep.get('end')=='true':
   begin=current_start if current_start is not None else 0
   count=int(rep.get('count') or 2)
   if count<1 or count>16:raise ValueError('Unsupported repeat count')
   played=passes.get(begin,1)
   ending_start=None
   if played<count:
    passes[begin]=played+1;i=begin;continue
   trailing_pass=played
   passes.pop(begin,None)
   if repeat_starts and repeat_starts[-1]==begin:repeat_starts.pop()
  i+=1
 return order

def parse_gp(raw):
 if len(raw)>30*1024*1024:raise ValueError('GP file exceeds 30 MB')
 try:
  with zipfile.ZipFile(io.BytesIO(raw)) as z:
   item=z.getinfo('Content/score.gpif')
   if item.file_size>20*1024*1024:raise ValueError('GP score too large')
   root=ET.fromstring(z.read(item))
 except (zipfile.BadZipFile,KeyError) as exc:raise ValueError('This importer supports Guitar Pro 7/8 .gp (GPIF) files. Legacy .gp5 requires a separate converter.') from exc
 if root.tag!='GPIF':raise ValueError('Invalid GPIF score')
 tables={tag:{x.get('id'):x for x in root.find(tag)} for tag in ('Bars','Voices','Beats','Notes','Rhythms')}
 masters=root.find('MasterBars');tracks=root.find('Tracks')
 if masters is None or tracks is None:raise ValueError('Incomplete GPIF score')
 playback=_playback_order(masters)
 bar_starts=[];total=Fraction(0)
 for bi in playback:
  bar=masters[bi]
  bar_starts.append(total)
  time=_text(bar,'Time','4/4')
  try:a,b=map(int,time.split('/'));total+=Fraction(a*4,b)
  except Exception as exc:raise ValueError('Unsupported time signature '+time) from exc
 output=[]
 for ti,track in enumerate(tracks):
  tid=track.get('id',str(ti));name=_text(track,'Name','Instrument '+str(ti+1))
  staff=track.find('./Staves/Staff');pitchtext=_prop(staff,'Tuning','Pitches') if staff is not None else '';pitches=[int(x) for x in pitchtext.split()] if pitchtext else []
  if not pitches or not any(pitches):continue  # drums are not pitched tablature
  notes=[]
  for performance_i,bi in enumerate(playback):
   master=masters[bi]
   bars=_ids(_text(master,'Bars'))
   if ti>=len(bars):continue
   bar=tables['Bars'].get(bars[ti]);
   if bar is None:continue
   for voice_id in _ids(_text(bar,'Voices')):
    voice=tables['Voices'].get(voice_id)
    if voice is None:continue
    pos=bar_starts[performance_i]
    for beat_id in _ids(_text(voice,'Beats')):
     beat=tables['Beats'].get(beat_id)
     if beat is None:continue
     ref=beat.find('Rhythm');rhythm=tables['Rhythms'].get(ref.get('ref')) if ref is not None else None
     dur=_duration(rhythm)
     for note_id in _ids(_text(beat,'Notes')):
      note=tables['Notes'].get(note_id)
      if note is None:continue
      fret_s=_prop(note,'Fret','Fret');string_s=_prop(note,'String','String')
      if not fret_s or not string_s:continue
      fret=int(fret_s);string_no=int(string_s)
      if not 0<=string_no<len(pitches):continue
      string_midi=pitches[string_no]
      midi=string_midi+fret
      tie=note.find('Tie')
      harmonic=note.find('Harmonic') is not None or note.find("./Properties/Property[@name='Harmonic']") is not None
      label=NAMES[midi%12]+str(midi//12-1)
      string_label=NAMES[string_midi%12]+str(string_midi//12-1)
      flags=_prop(note,'Slide','Flags')
      notes.append({'id':tid+'-'+note_id+'-'+str(bi)+'-'+voice_id+'-play-'+str(performance_i),'start_beats':float(pos),'duration_beats':float(dur),'midi':midi,'note':label,'fret':fret,'string_name':string_label,'string_number':len(pitches)-string_no,'source_bar':bi+1,'performance_bar':performance_i+1,'meter':_text(master,'Time','4/4'),'slide_flags':int(flags) if flags else 0,'tie_destination':tie is not None and tie.get('destination')=='true','harmonic':harmonic})
     pos+=dur
  output.append({'id':tid,'name':name,'notes':notes,'strings':[NAMES[p%12]+str(p//12-1) for p in reversed(pitches)]})
 return {'format':'bandaoke-gpif-v1','title':_text(root,'Score/Title'),'artist':_text(root,'Score/Artist'),'tracks':output,'total_bars':len(masters),'performance_bars':len(playback),'playback_source_bars':[x+1 for x in playback]}
