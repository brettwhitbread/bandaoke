(async function refreshCode(){
 try{
  const response=await fetch('/api/lineup',{cache:'no-store'});
  if(response.ok)document.getElementById('showCode').textContent=(await response.json()).show_code||'----';
 }catch{}
 setTimeout(refreshCode,2000);
})();
