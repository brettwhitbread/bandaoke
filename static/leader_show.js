(()=>{
'use strict';
if(isPadDisplay)return;
const get=id=>document.getElementById(id),say=s=>{get('showNotice').textContent=s};
const setText=(el,value)=>{if(el.textContent!==value)el.textContent=value};
if(get('mode'))get('mode').textContent='Band Leader · MC queue';
const footer=document.querySelector('.card footer');
if(footer)footer.textContent=footer.textContent.replace('MC transport is not connected.','Show transport follows MC’s on-stage selection.');
const queue=document.createElement('section');queue.className='card';
queue.innerHTML='<strong>Next four songs</strong><div aria-live="polite"></div>';
document.body.append(queue);
// Audio loops use a single decoded buffer. Video-only intros retain media playback.
function createIntroPlayer(){
 const media=document.createElement('audio');
 media.loop=true;
 let context,gain,source,decoded,request,pending,outputPan95;
 let panValue95=0;
 let url='',buffered=true,offset=0,started=0,generation=0,sink='';
 let sharedId='',sqActive=false,sqRequested=false,sqDuration=0,sqStarted=0;
 let sqQueue=Promise.resolve();
 let sqSentGain=-1,sqSentAt=0,sqLevelPending=false;
 const sqSelected=()=>Boolean(sharedId)&&get('nativeOutput').value==='sq';
 const volume=()=>media.muted?0:media.volume;
 const sqCommand=payload=>{
  const result=sqQueue.then(()=>nativeCall(payload));
  sqQueue=result.catch(()=>{});
  return result;
 };
 // Keep the SQ loop alive even when no karaoke song owns the native stream.
 const sqHeartbeat=setInterval(()=>{
  if(!sqActive||sqLevelPending)return;
  const gain=volume(),now=performance.now();
  if(gain===sqSentGain&&now-sqSentAt<1000)return;
  const ticket=generation;
  sqLevelPending=true;
  sqCommand({action:'intro-level',gain}).then(()=>{
   if(ticket===generation){sqSentGain=gain;sqSentAt=now}
  }).catch(error=>{
   if(ticket===generation){pause();say('Intro audio: '+error.message)}
  }).finally(()=>{sqLevelPending=false});
 },40);
 window.addEventListener('pagehide',()=>{
  clearInterval(sqHeartbeat);
  if(!sqRequested)return;
  fetch('/api/band-leader/native',{method:'POST',keepalive:true,
   headers:{'Content-Type':'application/json'},
   body:JSON.stringify({action:'intro-stop',owner:nativeOwner})}).catch(()=>{});
 });
 function graph(){
  if(!context){
   context=new AudioContext();
   gain=context.createGain();
   outputPan95=context.createStereoPanner();
   gain.channelCount=1;
   gain.channelCountMode='explicit';
   gain.connect(outputPan95).connect(context.destination);
   outputPan95.pan.value=panValue95;
   updateGain();
  }
  return context;
 }
 function updateGain(){
  if(gain)gain.gain.value=media.muted?0:media.volume;
 }
 function position(){
  if(sqActive)return (offset+(performance.now()-sqStarted)/1000)%sqDuration;
  if(sqSelected())return offset;
  if(!buffered)return media.currentTime;
  return source?(offset+context.currentTime-started)%source.buffer.duration:offset;
 }
 function pause(){
  generation++;
  pending=null;
  if(sqRequested){
   offset=position();sqActive=sqRequested=false;
   sqCommand({action:'intro-stop'}).catch(()=>{});
   player.onpause?.();
   return;
  }
  if(!buffered){media.pause();return}
  if(!source)return;
  offset=position();
  source.stop();
  source.disconnect();
  source=null;
  player.onpause?.();
 }
 function loadBuffer(){
  if(!decoded){
   request=new AbortController();
   const signal=request.signal;
   decoded=fetch(url,{signal}).then(response=>{
    if(!response.ok)throw Error('Intro audio HTTP '+response.status);
    return response.arrayBuffer();
   }).then(bytes=>context.decodeAudioData(bytes)).catch(error=>{
    if(!signal.aborted)decoded=null;
    throw error;
   });
  }
  return decoded;
 }
 function setFile(next,useBuffer,id=''){
  pause();
  request?.abort();
  decoded=null;request=null;offset=0;
  media.removeAttribute('src');
  media.load();
  url=next;buffered=useBuffer;sharedId=id;
  if(next&&!buffered)media.src=next;
 }
 async function start(ticket){
  const ctx=graph();
  const [,buffer]=await Promise.all([ctx.resume(),loadBuffer()]);
  if(ticket!==generation)throw new DOMException('Intro changed','AbortError');
  if(sink&&ctx.sinkId!==sink)await ctx.setSinkId(sink);
  if(ticket!==generation)throw new DOMException('Intro changed','AbortError');
  const node=ctx.createBufferSource();
  node.buffer=buffer;
  node.loop=true;
  node.connect(gain);
  offset%=buffer.duration;
  started=ctx.currentTime;
  node.start(0,offset);
  source=node;
  player.onplay?.();
 }
 async function startSQ(ticket,reroute=false){
  const gain=volume();
  sqRequested=true;
  try{
   const result=await sqCommand({action:'intro-start',id:sharedId,position:position(),gain,reroute});
   if(ticket!==generation)throw new DOMException('Intro changed','AbortError');
   offset=result.position;sqDuration=result.duration;sqStarted=performance.now();
   sqSentGain=gain;sqSentAt=sqStarted;sqActive=true;
   player.onplay?.();
  }catch(error){
   if(ticket===generation)pause();
   throw error;
  }
 }
 const player={
  setFile,
  async rerouteSQ(){if(sqActive)await startSQ(generation,true)},
  setPan95(mode){
   panValue95=mode==='L'?-1:mode==='R'?1:0;
   if(outputPan95)outputPan95.pan.value=panValue95;
  },
  clear(){setFile('',true)},
  unlock(){if(buffered)graph().resume().catch(()=>{})},
  get bufferedAudio(){return sqSelected()||buffered},
  get paused(){return sqActive?false:sqSelected()?true:buffered?!source:media.paused},
  get currentTime(){return position()},
  set currentTime(value){
   if(sqSelected()){
    const running=sqActive;
    pause();offset=value;
    if(running)this.play().catch(error=>say(error.message));
    return;
   }
   if(!buffered){media.currentTime=value;return}
   const running=!!source;
   pause();offset=value;
   if(running)this.play().catch(error=>say(error.message));
  },
  get volume(){return media.volume},
  set volume(value){media.volume=value;updateGain()},
  set muted(value){media.muted=value;updateGain()},
  get sinkId(){return sink},
  async setSinkId(id){
   if(media.setSinkId)await media.setSinkId(id);
   if(context?.setSinkId)await context.setSinkId(id);
   sink=id;
  },
  pause,
  play(){
   if(sqSelected()){
    if(sqActive)return Promise.resolve();
    if(!pending){
     const ticket=generation;
     pending=startSQ(ticket).finally(()=>{if(ticket===generation)pending=null});
    }
    return pending;
   }
   if(get('nativeOutput').value==='sq' && !sharedId)
    return Promise.reject(Error('Import this intro into Song Manager and assign an SQ USB output.'));
   if(!buffered)return media.play();
   if(source)return Promise.resolve();
   if(!pending){
    const ticket=generation;
    pending=start(ticket).finally(()=>{if(ticket===generation)pending=null});
   }
   return pending;
  }
 };
 media.onplay=()=>{if(!buffered)player.onplay?.()};
 media.onpause=()=>{if(!buffered)player.onpause?.()};
 return player;
}

const intro=createIntroPlayer();
get('nativeOutput').addEventListener('change',()=>intro.pause());
let introURL='',introName='',introRead=0,dbPromise;
function mediaDB(){
 return dbPromise||(dbPromise=new Promise((resolve,reject)=>{
  const req=indexedDB.open('bandaoke-show-intro',1);
  req.onupgradeneeded=()=>req.result.createObjectStore('media');
  req.onsuccess=()=>resolve(req.result);req.onerror=()=>reject(req.error);
 }));
}
function useIntro(file){
 intro.pause();if(introURL)URL.revokeObjectURL(introURL);
 introVisual=String(file.type).startsWith('video/');introURL=URL.createObjectURL(file);intro.setFile(introURL,!introVisual);introName=file.name;
 get('showIntroName').textContent=introName;render();
}
const queueKeys=new Map();
let performer=null,waiting=[],fresh=false,owned=null,busy=false,version=0,stopped=false;
let videoWin,flowWin,mirror,stageURL='',introVisual=false,stageTitle='',stageArtist='';
let obsSequence=Promise.resolve();
let introHold=null;
function startIntroHold(entry, startPosition){
 if(introHold?.entry===(entry?.id??manualId) && introHold.song===state.pkg?.id) return;
 introHold={
  entry:entry?.id??manualId,
  song:state.pkg?.id,
  end:startPosition+4*60/state.baseBpm,
  caption:[entry?(stageTitle||entry.song):state.pkg?.title,entry?stageArtist:state.pkg?.artist,entry?.singer||performer?.singer||''].join('\n'),
  finished:false
 };
}
function currentIntroHold(){
 if(!introHold||introHold.entry!==(manualId||performer?.id)||introHold.song!==state.pkg?.id)return null;
 if(!introHold.finished&&state.playing&&masterPosition()>=introHold.end){
  introHold.finished=true;
  scene('Song');
 }
 return introHold.finished?null:introHold;
}
function scene(name){
 obsSequence=obsSequence.then(async()=>{
  const config=await fetch('/api/obs/auto-scenes',{cache:'no-store'});
  if(!config.ok)throw Error('Cannot read OBS scene setting');
  const flag=(await config.json()).enabled;
  if(!flag){
   const response=await fetch('/api/operator/direct-output',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({selected:name})});
   if(!response.ok)throw Error('Could not select '+name+' output');
   return;
  }
  if(name==='Intro')name='Song';
  const r=await fetch('/api/obs/scene',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({scene:name})});
  if(!r.ok)throw Error('OBS scene switch failed: '+name);
 }).catch(e=>say(e.message));
}
let owner=false,ack='',ackResult='',lastEntry=null,mediaKey='';
const ownerId=nativeOwner;
window.unlockShowAudio=()=>{
 intro.unlock();
 if(!nativeMode)audioCtx().resume().catch(()=>{});
};
let introChannelId='',fadeGain=1;
let activeIntroTrim95=1;
function applyIntroLevel95(){intro.volume=Math.max(0,Math.min(1,liveChannels.introGain(introChannelId)*fadeGain*activeIntroTrim95));}
intro.volume=.15;
window.refreshIntroMix=applyIntroLevel95;
let introFade=0,introFadingOut=false,introFadingIn=false;
function fadeIntro(target, stop=false, rewind=stop){
 const revision=++introFade,start=performance.now(),from=fadeGain;
 introFadingOut=stop;introFadingIn=target===1;
 return new Promise(resolve=>{
 function tick(){
  if(revision!==introFade){resolve();return}
  const ratio=Math.min(1,(performance.now()-start)/200);
  fadeGain=from+(target-from)*ratio;applyIntroLevel95();
  if(ratio<1){setTimeout(tick,16);return}
  introFadingOut=introFadingIn=false;
  if(stop){intro.pause();if(rewind)intro.currentTime=0}
  resolve();
 }
 tick();
 });
}
let songIntroFade=null;
function pollSongIntroFade(){
 const fade=songIntroFade;
 if(!fade)return;
 if(fade.song!==state.pkg?.id||intro.paused||fade.revision!==introFade){
  songIntroFade=null;
  if(fade.revision===introFade)introFadingOut=false;
  return;
 }
 if(!state.playing)return;
 const position=nativeMode?state.position:masterPosition();
 if(position<fade.start)return;
 if(!fade.started){
  fade.started=true;
  fade.from=fadeGain;
  introFadingOut=true;
  introFadingIn=false;
  fade.revision=++introFade;
 }
 const fraction=Math.max(fade.progress,Math.min(1,(position-fade.start)/fade.span));
 fade.progress=fraction;
 fadeGain=fade.from*(1-fraction);
 applyIntroLevel95();
 if(fraction===1){
  songIntroFade=null;
  introFadingOut=false;
  intro.pause();
  intro.currentTime=0;
 }
}
function armSongIntroFade(position){
 if(intro.paused||songIntroFade?.song===state.pkg?.id)return;
 const timing=state.timing;
 const deadline=timing?timing.beatTime(timing.beatAtBar(-1)):0;
 if(position>=deadline){
  stopIntroImmediately();
  intro.currentTime=0;
  return;
 }
 songIntroFade={song:state.pkg?.id,start:position,span:deadline-position,started:false,
  progress:0,revision:introFade};
}
function pauseIntro(){
 if(!intro.paused&&!introFadingOut)return fadeIntro(0,true,false);
}
function stopIntroImmediately(){
 ++introFade;introFadingOut=introFadingIn=false;intro.pause();
}
async function resumeIntro(restart=false,advance=false){
 if(restoringTransport||window.rejoinedPerformance?.performed)return;
 if(!introURL){
  await refreshShared();
  if(state.playing)return;
 }
 if(advance&&sharedMedia.length)selectShared(true);
 if(!introURL){say('Choose the show intro loop in Song Manager.');return}
 ++introFade;introFadingOut=false;
 if(restart)intro.currentTime=0;
 if(restart||intro.paused){fadeGain=0;intro.volume=0}
 try{await intro.play();if(!state.playing)fadeIntro(1)}
 catch(error){if(error.name!=='AbortError')say('Intro audio: '+error.message)}
}
let introForCompleted=null;
let playedForIntro=null;
function betweenSingers(entryId){
 if(entryId!=null&&introForCompleted===entryId)return;
 introForCompleted=entryId;
 scene('Queue');
 const advance=playedForIntro!==null&&playedForIntro.entryId===entryId;
 if(advance)playedForIntro=null;
 if(advance||intro.paused)void resumeIntro(advance,advance);
}
window.showSongEnded=async()=>{
 if(!owner&&!manualId)return;
 const entryId=manualId?null:owned?.id;
 if(!manualId&&entryId==null)return;
 manualStarted=false;owned=null;stopped=false;
 betweenSingers(entryId);
 try{
  await get('reset').onclick();
  if(entryId!=null){
   const response=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({action:'complete',expected_entry_id:entryId})});
   if(!response.ok){
    const current=await readMC();
    if(current.performing[0]?.id===entryId)throw Error('Use Song Completed in MC Control to clear the singer.');
   }
   await refreshQueue();
  }
 }catch(error){say(error.message)}
 render();
};
function stageMedia(entry){
 const id=identify(entry,state.catalog),song=state.catalog.find(item=>String(item.id)===id);
 stageTitle=song?.title||entry?.song||'';
 stageArtist=song?.artist||'';
}
function identify(entry,catalog){
 if(!entry)return null;
 const norm=s=>String(s||'').normalize('NFKC').toLowerCase().replace(/[^\p{L}\p{N}]+/gu,' ').trim();
 const query=norm(entry.song),parts=String(entry.song||'').split(/\s+[-–—|]\s+/);
 const matches=catalog.filter(s=>norm(s.title)===query||
  s.artist&&[s.title+' '+s.artist,s.artist+' '+s.title].some(k=>norm(k)===query));
 if(matches.length===1)return String(matches[0].id);
 if(!matches.length&&parts.length===2){
  const candidates=catalog.filter(s=>!s.artist&&norm(s.title)===norm(parts[0]));
  if(candidates.length===1)return String(candidates[0].id);
 }
 return null;
}
let manualId='',manualStarted=false,catalogRef=null,leaseStatus='unknown';
let preparedStage=null,preparingStage=null,failedStage=null;
window.invalidateStagePreparation=()=>{preparedStage=null;failedStage=null};

window.transportEntry=()=>manualId?null:performer?.id??null;
function stageAudioReady(){
 return nativeMode ? nativeStageReady() : Boolean(previewBuffer && (!mixInfo || (previewKey===state.key && previewRate===previewTempo())));
}
function stageReady(entry,id){
 return Boolean(preparedStage && entry && preparedStage.entry===entry.id && preparedStage.song===id
  && preparedStage.generation===state.loading && String(state.pkg?.id)===id && get('song').value===id
  && !window.songLoads && !nativeEnablePending && stageAudioReady());
}
function stageStatus(){
 if(!owner||!fresh||!performer||manualId)return '';
 if(state.playing||owned?.id===performer.id&&stageAudioReady())return 'active';
 const id=identify(performer,state.catalog);
 if(!id)return state.catalog.length?'unavailable':'loading';
 if(stageReady(performer,id))return 'ready';
 if(failedStage?.key===JSON.stringify([performer.id,id])&&!preparingStage)return 'failed';
 return 'loading';
}
function prepareStageSong(entry,id){
 if(!owner||manualId||busy||state.playing||!entry||!id||window.songLoads||nativeEnablePending||stageReady(entry,id))return;
 const sameArrangement=String(state.pkg?.id)===id&&get('song').value===id;
 const recovering=sameArrangement&&(owned?.id===entry.id||
  preparedStage?.entry===entry.id&&preparedStage.song===id&&preparedStage.generation===state.loading);
 if(owned&&(!recovering||stageAudioReady()))return;
 // A delayed status check can catch up before the service actually expires.
 if(recovering&&nativeMode&&nativeLoaded)return;
 const key=JSON.stringify([entry.id,id]);
 if(failedStage?.key===key&&performance.now()<failedStage.retryAt)return;
 preparingStage=key;
 void handle(async()=>{
  try{
   if(!recovering){
    get('song').value=id;
    if(!await loadSong()||String(state.pkg?.id)!==id)throw Error('The on-stage arrangement could not be loaded.');
   }
   const generation=state.loading;
   if(performer?.id!==entry.id||identify(performer,state.catalog)!==id||!owner)return;
   if(nativeMode)await nativeLoad();
   else if(!stageAudioReady())await loadMix(state.key);
   if(generation!==state.loading||get('song').value!==id||performer?.id!==entry.id||identify(performer,state.catalog)!==id||!owner)return;
   if(!stageAudioReady())throw Error('The on-stage audio could not be prepared.');
   const videoURL=outputVideoURL(id,mediaRecord());
   say('Checking karaoke video');
   await checkCurrentOutputVideo();
   if(!owner||performer?.id!==entry.id||generation!==state.loading||get('song').value!==id)return;
   preparedStage={entry:entry.id,song:id,generation,videoURL};
   say('Ready to start '+entry.song);
   failedStage=null;
  }catch(error){
   failedStage={key,retryAt:performance.now()+3000};
   throw error;
  }finally{preparingStage=null}
 });
}
function refreshPicker(){
 const pick=get('manualSong');
 if(catalogRef!==state.catalog){
  const selected=pick.value;catalogRef=state.catalog;
  pick.replaceChildren(...state.catalog.map(s=>new Option(s.title+(s.artist?' · '+s.artist:''),s.id)));
  const preferred=[selected,get('song').value].find(id=>state.catalog.some(s=>String(s.id)===id));
  if(preferred)pick.value=preferred;
 }
 pick.disabled=state.playing||transportPending||busy;
 get('manualLoad').disabled=state.playing||busy||transportPending||!pick.value||leaseStatus==='other';
 get('followMC').disabled=pick.disabled;
 get('followMC').hidden=!manualId;
}
get('manualLoad').onclick=()=>handle(async()=>{
 const id=get('manualSong').value;
 if(state.playing||transportPending||!id||leaseStatus==='other')return;
 await get('reset').onclick();owned=null;manualStarted=false;manualId='';
 get('song').value=id;await loadSong();
 if(String(state.pkg?.id)!==id||(!nativeMode&&!previewBuffer))throw Error('The selected arrangement could not be loaded. Check the audio status.');
 manualId=id;stopped=false;say('Loaded '+state.pkg.title+' for manual playback');void warmVideos();
});
get('followMC').onclick=()=>handle(async()=>{
 if(state.playing||transportPending)return;
 await get('reset').onclick();manualId='';manualStarted=false;owned=null;say('Following the MC queue');await refreshQueue();
});
function render(){
 refreshPicker();liveChannels.refresh();
 const atStart=Math.abs(state.position-state.preRollStart)<.0011;
 const target=identify(performer,state.catalog),same=owned&&performer?.id===owned.id;
 get('showCurrent').textContent=!fresh?'MC queue offline':performer?performer.singer+' · '+performer.song:'Waiting for MC to put a singer on stage';
 setText(get('showStart'),state.playing?'Pause song':same&&!atStart?'Resume song':!performer?'Start song · waiting for MC':'Start song');
 get('showStart').disabled=busy||!owner||transportPending||(!state.playing&&(!fresh||!target||(owned?!(same&&stageAudioReady()):!stageReady(performer,target))));
 get('showZero').disabled=state.playing||busy||!state.pkg||transportPending;
 get('showFinish').disabled=state.playing||transportPending||busy||!fresh||!performer||!owner;
 get('showIntro').disabled=busy||state.playing||!!owned||!introURL;
 get('showIntro').textContent=intro.paused?'Play intro':'Pause intro';
 get('showAudioMs').disabled=false;
 get('showRoute').textContent='';
 const list=waiting.slice(0,4).map(e=>[e.song,queueKeys.get(identify(e,state.catalog))?.label,e.singer].filter(Boolean).join(' · ')).join('　 |　 ');
 setText(queue.lastElementChild,fresh?(list||'No songs waiting'):'Queue unavailable');
 if(fresh&&performer&&!target&&!state.playing)get('showStart').textContent='No unique saved song match';
 if(manualId){
  get('showCurrent').textContent='Manually loaded · '+(state.pkg?.title||'');
  setText(get('showStart'),state.playing?'Pause song':manualStarted&&!atStart?'Resume song':'Start song');
  get('showStart').disabled=busy||transportPending||leaseStatus==='other'||String(state.pkg?.id)!==manualId;
  get('showFinish').disabled=true;
 }
 const loading=Boolean(window.songLoads||nativeEnablePending||preparingStage||stageStatus()==='loading'||(manualId&&!state.playing&&transportPending));
 get('showStart').setAttribute('aria-busy',String(loading));
 get('showStart').classList.toggle('loading-pulse',loading);if(loading){setText(get('showStart'),'LOADING....');get('showStart').disabled=true}
 if(loading){
  for(const id of ['manualSong','manualLoad','followMC','showStart','showZero','showFinish'])get(id).disabled=true;
 }
 get('showFinish').classList.toggle('ready-to-complete',Boolean(same&&!state.playing&&!manualId));
 get('reset').disabled=busy||transportPending||!state.pkg;

}
function upcomingKeyIds(){
 return new Set(waiting.slice(0,4).map(entry=>identify(entry,state.catalog)).filter(Boolean));
}
function pruneQueueKeys(ids){
 for(const id of queueKeys.keys()){
  if(!ids.has(id))queueKeys.delete(id);
 }
}
async function refreshKeys(){
 const ids=upcomingKeyIds();
 pruneQueueKeys(ids);
 for(const id of ids){
  const cached=queueKeys.get(id);
  if(id===state.pkg?.id){queueKeys.set(id,{label:keyName(state.key),until:Date.now()+15000});continue}
  if(cached?.until>Date.now())continue;
  queueKeys.set(id,{...cached,until:Date.now()+60000});
  try{
   const q='?id='+encodeURIComponent(id);
   const getJSON=async url=>{const r=await fetch(url+q,{cache:'no-store'});if(!r.ok)throw Error();return r.json()};
   const pkg=await getJSON('/api/song-packages/song');
   const project=prepOf(pkg),root=scoreKey(pkg,project),offset=project.songKey?0:(Number(pkg.source_to_stems_semitones)||0);
   const saved=await getJSON('/api/band-leader/settings'), delta=offset+(Number(saved.settings?.key_semitones)||0);
   const label=root?(delta?transposedChord(root,delta):root):'';
   if(upcomingKeyIds().has(id))queueKeys.set(id,{root,offset,label,until:Date.now()+60000});
  }catch{/* A queue song can lack a prepared arrangement. */}
 }
}
async function readMC(){
 const controller=new AbortController();
 const timer=setTimeout(()=>controller.abort(),6000);
 try{
  const r=await fetch('/api/lineup',{cache:'no-store',credentials:'same-origin',signal:controller.signal});
  if(!r.ok)throw Error('MC queue HTTP '+r.status);
  return await r.json();
 }finally{clearTimeout(timer)}
}
const upcomingMediaRecords=new Map();
function upcomingVideoIds(){
 return new Set(waiting.slice(0,3).map(entry=>identify(entry,state.catalog)).filter(Boolean));
}
function activeVideoId(){
 return manualId || identify(performer,state.catalog);
}
let warmingVideos=false,videosPending=false,preloadSignature='';
async function warmVideos(){
 if(document.hidden||!window.caches)return;
 if(warmingVideos){videosPending=true;return}
 warmingVideos=true;
 try{
  const cache=await caches.open('bandaoke-upcoming-v33');
  const ids=upcomingVideoIds();
  const keep=new Set(ids);
  const active=activeVideoId();
  if(active)keep.add(active);
  for(const id of upcomingMediaRecords.keys())if(!ids.has(id))upcomingMediaRecords.delete(id);
  for(const request of await cache.keys()){
   if(!keep.has(new URL(request.url).searchParams.get('id')))await cache.delete(request);
  }
  for(const id of new Set([...(active?[active]:[]),...ids])){
   const current=String(state.pkg?.id)===String(id);
   let record=current?mediaRecord():upcomingMediaRecords.get(id);
   if(!current&&!upcomingMediaRecords.has(id)){
    const metadata=await fetch('/api/song-packages/song?id='+encodeURIComponent(id));
    if(!metadata.ok)continue;
    const pkg=await metadata.json();
    record=mediaRecord(pkg,prepOf(pkg))||null;
    upcomingMediaRecords.set(id,record);
   }
   if(!record)continue;
   const url=outputVideoURL(id,record);
   if(await cache.match(url))continue;
   const response=await fetch(url,{priority:'low'});
   if(response.status===200 && (id===activeVideoId() || upcomingVideoIds().has(id))){
    await cache.put(url,response);
   }else if(response.body){
    await response.body.cancel();
   }
  }
 }catch(error){console.warn('Upcoming video preload:',error.message)}
 finally{warmingVideos=false;if(videosPending){videosPending=false;void warmVideos()}}
}
async function refreshQueue(forceDisplay=false, useStream=false){
 if(restoringTransport)return;
 const seq=++version;
 try{const d=(useStream && window.bandaokeLineup70?.()) || await readMC();if(seq!==version)return;
 performer=d.performing[0]||null;waiting=d.waiting;fresh=true;
 const rejoined=window.rejoinedPerformance;
 if(rejoined){
  window.rejoinedPerformance=null;
  if(rejoined.performed){
   if(performer&&performer.id===rejoined.entry_id){
    owned=performer;lastEntry=performer.id;playedForIntro={entryId:performer.id};
    preparedStage={entry:performer.id,song:String(rejoined.song_id),generation:state.loading};
   }else{manualId=String(rejoined.song_id);manualStarted=true;playedForIntro={entryId:null}}
   scene('Song');
   if(!rejoined.playing&&rejoined.position>=rejoined.duration&&owner){
    await window.showSongEnded();return;
   }
  }
 }
 pruneQueueKeys(upcomingKeyIds());
 const signature=JSON.stringify([activeVideoId(), ...upcomingVideoIds()]);
 if(owner&&signature!==preloadSignature){preloadSignature=signature;void warmVideos();}
 if(lastEntry!==performer?.id){
  say('');
  window.invalidateStagePreparation();
  stopped=false;
  if(lastEntry!=null&&owned&&owned.id!==performer?.id&&owner){await get('reset').onclick();owned=null}
  if(!manualId&&owner){
   if(lastEntry!=null)betweenSingers(lastEntry);
   else if(!performer)scene('Queue');
   if(performer){
    if(intro.paused)void resumeIntro();
    if(introForCompleted===performer.id)introForCompleted=null;
    scene('Intro');
   }
  }
  lastEntry=performer?.id;
 }else if(forceDisplay&&!manualId){
  scene(currentIntroHold()?'Intro':owned?'Song':performer?'Intro':'Queue');
 }
 if(owned&&owned.id!==performer?.id&&!state.playing&&!busy){owned=null;stopped=false}
 const key=[performer?.id,identify(performer,state.catalog)].join('/');if(key!==mediaKey){mediaKey=key;stageMedia(performer)}
 prepareStageSong(performer,identify(performer,state.catalog));
 }catch{if(seq===version)fresh=false}
 render();
}
async function handle(fn){
 if(busy)return;busy=true;
 try{render();await fn()}catch(e){say(e.message)}finally{busy=false;render()}
}
get('showIntro').onclick=()=>handle(async()=>{if(intro.paused)await resumeIntro();else await pauseIntro()});
get('showStart').onclick=()=>{
 if(!state.playing)window.leaderStartClickAt=performance.now();
 if(!state.playing){
 audioCtx().resume().catch(()=>{});
 // Give the intro media element a playback gesture for the later automatic transition.
 if(intro.bufferedAudio)intro.unlock();
 else if(introURL&&intro.paused&&navigator.userActivation?.isActive){
  intro.volume=0;
  intro.play().then(()=>{if(intro.volume===0&&!introFadingIn&&!introFadingOut)intro.pause()}).catch(()=>{});
 }
 }return handle(async()=>{
 if(state.playing){await get('toggle').onclick();return}
 if(manualId){
  if(String(state.pkg?.id)!==manualId||leaseStatus==='other')return;
  await checkCurrentOutputVideo();
  const manualStartPosition=state.position;
  await get('toggle').onclick();manualStarted=state.playing;
  if(state.playing){
   playedForIntro={entryId:null};
   armSongIntroFade(manualStartPosition);
  }
  if(state.playing)startIntroHold(null,manualStartPosition);
  return;
 }
 const entry=performer,id=identify(entry,state.catalog);
 if(!entry||!id)throw Error('Select a prepared song in the MC queue.');
 const resuming=owned?.id===entry.id&&String(state.pkg?.id)===id&&stageAudioReady();
 if(!resuming&&!stageReady(entry,id))throw Error('Wait for the on-stage song to finish loading.');
 if(preparedStage?.videoURL!==outputVideoURL(id,mediaRecord()))await checkCurrentOutputVideo();
 say('Checking on-stage singer');
 const check=await readMC();
 if(!owner||performer?.id!==entry.id||String(state.pkg?.id)!==id||(!resuming&&!stageReady(entry,id)))throw Error('On-stage song changed during Start.');
 if(check.performing[0]?.id!==entry.id||check.performing[0]?.song!==entry.song)throw Error('MC changed the performer. Check the queue.');
 const startPosition=state.position;
 say('Starting '+entry.song);
 await get('toggle').onclick(undefined,true);
 if(state.playing){playedForIntro={entryId:entry.id};armSongIntroFade(startPosition);owned=entry;stopped=false;startIntroHold(entry,startPosition);say('Playing '+entry.song)}else {
  say('Song start failed: '+(get('status').textContent||'Audio transport unavailable'));
  if(intro.paused)void resumeIntro();
 }
})};
get('showZero').onclick=()=>handle(async()=>{if(state.playing||transportPending)return;await get('reset').onclick();owned=null;stopped=true;say('Returned to 0:00')});
get('showFinish').onclick=()=>handle(async()=>{
 const entry=performer;if(state.playing||transportPending||!fresh||!entry||!owner||manualId)return;
 const r=await fetch('/api/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'complete',expected_entry_id:entry.id})});
 if(!r.ok)throw Error((await r.json()).error||'Could not complete performance');
 owned=null;stopped=false;await get('reset').onclick();await refreshQueue();
});
let delaySending=false,delayDirty=false;
async function queueDelay(){
 delayDirty=true;if(delaySending)return;delaySending=true;
 try{
  while(delayDirty&&nativeMode&&nativeStarted&&state.playing){
   delayDirty=false;
   const value=Number(get('showAudioMs').value);
   try{await nativeCall({action:'live-delay',song_id:state.pkg.id,delay_ms:value})}
   catch(e){say('Audio delay change failed: '+e.message);break}
  }
 }finally{delaySending=false}
}
const sliders=['showAudioMs','showVideoMs','showFlowMs'];
for(const id of sliders){
 const input=get(id),apply=()=>{
  input.nextElementSibling.textContent=input.value+' ms';
  if(id==='showAudioMs'){
   if(window.showDelayNode)window.showDelayNode.delayTime.setTargetAtTime(Number(input.value)/1000,window.showDelayNode.context.currentTime,.012);
   if(nativeMode&&nativeStarted&&state.playing)queueDelay();
  }
 };
 const fallback={showAudioMs:0,showVideoMs:0,showFlowMs:0}[id];
 let value=fallback;
 try{const saved=localStorage.getItem('leader-show-'+id);if(saved!==null&&saved!==''&&Number.isFinite(Number(saved)))value=Number(saved)}catch{}
 input.value=value;apply();
 input.oninput=apply;input.onchange=()=>{try{localStorage.setItem('leader-show-'+id,input.value)}catch{}};
}
get('reset').addEventListener('click',()=>{manualStarted=false;introHold=null});
window.leaderAudioOut=ctx=>{
 if(!window.showDelayNode){window.showDelayNode=ctx.createDelay(1);window.songOutputGain=ctx.createGain();
  window.showDelayNode.connect(window.songOutputGain).connect(ctx.destination)}
 window.showDelayNode.delayTime.value=Number(get('showAudioMs').value)/1000;
 return window.showDelayNode;
};
window.clearLeaderAudio=()=>{window.showDelayNode?.disconnect();window.showDelayNode=null;
 window.songOutputGain?.disconnect();window.songOutputGain=null};
window.fadeSongOutput=async()=>{
 const node=window.songOutputGain;
 if(!node||node.context.state!=='running')return;
 const now=node.context.currentTime;
 node.gain.setValueAtTime(node.gain.value,now);
 node.gain.linearRampToValueAtTime(0,now+.2);
 await new Promise(resolve=>setTimeout(resolve,200));
};
function masterPosition(){
 if(!nativeMode&&state.playing&&previewSource)return previewPosition(performance.now());
 if(!nativeMode||!nativeStarted||!state.playing)return state.position;
 const lag=Math.min(nativeAppliedDelay,Math.max(0,performance.now()-nativePlayWall))/1000;
 return state.position+lag*state.bpm/state.baseBpm;
}
let pausedFlowPosition = null;
window.leaderFlowPosition = () => {
 if (!state.playing) {
  pausedFlowPosition = {song: state.pkg, revision: nativeTransportRevision, position: state.position};
  return state.position;
 }
 const sameTransport = pausedFlowPosition && pausedFlowPosition.song === state.pkg &&
  pausedFlowPosition.revision === nativeTransportRevision;
 const floor = sameTransport ? pausedFlowPosition.position : state.preRollStart;
 if (nativeMode && nativeStarted) return Math.max(floor, state.position);
 const delay = Number(get('showAudioMs').value) / 1000 * state.bpm / state.baseBpm;
 return Math.max(floor, state.preRollStart, state.position - delay);
};

function output(name){
 const win=window.open('',name.replaceAll(' ','_'),'popup,width=1000,height=600');if(!win)throw Error('Allow the output window to open.');
 win.document.title=name;win.document.body.replaceChildren();win.document.body.style='margin:0;background:black;display:grid;place-items:center;height:100vh';
 window.useBandFrameHost?.(win);win.addEventListener('pagehide',()=>window.useBandFrameHost?.(window),{once:true});return win;
}
function mediaRecord(pkg=state.pkg,prep=state.prep){
 const files=(pkg?.files||[]).filter(f=>f.path.startsWith('video/'));
 const name=prep?.video?.fileName;
 return files.find(f=>f.path.slice(6)===name)||(files.length===1?files[0]:null);
}
function outputVideoURL(id,record){
 if(!id||!record)return '';
 const params=new URLSearchParams({id,path:record.path,output:'1'});
 if(record.sha256)params.set('v',record.sha256);
 return '/api/song-packages/file?'+params;
}
async function checkCurrentOutputVideo(){
 const url=outputVideoURL(state.pkg?.id,mediaRecord());
 if(!url)return;
 const controller=new AbortController();
 const timer=setTimeout(()=>controller.abort(),8000);
 let response;
 try{response=await fetch(url+'&check=1',{cache:'no-store',signal:controller.signal})}
 catch(error){if(controller.signal.aborted)throw Error('Karaoke video readiness check timed out.');throw error}
 finally{clearTimeout(timer)}
 if(!response.ok){
  const details=await response.json().catch(()=>({}));
  throw Error(details.error||'Could not confirm the karaoke video is ready for Song Output.');
 }
}
get('showVideo').onclick=()=>{
 window.unlockShowAudio();
 videoWin=window.open('/song-output?main','Bandaoke_Karaoke','popup,width=1000,height=600');
 if(!videoWin){say('Allow the output window to open.');return}
 videoWin.addEventListener('load',()=>window.useBandFrameHost?.(videoWin),{once:true});
 if(introURL&&!owned&&!state.playing&&intro.paused)resumeIntro();
};
get('showMusician').onclick=()=>handle(async()=>{
 flowWin=output('Bandaoke Musician Flow');mirror=flowWin.document.createElement('canvas');mirror.style='width:100%;height:auto';
 const key=flowWin.document.createElement('strong');
 key.id='wiredFlowKey';
 flowWin.document.body.append(key,mirror);
});
function screens(){
 if(mirror&&!flowWin.closed&&canvas.width&&canvas.height){
  if(mirror.width!==canvas.width||mirror.height!==canvas.height){mirror.width=canvas.width;mirror.height=canvas.height}
  setText(flowWin.document.getElementById('wiredFlowKey'),state.pkg?'Key '+keyName(state.key):'Key —');
  const c=mirror.getContext('2d');c.drawImage(canvas,0,0);
 }
}
get('toggle').addEventListener('click',event=>{
 if(performer){event.preventDefault();event.stopImmediatePropagation();if(!get('showStart').disabled)get('showStart').onclick()}
 else intro.pause();
},true);
get('song').addEventListener('change',()=>{owned=null;stopped=false});
intro.onplay=intro.onpause=render;
async function refreshIntro(){
 const revision=++introRead;
 try{
  const db=await mediaDB();
  const read=db.transaction('media').objectStore('media').get('loop');
  read.onsuccess=()=>{if(read.result&&revision===introRead&&!sharedMedia.length)useIntro(read.result)};
 }catch(e){say('Cannot read the show intro: '+e.message)}
}
window.addEventListener('storage',event=>{
 if(!['intro-media-update','bandaoke-output-channels'].includes(event.key)||!event.newValue)return;
 void refreshShared(event.key==='bandaoke-output-channels');if(!sharedMedia.length)refreshIntro();
});
const mediaEndpoint='/api/operator/intro-media';
let sharedMedia=[],sharedIndex=0,sharedTrack='';
function introSelected(item){return item.selected===undefined||!(item.selected===false||item.selected===0)}
function selectShared(advance=false){
 const loops=sharedMedia.filter(item=>item.kind==='loop'&&introSelected(item));
 const videos=sharedMedia.filter(item=>item.kind==='video'&&introSelected(item));
 const audio=loops.length?loops:videos;
 if(!audio.length){
  stopIntroImmediately();
  if(introURL.startsWith('blob:'))URL.revokeObjectURL(introURL);
  intro.clear();
  sharedTrack=introURL=stageURL=introName='';introVisual=false;
  get('showIntroName').textContent='No intro media selected for rotation';render();return;
 }
 if(advance)sharedIndex++;
 const item=audio[sharedIndex%audio.length];
 const clip=videos.length?videos[sharedIndex%videos.length]:null;
 introChannelId=item.channel||item.default_channel||'';
 activeIntroTrim95=Number(item.trim??100)/100;
 intro.setPan95?.(item.pan||'Mono');
 applyIntroLevel95();
 const url=mediaEndpoint+'/file?id='+encodeURIComponent(item.id);
 if(sharedTrack!==item.id){
  if(introURL.startsWith('blob:'))URL.revokeObjectURL(introURL);
  introURL=url;intro.setFile(url,item.kind==='loop',item.id);sharedTrack=item.id;
 }
 introVisual=!clip&&/\.(mp4|webm|mov|m4v|ogv)$/i.test(item.filename);
 stageURL=clip?mediaEndpoint+'/file?id='+encodeURIComponent(clip.id):'';
 introName=item.name+(clip&&clip.id!==item.id?' Â· '+clip.name:'');
 get('showIntroName').textContent=introName;
 render();
}
let playlistRevision=0;
async function refreshShared(outputChanged=false){
 const revision=++playlistRevision;
 try{
  const response=await fetch(mediaEndpoint,{cache:'no-store'});
  if(!response.ok)throw Error('Intro playlist HTTP '+response.status);
  const items=await response.json();
  if(revision!==playlistRevision)return;
  const previous=sharedMedia.find(item=>item.id===sharedTrack);
  const current=items.find(item=>item.id===sharedTrack);
  const removed=sharedTrack&&!current;
  sharedMedia=items;
  if(removed){
   stopIntroImmediately();intro.clear();
   sharedTrack=introURL=stageURL=introName='';introVisual=false;
   get('showIntroName').textContent='';
  }
  if(stageURL&&!items.some(item=>stageURL===mediaEndpoint+'/file?id='+encodeURIComponent(item.id)))stageURL='';
  const selected=sharedMedia.some(item=>item.id===sharedTrack&&introSelected(item));
  if(sharedTrack&&!selected&&!intro.paused&&!state.playing&&!introFadingOut){
   stopIntroImmediately();selectShared(true);intro.currentTime=0;if(introURL)void resumeIntro();
  }else if(!sharedTrack||(intro.paused&&!introFadingOut)||(!selected&&intro.paused))selectShared();
  else if(current&&selected){
   introChannelId=current.channel||current.default_channel||'';
   activeIntroTrim95=Number(current.trim??100)/100;
   intro.setPan95?.(current.pan||'Mono');
   applyIntroLevel95();
   const route=item=>item?.channel||item?.default_channel||'';
   if(outputChanged||route(previous)!==route(current))await intro.rerouteSQ();
  }
 }catch(error){say(error.message)}
}
refreshShared();
setInterval(refreshShared,5000);

refreshIntro();
setInterval(pollSongIntroFade,25);
setInterval(render,200);
window.copyWiredFlow=screens;
function videoSnapshot(){
 const hold=currentIntroHold();
 const showSong=!hold&&(manualId?manualStarted:!!owned&&owned.id===performer?.id);
 if(showSong){
  const record=mediaRecord(),rate=state.bpm/state.baseBpm;
  const url=outputVideoURL(state.pkg?.id,record);
  const position=masterPosition()-(Number(state.prep?.video?.offset)||0)/1000-Number(get('showVideoMs').value)*rate/1000;
  return {mode:'song',performanceCut:!!introHold?.finished,url,position,rate,playing:state.playing,caption:url?'':[stageTitle||state.pkg?.title||'',stageArtist||state.pkg?.artist||'',performer?.singer||''].join('\n')};
 }
 const holding=!!hold||!manualId&&!!performer&&!owned&&introForCompleted!==performer.id;
 const visual=stageURL||(introVisual?introURL:'');
 const playing=!intro.paused;
 const mode=holding?'holding':playing||intro.currentTime>0?'intro':'idle';
 const caption=hold?hold.caption:holding?[stageTitle||performer.song,stageArtist,performer.singer].join('\n'):mode==='intro'&&!visual?'Show intro':'';
 return {mode,url:mode==='idle'?'':visual,position:intro.currentTime||0,rate:1,playing,caption,fadeIn:introFadingIn};
}
function transportControls(){
 const ready=owner&&!busy&&!transportPending&&!manualId;
 const current=!!performer&&owned?.id===performer.id;
 return {
  stageEntry:performer?.id??null,
  stageSong:performer?.song??'',
  stageStatus:stageStatus(),
  stageDetail:get('showNotice').textContent.slice(0,160),
  'song-play':Boolean(ready&&fresh&&!state.playing&&!get('showStart').disabled&&(
   current&&stageAudioReady()||stageReady(performer,identify(performer,state.catalog)))),
  'song-pause':ready&&current&&state.playing,

  'intro-play':ready&&!!introURL&&!state.playing&&!owned&&intro.paused,
  'intro-pause':ready&&!!introURL&&!intro.paused&&!introFadingOut,
  'intro-stop':ready&&!!introURL&&(!intro.paused||intro.currentTime>0)
 };
}
async function runRemote(cmd){
 if(cmd.action.startsWith('song-')&&(manualId||performer?.id!==cmd.entry))throw Error('MC performer changed or manual playback is selected');
 if(!transportControls()[cmd.action])throw Error('Control unavailable. Check Band Leader.');
 switch(cmd.action){
 case 'song-play':
  await get('showStart').onclick();
  if(!state.playing)throw Error(get('showNotice').textContent||get('status').textContent||'Playback did not start');
  return 'Playing '+performer.song;
 case 'song-pause':
  await get('toggle').onclick();
  if(state.playing)throw Error('Playback is busy. Try again.');
  return 'Song paused';
 case 'intro-play':
  await resumeIntro();
  if(intro.paused)throw Error('Intro playback unavailable');
  return 'Intro playing';
 case 'intro-pause':
  await pauseIntro();
  return 'Intro paused';
 case 'intro-stop':
  stopIntroImmediately();intro.currentTime=0;
  return 'Intro stopped';
 }
}
function flowSnapshot(){
 const snapshot = flowSnapshotBeforeNativeStart();
 snapshot.playing = audibleFlowPlaying();
 snapshot.startAt=window.bandaokeStartAt||0;
 return snapshot;
}
function flowSnapshotBeforeNativeStart(){
  const frame=window.renderedLeaderFlow;
  const usable=frame && frame.song===String(state.pkg?.id??'') && frame.playing===state.playing && Date.now()-frame.at>=0 && Date.now()-frame.at<250;
  return {frameAt:usable?frame.at:Date.now(),transport:nativeTransportRevision,revision:state.pkg?.revision??null,output:videoSnapshot(),controls:transportControls(),queue:queue.lastElementChild.textContent.slice(0,320),song:String(state.pkg?.id??''),position:usable?frame.position:(window.leaderFlowPosition?.()??state.position),playing:state.playing,rate:state.bpm/state.baseBpm,bpm:state.bpm,key:state.key,audio:nativeMode&&nativeStarted?nativeAppliedDelay:Number(get('showAudioMs').value),pad:Number(get('showFlowMs').value)};
}
let lastAnchor=null, lastAnchorSent=0;
async function publishFlow(){
 if(!owner){lastAnchor=null;return}
 const flow=flowSnapshot(), now=performance.now();
 const output={...flow.output};
 const videoPosition=output.position;
 delete output.position;
 const {position,frameAt,...fields}=flow;
 const signature=JSON.stringify({...fields,output});
 if(lastAnchor && lastAnchor.signature===signature){
  if(!flow.playing && !output.playing && position===lastAnchor.position && videoPosition===lastAnchor.videoPosition)return;
  const elapsed=(now-lastAnchorSent)/1000;
  const expected=lastAnchor.position+(flow.playing?elapsed*flow.rate:0);
  const expectedVideo=lastAnchor.videoPosition+(output.playing?elapsed*output.rate:0);
  if(elapsed<.9 && Math.abs(position-expected)<.035 && Math.abs(videoPosition-expectedVideo)<.05)return;
 }
 try{
  const options={method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'flow-update',owner:ownerId,flow,sampledAt:flow.frameAt})};
  const response=window.bandaokePcTimingPost?await window.bandaokePcTimingPost('flow','/api/operator/show-remote',options):await fetch('/api/operator/show-remote',options);
  if(response.ok){lastAnchor={signature,position,videoPosition};lastAnchorSent=now}
 }catch{}
}
let flowBusy=false,flowTimer=0,flowAgain=false;
function wakeFlow(){clearTimeout(flowTimer);if(flowBusy){flowAgain=true;return}void flowUpdates()}
window.addEventListener('bandaoke-flow-transition',wakeFlow);
async function flowUpdates(){
 if(flowBusy)return;
 flowBusy=true;
 try{await publishFlow()}finally{flowBusy=false;flowTimer=setTimeout(flowUpdates,flowAgain?0:state.playing?50:100);flowAgain=false}
}
void flowUpdates();
let executingToken='';
window.showSyncRequest=()=>({ack,result:ackResult,executing:executingToken});
window.acceptShowSync=reply=>{
 const acquired=!owner && reply.owner;
 owner=reply.owner;
 leaseStatus=owner?'here':'other';
 if(!owner)return;
 if(acquired||reply.resync)lastAnchor=null;
 if(acquired&&!manualId)void refreshQueue(true);
 const cmd=reply.command;
 if(!cmd||cmd.token===ack||executingToken||busy)return;
 executingToken=cmd.token;
 void (async()=>{
  try{ackResult=await runRemote(cmd)}
  catch(error){ackResult=error.message}
  finally{ack=cmd.token;executingToken=''}
 })();
};
(async function poll(){await refreshQueue(false,true);setTimeout(poll,document.hidden?3000:1200)})();
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&owner)void warmVideos()});
(async function pollKeys(){if(fresh)await refreshKeys();setTimeout(pollKeys,5000)})();
window.addEventListener('pagehide',()=>{intro.pause();if(introURL.startsWith('blob:'))URL.revokeObjectURL(introURL);videoWin?.close();flowWin?.close()});
})();
// Bandaoke transport V13
// Bandaoke transport V15
// Bandaoke transport V16
// Bandaoke transport V17

// Bandaoke workspace update V23

// Bandaoke workspace update V24

// Bandaoke workspace update V25

<!-- Bandaoke workspace update V28 -->

// Bandaoke workspace update V30

// Bandaoke workspace update V31

// Bandaoke workspace update V32

// Bandaoke workspace update V33

// Bandaoke workspace update V34

// Bandaoke workspace update V35

// Bandaoke workspace update V38

// Bandaoke workspace update V39

// Bandaoke workspace update V43

// Bandaoke workspace update V44

// Bandaoke workspace update V45

// Bandaoke workspace update V46

// Bandaoke workspace update V47

// Bandaoke workspace update V48

// Bandaoke workspace update V49

// Bandaoke workspace update V53

// Bandaoke workspace update V54

// Bandaoke V62 selected intro rotation
// v95-pc-transport-control-v1
