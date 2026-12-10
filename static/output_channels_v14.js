// Shared by Song Manager and Band Leader. Stable IDs keep assignments intact on rename.
const SongOutputs = (() => {
 function source(track) {
  const path='audio/'+track.fileName;
  return track.split && ['L','R'].includes(track.channel)?'split:'+track.channel+':'+path:path;
 }
 function open(song,project) {
  const audio=(song?.files||[]).filter(f=>f.path.startsWith('audio/'));
  const available=new Set(audio.map(f=>f.path.slice(6)));
  const tracks=(project.tracks?.length?project.tracks:audio.map(f=>({fileName:f.path.slice(6)}))).filter(t=>available.has(t.fileName));
  if(Array.isArray(project.outputChannels)){
   const channels=project.outputChannels.map(c=>({...c}));
   const ids=new Set(channels.map(c=>c.id));
   const groups=tracks.map(t=>(t.outputIds||[]).filter(id=>ids.has(id)));
   return {channels,groups,tracks};
  }
  const channels=[],legacy=song?.channel_assignments||[];
  function add(name,usb){
   let c=channels.find(c=>c.name===name && c.usb===usb);
   if(!c){c={id:'legacy-'+channels.length,name,usb};channels.push(c)}
   return c.id;
  }
  const groups=tracks.map(t=>{
   const exact=legacy.filter(a=>a.source===source(t));
   const routes=exact.length?exact:legacy.filter(a=>a.source==='audio/'+t.fileName);
   if(routes.length)return routes.map(a=>add(a.name,Number(/^SQ USB (\d+)$/i.exec(a.destination)?.[1])||0));
   const label=(t.route||'Main').replace(/ \(label\)$/,'');
   // Old track dropdowns only labelled the browser mix. Physical SQ outputs came from Song Assignments.
   return [add(label,0)];
  });
  return {channels,groups,tracks};
 }
 return {open};
})();
