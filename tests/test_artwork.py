import io
import subprocess
import tempfile
from pathlib import Path

from PIL import Image

from test_app import WorkflowHelpers
import app as module
import artwork


def picture(size=(1600, 800), color='blue'):
    stream = io.BytesIO()
    Image.new('RGB', size, color).save(stream, 'PNG')
    return stream.getvalue()


class CoverWorkflow(WorkflowHelpers):
    def test_embedded_preview_replacement_resize_and_remove(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / 'song.flac'; path.write_bytes(self.audio)
            cover = artwork.store(Path(folder), picture())
            artwork.write(path, Path(folder) / cover['cover'])
            original = path.read_bytes()
        job = self.stage(data=original)
        track = job['tracks'][0]
        self.assertEqual((track['file_cover_width'], track['file_cover_height']), (1600, 800))
        self.assertGreater(track['file_cover_bytes'], 0)
        self.assertEqual(track['cover_source'], 'Embedded artwork')
        preview = f"/api/jobs/{job['id']}/cover/{track['cover']}?thumbnail=1"
        self.assertEqual(self.client.get(preview).status_code, 401)
        response = self.client.get(preview, headers=self.headers)
        self.assertEqual(response.status_code, 200)
        with Image.open(io.BytesIO(response.data)) as image:
            self.assertEqual(image.size, (320, 160))
        response.close()
        response = self.client.post(f"/api/jobs/{job['id']}/cover/0?max_side=400", data=picture(color='red'), headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        changed = response.json['job']['tracks'][0]
        self.assertEqual((changed['cover_width'], changed['cover_height']), (400, 200))
        self.assertEqual(changed['file_cover_width'], 1600)
        self.assertGreater(changed['cover_bytes'], 0)
        # A smaller, explicit replacement must override the larger original.
        job = response.json['job']; job['tracks'][0]['album'] = 'Cover replacement test'
        self.client.post(f"/api/jobs/{job['id']}/import", json={'tracks': job['tracks']}, headers=self.headers)
        done = self.wait(job['id']); self.assertEqual(done['status'], 'complete', done)
        result = artwork.embedded(module.LIBRARY / done['tracks'][0]['result'])
        self.assertEqual(artwork.image_data(result[1]).size, (400, 200))
        removed = self.stage(data=original)
        response = self.client.delete(f"/api/jobs/{removed['id']}/cover/0", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        tracks = response.json['job']['tracks']; tracks[0]['album'] = 'Cover removal test'
        self.client.post(f"/api/jobs/{removed['id']}/import", json={'tracks': tracks}, headers=self.headers)
        done = self.wait(removed['id']); self.assertEqual(done['status'], 'complete', done)
        self.assertIsNone(artwork.embedded(module.LIBRARY / done['tracks'][0]['result']))

    def test_batch_original_dimensions_and_invalid_images(self):
        job = self.stage()
        url = f"/api/jobs/{job['id']}/cover"
        response = self.client.post(url + '?max_side=original', data=picture((1234, 777)), headers=self.headers)
        self.assertEqual(response.status_code, 200, response.json)
        selected = response.json['job']['tracks'][0]
        self.assertEqual((selected['cover_width'], selected['cover_height']), (1234, 777))
        for suffix, data in [('?max_side=0', picture()), ('', b'not an image')]:
            self.assertEqual(self.client.post(url + suffix, data=data, headers=self.headers).status_code, 400)
        self.assertEqual(module.get_job(job['id'])['tracks'][0]['cover'], selected['cover'])
        self.assertEqual(self.client.post(url, data=picture(), headers={'Remote-User': 'test'}).status_code, 403)
        self.assertEqual(self.client.post(url + '/99', data=picture(), headers=self.headers).status_code, 404)

    def test_read_replace_remove_all_supported_formats(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            cover = artwork.store(folder, picture((800, 400)))
            for extension, codec in [('mp3', 'libmp3lame'), ('flac', 'flac'), ('m4a', 'aac'),
                                     ('wav', 'pcm_s16le'), ('ogg', 'libvorbis'), ('opus', 'libopus')]:
                with self.subTest(format=extension):
                    audio = folder / ('test.' + extension)
                    subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc=r=48000:cl=stereo',
                                    '-t', '0.1', '-c:a', codec, str(audio)], check=True)
                    artwork.write(audio, folder / cover['cover'])
                    self.assertEqual(artwork.image_data(artwork.embedded(audio)[1]).size, (800, 400))
                    artwork.write(audio)
                    self.assertIsNone(artwork.embedded(audio))

    def test_zip_cover_preview_matches_automatic_selection(self):
        import zipfile
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as archive:
            archive.writestr('song.flac', self.audio)
            archive.writestr('cover.png', picture())
        job = self.stage('album.zip', data.getvalue())
        track = job['tracks'][0]
        self.assertEqual(track['cover_source'], 'ZIP cover')
        self.assertIsNone(track['file_cover_width'])
        self.assertEqual((track['cover_width'], track['cover_height']), (1000, 500))
        with self.client.get(f"/api/jobs/{job['id']}/cover/{track['cover']}", headers=self.headers) as response:
            self.assertEqual(response.status_code, 200)

    def test_batch_cover_and_individual_override(self):
        import zipfile
        data = io.BytesIO()
        with zipfile.ZipFile(data, 'w') as archive:
            archive.writestr('one.flac', self.audio)
            archive.writestr('two.flac', self.audio)
        job = self.stage('two.zip', data.getvalue())
        base = f"/api/jobs/{job['id']}/cover"
        response = self.client.post(base + '?max_side=500', data=picture(), headers=self.headers)
        self.assertEqual(response.status_code, 200)
        tracks = response.json['job']['tracks']
        self.assertEqual(tracks[0]['cover'], tracks[1]['cover'])
        response = self.client.post(base + '/0?max_side=200', data=picture(color='red'), headers=self.headers)
        tracks = response.json['job']['tracks']
        self.assertEqual([t['cover_width'] for t in tracks], [200, 500])
        self.assertNotEqual(tracks[0]['cover'], tracks[1]['cover'])
