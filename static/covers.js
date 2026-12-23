function imageSize(bytes){return bytes>=1024*1024?(bytes/1024/1024).toFixed(2)+' MB':(bytes/1024).toFixed(1)+' KB';}
function coverCell(j,t,index){
 const image=t.cover?`<a href="/api/jobs/${j.id}/cover/${t.cover}" target="_blank" rel="noopener"><img class="cover-preview" src="/api/jobs/${j.id}/cover/${t.cover}?thumbnail=1" alt="Cover for ${esc(t.title)}" loading="lazy"></a><span class="date">${esc(t.cover_source||'Selected cover')}${t.cover_width?' · '+t.cover_width+' × '+t.cover_height+(t.cover_bytes?' · '+imageSize(t.cover_bytes):''):''}</span>`:'<span class="date">No cover selected</span>';
 const original=t.file_cover_width?`<span class="date">In original file: ${t.file_cover_width} × ${t.file_cover_height} · ${imageSize(t.file_cover_bytes)}</span>`:'<span class="date">In original file: no embedded cover</span>';
 return image+original+(t.result?'':`<label class="picker cover-picker">Change<input type="file" accept="image/jpeg,image/png,image/webp" data-cover-index="${index}" aria-label="Change cover for ${esc(t.title)}"></label>${t.cover?`<button class="secondary" data-cover-remove="${index}" type="button">Remove</button>`:''}`);
}
function renderWithCovers(j){
 const ready=(j.status==='ready'||j.status==='failed')&&j.tracks.length&&(j.source!=='soulseek'||j.source_prepared);
 return `<article class="batch" data-id="${j.id}"><div class="batchhead"><div><strong>${j.tracks.length?j.tracks.length+' tracks':'Upload'}</strong><div class="date">${esc(new Date(j.created*1000).toLocaleString())}</div></div><span class="badge ${j.status==='failed'?'failed':''}">${esc(j.status)}</span></div>${j.source_name?`<p>Soulseek: ${esc(j.source_name)}</p>`:''}${j.source_warning?`<p class="error">${esc(j.source_warning)}</p>`:''}${j.error?`<p class="error">${esc(j.error)}</p>`:''}${ready?`
 <div class="cover-tools"><label class="picker">Set cover for batch<input type="file" accept="image/jpeg,image/png,image/webp" data-cover-index="all" aria-label="Set cover for batch"></label><label><input type="checkbox" data-cover-resize checked> Resize uploaded art</label><label>Max side <input type="number" data-cover-size min="64" max="6000" value="1000" aria-label="Cover maximum side in pixels"> px</label><span class="date">Keeps aspect ratio; never enlarges. Uncheck to keep original dimensions.</span></div>
 <div class="tablewrap"><table><thead><tr><th>COVER</th><th>ARTIST</th><th>ALBUM</th><th>TITLE</th></tr></thead><tbody>${j.tracks.map((t,i)=>`<tr><td class="cover-cell" data-cover-cell="${i}">${coverCell(j,t,i)}</td>${['artist','album','title'].map(k=>`<td><input type="text" data-field="${k}" value="${esc(t[k])}" maxlength="300" ${t.result?'disabled':''} aria-label="${k}"></td>`).join('')}</tr>`).join('')}</tbody></table></div><div class="actions"><button data-action="import">Import into library</button><button class="secondary" data-action="discard">Discard upload</button></div>`:j.status==='complete'?`<p>Import complete.</p><div class="results">${j.tracks.map(t=>`<div>${esc(t.result)}</div>`).join('')}</div>`:['failed','uploading'].includes(j.status)?'<button class="secondary" data-action="discard">Discard upload</button>':'<p>Processing…</p>'}</article>`;
}
async function updateCover(batch,index,file){
 if(batch.dataset.coverBusy)return;
 const resize=batch.querySelector('[data-cover-resize]').checked,size=batch.querySelector('[data-cover-size]');
 if(file&&resize&&!size.reportValidity())return;
 if(file&&file.size>20*1024*1024){$('#message').textContent='Choose an image up to 20 MB.';return;}
 batch.dataset.coverBusy='1';editing=true;
 const controls=[...batch.querySelectorAll('button,input[type=file]')];controls.forEach(b=>b.disabled=true);
 try{
  const side=resize?size.value:'original';
  const url=`/api/jobs/${batch.dataset.id}/cover${index==='all'?'':'/'+index}?max_side=${encodeURIComponent(side)}`;
  const response=await fetch(url,{method:file?'POST':'DELETE',headers:{'X-CSRF-Token':csrf,'Content-Type':'application/octet-stream'},body:file||undefined});
  const data=await response.json();if(!response.ok)throw Error(data.error||'Cover update failed.');
  batch.querySelectorAll('[data-cover-cell]').forEach((cell,i)=>cell.innerHTML=coverCell(data.job,data.job.tracks[i],i));
  $('#message').textContent=file?'Cover updated. It will be embedded when you import.':'Cover will be removed when you import.';
 }catch(error){$('#message').textContent=error.message;}
 finally{delete batch.dataset.coverBusy;controls.forEach(b=>b.disabled=false);batch.querySelectorAll('input[type=file]').forEach(input=>input.value='');}
}
function setupCoverControls(){
 $('#jobs').addEventListener('change',e=>{if(e.target.hasAttribute('data-cover-index')&&e.target.files[0])updateCover(e.target.closest('.batch'),e.target.dataset.coverIndex,e.target.files[0]);});
 $('#jobs').addEventListener('click',e=>{if(e.target.hasAttribute('data-cover-remove'))updateCover(e.target.closest('.batch'),e.target.dataset.coverRemove,null);});
}
