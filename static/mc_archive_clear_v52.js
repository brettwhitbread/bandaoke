// Bandaoke workspace update V52
(() => {
 const normalize = value => String(value || '').replace(/\s+/g,' ').trim().toLowerCase();
 function addButton(){
  const clearQueue=[...document.querySelectorAll('button')].find(button=>{
   const text=normalize(button.textContent);
   return text.includes('clear') && text.includes('visible') && text.includes('show') && text.includes('queue');
  });
  if(!clearQueue || document.getElementById('clearArchivedShowsV52'))return;
  const button=document.createElement('button');
  button.id='clearArchivedShowsV52';
  button.type='button';
  button.textContent='Clear archived shows';
  button.className=clearQueue.className;
  button.style.marginInlineStart='8px';
  button.addEventListener('click',async()=>{
   const confirmed=window.confirm('Permanently delete every archived show and its data, including performances, queue entries, requests, guest history and messages? The active show and its data will be kept.');
   if(!confirmed)return;
   button.disabled=true;
   try{
    const response=await fetch('/api/shows/action',{method:'POST',credentials:'same-origin',
     headers:{'Content-Type':'application/json'},
     body:JSON.stringify({action:'clear_archived',confirm:'CLEAR_ARCHIVED_SHOWS'})});
    const result=await response.json();
    if(!response.ok)throw Error(result.error||'Could not clear archived shows');
    const refresh=[...document.querySelectorAll('button')].find(item=>normalize(item.textContent).includes('refresh archives'));
    if(refresh)refresh.click();else window.location.reload();
   }catch(error){window.alert(error.message);button.disabled=false}
  });
  clearQueue.insertAdjacentElement('afterend',button);
 }
 addButton();
 new MutationObserver(addButton).observe(document.body,{childList:true,subtree:true});
})();
// Bandaoke workspace update V52
