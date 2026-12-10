(()=>{
 const media=document.getElementById('introMedia');
 const status=document.getElementById('introMediaStatus');
 if(!media||!status)return;
 const endpoint='/api/operator/intro-media';
 const extensions={loop:new Set(['mp3','wav','ogg','opus','flac','m4a','aac','mp4','webm']),video:new Set(['mp4','webm','m4v','mov','ogv'])};
 let channelBank=[],preview=null,activeButton=null;
 const style=document.createElement('style');
 style.textContent=`#introMedia [data-media-list]{display:flex;flex-direction:column;gap:6px;margin:8px 0 12px}.media-stem-row{display:flex;flex-wrap:wrap;align-items:center;gap:6px;padding:7px;background:#1b2030;border:1px solid #41465b;border-radius:7px}.media-stem-row input,.media-stem-row select{min-width:110px;max-width:100%;background:#111725;color:#fff;border:1px solid #545b71;border-radius:5px;padding:6px}.media-stem-row input[type=text]{flex:1 1 170px}.media-stem-row .media-channel{flex:1 1 150px}.media-stem-row input[type=range]{min-width:55px;width:75px;padding:0}.media-stem-row button{white-space:nowrap}.media-drag{cursor:grab;color:#ffb6e9!important}.media-play{color:#fff!important}.media-rotation.is-selected{background:#54ce91!important;border-color:#7cf3b6!important;color:#082419!important;font-weight:700}.media-rotation:not(.is-selected){background:#303342!important;color:#c1c4d1!important}.media-stem-row.order-dragging{opacity:.45}.media-stem-row.order-before{box-shadow:inset 0 3px #ff72d5}.media-stem-row.order-after{box-shadow:inset 0 -3px #ff72d5}#introMediaPreview{display:flex;align-items:center;gap:8px;margin:8px 0}#introMediaPreview video{max-width:min(420px,60vw);max-height:220px;background:#05070d}#introMediaPreview audio{width:min(420px,60vw)}@media(max-width:900px){.media-stem-row{gap:5px}.media-stem-row input[type=text]{flex-basis:130px}.media-stem-row .media-channel,.media-stem-row .media-headphone{flex-basis:140px}}`;
 document.head.append(style);
 const previewPanel=document.createElement('div');previewPanel.id='introMediaPreview';previewPanel.hidden=true;
 previewPanel.innerHTML='<button type="button" aria-label="Play or pause preview">Ⅱ</button><button type="button" aria-label="Stop preview">■</button>';
 media.append(previewPanel);
 const previewAudio=new Audio();
 const previewVideo=document.createElement('video'),dock=document.getElementById('videoDock');
 const playControl=previewPanel.querySelector('button');
 previewVideo.id='introVideoOverlay95';
 previewVideo.playsInline=true;
 previewVideo.hidden=true;
 (dock || previewPanel).append(previewVideo);
 let previewContext;
 const previewGraphs=new Map();
 function applyPreview95(element,entry){
  element.volume=(entry.trim??100)/100;
  if(!window.AudioContext)return;
  previewContext??=new AudioContext();
  let graph=previewGraphs.get(element);
  if(!graph){
   const mono=previewContext.createGain();
   mono.channelCount=1;
   mono.channelCountMode='explicit';
   graph=previewContext.createStereoPanner();
   previewContext.createMediaElementSource(element).connect(mono).connect(graph).connect(previewContext.destination);
   previewGraphs.set(element,graph);
  }
  graph.pan.value=entry.pan==='L'?-1:entry.pan==='R'?1:0;
  void previewContext.resume().catch(()=>{});
 }
 function stopPreview95(){
  previewAudio.pause();previewVideo.pause();
  for(const element of [previewAudio,previewVideo]){
   element.removeAttribute('src');element.load();
  }
  if(activeButton)activeButton.textContent='▶';
  activeButton=null;preview=null;
  previewPanel.hidden=true;
  previewVideo.hidden=true;
  dock?.classList.remove('intro-preview95');
 }
 function changed(){try{localStorage.setItem('intro-media-update',String(Date.now()))}catch{}}
 async function request(url,options){const response=await fetch(url,options);let result={};try{result=await response.json()}catch{}if(!response.ok)throw Error(result.error||'Intro Media unavailable');return result}
 async function loadChannels(){try{const result=await request('/api/operator/global-outputs',{cache:'no-store'});channelBank=Array.isArray(result.channels)?result.channels:[]}catch{channelBank=[]}}
 async function save(entry,changes){const merged={name:entry.name,selected:(entry.selected!==false&&entry.selected!==0),channel:entry.channel||'',headphone:entry.headphone||'',...changes};const result=await request(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'configure',id:entry.id,...merged})});Object.assign(entry,result.item||merged);changed()}
 function option(select,value,label){const item=document.createElement('option');item.value=value;item.textContent=label;select.append(item)}
 function orderRows(container){return [...container.querySelectorAll('.media-stem-row')].map(row=>row.dataset.mediaId)}
 async function persistOrder(container){try{await request(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'reorder',ids:orderRows(container)})});changed();status.textContent='Rotation order saved'}catch(error){status.textContent='Order could not be saved: '+error.message;await list()}}
 function enableDrag(row,handle,container){
  handle.draggable=true;
  handle.addEventListener('dragstart',event=>{row.classList.add('order-dragging');event.dataTransfer.effectAllowed='move';event.dataTransfer.setData('text/plain',row.dataset.mediaId)});
  handle.addEventListener('dragend',()=>{row.classList.remove('order-dragging');container.querySelectorAll('.order-before,.order-after').forEach(el=>el.classList.remove('order-before','order-after'))});
  row.addEventListener('dragover',event=>{event.preventDefault();const moving=container.querySelector('.order-dragging');if(!moving||moving===row)return;container.querySelectorAll('.order-before,.order-after').forEach(el=>el.classList.remove('order-before','order-after'));const after=event.clientY>row.getBoundingClientRect().top+row.offsetHeight/2;row.classList.add(after?'order-after':'order-before');container.insertBefore(moving,after?row.nextSibling:row)});
  row.addEventListener('drop',event=>{event.preventDefault();row.classList.remove('order-before','order-after');void persistOrder(container)});
 }
 async function playPreview(entry,button){
  const video=entry.kind==='video',element=video?previewVideo:previewAudio;
  if(preview!==entry.id){
   stopPreview95();
   preview=entry.id;
   activeButton=button;
   element.src=endpoint+'/file?id='+encodeURIComponent(entry.id);
   previewPanel.hidden=false;
   previewVideo.hidden=!video;
   dock?.classList.toggle('intro-preview95',video);
  }else if(!element.paused){
   element.pause();button.textContent=playControl.textContent='▶';return;
  }
  element.loop=true;
  applyPreview95(element,entry);
  try{
   await element.play();
   if(preview===entry.id)button.textContent=playControl.textContent='Ⅱ';
  }catch(error){if(preview===entry.id)status.textContent='Preview failed: '+error.message}
  playControl.onclick=()=>void playPreview(entry,button);
 }
 previewPanel.querySelector('button[aria-label="Stop preview"]').onclick=stopPreview95;
 const defaultLabel=document.createElement('label'), defaultChannel=document.createElement('select');
 defaultChannel.setAttribute('aria-label','Default intro output channel');
 defaultChannel.dataset.help='Choose the shared output used by intro tracks set to Default. For SQ playback, choose a channel with an SQ USB destination.';
 defaultLabel.append('Default intro output ',defaultChannel);
 media.querySelector('[data-media-list="loop"]').before(defaultLabel);
 const applyLoops=document.createElement('button');
 applyLoops.type='button';applyLoops.textContent='Apply to all loops';
 defaultLabel.after(applyLoops);
 applyLoops.onclick=async()=>{
  applyLoops.disabled=defaultChannel.disabled=true;
  try{
   await request(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({action:'configure',id:'__default__',channel:defaultChannel.value,apply_loops:true})});
   changed();await list();status.textContent='Output applied to all loops';
  }catch(error){status.textContent=error.message}
  finally{applyLoops.disabled=defaultChannel.disabled=false}
 };
 defaultChannel.onchange=async()=>{
  try{
   await request(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({action:'configure',id:'__default__',channel:defaultChannel.value})});
   changed();
   status.textContent='Default intro output saved';
  }catch(error){status.textContent=error.message;await list()}
 };
 async function list(){
  
  const [entries,defaults]=await Promise.all([
   request(endpoint,{cache:'no-store'}),
   request(endpoint+'?defaults=1',{cache:'no-store'})
  ]);
  const current=defaults.default_channel;
  fillChannels(defaultChannel,current,false);
  for(const kind of ['loop','video']){
   const container=media.querySelector('[data-media-list="'+kind+'"]');container.replaceChildren();
   for(const entry of entries.filter(item=>item.kind===kind)){
    const row=document.createElement('div');row.className='media-stem-row';row.dataset.mediaId=entry.id;
    const handle=document.createElement('button');handle.type='button';handle.className='media-drag';handle.textContent='⠿';handle.title='Drag to reorder this '+kind;
    const play=document.createElement('button');play.type='button';play.className='media-play';play.textContent='▶';play.title='Preview '+entry.name;
    const stop=document.createElement('button');
    stop.type='button';
    stop.className='media-stop';
    stop.textContent='■';
    stop.title='Stop preview of '+entry.name;
    stop.setAttribute('aria-label',stop.title);
    stop.onclick=()=>{if(preview===entry.id)stopPreview95()};
    const name=document.createElement('input');name.type='text';name.value=entry.name;name.maxLength=120;name.setAttribute('aria-label','Name for '+entry.filename);
    const saveName=document.createElement('button');saveName.type='button';saveName.textContent='Save name';saveName.onclick=async()=>{try{await save(entry,{name:name.value.trim()});status.textContent='Name saved';await list()}catch(error){status.textContent=error.message}};
    const rotation=document.createElement('button');rotation.type='button';rotation.className='media-rotation'+((entry.selected!==false&&entry.selected!==0)?' is-selected':'');rotation.textContent=(entry.selected!==false&&entry.selected!==0)?'In rotation':'Excluded';rotation.setAttribute('aria-pressed',String((entry.selected!==false&&entry.selected!==0)));rotation.title='Include this '+kind+' in automatic intro rotation';rotation.onclick=async()=>{const selected=entry.selected===false||entry.selected===0;rotation.disabled=true;try{await save(entry,{selected});rotation.classList.toggle('is-selected',selected);rotation.textContent=selected?'In rotation':'Excluded';rotation.setAttribute('aria-pressed',String(selected));changed();status.textContent=selected?'Added to intro rotation':'Removed from intro rotation'}catch(error){status.textContent=error.message}finally{rotation.disabled=false}};
    const channel=document.createElement('select');channel.className='media-channel';channel.setAttribute('aria-label','Output channel for '+entry.name);fillChannels(channel,entry.channel,true);channel.onchange=async()=>{try{await save(entry,{channel:channel.value});status.textContent='Output channel saved'}catch(error){channel.value=entry.channel||'';status.textContent=error.message}};
    const pan=document.createElement('select');
    pan.setAttribute('aria-label','Headphone pan for '+entry.name);
    for(const mode of ['Mono','L','R'])option(pan,mode,mode);
    pan.value=entry.pan||'Mono';
    const level=document.createElement('input');
    level.type='range';level.min=0;level.max=100;level.value=entry.trim??100;
    level.setAttribute('aria-label','Level trim for '+entry.name);
    level.dataset.help='Match this intro track to the others by reducing its level. The show intro fader still controls the overall volume.';
    async function setLevel(changes){
     try{await save(entry,changes);status.textContent='Intro level saved'}
     catch(error){status.textContent=error.message;level.value=entry.trim??100;pan.value=entry.pan||'Mono'}
    }
    level.oninput=()=>{if(preview===entry.id)(kind==='video'?previewVideo:previewAudio).volume=Number(level.value)/100};
    level.onchange=()=>void setLevel({trim:Number(level.value)});
    pan.onchange=async()=>{await setLevel({pan:pan.value});if(preview===entry.id)applyPreview95(kind==='video'?previewVideo:previewAudio,entry)};
    const remove=document.createElement('button');remove.type='button';remove.textContent='×';remove.title='Delete '+entry.name;remove.onclick=async()=>{if(!confirm('Delete '+entry.name+' from shared intro media?'))return;remove.disabled=true;try{await request(endpoint,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'delete',id:entry.id})});changed();if(preview===entry.id)stopPreview95();await list();status.textContent=entry.name+' deleted'}catch(error){status.textContent=error.message;remove.disabled=false}};
    row.append(handle,play,stop,name,saveName,rotation,channel,pan,level,remove);container.append(row);enableDrag(row,handle,container);play.onclick=()=>void playPreview(entry,play);
   }
   if(!container.children.length)container.textContent=kind==='loop'?'No shared loops uploaded':'No shared videos uploaded';
  }
 }
 for(const form of media.querySelectorAll('form[data-upload-kind]')){
  const field=form.querySelector('input[type=file]'),name=form.querySelector('input[type=text]'),button=form.querySelector('button'),supported=extensions[form.dataset.uploadKind];
  field.addEventListener('change',()=>{const invalid=Array.from(field.files).filter(file=>!supported.has(file.name.split('.').pop().toLowerCase()));field.setCustomValidity(invalid.length?'Unsupported file: '+invalid.map(file=>file.name).join(', '):'');status.textContent=invalid.length?field.validationMessage:''});
  form.onsubmit=async event=>{event.preventDefault();if(!field.files.length)return;button.disabled=field.disabled=true;const files=Array.from(field.files),failures=[];try{for(const file of files){status.textContent='Uploading '+file.name+'…';const query=new URLSearchParams({kind:form.dataset.uploadKind,filename:file.name,name:files.length===1?name.value:''});try{await request(endpoint+'?'+query,{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file})}catch(error){failures.push(file.name+': '+error.message)}}changed();await list();status.textContent=failures.length?failures.join(' · '):'Intro media saved';if(!failures.length)form.reset()}catch(error){status.textContent=error.message}finally{button.disabled=field.disabled=false}}
 }
 function fillChannels(select,id,perTrack){
  const prefix=perTrack?'Channel: ':'';
  select.replaceChildren();
  option(select,'',perTrack?'Channel: Default':'Unassigned');
  for(const channel of channelBank)option(select,channel.id,prefix+channel.name);
  if(id&&!channelBank.some(channel=>channel.id===id)){
   option(select,id,prefix+'Unavailable output');
   select.options[select.options.length-1].disabled=true;
  }
  select.value=id||'';
 }
 function refreshChannelSelectors(){
  fillChannels(defaultChannel,defaultChannel.value,false);
  for(const select of media.querySelectorAll('select.media-channel'))fillChannels(select,select.value,true);
 }
 window.addEventListener('bandaoke-output-channels',event=>{
  channelBank=event.detail;
  refreshChannelSelectors();
 });
 window.addEventListener('storage',event=>{
  if(event.key==='bandaoke-output-channels')void loadChannels().then(refreshChannelSelectors);
 });
 loadChannels().then(()=>list()).catch(error=>{status.textContent=error.message});
})();

// Bandaoke V62 intro media rotation controls
