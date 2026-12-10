(() => {
 const syncedValues=new WeakMap();
 const get=id=>document.getElementById(id);
 let refreshing=false;
 function syncValue(id,value){
  const field=get(id);
  if(!field||value==null)return;
  const old=syncedValues.get(field), next=String(value);
  // Preserve an unsaved edit. Once a save finishes, the server value takes over.
  if(field!==document.activeElement&&(old===undefined||field.value===old||field.value===next)){
   field.value=next;
   syncedValues.set(field,next);
  }
 }
 async function request(path){
  const response=await fetch(path,{cache:'no-store'});
  if(!response.ok)throw Error('Settings unavailable');
  return response.json();
 }
 async function refresh(){
  if(document.hidden||refreshing)return;
  refreshing=true;
  await Promise.allSettled([
   request('/api/settings').then(config=>{
    syncValue('max_requests',config.max_requests);
    syncValue('max_song_plays',config.max_song_plays);
    const code=get('activeCode');
    if(code)code.textContent=config.show_code||'----';
   }),
   request('/api/obs/config').then(config=>{
    syncValue('obs_port',config.port);
    const status=get('obs_password_state');
    if(status)status.textContent=config.password_set?'OBS password saved (not displayed)':'No OBS password saved';
   }),
   request('/api/operator/direct-output').then(config=>{
    const obs=get('showOBS'), monitor=get('directMonitor');
    if(obs&&!obs.disabled&&obs!==document.activeElement)obs.checked=config.obs;
    if(monitor&&config.monitor)monitor.textContent=config.monitor.label;
   }),
  ]);
  refreshing=false;
 }
 window.addEventListener('focus',refresh);
 document.addEventListener('visibilitychange',refresh);
 setInterval(refresh,2000);
 void refresh();
})();
