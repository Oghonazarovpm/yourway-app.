"""Video reports to the trainer: streaming upload, format and size checks, access, signed playback, review, deletion, retention."""
import tempfile
import time
import unittest
from pathlib import Path
import aiohttp
from aiohttp.test_utils import TestClient, TestServer
from server import create_app
from test_product import ProductTests

MP4 = b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 1000  # header of an MP4 container, test filler only


class VideoTests(ProductTests):
    test_login_required_and_no_secret_files = test_material_completion_and_expiry = None
    test_measurements_persist_and_validation = test_roles_documents_and_assignment_isolation = None
    test_grant_preserves_remaining_days = test_one_use_codes_and_revocable_session = None
    test_backup_restore = test_staff_change_invalid_target_is_atomic = None

    async def upload(self, h, content=MP4, note='Тест: присед', material='2'):
        form = aiohttp.FormData()
        form.add_field('note', note); form.add_field('material_id', material)
        form.add_field('file', content, filename='video.mp4', content_type='video/mp4')
        return await self.client.post('/api/video-reports', data=form, headers=h)

    def folder(self):
        return Path(self.path).parent / 'uploads' / 'video'

    async def test_upload_access_signed_playback_review_delete(self):
        member = await self.auth(); trainer = await self.auth('trainer'); admin = await self.auth('admin')
        big = MP4 + b'\x00' * (9 * 1024**2)  # larger than the 8 MB JSON limit: must stream to disk
        r = await self.upload(member, big); self.assertEqual(r.status, 200); vid = (await r.json())['id']
        stored = list(self.folder().iterdir())
        self.assertEqual(len(stored), 1); self.assertEqual(stored[0].stat().st_size, len(big))
        self.assertEqual(self.db.rows('SELECT mime,material_id FROM video_reports')[0]['mime'], 'video/mp4')
        # Access: owner and assigned trainer get a link; admin and an unassigned trainer do not.
        link = (await (await self.client.get(f'/api/video-reports/{vid}/link', headers=member)).json())['url']
        self.assertEqual((await self.client.get(f'/api/video-reports/{vid}/link', headers=trainer)).status, 200)
        self.assertEqual((await self.client.get(f'/api/video-reports/{vid}/link', headers=admin)).status, 403)
        self.db.run('DELETE FROM assignments WHERE staff_id=9002')
        self.assertEqual((await self.client.get(f'/api/video-reports/{vid}/link', headers=trainer)).status, 403)
        self.db.run('INSERT INTO assignments VALUES(9002,1001)')
        # Signed URL streams with range support; tampering or expiry is refused.
        r = await self.client.get(link, headers={'Range': 'bytes=0-15'})
        self.assertEqual(r.status, 206); self.assertEqual(await r.read(), big[:16])
        self.assertEqual((await self.client.get(link.replace('sig=', 'sig=0'))).status, 403)
        self.assertEqual((await self.client.get(link.replace(f'/{vid}?', f'/{vid + 1}?'))).status, 403)
        exp = int(link.split('exp=')[1].split('&')[0])
        self.assertEqual((await self.client.get(link.replace(f'exp={exp}', f'exp={exp + 1}'))).status, 403)
        # Admin sees the report exists but staff list carries no file path.
        staff = await (await self.client.get('/api/staff', headers=admin)).json()
        self.assertEqual(staff['videos'][0]['id'], vid); self.assertNotIn('file', staff['videos'][0])
        # Review: only the assigned trainer.
        self.assertEqual((await self.client.post('/api/video-review', json={'id': vid, 'feedback': 'x'}, headers=admin)).status, 403)
        self.assertEqual((await self.client.post('/api/video-review', json={'id': vid, 'feedback': 'Спина ровнее'}, headers=trainer)).status, 200)
        mine = (await (await self.client.get('/api/me', headers=member)).json())['videos'][0]
        self.assertEqual((mine['status'], mine['feedback']), ('reviewed', 'Спина ровнее')); self.assertNotIn('file', mine)
        # Delete: only the author; file disappears, link stops working.
        self.assertEqual((await self.client.post('/api/video-delete', json={'id': vid}, headers=trainer)).status, 403)
        self.assertEqual((await self.client.post('/api/video-delete', json={'id': vid}, headers=member)).status, 200)
        self.assertEqual(list(self.folder().iterdir()), [])
        self.assertEqual((await self.client.get(link)).status, 404)
        self.assertEqual((await self.client.get(f'/api/video-reports/{vid}/link', headers=member)).status, 410)

    async def test_rejects_non_video_and_requires_trainer(self):
        member = await self.auth()
        self.assertEqual((await self.upload(member, b'<script>alert(1)</script>' * 10)).status, 400)
        self.assertEqual([p for p in self.folder().iterdir()] if self.folder().exists() else [], [])
        new = await self.auth('newcomer'); self.db.run('INSERT OR REPLACE INTO account(uid,consent) VALUES(1003,1)')
        self.assertEqual((await self.upload(new)).status, 409)  # no trainer assigned yet
        self.assertEqual(self.db.rows('SELECT COUNT(*) n FROM video_reports')[0]['n'], 0)

    async def test_retention_purge(self):
        member = await self.auth(); trainer = await self.auth('trainer')
        old = (await (await self.upload(member)).json())['id']; fresh = (await (await self.upload(member)).json())['id']
        await self.client.post('/api/video-review', json={'id': old, 'feedback': 'ok'}, headers=trainer)
        self.db.run('UPDATE video_reports SET reviewed=? WHERE id=?', (time.time() - 31 * 86400, old))
        self.assertEqual(self.db.purge_videos(self.folder(), 30), 1)
        rows = {r['id']: r for r in self.db.rows('SELECT id,file,deleted FROM video_reports')}
        self.assertIsNotNone(rows[old]['deleted']); self.assertIsNone(rows[old]['file']); self.assertIsNone(rows[fresh]['deleted'])
        self.assertEqual(len(list(self.folder().iterdir())), 1)


class VideoLimitTests(unittest.IsolatedAsyncioTestCase):
    async def test_size_limit_and_public_demo(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp) / 'v.sqlite3', {'admin_ids': [9001], 'video_max_mb': 1}, demo=True)
            async with TestClient(TestServer(app)) as c:
                h = {'Authorization': 'Bearer ' + (await (await c.post('/api/login', json={'demo': 'member'})).json())['token']}
                form = aiohttp.FormData(); form.add_field('file', MP4 + b'\x00' * (2 * 1024**2), filename='v.mp4', content_type='video/mp4')
                self.assertEqual((await c.post('/api/video-reports', data=form, headers=h)).status, 413)
                self.assertEqual(list((Path(tmp) / 'uploads' / 'video').iterdir()), [])


if __name__ == '__main__':
    unittest.main(verbosity=2)
