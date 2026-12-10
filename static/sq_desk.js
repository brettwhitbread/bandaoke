'use strict';

const $ = id => document.getElementById(id),
  bank = $('bank'),
  canvas = document.querySelector('canvas'),
  ctx = canvas.getContext('2d');
let cat = null,
  mode = 'levels',
  bus = -1,
  channel = null,
  band = 0,
  view = null,
  eq = null,
  bins = [],
  generation = 0,
  eqVersion = 0,
  selectedAxis = [],
  errorUntil = 0,
  live = true;
const strips = new Map(),
  pending = new Map(),
  changed = new Map(),
  points = new Map(),
  colors = ['#67d9c1', '#f0c369', '#95baf8', '#ed92ad'];
const clamp = (v, a, b) => Math.min(b, Math.max(a, v)),
  finite = v => v !== null && v !== undefined && v !== '' && Number.isFinite(Number(v));
const on = v => [true, 1, '1', 'on', 'true'].includes(v),
  pressed = (el, v) => el.setAttribute('aria-pressed', String(v));
const text = (el, v) => {
  if (el.textContent !== String(v)) el.textContent = v;
};
const knots = [[0, -90], [.08, -60], [.24, -35], [.43, -20], [.61, -10], [.79, 0], [1, 10]];
function map(v, a, b) {
  let i = 1;
  while (i < knots.length - 1 && v > knots[i][a]) i++;
  let l = knots[i - 1],
    r = knots[i];
  return l[b] + (r[b] - l[b]) * clamp((v - l[a]) / (r[a] - l[a]), 0, 1);
}
function status(msg, error = false) {
  if (error) errorUntil = Date.now() + 4500;
  if (error || Date.now() > errorUntil) text($('status'), msg);
}
async function api(op, params = {}) {
  const res = await fetch('/api/operator/sq-desk', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json'
    },
    body: JSON.stringify({
      op,
      ...params
    })
  });
  const data = await res.json();
  if (!res.ok) throw Error(data.error || 'Mixer connection unavailable');
  return data;
}
function button(label, fn) {
  const b = document.createElement('button');
  b.textContent = label;
  b.onclick = fn;
  return b;
}
function allStrips() { return [...cat.channels,...cat.fxChannels]; }
function mixTargets() { return [...cat.buses,...cat.fxTargets]; }
function nameOf(i) {
  return (cat && allStrips().find(c => c.index === i)?.name) || (cat && mixTargets().find(c => c.index === i)?.name) || (cat?.main===i?cat.mainName:null) || 'Main LR';
}
function viewStrips(){
  return [...allStrips(), ...[...(cat.main==null?[]:[{index:cat.main,name:cat.mainName||'Main LR'}]),...cat.buses]
    .map(c=>({...c,label:'BUS',master:true}))];
}
function base(i) {
  if(i===cat.main||cat.buses.some(b=>b.index===i))return 'ch.'+i+'.mix';
  return 'ch.' + i + '.' + (bus < 0 ? 'mix' : cat.fxTargets.some(t=>t.id===bus) ? 'levelData.'+bus : 'mix.sends.'+bus);
}
function path(i) {
  return mode === 'gain' ? 'ch.' + i + '.inputGain' : base(i) + '.lvl';
}
function untouched(p, start) {
  return !pending.has(p) && (changed.get(p) || 0) <= start;
}
function write(p, v, done) {
  changed.set(p, performance.now());
  let item = pending.get(p);
  if (item) {
    item.next = {
      v,
      done
    };
    return;
  }
  item = {
    next: {
      v,
      done
    }
  };
  pending.set(p, item);
  (async () => {
    try {
      while (item.next) {
        const job = item.next;
        item.next = null;
        const reply = await api('write', {
          path: p,
          value: job.v
        });
        if (!item.next) job.done?.(reply.value);
        if (item.next) await new Promise(r => setTimeout(r, 45));
      }
    } catch (e) {
      status(e.message, true);
    } finally {
      pending.delete(p);
      changed.set(p, performance.now());
    }
  })();
}
function selectChannel(i) {
  const targetBus = i === cat.main ? -1 : mixTargets().find(b => b.index === i)?.id;
  channel = i;
  if (targetBus !== undefined && targetBus !== bus) {
    bus = targetBus;
    layout();
  }
  panelCollapsed=false;
  if(mode==='peq'&&!strips.has(i)&&masterStrip?.index!==i&&allStrips().some(c=>c.index===i))layout();
  updateProcessingPanel();
  if(mode==='peq')restoreSource();
  if(geqChannel!==i) selectGeq(i);
  if($('rtaSource').value==='usb') selectCaptureTarget();
  followFocus(true);
  $('peqTargetName').textContent=nameOf(i);
  for (const [id, s] of strips) s.el.classList.toggle('selected', id === i);
  masterStrip?.el.classList.toggle('selected', masterStrip.index === i);
  loadEq();
}
function addInputControls(strip, channel, valueLabel) {
  const panel = document.createElement('div');
  panel.className = 'inputControls';
  valueLabel.before(panel);
  let current, busy = false;
  const controls = [];
  for (const [label, preset] of [['−40', -40], ['−20', -20], ['48 V', null]]) {
    const phantom = preset === null;
    const control = button(label, async () => {
      if (busy || control.disabled) return;
      const active = control.getAttribute('aria-pressed') === 'true';
      if (phantom && !confirm((active ? 'Switch off' : 'Switch on') + ' 48 V phantom power for CH ' +
          (channel.index + 1) + ' · ' + channel.name + '?')) return;
      busy = true;
      controls.forEach(b => b.disabled = true);
      try {
        const reply = await api('write', {path:'ch.' + channel.index + (phantom ? '.phantom' : '.padPreset'),
          value:phantom ? !active : active ? 0 : preset});
        current = reply.strip;
        strip.apply(current.level);
      } catch (e) { status(e.message, true); }
      finally { busy = false; strip.controls(current); stateSoon(); }
    });
    control.title = phantom ? '48 V phantom power' : preset === -40 ? '−20 dB hardware pad and −20 dB trim' : '−20 dB hardware pad and unity trim';
    control.setAttribute('aria-label', channel.name + ' ' + control.title);
    control.disabled = true;
    controls.push(control);

  }
  strip.controls = data => {
    if (busy || !data) return;
    if (current?.analog !== data.analog || !panel.firstChild) {
      panel.replaceChildren(...(data.analog ? controls : [document.createTextNode('DIGITAL TRIM')]));
      panel.classList.toggle('trimOnly', !data.analog);
      const limit = data.analog ? 40 : 24;
      strip.f.min = -limit;
      strip.f.max = limit;
      strip.f.setAttribute('aria-label', channel.name + (data.analog ? ' input gain' : ' digital trim'));
      strip.drawScale();
    }
    current = data;
    controls[0].disabled = data.pad == null || data.trim == null;
    controls[1].disabled = data.pad == null;
    controls[2].disabled = data.phantom == null;
    pressed(controls[0], data.pad === true && data.trim === -20);
    pressed(controls[1], data.pad === true && (data.trim == null || data.trim === 0));
    pressed(controls[2], data.phantom === true);
    valueLabel.title = data.analog ? 'Net input gain including pad and trim' : 'SQ input trim (−24 to +24 dB)';
  };
}

const stripPalette = {Default:'', Red:'#b62c3c', Yellow:'#eed14c', Blue:'#2456aa', Green:'#247253', Orange:'#b54c17', Purple:'#773ca6'};
function stripColourKey(c){return 'bandaoke.sq.strip-colour.'+c.index}
function paintStrip(el,c){
  let colour='Default';
  try{colour=localStorage.getItem(stripColourKey(c))||colour}catch{}
  el.style.setProperty('--strip-colour',stripPalette[colour]||'#1a1720');
  el.style.setProperty('--strip-ink',colour==='Yellow'?'#171421':'#fff5fb');
}
function renderColourChoices(container,c){
  container.replaceChildren(...Object.entries(stripPalette).map(([label,colour])=>{
    const b=button(label,()=>setStripColour(c,label));
    b.className='colourSwatch';b.setAttribute('aria-label',label+' channel colour');
    b.setAttribute('aria-pressed',(localStorage.getItem(stripColourKey(c))||'Default')===label);
    if(colour)b.style.setProperty('--swatch',colour);
    return b;
  }));
}
function setStripColour(c,label){
  try{localStorage.setItem(stripColourKey(c),label)}catch{}
  if(strips.has(c.index))paintStrip(strips.get(c.index).el,c);
  if(masterStrip?.index===c.index)paintStrip(masterStrip.el,c);
  renderColourChoices($('inlinePalette'),c);
  if(Number($('channelEditor').dataset.channel)===c.index)renderColourChoices($('editorPalette'),c);
}
function openChannelEditor(c){
  const dialog=$('channelEditor');dialog.dataset.channel=String(c.index);
  $('channelEditorTitle').textContent=c.name+' · Delay / Name / Colour';
  $('editorChannelName').value=c.name;
  renderColourChoices($('editorPalette'),c);
  $('editorDelay').value='0';$('editorDelayValue').textContent='0 ms';
  if(!dialog.open)dialog.showModal();
  const id=c.index;
  api('eq',{channel:id}).then(data=>{
    if(Number(dialog.dataset.channel)!==id)return;
    $('editorChannelName').value=data.channelName||c.name;
    const delay=data.processing?.['delay.time'];
    if(finite(delay)){$('editorDelay').value=delay;$('editorDelayValue').textContent=Number(delay).toLocaleString(undefined,{maximumFractionDigits:1})+' ms'}
  }).catch(e=>status(e.message,true));
}
function miniCurve(data){
  return Array.from({length:51},(_,i)=>{
    const f=hz(i/50);
    let gain=on(data.hpf.on)&&finite(data.hpf.freq)?-10*Math.log10(1+(data.hpf.freq/f)**4):0;
    if(on(data.on))data.bands.forEach((b,j)=>{
      if(!finite(b.freq)||b.freq<=0)return;
      const ratio=f/b.freq, shape=shapeOf(b,j).toLowerCase();
      if(isCut(b,j)){gain-=10*Math.log10(1+(j===0?1/ratio:ratio)**4);return}
      if(!finite(b.q)||b.q<=0||!finite(b.gain))return;
      if(shape.includes('shelf'))gain+=b.gain/(1+(j===0?ratio:1/ratio)**(2*b.q));
      else{
        const a=10**(b.gain/40),t=(ratio-1/ratio)**2;
        gain+=10*Math.log10((t+(a/b.q)**2)/(t+(1/(a*b.q))**2));
      }
    });
    return [i*2,20-clamp(gain,-15,15)].join(',');
  }).join(' ');
}

let masterStrip = null;
const faderPositions=new Map();
function newStrip(c) {
  const el = document.createElement('article');
  el.className = 'strip';
  el.innerHTML = '<button class="name" title="Double-tap to edit delay, name and colour"><svg viewBox="0 0 100 40" preserveAspectRatio="none" aria-hidden="true"><polyline/></svg><small></small><b></b><span class="stripFlags"><i class="clipFlag" title="Meter ceiling reached" hidden>C</i><i class="compFlag" title="Compressor">Comp</i><i class="gateFlag" title="Gate">Gate</i></span></button><output class="value">—</output><div class="well"><div class="scale"></div><div class="track"></div><div class="meter"><i></i></div><div class="inputmeter"><i></i></div><input class="fader" type="range" min="0" max="1000" disabled></div><button class="mute" disabled>MUTE</button>';
  const get = sel => el.querySelector(sel),
    f = get('input'),
    m = get('.mute'),
    value = get('output'),
    prefix = c.master ? 'ch.' + c.index + '.mix' : base(c.index),
    p = c.master ? prefix + '.lvl' : path(c.index),
    mp = prefix + '.on';
  el.classList.toggle('fxStrip',!!c.fx);
  get('small').textContent = c.label || 'CH ' + String(c.index + 1).padStart(2, '0');
  get('b').textContent = c.name;
  paintStrip(el,c);
  const heading=get('.name');
  let tap=0;
  heading.onclick=e=>{
    if(tap){
      clearTimeout(tap);tap=0;
      openChannelEditor(c);
      return;
    }
    const select=()=>{
      tap=0;
      if(!el.isConnected)return;
      if(mode!=='peq')switchMode('peq');
      selectChannel(c.index);
    };
    if(e.detail===0)select();
    else tap=setTimeout(select,320);
  };
  f.setAttribute('aria-label', c.name + ' ' + (mode === 'gain' ? 'headamp gain' : 'level'));
  m.setAttribute('aria-label', 'Mute ' + c.name);
  const s = {
    el,
    index: c.index,
    f,
    m,
    db: null,
    enabled: null,
    meter: get('.meter i'),
    input: get('.inputmeter i')
  };
  const stripControls=new Map();
  if(mode==='peq'){
    const bar=document.createElement('div');bar.className='stripEqControls';
    for(const [key,label,description] of [['invert','Φ','Invert polarity'],['hpf','HPF','Input high-pass filter']]){
      const control=button(label,()=>{
        const path='ch.'+c.index+(key==='invert'?'.preamp.inv':'.preamp.filter.0.on');
        const target=control.getAttribute('aria-pressed')!=='true';
        write(path,target,actual=>{
          pressed(control,on(actual));
          headerCache.delete(c.index);
          if(channel===c.index)loadEq();
        });
      });
      control.disabled=true;control.setAttribute('aria-label',description+' · '+c.name);
      stripControls.set(key,control);bar.append(control);
    }
    heading.after(bar);
  }
  s.header=data=>{
    for(const [key,control] of stripControls){
      const active=key==='hpf'?data.hpf?.on:data.invert;
      control.disabled=typeof active!=='boolean';
      pressed(control,active===true);
    }
    get('polyline').setAttribute('points',miniCurve(data));
    get('.compFlag').classList.toggle('engaged',data.comp===true);
    get('.gateFlag').classList.toggle('engaged',data.gate===true);
  };
  let clipUntil=0;
  s.activity=values=>{
    for(const [kind,key] of [['comp','dyn'],['gate','gate']]){
      const badge=get('.'+kind+'Flag');
      badge.classList.toggle('working',badge.classList.contains('engaged') && values?.[key]===true);
    }
  };
  s.clip=db=>{
    const now=performance.now();
    if(db>=12)clipUntil=now+850;
    if(!finite(db))clipUntil=0;
    get('.clipFlag').hidden=now>=clipUntil;
  };
  if(mode==='levels'){
    const slider=document.createElement('input');
    slider.className='balance';
    slider.type='range';slider.min=-100;slider.max=100;slider.step=1;slider.value=0;
    const pan=prefix+'.pan';
    slider.setAttribute('aria-label',c.name+' balance');
    s.balance=(db,start)=>{
      if(!untouched(pan,start)||slider.matches(':active'))return;
      slider.disabled=!finite(db);
      if(!slider.disabled)slider.value=db;
      slider.title=slider.disabled?'Balance unavailable for this channel or mix':'Balance · '+(Number(db)===0?'Centre':Math.abs(db)+(db<0?' L':' R'));
    };
    slider.disabled=true;
    slider.oninput=()=>write(pan,Number(slider.value),v=>{if(finite(v)&&!slider.matches(':active'))slider.value=v});
    heading.after(m,slider);
  }
  el.classList.toggle('selected', c.index === channel);
  const gain = mode === 'gain';
  el.classList.toggle('gainStrip',gain);
  if(gain){const tag=document.createElement('small');tag.className='gainTag';tag.textContent='INPUT GAIN';el.append(tag)}
  if (gain) { addInputControls(s,c,value); f.min = -40; f.max = 40; f.step = 0.1; }
  m.hidden = gain;
  get('.meter').title = gain ? 'Measured SQ channel meter' : 'Estimated channel contribution to this mix';
  get('.inputmeter').title = 'Measured channel level';
  function apply(v) {
    s.db = finite(v) ? Number(v) : null;
    f.disabled = s.db === null;
    if(s.db!==null)faderPositions.set(p,s.db);
    if (f.disabled) {
      text(value, '—');
      return;
    }
    f.value = gain ? clamp(s.db,Number(f.min),Number(f.max)) : Math.round(1000 * map(s.db,1,0));
    if(gain){el.style.setProperty('--gain-height',clamp((s.db-Number(f.min))/(Number(f.max)-Number(f.min)),0,1)*100+'%'); f.setAttribute('aria-valuetext',s.db.toFixed(1)+' dB')}
    text(value, s.db <= -90 ? '−∞ dB' : s.db.toFixed(1) + ' dB');
  }
  function applyOn(v) {
    s.enabled = v == null ? null : on(v);
    const linked=Boolean(s.muteDependencies?.length);
    m.disabled = v == null || (linked && s.enabled);
    m.classList.toggle('inheritedMute',linked);
    m.title=linked?'Muted by '+s.muteDependencies.join(', '):'Mute '+c.name;
    text(m,linked&&s.enabled?'MUTED ↗':'MUTE');
    pressed(m, s.enabled === false || linked);
  }
  s.apply = apply;
  s.applyOn = applyOn;
  f.oninput = () => {
    const v = Math.round(10 * (gain ? Number(f.value) : map(f.value / 1000, 0, 1))) / 10;
    apply(v);
    write(p, v, actual => {
      if (gain || !f.matches(':active')) apply(actual);
    });
  };
  m.onclick = () => {
    if (s.enabled === null) return;
    const v = !s.enabled;
    applyOn(v);
    write(mp, v, applyOn);
  };
  s.drawScale = () => {
    const scale = get('.scale');
    scale.replaceChildren();
    const limit = Number(f.max);
    const ticks = gain ? [-4,-3,-2,-1,0,1,2,3,4].map(n => n * limit / 4) : [-60,-35,-20,-10,0,10];
    for (const tick of ticks) {
      const label = document.createElement('span');
      label.textContent = gain && tick > 0 ? '+' + tick : tick;
      const fraction = gain ? (tick + limit) / (2 * limit) : map(tick,1,0);
      label.style.top = clamp(100 * (1 - fraction),3,97) + '%';
      scale.append(label);
    }
  };
  if (!gain) s.drawScale();
  attachStripGesture(get('.well'),f,c.master ? el : bank);
  if(faderPositions.has(p))s.apply(faderPositions.get(p));
  const cached=headerCache.get(c.index);
  if(cached)s.header(cached.data);
  return s;
}
let bankAnchor=null;
function rememberBank(){
  if(!bank.clientWidth)return;
  const left=bank.getBoundingClientRect().left;
  const first=[...strips].find(([,strip])=>strip.el.getBoundingClientRect().right>left+1);
  bankAnchor={index:first?.[0], delta:first?first[1].el.getBoundingClientRect().left-left:0, offset:bank.scrollLeft};
}
function layout() {
  const anchor=bankAnchor;
  const previousOffset=anchor?.offset??bank.scrollLeft;
  generation++;
  strips.clear();
  bank.replaceChildren();
  const holder = $('busMaster');
  holder.replaceChildren();
  holder.hidden = true;
  masterStrip = null;
  if (!cat) return;
  const mix = bus < 0 ? {index:cat.main,name:cat.mainName||'Main LR'} : mixTargets().find(b => b.id === bus);
  if (mode !== 'gain' && mix?.index != null) {
    masterStrip = newStrip({...mix,master:true,label:'BUS MASTER'});
    holder.append(masterStrip.el);
    holder.hidden = false;
  }
  const candidates=allStrips(),byIndex=new Map(viewStrips().map(c=>[c.index,c]));
  const shown=view ? view.ids.map(i=>byIndex.get(i)).filter(Boolean) : candidates;
  if(mode==='peq' && byIndex.has(channel) && !byIndex.get(channel).master && !shown.some(c=>c.index===channel)) shown.unshift(byIndex.get(channel));
  for (const c of shown) {
    const i=c.index;
    if(c.master && (mode==='gain'||masterStrip?.index===i))continue;
    if (c.fx && (mode==='gain' || (c.fx==='master' && bus!==-1))) continue;
    if (!c.master && cat.fxTargets.some(t=>t.id===bus) && !cat.fxRoutes.includes(base(i)+'.lvl') && !(mode==='peq'&&channel===i)) continue;
    const s = newStrip(c);
    strips.set(i, s);
    bank.append(s.el);
  }
  const title = mode === 'gain' ? 'Input gain' : bus < 0 ? (cat.mainName||'Main LR') : mixTargets().find(b => b.id === bus)?.name;
  text($('mixName'), title);
  $('buses').hidden = mode === 'gain';
  $('buses').replaceChildren();
  for (const b of [{
    id: -1,
    name: cat.mainName||'Main LR'
  }, ...mixTargets()]) {
    const btn = button((b.fx ? 'FX · ' : '')+b.name, () => {
      const index = b.id < 0 ? cat.main : b.index;
      if (index != null) {
        selectChannel(index);
      } else {
        bus = b.id;
        channel = null;
        layout();
        selectGeq(null);
        followFocus();
        loadEq();
        status('Main LR channel index unavailable.',true);
      }
    });
    pressed(btn, b.id === bus);
    $('buses').append(btn);
  }
  bank.scrollLeft=previousOffset;
  const oldStrip=strips.get(anchor?.index)?.el;
  if(oldStrip)bank.scrollLeft+=oldStrip.getBoundingClientRect().left-bank.getBoundingClientRect().left-anchor.delta;
  updateBusRail();
  updateProcessingPanel();
  updateBankNavigation();
  stateSoon();
}
function updateBusRail(){
  if(mode!=='peq')return;
  const pane = $('eq').hidden ? $('geq') : $('eq');
  const toolbar = pane.querySelector('.eqbar').getBoundingClientRect();
  const bottom = $('mixerBank').getBoundingClientRect().bottom;
  $('buses').style.setProperty('--bus-top',toolbar.bottom+'px');
  $('buses').style.setProperty('--bus-span',Math.max(0,bottom-toolbar.bottom)+'px');
}
const busObserver=new ResizeObserver(updateBusRail);
busObserver.observe($('mixerBank'));
busObserver.observe($('eq').querySelector('.eqbar'));
busObserver.observe($('geq').querySelector('.eqbar'));

const touchEQ = matchMedia('(any-pointer: coarse)');
let eqView = 'peq';
function updateEqView() {
  const active = mode === 'peq';
  const single = active && touchEQ.matches;
  document.body.classList.toggle('singleEQ', single);
  const controls = $('eqView');
  controls.hidden = !single;
  const processingButton = $('processingShow');
  if (single && processingButton.parentElement !== controls) controls.append(processingButton);
  if (!single && processingButton.parentElement === controls) $('eqOn').before(processingButton);
  $('eq').hidden = !active || (single && eqView === 'geq');
  $('geq').hidden = !active || (single && eqView === 'peq');
  pressed($('showPeq'), eqView === 'peq');
  pressed($('showGeq'), eqView === 'geq');
  if ($('eq').hidden) openSources(false);
  if (active) {
    updateBusRail();
    readGeq();
  }
}
for (const [id, view] of [['showPeq', 'peq'], ['showGeq', 'geq']]) {
  $(id).onclick = () => {
    eqView = view;
    updateEqView();
  };
}
touchEQ.addEventListener('change', updateEqView);

function switchMode(v) {
  rememberBank();
  if(v!=="peq"){leaveAudio();openSources(false)}
  mode = v;
  document.body.classList.toggle('gainPage',v==='gain');
  $('viewSettings').hidden=v!=='settings';
  $('mixerBank').hidden=v==='settings';
  panelCollapsed=false;
  if(v==='peq'){restoreSource();if($('rtaSource').value==='usb')selectCaptureTarget();}
  document.body.classList.toggle('processing',v==='peq');
  if(v==='peq'&&geqChannel!==channel)selectGeq(channel);
  followFocus();
  document.querySelectorAll('[data-mode]').forEach(b => pressed(b, b.dataset.mode === v));
  updateEqView();
  if(v==='settings'){
    $('bankNav').hidden=true;
    if(cat){loadViewDraft(view?.operator?view.name:'');refreshViewGroups()}
  }else layout();
  if (v === 'peq') loadEq();else {
    eqVersion++;
    bins = [];
  }
}
document.querySelectorAll('[data-mode]').forEach(b => b.onclick = () => switchMode(b.dataset.mode));
function visible() {
  const r = bank.getBoundingClientRect();
  return [...strips].filter(([, s]) => {
    const a = s.el.getBoundingClientRect();
    return a.right >= r.left && a.left <= r.right;
  }).map(([i]) => i);
}
const headerCache=new Map();
let readingHeaders=false;
async function refreshHeaders(){
  if(!cat||!live||document.hidden||readingHeaders||mode==='settings')return;
  const ids=[...new Set([...visible(),...(masterStrip?[masterStrip.index]:[])])].slice(0,24);
  const fresh=ids.filter(i=>performance.now()-(headerCache.get(i)?.stamp??-1e6)>1500).slice(0,8);
  if(!fresh.length)return;
  readingHeaders=true;
  try{
    const {headers}=await api('stripHeaders',{ids:fresh});
    for(const data of headers){
      headerCache.set(data.i,{data,stamp:performance.now()});
      strips.get(data.i)?.header(data);
      if(masterStrip?.index===data.i)masterStrip.header(data);
    }
  }catch(e){status(e.message,true)}
  finally{readingHeaders=false}
}
setInterval(refreshHeaders,650);

let pulling = false,
  again = false;
async function stateSoon() {
  if (!cat || !live || document.hidden || mode==='settings') return;
  if (pulling) {
    again = true;
    return;
  }
  pulling = true;
  const epoch = generation,
    start = performance.now();
  try {
    const inView=visible(), shown=new Set(inView);
    const cold=[...strips.keys()].filter(i=>!shown.has(i));
    const data = await api('bank', {
      ids: [...inView,...cold],cold,
      bus,
      gain: mode === 'gain',
      master: Boolean(masterStrip),
      pan: mode === 'levels'
    });
    if (epoch !== generation) return;
    for (const d of data.strips) {
      const s = strips.get(d.i);
      if (!s) continue;
      if (d.cold) {
        if(!s.f.matches(':active')&&untouched(path(d.i),start))s.apply(d.level);
        continue;
      }
      s.controls?.(d);
      s.balance?.(d.pan,start);
      if (!s.f.matches(':active') && untouched(path(d.i), start)) s.apply(d.level);
      s.muteDependencies=d.muteDependencies;
      if (untouched(base(d.i) + '.on', start)) s.applyOn(d.on);
    }
    if (masterStrip && data.master?.i === masterStrip.index) {
      const prefix = 'ch.' + masterStrip.index + '.mix.';
      masterStrip.balance?.(data.master.pan,start);
      if (!masterStrip.f.matches(':active') && untouched(prefix + 'lvl', start)) masterStrip.apply(data.master.level);
      masterStrip.muteDependencies=data.master.muteDependencies;
      if (untouched(prefix + 'on', start)) masterStrip.applyOn(data.master.on);
    }
    status(view?.name || 'Connected to Mixing Station');
  } catch (e) {
    status(e.message, true);
  } finally {
    pulling = false;
    if (again) {
      again = false;
      setTimeout(stateSoon, 90);
    }
  }
}
function updateBankNavigation() {
  if(mode==='settings'){$('bankNav').hidden=true;return}
  const maxOffset = Math.max(0, bank.scrollWidth - bank.clientWidth);
  $('bankNav').hidden = maxOffset <= 1 || !bank.clientWidth;
  if ($('bankNav').hidden) return;
  const offset = bank.scrollLeft;
  const slider = $('bankScroll');
  slider.max = maxOffset;
  slider.value = Math.round(offset);
  $('bankPrev').disabled = offset <= 1;
  $('bankNext').disabled = offset >= maxOffset - 1;
  const inView = visible();
  if (inView.length) {
    const label = [inView[0],inView.at(-1)].map(i=>strips.get(i).el.querySelector('.name small').textContent).join('–');
    text($('bankRange'), label);
    slider.setAttribute('aria-valuetext', label);
  }
}
function moveBank(direction) {
  const strip = bank.firstElementChild;
  if (!strip) return;
  const stride = strip.nextElementSibling ?
    strip.nextElementSibling.offsetLeft - strip.offsetLeft : strip.offsetWidth;
  const count = Math.max(1, Math.floor(bank.clientWidth / Math.max(1, stride)));
  bank.scrollLeft += direction * count * stride;
}
$('bankPrev').onclick = () => moveBank(-1);
$('bankNext').onclick = () => moveBank(1);
$('bankScroll').oninput = event => { bank.scrollLeft = Number(event.target.value); };
bank.addEventListener('wheel', event => {
  if (event.ctrlKey || event.shiftKey || Math.abs(event.deltaX) >= Math.abs(event.deltaY)) return;
  const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? bank.clientWidth : 1;
  const prior = bank.scrollLeft;
  bank.scrollLeft += event.deltaY * unit;
  if (bank.scrollLeft !== prior || event.target.matches('.fader')) event.preventDefault();
}, {passive: false});
let bankDrag=null,bankFling=0;
function startScrollFling(scroller,velocity){
  cancelAnimationFrame(bankFling);bankFling=0;
  velocity=clamp(velocity,-2.6,2.6);
  if(Math.abs(velocity)<.08)return;
  let last=performance.now();
  const coast=now=>{
    const dt=Math.min(32,now-last);last=now;
    scroller.scrollLeft+=velocity*dt;
    velocity*=Math.pow(.92,dt/16);
    if(Math.abs(velocity)>=.025)bankFling=requestAnimationFrame(coast);else bankFling=0;
  };
  bankFling=requestAnimationFrame(coast);
}
bank.addEventListener('pointerdown',e=>{
  if(!e.isPrimary||e.button!==0||e.target.closest('.well,.geqStrip input,input,select,.mute,.balance,button:not(.name)'))return;
  cancelAnimationFrame(bankFling);bankFling=0;
  bankDrag={id:e.pointerId,x:e.clientX,left:bank.scrollLeft,lastX:e.clientX,lastTime:performance.now(),velocity:0,dragged:false};
});
bank.addEventListener('pointermove',e=>{
  const d=bankDrag;if(!d||e.pointerId!==d.id)return;
  const dx=e.clientX-d.x;
  if(!d.dragged&&Math.abs(dx)<6)return;
  if(!d.dragged){d.dragged=true;bank.setPointerCapture(e.pointerId)}
  e.preventDefault();bank.scrollLeft=d.left-dx;
  const now=performance.now(),dt=now-d.lastTime;
  if(dt>0){const instant=-(e.clientX-d.lastX)/dt;d.velocity=d.velocity*.35+instant*.65}
  d.lastX=e.clientX;d.lastTime=now;
},{passive:false});
function finishBankDrag(e){
  const d=bankDrag;if(!d||e.pointerId!==d.id)return;
  bankDrag=null;if(!d.dragged)return;
  startScrollFling(bank,d.velocity);
}
bank.addEventListener('pointerup',finishBankDrag);
bank.addEventListener('pointercancel',e=>{if(bankDrag?.id===e.pointerId)bankDrag=null});
new ResizeObserver(updateBankNavigation).observe(bank);
let scrolled;
bank.onscroll = () => {
  rememberBank();
  updateBankNavigation();
  clearTimeout(scrolled);
  scrolled = setTimeout(stateSoon, 80);
};
function cut(el, db) {
  el.style.setProperty('--cut', 100 - clamp((db + 60) / 70, 0, 1) * 100 + '%');
}
async function meters() {
  if (cat && live && !document.hidden && mode!=='settings') {
    const epoch = generation,source=$('rtaSource').value,rev=focusRevision;
    try {
      const {
        levels, dynamics={}, dynamicsMeters={},
        note, trace, axis:sourceAxis, alternatives=[], bins: sample
      } = await api('meters', {
        ids: [...new Set([...(mode==='peq'&&strips.has(channel)?[channel]:[]),...visible(),...(masterStrip ? [masterStrip.index] : [])])],
        dynamics:[...new Set([...(mode==='peq'&&channel!=null?[channel]:[]), ...[...visible().map(i=>strips.get(i)),masterStrip].filter(s=>s?.el.querySelector('.stripFlags .engaged')).map(s=>s.index)])],
        follow:source==='channel',target:channel,
        host: mode==='peq' && source==='host',
        rtaIndex:(source==='channel'||source==='host')?channel:(Number($('rtaSource').value)||0),
        rta: mode === 'peq' && !['usb','host'].includes(source) && (source!=='channel'||channel!=null)
      });
      if (epoch === generation) {
        for (const [i, s] of strips) {
          const db = finite(levels[i]) ? +levels[i] : -120;
          s.clip(levels[i]);
          s.activity(dynamics[i]);
          cut(s.input, db);
          cut(s.meter, mode === 'gain' ? db : s.enabled && !s.muteDependencies?.length && s.db !== null && s.db > -90 ? db + s.db : -120);
        }
        if(masterStrip){
          masterStrip.clip(levels[masterStrip.index]);
          masterStrip.activity(dynamics[masterStrip.index]);
          cut(masterStrip.meter, finite(levels[masterStrip.index]) ? Number(levels[masterStrip.index]) : -120);
        }
        if(rev!==focusRevision||source!==$('rtaSource').value)return setTimeout(meters,30);
        if(rev===focusRevision)showDynamicsMeters(dynamicsMeters[channel]);
        if(source!=='usb'){
          lastTrace={...trace,alternatives};
          const floor=sample.length && Math.max(...sample)<=-109.9;
          bins=floor ? [] : sample;
          selectedAxis=sourceAxis?.length===sample.length?sourceAxis:frequencyAxis(sample.length);
          rtaNote=floor ? nameOf(channel)+' · spectrum at floor (≤ −110 dB)' : note || 'Waiting for SQ data';
          if(floor && source==='channel' && finite(trace.targetLevelDb))rtaNote+=' · channel meter '+Math.round(trace.targetLevelDb)+' dB';
          if(floor && source==='host') rtaNote=nameOf(channel)+' · no signal on assigned show-PC return';
          if(floor && (source==='0'||source==='1'))rtaNote='Shared SQ RTA '+(Number(source)+1)+' · no signal';
          if(!bins.length && focusError && source==='channel')rtaNote+=' · selection unconfirmed';
          if(mode==='peq' && source==='channel' && !bins.length && alternatives.length){
            const shared=$('sharedLive'),next=alternatives[0].index;
            shared.dataset.index=String(next);shared.hidden=false;
            text(shared,'View live shared RTA '+(next+1));
          }else $('sharedLive').hidden=true;
        }
        if(mode==='peq')recordSpectrum();
        frequencyMeters();draw();
      }
    } catch (e) {
      if(source!=='usb'){bins=[];rtaNote=e.message;$('sharedLive').hidden=true};frequencyMeters();
      draw();
      showDynamicsMeters(null);
      masterStrip?.clip(null);
      masterStrip?.activity(null);
      for (const s of strips.values()) {
        s.clip(null);
        s.activity(null);
        cut(s.input, -120);
        cut(s.meter, -120);
      }
      status(e.message, true);
    }
  }
  setTimeout(meters, 75);
}
function groupPanel() {
  const d = $('drawer');
  d.hidden = !d.hidden;
  $('groups').setAttribute('aria-expanded', String(!d.hidden));
  if (!d.hidden) {
    groups();
    if (cat) api('views').then(async data => {
      cat.views = data.views;
      await reloadCustomViews();
      if (!d.hidden) groups();
    }).catch(e => status(e.message, true));
  }
}
$('groups').onclick = groupPanel;
$('close').onclick = groupPanel;
document.addEventListener('keydown', e => {
  if (e.key === 'Escape' && !$('drawer').hidden) groupPanel();
});
function editView() {
  if (!cat) return;
  const name = $('viewName').value;
  const existing = cat.views.find(v => v.operator && v.name === name);
  const field = $('members');
  field.replaceChildren();
  for (const c of allStrips()) {
    const label = document.createElement('label'),
      box = document.createElement('input');
    box.type = 'checkbox';
    box.value = c.index;
    box.checked = (existing || view)?.ids.includes(c.index) ?? true;
    label.append(box, document.createTextNode(c.name));
    field.append(label);
  }
}
$('viewEditor').ontoggle = () => {
  if ($('viewEditor').open) editView();
};
$('viewName').onchange = editView;
$('saveView').onclick = async () => {
  const ids = [...$('members').querySelectorAll(':checked')].map(el => +el.value),
    name = $('viewName').value.trim();
  try {
    await api('saveView', {
      name,
      ids
    });
    const data = await api('views');
    cat.views = data.views;
    await reloadCustomViews();
    selectCustomView(name);
    $('viewEditor').open = false;
    groups();
  } catch (e) {
    status(e.message, true);
    $('viewName').setCustomValidity(e.message);
    $('viewName').reportValidity();
    $('viewName').setCustomValidity('');
  }
};
async function groups() {
  if (!cat) return;
  const mute = $('mutes'),
    views = $('views');
  views.replaceChildren();
  $('savedViews').replaceChildren(...cat.views.filter(v => v.operator).map(v => new Option(v.name, v.name)));
  for (const v of [null, ...cat.views]) {
    const b = button(v?.name || 'All inputs', () => {
      view = v;
      $('mixView').value=v?.operator?v.name:'';
      if(mode!=='settings')layout();
      groupPanel();
    });
    pressed(b, v === view);
    views.append(b);
  }
  if (!cat.groups.length) {
    mute.textContent = 'No mute switches published by this mixer.';
    return;
  }
  try {
    const r = await api('groups');
    mute.replaceChildren();
    cat.groups.forEach((g, i) => {
      let val = on(r.values[i]);
      const b = button(g.name, () => {
        b.disabled = true;
        write(g.path, !val, () => groups());
        setTimeout(() => {
          b.disabled = false;
        }, 700);
      });
      b.disabled = r.values[i] == null;
      pressed(b, val);
      mute.append(b);
    });
  } catch (e) {
    status(e.message, true);
  }
}
function syncEQ() {
  const b = eq?.bands[band];
  text($('bandval'), finite(b?.freq) && finite(b?.gain) ? Math.round(b.freq) + ' Hz · ' + Number(b.gain).toFixed(1) + ' dB' : '');
  $('width').disabled = !finite(b?.q);
  $('width').value = b?.q ? 1000 * Math.log(clamp(b.q, .92, 12.98) / .92) / Math.log(12.98 / .92) : 0;
  text($('qval'), finite(b?.q) ? Number(b.q).toFixed(1) : '—');
  $('band').selectedIndex = band;
  $('eqOn').disabled = eq?.on == null;
  pressed($('eqOn'), on(eq?.on));
  reflectProcessing();
  $('preHpf').hidden=!eq?.hpf;pressed($('preHpf'),on(eq?.hpf?.on));
  syncShape();
  draw();
}
let panelCollapsed=false;
const processingRanges={
  'delay.time':[0,682,.1],
  'dyn.thr':[-100,20,.5], 'dyn.ratio':[1,100,.1], 'dyn.attack':[0,500,.1],
  'dyn.release':[0,5000,1], 'dyn.gain':[-30,30,.5],
  'gate.thr':[-100,20,.5], 'gate.range':[-100,100,.5],
  'gate.attack':[0,500,.1], 'gate.hold':[0,5000,1], 'gate.release':[0,5000,1],
};
const processingOutputs=new Map(),dynamicsGraphs=new Map(),dynamicsPreview=new Map(),gateRangeSigns=new Map();
const graphBox={left:24,right:192,top:8,bottom:100,min:-100,max:20};
const dbToX=db=>graphBox.left+(graphBox.right-graphBox.left)*clamp((db-graphBox.min)/120,0,1);
const dbToY=db=>graphBox.bottom-(graphBox.bottom-graphBox.top)*clamp((db-graphBox.min)/120,0,1);
function processingReading(key){
  const preview=dynamicsPreview.get(key);
  return preview?.channel===channel?preview.value:eq?.processing?.[key];
}
function sliderRange(key){
  const range=processingRanges[key];
  if(key==='delay.time'&&cat?.channels.some(c=>c.index===channel))return [0,341,.1];
  if(key!=='gate.range')return range;
  // Mixing Station builds may represent attenuation as a signed or positive range.
  const value=eq?.processing?.[key];
  if(finite(value)&&Number(value)!==0)gateRangeSigns.set(channel,Math.sign(value));
  return gateRangeSigns.get(channel)===-1 ? [-100,0,.5] : [0,100,.5];
}
function snapProcessing(key,value){
  const [min,max,step]=sliderRange(key);
  return +(Math.round(clamp(value,min,max)/step)*step).toFixed(2);
}
function point(x,y){return dbToX(x)+','+dbToY(y)}
function renderDynamics(){
  for(const [prefix,graph] of dynamicsGraphs){
    const active=eq?.processing?.[prefix+'.on']===true;
    const threshold=processingReading(prefix+'.thr'), secondary=processingReading(graph.secondary);
    const hasThreshold=finite(threshold),hasSecondary=finite(secondary);
    const low=graphBox.min,high=graphBox.max;
    const gain=prefix==='dyn' && finite(processingReading('dyn.gain'))?Number(processingReading('dyn.gain')):0;
    const t=hasThreshold?Number(threshold):-35;
    const ratio=prefix==='dyn'&&hasSecondary?Math.max(1,Number(secondary)):1;
    const depth=prefix==='gate'&&hasSecondary?Math.abs(Number(secondary)):0;
    const pts=prefix==='dyn'?[point(low,low+gain),point(t,t+gain),point(high,t+(high-t)/ratio+gain)]:
      [point(low,low-depth),point(t,t-depth),point(t,t),point(high,high)];
    graph.line.setAttribute('points',hasThreshold?pts.join(' '):'');
    graph.svg.classList.toggle('processorBypassed',!active);
    for(const [dot,x,y,visible] of [
      [graph.threshold,t,t+gain,hasThreshold],
      [graph.adjustment,prefix==='dyn'?high:clamp(t+(t< -93?9:-9),low,high),prefix==='dyn'?t+(high-t)/ratio+gain:t-depth,hasThreshold&&hasSecondary],
    ]){
      dot.toggleAttribute('hidden',!visible);
      dot.setAttribute('cx',dbToX(x));dot.setAttribute('cy',dbToY(y));
    }
  }
}
function dynamicsGraph(prefix,name){
  const ns='http://www.w3.org/2000/svg', svg=document.createElementNS(ns,'svg');
  svg.classList.add('dynamicsGraph');svg.setAttribute('viewBox','0 0 205 118');
  svg.setAttribute('role','img');svg.setAttribute('aria-label',name+' transfer curve. Sliders provide keyboard adjustment.');
  svg.innerHTML='<path class="dynamicsGrid" d="M24 8H192V100H24Z M24 31H192 M24 54H192 M24 77H192 M66 8V100 M108 8V100 M150 8V100"/><path class="unityLine" d="M24 100L192 8"/><text x="23" y="113">−100</text><text x="175" y="113">+20</text><text x="87" y="113">Input dB</text><text x="2" y="15">+20</text><text x="0" y="100">−100</text><polyline/><circle r="5.5"/><circle r="5.5" class="secondHandle"/>';
  const [threshold,adjustment]=svg.querySelectorAll('circle'),line=svg.querySelector('polyline');
  const secondary=prefix==='dyn'?'dyn.ratio':'gate.range';
  for(const [dot,key] of [[threshold,prefix+'.thr'],[adjustment,secondary]]){
    dot.setAttribute('data-control',key);
    let drag=null;
    dot.addEventListener('pointerdown',e=>{
      if(e.button!==0||drag||!finite(eq?.processing?.[key]))return;
      e.preventDefault();dot.setPointerCapture(e.pointerId);
      const matrix=svg.getScreenCTM();
      if(!matrix)return;
      const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(matrix.inverse());
      drag={id:e.pointerId,channel,version:eqVersion,dx:p.x-Number(dot.getAttribute('cx')),dy:p.y-Number(dot.getAttribute('cy')),next:null};
    });
    dot.addEventListener('pointermove',e=>{
      if(drag?.id!==e.pointerId||drag.channel!==channel||drag.version!==eqVersion)return;
      const matrix=svg.getScreenCTM();
      if(!matrix)return;
      const p=new DOMPoint(e.clientX,e.clientY).matrixTransform(matrix.inverse());
      const x=graphBox.min+120*(p.x-drag.dx-graphBox.left)/(graphBox.right-graphBox.left),
        y=graphBox.min+120*(graphBox.bottom-p.y+drag.dy)/(graphBox.bottom-graphBox.top);
      const t=Number(processingReading(prefix+'.thr')),
        gain=finite(processingReading('dyn.gain'))?Number(processingReading('dyn.gain')):0;
      const value=key.endsWith('.thr')?x:prefix==='dyn'?(graphBox.max-t)/Math.max(.1,y-t-gain):
        Math.max(0,t-y)*(sliderRange(key)[0]<0?-1:1);
      drag.next=snapProcessing(key,value);
      dynamicsPreview.set(key,{channel,value:drag.next});reflectProcessing();
    });
    function finish(e,commit){
      if(drag?.id!==e.pointerId)return;
      const old=drag;drag=null;dynamicsPreview.delete(key);
      if(commit&&old.channel===channel&&old.version===eqVersion&&old.next!=null)changeProcessing(key,old.next);
      else reflectProcessing();
    }
    dot.addEventListener('pointerup',e=>finish(e,true));
    dot.addEventListener('pointercancel',e=>finish(e,false));
    dot.addEventListener('lostpointercapture',e=>finish(e,false));
  }
  const frame=document.createElement('div');frame.className='dynamicsFrame';
  const meter=document.createElement('meter'),info=document.createElement('output');
  meter.min=-100;meter.max=20;meter.value=-100;meter.setAttribute('aria-label',name+' input level');
  const liveDot=document.createElementNS(ns,'circle');liveDot.setAttribute('r',3);liveDot.classList.add('dynamicsLiveDot');liveDot.setAttribute('hidden','');
  svg.append(liveDot);frame.append(svg,meter,info);
  dynamicsGraphs.set(prefix,{svg,line,threshold,adjustment,secondary,meter,info,liveDot});
  return frame;
}


const processingFields=new Map();
const groupsOfControls=[
  ['Compressor', 'dyn', [['thr','Threshold','dB'],['ratio','Ratio',':1'],['attack','Attack','ms'],['release','Release','ms'],['gain','Makeup','dB']]],
  ['Gate','gate',[['thr','Threshold','dB'],['range','Range','dB'],['attack','Attack','ms'],['hold','Hold','ms'],['release','Release','ms']]],
  ['Delay','delay',[['time','Time','ms']]],
];
function updateProcessingPanel(){
  const show=mode==='peq' && channel!=null && !panelCollapsed;
  $('processingPanel').hidden=!show;
  $('processingShow').setAttribute('aria-expanded',String(show));
  text($('processingName'),channel==null?'':nameOf(channel));
  if(channel!=null)renderColourChoices($('inlinePalette'),{index:channel,name:nameOf(channel)});
  if(mode==='peq')requestAnimationFrame(()=>{
    const strip=strips.get(channel)?.el;
    if(strip){
      const a=strip.getBoundingClientRect(),b=bank.getBoundingClientRect();
      if(a.left<b.left)bank.scrollLeft+=a.left-b.left-3;
      else if(a.right>b.right)bank.scrollLeft+=a.right-b.right+3;
    }
    updateBankNavigation();
    stateSoon();
  });
}
$('processingShow').onclick=()=>{
  panelCollapsed=!panelCollapsed;updateProcessingPanel();
};
$('processingClose').onclick=()=>{panelCollapsed=true;updateProcessingPanel()};
function showDynamicsMeters(samples){
  for(const [prefix,g] of dynamicsGraphs){
    const sample=samples?.[prefix],active=eq?.processing?.[prefix+'.on']===true;
    const valid=finite(sample?.input)&&finite(sample?.gr);
    g.meter.value=valid?clamp(sample.input,-100,20):-100;
    g.liveDot.toggleAttribute('hidden',!valid);
    if(valid){
      g.liveDot.setAttribute('cx',dbToX(sample.input));g.liveDot.setAttribute('cy',dbToY(sample.input+sample.gr));
    }
    text(g.info,!valid?'No live meter':!active?'Bypassed':prefix==='gate'?
      (sample.gr<-.5?'Engaged · attenuating':'Released · open'):(sample.gr<-.5?'Compressing · '+(-sample.gr).toFixed(1)+' dB GR':'No gain reduction'));
  }
}
function reflectProcessing(){
  for(const [key,field] of processingFields){
    const value=processingReading(key);
    const id=channel, path='ch.'+id+'.'+key;
    const isSwitch=field.tagName==='BUTTON';
    field.disabled=isSwitch?typeof value!=='boolean':!finite(value);
    if(isSwitch)pressed(field,value===true);
    else {
      const [min,max,step]=sliderRange(key);
      field.min=min;field.max=max;field.step=step;
      if(!pending.has(path) || dynamicsPreview.has(key))field.value=finite(value)?value:min;
      text(processingOutputs.get(key),finite(value)?Number(value).toLocaleString(undefined,{maximumFractionDigits:2}):'—');
    }
  }
  const name=$('editChannelName');
  name.disabled=$('applyChannelName').disabled=typeof eq?.channelName!=='string'||renamingChannel;
  if(document.activeElement!==name)name.value=eq?.channelName||'';
  if(Number($('channelEditor').dataset.channel)===channel){
    const delay=eq?.processing?.['delay.time'];
    $('editorChannelName').disabled=renamingChannel;
    if(document.activeElement!==$('editorChannelName'))$('editorChannelName').value=eq?.channelName||'';
    if(finite(delay)&&document.activeElement!==$('editorDelay')){$('editorDelay').value=delay;$('editorDelayValue').textContent=Number(delay).toLocaleString(undefined,{maximumFractionDigits:1})+' ms'}
  }
  renderDynamics();
}
function changeProcessing(key,value){
  if(!eq?.processing||eq.processing[key]==null)return;
  const id=channel;
  write('ch.'+id+'.'+key,value,actual=>{
    if(channel!==id||!eq?.processing)return;
    eq.processing[key]=actual;
    const field=processingFields.get(key);
    if(field?.tagName==='INPUT')field.value=actual;
    reflectProcessing();
  });
}
let renamingChannel=false;
async function saveChannelName(event){
  event.preventDefault();
  const form=event.currentTarget, field=form.querySelector('input'),name=field.value.trim();
  const popup=form.id==='editorNameForm',id=popup?Number($('channelEditor').dataset.channel):channel;
  const apply=form.querySelector('button');
  if(!name||renamingChannel||!Number.isInteger(id))return;
  const oldName=nameOf(id);
  renamingChannel=true;apply.disabled=true;
  try{
    const reply=await api('renameChannel',{channel:id,name});
    if(id===cat.main)cat.mainName=reply.name;
    try{
      for(const key of ['sq-spectrum.patch.v1.','sq-rta-source.v2.']){
        const saved=localStorage.getItem(key+id+'.'+oldName);
        if(saved!=null)localStorage.setItem(key+id+'.'+reply.name,saved);
      }
    }catch{}
    for(const c of [...allStrips(),...mixTargets()])if(c.index===id)c.name=reply.name;
    if(id===channel)$('peqTargetName').textContent=reply.name;
    if(id===geqChannel)$('geqTargetName').textContent=reply.name;
    if(Number($('channelEditor').dataset.channel)===id)$('channelEditorTitle').textContent=reply.name+' · Delay / Name / Colour';
    if(id===channel&&eq)eq.channelName=reply.name;
    layout();status('Channel renamed · '+reply.name);
  }catch(error){status(error.message,true)}
  finally{renamingChannel=false;apply.disabled=false;reflectProcessing()}
}
function buildProcessing(){
  const body=$('processingControls');
  for(const [name,prefix,fields] of groupsOfControls){
    const section=document.createElement('section'), title=document.createElement('header');
    const heading=document.createElement('strong');
    heading.textContent=name;title.append(heading);
    section.append(title);
    const key=prefix+'.on',toggle=button('In',()=>changeProcessing(key,!eq?.processing?.[key]));
    toggle.setAttribute('aria-label',name+' enabled');
    processingFields.set(key,toggle);title.append(toggle);
    if(prefix==='dyn'||prefix==='gate')section.append(dynamicsGraph(prefix,name));
    section.classList.toggle('delayModule',prefix==='delay');
    const grid=document.createElement('div');grid.className='processingKnobs';
    for(const [field,label,units] of fields){
      const key=prefix+'.'+field;
      const node=document.createElement('label'), control=document.createElement('input');
      const caption=document.createElement('span'),out=document.createElement('output');
      control.type='range';control.setAttribute('aria-label',name+' '+label);
      control.oninput=()=>{dynamicsPreview.set(key,{channel,value:control.valueAsNumber});reflectProcessing()};
      control.onchange=()=>{
        dynamicsPreview.delete(key);
        if(Number.isFinite(control.valueAsNumber))changeProcessing(key,control.valueAsNumber);
      };
      caption.append(label+(units?' ('+units+')':''),out);
      node.append(caption,control);grid.append(node);processingOutputs.set(key,out);
      processingFields.set(key,control);
    }
    section.append(grid);
    if(prefix==='delay'){
      const divider=()=>{const hr=document.createElement('hr');hr.className='editorDivider';return hr};
      section.append(divider());
      const form=document.createElement('form');
      form.className='channelRename';
      form.innerHTML='<label>Channel name<input id="editChannelName" required maxlength="24"></label><button id="applyChannelName">Save name</button>';
      form.onsubmit=saveChannelName;
      section.append(form);
      section.append(divider());
      const colourTitle=document.createElement('strong');colourTitle.className='inlineColourTitle';colourTitle.textContent='Channel colour';section.append(colourTitle);
      const palette=document.createElement('div');palette.id='inlinePalette';palette.className='colourPalette';section.append(palette);
      const divider2=divider();divider2.style.marginTop='5px';section.append(divider2);
    }
    body.append(section);
  }
  reflectProcessing();
}
buildProcessing();
$('closeChannelEditor').onclick=()=>$('channelEditor').close();
$('editorNameForm').onsubmit=saveChannelName;
$('editorDelay').oninput=e=>{
  const id=Number($('channelEditor').dataset.channel),value=e.target.valueAsNumber;
  $('editorDelayValue').textContent=value.toLocaleString(undefined,{maximumFractionDigits:1})+' ms';
  if(Number.isInteger(id))write('ch.'+id+'.delay.time',value,actual=>{
    if(channel===id&&eq?.processing){eq.processing['delay.time']=actual;reflectProcessing()}
  });
};

async function loadEq() {
  const version = ++eqVersion;
  dynamicsPreview.clear();
  showDynamicsMeters(null);
  eq = null;
  cutoffDrag=null;points.clear();
  syncEQ();
  if (mode !== 'peq' || channel == null) return;
  try {
    const data = await api('eq', {
      channel
    });
    if (version === eqVersion) {
      eq = data;
      syncEQ();
    }
  } catch (e) {
    status(e.message, true);
  }
}
function edit(key, v) {
  const b = eq?.bands[band];
  if (!b || !finite(b[key])) return;
  const obj = b;
  b[key] = v;
  write('ch.' + channel + '.peq.bands.' + band + '.' + key, v, a => {
    if (finite(a)) {
      obj[key] = +a;
      syncEQ();
    }
  });
  syncEQ();
}
$('width').oninput = e => edit('q', Math.round(.92 * (12.98 / .92) ** (e.target.value / 1000) * 100) / 100);
$('band').onchange = e => {
  band = e.target.selectedIndex;
  syncEQ();
};
$('eqOn').onclick = () => {
  if (!eq) return;
  const current = eq;
  const v = !on(eq.on);
  current.on = v;
  syncEQ();
  write('ch.' + channel + '.peq.on', v, a => {
    current.on = a;
    syncEQ();
  });
};
const lx = f => Math.log(clamp(f, 20, 20000) / 20) / Math.log(1000),
  hz = x => 20 * 1000 ** clamp(x, 0, 1);
function plot() {
  return {
    x: 31,
    y: 12,
    w: Math.max(1, canvas.clientWidth - 53),
    h: Math.max(1, canvas.clientHeight - 34)
  };
}
function draw() {
  if (mode !== 'peq' || !canvas.clientWidth) return;
  const W = canvas.clientWidth,
    H = canvas.clientHeight,
    d = window.devicePixelRatio || 1;
  if (canvas.width !== Math.round(W * d) || canvas.height !== Math.round(H * d)) {
    canvas.width = Math.round(W * d);
    canvas.height = Math.round(H * d);
  }
  ctx.setTransform(d, 0, 0, d, 0, 0);
  ctx.clearRect(0, 0, W, H);
  const p = plot(),
    X = f => p.x + p.w * lx(f),
    Y = g => p.y + p.h * (.5 - g / 30);
  function line(pts, color, width = 1) {
    ctx.beginPath();
    pts.forEach(([x, y], i) => i ? ctx.lineTo(x, y) : ctx.moveTo(x, y));
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.stroke();
  }
  ctx.font = '10px monospace';
  ctx.fillStyle = '#94a7ac';
  for (const f of [20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000]) {
    line([[X(f), p.y], [X(f), p.y + p.h]], '#28363e');
    if (W > 550 || [20, 100, 1000, 10000].includes(f)) ctx.fillText(f >= 1000 ? f / 1000 + 'k' : f, X(f) - 7, H - 5);
  }
  for (const g of [-12, -6, 0, 6, 12]) {
    line([[p.x, Y(g)], [p.x + p.w, Y(g)]], g ? '#28363e' : '#56666c');
    ctx.fillText(g, 3, Y(g) + 3);
  }
  if (bins.length > 1) {
    const axis = selectedAxis.length === bins.length ? selectedAxis : null;
    const pts = bins.map((v, i) => [p.x + p.w * (axis ? lx(axis[i]) : i / (bins.length - 1)), p.y + p.h * (1 - clamp((v + 110) / 110, 0, 1))]);
    ctx.beginPath();ctx.moveTo(pts[0][0],p.y+p.h);for(const pt of pts)ctx.lineTo(...pt);ctx.lineTo(pts.at(-1)[0],p.y+p.h);ctx.closePath();ctx.fillStyle='rgba(255,184,54,.20)';ctx.fill();
    line(pts, '#ffd268', 2.8);
    if(axis){
      const top=pts[bins.indexOf(Math.max(...bins))];
      ctx.beginPath();ctx.arc(top[0],top[1],3.5,0,Math.PI*2);ctx.fillStyle='#fff1c6';ctx.fill();
    }
    const idx = bins.indexOf(Math.max(...bins));
    const edge=bandFloorEdges(bins,axis);
    if(edge.last){
      const x=X(edge.last);
      line([[x,p.y],[x,p.y+p.h]],'#ffbabe',1);
    }
    if(edge.first){
      const x=X(edge.first);
      line([[x,p.y],[x,p.y+p.h]],'#ffbabe',1);
    }
    const source=$('rtaSource').value;
    const label=source==='host'?nameOf(channel)+' · show PC return '+(lastTrace.lanes||[]).map(n=>n+1).join('/') : source==='usb'?nameOf(channel)+' · USB':source==='channel'?
      (lastTrace.boundIndex!=null?'SQ shared · '+nameOf(channel):'SQ index '+channel+' · requested '+nameOf(channel)+(focusError?' · selection unconfirmed':'')):
      'Shared SQ RTA '+(Number(source)+1)+' · source set on SQ';
    text($('peak'),Math.max(...bins)<=-110?label+' · below display floor':
      axis?label+' · '+Math.round(axis[idx])+' Hz peak · '+Math.round(bins[idx])+' dB'+
        (edge.first?' · meter floor below '+Math.round(edge.first)+' Hz':'')+
        (edge.last?' · meter floor from '+Math.round(edge.last)+' Hz':''):
        label+' · band '+(idx+1)+' peak · nominal axis');
  } else text($('peak'), rtaNote==='Live'?'SQ RTA · waiting for fresh samples':rtaNote||'Waiting for SQ RTA');
  const bands = eq?.bands || [];
  const usable = bands.filter((b,i) => finite(b.freq) && b.freq>0 && (isCut(b,i)||(finite(b.gain)&&finite(b.q)&&b.q>0)));
  if (usable.length || on(eq?.hpf?.on)) {
    const pts = [];
    for (let x = 0; x <= p.w; x += 2) {
      const f = hz(x / p.w);
      let g=on(eq?.hpf?.on)&&finite(eq.hpf.freq)?-10*Math.log10(1+(eq.hpf.freq/f)**4):0;
      for (const b of usable) {
        const r = f / b.freq,
          A = 10 ** (b.gain / 40),
          term = (r - 1 / r) ** 2;
        const kind=shapeOf(b,bands.indexOf(b)).toLowerCase();
        if(isCut(b,bands.indexOf(b))){g-=10*Math.log10(1+(b===bands[0]?1/r:r)**4);continue}
        if (kind.includes('shelf')) {
          const low = b === bands[0];
          g += b.gain / (1 + (low ? r : 1 / r) ** (2 * Math.max(.2, b.q)));
        } else g += 10 * Math.log10((term + (A / b.q) ** 2) / (term + (1 / (A * b.q)) ** 2));
      }
      pts.push([p.x + x, Y(clamp(g, -15, 15))]);
    }
    line(pts, on(eq.on) ? '#e5ebe5' : '#687778', 2);
  }
  bandDots().forEach(({i,x,y,anchorX,anchorY,valid}) => {
    const b=bands[i];
    if(x!==anchorX||y!==anchorY) line([[anchorX,anchorY],[x,y]],colors[i]);
    ctx.beginPath();
    ctx.arc(x, y, band === i ? 9 : 7, 0, 2 * Math.PI);
    ctx.fillStyle = valid ? colors[i] : '#677078';
    ctx.fill();
    if (band === i) {
      ctx.strokeStyle = 'white';
      ctx.lineWidth = 1.3;
      ctx.stroke();
    }
    ctx.fillStyle = '#071315';
    ctx.textAlign = 'center';
    ctx.fillText(isCut(b,i)?(i===0?'HP':'LP'):i+1,x,y+3);
    ctx.textAlign = 'left';
  });
  for(const h of cutoffPoints()){
    ctx.beginPath();ctx.arc(h.x,h.y,11,0,2*Math.PI);ctx.fillStyle=h.allowed?(h.active?'#ffb063':'#b7c4ce'):'#61666c';ctx.fill();
    ctx.fillStyle='#111820';ctx.textAlign='center';ctx.fillText(h.kind,h.x,h.y+3);ctx.textAlign='left';
  }
}
function pos(e) {
  const r = canvas.getBoundingClientRect();
  return [e.clientX - r.left, e.clientY - r.top];
}

let startGap = 0,
  startQ = 1;
function gap() {
  const [a, b] = [...points.values()];
  return Math.max(3, Math.hypot(a[0] - b[0], a[1] - b[1]));
}
canvas.onpointerdown = e => {
  if (!eq || points.size >= 2) return;
  const pt = pos(e),
    p = plot();
  const handle=cutoffPoints().find(h=>Math.hypot(pt[0]-h.x,pt[1]-h.y)<=12);
  if(!points.size&&handle){
    if(!handle.allowed){status(handle.kind+' control unavailable in the SQ API for this target.',true);return}
    cutoffDrag={...handle,channel,id:e.pointerId,start:pt[0],moved:false};canvas.setPointerCapture(e.pointerId);return;
  }
  if (!points.size) {
    let nearest = -1,
      dist = 32;
    bandDots().forEach(({i,x,y,valid})=>{
      if(!valid)return;
      const d=Math.hypot(x-pt[0],y-pt[1]);
      if (d < dist) {
        dist = d;
        nearest = i;
      }
    });
    if (nearest < 0) return;
    band = nearest;
    syncEQ();
  }
  canvas.setPointerCapture(e.pointerId);
  points.set(e.pointerId, pt);
  if (points.size === 2) {
    startGap = gap();
    startQ = eq.bands[band].q;
  }
};
let pinch = false;
canvas.onpointermove = e => {
  if(cutoffDrag?.id===e.pointerId){
    const p=plot(),x=pos(e)[0];cutoffDrag.moved ||= Math.abs(x-cutoffDrag.start)>3;
    cutoffDrag.bypass=Boolean(cutoffDrag.pre && x <= p.x+2);
    cutoffDrag.freq=clamp(Math.round(hz((x-p.x)/p.w)),20,cutoffDrag.pre?2000:20000);draw();return
  }
  if (!points.has(e.pointerId) || !eq) return;
  const pt = pos(e);
  points.set(e.pointerId, pt);
  if (points.size === 2) {
    pinch = true;
    edit('q', Math.round(clamp(startQ * startGap / gap(), .92, 12.98) * 100) / 100);
  } else if (!pinch) {
    const p = plot();
    edit('freq', Math.round(hz((pt[0] - p.x) / p.w)));
    if(!isCut(eq.bands[band],band))edit('gain', Math.round(clamp((.5 - (pt[1] - p.y) / p.h) * 30, -15, 15) * 10) / 10);
  }
};
canvas.onlostpointercapture = canvas.onpointercancel = canvas.onpointerup = e => {
  if(cutoffDrag?.id===e.pointerId){const d=cutoffDrag;cutoffDrag=null;if(e.type==='pointerup')commitCut(d);draw()}
  points.delete(e.pointerId);
  if (!points.size) pinch = false;
};
new ResizeObserver(draw).observe(canvas);
let customViews=[], draftIds=[], dragViewId=null;
function selectCustomView(name){
  view=customViews.find(v=>v.name===name)||null;
  $('mixView').value=view?.name||'';
  if(mode==='settings')loadViewDraft(view?.name||'');
  else if(cat){rememberBank();layout()}
}
async function reloadCustomViews(){
  const {views}=await api('customViews');
  renderViewOptions(views);
}
function renderViewOptions(views){
  customViews=views;
  $('mixView').replaceChildren(new Option('All channels',''),...views.map(v=>new Option(v.name,v.name)));
  $('mixView').value=view?.operator&&views.some(v=>v.name===view.name)?view.name:'';
  $('mixView').disabled=false;
  if(mode==='settings')renderGroupSlots();
}
function loadViewDraft(name){
  $('groupType').value='view';
  const existing=customViews.find(v=>v.name===name);
  const empty=Array.from({length:8},(_,i)=>i).find(i=>!customViews.some(v=>v.slot===i));
  renderGroupSlots('view:'+(existing?.slot??empty??0));
  loadGroupSelection();
}
function moveDraft(from,to){
  if(from===to||from<0||to<0||to>=draftIds.length)return;
  draftIds.splice(to,0,draftIds.splice(from,1)[0]);
  renderViewDraft();
}
let viewGroups=[],groupRequest=0,groupBusy=false;
const groupType=$('groupType'), slotPicker=$('groupSlot'), groupName=$('groupName');
const groupStatus=message=>text($('groupEditStatus'),message);
function groupSelection(){
  const key=slotPicker.value;
  if(groupType.value==='view')return customViews.find(v=>v.slot===Number(key.split(':')[1]));
  return viewGroups.find(g=>g.key===key);
}
function renderGroupSlots(preferred=slotPicker.value){
  const kind=groupType.value;
  const count=kind==='view'?Math.max(8,...customViews.map(v=>v.slot+1)):8;
  const options=Array.from({length:count},(_,i)=>{
    const key=kind+':'+i;
    const group=kind==='view'?customViews.find(v=>v.slot===i):viewGroups.find(g=>g.key===key);
    const name=group?.name||(kind==='view'?'Empty':'Unavailable');
    return new Option((i+1)+' · '+name,key);
  });
  slotPicker.replaceChildren(...options);
  slotPicker.value=options.some(o=>o.value===preferred)?preferred:options[0].value;
}
function loadGroupSelection(){
  const group=groupSelection();
  draftIds=[...(group?.ids||[])];
  groupName.value=group?.name||'';
  groupName.maxLength=groupType.value==='view'?40:24;
  groupStatus(groupType.value==='view'?'Tap tiles, then save the view.':'Tile changes apply to the SQ immediately.');
  renderViewDraft();
}
async function refreshViewGroups(){
  const revision=++groupRequest;
  try{
    const {groups}=await api('viewGroups');
    if(revision!==groupRequest)return;
    const wasKnown=Boolean(groupSelection());
    viewGroups=groups;
    if(mode==='settings'){
      renderGroupSlots();
      if(!wasKnown&&groupType.value!=='view')groupName.value=groupSelection()?.name||'';
      renderViewDraft();
    }
  }catch(error){groupStatus(error.message)}
}
function refreshGroupButtons(){
  const isView=groupType.value==='view',group=groupSelection();
  groupType.disabled=slotPicker.disabled=groupBusy;
  groupName.disabled=groupBusy||(!isView&&!group?.renameable);
  $('renameGroup').disabled=groupBusy||!group||(!isView&&!group.renameable);
  $('clearGroup').disabled=groupBusy||(isView?!draftIds.length:!group?.ids.length);
  $('storeView').hidden=$('deleteView').hidden=!isView;
  $('storeView').disabled=groupBusy;
  $('deleteView').disabled=groupBusy||!group;
}
async function mutateGroup(group,updates){
  if(groupBusy)return;
  groupBusy=true;renderViewDraft();
  try{
    for(const update of updates)await api('editGroup',{group,...update});
    groupStatus('Group updated on the SQ.');
  }catch(error){groupStatus(error.message)}
  finally{
    await refreshViewGroups();
    groupBusy=false;
    groupName.value=groupSelection()?.name||'';
    renderViewDraft();
  }
}
async function writeView(op,payload,after){
  if(groupBusy)return;
  groupBusy=true;refreshGroupButtons();
  try{await api(op,payload);await reloadCustomViews();after()}
  catch(error){groupStatus(error.message)}
  finally{groupBusy=false;renderViewDraft()}
}
groupType.onchange=()=>{renderGroupSlots();loadGroupSelection()};
slotPicker.onchange=loadGroupSelection;
$('renameGroup').onclick=()=>{
  const group=groupSelection(), name=groupName.value.trim();
  if(!group||!name)return;
  if(groupType.value!=='view'){mutateGroup(group.key,[{action:'name',name}]);return}
  writeView('renameView',{previous:group.name,name},()=>{
    if(view?.name===group.name)view=customViews.find(v=>v.name===name)||null;
    $('mixView').value=view?.operator?view.name:'';
    groupStatus('View renamed · '+name);
  });
};
$('clearGroup').onclick=()=>{
  const group=groupSelection();
  if(groupType.value==='view'){
    if(!confirm('Clear members from this view draft?'))return;
    draftIds=[];renderViewDraft();groupStatus('Members cleared. Save the view to apply.');
  }else if(group&&confirm('Clear all members from '+group.name+'?')){
    mutateGroup(group.key,group.ids.map(channel=>({action:'member',channel,enabled:false})));
  }
};

function renderViewDraft(){
  const tiles=$('viewTiles'), row=$('viewSequence');
  const oldScroll=row.scrollLeft, availableScroll=tiles.parentElement.scrollTop;
  tiles.replaceChildren();row.replaceChildren();
  const available=viewStrips(), byId=new Map(available.map(c=>[c.index,c]));
  function tile(c,action){
    const el=button('',action),tag=document.createElement('small'), name=document.createElement('b');
    tag.textContent=c.label||'CH '+String(c.index+1).padStart(2,'0');
    name.textContent=c.name;el.title=c.name;el.className='viewTile';el.append(tag,name);
    const groups=viewGroups.filter(g=>g.ids.includes(c.index));
    if(groups.length){
      const memberships=document.createElement('span');memberships.className='viewMemberships';
      for(const g of groups){
        const chip=document.createElement('span');
        chip.textContent=(g.kind==='dca'?'DCA · ':g.kind==='mute'?'Mute · ':'')+g.name;
        memberships.append(chip);
      }
      el.title=c.name+' — '+groups.map(g=>g.name).join(', ');
      el.append(memberships);
    }
    paintStrip(el,c);
    return el;
  }
  const isView=groupType.value==='view', group=groupSelection();
  row.parentElement.hidden=false;
  row.parentElement.querySelector('h2').textContent=isView?'Selected channels in viewing order':'Selected group members';
  for(const c of available){
    const members=isView?draftIds:group?.ids||[];
    const active=members.includes(c.index);
    const el=tile(c,()=>{
      if(!isView){mutateGroup(group.key,[{action:'member',channel:c.index,enabled:!active}]);return}
      draftIds=active?draftIds.filter(i=>i!==c.index):[...draftIds,c.index];
      renderViewDraft();
    });
    el.disabled=groupBusy||(!isView&&!(group?.eligible||[]).includes(c.index));
    pressed(el,active);tiles.append(el);
  }
  const selected=isView?draftIds:group?.ids||[];
  selected.forEach((id,i)=>{
    const c=byId.get(id);if(!c)return;
    const wrapper=document.createElement('div');wrapper.className='orderedTile';
    const el=tile(c,()=>{});
    el.draggable=isView;
    if(isView)el.title+=' · Drag to reorder';
    el.ondragstart=e=>{dragViewId=id;e.dataTransfer.effectAllowed='move';e.dataTransfer.setData('text/plain',String(id))};
    el.ondragend=()=>{dragViewId=null};
    wrapper.ondragover=e=>{if(dragViewId!=null)e.preventDefault()};
    wrapper.ondrop=e=>{if(dragViewId!=null){e.preventDefault();moveDraft(draftIds.indexOf(dragViewId),i);dragViewId=null}};
    const prev=button('←',()=>moveDraft(i,i-1)),next=button('→',()=>moveDraft(i,i+1));
    prev.disabled=i===0;next.disabled=i===draftIds.length-1;
    prev.setAttribute('aria-label','Move '+c.name+' left');
    next.setAttribute('aria-label','Move '+c.name+' right');
    const remove=()=>{
      if(!isView){mutateGroup(group.key,[{action:'member',channel:id,enabled:false}]);return}
      draftIds=draftIds.filter(index=>index!==id);renderViewDraft();
    };
    const removeButton=button('×',remove);
    removeButton.disabled=groupBusy;
    removeButton.className='removeViewChannel';removeButton.setAttribute('aria-label','Remove '+c.name);
    let touchStart;
    el.addEventListener('pointerdown',e=>{if(e.pointerType==='touch'){touchStart=e.clientY;el.setPointerCapture(e.pointerId)}});
    el.addEventListener('pointercancel',()=>{touchStart=undefined});
    el.addEventListener('pointerup',e=>{
      if(touchStart!=null&&Math.abs(e.clientY-touchStart)>35)remove();
      touchStart=undefined;
    });
    wrapper.append(el);if(isView)wrapper.append(prev,next);wrapper.append(removeButton);row.append(wrapper);
  });
  row.scrollLeft=oldScroll;
  tiles.parentElement.scrollTop=availableScroll;
  refreshGroupButtons();
}
$('mixView').onchange=e=>selectCustomView(e.target.value);
$('storeView').onclick=()=>{
  const current=groupSelection(),name=groupName.value.trim();
  if(!name||(!draftIds.length&&!current)){groupStatus('Enter a name and select channels for the new view.');return}
  if(current&&name!==current.name){groupStatus('Use Rename to change the name, then Save view.');return}
  if(!current&&customViews.some(v=>v.name===name)){groupStatus('That view name is already in use.');return}
  writeView('saveView',{name,slot:Number(slotPicker.value.split(':')[1]),ids:draftIds,empty:Boolean(current)},()=>{
    selectCustomView(name);groupStatus('Saved view · '+name);
  });
};
$('deleteView').onclick=()=>{
  const group=groupSelection();
  if(!group||!confirm('Delete the saved view “'+group.name+'”?'))return;
  writeView('deleteView',{name:group.name},()=>{
    if(view?.name===group.name)view=null;
    $('mixView').value=view?.operator?view.name:'';
    loadGroupSelection();groupStatus('Deleted view · '+group.name);
  });
};

async function init() {
  try {
    const data = await api('catalogue');
    cat = data;

    view = null;
    renderViewOptions(cat.customViews||[]);
    if(mode==='settings'){loadViewDraft('');refreshViewGroups()}
    selectedAxis = cat.axis || [];
    channel = cat.channels[0]?.index ?? null;
    refreshGeqTargets();followFocus();
    $('peqTargetName').textContent=nameOf(channel);
    document.body.classList.add('live');
    if(mode!=='settings')layout();
    if (mode === 'peq') loadEq();
    status('Connected to Mixing Station');
  } catch (e) {
    status(e.message, true);
    document.body.classList.remove('live');
  }
}
$('retry').onclick = init;
setInterval(stateSoon, 1200);
setInterval(() => {
  if (live && !document.hidden && !$('drawer').hidden && !pending.size) groups();
}, 2500);
setInterval(async () => {
  if (cutoffDrag || resetting || !live || document.hidden || mode !== 'peq' || !eq || points.size || pending.size || $('width').matches(':active')) return;
  const v = eqVersion,
    ts = performance.now();
  try {
    const data = await api('eq', {
      channel
    });
    if (v === eqVersion && !points.size && !pending.size && [...changed.values()].every(t => t <= ts)) {
      eq = data;
      syncEQ();
    }
  } catch (e) {
    status(e.message, true);
  }
}, 1400);
window.addEventListener('message', e => {
  if (e.origin === location.origin && e.source === parent && typeof e.data?.sqDeskVisible === 'boolean') {
    live = e.data.sqDeskVisible;
    if (live) {stateSoon();resumeCapture()}
  }
});
const geqFrequencies = [31.5,40,50,63,80,100,125,160,200,250,315,400,500,630,800,1000,1250,1600,2000,2500,3150,4000,5000,6300,8000,10000,12500,16000];
let geqChannel = null, geqEpoch = 0, geqRows = [], rtaNote = '', resetting = false, geqReading = false;
function refreshGeqTargets() {
  selectGeq(channel);
}
function selectGeq(id) {
  geqChannel=id; geqEpoch++;
  $('geqTargetName').textContent=nameOf(id);
  const paths=cat.geq?.[id] || [];
  $('geqBands').replaceChildren(); geqRows=[];
  $('geqInfo').textContent=paths.length?'':(cat.channels.some(c=>c.index===id)?'Input spectrum · GEQ available on mix outputs':'No graphic EQ published for this output');
  $('resetGeq').disabled=true;
  geqFrequencies.forEach((hz,i)=>{
    const strip=document.createElement('label');
    strip.className='geqStrip';
    const name=document.createElement('b'), slider=document.createElement('input'), value=document.createElement('output');
    name.textContent=hz>=1000?hz/1000+'k':String(hz);
    slider.type='range';slider.min=-12;slider.max=12;slider.step=.1;slider.value=0;slider.disabled=true;
    slider.setAttribute('aria-label',name.textContent+' Hz graphic EQ gain');
    const apply=v=>{
      const valid=finite(v);
      slider.disabled=!valid;value.textContent=valid?Number(v).toFixed(1):'—';
      if(valid)slider.value=v;
      strip.classList.toggle('hot',valid&&v>=10);
    };
    const path=paths[i];
    slider.oninput=()=>{
      const db=Number(slider.value);apply(db);
      write(path,db,actual=>{if(!slider.matches(':active'))apply(actual)});
    };
    const signal=document.createElement('i');signal.className='bandSignal';
    const peakLabel=document.createElement('small');peakLabel.className='spectrumValue';
    peakLabel.title='Measured spectrum level (dB)';value.title='Graphic EQ gain (dB)';
    strip.append(name,slider,signal,value,peakLabel);attachStripGesture(strip,slider,$('geqBands'));$('geqBands').append(strip);geqRows.push({slider,apply,path,signal,peakLabel});apply(null);
  });
  readGeq();
}
async function readGeq() {
  if($('geq').hidden||geqChannel==null||!cat?.geq?.[geqChannel]||!live||document.hidden||geqReading)return;
  const version=geqEpoch,start=performance.now();geqReading=true;
  try {
    const {values}=await api('geq',{channel:geqChannel});if(version!==geqEpoch)return;
    values.forEach((v,i)=>{const row=geqRows[i];if(!row.slider.matches(':active')&&untouched(row.path,start))row.apply(v)});
    $('resetGeq').disabled=values.length!==28||values.some(v=>!finite(v))||resetting;
  } catch(e){status(e.message,true)} finally{geqReading=false}
}
setInterval(readGeq,1400);

function shapeOf(b,i){
  const options=cat?.types?.[i]||{};
  return Object.keys(options).find(k=>String(options[k]).toLowerCase()===String(b?.type).toLowerCase()) || String(b?.type??'');
}
function isCut(b,i){return /^(hpf|lpf|high.?pass|low.?pass)$/i.test(shapeOf(b,i))}
function bandDots() {
  const p=plot(),dots=[];
  for(const [i,b] of (eq?.bands||[]).entries()){
    const valid=finite(b.freq)&&b.freq>0;
    const x=p.x+p.w*lx(valid?b.freq:[80,350,2500,10000][i]);
    const y=p.y+p.h*(.5-(isCut(b,i)||!finite(b.gain)?0:clamp(+b.gain,-15,15))/30);
    let px=x,py=y;
    // Separate coincident filters while retaining the original frequency anchor.
    for(let n=0;dots.some(d=>Math.hypot(d.x-px,d.y-py)<21)&&n<12;n++){
      const offset=22*(1+Math.floor(n/2))*(n%2?-1:1);
      px=clamp(x+offset,11,canvas.clientWidth-11);
      if(n>5)py=clamp(y+22,11,canvas.clientHeight-11);
    }
    dots.push({i,x:px,y:py,anchorX:x,anchorY:y,valid});
  }
  return dots;
}
function syncShape(){
  const sel=$('shape'),options=cat?.types?.[band]||{},b=eq?.bands[band];
  const choices=Object.keys(options).filter(k=>k!==(band===0?'LPF':'HPF'));
  const current=shapeOf(b,band);
  $('shapeField').hidden=!b||choices.length<2;
  sel.replaceChildren();
  if(!choices.includes(current))sel.add(new Option(current||'Select shape',''));
  for(const k of choices)sel.add(new Option(k,k));
  sel.value=choices.includes(current)?current:'';
  sel.disabled=!b||!choices.length||resetting;
  $('resetPeq').disabled=resetting||!eq||eq.bands.some((b,i)=>isCut(b,i)?!cat.types?.[i]?.hasOwnProperty('Bell'):!finite(b.gain));
}
$('shape').onchange=async e=>{
  const i=channel,b=band,kind=e.target.value;if(!kind)return;
  try{await api('shape',{channel:i,band:b,kind});if(channel===i)await loadEq()}catch(err){status(err.message,true);syncShape()}
};
async function resetEq(which){
  if(resetting||pending.size)return;
  const graphic=which==='GEQ',id=graphic?geqChannel:channel;
  const name=nameOf(id);
  if(!window.confirm('Flatten '+which+' on '+name+'?'))return;
  resetting=true; $('resetPeq').disabled=true;$('resetGeq').disabled=true;
  const sections=[$('eq'),$('geq')];sections.forEach(el=>el.inert=true);
  let completed=0;
  try{
    if(graphic){
      for(const path of cat.geq[id]){await api('write',{path,value:0});completed++}
    } else {
      const state=await api('eq',{channel:id});
      for(const [i,b] of state.bands.entries()){
        if(isCut(b,i))await api('shape',{channel:id,band:i,kind:'Bell'});
        await api('write',{path:'ch.'+id+'.peq.bands.'+i+'.gain',value:0});completed++;
      }
    }
    status(which+' flat · '+name);
  }catch(e){status(which+' reset stopped after '+completed+' bands. '+e.message,true)}
  finally{resetting=false;sections.forEach(el=>el.inert=false);await loadEq();await readGeq()}
}
$('resetPeq').onclick=()=>resetEq('PEQ');$('resetGeq').onclick=()=>resetEq('GEQ');

$('preHpf').onclick=()=>{
  const h=eq?.hpf;if(!h)return;
  write('ch.'+channel+'.preamp.filter.0.on',!on(h.on),a=>{h.on=a;syncEQ()});
};
let audioCtx=null, audioStream=null, analysers=[], captureRevision=0, lastTrace={}, focusError='';
const captureKey=()=> 'sq-spectrum.patch.v1.'+channel+'.'+nameOf(channel);
function stopAudio(){
  captureRevision++;analysers=[];bins=[];
  audioStream?.getTracks().forEach(t=>t.stop());audioStream=null;
  audioCtx?.close().catch(()=>{});audioCtx=null;
}
let hostChoices=[], hostRequest=0;
function hostLanes(){
  const picker=$('hostLanes'), device=hostChoices.find(d=>d.name===$('hostDevice').value);
  picker.replaceChildren();
  if(device)for(let i=0;i<device.channels;i++){
    picker.add(new Option('Return '+(i+1),String(i)));
    if(i%2===0 && i+1<device.channels)picker.add(new Option('Stereo '+(i+1)+'/'+(i+2),i+'+'+(i+1)));
  }
  $('hostSave').disabled=!device;
}
async function showHostControls(){
  const revision=++hostRequest,show=$('rtaSource').value==='host';
  for(const k of ['hostDevice','hostLanes','hostSave'])$(k).hidden=!show;
  if(!show)return;
  const select=$('hostDevice');select.replaceChildren(new Option('Finding recording endpoints…',''));
  $('hostSave').disabled=true;$('hostLanes').replaceChildren();
  try{
    const {devices}=await api('hostDevices');
    if(revision!==hostRequest)return;
    hostChoices=devices;
    select.replaceChildren(new Option(devices.length?'Choose SQ recording endpoint':'No Windows recording endpoint available',''));
    for(const d of devices)select.add(new Option(d.name,d.name));
    const route=cat.hostRoutes?.[channel];
    if(route)select.value=route.device;
    hostLanes();
    if(route)$('hostLanes').value=route.lanes.join('+');
  }catch(e){if(revision===hostRequest){select.replaceChildren(new Option('Recording endpoint unavailable',''));status(e.message,true)}}
}
$('hostDevice').onchange=hostLanes;
$('hostSave').onclick=async()=>{
  const id=channel,device=$('hostDevice').value;
  if(!device || !$('hostLanes').value)return;
  try{
    const {route}=await api('hostMap',{channel:id,device,lanes:$('hostLanes').value.split('+').map(Number)});
    cat.hostRoutes[id]=route;
    if(id===channel){openSources(false);followFocus();status('Assigned '+device+' to '+nameOf(id));}
  }catch(e){status(e.message,true)}
};
function openSources(show){
  $('sourcePanel').hidden=!show;
  $('sourceSetup').setAttribute('aria-expanded',String(show));
  if(show)$('rtaSource').focus();
}
$('sourceSetup').onclick=()=>openSources($('sourcePanel').hidden);
$('closeSources').onclick=()=>{openSources(false);$('sourceSetup').focus()};
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!$('sourcePanel').hidden)openSources(false)});
function sourceKey(){return 'sq-rta-source.v2.'+channel+'.'+nameOf(channel)}
function restoreSource(){
  stopAudio();
  let choice='channel';
  try{choice=localStorage.getItem(sourceKey()) || (cat.hostRoutes?.[channel] ? 'host' : getPatch() ? 'usb' : 'channel')}catch{}
  $('rtaSource').value=['channel','0','1','usb','host'].includes(choice)?choice:'channel';
  $('audioInput').hidden=$('captureLane').hidden=true;
  showHostControls();
}
function getPatch(){try{return JSON.parse(localStorage.getItem(captureKey()))}catch{return null}}
async function listInputs(){
  const devices=await navigator.mediaDevices.enumerateDevices(),s=$('audioInput');
  s.replaceChildren(new Option('Choose routed audio input…',''));
  for(const d of devices.filter(x=>x.kind==='audioinput'&&x.deviceId))s.add(new Option(d.label||'Audio input '+s.length,d.deviceId));
  s.hidden=false;
}
async function selectCaptureTarget(ask=false){
  stopAudio();const revision=captureRevision;
  $('audioInput').hidden=$('captureLane').hidden=true;
  rtaNote='Choose the SQ capture device and return for '+nameOf(channel);frequencyMeters();draw();
  try{
    if(!navigator.mediaDevices)throw Error('Open the workspace on localhost or HTTPS for USB capture.');
    if(ask && !getPatch()){
      const tmp=await navigator.mediaDevices.getUserMedia({audio:true});
      tmp.getTracks().forEach(t=>t.stop());
    }
    if(revision!==captureRevision)return;
    await listInputs();
    if(revision!==captureRevision)return;
    const patch=getPatch();
    if(patch){$('audioInput').value=patch.device;await openCapture(patch.device,patch.lane,false)}
  }catch(e){if(revision===captureRevision){rtaNote=e.message;draw()}}
}
async function openCapture(device,lane,save){
  stopAudio();const rev=captureRevision,id=channel;
  if(!device)return;
  try{
    const ctx=new AudioContext();audioCtx=ctx;await ctx.resume();
    const stream=await navigator.mediaDevices.getUserMedia({audio:{deviceId:{exact:device},
      channelCount:{ideal:32},echoCancellation:false,noiseSuppression:false,autoGainControl:false}});
    if(rev!==captureRevision){stream.getTracks().forEach(t=>t.stop());return}
    audioStream=stream;
    const count=Math.min(32,stream.getAudioTracks()[0].getSettings().channelCount||1);
    const picker=$('captureLane');picker.replaceChildren();
    for(let i=0;i<count;i++){
      picker.add(new Option('USB input '+(i+1),String(i)));
      if(i%2===0 && i+1<count)picker.add(new Option('Stereo '+(i+1)+'/'+(i+2),i+'+'+(i+1)));
    }
    if(![...picker.options].some(o=>o.value===lane)){
      if(!save)throw Error('Saved USB channel is unavailable. Choose its current patch.');
      lane='0';
    }
    picker.value=lane;picker.hidden=false;
    const source=ctx.createMediaStreamSource(stream),splitter=ctx.createChannelSplitter(count);
    source.connect(splitter);
    analysers=lane.split('+').map(n=>{
      const analyser=ctx.createAnalyser();analyser.fftSize=8192;analyser.smoothingTimeConstant=.65;
      splitter.connect(analyser,Number(n));return analyser;
    });
    if(ctx.state==='suspended')await ctx.resume();
    if(save)localStorage.setItem(captureKey(),JSON.stringify({device,lane}));
    const axis=Array.from({length:121},(_,i)=>20*1000**(i/120));
    const data=analysers.map(a=>new Float32Array(a.frequencyBinCount));
    function tick(){
      if(rev!==captureRevision||id!==channel||!audioCtx)return;
      analysers.forEach((a,i)=>a.getFloatFrequencyData(data[i]));
      const resolution=ctx.sampleRate/8192;
      selectedAxis=axis;
      bins=axis.map(f=>{
        const lo=Math.max(1,Math.round(f/1.029/resolution)),hi=Math.min(data[0].length-1,Math.max(lo,Math.round(f*1.029/resolution)));
        let peak=-120;
        for(const lane of data)for(let i=lo;i<=hi;i++)if(Number.isFinite(lane[i]))peak=Math.max(peak,lane[i]);
        return peak;
      });
      if(Math.max(...bins)<=-109.9){bins=[];rtaNote='USB · no signal on the mapped return for '+nameOf(channel)}
      frequencyMeters();draw();setTimeout(tick,50);
    }
    tick();
  }catch(e){if(rev===captureRevision){stopAudio();rtaNote=e.message;draw()}}
}
$('audioInput').onchange=e=>openCapture(e.target.value,'0',true);
$('captureLane').onchange=e=>openCapture($('audioInput').value,e.target.value,true);
$('rtaSource').onchange=()=>{
  try{localStorage.setItem(sourceKey(),$('rtaSource').value)}catch{}
  stopAudio();$('audioInput').hidden=$('captureLane').hidden=true;selectedAxis=cat?.axis||[];
  showHostControls();followFocus();if($('rtaSource').value==='usb')selectCaptureTarget(true);else draw();
};
$('sharedLive').onclick=()=>{
  $('rtaSource').value=$('sharedLive').dataset.index;
  $('rtaSource').onchange();
};
$('rtaReport').onclick=async()=>{
 const report={target:nameOf(channel),channelIndex:channel,source:$('rtaSource').value,
   focusAcknowledged:focused===channel,focusError,transport:lastTrace,
   recentMeasurements:spectrumHistory.filter(s=>Date.now()-s.time<5000),status:rtaNote,receivedFloorEdges:bandFloorEdges(bins,selectedAxis),frequenciesHz:selectedAxis,axisCount:selectedAxis.length,bandCount:bins.length,bands:bins};
 try {Object.assign(report,await api('rtaReport'))}catch(e){report.discoveryError=e.message}
 const url=URL.createObjectURL(new Blob([JSON.stringify(report,null,2)],{type:'application/json'}));
 const a=document.createElement('a');a.href=url;a.download='Bandaoke-SQ-RTA.json';a.click();setTimeout(()=>URL.revokeObjectURL(url),1000);
};
function leaveAudio(){if($('rtaSource').value==='usb'){stopAudio();rtaNote='USB capture paused';frequencyMeters();draw()}}
window.addEventListener('pagehide',stopAudio);
function resumeCapture(){
  if(live && !document.hidden && mode==='peq' && $('rtaSource').value==='usb' && !audioCtx)selectCaptureTarget();
}
document.addEventListener('visibilitychange',()=>{if(document.hidden)leaveAudio();else resumeCapture()});
window.addEventListener('message',e=>{if(e.origin===location.origin&&e.source===parent&&e.data?.sqDeskVisible===false)leaveAudio()});

// A tap sets a level. Decide between level adjustment and bank travel before writing.
function attachStripGesture(surface,slider,scroller){
  let drag=null;
  const channelFader=slider.classList.contains('fader');
  function geometry(){
    const r=slider.getBoundingClientRect();
    const cap=channelFader?Math.min(r.height,parseFloat(getComputedStyle(slider).getPropertyValue('--cap-resolved'))||(
      document.body.classList.contains('processing')?clamp(innerHeight*.028,12,25):clamp(innerHeight*.07,26,55))):16;
    const min=Number(slider.min),max=Number(slider.max),step=Number(slider.step)||1;
    return {r,cap,min,max,step};
  }
  function applyAt(y){
    const {r,cap,min,max,step}=geometry();
    const frac=clamp((r.bottom-y-cap/2)/Math.max(1,r.height-cap),0,1);
    slider.value=min+Math.round(frac*(max-min)/step)*step;
    slider.dispatchEvent(new Event('input',{bubbles:true}));
  }
  surface.addEventListener('pointerdown',e=>{
    if(e.button!==0||drag)return;
    const {r,cap,min,max}=geometry();
    const center=r.bottom-cap/2-(r.height-cap)*(Number(slider.value)-min)/(max-min);
    const hit=!channelFader || (e.clientX>=r.left && e.clientX<=r.right && Math.abs(e.clientY-center)<=cap/2);
    e.preventDefault();
    drag={id:e.pointerId,x:e.clientX,y:e.clientY,left:scroller.scrollLeft,axis:'',hit,offset:channelFader?e.clientY-center:0,lastX:e.clientX,lastTime:performance.now(),velocity:0};
    surface.setPointerCapture(e.pointerId);
  });
  surface.addEventListener('pointermove',e=>{
    if(!drag||e.pointerId!==drag.id)return;
    const dx=e.clientX-drag.x,dy=e.clientY-drag.y;
    if(!drag.axis&&Math.max(Math.abs(dx),Math.abs(dy))>=6)drag.axis=Math.abs(dx)>Math.abs(dy)?'scroll':drag.hit?'level':'ignore';
    if(drag.axis==='scroll'){
      scroller.scrollLeft=drag.left-dx;
      const now=performance.now(),dt=now-drag.lastTime;
      if(dt>0){const instant=-(e.clientX-drag.lastX)/dt;drag.velocity=drag.velocity*.35+instant*.65}
      drag.lastX=e.clientX;drag.lastTime=now;
    }
    if(drag.axis==='level'&&!slider.disabled)applyAt(e.clientY-drag.offset);
  });
  surface.addEventListener('pointerup',e=>{
    if(!drag||e.pointerId!==drag.id)return;
    if((drag.axis==='level'||(!channelFader&&drag.axis===''))&&!slider.disabled)applyAt(e.clientY-drag.offset);
    if(drag.axis==='scroll')startScrollFling(scroller,drag.velocity);
    drag=null;
  });
  surface.addEventListener('lostpointercapture',()=>{drag=null});
  surface.addEventListener('pointercancel',()=>{drag=null});
}
const spectrumHistory=[];
function recordSpectrum(){
  const max=bins.length?Math.max(...bins):null;
  spectrumHistory.push({time:Date.now(),target:channel,source:$('rtaSource').value,frames:lastTrace.frames,
    inputDb:lastTrace.targetLevelDb,bands:bins.length,maxDb:max,
    peakHz:max!=null && selectedAxis.length===bins.length?selectedAxis[bins.indexOf(max)]:null,
    feedIndex:lastTrace.index,sharedIndex:lastTrace.boundIndex,note:rtaNote});
  while(spectrumHistory.length && Date.now()-spectrumHistory[0].time>5000)spectrumHistory.shift();
}
function bandFloorEdges(values,axis){
  if(!axis||axis.length!==values.length)return {};
  const first=values.findIndex(v=>v>-109.9),last=values.findLastIndex(v=>v>-109.9);
  if(first<0)return {};
  return {first:first>=3?axis[first]:null,last:values.length-last>=4?axis[last+1]:null};
}
function frequencyAxis(n){
  if(cat?.axis?.length===n)return cat.axis;
  if(n===28)return geqFrequencies;
  if(n===31)return [20,25,...geqFrequencies,20000];
  if(n===61)return Array.from({length:61},(_,i)=>20*1000**(i/60));
  return [];
}
function frequencyMeters(){
  const axis=selectedAxis.length===bins.length?selectedAxis:null;
  for(let i=0;i<geqRows.length;i++){
    const f=geqFrequencies[i],lo=f/2**(1/6),hi=f*2**(1/6);
    let peak=-Infinity;
    for(let j=0;j<bins.length;j++){
      const hz=axis?.[j];
      if(hz>=lo&&hz<hi)peak=Math.max(peak,bins[j]);
    }
    const row=geqRows[i];
    row.signal.style.setProperty('--amount',(Number.isFinite(peak)?clamp((peak+110)/110,0,1)*100:0)+'%');
    text(row.peakLabel,Number.isFinite(peak)?Math.round(peak)+' dB':'—');
    const now=performance.now();
    if(!Number.isFinite(peak)){row.held=-Infinity;row.until=0}
    else if(!Number.isFinite(row.held)||peak>=row.held||now>=row.until){row.held=peak;row.until=now+800}
    const atCeiling = peak >= 0;
    if(atCeiling){
      row.slider.classList.add('geqClip');
      clearTimeout(row.clipTimer);
      row.clipTimer=setTimeout(()=>row.slider.classList.remove('geqClip'),3000);
    }
    row.signal.classList.toggle('atCeiling', atCeiling);
    row.signal.classList.toggle('heldCeiling', !atCeiling && row.held >= 0);
    row.peakLabel.classList.toggle('atCeiling', atCeiling);
    row.signal.style.setProperty('--hold',Number.isFinite(row.held)?(100*clamp((row.held+110)/110,0,1))+'%':'-8px');
    row.signal.title=Number.isFinite(peak)?f+' Hz · '+peak.toFixed(1)+' dB'+(atCeiling?' · meter ceiling':''):'Waiting for spectrum';
  }
}
let focusRequest=Promise.resolve(),focusRevision=0,focused=null;
function followFocus(explicit=false){
  const id=channel,rev=++focusRevision;
  $('sharedLive').hidden=true;focusError='';lastTrace={};focused=null;bins=[];rtaNote=$('rtaSource').value==='usb'?'Choose the USB input patched from '+nameOf(channel):'Selecting SQ RTA source…';frequencyMeters();
  if(id==null || (!explicit && mode!=='peq'))return;
  text($('stationFocus'),'Selecting '+nameOf(id)+'…');
  focusRequest=focusRequest.catch(()=>{}).then(async()=>{
    if(rev!==focusRevision)return;
    try{
      const reply=await api('focus',{channel:id});
      if(rev!==focusRevision)return;
      if(!reply.verified)throw Error(reply.detail||'Selection unconfirmed');
      if(reply.rtaSource!==id+2)throw Error('SQ analyser source unconfirmed');
      focused=id;
      text($('stationFocus'),'RTA source confirmed · '+nameOf(id));
    }
    catch(e){if(rev===focusRevision){rtaNote='Source selection failed · '+e.message;draw();
      // Per-channel subscription continues independently of UI selection.
      focusError=e.message;text($('stationFocus'),'Selection unconfirmed · '+nameOf(id)+' · '+e.message)}}
  });
}
let cutoffDrag=null;
function cutoffPoints(){
  if(!eq)return [];
  const p=plot(),y=p.y+p.h/2;
  return ['HPF','LPF'].map((kind,n)=>{
    const i=n?3:0,b=eq.bands[i],pre=!n&&eq.hpf&&finite(eq.hpf.freq);
    const active=pre?on(eq.hpf.on):isCut(b,i);
    const f=active?Number(pre?eq.hpf.freq:b.freq):(n?20000:20);
    const allowed=pre||cat.types?.[i]?.[kind]!=null;
    const value=cutoffDrag?.kind===kind?cutoffDrag.freq:f;
    return {kind,i,pre,active,allowed,freq:value,x:p.x+p.w*lx(value),y};
  });
}
async function commitCut(d){
  if(!d.moved||d.channel!==channel)return;
  const base='ch.'+d.channel;
  try{
    if(d.pre){
      const filter=base+'.preamp.filter.0.';
      if(d.bypass){
        if(d.active)await api('write',{path:filter+'on',value:false});
      }else{
        await api('write',{path:filter+'freq',value:d.freq});
        if(!d.active)await api('write',{path:filter+'on',value:true});
      }
    }else{
      if(!d.active)await api('shape',{channel:d.channel,band:d.i,kind:d.kind});
      await api('write',{path:base+'.peq.bands.'+d.i+'.freq',value:d.freq});
    }
  }catch(e){status(e.message,true)}
  finally{if(d.channel===channel)await loadEq()}
}

init();
meters();

$('introRoute').onclick = async () => {
  try {
    const res = await fetch('/api/band-leader/native', {cache:'no-store'});
    const info = await res.json();
    if (!res.ok) throw Error(info.error || 'Open Mixer on the show PC to inspect native audio.');
    if (!Object.hasOwn(info,'intro_usb')) throw Error('Restart the native audio service on the show PC.');
    alert(info.intro_usb ? 'Native intro playing on ' + info.intro_device + ' · USB ' + info.intro_usb +
      '. Check the SQ input patched to USB ' + info.intro_usb + ' and the send for the mix you are listening to.' :
      'The native engine has no active intro. Start a shared intro with SQ USB assigned selected on the show PC.');
  } catch (e) { status(e.message,true); }
};
