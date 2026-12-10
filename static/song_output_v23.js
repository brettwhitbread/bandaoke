(() => {
 const video = document.getElementById('songVideo');
 const caption = document.getElementById('songCaption');
 const title = document.getElementById('songTitle');
 const artist = document.getElementById('songArtist');
 const guest = document.getElementById('songGuest');
 const qr = document.querySelector('.show-qr');
 const showCode = document.getElementById('showCode');
 const params = new URLSearchParams(location.search);
 const mainOutput = params.has('main');
 const introOutput = params.has('intro');
 document.body.classList.toggle('intro-output',introOutput);
 document.getElementById('popout').hidden = window === window.top || mainOutput;
 let source = '', objectURL = '';
 let introFallback='';
 async function loadFallback(){
  try{
   const response=await fetch('/api/operator/intro-media',{cache:'no-store'});
   if(response.ok){
    const clip=(await response.json()).find(item=>item.kind==='video');
    introFallback=clip?'/api/operator/intro-media/file?id='+encodeURIComponent(clip.id):'';
   }
  }catch{}
 }
 if(introOutput){loadFallback();setInterval(loadFallback,5000)}
 async function loadVideo(url){
  video.pause();
  if(objectURL){URL.revokeObjectURL(objectURL);objectURL=''}
  if(!url){video.removeAttribute('src');video.load();return}
  let blob;
  try{
   if(!introOutput && window.caches){
    const cached=await (await caches.open('bandaoke-upcoming-v33')).match(url);
    if(cached)blob=await cached.blob();
   }
  }catch{}
  if(source!==url)return;
  if(blob)objectURL=URL.createObjectURL(blob);
  video.src=objectURL||url;
  video.load();
 }
 let sample = null;

 function render(now) {
  const active = sample && now - sample.received < 2000 ? sample : null;
  const mode = active?.view?.mode;
  const onSong = mode==='song' && (!introOutput || active.view.performanceCut);
  const onIntro = mode==='holding' || (introOutput && mode==='intro');
  const view = onSong||onIntro ? active.view : null;
  const introVisual = !onSong && (onIntro||introOutput);
  document.body.classList.toggle('intro-output',introVisual);
  qr.hidden = false;
  const url = view?.url || (introVisual?introFallback:'');
  if (url !== source) {
   source = url;
   void loadVideo(url);
  }
  video.hidden = !url;
  const label = view?.caption ?? (introOutput ? 'Show intro' : 'Waiting for Band Leader');
  const parts = label.split('\n');
  const song = parts[0];
  const artistName = parts.length >= 3 ? parts[1] : '';
  const guestName = parts.length >= 3 ? parts.slice(2).join(' ') : parts[1] || '';
  for (const [node, value] of [[title, song], [artist, artistName], [guest, guestName]]) {
   if (node.textContent !== value) node.textContent = value;
   node.hidden = !value;
  }
  caption.hidden = !song && !artistName;
  if (!url || video.readyState < 1) return;
  video.loop = introVisual;
  video.style.opacity=video.loop&&view?.fadeIn?String(Math.min(1,view.position+active.age+(now-active.received)/1000)):'1';
  const rate=view?.rate||1;
  if (video.playbackRate !== rate) video.playbackRate = rate;
  if (video.loop) {
   if (video.paused) video.play().catch(() => {});
   return;
  }
  const elapsed = active.age + (now - active.received) / 1000;
  const predicted = view.position + (view.playing ? elapsed * view.rate : 0);
  const loop = video.loop && Number.isFinite(video.duration) && video.duration > 0;
  const time = Math.max(0, loop ? predicted % video.duration : predicted);
  if (!video.seeking && Math.abs(video.currentTime - Math.min(video.duration || Infinity, time)) > (view.playing ? .16 : .04)) {
   video.currentTime = time;
  }
  if (view.playing && predicted >= 0 && (loop || time < video.duration)) {
   if (video.paused) video.play().catch(() => {});
  } else if (!video.paused) video.pause();
 }

 async function poll() {
  const sent = performance.now();
  try {
   const response = await fetch('/api/song-output/state', {cache:'no-store'});
   if (!response.ok) throw Error('Song Output requires MC sign-in');
   const data = await response.json();
   const received = performance.now();
   sample = data.output ? {...data.output, received, age:data.output.age + (received - sent) / 2000} : null;
   showCode.textContent = data.show_code || '----';
  } catch {
   sample = null;
  } finally {
   const view = sample?.view;
   const delay = view?.mode === 'song' && view.playing ? 55 : view?.url && view.playing ? 350 : 500;
   setTimeout(poll, delay);
  }
 }
 setInterval(() => render(performance.now()), 32);
 poll();
})();

// Bandaoke workspace update V24

// Bandaoke workspace update V30

// Bandaoke workspace update V31

// Bandaoke workspace update V32

// Bandaoke workspace update V33

// Bandaoke workspace update V34

// Bandaoke workspace update V49
