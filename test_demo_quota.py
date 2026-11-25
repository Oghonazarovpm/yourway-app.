"""Public demo storage accounting: one file per upload, real bytes counted, personal and total limits hold under
parallel uploads, nothing is left behind on errors or aborted connections."""
import asyncio
import base64
import tempfile
import unittest
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestServer

from server import create_app
from test_demo_isolation import ORIGIN, Visitor, consent, enter

MP4 = b'\x00\x00\x00\x18ftypmp42'
MB = 1024 ** 2


def mp4(size):
    return MP4 + b'\x00' * (size - len(MP4))


def make_app(tmp, **cfg):
    return create_app(Path(tmp) / 'public-demo' / 'shared.sqlite3',
                      {'public_url': 'https://demo.example', 'cookie_secure': False, **cfg}, demo=True, public_demo=True)


def files(app):
    """Visitor files on disk (demo clips are hard links of one source and are not visitor data)."""
    return [f for f in app['workspaces'].root.rglob('uploads/**/*') if f.is_file() and f.stat().st_nlink == 1]


def lesson_form(*sizes, material_id='2', duration='30'):
    form = aiohttp.FormData()
    for i, s in enumerate(sizes):
        form.add_field('file', mp4(s), filename=f'v{i}.mp4', content_type='video/mp4')
    form.add_field('material_id', material_id); form.add_field('duration', duration)
    return form


def report_form(size, note='демо'):
    form = aiohttp.FormData()
    form.add_field('file', mp4(size), filename='r.mp4', content_type='video/mp4'); form.add_field('note', note)
    return form


async def receipt(c, h, size, offer=1):
    oid = (await (await c.post('/api/orders', json={'offer_id': offer}, headers=h)).json())['id']
    body = b'%PDF-1.4 ' + b'r' * (size - 9)
    r = await c.post('/api/receipts', json={'id': oid, 'content': base64.b64encode(body).decode()}, headers=h)
    return oid, r.status


class AuditReproductions(unittest.IsolatedAsyncioTestCase):
    async def test_lesson_video_with_several_files_is_refused_and_leaves_nothing(self):
        """Audit #1: three 700012-byte files in one request were all saved (2100036 bytes > 1.5 MB limit) with HTTP 200."""
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp, lesson_video_max_mb=1, demo_workspace_cap_mb=1.5)
            async with TestServer(app) as srv, Visitor(srv) as a:
                h = await enter(a, 'admin')
                r = await a.post('/api/lesson-video', data=lesson_form(700012, 700012, 700012), headers=h)
                self.assertEqual(r.status, 400, await r.text())
                self.assertEqual(files(app), [])
                staff = await (await a.get('/api/staff', headers=h)).json()
                self.assertFalse([m for m in staff['materials'] if m.get('video_size')])

    async def test_small_video_fits_when_space_is_left(self):
        """Audit #2: with 1 MB per workspace and a 26-byte receipt, a 112-byte video was refused (507) because the
        maximum video size was reserved up front instead of the real bytes."""
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp, demo_workspace_cap_mb=1, lesson_video_max_mb=60, video_max_mb=60)
            async with TestServer(app) as srv, Visitor(srv) as a:
                hm = await enter(a, 'newcomer'); await consent(a, hm)
                _, st = await receipt(a, hm, 26); self.assertEqual(st, 200)
                ha = await enter(a, 'admin')
                r = await a.post('/api/lesson-video', data=lesson_form(112), headers=ha)
                self.assertEqual(r.status, 200, await r.text())
                hm2 = await enter(a, 'member')
                r = await a.post('/api/video-reports', data=report_form(112), headers=hm2)
                self.assertEqual(r.status, 200, await r.text())


class QuotaTests(unittest.IsolatedAsyncioTestCase):
    async def test_video_report_accepts_one_file_and_known_fields_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp)
            async with TestServer(app) as srv, Visitor(srv) as a:
                h = await enter(a, 'member')
                two = report_form(500); two.add_field('file', mp4(500), filename='x.mp4', content_type='video/mp4')
                self.assertEqual((await a.post('/api/video-reports', data=two, headers=h)).status, 400)
                extra = report_form(500); extra.add_field('surprise', 'x')
                self.assertEqual((await a.post('/api/video-reports', data=extra, headers=h)).status, 400)
                self.assertEqual(files(app), [])
                self.assertEqual((await (await a.get('/api/me', headers=h)).json()).get('videos', []), [])

    async def test_parallel_uploads_never_exceed_personal_limit(self):
        with tempfile.TemporaryDirectory() as tmp:
            cap = 1.0
            app = make_app(tmp, demo_workspace_cap_mb=cap)
            async with TestServer(app) as srv, Visitor(srv) as a:
                h = await enter(a, 'member')
                results = await asyncio.gather(*[a.post('/api/video-reports', data=report_form(400_000), headers=h) for _ in range(5)])
                codes = sorted(r.status for r in results)
                self.assertEqual(codes.count(200), 2, codes)       # 2 × 400 KB fit into 1 MB, the third never does
                self.assertTrue(all(c in (200, 507, 429) for c in codes), codes)
                self.assertLessEqual(sum(f.stat().st_size for f in files(app)), cap * MB)
                self.assertFalse([f for f in app['workspaces'].root.rglob('*.part')])
                w = next(iter(app['workspaces']._open.values()))
                self.assertEqual((w.reserved, app['workspaces'].reserved), (0, 0))
                self.assertEqual(len(files(app)), 2)

    async def test_total_limit_across_visitors(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp, demo_workspace_cap_mb=1, demo_total_cap_mb=1)
            async with TestServer(app) as srv, Visitor(srv) as a, Visitor(srv) as b:
                ha, hb = await enter(a, 'member'), await enter(b, 'member')
                self.assertEqual((await a.post('/api/video-reports', data=report_form(700_000), headers=ha)).status, 200)
                r = await b.post('/api/video-reports', data=report_form(700_000), headers=hb)
                self.assertEqual(r.status, 507, 'B is within its own limit, but all visitors together are not')
                self.assertEqual(len(files(app)), 1)

    async def test_aborted_upload_leaves_no_file_and_frees_reservation(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp)
            async with TestServer(app) as srv, Visitor(srv) as a:
                h = await enter(a, 'member')
                started = asyncio.Event()

                async def body():
                    yield b'--B\r\nContent-Disposition: form-data; name="file"; filename="v.mp4"\r\nContent-Type: video/mp4\r\n\r\n'
                    yield mp4(300_000)
                    started.set()
                    await asyncio.sleep(30)                    # the visitor's connection hangs and is then dropped

                task = asyncio.create_task(a.post('/api/video-reports', data=body(),
                                                  headers={**h, 'Content-Type': 'multipart/form-data; boundary=B'}))
                await started.wait(); await asyncio.sleep(0.3)
                ws = app['workspaces']
                self.assertGreater(ws.reserved, 0, 'bytes in flight are reserved')
                task.cancel()
                try: await task
                except (asyncio.CancelledError, aiohttp.ClientError): pass
                for _ in range(50):
                    if ws.reserved == 0 and not list(ws.root.rglob('*.part')): break
                    await asyncio.sleep(0.1)
                self.assertEqual(ws.reserved, 0)
                self.assertFalse(list(ws.root.rglob('*.part')))
                self.assertEqual(files(app), [])
                self.assertEqual((await (await a.get('/api/me', headers=h)).json()).get('videos', []), [])

    async def test_failed_uploads_leave_no_files_and_no_rows(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp, video_max_mb=1, lesson_video_max_mb=1)
            async with TestServer(app) as srv, Visitor(srv) as a:
                hm, ha = await enter(a, 'member'), await enter(a, 'admin')
                bad = aiohttp.FormData(); bad.add_field('file', b'not a video at all', filename='x.mp4', content_type='video/mp4')
                self.assertEqual((await a.post('/api/video-reports', data=bad, headers=hm)).status, 400)
                self.assertEqual((await a.post('/api/video-reports', data=report_form(MB + 10), headers=hm)).status, 413)
                self.assertEqual((await a.post('/api/lesson-video', data=lesson_form(500, material_id='999999'), headers=ha)).status, 404)
                self.assertEqual((await a.post('/api/lesson-video', data=lesson_form(500, duration='0'), headers=ha)).status, 400)
                self.assertEqual(files(app), [])
                self.assertFalse(list(app['workspaces'].root.rglob('*.part')))
                self.assertEqual((await (await a.get('/api/me', headers=hm)).json()).get('videos', []), [])
                w = next(iter(app['workspaces']._open.values()))
                self.assertEqual(w.reserved, 0)

    async def test_receipt_replacement_counts_only_the_new_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp, demo_workspace_cap_mb=1000 / MB)    # 1000 bytes for the whole workspace
            async with TestServer(app) as srv, Visitor(srv) as a:
                hm = await enter(a, 'newcomer'); await consent(a, hm)
                oid, st = await receipt(a, hm, 600); self.assertEqual(st, 200)
                ha = await enter(a, 'admin')
                r = await a.post('/api/order-decision', json={'id': oid, 'action': 'reject', 'note': 'Нечитаемо'}, headers=ha)
                self.assertEqual(r.status, 200, await r.text())
                hm = await enter(a, 'newcomer')
                body = b'%PDF-1.4 ' + b'n' * 591
                r = await a.post('/api/receipts', json={'id': oid, 'content': base64.b64encode(body).decode()}, headers=hm)
                self.assertEqual(r.status, 200, 'the replaced receipt frees its space: ' + await r.text())
                _, st = await receipt(a, hm, 600, offer=2)
                self.assertEqual(st, 507)

    async def test_lesson_replacement_frees_the_old_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp, demo_workspace_cap_mb=1)
            async with TestServer(app) as srv, Visitor(srv) as a:
                h = await enter(a, 'admin')
                # 4 × 400 KB one after another into the same lesson within 1 MB: works only if each replaced file
                # is deleted and its bytes given back (during an upload the old file still exists, so both must fit).
                for _ in range(4):
                    r = await a.post('/api/lesson-video', data=lesson_form(400_000), headers=h)
                    self.assertEqual(r.status, 200, await r.text())
                self.assertEqual(len(files(app)), 1)


if __name__ == '__main__':
    unittest.main(verbosity=2)
