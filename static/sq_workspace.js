(() => {
  const key = 'sq-mixer';
  function mount() {
    if (document.getElementById('sq-desk-tab')) return;
    const leader = document.querySelector('[data-tab="band-leader"]') || [...document.querySelectorAll('nav button,nav a,.tabs button,.tabs a')].find(el => el.textContent.trim().toLowerCase() === 'band leader');
    if (!leader) return;
    const tab = document.createElement('button');
    tab.id = 'sq-desk-tab';
    tab.type = 'button';
    tab.textContent = 'Mixer';
    tab.setAttribute('role', 'tab');
    tab.setAttribute('aria-selected', 'false');
    tab.className = leader.className;
    leader.after(tab);
    const nav=leader.parentElement;
    nav.classList.add('sq-workspace-tabs');
    const style = document.createElement('style');
    style.textContent = `
      .sq-workspace-tabs.sq-workspace-tabs {
        display: flex;
        flex-wrap: nowrap;
        justify-content: flex-start;
        gap: clamp(4px, .55vw, 10px);
        max-width: 100%;
        overflow-x: auto;
        white-space: nowrap;
        scrollbar-width: thin;
      }
      .sq-workspace-tabs.sq-workspace-tabs > :is(button, a, [role="tab"]) {
        box-sizing: border-box;
        flex: 1 0 auto;
        width: auto;
        min-width: 0;
        margin-inline: 0;
        padding-inline: clamp(8px, 1vw, 16px);
        white-space: nowrap;
      }
    `;
    document.head.append(style);
    let frame = null;
    const panel = document.querySelector('#panels,.panels') || document.body;
    function toggle(show) {
      if (!frame && show) {
        frame = document.createElement('iframe');
        frame.title = 'SQ Mixer';
        frame.src = '/static/sq_desk.html?v=sq-ipad-layout-1';
        frame.style.cssText = 'position:absolute;inset:0;width:100%;height:100%;border:0;background:#161b20;z-index:100;';
        panel.append(frame);
        frame.onload = () => notify();
      }
      if (frame) {
        frame.style.display = show ? 'block' : 'none';
        if (show && panel === document.body) {
          const top = leader.parentElement.getBoundingClientRect().bottom;
          frame.style.top = top + 'px';
          frame.style.height = 'calc(100% - ' + top + 'px)';
        }
        notify();
      }
      tab.setAttribute('aria-selected', String(show));
      if (show) {
        for (const t of leader.parentElement.querySelectorAll('[aria-selected=true]')) if (t !== tab) t.setAttribute('aria-selected', 'false');
      }
    }
    function notify() {
      frame?.contentWindow?.postMessage({
        sqDeskVisible: frame.style.display !== 'none'
      }, location.origin);
    }
    tab.onclick = e => {
      e.preventDefault();
      e.stopPropagation();
      toggle(true);
      history.replaceState(null, '', '#' + key);
    };
    document.addEventListener('click', e => {
      if (!tab.contains(e.target) && leader.parentElement.contains(e.target) && e.target.closest('a,button')) toggle(false);
    }, true);
    window.addEventListener('hashchange', () => toggle(location.hash === '#' + key));
    window.addEventListener('message', e => {
      if (e.origin === location.origin && e.data?.type === 'bandaoke-tab') toggle(e.data.tab === key);
    });
    if (location.hash === '#' + key) toggle(true);
  }
  mount();
  new MutationObserver(mount).observe(document.body, {
    childList: true,
    subtree: true
  });
})();
