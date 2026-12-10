(()=>{
'use strict';
const role=document.currentScript.dataset.role;
const endpoint='/api/operator/team-chat';
let messages=[],last=0,issue='',busy=false,pending=null;
const labels={mc:'MC',leader:'Band Leader'};
function ownBox(){
 const d=document.createElement('details');d.className='team-operator-chat';
 d.innerHTML='<summary>Team Chat · <span data-preview>No messages yet</span></summary><form><input data-name maxlength="32" aria-label="Your chat name" required><input data-text maxlength="240" placeholder="Message the team" aria-label="Team message" required><button>Send</button></form><div data-log role="log"></div>';
 d.querySelector('[data-name]').value=labels[role];
 d.querySelector('form').onsubmit=e=>{e.preventDefault();sendBox(d,false)};
 document.body.appendChild(d);return d;
}
const own=role==='prototype'?null:ownBox();
function paint(){
 const boxes=own?[own]:document.querySelectorAll('.chatbox');
 for(const box of boxes){
  const preview=box.querySelector('[data-preview],.chat-preview'),log=box.querySelector('[data-log],.chatlog');
  const tail=messages.at(-1);
  const line=m=>m.sender+': '+m.text;
  const summary=issue||(tail?line(tail):'No messages yet');
  if(preview&&preview.textContent!==summary)preview.textContent=summary;
  if(preview)preview.classList.toggle('chat-alert',!!tail?.problem);
  if(!log||log.dataset.last===String(last)&&log.lastElementChild?.dataset.id===String(last))continue;
  if(!messages.length)continue;
  const atEnd=log.scrollHeight-log.clientHeight-log.scrollTop<8;
  log.replaceChildren(...messages.map(m=>{const el=document.createElement('div');el.textContent=line(m);el.dataset.id=m.id;if(m.problem)el.className='chat-alert';return el}));
  log.dataset.last=last;if(atEnd)log.scrollTop=log.scrollHeight;
 }
}
function accept(data){
 const list=data.messages; if(!Array.isArray(list))throw Error('Invalid response');
 const newest=list.at(-1)?.id||0;
 if(newest>=last){messages=list;last=newest}
 issue='';paint();
}
async function request(opts){
 const r=await fetch(endpoint,{cache:'no-store',credentials:'same-origin',...opts});
 if(!r.ok)throw Error('HTTP '+r.status);
 return r.json();
}
async function poll(){
 try{accept(await request({}))}catch(e){issue='Chat unavailable · '+e.message;paint()}
}
async function sendBox(box,problem){
 if(busy)return;
 const input=box.querySelector('[data-text],.chatinput'),name=box.querySelector('[data-name],.chat-name');
 const sender=name?.value.trim(),text=problem?'⚠ MUSICIAN PROBLEM — MC assistance needed':input?.value.trim();
 if(!sender||!text){(sender?input:name)?.focus();return}
 const signature=JSON.stringify([sender,text,problem]);
 if(pending?.signature!==signature){
  const bytes=crypto.getRandomValues(new Uint8Array(16));bytes[6]=(bytes[6]&15)|64;bytes[8]=(bytes[8]&63)|128;
  const hex=Array.from(bytes,b=>b.toString(16).padStart(2,'0')).join('');
  pending={signature,token:hex.replace(/^(........)(....)(....)(....)(............)$/,'$1-$2-$3-$4-$5')};
 }
 busy=true;
 try{
  accept(await request({method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({sender,text,problem,token:pending.token})}));
  if(!problem&&input.value.trim()===text)input.value='';pending=null;
 }catch(e){issue='Send failed · '+e.message;paint()}finally{busy=false}
}
if(!own){
 document.addEventListener('click',e=>{
  const b=e.target.closest?.('[data-send],[data-problem]'),box=b?.closest('.chatbox');
  if(box){e.preventDefault();e.stopImmediatePropagation();sendBox(box,b.hasAttribute('data-problem'))}
 },true);
 document.addEventListener('keydown',e=>{if(e.key==='Enter'&&e.target.matches('.chatbox .chatinput')){e.preventDefault();e.stopImmediatePropagation();sendBox(e.target.closest('.chatbox'),false)}},true);
}
async function tick(){try{if(!document.hidden)await poll()}finally{setTimeout(tick,1800)}} tick();
})();