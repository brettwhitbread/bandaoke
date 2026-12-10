(()=>{
'use strict';
const overlay=document.getElementById('mcStageOverlay');if(!overlay)return;
const isMC=Boolean(document.getElementById('directPreviewBox'));
let dismissTimer=0;
let fanfareContext, fanfareGain;
function unlockFanfare(){
 try{
  const Audio=window.AudioContext||window.webkitAudioContext;
  if(!Audio)return;
  fanfareContext ||= new Audio();
  fanfareContext.resume().catch(()=>{});
 }catch{}
}
if(isMC&&['localhost','127.0.0.1','[::1]'].includes(location.hostname)){
 window.addEventListener('click',unlockFanfare,true);
 try{
  if(window.parent!==window){
   window.parent.addEventListener('click',unlockFanfare,true);
   window.addEventListener('pagehide',()=>window.parent.removeEventListener('click',unlockFanfare,true));
  }
 }catch{}
}
let activeButton;
function markActive(id){
 activeButton?.classList.remove('warning-active');
 activeButton=id?document.getElementById(id):null;
 activeButton?.classList.add('warning-active');
}
let lastAlert, watching=true;
const localShow=['localhost','127.0.0.1','[::1]'].includes(location.hostname);
function applyAlert(alert){
 if(!alert.id||alert.id===lastAlert)return;
 lastAlert=alert.id;
 receive({...alert,expires:Date.now()+alert.remaining});
}
async function publish(alert){
 try{
  const response=await fetch('/player79/alert',{
   method:'POST',headers:{'Content-Type':'application/json'},
   body:JSON.stringify({kind:alert.kind,message:alert.message,button:alert.button})
  });
  if(!response.ok)throw Error('Stage alert could not be sent');
  // The subscription applies alerts in server order on every screen.
 }catch{
  const status=document.getElementById('alertStatus83');
  if(status)status.textContent='Stage alert could not be sent. Check the show PC connection.';
 }
}
async function watchAlerts(){
 let delay=0;
 try{
  const query=new URLSearchParams();
  if(localShow)query.set('snapshot','1');
  if(lastAlert)query.set('after',lastAlert);
  const response=await fetch('/player79/alert?'+query,{cache:'no-store'});
  if(response.status===403){watching=false;return}
  if(!response.ok)throw Error();
  applyAlert(await response.json());
  const status=document.getElementById('alertStatus83');
  if(status)status.textContent='';
 }catch{delay=600}
 finally{if(watching)setTimeout(watchAlerts,delay||(localShow?450:0))}
}
if(isMC){
 const status=document.createElement('div');
 status.id='alertStatus83';
 status.setAttribute('role','status');
 (document.getElementById('stagePrompts')||document.body).append(status);
}
window.addEventListener('pagehide',()=>watching=false);
void watchAlerts();
function receive(alert){
 if(alert?.kind==='clear'){releaseScreen();return}
 if(alert?.kind!=='warning'&&alert?.kind!=='celebration')return;
 if(typeof alert.message!=='string'||!Number.isFinite(alert.expires))return;
 const remaining=alert.expires-Date.now();
 if(remaining>0&&remaining<=9000){
  launchScreen(alert.message,alert.kind==='celebration',remaining);
  if(isMC)markActive(alert.button);
 }
}
function show(message,button,celebration=false){
 publish({kind:celebration?'celebration':'warning',message,button,expires:Date.now()+(celebration?9000:5000)});
}

function releaseScreen(){
 clearTimeout(dismissTimer);overlay.hidden=true;overlay.classList.remove('celebration');overlay.replaceChildren();
 stopFanfare();markActive(null);
}
function launchScreen(message,celebration,remaining){
 stopFanfare();
 clearTimeout(dismissTimer);overlay.hidden=false;overlay.classList.toggle('celebration',celebration);overlay.replaceChildren();
 if(celebration){
  const spark=document.createElement('div');spark.className='rockstar-confetti';spark.setAttribute('aria-hidden','true');
  const card=document.createElement('div');card.className='rockstar-card';
  const kicker=document.createElement('div');kicker.className='rockstar-kicker';kicker.textContent='YOU ABSOLUTE';
  const title=document.createElement('div');title.className='rockstar-title';title.textContent='ROCKSTAR!';
  const thanks=document.createElement('div');thanks.className='rockstar-message';thanks.textContent='YOU DID A GREAT JOB!';
  card.append(kicker,title,thanks);overlay.append(spark,card);if(isMC&&localShow)playFanfare();
 }else{
  const text=document.createElement('div');text.className='warning-message';text.textContent=message;overlay.append(text);
 }
 dismissTimer=setTimeout(releaseScreen,remaining);
}
function stopFanfare(){
 if(fanfareGain){fanfareGain.disconnect();fanfareGain=null}
}
function playFanfare(){
 try{
  unlockFanfare();const ctx=fanfareContext;if(!ctx)return;const mix=fanfareGain=ctx.createGain();mix.connect(ctx.destination);
  const notes=[523.25,659.25,783.99,1046.5,783.99,1046.5,1318.51,1567.98];let start=ctx.currentTime+.04;
  notes.forEach((freq,i)=>{const duration=i===notes.length-1?.72:.22;for(const [wave,gainValue] of [['sawtooth',.055],['triangle',.04]]){const osc=ctx.createOscillator(),gain=ctx.createGain(),filter=ctx.createBiquadFilter();filter.type='lowpass';filter.frequency.value=2600;osc.type=wave;osc.frequency.value=freq;gain.gain.setValueAtTime(.0001,start);gain.gain.exponentialRampToValueAtTime(gainValue,start+.025);gain.gain.exponentialRampToValueAtTime(.0001,start+duration);osc.connect(filter);filter.connect(gain);gain.connect(mix);osc.start(start);osc.stop(start+duration+.02)}start+=i===2?.38:.24});setTimeout(()=>{if(fanfareGain===mix)stopFanfare()},4000)
 }catch{}
}
document.querySelectorAll('[data-stage-alert]').forEach((button,index)=>{
 button.id ||= 'stageWarning'+index;
 button.addEventListener('click',()=>show(button.dataset.stageAlert,button.id));
});
const custom=document.getElementById('customStageAlert');
const edit=document.getElementById('editCustomWarning');
if(custom&&edit){
 const storageKey='bandaoke-custom-warning';
 let showId=null,message='';
 function renderCustom(){
  custom.textContent=message||'Set warning';
  edit.hidden=!message;
 }
 async function refreshShow(){
  try{
   const response=await fetch('/api/state',{cache:'no-store'});
   if(!response.ok)return;
   const id=(await response.json()).show?.id;
   if(id==null||id===showId)return;
   const firstShow=showId==null;
   showId=id;
   const saved=JSON.parse(localStorage.getItem(storageKey)||'null');
   if(firstShow&&message){
    localStorage.setItem(storageKey,JSON.stringify({showId,message}));
    return;
   }
   message=saved?.showId===id&&typeof saved.message==='string'?saved.message:'';
   if(saved&&saved.showId!==id)localStorage.removeItem(storageKey);
   renderCustom();
  }catch{}
 }
 function setWarning(send){
  const entered=prompt('Custom stage warning:',message);
  if(!entered?.trim())return;
  message=entered.trim().slice(0,120);
  try{if(showId!=null)localStorage.setItem(storageKey,JSON.stringify({showId,message}));}catch{}
  renderCustom();
  if(send)show(message,custom.id);
 }
 custom.addEventListener('click',()=>message?show(message,custom.id):setWarning(true));
 edit.addEventListener('click',()=>setWarning(false));
 refreshShow();
 setInterval(refreshShow,2000);
}
document.getElementById('rockstarThanks')?.addEventListener('click',()=>show('','rockstarThanks',true));
document.getElementById('infoPhotosRefresh')?.addEventListener('click',async()=>{const status=document.getElementById('infoPhotoStatus');status.textContent='Checking Pictures folder…';try{const r=await fetch('/api/info/photos',{cache:'no-store'}),data=await r.json();if(!r.ok)throw Error(data.error||'Could not read pictures');status.textContent=(data.photos||[]).length+' pictures found in the Pictures folder.'}catch(e){status.textContent='Pictures unavailable: '+e.message}});
document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!overlay.hidden)publish({kind:'clear'})});
})();
