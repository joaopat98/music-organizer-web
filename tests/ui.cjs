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
   let jobs = [], submitted;
   page.on('pageerror', error => errors.push(error.message));
   await page.route('http://organizer.test/**', async route => {
    const request = route.request(), url = new URL(request.url());
    const json = data => route.fulfill({json: data});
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
       tracks: [{artist: 'Artist', album: 'Album', title: 'Song', file: 'Song.flac'}]}];
      return json({id});
     }
     if (url.pathname === `/api/jobs/${id}/import`) {
      assert.equal(submitted.tracks[0].title, 'Edited song');
      jobs[0].status = 'complete'; jobs[0].tracks[0].result = 'Artist/Album/Edited song.flac';
      return json({ok: true});
     }
    }
    const file = url.pathname === '/' ? 'index.html' : url.pathname.slice(1);
    if (!['index.html', 'app.js', 'style.css'].includes(file)) return route.fulfill({status: 404});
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
   await page.getByRole('button', {name: 'Import into library', exact: true}).click();
   await page.getByText('Import complete.', {exact: true}).waitFor();
   assert.deepEqual(errors, []);
   console.log(name + ': browse downloads, add batch, edit tags and import passed');
  } finally { await browser.close(); }
 }
})().catch(error => { console.error(error); process.exitCode = 1; });
