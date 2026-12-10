/* Bandaoke development transport bridge. No playback scheduling or key changes. */
(()=>{
  'use strict';
  let busy=false;
  const report=async()=>{
    if(busy || typeof getPos!=='function' || typeof playing==='undefined')return;
    if(!playing)return; // idle player must not overwrite an active show state
    busy=true;
    try{
      const controller=new AbortController();
      const timeout=setTimeout(()=>controller.abort(),750);
      try{await fetch('/api/performance/action',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},body:JSON.stringify({action:'transport_telemetry',position_ms:Math.round(getPos()*1000),playing:true}),signal:controller.signal});}
      finally{clearTimeout(timeout);}
    }catch(_){/* Audio never waits for the server. */}
    finally{busy=false;}
  };
  setInterval(report,250);
})();
