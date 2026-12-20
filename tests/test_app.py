import io
import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
import zipfile
import wave
from unittest.mock import patch
from pathlib import Path

ROOT = Path(tempfile.mkdtemp())
for folder in ['inbox', 'music', 'data']:
    (ROOT / folder).mkdir()
os.environ.update(INBOX=str(ROOT/'inbox'), LIBRARY=str(ROOT/'music'), DATA=str(ROOT/'data'),
                  SECRET_KEY='isolated-test-key', TRUSTED_HOSTS='localhost')
import app as module


class WorkflowHelpers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        fixture = Path(__file__).parent / 'fixture.flac'
        if not fixture.exists():
            subprocess.run(['ffmpeg', '-v', 'error', '-f', 'lavfi', '-i', 'anullsrc=r=44100:cl=stereo',
                            '-t', '0.1', '-metadata', 'artist=Test Artist', '-metadata', 'album=Test Album',
                            '-metadata', 'title=Test Track', str(fixture)], check=True)
        cls.audio = fixture.read_bytes()

    def setUp(self):
        self.client = module.app.test_client()
        self.headers = {'Remote-User':'test'}
        response = self.client.get('/api/jobs', headers=self.headers)
        self.headers['X-CSRF-Token'] = response.json['csrf']

    def wait(self, job_id):
        for _ in range(100):
            job = module.get_job(job_id)
            if job['status'] not in {'preparing','importing'}:
                return job
            time.sleep(.03)
        self.fail('Background processing did not finish')

    def stage(self, name='test.flac', data=None):
        payload = self.audio if data is None else data
        r=self.client.post('/api/uploads', json={'files':[{'name':name,'size':len(payload)}]}, headers=self.headers)
        self.assertEqual(r.status_code,200,r.json);job_id=r.json['id']
        r=self.client.post(f'/api/uploads/{job_id}/0?offset=0', data=payload, headers=self.headers)
        self.assertEqual(r.status_code,200,r.json)
        r=self.client.post(f'/api/uploads/{job_id}/finish', json={}, headers=self.headers)
        self.assertEqual(r.status_code,202,r.json)
        return self.wait(job_id)


class Workflow(WorkflowHelpers):
    def test_auth_and_csrf(self):
        self.assertEqual(self.client.get('/api/jobs').status_code,401)
        self.assertEqual(self.client.post('/api/uploads',json={},headers={'Remote-User':'test'}).status_code,403)
        self.assertEqual(self.client.get('/health').status_code,200)

    def test_import_duplicate_and_collision(self):
        job=self.stage()
        self.assertEqual(job['status'],'ready',job)
        job['tracks'][0]['title']='Edited Title'
        r=self.client.post(f"/api/jobs/{job['id']}/import",json={'tracks':job['tracks']},headers=self.headers)
        self.assertEqual(r.status_code,202,r.json)
        done=self.wait(job['id']);self.assertEqual(done['status'],'complete',done)
        dest=module.LIBRARY/done['tracks'][0]['result']
        self.assertTrue(dest.exists())
        self.assertEqual(module.metadata(dest)['title'],'Edited Title')
        self.assertFalse((module.INBOX/job['id']).exists())
        # A second identical upload with the same edit must not add another file.
        again=self.stage();again['tracks'][0]['title']='Edited Title'
        self.client.post(f"/api/jobs/{again['id']}/import",json={'tracks':again['tracks']},headers=self.headers)
        repeated=self.wait(again['id']);self.assertEqual(repeated['status'],'complete',repeated)
        self.assertEqual(repeated['tracks'][0]['result'],'Already in library')
        # Different content under the same title gets a suffix, never overwrites.
        other=self.stage();other['tracks'][0]['title']='Edited Title';other['tracks'][0]['album']='Collision Album'
        parent=module.LIBRARY/'Test Artist'/'Collision Album';parent.mkdir(parents=True,exist_ok=True)
        sentinel=parent/'Test Artist - Edited Title.flac';sentinel.write_bytes(b'keep me')
        self.client.post(f"/api/jobs/{other['id']}/import",json={'tracks':other['tracks']},headers=self.headers)
        done=self.wait(other['id']);self.assertEqual(done['status'],'complete',done)
        self.assertEqual(sentinel.read_bytes(),b'keep me')
        self.assertIn('(1)',done['tracks'][0]['result'])

    def test_archive_path_and_failed_retention(self):
        data=io.BytesIO()
        with zipfile.ZipFile(data,'w') as archive:
            archive.writestr('../../escaped.flac',self.audio)
            archive.writestr('../../ignored.txt','not extracted')
        job=self.stage('album.zip',data.getvalue())
        self.assertEqual(job['status'],'ready',job)
        self.assertEqual(len(job['tracks']),1)
        self.assertFalse((ROOT/'escaped.flac').exists())
        with self.assertLogs(module.app.logger, level='ERROR') as captured:
            broken=self.stage('broken.flac',b'not audio')
        self.assertIn('valid FLAC', '\n'.join(captured.output))
        self.assertEqual(broken['status'],'failed')
        self.assertTrue((module.INBOX/broken['id']/'uploads').exists())

    def test_chunk_order_and_early_finish(self):
        r=self.client.post('/api/uploads',json={'files':[{'name':'a.flac','size':10}]},headers=self.headers)
        job_id=r.json['id']
        self.assertEqual(self.client.post(f'/api/uploads/{job_id}/finish',json={},headers=self.headers).status_code,409)
        self.assertEqual(self.client.post(f'/api/uploads/{job_id}/0?offset=5',data=b'hello',headers=self.headers).status_code,409)
        self.assertEqual(self.client.post(f'/api/jobs/{job_id}/discard',json={},headers=self.headers).status_code,200)
        self.assertFalse((module.INBOX/job_id).exists())

    def test_wav_tag_edit(self):
        data=io.BytesIO()
        with wave.open(data,'wb') as sound:
            sound.setnchannels(1);sound.setsampwidth(2);sound.setframerate(8000)
            sound.writeframes(b'\0\0'*800)
        job=self.stage('untagged.wav',data.getvalue())
        self.assertEqual(job['status'],'ready',job)
        self.assertEqual(job['tracks'][0]['title'],'untagged')
        job['tracks'][0].update(artist='Wave Artist',album='Wave Album',title='Wave Title')
        self.client.post(f"/api/jobs/{job['id']}/import",json={'tracks':job['tracks']},headers=self.headers)
        done=self.wait(job['id']);self.assertEqual(done['status'],'complete',done)
        self.assertEqual(module.metadata(module.LIBRARY/done['tracks'][0]['result'])['artist'],'Wave Artist')

    def test_library_symlink_escape_is_rejected(self):
        outside=ROOT/'outside';outside.mkdir(exist_ok=True)
        (module.LIBRARY/'Escape Artist').symlink_to(outside,target_is_directory=True)
        job=self.stage();job['tracks'][0].update(artist='Escape Artist',album='Do Not Create')
        with self.assertLogs(module.app.logger, level='ERROR') as captured:
            self.client.post(f"/api/jobs/{job['id']}/import",json={'tracks':job['tracks']},headers=self.headers)
            done=self.wait(job['id'])
        self.assertIn('outside the music library', '\n'.join(captured.output))
        self.assertEqual(done['status'],'failed',done)
        self.assertFalse((outside/'Do Not Create').exists())

    def test_zip_cover_and_symlink(self):
        from PIL import Image
        from mutagen.flac import FLAC
        image=io.BytesIO();Image.new('RGB',(1400,1400),'green').save(image,'PNG')
        data=io.BytesIO()
        with zipfile.ZipFile(data,'w') as archive:
            archive.writestr('folder/song.flac',self.audio)
            archive.writestr('folder/cover.png',image.getvalue())
        job=self.stage('covered.zip',data.getvalue())
        job['tracks'][0]['album']='Covered Album'
        self.client.post(f"/api/jobs/{job['id']}/import",json={'tracks':job['tracks']},headers=self.headers)
        done=self.wait(job['id']);self.assertEqual(done['status'],'complete',done)
        audio=FLAC(module.LIBRARY/done['tracks'][0]['result'])
        self.assertEqual(audio.pictures[0].width,1000)
        data=io.BytesIO()
        with zipfile.ZipFile(data,'w') as archive:
            info=zipfile.ZipInfo('link.flac');info.external_attr=0o120777<<16
            archive.writestr(info,'/etc/passwd')
        with self.assertLogs(module.app.logger, level='ERROR') as captured:
            bad=self.stage('symlink.zip',data.getvalue())
        self.assertIn('symbolic links', '\n'.join(captured.output))
        self.assertEqual(bad['status'],'failed')


class SoulseekWorkflow(WorkflowHelpers):
    def setUp(self):
        super().setUp()
        self.previous_source = module.SOULSEEK
        module.SOULSEEK = ROOT / 'soulseek'
        module.SOULSEEK.mkdir(exist_ok=True)
        self.relative = self._testMethodName + '/Album'
        self.album = module.SOULSEEK / self.relative
        self.album.mkdir(parents=True)
        (self.album / 'song.flac').write_bytes(self.audio)

    def tearDown(self):
        module.SOULSEEK = self.previous_source

    def add(self):
        response = self.client.post('/api/soulseek', json={'path': self.relative}, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.json)
        return self.wait(response.json['id'])

    def finish(self, job):
        for track in job['tracks']:
            track['album'] = self._testMethodName
        response = self.client.post(f"/api/jobs/{job['id']}/import", json={'tracks': job['tracks']}, headers=self.headers)
        self.assertEqual(response.status_code, 202, response.json)
        return self.wait(job['id'])

    def test_soulseek_review_import_and_cleanup(self):
        (self.album / 'cover.jpg').write_bytes(b'leave sidecar artwork alone')
        (self.album / 'Disc 2').mkdir()
        (self.album / 'Disc 2' / 'another.flac').write_bytes(self.audio)
        listing = self.client.get('/api/soulseek', query_string={'path': self.relative}, headers=self.headers)
        self.assertEqual(listing.status_code, 200)
        self.assertEqual(len(listing.json['entries']), 2)  # Audio + subfolder, no artwork.
        job = self.add()
        self.assertEqual(job['status'], 'ready', job)
        self.assertEqual(len(job['tracks']), 2)
        self.assertTrue((self.album / 'song.flac').exists())
        duplicate = self.client.post('/api/soulseek', json={'path': self.relative + '/song.flac'}, headers=self.headers)
        self.assertEqual(duplicate.status_code, 409)
        done = self.finish(job)
        self.assertEqual(done['status'], 'complete', done)
        self.assertFalse((self.album / 'song.flac').exists())
        self.assertFalse((self.album / 'Disc 2').exists())
        self.assertTrue((self.album / 'cover.jpg').exists())
        self.assertFalse((module.INBOX / job['id']).exists())

    def test_soulseek_changed_source_is_retained(self):
        job = self.add()
        source = self.album / 'song.flac'
        source.write_bytes(b'a newly replaced download')
        done = self.finish(job)
        self.assertEqual(done['status'], 'complete', done)
        self.assertIn('retained', done['source_warning'])
        self.assertEqual(source.read_bytes(), b'a newly replaced download')

    def test_soulseek_discard_preserves_source(self):
        job = self.add()
        self.client.post(f"/api/jobs/{job['id']}/discard", json={}, headers=self.headers)
        self.assertEqual((self.album / 'song.flac').read_bytes(), self.audio)
        self.assertEqual(self.add()['status'], 'ready')

    def test_soulseek_failed_import_preserves_all_sources(self):
        (self.album / 'second.flac').write_bytes(self.audio)
        job = self.add()
        second = module.INBOX / job['id'] / 'tracks' / job['tracks'][1]['file']
        second.write_bytes(b'broken staging file')
        with self.assertLogs(module.app.logger, level='ERROR'):
            failed = self.finish(job)
        self.assertEqual(failed['status'], 'failed', failed)
        self.assertTrue((self.album / 'song.flac').exists())
        self.assertTrue((self.album / 'second.flac').exists())
        self.assertTrue((module.INBOX / job['id']).exists())

    def test_soulseek_partial_preparation_cannot_import_or_remove_sources(self):
        (self.album / 'second.flac').write_bytes(self.audio)
        with patch.object(module, 'metadata', side_effect=[{'artist': 'Artist', 'album': 'Album', 'title': 'First'}, ValueError('Bad second track')]):
            with self.assertLogs(module.app.logger, level='ERROR'):
                job = self.add()
        self.assertEqual(job['status'], 'failed', job)
        self.assertEqual(len(job['tracks']), 1)
        self.assertFalse(job.get('source_prepared'))
        response = self.client.post(f"/api/jobs/{job['id']}/import", json={'tracks': job['tracks']}, headers=self.headers)
        self.assertEqual(response.status_code, 409)
        self.assertTrue((self.album / 'song.flac').exists())
        self.assertTrue((self.album / 'second.flac').exists())

    def test_soulseek_rejects_traversal_and_links(self):
        for path in ['../music', '/etc', '', None]:
            response = self.client.post('/api/soulseek', json={'path': path}, headers=self.headers)
            self.assertEqual(response.status_code, 409, response.json)
        (self.album / 'escape.flac').symlink_to(ROOT / 'music')
        response = self.client.post('/api/soulseek', json={'path': self.relative}, headers=self.headers)
        self.assertEqual(response.status_code, 409)
        response = self.client.get('/api/soulseek', query_string={'path': self.relative + '/escape.flac'}, headers=self.headers)
        self.assertEqual(response.status_code, 409)


if __name__=='__main__':
    unittest.main()
