(()=>{
 const strip=document.getElementById('songSectionStrip'),rail=strip.firstElementChild,head=strip.lastElementChild;
 let prep,duration;
 function timedSections(){
  const valid=x=>Number.isFinite(x.time)&&x.name&&x.time>=0&&x.time<state.duration;
  let list=state.sections.filter(valid);
  if(!list.length){
   list=[];let previous='';
   for(const pin of [...(state.prep?.rhythmGuitar?.pins||[])].sort((a,b)=>timeOf(a)-timeOf(b))){
    const name=pin.section||pin.pdf_section,time=timeOf(pin);
    if(name&&name!==previous&&Number.isFinite(time)){list.push({time,name});previous=name}
   }
   if(!list.length)for(const section of state.prep?.lyrics?.sections||[]){
    const time=Math.min(...(section.words||[]).map(timeOf).filter(Number.isFinite))+(num(state.prep.lyrics.offset)||0);
    list.push({time,name:[section.type,section.number].filter(Boolean).join(' ')});
   }
  }
  list=list.filter(valid).sort((a,b)=>a.time-b.time);
  // Lyrics and guitar pins mark sections when their first event occurs. If
  // that first event is after the song starts, label the opening gap as Intro.
  if(list.length&&list[0].time>.25&&!/^(intro|opening)\b/i.test(list[0].name)){
   list.unshift({time:0,name:'Intro'});
  }
  return list;
 }
 function paint(){
  if(prep!==state.prep||duration!==state.duration){
   prep=state.prep;duration=state.duration;
   const list=timedSections();rail.replaceChildren();strip.hidden=!list.length;
   list.forEach((section,i)=>{
    const seg=document.createElement('span'),end=list[i+1]?.time??duration;
    seg.textContent=section.name;seg.title=section.name+' · '+fmt(section.time);seg.style.left=100*section.time/duration+'%';seg.style.width=100*(end-section.time)/duration+'%';
    const hue=/intro|outro/i.test(section.name)?211:/verse|couplet/i.test(section.name)?224:/chorus|refrain/i.test(section.name)?316:269;
    seg.style.background='hsl('+hue+' 48% '+(29+i%2*6)+'%)';rail.append(seg);
   });
  }
  head.style.width=Math.max(0,Math.min(100,state.position/Math.max(1,state.duration)*100))+'%';
 }
 const previous=updatePosition;
 updatePosition=function(){previous();paint()};paint();
})();
