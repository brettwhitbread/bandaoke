<section class="panel" id="software-versions">
  <h2>Software backup and rollback</h2>
  <label for="version-label">Version name</label>
  <input id="version-label" maxlength="100" placeholder="e.g. Before mixer update">
  <button type="button" data-action="archive">Back up current version</button>
  <label for="version-list">Archived software versions</label>
  <select id="version-list"></select>
  <button type="button" data-action="restore">Roll back to selected version</button>
  <button type="button" data-action="cancel" hidden>Cancel queued rollback</button>
  <p class="note">Rollback takes effect the next time you start Bandaoke. Windows may ask for approval to update software under Program Files. Songs, shows and mixer settings stay on the PC.</p>
  <p data-host-help hidden>On the show PC, <a href="http://localhost:8765/settings" target="_top">open local Settings</a> to manage software versions.</p>
  <p role="status" aria-live="polite"></p>
</section>
<script>
(() => {
  const panel = document.querySelector('#software-versions');
  const label = panel.querySelector('input');
  const list = panel.querySelector('select');
  const message = panel.querySelector('[role=status]');
  const buttons = [...panel.querySelectorAll('button')];
  const [save, restore, cancel] = buttons;
  let state;
  function render() {
    const previous = list.value;
    list.replaceChildren();
    for (const entry of state.archives) {
      const option = new Option(entry.invalid ? entry.id + ' — unreadable' :
        new Date(entry.created).toLocaleString() + ' — ' + entry.label + ' (' + entry.count + ' files)', entry.id);
      option.disabled = !!entry.invalid;
      list.add(option);
    }
    if ([...list.options].some(o => o.value === previous && !o.disabled)) list.value = previous;
    if (!list.value) list.selectedIndex = [...list.options].findIndex(o => !o.disabled);
    save.disabled = false;
    restore.disabled = !list.value || !!state.pending;
    cancel.hidden = !state.pending;
    cancel.disabled = !state.pending;
    list.disabled = !list.options.length;
  }
  async function run(action) {
    if (!['localhost','127.0.0.1','[::1]'].includes(location.hostname)) {
      panel.querySelector('[data-host-help]').hidden = false;
      buttons.forEach(b => b.disabled = true);
      return;
    }
    if (action === 'restore' && !window.confirm('Restore ' + list.selectedOptions[0].text +
      ' on the next Bandaoke start? A copy of the current software will be saved first.')) return;
    buttons.forEach(b => b.disabled = true);
    list.disabled = true;
    message.textContent = action === 'archive' ? 'Creating and verifying archive…' : 'Checking versions…';
    try {
      const response = await fetch('http://127.0.0.1:18765/api/settings/software-versions', action ? {
        method:'POST', headers:{'Content-Type':'application/json'},
        body:JSON.stringify({action, label:label.value, id:list.value})
      } : {cache:'no-store'});
      if (response.status === 404) throw new Error('The local backup listener on port 18765 returned HTTP 404.');
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || 'Version request failed.');
      if (data.service !== 'bandaoke-settings-backup/3' || !Array.isArray(data.archives)) throw new Error('Unexpected backup service response.');
      state = data;
      if (action === 'archive') label.value = '';
      message.textContent = data.pending ? 'Queued: ' + data.pending.target +
        '. Close Bandaoke and start it again to apply.' :
        action === 'archive' ? 'Archive saved and verified.' : action === 'cancel' ? 'Rollback cancelled.' :
        data.archives.length ? '' : 'No versions archived yet.';
    } catch (e) {
      message.textContent = e.message + ' Refresh Settings to reload the archive list.';
    } finally {
      if (state) render();
    }
  }
  buttons.forEach(b => b.addEventListener('click', () => run(b.dataset.action)));
  run();
})();
</script>
