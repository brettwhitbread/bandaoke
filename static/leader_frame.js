(()=>{
 let host=window,id=null,callback=null;
 const frame=()=>{id=null;const cb=callback;callback=null;if(cb)cb(performance.now())};
 window.scheduleBandFrame=cb=>{
  callback=cb;if(host.closed)host=window;
  if(id===null)id=host.requestAnimationFrame(frame);
 };
 window.useBandFrameHost=win=>{
  if(!win||win.closed||host===win)return;
  if(id!==null){try{host.cancelAnimationFrame(id)}catch{}id=null}
  host=win;if(callback)window.scheduleBandFrame(callback);
 };
})();
