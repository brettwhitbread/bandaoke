(() => {
 const transport=$('leaderShow'), channels=$('liveChannels'), feedback=$('remoteFeedback');
 const remoteKeys=new Map(), inFlight=new Map();
 const emptyFlow={...state};
 let live=false, sample=null, installedArrangement='', scoreRequest=null, scoreRetry=null;
 let installedWave='', waveRequest=null, sectionProgress;
 let sectionSource=null, sectionDuration;

 function tell(message){
  feedback.textContent=message||'';
  feedback.hidden=!message;
 }

 async function command(event){
  const el=event.currentTarget, item=remoteKeys.get(el);
  if(!live||!item||el.disabled)return;
  const {control,song}=item;
  const value=control.key==='manualLoad'?$('manualSong').value:el.value;
  const tracksValue=control.type!=='button';
  if(tracksValue)inFlight.set(el,(inFlight.get(el)||0)+1);
  try{
   const response=await fetch('/player79/command',{
    method:'POST',body:JSON.stringify({key:control.key,value,guard:control.guard,song})
   });
   tell(response.ok?'':(await response.json()).error);
  }catch{tell('Connection to the show computer lost.')}
  finally{
   if(tracksValue){
    const remaining=inFlight.get(el)-1;
    if(remaining)inFlight.set(el,remaining);else inFlight.delete(el);
   }
  }
 }

 function wire(el,type){
  el.addEventListener(type==='button'?'click':'change',command);
 }

 $('position').addEventListener('input',progress);
 const volume=document.createElement('button');
 volume.type='button';
 volume.className='volume-toggle';
 volume.textContent='Volume';
 volume.setAttribute('aria-expanded','false');
 volume.onclick=()=>volume.setAttribute('aria-expanded',String(channels.classList.toggle('volumes-open')));

 let mixerLayout='';
 function updateMixer(controls,width){
  const mixer=controls.filter(c=>c.key.startsWith('channel'));
  const layout=JSON.stringify(mixer.map(c=>[c.key,c.type,c.cell,c.mute,c.mute&&c.cell?c.label:null]));
  if(layout!==mixerLayout){
   for(const el of remoteKeys.keys())if(channels.contains(el))remoteKeys.delete(el);
   channels.replaceChildren(volume);
   for(const c of mixer){
    const el=document.createElement(c.type==='button'?'button':'input');
    if(c.type==='button')el.type='button';else el.type='range';
    if(c.mute)el.setAttribute('data-mute','');
    if(c.cell&&c.type==='button'){
     const cell=document.createElement('div');
     cell.className='volume-cell';
     cell.append(el);
     channels.append(cell);
    }else if(c.cell){
     el.setAttribute('orient','vertical');
     el.setAttribute('aria-label',c.label);
     channels.lastElementChild.append(el,document.createElement('output'));
    }else channels.append(el);
    el.id='remote-'+c.key;
   }
   mixerLayout=layout;
  }
  channels.style.setProperty('--channel-width',width||'80px');
 }

 const mirroredIds='manualSong manualLoad followMC showIntro showStart showZero showFinish nativeToggle nativeOutput position showAudioMs showVideoMs showFlowMs showVideo showMusician bpmDown bpmUp keyDown keyUp'.split(' ');
 function paintControls(data){
  updateMixer(data.controls,data.width);
  const visible=new Set(data.controls.map(c=>c.key));
  for(const id of mirroredIds){
   const el=$(id);
   el.hidden=!visible.has(id);
   if(el.hidden)el.disabled=true;
  }
  for(const c of data.controls){
   const el=$(c.key)||$('remote-'+c.key);
   if(!el)continue;
   const prior=remoteKeys.get(el);
   if(!prior)wire(el,c.type);
   remoteKeys.set(el,{control:c,song:data.song});
   el.disabled=c.disabled;
   if(c.type==='button'){
    if(el.textContent!==c.label)el.textContent=c.label;
    for(const [attr,value] of [['aria-pressed',c.pressed],['aria-busy',c.busy]]){
     if(value===null)el.removeAttribute(attr);else el.setAttribute(attr,value);
    }
    el.classList.toggle('muted-channel',c.muted);
    el.classList.toggle('loading-pulse',c.loading);
    el.classList.toggle('ready-to-complete',c.ready);
    el.style.fontSize=c.fontSize;
    continue;
   }
   if(c.options&&JSON.stringify(prior?.control.options)!==JSON.stringify(c.options)){
    el.replaceChildren(...c.options.map(([value,label])=>new Option(label,value)));
   }
   if(c.type==='range'){
    el.min=c.min;el.max=c.max;el.step=c.step||1;
   }
   if(!inFlight.has(el)&&!el.matches(':active'))el.value=c.value;
   if(el.nextElementSibling?.tagName==='OUTPUT'){
    const level=c.cell?el.value+'%':el.value+' ms';
    el.nextElementSibling.textContent=level;
    if(c.cell)el.title=level;
   }
  }
  progress();
 }

 function progress(){
  const slider=$('position'), minimum=Number(slider.min);
  const fraction=(Number(slider.value)-minimum)/(Number(slider.max)-minimum||1);
  slider.style.setProperty('--elapsed',100*Math.max(0,Math.min(1,fraction))+'%');
  $('time').textContent=fmt(Number(slider.value)-minimum);
  $('duration').textContent='/ '+fmt(Number(slider.max)-minimum);
  if(sectionProgress)sectionProgress.style.width=slider.style.getPropertyValue('--elapsed');
 }

 function sections(){
  const strip=$('songSectionStrip'), row=strip.firstElementChild;
  sectionProgress=strip.lastElementChild;
  if(sectionSource===state.sections&&sectionDuration===state.duration)return;
  sectionSource=state.sections;
  sectionDuration=state.duration;
  const start=state.preRollStart, span=state.duration-start;
  const markers=state.sections.slice().sort((a,b)=>a.time-b.time);
  strip.hidden=!markers.length||span<=0;
  if(strip.hidden){row.replaceChildren();return}
  row.replaceChildren(...markers.map((section,index)=>{
   const label=document.createElement('span');
   const left=Math.max(0,section.time-start), right=Math.min(span,(markers[index+1]?.time??state.duration)-start);
   label.textContent=section.name;
   label.style.left=100*left/span+'%';
   label.style.width=100*Math.max(0,right-left)/span+'%';
   return label;
  }));
 }

 function clearFlow(arrangement){
  if(installedArrangement===arrangement&&!scoreRequest)return;
  scoreRequest?.controller.abort();
  waveRequest?.controller.abort();
  scoreRequest=waveRequest=scoreRetry=sample=null;
  installedArrangement=arrangement;
  installedWave='';
  Object.assign(state,{...emptyFlow,loading:state.loading,font:state.font,bars:state.bars,difficulty:state.difficulty,
   timing:null,wavePeaks:null,openStrings:[],instrumentChords:[],modulations:[],modulation:0,baseKey:'',capo:0});
  flowLayouts?.clear();
  guitarLabelCache?.clear();
  followLeaderClock(0,false,1,0);
  $('instrument').replaceChildren(new Option('No instrument loaded'));
  $('songTitle').textContent='Select a saved song';
  for(const id of ['meta','trace'])$(id).textContent='';
  $('keyValue').textContent='—';
  $('bpmValue').textContent='—';
  sections();
  draw();
 }

 async function loadScore(flow, request){
  const token=++state.loading;
  try{
   const response=await fetch('/api/song-packages/song?id='+encodeURIComponent(flow.id),{
    cache:'no-store',signal:request.controller.signal
   });
   if(!response.ok)throw Error('Song arrangement unavailable');
   const pkg=await response.json();
   if(scoreRequest!==request)return;
   await prepareAuditedTracks(pkg,token).catch(()=>{});
   if(scoreRequest!==request)return;
   const selected=$('instrument').value;
   // Preparing the display updates transport fields. Restore the published
   // bounds and position once the score is ready.
   prepare(pkg);
   if(Array.from($('instrument').options).some(option=>option.value===selected)){
    $('instrument').value=selected;
    chooseTrack();
   }
   installedArrangement=flow.arrangement;
   installedWave='';
   paintControls(request.data);
   applyFlow(request.data.flow,request.data.age);
  }catch(error){
   if(scoreRequest===request&&error.name!=='AbortError'){
    scoreRetry={key:flow.arrangement,after:performance.now()+2000};
    tell('Band Leader arrangement could not be loaded.');
   }
  }finally{
   if(scoreRequest===request)scoreRequest=null;
  }
 }

 async function loadWave(flow, request){
  try{
   const response=await fetch('/player79/wave',{cache:'no-store',signal:request.controller.signal});
   if(!response.ok)return;
   const wave=await response.json();
   if(waveRequest!==request||wave.key!==flow.wave)return;
   remoteWaveOrigin=wave.origin;
   showWaveform(wave);
   installedWave=wave.key;
   draw();
  }catch{}
  finally{if(waveRequest===request)waveRequest=null}
 }

 function applyFlow(flow, age=0){
  if(flow.arrangement!==installedArrangement)return;
  if(flow.duration!==state.duration){
   state.duration=flow.duration;
   state.barsData=buildBarGrid(state.timing,state.duration);
   state.barSpan=barInterval();
  }
  const mod=state.modulations?.filter(c=>c.time<=flow.position).at(-1)?.shift||0;
  state.modulation=mod;
  if(state.key!==flow.key){state.key=flow.key;applyFingering(flow.key)}
  state.bpm=flow.bpm;
  $('bpmValue').textContent=flow.bpm+' BPM';
  $('keyValue').textContent=flow.keyLabel;
  sections();

  if(installedWave!==flow.wave){
   state.wavePeaks=null;
   installedWave='';
   if(waveRequest?.key!==flow.wave){
    waveRequest?.controller.abort();
    waveRequest=null;
    if(flow.wave){
     waveRequest={key:flow.wave,controller:new AbortController()};
     void loadWave(flow,waveRequest);
    }
   }
  }
  sample={...flow,received:performance.now()-Math.min(.65,age)*1000};
  if(!flow.playing){
   state.position=flow.position;
   followLeaderClock(flow.position,false,flow.rate,flow.transport);
   draw();
  }
 }

 function frame(now){
  if(live&&sample?.playing){
   const elapsed=Math.max(0,Math.min(.65,(now-sample.received)/1000));
   const target=Math.min(state.duration,sample.position+elapsed*sample.rate);
   state.position=Math.min(state.duration,followLeaderClock(target,true,sample.rate,sample.transport,now));
   draw(now);
  }
  requestAnimationFrame(frame);
 }

 $('instrument').onchange=chooseTrack;
 $('view').onchange=event=>{state.view=event.target.value;draw()};
 $('difficulty').onchange=event=>{state.difficulty=event.target.value;chooseTrack()};
 $('bars').onchange=event=>{state.bars=Number(event.target.value);draw()};
 $('smaller').onclick=()=>changeFont(-.15);
 $('bigger').onclick=()=>changeFont(.15);
 new ResizeObserver(resize).observe($('canvasWrap'));
 requestAnimationFrame(frame);

 function waiting(){
  live=false;
  transport.inert=true;
  for(const id of ['bpmDown','bpmUp','keyDown','keyUp'])$(id).disabled=true;
  $('showCurrent').textContent='Waiting for the show computer’s Band Leader';
 }

 async function poll(){
  try{
   const response=await fetch('/player79/state',{cache:'no-store'});
   if(!response.ok)throw Error();
   const data=await response.json();
   if(!data.controls||!data.flow){waiting();return}
   live=true;
   transport.inert=false;
   for(const [id,value] of Object.entries(data.text))$(id).textContent=value;
   $('remoteQueue').textContent=data.queue;
   paintControls(data);
   const flow=data.flow;
   if(flow.id&&flow.arrangement!==installedArrangement){
    sample=null;
    if(scoreRequest?.key===flow.arrangement)scoreRequest.data=data;
    else if(scoreRetry?.key===flow.arrangement&&performance.now()<scoreRetry.after)return;
    else{
     scoreRequest?.controller.abort();
     waveRequest?.controller.abort();
     waveRequest=null;
     scoreRequest={key:flow.arrangement,data,controller:new AbortController()};
     void loadScore(flow,scoreRequest);
    }
   }else if(flow.id)applyFlow(flow,data.age);
   else clearFlow(flow.arrangement);
  }catch{waiting()}
  finally{setTimeout(poll,250)}
 }
 waiting();
 void poll();
})();
