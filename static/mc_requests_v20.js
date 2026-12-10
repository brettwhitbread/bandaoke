// Keep the same input element while the MC types through a queue refresh.
const requestRows = new Map();
function addGuestMessageButton(host,entry){
 if(!entry.guest_history_id||!entry.guest_token||entry.guest_token.length<16)return;
 const key=entry.show_id+'-'+entry.guest_history_id;
 const item=requestRows.get(key);
 const button=document.createElement('button');button.type='button';
 button.textContent=item?.lastRole==='You'?'Message · Guest reply':'Message';
 button.onclick=()=>{
  const card=requestRows.get(key);if(!card)return;
  document.getElementById('resolvedDetails').open=true;
  card.el.scrollIntoView({block:'center'});card.input.focus();
 };
 host.append(button);
}
function renderGuestRequests(state){
 const pending=document.getElementById('requests'), recent=document.getElementById('resolvedRequests');
 const alert=document.getElementById('newGuestRequest');
 alert.hidden=!state.requests.length;
 const active=new Set();
 function row(record,host,open){
  const key=state.show.id+'-'+record.history_id;
  active.add(key);
  let item=requestRows.get(key);
  if(!item){
   const el=document.createElement('div');el.className='item guest-message-row';
   const label=document.createElement('strong'),input=document.createElement('input');
   input.type='text';input.maxLength=500;input.placeholder='Message to guest';input.setAttribute('aria-label','Message for '+record.singer+' about '+record.song);
   const actions=document.createElement('div');actions.className='actions';
   const log=document.createElement("div");log.style.cssText="flex-basis:100%;white-space:pre-wrap;overflow-wrap:anywhere";
   item={el,label,input,actions,log,last:-1,open:null,dirty:false,busy:false};
   input.oninput=()=>item.dirty=true;el.append(label,log,input,actions);requestRows.set(key,item);
  }
  const {el,label,input,actions}=item;
  label.textContent=record.singer+' · '+record.song+(open?'':' · '+record.status);
  const thread=state.guest_threads?.[record.history_id]||[];
  const tail=thread[thread.length-1];
  item.lastRole=tail?.role;
  if(item.last!==(tail?.id||0)){
   item.log.replaceChildren();
   for(const m of thread){const line=document.createElement('div');line.textContent=(m.role==='MC'?'MC':record.singer)+': '+m.body;item.log.append(line)}
   item.last=tail?.id||0;
  }
  if(item.open!==open){
   item.open=open;actions.replaceChildren();
   function button(text,action){
    const b=document.createElement('button');b.type='button';b.textContent=text;
    b.onclick=async()=>{
     if(item.busy)return;
     if(action==='request_message'&&!input.value.trim()){input.focus();return}
     item.busy=true;input.disabled=true;
     for(const btn of actions.children)btn.disabled=true;
     try{
      await api(action,{id:record.id,history_id:record.history_id,show_id:state.show.id,mc_message:input.value});
      input.value='';item.dirty=false;message('Saved');await refresh();
     }catch(e){message(e.message)}
     finally{item.busy=false;input.disabled=false;for(const btn of actions.children)btn.disabled=false}
    };
    actions.append(b);
   }
   button('Send message','request_message');
   if(open){button('Approve','approve');button('Reject','reject')}
  }
  if(el.parentNode!==host)host.append(el);
 }
 for(const x of state.requests)row(x,pending,true);
 for(const x of state.resolved_requests||[])row(x,recent,false);
 for(const [key,item] of requestRows)if(!active.has(key)){item.el.remove();requestRows.delete(key)}
 document.getElementById('noPendingRequests').hidden=!!state.requests.length;
 document.getElementById('resolvedDetails').hidden=!recent.children.length;
}

// Bandaoke MC update V21
