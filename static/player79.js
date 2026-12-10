(() => {
 const ids='manualSong manualLoad followMC showIntro showStart showZero showFinish nativeToggle nativeOutput position showAudioMs showVideoMs showFlowMs showVideo showMusician bpmDown bpmUp keyDown keyUp'.split(' ');
 function controls(){
  const entries=ids.map(id=>[id,document.getElementById(id)]);
  document.querySelectorAll('#liveChannels button:not(.volume-toggle),#liveChannels input').forEach((el,i)=>entries.push(['channel'+i,el]));
  return new Map(entries.filter(([,el])=>el&&!el.hidden));
 }
 function describe(key,el){
  const label=el.getAttribute('aria-label')||el.title||el.textContent.trim()||key;
  const button=el.tagName==='BUTTON';
  const guard=button
   ?JSON.stringify([label,el.getAttribute('aria-pressed'),el.classList.contains('muted-channel'),key==='showStart'&&state.playing])
   :key.startsWith('channel')?label:key;
  return {key,label:button?el.textContent.trim():label,type:button?'button':el.tagName==='SELECT'?'select':'range',
   value:el.value,disabled:el.disabled,guard,min:el.min,max:el.max,step:el.step,pressed:el.getAttribute('aria-pressed'),
   cell:el.parentElement.classList.contains('volume-cell'),mute:el.hasAttribute('data-mute'),
   muted:el.classList.contains('muted-channel'),fontSize:el.style.fontSize,
   busy:el.getAttribute('aria-busy'),loading:el.classList.contains('loading-pulse'),
   ready:el.classList.contains('ready-to-complete'),
   options:el.options?Array.from(el.options,o=>[o.value,o.textContent]):undefined};
 }
 function song(){return String(state.pkg?.id??'')+'|'+($('showCurrent')?.textContent||'')}
 async function changeValue(el,value,sendInput=true){
  if(el.options&&!Array.from(el.options).some(o=>o.value===value))return false;
  el.value=value;
  if(sendInput){
   if(el.oninput)await el.oninput({target:el});else el.dispatchEvent(new Event('input',{bubbles:true}));
  }
  if(el.onchange)await el.onchange({target:el});else el.dispatchEvent(new Event('change',{bubbles:true}));
  return true;
 }
 async function execute(cmd){
  const el=controls().get(cmd.key);
  if(!el||el.disabled||song()!==cmd.song||describe(cmd.key,el).guard!==cmd.guard)return 'Control changed';
  if(el.tagName==='BUTTON'){
   if(cmd.key==='manualLoad'){
    const picker=$('manualSong');
    if(picker.value!==cmd.value&&(picker.disabled||!await changeValue(picker,cmd.value,false)))return 'Selection unavailable';
    if(el.disabled||song()!==cmd.song)return 'Control changed';
   }
   const wasPlaying=state.playing;
   if(el.onclick)await el.onclick(new Event('click'));else el.click();
   if(cmd.key==='showStart'&&state.playing===wasPlaying)return $('showNotice')?.textContent||'Playback change unconfirmed';
  }else if(!await changeValue(el,cmd.value))return 'Selection unavailable';
  return 'ok';
 }
 const channelHost=$('liveChannels');
 const queueText=Array.from(document.querySelectorAll('body > section.card > strong'))
  .find(el=>el.textContent==='Next four songs')?.nextElementSibling;
 const session=Date.now();
 let running=true, lastPackage, arrangement=0, lastPeaks, waveVersion=0;
 let waveKey='', publishedWaveKey=null;
 let catalogKey='', catalogRevision=0, publishedCatalogKey, catalogOptions, catalogJSON;
 function view(){
  if(state.pkg!==lastPackage){lastPackage=state.pkg;arrangement++}
  if(state.wavePeaks!==lastPeaks){
   lastPeaks=state.wavePeaks;
   waveKey=lastPeaks?session+'-'+(++waveVersion):'';
  }
  const rendered=window.renderedLeaderFlow, songId=String(state.pkg?.id??'');
  const renderAge=Date.now()-(rendered?.at??0);
  const fresh=rendered?.song===songId&&rendered.playing===audibleFlowPlaying()&&renderAge>=0&&renderAge<250;
  const position=fresh?rendered.position:(window.leaderFlowPosition?.()??state.position);
  const list=Array.from(controls(),([k,e])=>describe(k,e));
  const manual=list.find(control=>control.key==='manualSong');
  const options=manual?.options||[];
  const serialized=JSON.stringify(options);
  if(serialized!==catalogJSON){
   catalogJSON=serialized;
   catalogOptions=options;
   catalogKey=session+'-'+(++catalogRevision);
  }
  if(manual)delete manual.options;
  return {song:song(), controls:list,catalogKey,
   text:Object.fromEntries(['showCurrent','showNotice','showIntroName','showRoute','status'].map(id=>[id,$(id).textContent])),
   queue:queueText?.textContent||'', width:channelHost.style.getPropertyValue('--channel-width'),
   flow:{id:songId, revision:state.pkg?.revision, arrangement:session+'-'+arrangement,wave:waveKey,
    position, startAt:window.bandaokeStartAt||0, renderAge:fresh?renderAge/1000:0, transport:nativeTransportRevision,
    key:state.key,keyLabel:$('keyValue').textContent,bpm:state.bpm, rate:state.bpm/state.baseBpm,
    duration:state.duration,playing:fresh?rendered.playing:audibleFlowPlaying()}};
 }
 async function pcTimingPost(route, original, options){
 const local=location.hostname==='localhost'||location.hostname==='127.0.0.1';
 if(window.pcTimingPort && local && location.protocol==='http:'){
  try{
   const result=await fetch('http://'+location.hostname+':'+window.pcTimingPort+'/'+route,{
    ...options,credentials:'include',headers:{'Content-Type':'text/plain'}
   });
   if(result.ok || result.status!==403)return result;
  }catch{}
 }
 return fetch(original,options);
}
 window.bandaokePcTimingPost=pcTimingPost;
 async function post(action,data){
  const options={method:'POST',body:JSON.stringify({owner:nativeOwner,...data})};
  const response=action==='sync'?await pcTimingPost('sync','/player79/sync',options):await fetch('/player79/'+action,options);
  if(response.status===403){running=false;window.frameElement?.remove()}
  if(!response.ok)throw Error('Player request failed');
  return response.json();
 }
 let syncBusy=false,syncTimer=0,syncAgain=false;
 function wakeSync(){clearTimeout(syncTimer);if(syncBusy){syncAgain=true;return}void sync()}
 window.addEventListener('bandaoke-flow-transition',wakeSync);
 async function sync(){
  if(!running||syncBusy)return;
  syncBusy=true;
  try{
   const stateView=view();
   const update={state:stateView,sampledAt:Date.now()};
   if(publishedCatalogKey!==catalogKey)update.catalog={key:catalogKey,options:catalogOptions};
   if(publishedWaveKey!==waveKey){
    update.wave=lastPeaks?{key:waveKey,peaks:Array.from(lastPeaks),bucket:state.waveBucket,
     duration:state.waveDuration,origin:previewOrigin()}:null;
   }
   update.receive_command=!commandRunning;
   if(window.showSyncRequest)update.show=window.showSyncRequest();
   const reply=await post('sync',update);
   if(reply.command&&!commandRunning)void deliverCommand(reply.command);
   if(reply.show)window.acceptShowSync?.(reply.show);
   if('wave' in update)publishedWaveKey=stateView.flow.wave;
   if('catalog' in update)publishedCatalogKey=stateView.catalogKey;
  }catch{}
  finally{syncBusy=false;if(running){syncTimer=setTimeout(sync,syncAgain?0:160);syncAgain=false}}
 }
 let commandRunning=false;
 async function deliverCommand(command){
  commandRunning=true;
  try{
   let result;
   try{result=await execute(command)}catch(error){result=error.message}
   await post('ack',{id:command.id,result});
  }catch(error){console.warn('Player command acknowledgement failed',error)}
  finally{commandRunning=false}
 }
 window.addEventListener('pagehide',()=>{
  running=false;
  navigator.sendBeacon('/player79/close',JSON.stringify({owner:nativeOwner}));
 });
 sync();
})();
