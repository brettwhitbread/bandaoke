(() => {
 const label = element => element.textContent.trim().replace(/\s+/g, ' ').toLowerCase();
 async function json(url, body){
  const response = await fetch(url, body ? {
   method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
  } : {cache:'no-store'});
  const result = await response.json();
  if(!response.ok) throw Error(result.error || 'Show tools request failed');
  return result;
 }
 const request = window.fetch.bind(window);
 let overridePrompt = Promise.resolve();
 function promptOverride(message){
  const task = overridePrompt.then(() => new Promise(resolve => {
   const dialog = document.createElement('dialog');
   dialog.innerHTML = '<form method="dialog"><strong>Song limit reached</strong><p></p><div style="display:flex;gap:5px"><button value="cancel" autofocus>Cancel</button><button value="schedule">Schedule Anyway</button></div></form>';
   dialog.querySelector('p').textContent = message;
   document.body.append(dialog);
   dialog.addEventListener('close', () => {
    const approved = dialog.returnValue === 'schedule';
    dialog.remove();
    resolve(approved);
   }, {once:true});
   dialog.showModal();
  }));
  overridePrompt = task.catch(() => {});
  return task;
 }
 window.fetch = async (input, options) => {
  const response = await request(input, options);
  if(response.status !== 409 || !options?.body || typeof options.body !== 'string') return response;
  const url = new URL(input instanceof Request ? input.url : input, location.href);
  if(url.origin !== location.origin || url.pathname !== '/api/action') return response;
  let body, warning;
  try{ body = JSON.parse(options.body); warning = await response.clone().json(); }
  catch{ return response; }
  if(warning.code !== 'song_limit' || body.override_song_limit || !['add','approve','edit'].includes(body.action)) return response;
  if(!await promptOverride(warning.error)) return response;
  return request(input, {...options, body:JSON.stringify({...body, override_song_limit:true, limit_show_id:warning.show_id})});
 };

 function install(){
  const original = [...document.querySelectorAll('button')].find(button => label(button) === 'clear visible show queue');
  if(!original) return;
  const current = original.cloneNode(false);
  current.removeAttribute('onclick');
  current.type = 'button';
  current.textContent = 'Clear Current Show';
  original.replaceWith(current);
  const chat = document.createElement('button');
  const archives = document.createElement('button');
  const reset = document.createElement('button');
  for(const button of [chat, archives, reset]){
   button.type = 'button';
   button.className = current.className;
   button.style.margin = '0';
  }
  chat.textContent = 'Clear Chat';
  archives.textContent = 'Clear archived shows';
  reset.textContent = 'Reset Limits';
  const row = document.createElement('div');
  row.style.cssText = 'display:flex;flex-wrap:wrap;gap:5px;align-items:center';
  current.style.margin = '0';
  current.replaceWith(row);
  row.append(current, chat, archives, reset);

  async function run(button, action, confirmValue, extra={}){
   button.disabled = true;
   try{
    await json('/api/shows/action', {action, confirm:confirmValue, ...extra});
    if(action !== 'clear_chat') location.reload();
    else {
     button.textContent = 'Chat cleared';
     setTimeout(() => { button.textContent = 'Clear Chat'; }, 1400);
    }
   }catch(error){ window.alert(error.message); }
   finally{ button.disabled = false; }
  }
  current.onclick = async () => {
   try{
    const shows = await json('/api/shows');
    const show = shows.find(item => item.active === 1 || item.active === true);
    if(!show) throw Error('No current show found');
    if(!window.confirm('Clear "' + show.name + '"? This removes the current queue, requests and performance history.')) return;
    if(!window.confirm('Final warning: permanently clear the data for "' + show.name + '"?')) return;
    await run(current, 'clear_current', 'CLEAR_CURRENT_SHOW', {show_id:show.id});
   }catch(error){ window.alert(error.message); }
  };
  reset.onclick = async () => {
   try{
    const shows = await json('/api/shows');
    const show = shows.find(item => item.active === 1 || item.active === true);
    if(!show) throw Error('No current show found');
    if(window.confirm('Reset per-song counts for "' + show.name + '"? Guest request limits, the queue and performance history stay in place.'))
     await run(reset,'reset_song_limits','RESET_SONG_LIMITS',{show_id:show.id});
   }catch(error){ window.alert(error.message); }
  };
  chat.onclick = () => {
   if(window.confirm('Clear all team chat messages and reset the problem alert?'))
    void run(chat, 'clear_chat', 'CLEAR_TEAM_CHAT');
  };
  archives.onclick = () => {
   if(window.confirm('Permanently delete every archived show and its data? The current show will be kept.'))
    void run(archives, 'clear_archived', 'CLEAR_ARCHIVED_SHOWS');
  };
 }
 install();
 new MutationObserver(install).observe(document.body, {childList:true, subtree:true});
})();
