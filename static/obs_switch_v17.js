(async()=>{
 const box=document.getElementById('showOBS'),status=document.getElementById('showOBSStatus');
 const url='/api/obs/auto-scenes';
 box.disabled=true;
 try{
  const r=await fetch(url,{cache:'no-store'});if(!r.ok)throw Error('Could not read OBS setting');
  box.checked=(await r.json()).enabled??(localStorage.getItem('show-switch-obs')==='yes');
  box.disabled=false;
 }catch(e){status.textContent=e.message;return}
 box.onchange=async()=>{
  box.disabled=true;
  try{
   const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({enabled:box.checked})});
   if(!r.ok)throw Error('Could not save OBS setting');
   status.textContent='Saved';
  }catch(e){box.checked=!box.checked;status.textContent=e.message}
  finally{box.disabled=false}
 };
})();
