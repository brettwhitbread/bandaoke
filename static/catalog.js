async function openCatalog(targetId){
 const overlay=document.getElementById('catalogOverlay');overlay.classList.remove('hidden');overlay.dataset.target=targetId;
 await loadCatalog();document.getElementById('catalogSearch').focus();
}
function closeCatalog(){document.getElementById('catalogOverlay').classList.add('hidden')}
async function loadCatalog(){
 const params=new URLSearchParams();params.set('q',document.getElementById('catalogSearch').value);
 for(const key of ['genre','decade','vocal','difficulty']){const v=document.getElementById('filter-'+key).value;if(v)params.set(key,v)}
 const res=await fetch('/api/songs?'+params);const songs=await res.json();const root=document.getElementById('catalogRows');root.replaceChildren();
 songs.forEach(s=>{const row=document.createElement('div');row.className='catalog-row';const title=document.createElement('div');title.className='catalog-title';title.textContent=s.title;const tags=document.createElement('small');tags.textContent=[s.genre,s.decade,s.vocal,s.difficulty].filter(Boolean).join(' · ')||'Not tagged yet';title.append(tags);const select=document.createElement('button');select.textContent='Select';select.className='gold';select.onclick=()=>{document.getElementById(document.getElementById('catalogOverlay').dataset.target).value=s.title;closeCatalog()};row.append(title,select);root.append(row)});
 document.getElementById('catalogCount').textContent=songs.length===500?'Showing first 500 songs':songs.length+' songs';
}
function initCatalog(){
 document.getElementById('catalogOverlay').innerHTML=`<div class="catalog-dialog" role="dialog" aria-modal="true" aria-label="Song catalogue"><div class="row between"><h2>Browse song catalogue</h2><button onclick="closeCatalog()">✕ Close</button></div><input id="catalogSearch" placeholder="Search title or artist"><div class="filter-grid"><select id="filter-genre"><option value="">All genres</option>${['Rock','Pop','Country','Blues','Soul','R&B','Dance','Alternative','Other'].map(x=>`<option>${x}</option>`).join('')}</select><select id="filter-decade"><option value="">All decades</option>${['1950s','1960s','1970s','1980s','1990s','2000s','2010s','2020s'].map(x=>`<option>${x}</option>`).join('')}</select><select id="filter-vocal"><option value="">All vocals</option>${['Male','Female','Duet','Instrumental','Mixed'].map(x=>`<option>${x}</option>`).join('')}</select><select id="filter-difficulty"><option value="">All difficulties</option>${['Easy','Medium','Difficult'].map(x=>`<option>${x}</option>`).join('')}</select></div><p class="note" id="catalogCount"></p><div id="catalogRows" class="catalog-results"></div><p class="note">Unclassified songs appear when no tag filter is selected. Tags are not automatically guessed.</p></div>`;
 document.getElementById('catalogSearch').addEventListener('input',loadCatalog);
 for(const key of ['genre','decade','vocal','difficulty'])document.getElementById('filter-'+key).addEventListener('change',loadCatalog);
 document.getElementById('catalogOverlay').addEventListener('click',e=>{if(e.target.id==='catalogOverlay')closeCatalog()});
}
