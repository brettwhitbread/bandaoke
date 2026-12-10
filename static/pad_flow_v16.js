// Read-only musician display. Each device draws the saved arrangement locally.
(() => {
 const target=document.getElementById('mode');
 const selector=document.createElement('select');
 selector.setAttribute('aria-label','Musician connection');
 selector.add(new Option('Wi-Fi pad','wifi'));selector.add(new Option('Wired pad','wired'));
 try{selector.value=localStorage.getItem('musician-connection')||'wifi'}catch{}
 selector.onchange=()=>{try{localStorage.setItem('musician-connection',selector.value)}catch{}};
 target.after(selector);
 document.documentElement.classList.add('pad-mode');
 let sample=null;
 async function poll(){
  try{
   const sent=performance.now();
   const response=await fetch('/api/operator/show-remote',{method:'POST',headers:{'Content-Type':'application/json'},body:'{"action":"flow"}',cache:'no-store'});
   if(!response.ok)throw Error('Operator sign-in required');
   const data=await response.json(),received=performance.now(),s=data.flow;
   if(!s||!s.song){sample=null;target.textContent='Waiting for Band Leader';return}
   if(state.pkg?.id!==s.song){
    sample=null;
    const r=await fetch('/api/song-packages/song?id='+encodeURIComponent(s.song),{cache:'no-store'});
    if(!r.ok)throw Error('Song unavailable');
    const pkg=await r.json();
    await prepareAuditedTracks(pkg,++state.loading).catch(()=>{});
    prepare(pkg);
   }
   if(state.key!==s.key){state.key=s.key;applyFingering(s.key)}
   state.bpm=s.bpm;$('bpmValue').textContent=s.bpm+' BPM';$('keyValue').textContent=keyName(state.key);
   sample={...s,stamp:received-(s.age*1000+(received-sent)/2)};
   target.textContent=s.playing?'Playing':'Stopped';
  }catch(e){sample=null;target.textContent=e.message}
  finally{setTimeout(poll,120)}
 }
 function frame(now){
  if(sample){
   const elapsed=(now-sample.stamp)/1000;
   if(elapsed>2){sample=null;target.textContent='Waiting for Band Leader'}
   else{
    const delay=selector.value==='wired'?sample.audio:sample.pad;
    state.position=Math.max(state.preRollStart,Math.min(state.duration,sample.position+(sample.playing?(elapsed-delay/1000)*sample.rate:0)));
    updatePosition();
   }
  }
  requestAnimationFrame(frame);
 }
 poll();requestAnimationFrame(frame);
})();
