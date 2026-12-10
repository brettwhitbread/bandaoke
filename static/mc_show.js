(() => {
 const anchor = document.getElementById('mcPlayback');
 if (!anchor) return;
 const style = document.createElement('style');
 style.textContent = '#mcPlayback button.loading-pulse{background:#13a34a!important;border-color:#73ffa0!important;color:#06150a!important;opacity:1!important;cursor:wait;animation:mc-loading95 .85s ease-in-out infinite alternate}@keyframes mc-loading95{from{box-shadow:0 0 4px #25ec70}to{box-shadow:0 0 17px #25ec70}}';
 anchor.append(style);
 const controls = document.createElement('div');
 controls.className = 'row';
 const status = document.createElement('small');
 status.setAttribute('role', 'status');
 const buttons = new Map();
 let entry = null;
 let song = '';
 window.updateMCStage95 = performer => {
  entry = performer?.id ?? null;
  song = performer?.song ?? '';
  render();
 };
 let busy = false;
 let transport = null;

 async function remote(data) {
  const response = await fetch('/api/operator/show-remote', {
   method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(data)
  });
  const result = await response.json();
  if (!response.ok) throw Error(result.error || 'Transport unavailable');
  return result;
 }

 for (const target of ['song', 'intro']) {
  const group = document.createElement('fieldset');
  const label = document.createElement('legend');
  label.textContent = target === 'song' ? 'Song' : 'Intro';
  group.append(label);
  for (const verb of ['Play','Pause']) {
   const command = target + '-' + verb.toLowerCase();
   const button = document.createElement('button');
   button.type = 'button';
   button.textContent = {Play:'▶',Pause:'⏸',Stop:'■'}[verb];
   button.title = verb + ' ' + target;
   button.setAttribute('aria-label', verb + ' ' + target);
   button.disabled = true;
   button.onclick = async () => {
    if (button.disabled || busy) return;
    const leader = window.parent.document.getElementById('page-band-leader-new');
    if (verb === 'Play') leader?.contentWindow?.unlockShowAudio?.();
    busy = true;
    render();
    try {
     transport = await remote({action:command, entry});
     status.textContent = transport.result;
    } catch (error) {
     status.textContent = error.message;
    } finally {
     busy = false;
     render();
    }
   };
   buttons.set(command, button);
   group.append(button);
  }
  controls.append(group);
 }
 const panel=document.createElement('div');
 panel.style.display='grid';
 panel.style.gap='5px';
 panel.style.minWidth='0';
 status.style.display='block';
 status.style.whiteSpace='normal';
 controls.style.flexWrap='wrap';
 panel.append(status,controls);
 anchor.append(panel);

 function render() {
  const available = !busy && transport?.online && !transport.pending;
  const state = transport?.controls || {};
  const sameStage = entry !== null && state.stageEntry === entry && state.stageSong === song;
  const loading = entry !== null && ((!sameStage && transport?.online !== false) || (sameStage && state.stageStatus === 'loading'));
  for (const [command, button] of buttons) {
   button.disabled = !(available && state[command] && (!command.startsWith('song-') || sameStage));
  }
  const start = buttons.get('song-play');
  start.disabled ||= loading;
  start.textContent = loading ? 'LOADING' : '\u25B6';
  start.title = loading ? 'Loading song' : 'Start song';
  start.setAttribute('aria-busy', String(loading));
  start.setAttribute('aria-label', loading ? 'Loading song' : 'Start song');
  start.classList.toggle('loading-pulse', loading);
  if (sameStage && ['failed','unavailable'].includes(state.stageStatus)) {
   status.textContent = state.stageStatus === 'failed' ? 'Song preparation failed. Check PC Band Leader.' : 'No unique saved song match.';
  }
 }

 async function poll() {
  try {
   const [next, response] = await Promise.all([remote({action:'status'}), fetch('/api/state', {cache:'no-store'})]);
   if (!response.ok) throw Error('MC queue unavailable');
   const queue = await response.json();
   window.updateMCStage95(queue.performing?.[0]);
   if (!busy) {
    transport = next;
    const controls=next.controls || {};
    if(!next.online)status.textContent='Waiting for show PC transport';
    else if(controls.stageEntry==null)status.textContent='';
    else if(!next.pending && controls.stageEntry===entry && controls.stageSong===song && controls.stageStatus==='ready')
     status.textContent=controls.stageDetail || 'Ready to start';
    else status.textContent=next.result;
   }
  } catch (error) {
   transport = null;
   status.textContent = error.message;
  } finally {
   render();
   setTimeout(poll, 650);
  }
 }
 poll();
})();

// Bandaoke workspace update V24

// Bandaoke workspace update V25

// Bandaoke workspace update V53

// Bandaoke workspace update V54
