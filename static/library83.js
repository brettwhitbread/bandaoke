(() => {
 const search=document.getElementById('library-search');
 const body=document.getElementById('library-rows');
 const status=document.getElementById('library-status');
 let songs=[];
 function render(){
  const query=search.value.trim().toLowerCase(), rows=document.createDocumentFragment();
  let count=0;
  for(const song of songs){
   const fields=[song.title,song.genre,song.decade,song.vocal,song.difficulty];
   if(!fields.some(field=>String(field??'').toLowerCase().includes(query)))continue;
   const row=document.createElement('tr');
   for(const value of [...fields,song.active?'Active':'Inactive']){
    const cell=document.createElement('td');
    cell.textContent=value||'—';
    row.append(cell);
   }
   rows.append(row);
   count++;
  }
  body.replaceChildren(rows);
  status.textContent=count+' song'+(count===1?'':'s');
 }
 async function refresh(){
  try{
   const response=await fetch('/api/library',{cache:'no-store'});
   if(!response.ok)throw Error();
   songs=await response.json();
   render();
  }catch{status.textContent='Song library unavailable. Check the connection and MC sign-in.'}
 }
 search.addEventListener('input',render);
 window.addEventListener('focus',refresh);
 void refresh();
})();
