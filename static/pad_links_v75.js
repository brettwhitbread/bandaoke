(() => {
  const tablist = document.querySelector('[role="tablist"]');
  if (!tablist) return;
  const roles = { 'musician-new': 'musician', musician: 'musician', guest: 'guest', kiosk: 'kiosk' };
  const row = document.createElement('div');
  row.id = 'standalone-pad-links';
  row.setAttribute('aria-live', 'polite');
  row.style.cssText = 'padding:7px 12px;color:#f4eaf6;font:14px system-ui;overflow-wrap:anywhere';
  tablist.closest('header').after(row);
  row.hidden = true;
  let addresses;
  let loading;

  function render() {
    const active = tablist.querySelector('[aria-selected="true"]')?.dataset.tab;
    const role = roles[active];
    row.hidden = !role;
    if (!role) return;
    if (!addresses) {
      row.textContent = 'Loading standalone pad address…';
      if (!loading) {
        loading = fetch('/api/operator/pad-links', { cache: 'no-store' })
          .then(response => {
            if (!response.ok) throw Error('Pad addresses unavailable');
            return response.json();
          })
          .then(data => { addresses = data; render(); })
          .catch(() => { row.textContent = 'Standalone pad addresses unavailable. Reload the workspace to retry.'; });
      }
      return;
    }
    const urls = addresses[role] || [];
    if (!urls.length) {
      row.textContent = 'Standalone pad address unavailable. Check the Bandaoke server window.';
      return;
    }
    row.replaceChildren(document.createTextNode('Open on a pad '));
    for (const url of urls) {
      const link = document.createElement('a');
      link.href = url;
      link.textContent = url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      link.style.cssText = 'margin-inline-start:8px;color:#ff9cdd';
      row.append(link);
    }
  }

  new MutationObserver(render).observe(tablist, {
    attributes: true, subtree: true, attributeFilter: ['aria-selected'],
  });
  render();
})();
