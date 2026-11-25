"""Lesson videos and view analytics: upload, access by lesson rules, signed playback, tracking plausibility, aggregation."""
import time
import unittest
from pathlib import Path
import aiohttp
from test_product import ProductTests

MP4 = b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 2000  # MP4 header, test filler only


class AnalyticsTests(ProductTests):
    test_login_required_and_no_secret_files = test_material_completion_and_expiry = None
    test_measurements_persist_and_validation = test_roles_documents_and_assignment_isolation = None
    test_grant_preserves_remaining_days = test_one_use_codes_and_revocable_session = None
    test_backup_restore = test_staff_change_invalid_target_is_atomic = None

    def mat(self, day):
        return self.db.rows("SELECT id FROM materials WHERE program='basic' AND day=?", (day,))[0]['id']

    async def upload(self, h, mid, duration=100):
        form = aiohttp.FormData(); form.add_field('material_id', str(mid)); form.add_field('duration', str(duration))
        form.add_field('file', MP4, filename='lesson.mp4', content_type='video/mp4')
        return await self.client.post('/api/lesson-video', data=form, headers=h)

    async def watch(self, h, mid, session, intervals, **kw):
        return await self.client.post('/api/watch', json={'material_id': mid, 'session': session, 'intervals': intervals, **kw}, headers=h)

    def age(self, session, seconds):
        self.db.run('UPDATE watch_sessions SET updated=updated-? WHERE id=?', (seconds, session))

    async def test_upload_access_and_signed_link(self):
        admin = await self.auth('admin'); member = await self.auth(); trainer = await self.auth('trainer')
        m1, m6 = self.mat(1), self.mat(6)  # demo member is on day 5: day 6 is locked
        self.assertEqual((await self.upload(member, m1)).status, 403)
        self.assertEqual((await self.upload(admin, m1)).status, 200); self.assertEqual((await self.upload(admin, m6)).status, 200)
        r = await self.client.get(f'/api/materials/{m1}/video-link', headers=member); self.assertEqual(r.status, 200)
        link = await r.json(); self.assertTrue(link['track']); self.assertEqual(link['duration'], 100)
        got = await self.client.get(link['url'], headers={'Range': 'bytes=0-15'}); self.assertEqual(got.status, 206); self.assertEqual(await got.read(), MP4[:16])
        self.assertEqual((await self.client.get(link['url'].replace(f'/{m1}?', f'/{m6}?'))).status, 403)  # signature is per lesson
        self.assertEqual((await self.client.get(f'/api/materials/{m6}/video-link', headers=member)).status, 403)  # locked lesson
        self.assertFalse((await (await self.client.get(f'/api/materials/{m6}/video-link', headers=trainer)).json())['track'])  # staff preview, not tracked
        state = await (await self.client.get('/api/me', headers=member)).json()
        lesson = next(m for m in state['materials'] if m['id'] == m1)
        self.assertTrue(lesson['has_video']); self.assertNotIn('video_file', lesson)
        self.db.run('UPDATE users SET until=1 WHERE id=1001')  # access ended: no link
        self.assertEqual((await self.client.get(f'/api/materials/{m1}/video-link', headers=member)).status, 403)
        files = list((Path(self.path).parent / 'uploads' / 'lessons').iterdir()); self.assertEqual(len(files), 2)
        await self.upload(admin, m1)  # replacing removes the old file
        self.assertEqual(len(list((Path(self.path).parent / 'uploads' / 'lessons').iterdir())), 2)
        self.assertEqual((await self.client.post('/api/lesson-video-delete', json={'material_id': m6}, headers=admin)).status, 200)
        self.assertEqual(len(list((Path(self.path).parent / 'uploads' / 'lessons').iterdir())), 1)

    async def test_tracking_unique_coverage_plausibility_and_resume(self):
        admin = await self.auth('admin'); member = await self.auth(); m1 = self.mat(1)
        await self.upload(admin, m1, duration=100)
        self.assertEqual((await self.watch(member, m1, 'sess-aaaa-1', [[0, 30]], position=30, pauses=1)).status, 200)
        self.assertEqual((await self.watch(member, m1, 'sess-aaaa-1', [[30, 95]], position=95)).status, 400)  # 65 s in ~0 s: rejected
        self.age('sess-aaaa-1', 70)
        r = await (await self.watch(member, m1, 'sess-aaaa-1', [[30, 60]], position=60, seeks=1, rate=1.5, rate_changes=1)).json()
        self.assertEqual(r['percent'], 60)
        # Rewatching the same part in a new session does not inflate the share.
        self.assertEqual((await (await self.watch(member, m1, 'sess-bbbb-2', [[10, 40]], position=40)).json())['percent'], 60)
        link = await (await self.client.get(f'/api/materials/{m1}/video-link', headers=member)).json()
        self.assertEqual(link['resume_at'], 40)  # continue where she stopped last
        self.age('sess-bbbb-2', 60)
        r = await (await self.watch(member, m1, 'sess-bbbb-2', [[60, 100]], position=100, ended=True)).json()
        self.assertTrue(r['completed'])
        self.assertEqual((await (await self.client.get(f'/api/materials/{m1}/video-link', headers=member)).json())['resume_at'], 0)
        for bad in ({'session': 'x'}, {'session': 'sess-../../'}, {'intervals': 'nope'}, {'rate': 9}):
            payload = {'material_id': m1, 'session': 'sess-cccc-3', 'intervals': [], **bad}
            self.assertEqual((await self.client.post('/api/watch', json=payload, headers=member)).status, 400)
        other = {'Authorization': 'Bearer ' + self.db.session(1002)}
        self.assertEqual((await self.watch(other, m1, 'sess-aaaa-1', [[0, 1]])).status, 403)  # someone else's session id
        # Watching never marks the lesson as done.
        self.assertEqual(self.db.rows('SELECT COUNT(*) n FROM finished WHERE uid=1001')[0]['n'], 0)

    async def test_aggregation_and_visibility(self):
        admin = await self.auth('admin'); trainer = await self.auth('trainer'); m1 = self.mat(1)
        await self.upload(admin, m1, duration=100)
        h1 = await self.auth(); h2 = {'Authorization': 'Bearer ' + self.db.session(1002)}
        await self.watch(h1, m1, 'sess-one-0001', [[0, 50]], pauses=2); self.age('sess-one-0001', 100)
        await self.watch(h1, m1, 'sess-one-0001', [[50, 100]], rate=2, ended=True)
        await self.watch(h2, m1, 'sess-two-0001', [[0, 20]])
        await self.client.post('/api/complete', json={'id': m1, 'done': True}, headers=h1)
        data = await (await self.client.get('/api/analytics', headers=admin)).json()
        a = next(x for x in data['materials'] if x['id'] == m1)
        self.assertEqual((a['viewers'], a['completed'], a['avg_percent'], a['faster']), (2, 1, 60, 1))
        self.assertEqual(a['retention'][0], 100); self.assertEqual(a['retention'][-1], 50)  # everyone saw the start, half the end
        self.assertTrue(next(m for m in a['members'] if m['uid'] == 1001)['marked_done'])
        # Trainer is assigned only to 1001 in the demo: sees one viewer, not Мадина.
        t = next(x for x in (await (await self.client.get('/api/analytics', headers=trainer)).json())['materials'] if x['id'] == m1)
        self.assertEqual([m['uid'] for m in t['members']], [1001])
        for role in ('member', 'doctor', 'partner'):
            self.assertEqual((await self.client.get('/api/analytics', headers=await self.auth(role))).status, 403)


if __name__ == '__main__':
    unittest.main(verbosity=2)
