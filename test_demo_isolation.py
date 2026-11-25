"""Public demo isolation: every visitor works in their own demo workspace; nothing crosses between visitors.

Two Visitor sessions = two independent browsers (separate cookie jars) against one server.
"""
import base64
import tempfile
import time
import unittest
from pathlib import Path

import aiohttp
from aiohttp.test_utils import TestServer

from server import create_app

ORIGIN = {'Origin': 'https://demo.example'}
PDF = b'%PDF-1.4 visitor A receipt'
LAST_ANSWERS = {}
MP4 = b'\x00\x00\x00\x18ftypmp42' + b'\x00' * 64


class Visitor:
    """One browser: its own cookie jar against the shared demo server."""
    def __init__(self, server):
        self.server = server
        self.session = aiohttp.ClientSession(cookie_jar=aiohttp.CookieJar(unsafe=True))

    def make_url(self, path): return self.server.make_url(path)
    def get(self, path, **kw): return self.session.get(self.make_url(path), **kw)
    def post(self, path, **kw): return self.session.post(self.make_url(path), **kw)
    async def __aenter__(self): return self
    async def __aexit__(self, *exc): await self.session.close()


def make_app(tmp, **extra):
    cfg = {'public_url': 'https://demo.example', 'cookie_secure': False, **extra}
    return create_app(Path(tmp) / 'public-demo' / 'shared.sqlite3', cfg, demo=True, public_demo=True)


async def enter(c, role, **extra):
    r = await c.post('/api/login', json={'demo': role, **extra}, headers=ORIGIN)
    assert r.status == 200, (r.status, await r.text())
    return {**ORIGIN, 'Authorization': 'Bearer ' + (await r.json())['token']}


async def me(c, h):
    return await (await c.get('/api/me', headers=h)).json()


async def consent(c, h):
    """The intake step in the UI: answer the demo questions and give consent."""
    qs = (await me(c, h)).get('questions', [])
    answers = {}
    for q in qs:
        if q.get('form') != 'intake': continue
        kind, opts = q['kind'], q.get('options') or []
        answers[str(q['id'])] = ([opts[0]] if kind == 'multi' else opts[0] if kind == 'choice' else 'Да' if kind == 'yesno'
                                 else (q.get('min') if q.get('min') is not None else 1) if kind == 'number' else 'демо')
    LAST_ANSWERS.clear(); LAST_ANSWERS.update(answers)
    r = await c.post('/api/profile', json={'name': 'Гостья', 'goal': 'Проверка', 'start_weight': 60, 'height': 165,
                                           'reminders': False, 'consent': True, 'answers': answers}, headers=h)
    assert r.status == 200, await r.text()


async def order_with_receipt(c, h, content=PDF):
    oid = (await (await c.post('/api/orders', json={'offer_id': 1}, headers=h)).json())['id']
    r = await c.post('/api/receipts', json={'id': oid, 'content': base64.b64encode(content).decode()}, headers=h)
    return oid, r.status


class DemoIsolationTests(unittest.IsolatedAsyncioTestCase):
    async def test_visitor_b_cannot_take_over_a_guest_by_id(self):
        """The original bug: B sent {"demo":"newcomer","guest":<A's id>} and got A's session."""
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp)
            async with TestServer(app) as srv, Visitor(srv) as a, Visitor(srv) as b:
                ha = await enter(a, 'newcomer'); await consent(a, ha)
                oid, status = await order_with_receipt(a, ha); self.assertEqual(status, 200)
                a_id = (await me(a, ha))['user']['id']
                hb = await enter(b, 'newcomer', guest=a_id)
                self.assertEqual((await me(b, hb)).get('orders', []), [], 'B must not see A\'s orders')
                r = await b.get(f'/api/receipts/{oid}', headers=hb)
                self.assertIn(r.status, (403, 404))

    async def test_wrong_or_foreign_secret_opens_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp)
            async with TestServer(app) as srv, Visitor(srv) as a, Visitor(srv) as b:
                ha = await enter(a, 'member')
                # A's bearer token without A's workspace secret: refused.
                self.assertEqual((await b.get('/api/me', headers=ha)).status, 401)
                # A made-up secret: refused, and does not create access to anything.
                b.session.cookie_jar.update_cookies({'yw_demo': 'f' * 64})
                self.assertEqual((await b.get('/api/me', headers=ha)).status, 401)
                self.assertEqual((await b.get('/api/me', headers=ORIGIN)).status, 401)
                # Login with a bogus secret starts a fresh workspace instead of reusing someone else's.
                hb = await enter(b, 'member')
                self.assertNotEqual(b.session.cookie_jar.filter_cookies(b.make_url('/')).get('yw_demo').value, 'f' * 64)
                self.assertEqual((await b.get('/api/me', headers=ha)).status, 401)
                self.assertEqual((await b.get('/api/me', headers=hb)).status, 200)

    async def test_demo_admin_sees_only_own_workspace(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp)
            async with TestServer(app) as srv, Visitor(srv) as a, Visitor(srv) as b:
                ha = await enter(a, 'newcomer'); await consent(a, ha)
                await a.post('/api/profile', json={'name': 'Секрет-А', 'goal': 'x', 'start_weight': 60, 'height': 165, 'consent': True,
                                                   'answers': LAST_ANSWERS}, headers=ha)
                oid, _ = await order_with_receipt(a, ha)
                hb = await enter(b, 'admin')
                queue = await (await b.get('/api/order-queue', headers=hb)).json()
                self.assertFalse([o for o in queue['orders'] if o['status'] == 'pending'], 'B\'s admin sees no pending receipt of A')
                staff = await (await b.get('/api/staff', headers=hb)).text()
                self.assertNotIn('Секрет-А', staff)
                self.assertIn((await b.get(f'/api/receipts/{oid}', headers=hb)).status, (403, 404))
                # A's own admin does see it: the payment path works inside one workspace.
                ha_admin = await enter(a, 'admin')
                queue_a = await (await a.get('/api/order-queue', headers=ha_admin)).json()
                self.assertIn(oid, [o['id'] for o in queue_a['orders'] if o['status'] == 'pending'])
                r = await a.post('/api/order-decision', json={'id': oid, 'action': 'approve'}, headers=ha_admin)
                self.assertEqual(r.status, 200, await r.text())
                self.assertEqual((await a.get(f'/api/receipts/{oid}', headers=ha_admin)).status, 200)

    async def test_foreign_videos_and_media_links_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp)
            async with TestServer(app) as srv, Visitor(srv) as a, Visitor(srv) as b:
                ha = await enter(a, 'member')
                form = aiohttp.FormData(); form.add_field('file', MP4, filename='v.mp4', content_type='video/mp4')
                r = await a.post('/api/video-reports', data=form, headers=ha); self.assertEqual(r.status, 200, await r.text())
                vid = (await r.json())['id']
                link = (await (await a.get(f'/api/video-reports/{vid}/link', headers=ha)).json())['url']
                self.assertEqual((await a.get(link)).status, 200)
                hb = await enter(b, 'trainer')
                self.assertIn((await b.get(f'/api/video-reports/{vid}/link', headers=hb)).status, (403, 404, 410))
                self.assertIn((await b.get(link)).status, (401, 403, 404))   # a signed link from A's workspace is useless to B

    async def test_own_session_restores_and_roles_stay_inside(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp)
            async with TestServer(app) as srv, Visitor(srv) as a:
                ha = await enter(a, 'newcomer'); await consent(a, ha)
                oid, _ = await order_with_receipt(a, ha)
                await enter(a, 'admin')                     # switch role inside the same workspace
                ha2 = await enter(a, 'newcomer')            # come back later (new tab): same participant, same order
                self.assertEqual([o['id'] for o in (await me(a, ha2))['orders']], [oid])
                self.assertEqual((await a.get('/api/me', headers=ha)).status, 200)  # the old tab's session still valid

    async def test_upload_cap_counts_receipts_and_workspace_expires(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp, demo_workspace_cap_mb=0.0005)   # ~500 bytes for the whole workspace
            async with TestServer(app) as srv, Visitor(srv) as a:
                ha = await enter(a, 'newcomer'); await consent(a, ha)
                _, first = await order_with_receipt(a, ha, b'%PDF-1.4 ' + b'x' * 300)
                self.assertEqual(first, 200)
                oid2 = (await (await a.post('/api/orders', json={'offer_id': 2}, headers=ha)).json())['id']
                r = await a.post('/api/receipts', json={'id': oid2, 'content': base64.b64encode(b'%PDF-1.4 ' + b'y' * 300).decode()}, headers=ha)
                self.assertEqual(r.status, 507, 'receipts stored in SQLite count toward the workspace limit')
                ws = app['workspaces']
                self.assertEqual(len(ws.live()), 1)
                ws.sweep(now=time.time() + 25 * 3600)       # a day later: the whole workspace is gone, receipts and drafts included
                self.assertEqual(ws.live(), [])
                self.assertFalse([p for p in ws.root.iterdir() if p.is_dir()])
                self.assertEqual((await a.get('/api/me', headers=ha)).status, 401)
                await enter(a, 'newcomer')                  # and the visitor simply starts a fresh one

    async def test_workspace_creation_is_rate_limited(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp, demo_workspaces_per_ip_hour=3)
            statuses = []
            async with TestServer(app) as srv:
                for _ in range(4):
                    async with Visitor(srv) as c:              # a new visitor each time (no cookie)
                        statuses.append((await c.post('/api/login', json={'demo': 'member'}, headers=ORIGIN)).status)
            self.assertEqual(statuses, [200, 200, 200, 429])


if __name__ == '__main__':
    unittest.main(verbosity=2)


class DemoExamplesTests(unittest.IsolatedAsyncioTestCase):
    async def test_each_workspace_gets_its_own_examples(self):
        """Extended demo: examples are seeded into every visitor's own workspace and stay there."""
        with tempfile.TemporaryDirectory() as tmp:
            app = make_app(tmp, demo_examples=True)
            async with TestServer(app) as srv, Visitor(srv) as a, Visitor(srv) as b:
                ha, hb = await enter(a, 'admin'), await enter(b, 'admin')
                qa = await (await a.get('/api/order-queue', headers=ha)).json()
                pending = [o for o in qa['orders'] if o['status'] == 'pending']
                self.assertEqual(len(pending), 1)
                r = await a.post('/api/order-decision', json={'id': pending[0]['id'], 'action': 'approve'}, headers=ha)
                self.assertEqual(r.status, 200, await r.text())
                qb = await (await b.get('/api/order-queue', headers=hb)).json()
                self.assertEqual(len([o for o in qb['orders'] if o['status'] == 'pending']), 1, 'B still has its own untouched example')
                staff = await (await b.get('/api/staff', headers=hb)).json()
                self.assertIn('Дильноза', [m['name'] for m in staff['members']])
                self.assertFalse([m for m in staff['members'] if m['free_consultations'] < 0])
