(()=>{
 const routes=[["musician-new","Musician"],["mc", "MC Control"], ["library", "Song Library"], ["settings", "Settings"], ["band-leader-new", "Band Leader"], ["song-import", "Song Manager"], ["guest", "Guest"], ["kiosk", "Kiosk"], ["output", "Queue Display"], ["stage-output", "Camera"], ["song-output", "Song Output"]];
 const aliases={'mc control':'mc','mc':'mc','song library':'library','settings':'settings','band leader':'band-leader-new','band leader (development)':'band-leader-new','band leader new':'band-leader-new','song storage':'song-storage','song import':'song-import','queue':'output','stage output webrtc':'stage-output','stage output':'stage-output','stage display':'stage-output','camera':'stage-output','musician new':'musician-new','musician flow':'musician-new'};
 const norm=s=>s.toLowerCase().replace(/[^a-z0-9]+/g,' ').trim();
 function bind(a,k){
  a.removeAttribute('target');a.href='/workspace#'+encodeURIComponent(k);a.dataset.operatorRoute=k;
 }
 const tabList=document.querySelector('nav.operator-tabs,header nav,nav');
 const nav=tabList||document.createElement('nav');
 if(!tabList)document.body.prepend(nav);
 const seen=new Set();
 for(const a of nav.querySelectorAll('a')){
  const u=new URL(a.href,location.href),label=norm(a.textContent);
  if(u.origin!==location.origin)continue;
  const key=routes.find(([k,title])=>norm(title)===label||k===aliases[label]||u.hash==='#'+k||u.pathname==='/'+k)?.[0];
  if(key){bind(a,key);seen.add(key)}
 }
 for(const [k,title] of routes){
  if(seen.has(k))continue;
  const a=document.createElement('a');a.textContent=title;a.className='tab-link';bind(a,k);nav.append(a);
 }
 document.addEventListener('click',e=>{
  const a=e.target.closest?.('a[data-operator-route]');if(!a||e.ctrlKey||e.metaKey||e.shiftKey||e.altKey)return;
  if(parent!==window){e.preventDefault();e.stopImmediatePropagation();parent.postMessage({type:'bandaoke-tab',tab:a.dataset.operatorRoute},location.origin)}
 },true);
 if(parent!==window&&!nav.querySelector('button,input,select'))nav.hidden=true;
})();
// Bandaoke MC update V20

// Bandaoke workspace update V23
