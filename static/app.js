let csrf='',busy=false,editing=false;
const $=s=>document.querySelector(s),esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
async function api(url,data){const r=await fetch(url,{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':csrf},body:JSON.stringify(data||{})});const d=await r.json();if(!r.ok)throw Error(d.error||'Request failed');return d;}
async function refresh(force=false){if((busy||editing)&&!force)return;try{const r=await fetch('/api/jobs');if(!r.ok)throw Error('Sign in again or refresh this page.');const d=await r.json();csrf=d.csrf;$('#version').textContent=d.version==='dev'?'dev':'v'+d.version;$('#jobs').innerHTML=d.jobs.length?d.jobs.map(j=>render(j)).join(''):'<p>No batches.</p>';}catch(e){$('#message').textContent=e.message;}}
function render(j){const ready=(j.status==='ready'||j.status==='failed')&&j.tracks.length&&(j.source!=='soulseek'||j.source_prepared);return `<article class="batch" data-id="${j.id}"><div class="batchhead"><div><strong>${j.tracks.length?j.tracks.length+' tracks':'Upload'}</strong><div class="date">${esc(new Date(j.created*1000).toLocaleString())}</div></div><span class="badge ${j.status==='failed'?'failed':''}">${esc(j.status)}</span></div>${j.source_name?`<p>Soulseek: ${esc(j.source_name)}</p>`:''}${j.source_warning?`<p class="error">${esc(j.source_warning)}</p>`:''}${j.error?`<p class="error">${esc(j.error)}</p>`:''}${ready?`<div class="tablewrap"><table><thead><tr><th>ARTIST</th><th>ALBUM</th><th>TITLE</th></tr></thead><tbody>${j.tracks.map(t=>`<tr>${['artist','album','title'].map(k=>`<td><input type="text" data-field="${k}" value="${esc(t[k])}" maxlength="300" ${t.result?'disabled':''} aria-label="${k}"></td>`).join('')}</tr>`).join('')}</tbody></table></div><div class="actions"><button data-action="import">Import into library</button><button class="secondary" data-action="discard">Discard upload</button></div>`:j.status==='complete'?`<p>Import complete.</p><div class="results">${j.tracks.map(t=>`<div>${esc(t.result)}</div>`).join('')}</div>`:['failed','uploading'].includes(j.status)?'<button class="secondary" data-action="discard">Discard upload</button>':'<p>Processing…</p>'}</article>`;}
$('#files').onchange=()=>{$('#selection').textContent=$('#files').files.length+' file(s) selected';};
const dropzone=$('.upload');
const fileDrag=e=>Array.from(e.dataTransfer?.types||[]).includes('Files');
dropzone.addEventListener('dragover',e=>{if(!fileDrag(e))return;e.preventDefault();e.dataTransfer.dropEffect=busy?'none':'copy';if(!busy)dropzone.classList.add('dragging');});
dropzone.addEventListener('dragleave',e=>{if(!dropzone.contains(e.relatedTarget))dropzone.classList.remove('dragging');});
dropzone.addEventListener('drop',e=>{
 if(!fileDrag(e))return;e.preventDefault();e.stopPropagation();dropzone.classList.remove('dragging');
 if(busy){$('#message').textContent='Wait for the current upload to finish.';return;}
 const items=Array.from(e.dataTransfer.items||[]);
 if(items.some(item=>item.webkitGetAsEntry?.()?.isDirectory)){$('#message').textContent='Upload folders as ZIP archives.';return;}
 const files=e.dataTransfer.files;
 if(!files.length)return;
 if(Array.from(files).some(f=>!(/\.(mp3|flac|m4a|wav|ogg|opus|zip)$/i).test(f.name))){$('#message').textContent='Choose audio files or ZIP archives.';return;}
 $('#files').files=files;$('#files').dispatchEvent(new Event('change'));
 $('#message').textContent='Files selected. Press Upload to continue.';
});
document.addEventListener('dragover',e=>{if(fileDrag(e))e.preventDefault();});
document.addEventListener('drop',e=>{if(fileDrag(e)){e.preventDefault();dropzone.classList.remove('dragging');$('#message').textContent='Drop files in the Upload area.';}});
$('#upload').onsubmit=async e=>{
 e.preventDefault();if(busy)return;busy=true;$('#send').disabled=true;$('#progress').hidden=false;$('#progress').value=0;
 try {
  const files=[...$('#files').files], total=files.reduce((n,f)=>n+f.size,0);
  const job=await api('/api/uploads',{files:files.map(f=>({name:f.name,size:f.size}))});let sent=0;
  for(let i=0;i<files.length;i++)for(let offset=0;offset<files[i].size;offset+=32*1024*1024){
   const chunk=files[i].slice(offset,offset+32*1024*1024);
   $('#message').textContent='Uploading '+files[i].name+'…';
   const r=await fetch(`/api/uploads/${job.id}/${i}?offset=${offset}`,{method:'POST',headers:{'X-CSRF-Token':csrf,'Content-Type':'application/octet-stream'},body:chunk});
   if(!r.ok){const d=await r.json();throw Error(d.error||'Upload failed');}
   sent+=chunk.size;$('#progress').value=sent/total*100;
  }
  await api(`/api/uploads/${job.id}/finish`);$('#message').textContent='Upload complete. Reading tags…';$('#upload').reset();$('#selection').textContent='No files selected';
 }catch(err){$('#message').textContent=err.message+' Check the batch list before retrying.';}
 finally{busy=false;$('#send').disabled=false;$('#progress').hidden=true;refresh();}
};
$('#jobs').addEventListener('focusin',e=>{if(e.target.matches('input'))editing=true;});
$('#jobs').addEventListener('click',async e=>{const action=e.target.dataset.action;if(!action)return;const batch=e.target.closest('.batch');if(action==='discard'&&!confirm('Discard this upload? Existing library files will stay.'))return;e.target.disabled=true;try{const tracks=[...batch.querySelectorAll('tbody tr')].map(row=>Object.fromEntries([...row.querySelectorAll('input')].map(i=>[i.dataset.field,i.value])));await api(`/api/jobs/${batch.dataset.id}/${action}`,{tracks});editing=false;await refresh(true);}catch(err){$('#message').textContent=err.message;e.target.disabled=false;}});
let downloadPath='',addingDownload=false,downloadRequest=0;
async function refreshDownloads(){
 const sequence=++downloadRequest;
 try{
  const r=await fetch('/api/soulseek?path='+encodeURIComponent(downloadPath)),d=await r.json();
  if(sequence!==downloadRequest)return;
  if(!r.ok)throw Error(d.error||'Could not read Soulseek downloads.');
  $('#soulseek').hidden=!d.enabled;if(!d.enabled)return;
  $('#download-navigation').innerHTML=downloadPath?`<button class="secondary" data-download-up>Up</button><span class="download-path">${esc(downloadPath)}</span><button data-download-add="${esc(downloadPath)}">Add this folder</button>`:'<span>Completed downloads</span>';
  $('#downloads').innerHTML=d.entries.length?d.entries.map(item=>`<div class="download-row">${item.folder?`<button class="folder secondary" data-download-open="${esc(item.path)}">${esc(item.name)}/</button>`:`<span>${esc(item.name)}</span>`}<span class="date">${item.folder?'Folder':(item.size/1024**2).toFixed(1)+' MB'}</span><button data-download-add="${esc(item.path)}">Add to Organizer</button></div>`).join(''):'<p>No completed audio downloads in this folder.</p>';
 }catch(e){$('#soulseek').hidden=false;$('#download-message').textContent=e.message;}
}
$('#refresh-downloads').onclick=()=>{$('#download-message').textContent='';refreshDownloads();};
$('#soulseek').addEventListener('click',async e=>{
 const button=e.target.closest('button');if(!button)return;
 if(button.hasAttribute('data-download-up')){downloadPath=downloadPath.split('/').slice(0,-1).join('/');return refreshDownloads();}
 if(button.hasAttribute('data-download-open')){downloadPath=button.dataset.downloadOpen;return refreshDownloads();}
 if(!button.hasAttribute('data-download-add')||addingDownload)return;
 addingDownload=true;button.disabled=true;
 try{await api('/api/soulseek',{path:button.dataset.downloadAdd});$('#download-message').textContent='Added to a batch below. Reading tags…';await refresh();}
 catch(err){$('#download-message').textContent=err.message;}
 finally{addingDownload=false;button.disabled=false;}
});
refresh();refreshDownloads();setInterval(()=>refresh(),5000);setInterval(()=>refreshDownloads(),15000);
