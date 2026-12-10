// Each stem shares its transport source's audio clock, offsets and crossfade.
const headphoneSources = (() => {
 const banks = new WeakMap(), playing = new Set();
 async function load(buffer, query, count, signal) {
  const stems = [];
  for(let i=0;i<count;i++){
   query.set('stem',i);
   const response=await mixResponse('/audio',query,signal);
   stems.push(await audioCtx().decodeAudioData(await response.arrayBuffer()));
  }
  banks.set(buffer,stems);
 }
 function update(){
  const muted=new Set(liveChannels.mixValues());
  const levels=liveChannels.gains();
  for(const gains of playing)gains.forEach((g,i)=>g.gain.setTargetAtTime(muted.has(i)?0:levels[i]??.9,g.context.currentTime,.008));
 }
 function source(ctx,buffer){
  const stems=banks.get(buffer);
  const clock=ctx.createBufferSource();
  clock.buffer=buffer;
  if(!stems)return clock;
  const bus=ctx.createGain(),gains=[],sources=[];
  // A silent reference drives onended even when every stem is off.
  const silent=ctx.createGain();silent.gain.value=0;clock.connect(silent).connect(bus);
  for(const buf of stems){
   const stem=ctx.createBufferSource(),gain=ctx.createGain();stem.buffer=buf;
   stem.connect(gain).connect(bus);gains.push(gain);sources.push(stem);
  }
  return {
   connect:dest=>bus.connect(dest),
   disconnect(){playing.delete(gains);bus.disconnect()},
   start(when,offset){playing.add(gains);update();sources.forEach(s=>s.start(when,offset));clock.start(when,offset)},
   stop(when){sources.forEach(s=>s.stop(when));clock.stop(when)},
   set onended(fn){clock.onended=fn}
  };
 }
 return {load,source,update};
})();

// Bandaoke workspace update V35

// Bandaoke workspace update V36
