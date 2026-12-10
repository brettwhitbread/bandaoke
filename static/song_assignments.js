'use strict';

const byId = id => document.getElementById(id);
const selector = byId('songs');
const editor = byId('editor');
const dialog = byId('assign');
const status = message => { byId('status').textContent = message; };
let record;
let sourceToAssign;
let dirty = false;
let busy = false;

async function request(path, payload) {
  const response = await fetch('/api/song-assignments' + path, payload === undefined
    ? { cache: 'no-store' }
    : { method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload) });
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || 'HTTP ' + response.status);
  return data;
}

function changed() {
  dirty = true;
  status('Unsaved assignments');
}

function render() {
  const sources = byId('sources');
  const channels = byId('channels');
  sources.replaceChildren();
  channels.replaceChildren();
  const sourceNames = new Map(record.sources.map(source => [source.id, source.name]));
  for (const source of record.sources) {
    const row = document.createElement('li');
    const button = document.createElement('button');
    button.textContent = 'Assign';
    button.onclick = () => {
      sourceToAssign = source.id;
      dialog.returnValue = '';
      byId('name').value = '';
      dialog.showModal();
    };
    row.append(source.name + ' ', button);
    sources.append(row);
  }
  for (const channel of record.channels) {
    const row = channels.insertRow();
    row.insertCell().textContent = channel.name;
    row.insertCell().textContent = sourceNames.get(channel.source) || 'Missing source';
    const destination = document.createElement('input');
    destination.setAttribute('aria-label', 'Output destination for ' + channel.name);
    destination.value = channel.destination || '';
    destination.maxLength = 120;
    destination.oninput = () => { channel.destination = destination.value; changed(); };
    row.insertCell().append(destination);
    const remove = document.createElement('button');
    remove.textContent = 'Remove';
    remove.onclick = () => {
      record.channels = record.channels.filter(entry => entry !== channel);
      render();
      changed();
    };
    row.insertCell().append(remove);
  }
}

async function refreshHistory(id) {
  const history = await request('/history?id=' + encodeURIComponent(id));
  const revisions = byId('revisions');
  revisions.replaceChildren();
  for (const revision of history.revisions) revisions.add(new Option(revision, revision));
  byId('restore').disabled = !history.revisions.length;
}

async function load(id) {
  busy = true;
  editor.disabled = selector.disabled = true;
  try {
    const next = await request('/song?id=' + encodeURIComponent(id));
    record = next;
    dirty = false;
    render();
    byId('restore').disabled = true;
    await refreshHistory(id);
    status('Loaded revision ' + record.revision);
  } catch (error) {
    if (record) selector.value = record.id;
    status(error.message);
  } finally {
    busy = selector.disabled = false;
    editor.disabled = !record;
  }
}

selector.onchange = () => {
  if (dirty && !confirm('Discard unsaved assignments?')) {
    selector.value = record.id;
    return;
  }
  load(selector.value);
};

dialog.onclose = () => {
  const name = byId('name').value.trim();
  if (dialog.returnValue !== 'assign' || !name) return;
  record.channels.push({ name, source: sourceToAssign, destination: '' });
  render();
  changed();
};

byId('save').onclick = async () => {
  if (busy || !dirty) return;
  busy = editor.disabled = selector.disabled = true;
  try {
    record = await request('/save', {
      id: record.id, revision: record.revision, channels: record.channels
    });
    dirty = false;
    render();
    await refreshHistory(record.id);
    status('Saved revision ' + record.revision);
  } catch (error) {
    status(error.message);
  } finally {
    busy = editor.disabled = selector.disabled = false;
  }
};

byId('restore').onclick = async () => {
  if (busy) return;
  if (dirty) {
    status('Save or reload the current assignments before restoring a revision.');
    return;
  }
  const revision = Number(byId('revisions').value);
  if (!revision || !confirm('Restore preparation from revision ' + revision + '?')) return;
  busy = editor.disabled = selector.disabled = true;
  try {
    record = await request('/restore', {
      id: record.id, revision: record.revision, restore_revision: revision
    });
    render();
    await refreshHistory(record.id);
    status('Restored as revision ' + record.revision);
  } catch (error) {
    status(error.message);
  } finally {
    busy = editor.disabled = selector.disabled = false;
  }
};

window.addEventListener('beforeunload', event => {
  if (dirty) event.preventDefault();
});

(async () => {
  const catalog = await request('/catalog');
  for (const song of catalog.songs) {
    selector.add(new Option(song.title || song.id, song.id));
  }
  if (selector.value) await load(selector.value);
  else status('Save or import a song in Song Storage first.');
})().catch(error => status(error.message));
