(()=>{
'use strict';
const picture=document.getElementById('infoPicture'),caption=document.getElementById('infoCaption'),indicators=document.getElementById('infoIndicators');
if(!picture)return;
let photos=[],index=0,timer=0,request=0;
function render(){
 picture.classList.remove('has-photo');
 indicators.replaceChildren();
 if(!photos.length){document.querySelector('.carousel-empty')?.remove();picture.style.backgroundImage='';caption.textContent='';const empty=document.createElement('div');empty.className='carousel-empty';empty.innerHTML='<strong>BANDAOKE LIVE</strong><span>YOU SING. WE PLAY. LIVE!</span>';document.getElementById('infoCarousel').append(empty);return}
 document.querySelector('.carousel-empty')?.remove();
 index=(index+photos.length)%photos.length;
 picture.style.backgroundImage='url("'+photos[index].url.replaceAll('"','%22')+'")';picture.classList.add('has-photo');caption.textContent=photos[index].caption;
 photos.forEach((_,i)=>{const dot=document.createElement('i');dot.className=i===index?'active':'';indicators.append(dot)});
}
async function load(){const token=++request;try{const response=await fetch('/api/info/photos',{cache:'no-store'});if(!response.ok)throw Error('Pictures unavailable');const data=await response.json();if(token!==request)return;photos=(data.photos||[]).map(item=>({url:'/api/info/photos/file?name='+encodeURIComponent(item.name),caption:item.name.split('/').pop().replace(/\.[^.]+$/,'').replace(/[_-]+/g,' ')}));if(index>=photos.length)index=0;render()}catch{photos=[];render()}}
function next(delta){if(!photos.length)return;index=(index+delta+photos.length)%photos.length;render()}
document.getElementById('infoPrevious').onclick=()=>next(-1);document.getElementById('infoNext').onclick=()=>next(1);
window.addEventListener('keydown',event=>{if(event.key==='ArrowLeft')next(-1);if(event.key==='ArrowRight')next(1)});
load();timer=setInterval(()=>{if(photos.length)next(1);else load()},7000);
document.addEventListener('visibilitychange',()=>{if(!document.hidden)load()});
})();
