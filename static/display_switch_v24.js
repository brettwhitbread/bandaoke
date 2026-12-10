(() => {
 const settings = document.getElementById('showOBS');
 const status = document.getElementById('showOBSStatus');
 const monitor = document.getElementById('directMonitor');
 let config;
 const request = async (path, data) => {
  const response = await fetch(path, data ? {
   method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)
  } : {cache:'no-store'});
  if(!response.ok)throw Error((await response.json()).error || 'Display configuration unavailable');
  return response.json();
 };
 async function save(changes){
  config=await request('/api/operator/direct-output',changes);
  return config;
 }
 function launch(){
  if(!['localhost','127.0.0.1','[::1]'].includes(location.hostname))throw Error('Open the direct display from the show PC using localhost.');
  const bounds=config?.monitor;
  const features=bounds?'popup,left='+bounds.left+',top='+bounds.top+',width='+bounds.width+',height='+bounds.height:'popup';
  const view=window.open('/direct-output','Bandaoke_Direct_Output',features);
  if(!view)throw Error('Allow the display popup in your browser.');
  if(bounds){
   view.moveTo(bounds.left,bounds.top);
   view.resizeTo(bounds.width,bounds.height);
  }
 }
 window.bandaokeDirectOutput={request,save,launch,load:async()=>config=await request('/api/operator/direct-output')};
 if(!settings)return;
 (async()=>{
  try{
   settings.checked=(await request('/api/obs/auto-scenes')).enabled;
   await window.bandaokeDirectOutput.load();
   if(config.monitor)monitor.textContent=config.monitor.label;
   settings.disabled=false;
  }catch(error){status.textContent=error.message}
 })();
 settings.onchange=async()=>{
  settings.disabled=true;
  try{await request('/api/obs/auto-scenes',{enabled:settings.checked});status.textContent='Saved'}
  catch(error){settings.checked=!settings.checked;status.textContent=error.message}
  finally{settings.disabled=false}
 };
 document.getElementById('pickMonitor').onclick=async()=>{
  try{
   if(!window.getScreenDetails)throw Error('Screen selection requires Edge or Chrome on the show PC over localhost.');
   const details=await window.getScreenDetails();
   const select=document.getElementById('monitorChoices');
   select.replaceChildren(new Option('Select connected display…',''));
   details.screens.forEach((screen,i)=>select.add(new Option(screen.label||'Display '+(i+1),String(i))));
   select.hidden=false;
   select.onchange=async()=>{
    if(!select.value)return;
    const {label,left,top,width,height}=details.screens[Number(select.value)];
    try{await save({monitor:{label:label||'Display '+(Number(select.value)+1),left,top,width,height}});monitor.textContent=config.monitor.label}
    catch(error){status.textContent=error.message}
   };
  }catch(error){status.textContent=error.message}
 };
 document.getElementById('launchMonitor').onclick=()=>{try{launch()}catch(error){status.textContent=error.message}};
})();
