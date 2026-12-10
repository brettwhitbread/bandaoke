// Two overlapping read heads shift pitch independently of the transport rate.
class LivePitch extends AudioWorkletProcessor {
 static get parameterDescriptors(){return [{name:'ratio',defaultValue:1,minValue:.4,maxValue:2.5,automationRate:'k-rate'}]}
 constructor(){
  super();
  this.rings=[new Float32Array(8192),new Float32Array(8192)];
  this.window=Math.min(7900,Math.round(sampleRate*.045));
  this.phase=0;
  this.write=0;
 }
 process(inputs,outputs,params){
  const out=outputs[0],input=inputs[0],ratio=params.ratio[0];
  for(let i=0;i<out[0].length;i++){
   const p=this.phase,q=(p+.5)%1,w=(1-Math.cos(2*Math.PI*p))*.5;
   for(let c=0;c<out.length;c++){
    const ring=this.rings[c%2],x=input[c]?.[i]||0;
    ring[this.write]=x;
    if(Math.abs(ratio-1)<.00001){out[c][i]=x;continue}
    const a=this.write-2-p*this.window,b=this.write-2-q*this.window;
    const j=Math.floor(a),k=Math.floor(b);
    const first=ring[j&8191]+(a-j)*(ring[(j+1)&8191]-ring[j&8191]);
    const second=ring[k&8191]+(b-k)*(ring[(k+1)&8191]-ring[k&8191]);
    out[c][i]=w*first+(1-w)*second;
   }
   this.write=(this.write+1)&8191;
   this.phase=(1+p+(1-ratio)/this.window)%1;
  }
  return true;
 }
}
registerProcessor('bandaoke-live-pitch',LivePitch);
