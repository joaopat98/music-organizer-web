/* Isolated UI test: no live server credentials or library mounts. */
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const {chromium, firefox, webkit} = require('@playwright/test');
const root = process.env.SOURCE_DIR || path.resolve(__dirname, '..');

(async () => {
 for (const [name, engine] of Object.entries({chromium, firefox, webkit})) {
  const browser = await engine.launch();
  try {
   const page = await browser.newPage({viewport: {width: 1100, height: 900}});
   const album = 'Artist & Album', id = 'a'.repeat(32), errors = [];
   let jobs = [], submitted, coverRequests = [];
   page.on('pageerror', error => errors.push(error.message));
   await page.route('http://organizer.test/**', async route => {
    const request = route.request(), url = new URL(request.url());
    const json = data => route.fulfill({json: data});
    if (url.pathname.includes('/cover/') && request.method() === 'GET') {
     return route.fulfill({contentType:'image/png',body:Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aL1sAAAAASUVORK5CYII=','base64')});
    }
    if (url.pathname.startsWith(`/api/jobs/${id}/cover`) && ['POST','DELETE'].includes(request.method())) {
     assert.equal(request.headers()['x-csrf-token'],'test-csrf');
     coverRequests.push(url.searchParams.get('max_side'));
     Object.assign(jobs[0].tracks[0],request.method()==='DELETE'?{cover:null,cover_source:null}:{
      cover:'c'.repeat(32)+'.jpg',cover_source:'Uploaded image',cover_width:400,cover_height:200,cover_bytes:12000});
     return json({job:jobs[0]});
    }
    if (url.pathname === '/api/jobs') return json({csrf: 'test-csrf', version: 'test', jobs});
    if (url.pathname === '/api/soulseek' && request.method() === 'GET') {
     const relative = url.searchParams.get('path') || '';
     return json({enabled: true, path: relative, entries: relative ?
      [{name: 'Song.flac', path: album + '/Song.flac', folder: false, size: 1024}] :
      [{name: album, path: album, folder: true, size: null}]});
    }
    if (request.method() === 'POST') {
     assert.equal(request.headers()['x-csrf-token'], 'test-csrf');
     submitted = request.postDataJSON();
     if (url.pathname === '/api/soulseek') {
      jobs = [{id, created: Date.now()/1000, status: 'ready', source: 'soulseek', source_prepared: true, source_name: album,
       tracks: [{artist: 'Artist', album: 'Album', title: 'Song', file: 'Song.flac',
        cover:'b'.repeat(32)+'.jpg',cover_source:'Embedded artwork',cover_width:1600,cover_height:800,
        cover_bytes:125000,file_cover_width:1600,file_cover_height:800,file_cover_bytes:125000}]}];
      return json({id});
     }
     if (url.pathname === `/api/jobs/${id}/import`) {
      assert.equal(submitted.tracks[0].title, 'Edited song');
      jobs[0].status = 'complete'; jobs[0].tracks[0].result = 'Artist/Album/Edited song.flac';
      return json({ok: true});
     }
    }
    const file = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
    if (!['index.html', 'app.js', 'covers.js', 'style.css'].includes(file)) return route.fulfill({status: 404});
    return route.fulfill({body: fs.readFileSync(path.join(root, 'static', file)),
     contentType: file.endsWith('.html') ? 'text/html' : file.endsWith('.js') ? 'application/javascript' : 'text/css'});
   });
   await page.goto('http://organizer.test/');
   await page.locator('#version').waitFor();
   await page.getByRole('button', {name: album + '/', exact: true}).click();
   await page.getByRole('button', {name: 'Add this folder', exact: true}).click();
   await page.locator('.batch').waitFor();
   assert.equal(submitted.path, album);
   await page.getByRole('textbox', {name: 'title', exact: true}).fill('Edited song');
   await page.getByText(/In original file: 1600/).waitFor();
   await page.getByRole('spinbutton',{name:'Cover maximum side in pixels'}).fill('400');
   const image={name:'cover.png',mimeType:'image/png',buffer:Buffer.from('test image')};
   await page.getByLabel('Set cover for batch',{exact:true}).setInputFiles(image);
   await page.getByText(/Uploaded image/).waitFor();
   assert.equal(await page.getByRole('textbox',{name:'title',exact:true}).inputValue(),'Edited song');
   await page.getByRole('checkbox',{name:'Resize uploaded art'}).uncheck();
   await page.locator('input[data-cover-index="0"]').setInputFiles(image);
   await page.waitForFunction(()=>!document.querySelector('.batch').dataset.coverBusy);
   assert.deepEqual(coverRequests,['400','original']);
   await page.getByRole('button',{name:'Remove',exact:true}).click();
   await page.getByText('No cover selected',{exact:true}).waitFor();
   await page.getByText(/In original file: 1600/).waitFor();
   await page.getByRole('button', {name: 'Import into library', exact: true}).click();
   await page.getByText('Import complete.', {exact: true}).waitFor();
   assert.deepEqual(errors, []);
   console.log(name + ': downloads, cover preview, replacement, resize/original controls, removal, preserved tag edits and import passed');
  } finally { await browser.close(); }
 }
})().catch(error => { console.error(error); process.exitCode = 1; });
