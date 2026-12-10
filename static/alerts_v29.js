(()=>{
'use strict';
const overlay=document.getElementById('mcStageOverlay');if(!overlay)return;
const channel=new BroadcastChannel('bandaoke-direct-alerts');
const isMC=Boolean(document.getElementById('directPreviewBox'));
let dismissTimer=0;
let fanfareContext;
function publish(alert){
 channel.postMessage(alert);
 receive(alert);
}
function receive(alert){
 if(alert?.kind==='clear'){releaseScreen();return}
 if(alert?.kind!=='warning'&&alert?.kind!=='celebration')return;
 if(typeof alert.message!=='string'||!Number.isFinite(alert.expires))return;
 const remaining=alert.expires-Date.now();
 if(remaining>0&&remaining<=9000)launchScreen(alert.message,alert.kind==='celebration',remaining);
}
channel.onmessage=event=>receive(event.data);
function show(message,celebration=false){
 publish({kind:celebration?'celebration':'warning',message,expires:Date.now()+(celebration?9000:5000)});
}

function releaseScreen(){
 clearTimeout(dismissTimer);overlay.hidden=true;overlay.classList.remove('celebration');overlay.replaceChildren();
 stopFanfare();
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
  card.append(kicker,title,thanks);overlay.append(spark,card);if(isMC)playFanfare();
 }else{
  const text=document.createElement('div');text.className='warning-message';text.textContent=message;overlay.append(text);
 }
 dismissTimer=setTimeout(releaseScreen,remaining);
}
function stopFanfare(){
 if(fanfareContext){fanfareContext.close().catch(()=>{});fanfareContext=null}
}
function playFanfare(){
 try{
  const Audio=window.AudioContext||window.webkitAudioContext;if(!Audio)return;const ctx=fanfareContext=new Audio();ctx.resume().catch(()=>{});
  const notes=[523.25,659.25,783.99,1046.5,783.99,1046.5,1318.51,1567.98];let start=ctx.currentTime+.04;
  notes.forEach((freq,i)=>{const duration=i===notes.length-1?.72:.22;for(const [wave,gainValue] of [['sawtooth',.055],['triangle',.04]]){const osc=ctx.createOscillator(),gain=ctx.createGain(),filter=ctx.createBiquadFilter();filter.type='lowpass';filter.frequency.value=2600;osc.type=wave;osc.frequency.value=freq;gain.gain.setValueAtTime(.0001,start);gain.gain.exponentialRampToValueAtTime(gainValue,start+.025);gain.gain.exponentialRampToValueAtTime(.0001,start+duration);osc.connect(filter);filter.connect(gain);gain.connect(ctx.destination);osc.start(start);osc.stop(start+duration+.02)}start+=i===2?.38:.24});setTimeout(()=>{if(fanfareContext===ctx)stopFanfare()},4000)
 }catch{}
}
document.querySelectorAll('[data-stage-alert]').forEach(button=>button.addEventListener('click',()=>show(button.dataset.stageAlert)));
document.getElementById('customStageAlert')?.addEventListener('click',()=>{const message=prompt('Message to show on stage:');if(message?.trim())show(message.trim().slice(0,120))});
document.getElementById('rockstarThanks')?.addEventListener('click',()=>show('',true));
document.getElementById('infoPhotosRefresh')?.addEventListener('click',async()=>{const status=document.getElementById('infoPhotoStatus');status.textContent='Checking Pictures folder…';try{const r=await fetch('/api/info/photos',{cache:'no-store'}),data=await r.json();if(!r.ok)throw Error(data.error||'Could not read pictures');status.textContent=(data.photos||[]).length+' pictures found in the Pictures folder.'}catch(e){status.textContent='Pictures unavailable: '+e.message}});
document.addEventListener('keydown',event=>{if(event.key==='Escape'&&!overlay.hidden)publish({kind:'clear'})});
})();
