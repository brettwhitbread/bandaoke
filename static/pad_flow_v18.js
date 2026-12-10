// Read-only musician display. Each device draws the saved arrangement locally.
(() => {
 document.documentElement.classList.add('pad-mode');
 const target=document.createElement('span');
 target.className='muted';
 target.textContent='Waiting for Band Leader';
 const keyReadout=document.createElement('strong');
 keyReadout.textContent='Key —';
 document.querySelector('header').append(target,keyReadout);
 const selector=document.createElement('select');
 selector.setAttribute('aria-label','Musician connection');
 selector.add(new Option('Wi-Fi pad','wifi'));selector.add(new Option('Wired pad','wired'));
 try{selector.value=localStorage.getItem('musician-connection')||'wifi'}catch{}
 selector.onchange=()=>{try{localStorage.setItem('musician-connection',selector.value)}catch{}};
 target.after(selector);
 document.documentElement.classList.add('pad-mode');
 let queueText;
 if(musicianNew){
  const card=document.createElement('section');card.className='card';
  const title=document.createElement('strong');title.textContent='Next four songs';
  queueText=document.createElement('div');queueText.textContent='Waiting for Band Leader';
  card.append(title,queueText);document.body.append(card);
 }
 let sample=null,nextWave=0,ownerRevision=null;
 let remoteDisplay=null;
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
 function wave(data){
  if(!data)return;
  mixInfo={origin:data.origin};
  showWaveform(data);
 }
 async function poll(){
  try{
   const sent=performance.now();
   const response=await fetch('/api/operator/show-remote',{method:'POST',headers:{'Content-Type':'application/json'},body:'{"action":"flow"}',cache:'no-store'});
   if(!response.ok)throw Error('Operator sign-in required');
   const data=await response.json(),received=performance.now(),s=data.flow;
   if(s)padReport.reply(s.song,s.playing,s.position,s.bpm,s);
   if(queueText)queueText.textContent=s?.queue||'Waiting for Band Leader';
   if(!s||!s.song){if(sample && received-sample.stamp<2000)return;sample=null;remoteDisplay=null;target.textContent='Waiting for Band Leader';return}
   if(String(state.pkg?.id??'')!==String(s.song)||ownerRevision!==s.revision){
    sample=null;
    const r=await fetch('/api/operator/musician-song?id='+encodeURIComponent(s.song),{cache:'no-store'});
    if(!r.ok)throw Error('Song unavailable');
    const data=await r.json(),pkg=data.song;
    await prepareAuditedTracks(pkg,++state.loading).catch(()=>{});
    const selection=$('instrument').value,view=$('view').value;
    prepare(pkg);
    ownerRevision=s.revision;padReport.ready();
    if(Array.from($('instrument').options).some(option=>option.value===selection)){
     $('instrument').value=selection;chooseTrack();
     if(Array.from($('view').options).some(option=>option.value===view)){
      $('view').value=view;state.view=view;draw();
     }
    }
    wave(data.wave);nextWave=performance.now()+1500;
   }else if(!state.wavePeaks && performance.now()>=nextWave){
    nextWave=performance.now()+2500;
    const r=await fetch('/api/operator/musician-song?wave=1&id='+encodeURIComponent(s.song),{cache:'no-store'});
    if(r.ok)wave((await r.json()).wave);
   }
   if(state.key!==s.key){state.key=s.key;applyFingering(s.key)}
   state.bpm=s.bpm;$('bpmValue').textContent=s.bpm+' BPM';$('keyValue').textContent=keyName(state.key);
   sample={...s,stamp:received};
   state.playing=!!s.playing;
   keyReadout.textContent='Key '+keyName(state.key);
   target.textContent=s.playing?'Playing':'Stopped';
  }catch(e){if(!sample || performance.now()-sample.stamp>=2000){sample=null;remoteDisplay=null;target.textContent=e.message}}
  finally{setTimeout(poll,55)}
 }
 function paintPosition(now){
  if(sample){
   let local;
   try{local=parent.bandaokeLeaderFrame}catch{}
   const song=String(state.pkg?.id??'');
   const useLocal=local&&local.song===song&&Date.now()-local.at<1500;
   const frame=useLocal?local:sample;
   if(String(frame.song)!==song||(!useLocal&&now-sample.stamp>2000))return;
   let position=frame.position;
   if(!useLocal && sample.playing){
    const elapsed=Math.max(0,(now-sample.stamp)/1000+(sample.age||0));
    position+=Math.min(2,elapsed)*sample.rate;
   }
   const delay=selector.value==='wifi'?(sample.pad||0):0;
   const limitPosition=value=>Math.max(state.preRollStart,Math.min(state.duration,value));
   position=limitPosition(position-delay*sample.rate/1000);
   // V87 Musician follower: ease same-transport anchor updates over one second.
   if(!useLocal && frame.playing && Number.isFinite(frame.rate) && frame.rate>0){
    const elapsed=remoteDisplay ? (now-remoteDisplay.now)/1000 : 0;
    if(remoteDisplay && remoteDisplay.song===song && remoteDisplay.revision===frame.revision
        && remoteDisplay.transport===frame.transport && remoteDisplay.delay===delay && elapsed>=0 && elapsed<.25){
     const predicted=limitPosition(remoteDisplay.position+elapsed*frame.rate);
     const error=position-predicted;
     const correction=Math.max(-.25*frame.rate,Math.min(.25*frame.rate,error));
     position=limitPosition(predicted+correction*elapsed);
    }
    remoteDisplay={now,position,song,revision:frame.revision,transport:frame.transport,delay};
   }else{
    remoteDisplay=null;
   }
   state.playing=!!frame.playing;
   if(position!==state.position){state.position=position;updatePosition();padReport.frame(position,state.preRollStart);}

  }
 }
 function frame(now){
  paintPosition(now);requestAnimationFrame(frame);
 }
 poll();requestAnimationFrame(frame);
})();

// Bandaoke workspace update V43

// Bandaoke workspace update V44

// Bandaoke workspace update V48
