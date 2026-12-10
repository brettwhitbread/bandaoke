(() => {
 const transport=$('leaderShow'), channels=$('liveChannels'), feedback=$('remoteFeedback');
 const remoteKeys=new Map(), inFlight=new Map();
 const emptyFlow={...state};
 let live=false, sample=null, installedArrangement='', scoreRequest=null, scoreRetry=null;
 const followProgressClock=followFlowClock();
 let previousPadFrame=null;
 function padFlowPosition(target,frame,now){
  let position=target;
  if(previousPadFrame && previousPadFrame.transport===frame.transport
     && previousPadFrame.song===frame.song && previousPadFrame.revision===frame.revision && frame.rate>0){
   const elapsed=(now-previousPadFrame.now)/1000;
   if(elapsed>=0 && elapsed<.25){
    const predicted=Math.min(state.duration,previousPadFrame.position+elapsed*frame.rate);
    const limit=.25*frame.rate;
    const correction=Math.max(-limit,Math.min(limit,target-predicted));
    position=Math.max(state.preRollStart,Math.min(state.duration,predicted+correction*elapsed));
   }
  }
  previousPadFrame={position,now,transport:frame.transport,song:frame.song,revision:frame.revision};
  return position;
 }

 let installedWave='', waveRequest=null, sectionProgress;
 let sectionSource=null, sectionDuration;
 let catalog={key:null,options:[]}, catalogRequest=null;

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
 function getCatalog(key){
  if(!key||key===catalog.key||catalogRequest)return;
  catalogRequest=(async()=>{
   try{
    const response=await fetch('/player79/catalog',{cache:'no-store'});
    if(!response.ok)return;
    const result=await response.json();
    if(Array.isArray(result.options))catalog=result;
   }catch{}
   finally{catalogRequest=null}
  })();
 }

 function paintControls(data){
  getCatalog(data.catalogKey);
  const catalogReady=catalog.key===data.catalogKey;
  updateMixer(data.controls,data.width);
  const visible=new Set(data.controls.map(c=>c.key));
  for(const id of mirroredIds){
   const el=$(id);
   el.hidden=!visible.has(id);
   if(el.hidden)el.disabled=true;
  }
  for(const item of data.controls){
   const c=item.key==='manualSong'&&catalogReady?{...item,options:catalog.options}:item;
   const el=$(c.key)||$('remote-'+c.key);
   if(!el)continue;
   const prior=remoteKeys.get(el);
   if(!prior)wire(el,c.type);
   remoteKeys.set(el,{control:c,song:data.song});
   el.disabled=c.disabled||(!catalogReady&&['manualSong','manualLoad'].includes(c.key));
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
   if(!inFlight.has(el)&&!el.matches(':active')&&(c.key!=='position'||!data.flow.playing))el.value=c.value;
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
  previousPadFrame=null;
  $('instrument').replaceChildren(new Option('No instrument loaded'));
  $('songTitle').textContent='Select a saved song';
  for(const id of ['meta','trace'])$(id).textContent='';
  $('keyValue').textContent='—';
  $('bpmValue').textContent='—';
  sections();
  draw();
 }

var padReport=(function(){
 var timing='',song='',ready=null,start=null,first=null,last=null,gaps=[],was=false,origin=null,source=null,bpm=null,box=null;
 function show(){
  if(!box){box=document.createElement('div');box.style.cssText='position:fixed;bottom:2px;right:2px;z-index:2147483647;background:#111;color:white;font:12px monospace;padding:4px;white-space:pre;pointer-events:none';document.body.appendChild(box);}
  var delta=function(t){return t==null?'waiting':Math.round(t-start)+' ms'};
  var beats=function(v){return origin==null||v==null||!bpm?'?':((v-origin)*bpm/60).toFixed(2)};
  box.textContent='Pad start trace  (first playing reply = 0 ms)'+
   '\nArrangement '+delta(ready)+' | First moving frame '+delta(first)+
   '\nFirst reply position '+source.toFixed(3)+' s | '+beats(source)+' beats from start*'+
   '\nReply gaps (ms) '+gaps.join(', ')+'\n'+timing;
 }
 return {
  reply:function(id,playing,pos,tempo,packet){
   if(!id)return;
   var now=Date.now();
   if(song!==String(id)){song=String(id);ready=start=first=last=origin=null;was=false;gaps=[];}
   if(playing&&!was){timing=packet?.startAt&&packet?.serverAt?'PC first frame to server sample: '+(packet.serverAt-packet.startAt)+' ms':'PC/server timing unavailable';start=now;first=null;last=now;source=Number(pos);bpm=Number(tempo);gaps=[];show();}
   else if(playing&&was&&now-start<=5000&&gaps.length<16){gaps.push(now-last);last=now;show();}
   was=!!playing;
  },
  ready:function(){ready=Date.now();if(start!==null)show();},
  frame:function(pos,min){if(!was||first!==null||start===null)return;origin=min;if(pos<=min+.001)return;first=Date.now();show();}
 };
})();
 async function loadScore(flow, request){
  const token=++state.loading;
  try{
   const response=await fetch('/player79/score?arrangement='+encodeURIComponent(flow.arrangement),{
    cache:'no-store',signal:request.controller.signal
   });
   if(!response.ok)throw Error((await response.json()).error||'Song arrangement unavailable');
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
   installedArrangement=flow.arrangement;padReport.ready();
   installedWave='';
   tell('');
   paintControls(request.data);
   applyFlow(request.data);
  }catch(error){
   if(scoreRequest===request&&error.name!=='AbortError'){
    scoreRetry={key:flow.arrangement,after:performance.now()+2000};
    tell(error.message||'Band Leader arrangement could not be loaded.');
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

 function applyFlow(data){
  const {flow,received}=data;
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
  const slider=data.controls.find(control=>control.key==='position');
  sample={...flow,received,sliderPosition:slider?Number(slider.value):null};
  if(!flow.playing||!state.playing){
   state.position=flow.position;
   previousPadFrame=null;
   followProgressClock(0,false,flow.rate,flow.transport);
   draw();
  }
  state.playing=flow.playing;
 }

 const padClockLimitMs=4000;
 const recentRoundTrips=[];
 function frame(now){
  if(live&&sample?.playing){
   const elapsed=Math.max(0,Math.min(padClockLimitMs,now-sample.received)/1000);
   const target=Math.max(state.preRollStart,Math.min(state.duration,sample.position+(elapsed+(sample.renderAge||0))*sample.rate));
   state.position=padFlowPosition(target,sample,now);
   const slider=$('position');
   if(sample.sliderPosition!==null&&!slider.matches(':active')&&!inFlight.has(slider)){
    const target=Math.min(Number(slider.max),sample.sliderPosition+elapsed*sample.rate);
    slider.value=String(Math.min(Number(slider.max),followProgressClock(target,true,sample.rate,sample.transport,now)));
    progress();
   }
   draw(now);padReport.frame(state.position,state.preRollStart);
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
  clearFlow('offline');
 }

 let syncStartedAt=null;
 let playingSong=null;
 async function poll(){
  const pollStarted=performance.now();
  let pollDelay=160;
  try{
   const sent=performance.now();
   const response=await fetch('/player79/state',{cache:'no-store'});
   if(response.status===401||response.status===403){waiting();return}
   if(!response.ok)throw Error();
   const arrived=performance.now();
   const data=await response.json();
   // A queued request can spend most of its round trip waiting to be sent.
   // Use the fastest recent trip for transit and the server's measured sample age.
   recentRoundTrips.push(arrived-sent);
   if(recentRoundTrips.length>24)recentRoundTrips.shift();
   const transit=Math.min(100,Math.min(...recentRoundTrips)/2);
   data.received=arrived-Math.min(padClockLimitMs,Math.max(0,data.age||0)*1000+transit);
   if(!data.controls||!data.flow){waiting();return}
   live=true;
   transport.inert=false;
   for(const [id,value] of Object.entries(data.text))$(id).textContent=value;
   $('remoteQueue').textContent=data.queue;
   paintControls(data);
   const flow=data.flow;
   padReport.reply(flow.id,flow.playing,flow.position,flow.bpm,flow);
   if(flow.playing && flow.id){
    if(playingSong!==flow.id)syncStartedAt=pollStarted;
    playingSong=flow.id;
    const elapsed=pollStarted-syncStartedAt;
    if(elapsed<11000)pollDelay=elapsed<1000?100:500;
   }else{
    playingSong=null;
   }
   if(flow.id){
    $('bpmValue').textContent=flow.bpm+' BPM';
    $('keyValue').textContent=flow.keyLabel;
   }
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
   }else if(flow.id)applyFlow(data);
   else clearFlow(flow.arrangement);
  }catch{
   if(!live||!sample?.playing||performance.now()-sample.received>=padClockLimitMs)waiting();
  }
  finally{setTimeout(poll,pollDelay===160?160:Math.max(0,pollDelay-(performance.now()-pollStarted)))}
 }
 waiting();
 void poll();
})();
