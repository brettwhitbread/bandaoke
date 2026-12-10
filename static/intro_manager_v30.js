(() => {
 const media = document.getElementById('introMedia');
 const status = document.getElementById('introMediaStatus');
 const extensions = {
  loop: new Set(['mp3','wav','ogg','opus','flac','m4a','aac','mp4','webm']),
  video: new Set(['mp4','webm','m4v','mov','ogv'])
 };
 const endpoint = '/api/operator/intro-media';
 async function request(url, options) {
  const response = await fetch(url, options);
  const result = await response.json();
  if (!response.ok) throw Error(result.error || 'Intro Media unavailable');
  return result;
 }
 function changed() {
  try { localStorage.setItem('intro-media-update', String(Date.now())); } catch {}
 }
 async function list() {
  const entries = await request(endpoint, {cache:'no-store'});
  for (const kind of ['loop','video']) {
   const container = media.querySelector('[data-media-list="'+kind+'"]');
   container.replaceChildren();
   for (const entry of entries.filter(item => item.kind === kind)) {
    const row = document.createElement('form');
    const name = document.createElement('input');
    name.value = entry.name;
    name.maxLength = 120;
    name.required = true;
    name.setAttribute('aria-label', 'Name for '+entry.filename);
    const button = document.createElement('button');
    button.textContent = 'Save name';
    const remove = document.createElement('button');
    remove.type = 'button';
    remove.textContent = 'Delete';
    remove.onclick = async () => {
     if (!confirm('Delete '+entry.name+' from shared intro media?')) return;
     remove.disabled = true;
     try {
      await request(endpoint, {method:'POST',headers:{'Content-Type':'application/json'},
       body:JSON.stringify({action:'delete',id:entry.id})});
      changed();
      await list();
      status.textContent = entry.name+' deleted';
     } catch(error) {status.textContent=error.message; remove.disabled=false;}
    };
    row.append(name,button,remove);
    row.onsubmit = async event => {
     event.preventDefault();
     button.disabled = true;
     try {
      await request(endpoint, {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:entry.id,name:name.value})});
      changed();
      status.textContent = 'Name saved';
     } catch(error) { status.textContent = error.message; }
     finally { button.disabled = false; }
    };
    container.append(row);
   }
   if (!container.children.length) container.textContent = kind === 'loop' ? 'No shared loops uploaded' : 'No shared videos uploaded';
  }
 }
 for (const form of media.querySelectorAll('form[data-upload-kind]')) {
  const field = form.querySelector('input[type=file]');
  const name = form.querySelector('input[type=text]');
  const button = form.querySelector('button');
  const supported = extensions[form.dataset.uploadKind];
  field.addEventListener('change', () => {
   const invalid = Array.from(field.files).filter(file => !supported.has(file.name.split('.').pop().toLowerCase()));
   field.setCustomValidity(invalid.length ? 'Unsupported file: '+invalid.map(file=>file.name).join(', ') : '');
   status.textContent = invalid.length ? field.validationMessage : '';
  });
  form.onsubmit = async event => {
   event.preventDefault();
   if (!field.files.length) return;
   button.disabled = field.disabled = true;
   const files = Array.from(field.files);
   const failures = [];
   try {
    for (const file of files) {
     status.textContent = 'Uploading '+file.name+'…';
     const query = new URLSearchParams({kind:form.dataset.uploadKind,filename:file.name,name:files.length===1?name.value:''});
     try { await request(endpoint+'?'+query,{method:'POST',headers:{'Content-Type':'application/octet-stream'},body:file}); }
     catch(error) { failures.push(file.name+': '+error.message); }
    }
    changed();
    await list();
    status.textContent = failures.length ? failures.join(' · ') : 'Intro media saved';
    if (!failures.length) form.reset();
   } catch(error) { status.textContent = error.message; }
   finally { button.disabled = field.disabled = false; }
  };
 }
 list().catch(error => { status.textContent = error.message; });
})();

// Bandaoke workspace update V34
