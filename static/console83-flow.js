const isPadDisplay=true;
let nativeTransportRevision=0, remoteWaveOrigin=0;
function previewOrigin(){return remoteWaveOrigin}
const $=id=>document.getElementById(id);
const state={countBeats:[],catalog:[],pkg:null,prep:null,track:null,position:0,duration:240,playing:false,last:0,lastClickBeat:-1,loading:0,role:'leader',font:2.2,bars:6,key:0,bpm:121,baseBpm:121,preRollStart:-4,countStart:-2,firstBarTime:0,view:'combined',difficulty:'full',events:[],chords:[],lyrics:[],barsData:[],sections:[]};
const num=v=>v===null||v===undefined||v===''?null:Number.isFinite(Number(v))?Number(v):null;
const arr=x=>Array.isArray(x)?x:[];
const field=(obj,...keys)=>{for(const k of keys)if(obj&&obj[k]!==undefined&&obj[k]!==null)return obj[k];return null};
const timeOf=o=>num(field(o,'timeOverride','time','seconds','start','t','timestamp'));
const fmt=t=>{t=Math.max(0,t||0);return Math.floor(t/60)+':'+String(Math.floor(t%60)).padStart(2,'0')+'.'+Math.floor((t%1)*10)};
function setStatus(s){$('status').textContent=s}
function prepOf(pkg){let p=field(pkg,'project','preparation','details')||{};if(typeof p==='string'){try{p=JSON.parse(p)}catch{p={}}}return p}
let auditedAliveTracks=null,auditedProject=null,auditedTrackCache=null;
async function prepareAuditedTracks(pkg,token){
 auditedAliveTracks=auditedProject=auditedTrackCache=null;
 if(pkg.id!=='d82c4854f3244eddbedbf455e3ad0fe4')return;
 const response=await fetch('/static/alive-gp-corrected.json');
 if(!response.ok)throw Error('Could not load the verified Guitar Pro tracks');
 const data=await response.json();
 if(token!==state.loading)return;
 auditedAliveTracks=new Map(data.tracks.map(track=>[track.id,track]));
}
function tracksOf(p){const g=field(p,'gpInstrumentFlow','gp_instrument_flow','instrumentFlow')||{};const t=field(g,'tracks')||field(p,'gpTracks','instrumentTracks')||[];const tracks=Array.isArray(t)?t:Object.values(t);
 if(!tracks.length&&Array.isArray(g.notes)&&g.notes.length){
  return [{...g,id:'legacy-bass',name:'Bass (previous import)',strings:g.strings||['G','D','A','E']}];
 }
 if(!auditedAliveTracks)return tracks;
 if(auditedProject===p)return auditedTrackCache;
 auditedProject=p;
 return auditedTrackCache=tracks.map(track=>{
  const source=String(track.id||'').match(/^Pearl Jam-Alive-09-15-2026(?: \(1\)){0,2}\.gp::repeat-v2::([0-3])$/);
  const corrected=source&&auditedAliveTracks?.get(source[1]);
  // Apply only to the known broken snapshots, not a fresh import.
  const oldCounts=[2151,851,4627,764];
  if(!corrected||track.notes?.length!==oldCounts[Number(source[1])])return track;
  const saved=new Map(track.notes.map(n=>[n.id.split('::').at(-1),n]));
  // The old repeat adds one extra bar after the first ending. Preserve
  // existing per-note overrides by the source note and its occurrence.
  const oldBar=corrected.oldIndices;
  return {...track,strings:corrected.strings,notes:corrected.notes.map(n=>{
   const [prefix,index]=n.id.split('-play-'),mapped=oldBar[Number(index)];
   const existing=saved.get(prefix+'-play-'+mapped);
   return {...existing,id:existing?.id??n.id,beat:n.start_beats,midi:n.midi,fret:n.fret,
    string:n.string_name,note:n.note,duration:n.duration_beats,sourceBar:n.source_bar,
    tie:n.tie_destination,attack:!n.tie_destination,slide:n.slide_flags,harmonic:n.harmonic};
  })};
 });
}
function noteTime(n,t){
 // Match the Song Manager workspace GP-note calculation exactly. The GP
 // track's kvStartBar and beatOffset are in beat units, not seconds.
 const override=num(n.timeOverride);if(override!==null)return override;
 const raw=num(field(n,'beat','start_beats','startBeat'));
 if(raw===null)return timeOf(n);
 const x=Number(t.tabBars??(t.barCorrection==='two-to-one'?2:1)),y=Number(t.trackBars??1),start=Number(t.kvStartBar??0);
 const mapped=Number.isInteger(x)&&x>=1&&x<=5&&Number.isInteger(y)&&y>=1&&y<=5;
 const beat=(mapped?raw*y/x+(Number.isFinite(start)?start:0):raw)+(Number(t.beatOffset)||0);
 return state.timing.beatTime(beat);
}
function noteName(n){if(typeof n.note==='string')return n.note;const m=num(field(n,'midi','pitch'));return m===null?'': ['C','C#','D','D#','E','F','F#','G','G#','A','A#','B'][((m%12)+12)%12]+(Math.floor(m/12)-1)}
function normalizeWords(p){
 const result=[];
 for(const section of arr(p.lyrics?.sections))for(const w of arr(section.words)){
  const t=num(field(w,'time','timeOverride','start','startTime'));
  const word=String(field(w,'text','word','lyric','label')||'').trim();
  if(t!==null&&word)result.push({time:t+(num(p.lyrics?.offset)||0),text:word});
 }
 state.lyricSource='project.lyrics.sections[].words';return result;
}
function normalizeSections(p){const src=field(p,'sections','songSections')||p.tempo?.sections||[];return arr(src).map(s=>({time:timeOf(s),name:String(field(s,'name','label','title')||'')})).filter(s=>s.time!==null)}
// Same anchor validation, interpolation and meter rules as Song Manager.
function makeTiming(tempo){
 const bpm=num(tempo.bpm)||120,anchor=num(tempo.anchor)||0,meter=num(tempo.meter)||4;
 const base={beat:0,time:anchor},pins=[base];
 const raw=arr(tempo.pins).filter(p=>p.beat!==0&&Number.isFinite(p.beat)&&Number.isFinite(p.time));
 for(const direction of [-1,1]){
  let previous=base;
  for(const pin of raw.filter(p=>direction*p.beat>0).sort((a,b)=>direction*(a.beat-b.beat))){
   const beatGap=Math.abs(pin.beat-previous.beat),timeGap=direction*(pin.time-previous.time);
   if(timeGap/beatGap>=.20&&timeGap/beatGap<=2){pins.push(pin);previous=pin}
  }
 }
 pins.sort((a,b)=>a.beat-b.beat);
 const meterChanges=arr(tempo.meterChanges);
 function beatAtBar(bar){
  if(bar<1)return bar*meter;
  let beat=0,last=1,current=meter;
  for(const change of meterChanges){
   if(change.bar>=bar)break;
   beat+=(change.bar-last)*current;last=change.bar;current=change.beats;
  }
  return beat+(bar-last)*current;
 }
 function beatTime(beat){
  if(pins.length===1)return anchor+beat*60/bpm;
  let left=0,right=pins.length-1;
  while(right-left>1){
   const middle=Math.floor((left+right)/2);
   if(beat<=pins[middle].beat)right=middle;else left=middle;
  }
  const a=pins[left],b=pins[right];
  return a.time+(beat-a.beat)*(b.time-a.time)/(b.beat-a.beat);
 }
 const signatures=new Map(meterChanges.map(change=>[Number(change.bar),change.beats+'/'+(change.unit||4)]));
 return {beatAtBar,beatTime,signatures};
}
function buildBarGrid(timing,duration){
 const bars=[];
 for(let bar=-2;bar<=2000;bar++){
  if(bar===0)continue;
  const first=timing.beatAtBar(bar),next=timing.beatAtBar(bar===-1?1:bar+1);
  const time=timing.beatTime(first);
  if(time>duration+8)break;
  const beats=[];
  for(let beat=first+1;beat<next;beat++)beats.push(timing.beatTime(beat));
  const signature=timing.signatures.get(bar);
  bars.push({time,label:'BAR '+bar+(signature?'  '+signature:''),bar,beats});
 }
 return bars;
}
function countInBeat(time){
 if(time<state.countStart||time>=state.firstBarTime)return -1;
 return state.countBeats.findLastIndex(beat=>beat<=time);
}
function showWaveform(wave){
 state.wavePeaks=wave.peaks;state.waveBucket=wave.bucket;state.waveDuration=wave.duration;
 const end=previewOrigin()+state.waveDuration;
 if(end>state.duration){
  state.duration=end;$('position').max=String(end);
  state.barsData=buildBarGrid(state.timing,state.duration);
  state.barSpan=barInterval();
 }
}
function guitarChordName(notes){
 const pitches=[...new Set(notes.map(n=>num(n.midi)).filter(n=>n!==null).map(n=>((n%12)+12)%12))];
 if(pitches.length<2)return '';
 const names=['C','C#','D','Eb','E','F','F#','G','Ab','A','Bb','B'];
 const patterns=[['', [0,4,7]],['m',[0,3,7]],['sus4',[0,5,7]],['sus2',[0,2,7]],['5',[0,7]],['dim',[0,3,6]],['aug',[0,4,8]],['7',[0,4,7,10]],['m7',[0,3,7,10]],['maj7',[0,4,7,11]]];
 const bass=notes.map(n=>num(n.midi)).filter(n=>n!==null).sort((a,b)=>a-b)[0];
 let matches=[];
 for(let root=0;root<12;root++)for(const [suffix,intervals] of patterns){
  const expected=intervals.map(i=>(root+i)%12);
  if(pitches.length===expected.length&&pitches.every(n=>expected.includes(n)))matches.push({root,suffix,score:(bass%12===root?10:0)+(suffix==='5'?0:1)});
 }
 matches.sort((a,b)=>b.score-a.score);
 return matches.length?names[matches[0].root]+matches[0].suffix:'';
}
function linkedNotationOutput(track,project){
 const assignment=track.savedChordCollection?project.rhythmGuitar?.showOutput:track.showOutput;
 if(!assignment?.id)return null;
 const bank=project.outputChannels;
 return Array.isArray(bank)?bank.find(channel=>channel.id===assignment.id)||null:assignment;
}
function trackIdentity(t,index){return String(t.id??t.trackId??t.name??index)}
function selectableTracks(p){const tracks=tracksOf(p).slice();if(arr(p.rhythmGuitar?.pins).some(c=>timeOf(c)!==null&&String(field(c,'chord','label','text')||'').trim()))tracks.push({id:'__saved_rhythm_chords__',name:'Rhythm Guitar | Saved Chords (Song Manager)',instrument:'rhythm guitar',savedChordCollection:true,notes:[]});return tracks}
function trackType(t){return String([t.name,t.instrument,t.role,t.type].filter(Boolean).join(' ')).toLowerCase()}
function savedChordEvents(t,p){
 if(t.savedChordCollection)return arr(p.rhythmGuitar?.pins).map(c=>({time:timeOf(c),text:String(field(c,'chord','label','text')||'').trim(),source:'project.rhythmGuitar.pins',sourceTrackId:'__saved_rhythm_chords__',original:c})).filter(c=>c.time!==null&&c.text).sort((a,b)=>a.time-b.time);
 // Chords must be explicitly attached to this selected instrument. A chord
 // inferred from a group of pitches is not an authoritative saved chord.
 const collections=[['track.chords',t.chords],['track.chordEvents',t.chordEvents],['track.chordPins',t.chordPins]];
 const out=[];
 for(const [source,items] of collections)for(const c of arr(items)){
  const time=num(field(c,'timeOverride','time','seconds','start'));
  const text=String(field(c,'chord','name','label','text')||'').trim();
  if(time!==null&&text)out.push({time,text,source,sourceTrackId:trackIdentity(t,0),original:c});
 }
 // The Song Manager's rhythm-guitar pins are a global collection. Only use
 // entries with an explicit, matching track identifier; never assign by guess.
 const selected=String(t.id??t.trackId??'');
 if(selected){for(const c of arr(p.rhythmGuitar?.pins)){
  const owner=field(c,'trackId','instrumentId','gpTrackId');
  if(owner===null||String(owner)!==selected)continue;
  const time=timeOf(c),text=String(field(c,'chord','label','text')||'').trim();
  if(time!==null&&text)out.push({time,text,source:'project.rhythmGuitar.pins (matched track ID)',sourceTrackId:selected,original:c});
 }}
 return out.sort((a,b)=>a.time-b.time);
}
function instrumentRole(t){
 const name=trackType(t);
 if(t.savedChordCollection||/rhythm|acoustic|strum|chord/.test(name))return 'rhythm';
 if(/bass/.test(name))return 'bass';
 if(/lead|solo/.test(name))return 'lead';
 return 'other';
}
const drumKit=[
  [[39],/\b(?:hand[ -]?)?claps?\b/i,-1.85,'👏','Hand Clap'], 
  [[49,57],/crash/i,-1,'×','Crash'],
  [[46],/open.*hat|hat.*open/i,-0.5,'○','Open HH'],
  [[42,44],/hat/i,-0.5,'×','HH'],
  [[51,53,59],/ride/i,0,'×','Ride'],
  [[38,40],/snare/i,1,'●','Snare'],
  [[48,50],/high.*tom|tom.*(high|1)/i,2,'●','Tom 1'],
  [[45,47],/(low|mid).*tom|tom.*(mid|2)/i,2.5,'●','Tom 2'],
  [[41,43],/floor.*tom|tom.*(floor|3)/i,3,'●','Tom 3'],
  [[35,36],/kick|bass.*drum/i,4,'●','Kick']
 ];
function drumHit(note){
 const raw=String(note.note||note.string||'Drum');
 let name=raw;
 while(/[([]/.test(name)){
  const cleaned=name.replace(/\([^()]*\)|\[[^\[\]]*\]/g,' ');
  if(cleaned===name)break;
  name=cleaned;
 }
 name=name.replace(/\s+/g,' ').trim()||'Drum';
 const midi=Number(note.midi);
 const hit=drumKit.find(row=>row[0].includes(midi))||drumKit.find(row=>row[1].test(name));
 return hit?{row:hit[2],mark:hit[3],name:hit[4]}:{row:-2.9,mark:'●',name,annotation:true};
}
function addDrumLabel(groups,x,name){
 if(!groups.has(x))groups.set(x,new Set());
 groups.get(x).add(name);
}
function drawDrumLabels(context,groups,top,step){
 const points=Array.from(groups.keys()).sort((a,b)=>a-b);
 context.save();
 context.textAlign='center';
 context.textBaseline='middle';
 const fontSize=Math.min(13,step*.82);
 context.font='bold '+fontSize+'px system-ui';
 points.forEach((x,i)=>{
  const room=Math.min(x-(points[i-1]??-Infinity),(points[i+1]??Infinity)-x);
  const label=Array.from(groups.get(x)).join(' / ');
  const width=Math.max(1,Math.min(context.measureText(label).width,room-2));
  context.fillText(label,x,top-step*3.7,width);
  context.beginPath();
  context.arc(x,top-step*2.9,Math.min(3,step*.17),0,Math.PI*2);
  context.fill();
 });
 context.restore();
}
function configureInstrumentViews(t){
 if(t.percussion){
  const select=$('view');
  const mode=state.view==='drumText'?'drumText':'notes';
  select.replaceChildren(new Option('Notes','notes'),new Option('Text','drumText'));
  select.value=mode;state.view=mode;return;
 }
 const role=instrumentRole(t), notes=arr(t.notes||t.events);
 const hasNotes=notes.length>0;
 const hasTab=notes.some(n=>num(n.fret)!==null);
 const hasChords=savedChordEvents(t,state.prep||{}).length>0;
 const choices=[];
 if(hasChords)choices.push(['chords','Chords']);
 if(hasNotes)choices.push(['notes','Notes']);
 if(hasTab)choices.push(['tab','Tab']);
 if(hasChords&&(hasNotes||hasTab))choices.push(['all','All']);
 if(!choices.length)choices.push(['notes','Notes (no data)']);
 const preferred=role==='rhythm'?'chords':role==='bass'?'tab':role==='lead'?'notes':'notes';
 const previous=$('view').value;
 const chosen=choices.some(v=>v[0]===preferred)?preferred:choices.some(v=>v[0]===previous)?previous:choices[0][0];
 $('view').replaceChildren(...choices.map(([value,label])=>{const o=document.createElement('option');o.value=value;o.textContent=label;return o}));
 $('view').value=chosen;state.view=chosen;
}
function chooseTrack(){
 const p=state.prep||{},tracks=selectableTracks(p),id=$('instrument').value;
 state.track=tracks.find((track,index)=>trackIdentity(track,index)===id&&linkedNotationOutput(track,p)?.id)||null;
 const t=state.track||{};
 configureInstrumentViews(t);
 const raw=arr(t.notes||t.events);
 state.events=raw.filter(n=>state.difficulty!=='basic'||n.basic!==false).map((n,i)=>({
  ...n,time:noteTime(n,t),text:noteName(n),fret:num(n.fret),string:field(n,'string','string_name','stringName'),midi:num(n.midi)??num(n.pitch)??midiOfName(noteName(n)),
  source:'project.gpInstrumentFlow.tracks[].'+(Array.isArray(t.notes)?'notes':'events'),
  sourceTrackId:trackIdentity(t,tracks.indexOf(t)),sourceIndex:i,original:n
 })).filter(n=>n.time!==null).sort((a,b)=>a.time-b.time);
 state.instrumentChords=savedChordEvents(t,p);
 state.instrumentChordChanges=manualChordChanges(state.instrumentChords);
 const songChordChoice=document.querySelector('select[aria-label="Guitar chord source"]');
 if(songChordChoice){
  const songOption=songChordChoice.querySelector('option[value="song"]');
  const available=!!linkedNotationOutput({savedChordCollection:true},p);
  songOption.disabled=!available;songOption.hidden=!available;
  if(!available && songChordChoice.value==='song')songChordChoice.value='auto';
 }
 state.instrumentIsBass=/\bbass\b/i.test([trackType(t),t.id,t.name].join(' '));
 state.openStrings=fretboard(t,state.instrumentIsBass);
 state.capo=state.instrumentIsBass?Number(t.capo)||0:Number(t.capo??state.pkg?.default_capo)||0;
 state.capo=Math.max(0,Math.min(12,Math.round(state.capo)));
 state.playStrings=state.openStrings.map(m=>m===null?null:m+state.capo);
 for(const event of state.events)event.lane=resolveLane(event,state.playStrings)??resolveLane(event,state.openStrings);
 state.sourceEvents=state.events;state.sourceLinks=buildTechniques(state.events);
 state.fingerings=new Map();applyFingering(state.key);
 const trace=(t.savedChordCollection?'Guitar grip reads low E to high E. x = mute. '+(Number(state.pkg?.default_capo)?'Capo '+state.pkg.default_capo+'. ':''):'')+'Track: '+String(t.name||t.label||'unknown')+' | ID: '+trackIdentity(t,tracks.indexOf(t))+
  ' | saved notes: '+state.events.length+' | saved slides: '+state.events.filter(n=>Number((n.original||n).slide??(n.original||n).slide_flags??0)!==0).length+' | saved ties: '+state.events.filter(n=>Boolean((n.original||n).tie??(n.original||n).tie_destination)).length+' | explicit track chords: '+state.instrumentChords.length+
  ' | GP offsets: kvStartBar='+String(t.kvStartBar??0)+' beats; beatOffset='+String(t.beatOffset??0)+' beats; tabBars='+String(t.tabBars??1)+'; trackBars='+String(t.trackBars??1)+' | chord inference: OFF';
 $('trace').textContent=trace;
 draw();
}
function prepare(pkg){
 // Release render layouts that still reference the previous song’s notes.
 flowLayouts?.clear();
 guitarLabelCache?.clear();
 state.pkg=pkg;state.prep=prepOf(pkg);const p=state.prep;
 const tempo=p.tempo||{};
 state.timing=makeTiming(tempo);
 state.chords=arr(p.rhythmGuitar?.pins||p.chords?.pins).map(c=>({time:timeOf(c),text:String(field(c,'chord','label','text')||'')})).filter(c=>c.time!==null&&c.text).sort((a,b)=>a.time-b.time);
 state.lyrics=normalizeWords(p).sort((a,b)=>a.time-b.time);state.sections=normalizeSections(p);state.wavePeaks=null;
 const tracks=selectableTracks(p),instrument=$('instrument');
 const options=tracks.flatMap((track,index)=>{
  const channel=linkedNotationOutput(track,p);
  if(!channel?.id || !channel.name || !(arr(track.notes||track.events).length || savedChordEvents(track,p).length))return [];
  const option=document.createElement('option');
  option.value=trackIdentity(track,index);
  option.dataset.channel=channel.id;
  option.textContent=channel.name;
  return [option];
 });
 instrument.disabled=!options.length;
 if(!options.length){
  const placeholder=document.createElement('option');
  placeholder.value='';
  placeholder.textContent='No channels with assigned notation';
  options.push(placeholder);
 }
 instrument.replaceChildren(...options);
 let last=Math.max(0,...state.chords.map(x=>x.time),...state.lyrics.map(x=>x.time));
 for(const track of tracks)for(const note of arr(track.notes||track.events)){
  const time=noteTime(note,track);
  if(time!==null)last=Math.max(last,time);
 }
 state.duration=Math.max(1,num(pkg.duration)||num(p.duration)||0,last+5);
 const timing=state.timing;
 state.barsData=buildBarGrid(timing,state.duration);
 state.barSpan=barInterval();
 const countStartBeat=timing.beatAtBar(-1);
 state.firstBarTime=timing.beatTime(0);
 state.countStart=timing.beatTime(countStartBeat);
 state.preRollStart=state.barsData[0].time;
 state.countBeats=Array.from({length:4},(_,i)=>timing.beatTime(countStartBeat*(1-i/4)));
 state.baseBpm=Math.max(1,Math.round(num(tempo.bpm)||num(p.bpm)||121));
 state.baseKey=scoreKey(pkg,p);state.sourceShift=Number(pkg.source_to_stems_semitones)||0;
 state.modulations=arr(pkg.key_changes).map(c=>({time:state.barsData.find(b=>b.bar===c.bar)?.time,shift:Number(c.semitones)})).filter(c=>Number.isFinite(c.time)&&Number.isFinite(c.shift)).sort((a,b)=>a.time-b.time);
 state.modulation=0;state.bpm=state.baseBpm;state.key=0;$('keyValue').textContent=keyName(0);$('bpmValue').textContent=state.bpm+' BPM';
 $('position').min=String(state.preRollStart);$('position').max=String(state.duration);state.position=state.preRollStart;$('position').value=String(state.position);state.playing=false;$('toggle').textContent='▶ Play';
 $('songTitle').textContent=String(field(pkg,'title','name')||state.catalog.find(s=>String(s.id)===$('song').value)?.title||'Saved song');
 $('meta').textContent=tracks.length+' instruments · '+state.barsData.filter(bar=>bar.bar>0).length+' bars · '+state.lyrics.length+' lyric words · '+state.chords.length+' chords';
 chooseTrack();updatePosition();
}
const canvas=$('flow'),ctx=canvas.getContext('2d');
function resize(){const r=canvas.getBoundingClientRect(),d=window.devicePixelRatio||1;canvas.width=Math.round(r.width*d);canvas.height=Math.round(r.height*d);ctx.setTransform(d,0,0,d,0,0);draw()}
function barInterval(){const a=state.barsData;const gaps=[];for(let i=1;i<a.length;i++){const d=a[i].time-a[i-1].time;if(d>0)gaps.push(d)}gaps.sort((a,b)=>a-b);return gaps.length?gaps[Math.floor(gaps.length/2)]:2}
// Render only techniques explicitly saved on a note; do not infer slides
// or slurs from neighbouring pitches. A technique links notes on one string.
// Song Manager serializes GP import fields as slide, tie and string.
// Original GP importer fields are slide_flags, tie_destination, string_name.
// Support both formats; saved project is authoritative.
function techniqueKind(n){
 const src=n.original||n;
 if(Number(src.slide??src.slide_flags??0)!==0)return 'slide';
 if(Boolean(src.tie??src.tie_destination))return 'slur';
 return null;
}
// All display calculations use copies of the prepared events. Lane zero is the highest string.
const naturalPitch={C:0,D:2,E:4,F:5,G:7,A:9,B:11};
function readPitch(text){
 const m=/^([A-G])([#♯b♭]?)([+-]?\d+)?$/i.exec(String(text??'').trim().replace('−','-'));
 if(!m)return null;
 const value=naturalPitch[m[1].toUpperCase()]+(m[2]==='#'||m[2]==='♯'?1:m[2]?-1:0);
 return {value,octave:m[3]===undefined?null:Number(m[3])};
}
function midiOfName(text){
 const p=readPitch(text);
 return p&&p.octave!==null?12*(p.octave+1)+p.value:null;
}
function fretboard(track={},bass=false){
 const standard=bass?[43,38,33,28]:[64,59,55,50,45,40];
 const strings=arr(track.strings||track.tuning);
 if(!strings.length)return standard;
 return strings.map((s,i)=>{
  if(Number.isInteger(s)&&s>=0&&s<=127)return s;
  if(s&&typeof s==='object')s=s.midi??s.pitch??s.name;
  if(typeof s==='number')return s>=0&&s<=127?s:null;
  const exact=midiOfName(s);
  if(exact!==null)return exact;
  const pitch=readPitch(s);
  if(pitch&&strings.length===standard.length){
   const near=standard[i];
   return near+((pitch.value-near%12+18)%12)-6;
  }
  // Old imports sometimes store a string name without its octave.
  const note=arr(track.notes).find(n=>n.string===s&&num(n.midi)!==null&&num(n.fret)!==null);
  return note?Number(note.midi)-Number(note.fret):null;
 });
}
function keyName(shift){
 const raw=state.baseKey||'';
 const m=/^([A-G][#♯b♭]?)(m|min|minor|maj|major)?$/i.exec(raw.replace(/\s+/g,''));
 if(!m)return 'Unknown';
 const root=readPitch(m[1]).value;
 const delta=shift+(state.prep?.songKey?0:(state.sourceShift||0))+(state.modulation||0);
 const minor=/^(m|min|minor)$/i.test(m[2]||'');
 return (delta%12===0?m[1][0].toUpperCase()+m[1].slice(1):
 shiftedPitch(root+delta,[1,3,5,8,10].includes((root+delta+120)%12)))+(minor?'m':'');
}
function scoreKey(pkg,p){
 return [p.songKey,pkg.base_key,p.base_key,pkg.score?.base_key,p.score?.base_key,pkg.originalKey,p.baseKey,p.original_key,p.originalKey,p.songKey,pkg.original_key,pkg.key,p.key,p.keySignature,
  pkg.id==='d82c4854f3244eddbedbf455e3ad0fe4'?'A':''].find(s=>typeof s==='string'&&/^[A-G][#♯b♭]?(?:\s*(?:minor|major|min|maj|m))?$/i.test(s.trim()))?.trim()||'';
}
function resolveLane(n,opens){
 const src=n.original||n;
 const pitch=num(n.midi)??midiOfName(n.text);
 const fret=num(n.fret);
 const matches=i=>i>=0&&i<opens.length&&opens[i]!==null&&(pitch===null||fret===null||opens[i]+fret===pitch);
 const number=num(src.string_number??src.stringNumber)??num(n.string);
 if(Number.isInteger(number)&&number>=1&&number<=opens.length)return number-1;
 const named=midiOfName(n.string);
 const pitchName=readPitch(n.string);
 const assigned=named===null?-1:opens.indexOf(named);
 if(assigned>=0)return assigned;
 const candidates=opens.flatMap((value,index)=>value!==null&&pitchName&&value%12===(pitchName.value+12)%12?[index]:[]);
 if(candidates.length===1)return candidates[0];
 if(candidates.length>1){
  const matching=candidates.find(matches);
  if(matching!==undefined)return matching;
 }
 let lane=-1;
 if(lane<0&&pitch!==null&&fret!==null)lane=opens.findIndex((_,i)=>matches(i));
 return lane<0?undefined:lane;
}
function playableGroup(notes,board,maxFret,shift,hand,lastByLane){
 // Search complete voicings. Each sounding string can carry only one note at an onset.
 const held=new Map();
 for(const [source,prior] of lastByLane){
  if(prior.until>notes[0].time+.001&&!notes.some(n=>n.lane===source))held.set(prior.lane,prior);
 }
 const rows=notes.map(n=>{
  const midi=num(n.midi)??midiOfName(n.text)??(n.lane!==undefined&&num(n.fret)!==null?board[n.lane]+Number(n.fret):null);
  const target=midi===null?null:midi+shift;
  const candidates=[];
  if(target!==null)for(const octave of [0,12,-12])for(let lane=0;lane<board.length;lane++){
   if(board[lane]===null)continue;
   const fret=target+octave-board[lane];
   if(fret<0||fret>maxFret||!Number.isInteger(fret))continue;
   const prior=lastByLane.get(n.lane);
   let cost=Math.abs(octave)*20+Math.abs(lane-(n.lane??lane))*3+Math.abs(fret-hand)*.6;
   if(held.has(lane))cost+=24;
   if((n.tie||prior?.slide)&&prior&&prior.lane!==lane)cost+=18;
   candidates.push({lane,fret,octave,cost});
  }
  candidates.sort((a,b)=>a.cost-b.cost);
  return {n,target,candidates};
 });
 const choices=[],result=[];
 let best=Infinity;
 function visit(i,mask,lo,hi,cost){
  if(cost>=best)return;
  if(i===rows.length){
   // A barre cannot cross a sounding open string or a lower fret.
   const shape=Array(board.length).fill(null);
   for(const c of choices)if(c)shape[c.lane]=c.fret;
   let fingers=0;
   for(const fret of new Set(shape.filter(f=>f>0))){
    let barre=false;
    for(const f of shape){
     if(f!==null&&f<fret)barre=false;
     if(f===fret&&!barre){barre=true;fingers++}
    }
   }
   if(fingers>4)return;
   const bass=Math.min(...rows.map(r=>r.target??Infinity));
   const bottom=Math.min(...choices.map((c,j)=>c?rows[j].target+c.octave:Infinity));
   if(!choices.some((c,j)=>c&&rows[j].target===bass&&rows[j].target+c.octave===bottom))cost+=12;
   if(cost>=best)return;
   best=cost;Object.assign(result,choices);return;
  }
  for(const c of rows[i].candidates){
   if(mask&(1<<c.lane))continue;
   const low=c.fret?Math.min(lo,c.fret):lo,high=c.fret?Math.max(hi,c.fret):hi;
   if(high-low>4)continue;
   choices[i]=c;visit(i+1,mask|(1<<c.lane),low,high,cost+c.cost);
  }
  choices[i]=null;visit(i+1,mask,lo,hi,cost+10000);
 }
 visit(0,0,Infinity,0,0);
 return rows.map(({n,target},i)=>{
  const c=result[i];
  return {...n,lane:c?.lane,fret:c?.fret??null,midi:target,octave:c?.octave||0,
   text:target===null?n.text:shiftedPitch(target,keyName(shift-(state.sourceShift||0)).includes('b'))+(Math.floor(target/12)-1),
   unavailable:!c};
 });
}
function* planFingering(shift){
 const notes=state.sourceEvents;
 if(!shift&&!state.capo)return {events:notes,links:state.sourceLinks};
 const board=state.playStrings,maxFret=Math.min(48,Math.max(1,Number(state.track?.fretCount??state.track?.fret_count??state.track?.frets)||24))-state.capo;
 const events=[],mapped=new Map(),last=new Map();
 let hand=3;
 let sliceStart=performance.now();
 for(let i=0;i<notes.length;){
  if(performance.now()-sliceStart>5){yield; sliceStart=performance.now()}
  let end=i+1;
  while(end<notes.length&&Math.abs(notes[end].time-notes[i].time)<.0001)end++;
  const group=notes.slice(i,end),placed=playableGroup(group,board,maxFret,shift,hand,last);
  for(const p of placed){
   if(p.unavailable&&placed.some(other=>!other.unavailable&&other.midi===p.midi))p.doubled=true;
  }
  const frets=[];
  placed.forEach((p,j)=>{
   mapped.set(group[j],p);events.push(p);
   if(!p.unavailable){
    const src=group[j],track=state.track||{},ratio=(Number(track.trackBars)||1)/(Number(track.tabBars)||1);
    const beat=Number(src.beat)*ratio+Number(track.kvStartBar||0)+Number(track.beatOffset||0);
    p.until=p.time+(state.timing.beatTime(beat+Number(src.duration||0)*ratio)-state.timing.beatTime(beat));
    last.set(src.lane,p);if(p.fret)frets.push(p.fret)}
  });
  if(frets.length)hand=Math.min(...frets);
  i=end;
 }
 const unavailable=events.filter(n=>n.unavailable&&!n.doubled);
 const links=[];
 for(const l of state.sourceLinks){
  const from=mapped.get(l.from),to=mapped.get(l.to);
  if(from.lane!==undefined&&from.lane===to.lane&&from.octave===to.octave)
   links.push({...l,lane:from.lane,from,to});
 }
 return {events,links,unavailable};
}
function makeFingering(shift){
 const plan=planFingering(shift);
 let step;do{step=plan.next()}while(!step.done);
 return step.value;
}
async function warmFingering(key,stillCurrent){
 const cache=state.fingerings,shift=key+(state.sourceShift||0);
 if(cache.has(shift))return;
 const plan=planFingering(shift);
 let step=plan.next();
 while(!step.done){
  const until=performance.now()+5;
  while(!step.done&&performance.now()<until)step=plan.next();
  if(step.done)break;
  await new Promise(resolve=>setTimeout(resolve,0));
  if(cache!==state.fingerings||!stillCurrent())return;
  step=plan.next();
 }
 cache.set(shift,step.value);
}
function fingeringFor(key){
 const shift=key+(state.sourceShift||0);
 if(!state.fingerings.has(shift))state.fingerings.set(shift,makeFingering(shift));
 return state.fingerings.get(shift);
}
function applyFingering(key){
 if(state.track?.percussion){state.events=state.sourceEvents;state.techniques=[];state.unavailable=[];return}
 const f=fingeringFor(key);state.events=f.events;state.techniques=f.links;state.unavailable=f.unavailable||[];
}
// Common six-string guitar grips, listed low E through high E. The movable
// templates are E and A shapes. Muted strings remain muted when the shape shifts.
const openGrips={A:'x02220',Am:'x02210',Asus4:'x02230',Asus2:'x02200',A7:'x02020',
 B7:'x21202',C:'x32010',Cmaj7:'x32000',D:'xx0232',Dm:'xx0231',D7:'xx0212',
 Dsus2:'xx0230',Dsus4:'xx0233',E:'022100',Em:'022000',E7:'020100',Esus4:'022200',
 F:'133211',G:'320003',G7:'320001'};
const movableGrips={'':['022100','x02220'],m:['022000','x02210'],sus4:['022200','x02230'],
 sus2:[null,'x02200'],'5':['022xxx','x022xx'],'7':['020100','x02020'],m7:['020000','x02010'],
 maj7:['021100','x02120']};
function guitarGrip(chord){
 const m=/^([A-G][#♯b♭]?)([^/]*)$/.exec(chord);
 if(!m)return '';
 if(openGrips[chord])return [...openGrips[chord]].join('·');
 const pc=readPitch(m[1]).value;
 const choices=(movableGrips[m[2]]||[]).map((shape,i)=>{
  if(!shape)return null;
  const barre=(pc-[4,9][i]+12)%12;
  return {barre,label:[...shape].map(x=>x==='x'?x:Number(x)+barre).join('·')};
 }).filter(Boolean).sort((a,b)=>a.barre-b.barre);
 return choices[0]?.label||'';
}

function buildTechniques(events){
 const lanes=new Map(),links=[];
 for(const event of events){
  if(event.lane===undefined)continue;
  if(!lanes.has(event.lane))lanes.set(event.lane,[]);
  lanes.get(event.lane).push(event);
 }
 for(const [lane,notes] of lanes){
  const previous=(i,match)=>{
   for(let j=i-1;j>=0&&notes[i].time-notes[j].time<4;j--){
    if(notes[i].time>notes[j].time&&match(notes[j]))return notes[j];
   }
  };
  for(let i=0;i<notes.length;i++){
   const n=notes[i],src=n.original||n,flags=Number(src.slide??src.slide_flags??0);
   const prior=Boolean(src.tie??src.tie_destination)?previous(i,p=>Number(p.midi)===Number(n.midi)):null;
   let from=n,to=null,kind='slide';
   if(prior){from=prior;to=n;kind='tie'}
   else if(flags&15){
    for(let j=i+1;j<notes.length&&notes[j].time-n.time<4;j++){
     if(notes[j].time>n.time){to=notes[j];break}
    }
   }else if(flags&112){
    const before=previous(i,()=>true);
    if(before){from=before;to=n}
   }
   if(to)links.push({lane,from,to,kind});
  }
 }
 return links.sort((a,b)=>a.from.time-b.from.time);
}
function drawTechniques(links,x,left,right,laneTop,laneStep){
 ctx.save();ctx.lineWidth=1.7;ctx.strokeStyle='#ffbd77';
 for(const {lane,from,to,kind} of links){
   if(from.time>right)break;
   if(to.time<left)continue;
   const a=x(from.time),b=x(to.time),y=laneTop+lane*laneStep;
   if(b-a<5)continue;
   ctx.beginPath();
   if(kind==='tie'){
    ctx.moveTo(a+7,y-10);ctx.quadraticCurveTo((a+b)/2,y-23,b-3,y-10);
   }else{
    const down=Number(to.fret)<Number(from.fret);
    ctx.moveTo(a+7,y+(down?-7:7));ctx.lineTo(b-3,y+(down?7:-7));
   }
   ctx.stroke();
 }
 ctx.restore();
}
const pitchClasses={C:0,D:2,E:4,F:5,G:7,A:9,B:11};
const shiftedPitch=(midi,flats)=>(
 flats?['C','Db','D','Eb','E','F','Gb','G','Ab','A','Bb','B']:
       ['C','C#','D','D#','E','F','F#','G','G#','A','A#','B']
)[((midi%12)+12)%12];
function transposedChord(label,key){
 if(!key)return label;
 return label.replace(/(^|\/)([A-G])([#♯b♭]?)/g,(_,prefix,root,accidental)=>{
  const adjust=['#','♯'].includes(accidental)?1:['b','♭'].includes(accidental)?-1:0;
  return prefix+shiftedPitch(pitchClasses[root]+adjust+key,['b','♭'].includes(accidental)||keyName(state.key).includes('b')||key<0);
 });
}
// Lay out in song coordinates. The playhead only translates the finished layout.
var flowLayouts;
function flowLayout(slot,events,scale,style,getLabel,stack){
 flowLayouts??=new Map();
 const signature=[scale,ctx.font,style].join('|');
 const prior=flowLayouts.get(slot);
 if(prior&&prior.events===events&&prior.signature===signature)return prior.items;
 const items=[],ends=[];
 for(const event of events){
  const label=getLabel(event);
  if(!label||!Number.isFinite(event.time))continue;
  const px=event.time*scale,width=ctx.measureText(label).width;
  let lane=ends.findIndex(end=>px>=end);
  if(lane<0){
   if(!stack&&ends.length)continue;
   lane=ends.length;
  }
  ends[lane]=px+width+(stack?8:5);
  const rightEdge=Math.max(px+width,items.at(-1)?.rightEdge??-Infinity);
  items.push({event,label,px,width,lane,rightEdge});
 }
 flowLayouts.set(slot,{events,signature,items});
 return items;
}
function firstFlowIndex(items, boundary, field){
 let lo=0,hi=items.length;
 while(lo<hi){
  const mid=(lo+hi)>>>1;
  if(items[mid][field]<boundary)lo=mid+1;
  else hi=mid;
 }
 return lo;
}
function visibleFlow(items,origin,width,paint){
 // The older guitar-label cache has no right-edge index.
 const start=items[0]?.rightEdge===undefined?0:firstFlowIndex(items,origin,'rightEdge');
 for(let index=start;index<items.length;index++){
  const item=items[index],xx=item.px-origin;
  if(xx>width)break;
  if(xx+item.width>0)paint(item,xx);
 }
}

var guitarLabelCache;
// Collapse only the generated voicings attached to manually entered chords.
let manualStrumCache=null;
function manualStrumDisplay(events,chords){
 if(manualStrumCache?.events===events&&manualStrumCache.chords===chords)return manualStrumCache.display;
 const byId=new Map();
 for(const chord of chords||[]){
  const id=chord.original?.gpChordGroup;
  if(id)byId.set(id,chord.text);
 }
 const hits=new Map();
 for(const note of events){
  const id=note.gpChordTone??note.original?.gpChordTone;
  if(!byId.has(id)||note.unavailable||!Number.isInteger(note.lane)||note.fret==null)continue;
  if(!hits.has(id))hits.set(id,{text:byId.get(id),time:note.time,notes:[]});
  hits.get(id).notes.push(note);
 }
 const display=new Map();
 let previous='';
 for(const hit of [...hits.values()].sort((a,b)=>a.time-b.time)){
  const notes=hit.notes.sort((a,b)=>a.lane-b.lane);
  const signature=hit.text+'|'+notes.map(n=>n.lane+':'+n.fret+':'+(n.octave||0)).join(',');
  if(signature===previous){
   const middle=notes[Math.floor((notes.length-1)/2)];
   for(const n of notes)display.set(n,n===middle?'/':'');
  }else{
   for(const n of notes)display.set(n,String(n.fret));
  }
  previous=signature;
 }
 manualStrumCache={events,chords,display};
 return display;
}
function manualChordChanges(chords){
 let previous='';
 return chords.filter(chord=>{
  const keep=!chord.original?.gpChordGroup||chord.text!==previous;
  previous=chord.text;
  return keep;
 });
}

function guitarLabels(mode,events,board,scale){
 guitarLabelCache??=new Map();
 const prior=guitarLabelCache.get(mode);
 if(prior&&prior.events===events&&prior.board===board&&prior.scale===scale&&prior.font===ctx.font)return prior.items;
 const items=[],lastOnString=[],used=new Set();
 let onset=null;
 for(const n of events){
  if(!Number.isFinite(n.time)||n.unavailable)continue;
  if(onset!==n.time){used.clear();onset=n.time}
  let lane=n.lane;
  if(lane===undefined&&mode==='notes'&&n.midi!=null){
   const options=board.map((base,i)=>({i,fret:base==null?-1:n.midi-base})).filter(p=>p.fret>=0&&p.fret<=24&&!used.has(p.i));
   options.sort((a,b)=>a.fret-b.fret);
   lane=options[0]?.i;
  }
  if(!Number.isInteger(lane)||lane<0||lane>=board.length)continue;
  used.add(lane);
  const raw=mode==='tab'?n.fret:n.text;
  if(raw==null||raw==='')continue;
  const label=String(raw)+(n.octave>0?'↑8':n.octave<0?'↓8':'');
  const px=n.time*scale,width=ctx.measureText(label).width;
  const prev=lastOnString[lane];
  // Two entries at the same onset and string occupy one physical position.
  if(prev&&prev.px===px)continue;
  if(prev)prev.width=Math.min(prev.width,Math.max(1,px-prev.px-2));
  const item={px,width,label,lane};
  items.push(item);lastOnString[lane]=item;
 }
 guitarLabelCache.set(mode,{events,board,scale,font:ctx.font,items});
 return items;
}
function paintGuitarLabels(mode,scale,w,laneTop,laneStep,font){
 const items=guitarLabels(mode,state.events,state.playStrings,scale);
 const origin=(flowPaintPosition)*scale-w*.30;
 visibleFlow(items,origin,w,(item,xx)=>{
  const yy=laneTop+item.lane*laneStep;
  const half=mode==='tab'?11:font*.6;
  ctx.fillStyle='#0b1527';ctx.fillRect(xx-1,yy-half,item.width+2,half*2);
  ctx.fillStyle='#a5f4d9';ctx.fillText(item.label,xx,yy,item.width);
 });
}
function followFlowClock(){
 let previous=null;
 return function(target,playing,rate,revision,now=performance.now()){
  let position=target;
  if(playing && previous && previous.revision===revision && rate>0){
   const elapsed=(now-previous.now)/1000;
   if(elapsed===0)return previous.position;
   if(elapsed>0 && elapsed<.25){
    const predicted=previous.position+elapsed*rate;
    const error=target-predicted;
    if(Math.abs(error)<.45*rate){
     const correction=Math.max(-.25*rate,Math.min(.25*rate,error*2));
     position=Math.max(previous.position,predicted+correction*elapsed);
    }
   }
  }
  previous=playing ? {now,position,revision} : null;
  return position;
 };
}
const followLeaderClock=followFlowClock();
let flowPaintPosition=0;
function draw(now=performance.now()){
 const target=window.leaderFlowPosition?.()??state.position;
 flowPaintPosition=isPadDisplay ? target : Math.max(state.preRollStart,Math.min(state.duration,
  followLeaderClock(target,state.playing,state.bpm/state.baseBpm,nativeTransportRevision,now)));
 drawFlow();
 const x=canvas.clientWidth*.30;
 ctx.save();ctx.fillStyle='white';ctx.shadowColor='white';ctx.shadowBlur=6;
 ctx.fillRect(x-1.5,0,3,canvas.clientHeight);ctx.restore();
 window.copyWiredFlow?.();
}
function drawFlow(){
 const w=canvas.clientWidth,h=canvas.clientHeight;if(!w||!h)return;ctx.clearRect(0,0,w,h);
 ctx.fillStyle='#0b1527';ctx.fillRect(0,0,w,h);
 const span=Math.max(.5,(state.barSpan||2)*state.bars),scale=w/span;
 const visualPos=flowPaintPosition;
 if(!isPadDisplay){
  const frame={song:String(state.pkg?.id??''),position:visualPos,playing:state.playing,at:Date.now()};
  window.renderedLeaderFlow=frame;
  try{parent.bandaokeLeaderFrame=frame}catch{}
 }
 const x=t=>w*.30+(t-visualPos)*scale;
 const visualLeft=flowPaintPosition;
 const left=visualLeft-w*.30/scale,right=visualLeft+w*.70/scale;
 ctx.textBaseline='top';ctx.font='bold 12px system-ui';
 for(const bar of state.barsData){
  if(bar.time>right)break;
  const barX=x(bar.time);
  if(bar.time>=left){
   ctx.strokeStyle='#62718b';ctx.lineWidth=1;ctx.beginPath();
   ctx.moveTo(barX,22);ctx.lineTo(barX,h-14);ctx.stroke();
  }
  const labelX=barX+5;
  if(labelX+ctx.measureText(bar.label).width>0){
   ctx.fillStyle='#c1cee4';ctx.fillText(bar.label,labelX,5);
  }
  for(const time of bar.beats){
   if(time<left||time>right)continue;
   const xx=x(time);ctx.strokeStyle='#25334b';ctx.beginPath();
   ctx.moveTo(xx,25);ctx.lineTo(xx,h-16);ctx.stroke();
  }
 }
 const count=countInBeat(flowPaintPosition)+1;
 if(count>0){
  ctx.save();ctx.textAlign='center';ctx.textBaseline='middle';ctx.font='900 '+Math.round(Math.min(h*.42,110))+'px system-ui';ctx.fillStyle='#ff9adf';ctx.fillText(String(count),w*.5,h*.52);ctx.restore();
 }
 if(state.wavePeaks){
  const peaks=state.wavePeaks,cy=h*.91,amp=h*.045;
  ctx.strokeStyle='#68b7d4';ctx.lineWidth=1;ctx.globalAlpha=.65;
  const origin=previewOrigin(),bucket=state.waveBucket;
  const first=Math.max(0,Math.floor((left-origin)/bucket));
  const last=Math.min(peaks.length,Math.ceil((right-origin)/bucket));
  ctx.beginPath();
  for(let i=first;i<last;i++){
   const px=x(origin+i*bucket),a=peaks[i]*amp;
   ctx.moveTo(px,cy-a);ctx.lineTo(px,cy+a);
  }
  ctx.stroke();
  ctx.globalAlpha=1;
 }
 // Instrument-specific musical display; lyrics are always visible below.
 const mainFont=Math.round(16*state.font),mode=state.view;
 // Shared string geometry for Notes and Tab: switching views never moves the strings.
 const stringLabels=(state.openStrings||[]).map(m=>m===null?'?':shiftedPitch(m,false));
 const stringTop=h*.25,stringStep=Math.min(26,h*.35/Math.max(1,stringLabels.length-1));
 const chordEvents=state.instrumentChords||[];
 ctx.textBaseline='middle';
 if(['combined','chords','all'].includes(mode)){
  ctx.font='bold '+mainFont+'px system-ui';ctx.fillStyle='#ffb3dd';
  const capo=state.capo||0,shift=state.key+(state.sourceShift||0)-capo;
  const chordRows=flowLayout('saved',state.instrumentChordChanges||chordEvents,scale,shift+'|'+keyName(state.key),c=>transposedChord(c.text,shift),false);
  const origin=(flowPaintPosition)*scale-w*.30;
  visibleFlow(chordRows,origin,w,(item,xx)=>ctx.fillText(item.label,xx,h*.20));
  if(mode==='chords'&&state.openStrings.join(',')==='64,59,55,50,45,40'){
   ctx.save();ctx.font='bold 13px system-ui';
   const shapes=flowLayout('grips',state.instrumentChordChanges||chordEvents,scale,shift+'|'+keyName(state.key)+'|'+mainFont,(c)=>{
    const label=transposedChord(c.text,shift);
    return guitarGrip(label);
   },false);
   const accepted=new Set(chordRows.map(item=>item.event));
   visibleFlow(shapes,origin,w,(item,xx)=>{if(accepted.has(item.event))ctx.fillText(item.label,xx,h*.20+mainFont*.7)});
   ctx.restore();
  }
 }
 if(!state.track?.percussion&&(mode==='tab'||mode==='notes'||mode==='all')&&state.unavailable?.length){
  ctx.fillStyle='#ffd194';ctx.font='12px system-ui';
  for(const n of state.unavailable)if(n.time>=left&&n.time<=right)ctx.fillText(n.text+' (no grip)',x(n.time),h*.56);
 }
 if(state.track?.percussion){
  const step=Math.min(27,h*.072),top=Math.max(h*.32,step*4.5);
  ctx.save();ctx.strokeStyle='#65758e';ctx.fillStyle='#b6f3e1';
  for(let i=0;i<5;i++){const y=top+i*step;ctx.beginPath();ctx.moveTo(0,y);ctx.lineTo(w,y);ctx.stroke()}
  ctx.textAlign='center';ctx.textBaseline='middle';ctx.font='bold '+Math.max(9,Math.min(step*.8,mainFont*.65))+'px system-ui';
  const labels=new Map();
  const hits=state.sourceEvents||[];
  for(let i=firstFlowIndex(hits,left,'time');i<hits.length&&hits[i].time<=right;i++){
   const hit=drumHit(hits[i].original||hits[i]);
   const xx=x(hits[i].time);
   if(hit.annotation)addDrumLabel(labels,xx,hit.name);
   else ctx.fillText(mode==='drumText'&&hit.mark!=='👏'?hit.name:hit.mark,xx,top+step*hit.row);
  }
  drawDrumLabels(ctx,labels,top,step);
  ctx.restore();
 }else if(mode==='tab'||mode==='notes'||mode==='all'){
  const tab=mode==='tab', laneCount=stringLabels.length;
  ctx.font='12px system-ui';
  for(let lane=0;lane<laneCount;lane++){
   const y=stringTop+lane*stringStep;
   ctx.strokeStyle='#526782';ctx.beginPath();ctx.moveTo(27,y);ctx.lineTo(w-5,y);ctx.stroke();
   ctx.fillStyle='#b7cce2';ctx.fillText(stringLabels[lane],8,y);
  }
  drawTechniques(state.techniques||[],x,left,right,stringTop,stringStep);
  const font=Math.min(Math.max(12,Math.round(mainFont*.55)),Math.max(12,stringStep-2));
  ctx.font='bold '+font+'px system-ui';
  const lanes=Array.from({length:laneCount},()=>[]);
  const strumDisplay=manualStrumDisplay(state.events,chordEvents);
  const firstNote=firstFlowIndex(state.events,left,'time');
  for(let index=firstNote;index<state.events.length;index++){
   const note=state.events[index];
   if(note.time>right)break;
   if(note.unavailable)continue;
   let lane=note.lane;
   if(lane===undefined&&!tab&&num(note.midi)!==null){
    const options=state.playStrings.map((pitch,index)=>({index,fret:pitch===null?NaN:note.midi-pitch}));
    lane=options.filter(option=>option.fret>=0&&option.fret<=24).sort((a,b)=>a.fret-b.fret)[0]?.index;
   }
   if(lane===undefined||!lanes[lane])continue;
   const value=strumDisplay.get(note)??(tab?(note.fret===null?'':String(note.fret)):note.text);
   if(value)lanes[lane].push({x:x(note.time),label:value+(value==='/'?'':note.octave>0?'↑8':note.octave<0?'↓8':'')});
  }
  for(const [lane,notes] of lanes.entries()){
   const y=stringTop+lane*stringStep;
   for(const [index,note] of notes.entries()){
    const width=Math.min(ctx.measureText(note.label).width,(notes[index+1]?.x??Infinity)-note.x-2);
    ctx.fillStyle='#a5f4d9';
    if(width<4){ctx.fillRect(note.x,y-4,2,8);continue}
    ctx.fillStyle='#0b1527';ctx.fillRect(note.x-1,y-font*.48,width+2,font*.96);
    ctx.fillStyle='#a5f4d9';ctx.fillText(note.label,note.x,y,width);
   }
  }
 }
 // Lyrics use stable lanes computed from the ENTIRE song, not just visible words.
 // Keep each word in its lane until its full rendered width has scrolled away.
 // Clipping at the canvas edge provides smooth roll-off without lane jumping.
 const lyricFont=Math.max(12,Math.round(mainFont*.62));
 ctx.font='600 '+lyricFont+'px system-ui';
 const startY=h*.69,step=lyricFont+4;
 const origin=(flowPaintPosition)*scale-w*.30;
 const words=flowLayout('lyrics',state.lyrics,scale,'',word=>String(word.text||''),true);
 ctx.save();
 ctx.beginPath();ctx.rect(0,startY-lyricFont,w,Math.max(0,h*.88-startY+lyricFont));ctx.clip();
 ctx.fillStyle='#f2f4ff';
 visibleFlow(words,origin,w,(word,xx)=>{
  const yy=startY+word.lane*step;
  if(yy+lyricFont/2<=h*.87)ctx.fillText(word.label,xx,yy);
 });
 ctx.restore();
 ctx.fillStyle='#7c91b5';ctx.font='11px system-ui';ctx.fillText((state.track?.name||'No track')+(state.capo?' · Capo '+state.capo:'')+(mode==='tab'&&state.key?' · ↑8 / ↓8 = play one octave higher / lower':''),10,h-12);
}
let lastProgress='';
function updatePosition(now){
 const mod=state.modulations?.filter(c=>c.time<=state.position).at(-1)?.shift||0;
 if(mod!==state.modulation){state.modulation=mod;$('keyValue').textContent=keyName(state.key)}
 const slider=$('position'),time=$('time'),duration=$('duration');
 const label=fmt(Math.max(0,state.position-state.preRollStart));
 const end='/ '+fmt(state.duration-state.preRollStart);
 if(time.textContent!==label){time.textContent=label;slider.value=String(state.position)}
 else if(!state.playing)slider.value=String(state.position);
 const progress=100*Math.max(0,Math.min(1,(Number(slider.value)-Number(slider.min))/(Number(slider.max)-Number(slider.min)||1)))+'%';
 if(progress!==lastProgress){
  slider.style.setProperty('--elapsed',progress);
  lastProgress=progress;
 }
 if(duration.textContent!==end)duration.textContent=end;
 draw(now);
}
function changeFont(delta){state.font=Math.min(5,Math.max(2,Math.round((state.font+delta)*100)/100));$('fontValue').textContent=Math.round(state.font*100)+'%';draw()}
$('bigger').onclick=()=>changeFont(.15);$('smaller').onclick=()=>changeFont(-.15);

(()=>{

const chordNames=['C','Db','D','Eb','E','F','F#','G','Ab','A','Bb','B'];
const maskOf=tones=>tones.reduce((mask,n)=>mask|(1<<n),0);
const chordTypes=new Map();
function register(suffix,tones,rank=0){
 const mask=maskOf(tones),before=chordTypes.get(mask);
 if(!before||rank<before.rank)chordTypes.set(mask,{suffix,rank});
}
for(const [suffix,tones] of [
 ['5',[0,7]],['',[0,4,7]],['m',[0,3,7]],['dim',[0,3,6]],['aug',[0,4,8]],
 ['sus4',[0,5,7]],['sus2',[0,2,7]],['sus2sus4',[0,2,5,7]],
 ['dim7',[0,3,6,9]],['m7b5',[0,3,6,10]],['dim(maj7)',[0,3,6,11]],
 ['6',[0,4,7,9]],['m6',[0,3,7,9]],['6/9',[0,2,4,7,9]],['m6/9',[0,2,3,7,9]]
])register(suffix,tones);
for(const [triad,third] of [['',4],['m',3],['sus4',5],['sus2',2]]){
 for(const [fifth,quality] of [[7,''],[6,'b5'],[8,'#5']]){
  const base=[0,third,fifth];
  register(triad+(quality?'('+quality+')':''),base,2);
  for(const [interval,degree] of [[1,'b9'],[2,'9'],[3,'#9'],[5,'11'],[6,'#11'],[8,'b13'],[9,'13']]){
   if(!base.includes(interval))register(triad+'add'+degree+(quality?'('+quality+')':''),[...base,interval],4);
  }
  for(const seventh of [10,11]){
   for(const ninth of [null,1,2,3])for(const eleventh of [null,5,6])for(const thirteenth of [null,8,9]){
    const tensions=[ninth,eleventh,thirteenth].filter(x=>x!==null);
    if(tensions.some(x=>base.includes(x)))continue;
    const natural=thirteenth===9?13:eleventh===5?11:ninth===2?9:7;
    const head=triad==='m'?(seventh===11?'m(maj'+natural+')':'m'+natural):
      (seventh===11?'maj':'')+natural+(triad||'');
    const alterations=[quality,ninth===1?'b9':ninth===3?'#9':'',eleventh===6?'#11':'',thirteenth===8?'b13':''].filter(Boolean);
    const suffix=head+(alterations.length?'('+alterations.join(',')+')':'');
    const cost=alterations.length*2+(triad.startsWith('sus')?1:0);
    register(suffix,[...base,seventh,...tensions],cost);
    if(fifth===7)register(suffix,[0,third,seventh,...tensions],cost+5);
   }
  }
 }
}
// Dominant voicings can include both altered ninths.
for(const fifth of [7,6,8])for(const extra of [[],[6],[9],[6,9]]){
 if(extra.includes(fifth))continue;
 const modifiers=[...(fifth===6?['b5']:fifth===8?['#5']:[]),'b9','#9',...(extra.includes(6)?['#11']:[])];
 const label=(extra.includes(9)?'13':'7')+'('+modifiers.join(',')+')';
 register(label,[0,4,fifth,10,1,3,...extra],4+modifiers.length);
 if(fifth===7)register(label,[0,4,10,1,3,...extra],9+modifiers.length);
}
function inferGuitarSymbol(notes){
 const pitches=notes.map(n=>n.midi).filter(Number.isInteger);
 if(!pitches.length)return '';
 const bass=Math.min(...pitches)%12;
 const pcs=[...new Set(pitches.map(n=>n%12))];
 if(pcs.length<2)return '';
 const candidates=[];
 for(const root of pcs){
  const mask=maskOf(pcs.map(pc=>(pc-root+12)%12));
  const type=chordTypes.get(mask);
  if(type)candidates.push({root,type,score:type.rank+(bass===root?0:7)});
 }
 candidates.sort((a,b)=>a.score-b.score);
 if(!candidates.length||candidates[0].score===candidates[1]?.score){
  // Keep ordinary two-note fragments quiet. For an unnamed harmony,
  // list the actual pitches in bass-first order without inventing a root.
  return pcs.length<3?'':'['+pcs.sort((a,b)=>(a-bass+12)%12-(b-bass+12)%12).map(pc=>chordNames[pc]).join(' ')+']';
 }
 const {root,type}=candidates[0];
 return chordNames[root]+type.suffix+(root===bass?'':'/'+chordNames[bass]);
}
function autoGuitarRow(events, symbols) {
  const beats = new Map();
  for (const n of events) {
    if (!Number.isFinite(n.beat) || !Number.isFinite(n.midi) || !Number.isFinite(n.time)) continue;
    if (!beats.has(n.beat)) beats.set(n.beat,[]);
    beats.get(n.beat).push(n);
  }
  const items=symbols.map(c=>({...c,explicit:true}));
  for (const ns of beats.values()) {
    const attacks=ns.filter(n=>!n.tie && n.attack!==false);
    if (!attacks.length) continue;
    const time=Math.min(...attacks.map(n=>n.time));
    if (symbols.some(c=>Math.abs(c.time-time)<.045)) continue;
    items.push({time,text:inferGuitarSymbol(ns)});
  }
  items.sort((a,b)=>a.time-b.time||Number(!!b.explicit)-Number(!!a.explicit));
  const out=[];
  let last='',lastTime=-Infinity;
  for(const c of items){
    if(c.text&&(c.explicit||c.text!==last||c.time-lastTime>2.5))out.push(c);
    last=c.text;lastTime=c.time;
  }
  return out;
}
function isRhythmPart(t){
 return !!t&&!t.savedChordCollection&&instrumentRole(t)==='rhythm'&&!/bass/i.test(trackType(t));
}
const configureBase=configureInstrumentViews;
configureInstrumentViews=function(t){
 configureBase(t);
 if(!isRhythmPart(t))return;
 const select=$('view');
 const existing=Array.from(select.options).find(o=>o.value==='chords');
 const selected=select.value==='chords';
 if(existing)existing.value='guitarChords';
 else select.add(new Option('Chords','guitarChords'));
 if(selected){select.value='guitarChords';state.view='guitarChords'}
};
const chordControl=document.createElement('label');
chordControl.textContent='Chords ';
const chordChoice=document.createElement('select');
chordChoice.setAttribute('aria-label','Guitar chord source');
for(const [value,label] of [['auto','Auto chords'],['song','Song Manager chords'],['off','Off']]){
 chordChoice.add(new Option(label,value));
}
chordControl.append(chordChoice);
$('view').closest('label')?.insertAdjacentElement('afterend',chordControl);
if(!chordControl.isConnected)$('view').insertAdjacentElement('afterend',chordControl);
chordChoice.onchange=()=>draw();
let cachedTrack=null, cachedPrep=null, row=[];
const originalFlowDraw=draw;
draw=function(now){
 originalFlowDraw(now);
 const track=state.track;
 const standalone=state.view==='guitarChords';
 const active=['tab','notes','guitarChords'].includes(state.view)&&!!track&&!track.savedChordCollection&&!state.instrumentIsBass&&(isRhythmPart(track)||instrumentRole(track)==='lead'||/guitar/i.test(trackType(track))||
   (!/drum|percussion/i.test(trackType(track)) && !track.isDrums &&
    state.events.some(note=>note.fret!=null && note.string!=null)));
 const off=chordChoice.options[2];
 off.disabled=standalone;
 if(standalone&&chordChoice.value==='off')chordChoice.value='auto';
 chordControl.hidden=!active;
 const trace=$('trace'),mode=active&&chordChoice.value==='auto'?'ON':'OFF';
 if(trace.textContent.endsWith('chord inference: '+(mode==='ON'?'OFF':'ON')))trace.textContent=trace.textContent.replace(/chord inference: (ON|OFF)$/,'chord inference: '+mode);
 if(!active||chordChoice.value==='off')return;
 if(cachedTrack!==track||cachedPrep!==state.prep){
  cachedTrack=track;cachedPrep=state.prep;
  const notes=arr(track.notes||track.events).map(n=>({
   beat:num(n.beat),time:noteTime(n,track),midi:num(n.midi)??midiOfName(noteName(n)),tie:n.tie??n.tie_destination,attack:n.attack
  }));
  row=manualChordChanges(autoGuitarRow(notes,state.instrumentChords||[]));
 }
 const events=chordChoice.value==='song'?state.chords:row;
 const w=canvas.clientWidth,h=canvas.clientHeight;
 if(!events?.length||!w||!h)return;
 const scale=w/Math.max(.5,(state.barSpan||2)*state.bars);
 const visualLeft=flowPaintPosition;
 const left=visualLeft-w*.30/scale,right=visualLeft+w*.70/scale;
 ctx.save();
 ctx.font='bold '+(standalone?Math.round(16*state.font):Math.max(13,Math.min(23,Math.round(state.font*10))))+'px system-ui';
 ctx.fillStyle='#ffb3dd';ctx.textBaseline='middle';ctx.textAlign='left';
 const shift=state.key+(state.sourceShift||0)-(state.capo||0);
 const items=flowLayout('guitar',events,scale,shift+'|'+keyName(state.key),c=>
  c.text.startsWith('[')&&c.text.endsWith(']')?
   c.text.replace(/[A-G][b#]?/g,n=>transposedChord(n,shift)):transposedChord(c.text,shift),chordChoice.value==='auto');
 const laneCount = items.reduce((count,item)=>Math.max(count,item.lane+1),1);
 const chordLaneBottom = h*(standalone ? .28 : .16);
 const chordLaneTop = h*.045;
 const laneStep = Math.min(parseFloat(ctx.font.replace('bold ',''))+2,
  (chordLaneBottom-chordLaneTop)/Math.max(1,laneCount-1));
 visibleFlow(items,flowPaintPosition*scale-w*.30,w,(item,xx)=>{
  ctx.fillText(item.label,xx,chordLaneBottom-item.lane*laneStep);
 });
 ctx.restore();
};
draw();

})();
