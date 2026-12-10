(()=>{
 if(!window.EventSource || window.bandaokeOperatorSnapshot70)return;
 // Workspace frames share one connection per topic. Standalone pads own theirs.
 let host=window;
 try{if(top.location.origin===location.origin && top.bandaokeOperatorSnapshot70)host=top}catch{}
 const streams=host.bandaokeStreams70 ||= new Map();
 function localSnapshot(topic){
  let slot=streams.get(topic);
  if(!slot){
   slot={value:null,last:0};
   streams.set(topic,slot);
   const source=new host.EventSource('/api/operator/events?topic='+topic);
   source.onmessage=e=>{
    const pending=slot.value?.status?.pending;
    const packet=JSON.parse(e.data);
    if(topic==="clock" && !packet.lineup)packet.lineup=slot.value?.lineup;
    slot.value=packet;
    if(topic==="clock" && !pending && slot.value.status.pending)host.dispatchEvent(new host.Event("bandaoke-command70"));
    slot.at=host.performance.now();
    slot.last=slot.at;
   };
   source.addEventListener('alive',()=>slot.last=host.performance.now());
   source.onerror=()=>{slot.value=null};
   host.addEventListener('pagehide',()=>{source.close();streams.delete(topic)},{once:true});
  }
  if(!slot.value||host.performance.now()-slot.last>6000)return null;
  return slot;
 }
 const snapshot=host===window ? localSnapshot : host.bandaokeOperatorSnapshot70;
 window.bandaokeOperatorSnapshot70=snapshot;
 const raw=window.fetch.bind(window);
 const response=data=>new Response(JSON.stringify(data),{headers:{'Content-Type':'application/json'}});
 window.fetch=function(input, options){
  if(typeof input!=='string'||!input.startsWith('/api/'))return raw(input,options);
  const method=(options?.method||'GET').toUpperCase();
  if(method==='GET'&&input==='/api/state'){
   const slot=snapshot('state');
   if(slot&&!(slot.bypassUntil>host.performance.now()))return Promise.resolve(response(slot.value));
  }
  const reader=method==='GET'&&input==='/api/song-output/state';
  let action='';
  if(method==='POST'&&input==='/api/operator/show-remote'&&typeof options?.body==='string'){
   try{action=JSON.parse(options.body).action}catch{}
  }
  if(reader||action==='flow'||action==='status'){
   const slot=snapshot('clock');
   if(slot){
    const v=slot.value;
    const age=v.age+(host.performance.now()-slot.at)/1000;
    const moving=v.flow?.playing || v.flow?.output?.playing;
    const flow=v.flow && (!moving || age<2) ? v.flow : null;
    // A detached operator view has no current controls to publish.
    if(action==='status'&&(!v.status.online||!flow||!v.status.controls?.stageEntry))
     return raw(input,options);
    const data=reader?{output:flow?.output?{view:flow.output,age}:null,show_code:v.lineup.show_code}
      :action==='flow'?{flow:flow?{...flow,age}:null}:v.status;
    return Promise.resolve(response(data));
   }
  }
  if(method!=='GET'&&input==='/api/action'){
   return raw(input,options).then(result=>{
    if(result.ok){const slot=streams.get('state');if(slot)slot.bypassUntil=host.performance.now()+900;}
    return result;
   });
  }
  return raw(input,options);
 };
 window.watchBandaokeCommands70=callback=>{
  host.addEventListener('bandaoke-command70',callback);
  window.addEventListener('pagehide',()=>host.removeEventListener('bandaoke-command70',callback),{once:true});
 };
 window.bandaokeLineup70=()=>snapshot('clock')?.value.lineup;
})();
