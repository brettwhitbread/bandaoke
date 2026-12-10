(() => {
 const role=location.pathname.endsWith('/musician_new.html')?'musician':document.currentScript.dataset.role;
 if(role==='prototype')document.querySelectorAll('.chatbox').forEach(box=>box.hidden=true);
 if(role!=='mc' && parent!==window && document.referrer && new URL(document.referrer).origin===location.origin &&
    parent.document.querySelector('script[data-role="workspace"][src*="team_chat_v13"]'))return;
 const dock=document.createElement('aside');
 dock.id='teamDock';dock.setAttribute('aria-label','Team chat');
 dock.innerHTML='<form><button type="button" class="history" aria-expanded="true">Team chat</button><span class="preview" role="status">Connecting…</span><button type="button" class="problem" aria-pressed="false">PROBLEM</button><input class="sender" maxlength="32" required aria-label="Your name"><input class="message" maxlength="240" required placeholder="Message the team" aria-label="Team message"><button>Send</button></form><div class="log" role="log"></div>';
 const el=s=>dock.querySelector(s),problem=el('.problem'),preview=el('.preview'),log=el('.log'),input=el('.message'),name=el('.sender');
 document.body.append(dock);
 const style=document.createElement('link');style.rel='stylesheet';style.href='/static/team_dock_v13.css?v=25';document.head.append(style);
 function defaultName(){return ({musician:'Musician',leader:'Band Leader',mc:'MC',prototype:'Musician'})[role] || (/band-leader/.test(location.hash)?'Band Leader':/musician/.test(location.hash)?'Musician':'MC');}
 name.value=defaultName();let custom=false;name.oninput=()=>custom=true;
 window.addEventListener('hashchange',()=>{if(!custom)name.value=defaultName()});
 new ResizeObserver(()=>document.documentElement.style.setProperty('--dock-height',dock.offsetHeight+'px')).observe(dock);
 let last=null, generation=null, sending=false,token='',signature='';
 function accept(d){
  if(generation!==null&&d.generation<generation)return;
  if(d.generation!==generation){generation=d.generation;last=null;dock.classList.remove('new')}
  const newest=d.messages.at(-1)?.id||0;
  if(last!==null && newest<last)return;
  if(last!==null && newest>last){dock.classList.remove('new');void dock.offsetWidth;dock.classList.add('new');}
  if(newest!==last){
   log.replaceChildren(...d.messages.map(m=>{const row=document.createElement('div');row.textContent=m.sender+' · '+m.text;return row}));
   log.scrollTop=log.scrollHeight;
  }
  last=newest;const tail=d.messages.at(-1);
  preview.textContent=tail?tail.sender+' · '+tail.text:'No messages yet';
  problem.setAttribute('aria-pressed',String(d.problem_active===true));
 }
 async function request(body){
  const r=await fetch('/api/operator/team-chat',body?{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)}:{cache:'no-store'});
  if(!r.ok)throw Error('HTTP '+r.status);accept(await r.json());
 }
 async function send(toggle){
  if(sending)return;
  const sender=name.value.trim(),text=toggle?'PROBLEM':input.value.trim();
  if(!sender||!text){(sender?input:name).focus();return;}
  const sig=JSON.stringify([sender,text,toggle]);
  if(sig!==signature){signature=sig;const b=crypto.getRandomValues(new Uint8Array(16));token=Array.from(b,v=>v.toString(16).padStart(2,'0')).join('');}
  sending=problem.disabled=true;
  try{await request({sender,text,problem:toggle,toggle_problem:toggle,token,generation});if(!toggle&&input.value.trim()===text)input.value='';signature='';}
  catch(e){preview.textContent='Send failed · '+e.message;}
  finally{sending=problem.disabled=false;}
 }
 el('form').onsubmit=e=>{e.preventDefault();send(false)};problem.onclick=()=>send(true);
 el('.history').onclick=()=>{log.hidden=!log.hidden;el('.history').setAttribute('aria-expanded',String(!log.hidden));log.scrollTop=log.scrollHeight};
 (async function poll(){try{await request()}catch(e){preview.textContent='Chat offline · '+e.message}finally{setTimeout(poll,1000)}})();
})();

// Bandaoke MC update V20

// Bandaoke workspace update V25

// Bandaoke workspace update V53

// Bandaoke workspace update V54
