(() => {
 const buttons = {
  files:'add',videoFile:'videoAdd',lyricsFile:'lyricsUpload',
  rhythmPdfFile:'rhythmPdfUpload',gpImportFile:'gpImportBtn'
 };
 function setup(input) {
  if (input.dataset.dropReady) return;
  input.dataset.dropReady = 'true';
  const zone = document.createElement('div');
  zone.className = 'file-drop-v25';
  zone.textContent = 'Drop file'+(input.multiple?'s':'')+' here';
  zone.setAttribute('aria-label','Drop files for '+(input.getAttribute('aria-label')||input.id));
  const button = document.getElementById(buttons[input.id]);
  (button || input).after(zone);
  function filter(file) {
   const rules = input.accept.split(',').map(item=>item.trim().toLowerCase()).filter(Boolean);
   return !rules.length || rules.some(rule=>rule.startsWith('.')?file.name.toLowerCase().endsWith(rule):
    rule.endsWith('/*')?file.type.startsWith(rule.slice(0,-1)):file.type===rule);
  }
  for (const type of ['dragover','dragleave','drop']) zone.addEventListener(type,event=>{
   event.preventDefault();
   zone.classList.toggle('over',type==='dragover');
   if(type!=='drop'||input.disabled)return;
   const files=Array.from(event.dataTransfer.files).filter(filter);
   if(!files.length){
    zone.textContent='File type does not match';
    setTimeout(()=>zone.textContent='Drop file'+(input.multiple?'s':'')+' here',2000);
    return;
   }
   const transfer=new DataTransfer();
   (input.multiple?files:files.slice(0,1)).forEach(file=>transfer.items.add(file));
   input.files=transfer.files;
   input.dispatchEvent(new Event('change',{bubbles:true}));
  });
 }
 function install(){document.querySelectorAll('input[type=file]').forEach(setup)}
 if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',install,{once:true});
 else install();
})();
