(() => {
 const setting='bandaoke-show-player-panel';
 if(location.pathname.includes('settings')){
  const label=document.createElement('label'),check=document.createElement('input');
  check.type='checkbox';check.checked=localStorage.getItem(setting)==='yes';
  check.onchange=()=>localStorage.setItem(setting,check.checked?'yes':'no');
  label.append(check,' Show playback engine on this computer');document.body.append(label);return;
 }
 const host=document.getElementById('panels');
 const frame=document.createElement('iframe');
 frame.name='player79-'+crypto.randomUUID();
 frame.title='Band Leader';frame.allow='autoplay';
 frame.className='panel local-band-player';
 const style=document.createElement('style');
 style.textContent=`
  #panels .local-band-player:not(.active):not(.inspect-engine){
   display:block!important;opacity:0;pointer-events:none;z-index:-1
  }
  #panels .local-band-player.inspect-engine{
   display:block!important;position:absolute;inset:0;z-index:5;background:#101524
  }`;
 document.head.append(style);
 frame.inert=true;
 frame.setAttribute('aria-hidden','true');
 host.append(frame);
 function updateVisibility(){
  const selected=frame.classList.contains('active');
  const inspect=!selected&&localStorage.getItem(setting)==='yes';
  frame.classList.toggle('inspect-engine',inspect);
  frame.inert=!(selected||inspect);
  frame.setAttribute('aria-hidden',String(frame.inert));
 }
 frame.addEventListener('load',()=>{
  if(frame.contentWindow.location.pathname!=='/player79/open')return;
  if(!frame.contentDocument?.getElementById('leaderShow')){
   setTimeout(()=>{if(frame.isConnected)openPlayer()},16000);
   return;
  }
  const route=Object.entries(pages).find(([,url])=>url.split('?')[0]==='/static/band_leader_new.html');
  const key=route?.[0]||Array.from(document.querySelectorAll('[data-tab]')).find(tab=>tab.textContent.trim()==='Band Leader')?.dataset.tab||'band-leader-new';
  const panelId='page-'+key;
  // The workspace may already have opened its console while ownership was pending.
  // Give the existing engine frame the normal panel ID without moving or reloading it.
  const previous=document.getElementById(panelId);
  if(previous&&previous!==frame)previous.remove();
  frame.id=panelId;
  installFrame(frame,false);
  if(document.querySelector('[aria-selected="true"][data-tab]')?.dataset.tab===key)showTab(key,false);
  updateVisibility();
  new MutationObserver(updateVisibility).observe(frame,{attributes:true,attributeFilter:['class']});
  window.addEventListener('storage',updateVisibility);
  const unlock=document.createElement('button');unlock.textContent='Enable show audio';
  unlock.onclick=()=>{frame.contentWindow.unlockShowAudio?.();unlock.remove()};
  document.querySelector('header')?.append(unlock);
 },false);
 function openPlayer(){
 const form=document.createElement('form');
 form.method='POST';form.action='/player79/open';form.target=frame.name;
 document.body.append(form);form.submit();form.remove();
 }
 openPlayer();
})();
