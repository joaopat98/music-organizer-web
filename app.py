import hashlib
import json
import os
import re
import shutil
import sqlite3
import stat
import threading
import time
import uuid
import zipfile
from io import BytesIO
from pathlib import Path

from flask import Flask, abort, jsonify, request, session, send_file
from mutagen import File
from mutagen.id3 import ID3, APIC, TPE1, TALB, TIT2
from mutagen.flac import FLAC, Picture
from PIL import Image
from werkzeug.exceptions import HTTPException
from werkzeug.utils import secure_filename
import soulseek
import artwork

os.umask(0o002)
INBOX = Path(os.getenv('INBOX', '/inbox'))
LIBRARY = Path(os.getenv('LIBRARY', '/music'))
DATA = Path(os.getenv('DATA', '/data'))
SOULSEEK = Path(os.environ['SOULSEEK_DOWNLOADS']) if os.getenv('SOULSEEK_DOWNLOADS') else None
EXTENSIONS = {'.mp3', '.flac', '.m4a', '.wav', '.ogg', '.opus'}
app = Flask(__name__, static_folder='static', static_url_path='')
app.config.update(SECRET_KEY=os.environ['SECRET_KEY'], MAX_CONTENT_LENGTH=2 * 1024**3,
                  SESSION_COOKIE_SECURE=True, SESSION_COOKIE_HTTPONLY=True,
                  SESSION_COOKIE_SAMESITE='Strict',
                  TRUSTED_HOSTS=os.getenv('TRUSTED_HOSTS', 'localhost,organizer.lindeza.pt').split(','))
lock = threading.Lock()


def db():
    c = sqlite3.connect(DATA / 'jobs.sqlite3', timeout=20)
    c.execute('CREATE TABLE IF NOT EXISTS jobs (id TEXT PRIMARY KEY, created REAL, document TEXT)')
    return c


def save(job):
    with db() as c:
        c.execute('INSERT OR REPLACE INTO jobs VALUES (?,?,?)', (job['id'], job['created'], json.dumps(job)))


def get_job(job_id):
    if not re.fullmatch('[a-f0-9]{32}', job_id):
        abort(404)
    with db() as c:
        row = c.execute('SELECT document FROM jobs WHERE id=?', (job_id,)).fetchone()
    if not row:
        abort(404)
    return json.loads(row[0])


@app.before_request
def authorize():
    if request.path == '/health':
        return
    if not request.headers.get('Remote-User'):
        abort(401, 'Sign in through Authelia.')
    if request.method != 'GET':
        if not session.get('csrf') or request.headers.get('X-CSRF-Token') != session['csrf']:
            abort(403, 'Refresh the page and try again.')


@app.errorhandler(Exception)
def error(exc):
    if isinstance(exc, HTTPException):
        return jsonify(error=exc.description), exc.code
    app.logger.exception('Request failed')
    return jsonify(error='Operation failed. Check the service log; uploaded files have been retained.'), 500


@app.get('/health')
def health():
    return jsonify(ok=True)


@app.get('/')
def index():
    return app.send_static_file('index.html')


@app.get('/api/jobs')
def jobs():
    session.setdefault('csrf', uuid.uuid4().hex)
    with db() as c:
        rows = c.execute('SELECT document FROM jobs ORDER BY created DESC LIMIT 50').fetchall()
    return jsonify(csrf=session['csrf'], version=os.getenv('APP_VERSION', 'dev'),
                   jobs=[json.loads(r[0]) for r in rows])


@app.get('/api/soulseek')
def soulseek_downloads():
    if SOULSEEK is None:
        return jsonify(enabled=False, entries=[])
    relative = request.args.get('path', '')
    try:
        entries = soulseek.listing(SOULSEEK, relative, EXTENSIONS | {'.zip'})
    except (OSError, ValueError) as exc:
        abort(409, str(exc))
    return jsonify(enabled=True, path=relative, entries=entries)


@app.get('/api/jobs/<job_id>/cover/<name>')
def cover_image(job_id, name):
    job = get_job(job_id)
    if not re.fullmatch(r'[a-f0-9]{32}\.jpg', name) or not any(t.get('cover') == name for t in job['tracks']):
        abort(404)
    folder = INBOX / job_id
    path = folder / name
    if request.args.get('thumbnail') == '1':
        preview = folder / (name[:-4] + '-preview.jpg')
        if preview.exists():
            path = preview
    if not path.is_file():
        abort(404)
    response = send_file(path, mimetype='image/jpeg', conditional=True)
    response.headers['Cache-Control'] = 'private, max-age=3600'
    response.headers['X-Content-Type-Options'] = 'nosniff'
    return response


@app.route('/api/jobs/<job_id>/cover', methods=['POST', 'DELETE'], defaults={'index': None})
@app.route('/api/jobs/<job_id>/cover/<int:index>', methods=['POST', 'DELETE'])
def change_cover(job_id, index):
    with lock:
        job = get_job(job_id)
        if job['status'] not in {'ready', 'failed'} or not job['tracks']:
            abort(409, 'Wait for this batch to finish preparing.')
        if job.get('source') == 'soulseek' and not job.get('source_prepared'):
            abort(409, 'Discard this incomplete batch and add it again.')
        if index is not None and index >= len(job['tracks']):
            abort(404)
        selected = job['tracks'] if index is None else [job['tracks'][index]]
        selected = [track for track in selected if not track.get('result')]
        if not selected:
            abort(409, 'These tracks have already been imported.')
        if request.method == 'DELETE':
            details = dict(cover=None, cover_source=None, cover_width=None, cover_height=None, cover_bytes=0, cover_action='remove')
        else:
            if request.content_length is None or request.content_length > artwork.MAX_BYTES:
                abort(400, 'Choose an image up to 20 MB.')
            side = request.args.get('max_side', '1000')
            if side == 'original':
                max_side = None
            elif side.isdigit() and 64 <= int(side) <= 6000:
                max_side = int(side)
            else:
                abort(400, 'Choose a maximum side between 64 and 6000 pixels, or keep original dimensions.')
            try:
                raw = request.stream.read(artwork.MAX_BYTES + 1)
                details = artwork.store(INBOX / job_id, raw, max_side)
            except (OSError, ValueError, Image.DecompressionBombError):
                abort(400, 'Choose a valid JPEG, PNG or WebP image up to 20 MB and 40 million pixels.')
            details.update(cover_source='Uploaded image', cover_action='replace')
        for track in selected:
            track.update(details)
        save(job)
    return jsonify(job=job)


@app.post('/api/soulseek')
def add_soulseek_download():
    if SOULSEEK is None:
        abort(409, 'Soulseek downloads are not configured.')
    relative = (request.get_json(silent=True) or {}).get('path')
    with lock:
        try:
            files = soulseek.manifest(SOULSEEK, relative, EXTENSIONS | {'.zip'})
        except (OSError, ValueError) as exc:
            abort(409, str(exc))
        selected = {f['path'] for f in files}
        with db() as c:
            existing = [json.loads(row[0]) for row in c.execute('SELECT document FROM jobs')]
        for job in existing:
            if job['status'] != 'complete' and selected.intersection(f['path'] for f in job.get('source_files', [])):
                abort(409, 'These downloads are already in a batch. Review or discard that batch first.')
        total = sum(f['snapshot']['size'] for f in files)
        if shutil.disk_usage(INBOX).free < 2 * total + 10 * 1024**3:
            abort(409, 'Keep at least 10 GB free on the upload disk.')
        job = dict(id=uuid.uuid4().hex, created=time.time(), status='preparing', tracks=[],
                   source='soulseek', source_name=relative, source_files=files)
        save(job)
        threading.Thread(target=work, args=(job, 'soulseek'), daemon=True).start()
    return jsonify(id=job['id']), 202


def metadata(path):
    audio = File(path, easy=True)
    if audio is None:
        raise ValueError('Not a readable audio file: ' + path.name)
    original_stem = re.sub(r'^[a-f0-9]{32}-', '', path.stem)
    defaults = [('artist', 'Unknown Artist'), ('album', 'Unknown Album'), ('title', original_stem)]
    if path.suffix.lower() == '.wav':
        frames = {'artist': 'TPE1', 'album': 'TALB', 'title': 'TIT2'}
        return {key: str(audio.tags.get(frames[key], default)) if audio.tags else default
                for key, default in defaults}
    return {key: str(audio.get(key, [default])[0]) for key, default in defaults}


def prepare(job):
    folder = INBOX / job['id']
    tracks = folder / 'tracks'
    tracks.mkdir(exist_ok=True)
    total = 0
    covers = {}
    for source in (folder / 'uploads').iterdir():
        if source.suffix.lower() == '.zip':
            with zipfile.ZipFile(source) as archive:
                entries = archive.infolist()
                if len(entries) > 5000:
                    raise ValueError('ZIP contains more than 5,000 entries.')
                cover = None
                for entry in entries:
                    name = Path(entry.filename).name.lower()
                    if name.startswith('cover') and Path(name).suffix in {'.jpg', '.jpeg', '.png'} and entry.file_size <= 20 * 1024**2:
                        if stat.S_ISLNK(entry.external_attr >> 16) or entry.flag_bits & 1:
                            continue
                        with archive.open(entry) as stream, Image.open(stream) as image:
                            image.thumbnail((1000, 1000))
                            cover = folder / (uuid.uuid4().hex + '.jpg')
                            image.convert('RGB').save(cover, 'JPEG', quality=92)
                        break
                for entry in entries:
                    # Flatten archive names; no archive path can escape the job folder.
                    if entry.is_dir():
                        continue
                    if stat.S_ISLNK(entry.external_attr >> 16) or entry.flag_bits & 1:
                        raise ValueError('Encrypted ZIPs and symbolic links are not supported.')
                    suffix = Path(entry.filename).suffix.lower()
                    if suffix not in EXTENSIONS:
                        continue
                    total += entry.file_size
                    if total > 10 * 1024**3 or entry.file_size > 2 * 1024**3:
                        raise ValueError('Expanded audio exceeds the 10 GB batch limit.')
                    if shutil.disk_usage(INBOX).free < entry.file_size + 5 * 1024**3:
                        raise ValueError('Not enough free space to extract this archive.')
                    dest = tracks / (uuid.uuid4().hex + suffix)
                    with archive.open(entry) as src, dest.open('xb') as dst:
                        shutil.copyfileobj(src, dst, 1024 * 1024)
                    if cover:
                        covers[dest.name] = cover.name
        else:
            shutil.copyfile(source, tracks / source.name)
    job['tracks'] = []
    for path in sorted(tracks.iterdir()):
        if path.suffix.lower() in EXTENSIONS:
            job['tracks'].append(dict(file=path.name, **metadata(path),
                                     **artwork.select(folder, path, covers.get(path.name))))
    if not job['tracks']:
        raise ValueError('No supported audio tracks found.')
    job['status'] = 'ready'


def component(value):
    value = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '_', value).strip(' .')[:180]
    return value if value and value not in {'.', '..'} else 'Unknown'


def digest(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').digest()


def embed_cover(source, cover):
    raw = cover.read_bytes()
    with Image.open(BytesIO(raw)) as image:
        width, height = image.size
    if source.suffix.lower() == '.mp3':
        tags = ID3(source)
        existing = []
        for pic in tags.getall('APIC'):
            with Image.open(BytesIO(pic.data)) as image:
                existing.append(image.width * image.height)
        if max(existing, default=0) >= width * height:
            return
        tags.delall('APIC')
        tags.add(APIC(encoding=3, mime='image/jpeg', type=3, desc='Cover', data=raw))
        tags.save()
    elif source.suffix.lower() == '.flac':
        tags = FLAC(source)
        if max((p.width * p.height for p in tags.pictures), default=0) >= width * height:
            return
        pic = Picture(); pic.type = 3; pic.mime = 'image/jpeg'
        pic.width = width; pic.height = height; pic.data = raw
        tags.clear_pictures(); tags.add_picture(pic); tags.save()


def import_tracks(job):
    if job.get('source') == 'soulseek' and not job.get('source_prepared'):
        raise ValueError('This download batch did not finish preparing. Discard it and add it again.')
    tracks = INBOX / job['id'] / 'tracks'
    for item in job['tracks']:
        if item.get('result'):
            continue
        source = tracks / item['file']
        audio = File(source, easy=True)
        if audio is None:
            raise ValueError('Cannot read ' + item['file'])
        # Only rewrite tags when the user changed them.
        old = metadata(source)
        if any(old[k] != item[k] for k in old):
            if source.suffix.lower() == '.wav':
                if audio.tags is None:
                    audio.add_tags()
                for key, frame in [('artist', TPE1), ('album', TALB), ('title', TIT2)]:
                    audio.tags.add(frame(encoding=3, text=[item[key]]))
            else:
                for key in old:
                    audio[key] = [item[key]]
            audio.save()
        if item.get('cover_action') == 'remove':
            artwork.write(source)
        elif item.get('cover_action') == 'replace':
            artwork.write(source, INBOX / job['id'] / item['cover'])
        elif item.get('cover') and 'cover_action' not in item:
            embed_cover(source, INBOX / job['id'] / item['cover'])
        parent = LIBRARY / component(item['artist']) / component(item['album'])
        if not parent.resolve().is_relative_to(LIBRARY.resolve()):
            raise ValueError('Destination is outside the music library.')
        parent.mkdir(parents=True, exist_ok=True)
        stem = component(item['artist'] + ' - ' + item['title'])
        dest = parent / (stem + source.suffix.lower())
        count = 0
        while dest.exists():
            if digest(source) == digest(dest):
                item['result'] = 'Already in library'
                break
            count += 1
            dest = parent / (stem + f' ({count})' + source.suffix.lower())
        if not item.get('result'):
            temp = parent / ('.organizer-' + uuid.uuid4().hex)
            try:
                shutil.copyfile(source, temp)
                if digest(source) != digest(temp):
                    raise ValueError('Copied audio did not pass checksum verification.')
                # Atomic, no-overwrite publication, including against the legacy watcher.
                os.link(temp, dest)
            finally:
                temp.unlink(missing_ok=True)
            item['result'] = str(dest.relative_to(LIBRARY))
        save(job)
    if job.get('source') == 'soulseek':
        retained = soulseek.cleanup(SOULSEEK, job['source_files'])
        if retained:
            job['source_warning'] = f'Import succeeded. {len(retained)} source file(s) changed or could not be removed; they were retained in Soulseek downloads.'
    job['status'] = 'complete'
    save(job)
    # The verified library files are now the retained copy; remove staging originals.
    shutil.rmtree(INBOX / job['id'])


def work(job, action):
    try:
        with lock:
            if action == 'soulseek':
                soulseek.stage(SOULSEEK, INBOX / job['id'], job['source_files'])
                prepare(job)
                job['source_prepared'] = True
            elif action == 'prepare':
                prepare(job)
            else:
                import_tracks(job)
            save(job)
    except Exception as exc:
        app.logger.exception('Batch %s failed', job['id'])
        job.update(status='failed', error=str(exc))
        save(job)


@app.post('/api/upload')
def upload():
    if shutil.disk_usage(INBOX).free < 10 * 1024**3:
        abort(409, 'Keep at least 10 GB free on the upload disk.')
    files = request.files.getlist('files')
    if not files or len(files) > 500:
        abort(400, 'Choose between 1 and 500 files.')
    job = dict(id=uuid.uuid4().hex, created=time.time(), status='preparing', tracks=[])
    folder = INBOX / job['id'] / 'uploads'
    folder.mkdir(parents=True)
    try:
        for file in files:
            name = secure_filename(file.filename or '')
            if Path(name).suffix.lower() not in EXTENSIONS | {'.zip'}:
                raise ValueError('Upload audio files or ZIP archives only.')
            file.save(folder / (uuid.uuid4().hex + '-' + name))
        save(job)
        threading.Thread(target=work, args=(job, 'prepare'), daemon=True).start()
    except Exception:
        shutil.rmtree(folder.parent)
        raise
    return jsonify(id=job['id']), 202


@app.post('/api/uploads')
def begin_upload():
    files = request.get_json().get('files', [])
    if not 1 <= len(files) <= 500:
        abort(400, 'Choose between 1 and 500 files.')
    total = 0
    manifest = []
    for file in files:
        name = secure_filename(file.get('name', ''))
        size = file.get('size')
        if Path(name).suffix.lower() not in EXTENSIONS | {'.zip'} or type(size) is not int or size <= 0:
            abort(400, 'Choose nonempty audio files or ZIP archives.')
        total += size
        manifest.append(dict(name=uuid.uuid4().hex + '-' + name, size=size))
    if total > 2 * 1024**3:
        abort(400, 'The upload batch exceeds 2 GB.')
    if shutil.disk_usage(INBOX).free < total + 10 * 1024**3:
        abort(409, 'Keep at least 10 GB free on the upload disk.')
    job = dict(id=uuid.uuid4().hex, created=time.time(), status='uploading', tracks=[], uploads=manifest)
    (INBOX / job['id'] / 'uploads').mkdir(parents=True)
    save(job)
    return jsonify(id=job['id'])


@app.post('/api/uploads/<job_id>/<int:index>')
def upload_chunk(job_id, index):
    if request.content_length is None or request.content_length > 32 * 1024**2:
        abort(400, 'Chunks must be at most 32 MB.')
    with lock:
        job = get_job(job_id)
        if job['status'] != 'uploading' or index >= len(job['uploads']):
            abort(409, 'Upload is not accepting data.')
        entry = job['uploads'][index]
        path = INBOX / job_id / 'uploads' / entry['name']
        size = path.stat().st_size if path.exists() else 0
        if request.args.get('offset', type=int) != size or size + request.content_length > entry['size']:
            abort(409, 'Upload offset or size does not match.')
        if shutil.disk_usage(INBOX).free < request.content_length + 5 * 1024**3:
            abort(409, 'Not enough free upload space.')
        try:
            with path.open('ab') as stream:
                shutil.copyfileobj(request.stream, stream, 1024 * 1024)
        except Exception:
            with path.open('ab') as stream:
                stream.truncate(size)
            raise
    return jsonify(ok=True)


@app.post('/api/uploads/<job_id>/finish')
def finish_upload(job_id):
    with lock:
        job = get_job(job_id)
        if job['status'] != 'uploading':
            abort(409, 'This upload has already been submitted.')
        for entry in job['uploads']:
            path = INBOX / job_id / 'uploads' / entry['name']
            if not path.exists() or path.stat().st_size != entry['size']:
                abort(409, 'Wait for every file to finish uploading.')
        job['status'] = 'preparing'
        save(job)
        threading.Thread(target=work, args=(job, 'prepare'), daemon=True).start()
    return jsonify(ok=True), 202


@app.post('/api/jobs/<job_id>/import')
def start_import(job_id):
    with lock:
        job = get_job(job_id)
        if job['status'] not in {'ready', 'failed'} or not job['tracks']:
            abort(409, 'This batch is not ready to import.')
        if job.get('source') == 'soulseek' and not job.get('source_prepared'):
            abort(409, 'This download batch did not finish preparing. Discard it and add it again.')
        edits = request.get_json().get('tracks', [])
        if len(edits) != len(job['tracks']):
            abort(400, 'Track list changed. Refresh first.')
        for track, edit in zip(job['tracks'], edits):
            for key in ['artist', 'album', 'title']:
                value = edit.get(key)
                if not isinstance(value, str) or not value.strip() or len(value) > 300:
                    abort(400, 'Artist, album and title must contain 1–300 characters.')
                if not track.get('result'):
                    track[key] = value.strip()
        job.update(status='importing', error=None)
        save(job)
        threading.Thread(target=work, args=(job, 'import'), daemon=True).start()
    return jsonify(ok=True), 202


@app.post('/api/jobs/<job_id>/discard')
def discard(job_id):
    with lock:
        job = get_job(job_id)
        if job['status'] in {'preparing', 'importing'}:
            abort(409, 'Wait for processing to finish.')
        shutil.rmtree(INBOX / job_id, ignore_errors=True)
        with db() as c:
            c.execute('DELETE FROM jobs WHERE id=?', (job_id,))
    return jsonify(ok=True)


# Interrupted work is kept for review, never silently resumed or deleted.
with db() as connection:
    for row in connection.execute('SELECT document FROM jobs').fetchall():
        job = json.loads(row[0])
        if job['status'] in {'preparing', 'importing'}:
            job.update(status='failed', error='Service restarted during processing; files were retained.')
            connection.execute('UPDATE jobs SET document=? WHERE id=?', (json.dumps(job), job['id']))
        if job['status'] in {'ready', 'failed'}:
            changed = False
            for track in job['tracks']:
                path = INBOX / job['id'] / 'tracks' / track['file']
                if 'cover_action' not in track and not track.get('result') and path.is_file():
                    try:
                        track.update(artwork.select(path.parent.parent, path, track.get('cover')))
                        changed = True
                    except (OSError, ValueError, artwork.MutagenError):
                        app.logger.warning('Could not inspect existing artwork for batch %s', job['id'])
            if changed:
                connection.execute('UPDATE jobs SET document=? WHERE id=?', (json.dumps(job), job['id']))
