(() => {
 const status=document.getElementById('introMediaStatus');
 const request=indexedDB.open('bandaoke-show-intro',1);
 request.onupgradeneeded=()=>request.result.createObjectStore('media');
 const ready=new Promise((resolve,reject)=>{
  request.onsuccess=()=>resolve(request.result);
  request.onerror=()=>reject(request.error);
 });
 ready.catch(()=>{status.textContent='Cannot access stored intro media.'});
 for(const input of document.querySelectorAll('#introMedia input')){
  input.onchange=async()=>{
   const file=input.files[0];if(!file)return;
   const song=input.id==='introVideoUpload'?window.introMediaCurrentSong():null;
   if(input.id==='introVideoUpload'&&!song){status.textContent='Load or save the song first.';input.value='';return}
   const key=song?'intro-video-'+song.id:'loop';
   input.disabled=true;
   try{
    const db=await ready;
    await new Promise((resolve,reject)=>{
     const tx=db.transaction('media','readwrite');
     tx.oncomplete=resolve;tx.onabort=()=>reject(tx.error||Error('Save interrupted'));
     tx.objectStore('media').put(file,key);
    });
    status.textContent='Saved '+file.name+(song?' for '+song.title:' as the show intro loop');
    localStorage.setItem('intro-media-update',JSON.stringify({key,time:Date.now()}));
   }catch(e){status.textContent='Intro media: '+e.message}
   finally{input.disabled=false;input.value=''}
  };
 }
})();
