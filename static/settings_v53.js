(() => {
 const section = document.createElement('section');
 section.className = 'card';
 section.innerHTML = [
  '<h2>Backups and Cloudflare</h2>',
  '<p><button type="button" id="clearBackupsV53">Clear backups</button></p>',
  '<form id="routingSettingsV53" autocomplete="off">',
  '<p><label>Cloudflare routing control URL <input name="url" type="url" placeholder="Keep existing URL"></label></p>',
  '<p><label>Cloudflare routing secret <input name="secret" type="password" autocomplete="new-password"></label></p>',
  '<button>Save Cloudflare settings</button></form>',
  '<p role="status" id="settingsNoticeV53"></p>'
 ].join('');
 (document.querySelector('main') || document.body).append(section);
 const notice = section.querySelector('[role=status]');
 const form = section.querySelector('form');
 const backup = section.querySelector('#clearBackupsV53');
 noteLocalAvailability();
 function noteLocalAvailability(){
  if(['localhost','127.0.0.1','[::1]'].includes(location.hostname)) return;
  for(const control of section.querySelectorAll('input,button')) control.disabled = true;
  notice.textContent = 'Open Settings on the show PC at http://localhost:8765 to edit these settings.';
 }
 async function send(button, body){
  button.disabled = true;
  notice.textContent = 'Working…';
  try{
   const response = await fetch('/api/settings', {
    method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)
   });
   const result = await response.json();
   if(!response.ok) throw Error(result.error || 'Settings could not be saved');
   notice.textContent = body.action === 'save_routing' ? 'Cloudflare settings saved.' :
    'Backups cleared (' + result.removed + ' items).';
   if(body.action === 'save_routing') form.reset();
  }catch(error){ notice.textContent = error.message; }
  finally{ button.disabled = false; }
 }
 form.onsubmit = event => {
  event.preventDefault();
  void send(form.querySelector('button'), {action:'save_routing', url:form.elements.url.value, secret:form.elements.secret.value});
 };
 backup.onclick = () => {
  if(window.confirm('Delete local show, song replacement and installer backups? Deleted songs and the live show data will be kept.'))
   void send(backup, {action:'clear_backups', confirm:'CLEAR_BACKUPS'});
 };
})();
