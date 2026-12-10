(() => {
 const media = document.getElementById('introMedia');
 const status = document.getElementById('introMediaStatus');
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
    row.append(name,button);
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
