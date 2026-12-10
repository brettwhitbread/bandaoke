(() => {
 const selector = 'button,input,select,textarea,summary,[role="button"]';
 const help = document.createElement('div');
 help.setAttribute('role', 'tooltip');
 help.hidden = true;
 Object.assign(help.style, {position:'fixed',zIndex:'2147483647',maxWidth:'min(380px, 90vw)',
  padding:'8px 10px',background:'#fff',color:'#000',border:'1px solid #ff72d5',
  borderRadius:'5px',font:'13px system-ui',pointerEvents:'none',whiteSpace:'normal'});
 document.body.append(help);
 const hoverDelay = 500;
 let active, pending, alt = false;
 const nativeTitles = new Map();

 function restoreTitles() {
  for (const [element, title] of nativeTitles) {
   if (element.getAttribute('title') !== '') continue;
   if (title === null) element.removeAttribute('title');
   else element.setAttribute('title', title);
  }
  nativeTitles.clear();
 }

 function suppressTitles(target) {
  for (let element = target; element; element = element.parentElement) {
   if (!active.contains(element)) {
    if (element.closest('[title]') && !active.hasAttribute('title')) {
     nativeTitles.set(active, null);
     active.setAttribute('title', '');
    }
    break;
   }
   if (element.hasAttribute('title')) {
    const title = element.getAttribute('title');
    if (title && !nativeTitles.has(element)) {
     nativeTitles.set(element, title);
     element.setAttribute('title', '');
    }
    if (element === active) break;
   }
  }
 }

 function clearHover() {
  clearTimeout(pending);
  pending = undefined;
  restoreTitles();
  active = null;
  help.hidden = true;
 }
 const details = {
  introMediaToggle:'Open media controls for stems, karaoke video and shared intro clips so you can prepare playback from one place.',
  tempoToggle:'Open the tempo and bar grid so lyrics, notes and chords can be pinned to the same song beat.',
  instrument:'Choose the channel you play so the notation for that part follows the current song.',
  view:'Choose the notation format you read on stage. Your chosen format is used again when the next song supports it.',
  zoom:'Change how much of the timeline you can see. Zoom in to position a pin precisely or out to scan the arrangement.',
  height:'Change the track row height to balance waveform legibility and the number of visible tracks.',
  videoWidth:'Set the video preview width as a percentage of the workspace to leave room for the timeline.',
  videoRemove:'Remove this karaoke video from the current preparation. Save the song to retain the change.',
  save:'Save these preparation changes so the next load uses the same media, timing and channel assignments.'
 };
 function label(control) {
  return (control.getAttribute('aria-label') || control.labels?.[0]?.textContent?.trim() ||
   control.getAttribute('placeholder') || (control.matches('button,summary,[role="button"]') ? control.textContent.trim() : '') ||
   control.getAttribute('name') || control.id?.replace(/([a-z])([A-Z])/g,'$1 $2') || 'Control').replace(/\s+/g,' ');
 }
 function update() {
  if (!active?.isConnected) { help.hidden = true; return; }
  const name = label(active);
  const short = (active.getAttribute('title') || nativeTitles.get(active)) || (active.matches('select') ? 'Choose ' + name : name);
  let long = active.dataset.help || details[active.id];
  if (/^beat\s*[ab](?:\s|$)/i.test(name) || /^(?:set|mark|pin)?beat[ab]$/i.test(active.id)) {
   long = 'Mark Beat A and Beat B at known beat positions. Their spacing gives Calc BPM an initial beat and bar grid so later pinning starts close to the recording.';
  }
  if (/^calc bpm$/i.test(name)) long = 'Calculate the initial BPM from Beat A and Beat B so the grid starts close to the recording before you refine individual pins.';
  if (!long) {
   const heading = active.closest('section,form,fieldset')?.querySelector('legend,h2,h3')?.textContent.trim();
   long = active.matches('input,select,textarea') ?
    'Set ' + name + ' to control how ' + (heading || 'this part of the page') + ' is configured.' :
    'Use ' + name + ' to apply this action in ' + (heading || 'the current page') + '.';
  }
  help.textContent = alt ? long : short;
  const rectangle = active.getBoundingClientRect();
  help.hidden = false;
  help.style.left = Math.max(4, Math.min(rectangle.left, innerWidth - help.offsetWidth - 6)) + 'px';
  help.style.top = (rectangle.bottom + help.offsetHeight + 8 < innerHeight ? rectangle.bottom + 4 :
   Math.max(4, rectangle.top - help.offsetHeight - 4)) + 'px';
 }
 document.addEventListener('pointerover', event => {
  const control = event.target.closest?.(selector);
  if (!control) return;
  if (control !== active) {
   clearHover();
   active = control;
   pending = setTimeout(() => {
    pending = undefined;
    update();
   }, hoverDelay);
  }
  alt = event.altKey;
  suppressTitles(event.target);
 });
 document.addEventListener('pointerout', event => {
  if (active && !active.contains(event.relatedTarget)) clearHover();
 });
 function setAlt(event) {
  if (event.key !== 'Alt') return;
  alt = event.type === 'keydown';
  if (!help.hidden) update();
 }
 document.addEventListener('keydown', setAlt);
 document.addEventListener('keyup', setAlt);
 window.addEventListener('blur', () => { clearHover(); alt = false; });

 window.bandaokeConfirm95 = (message, accept = 'OK') => {
  const dialog = document.createElement('dialog');
  const form = document.createElement('form');
  form.method = 'dialog';
  const text = document.createElement('p');
  text.textContent = message;
  const yes = document.createElement('button');
  yes.textContent = accept;
  yes.value = 'yes';
  const cancel = document.createElement('button');
  cancel.textContent = 'Cancel';
  cancel.value = 'cancel';
  cancel.autofocus = true;
  form.append(text, yes, ' ', cancel);
  dialog.append(form);
  document.body.append(dialog);
  if (!dialog.showModal) { dialog.remove(); return Promise.resolve(confirm(message)); }
  return new Promise(resolve => {
   dialog.onclose = () => { resolve(dialog.returnValue === 'yes'); dialog.remove(); };
   dialog.showModal();
  });
 };
})();
