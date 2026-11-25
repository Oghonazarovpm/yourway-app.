"""Grace period, renewal rule, streams (start date, capacity, auto-join) and stream events."""
import base64
import time
import unittest
from test_product import ProductTests

DAY = 86400


class StreamTests(ProductTests):
    test_login_required_and_no_secret_files = test_material_completion_and_expiry = None
    test_measurements_persist_and_validation = test_roles_documents_and_assignment_isolation = None
    test_grant_preserves_remaining_days = test_one_use_codes_and_revocable_session = None
    test_backup_restore = test_staff_change_invalid_target_is_atomic = None

    async def me(self, h):
        return await (await self.client.get('/api/me', headers=h)).json()

    async def pay(self, h, admin, offer=1):
        oid = (await (await self.client.post('/api/orders', json={'offer_id': offer}, headers=h)).json())['id']
        await self.client.post('/api/receipts', json={'id': oid, 'content': base64.b64encode(b'%PDF-1.4\nDEMO').decode()}, headers=h)
        self.assertEqual((await self.client.post('/api/order-decision', json={'id': oid, 'action': 'approve'}, headers=admin)).status, 200)

    async def test_grace_period_access_and_renewal_from_end_date(self):
        h = await self.auth(); admin = await self.auth('admin')
        ended = time.time() - 2 * DAY
        self.db.run('UPDATE users SET until=? WHERE id=1001', (ended,))
        self.assertFalse((await self.me(h))['user']['active'])  # grace off by default
        self.assertEqual((await self.client.post('/api/settings', json={'grace_days': 5}, headers=admin)).status, 200)
        self.assertEqual((await self.client.post('/api/settings', json={'grace_days': 40}, headers=admin)).status, 400)
        u = (await self.me(h))['user']
        self.assertTrue(u['active'] and u['in_grace']); self.assertAlmostEqual(u['grace_until'], ended + 5 * DAY, delta=1)
        mid = next(m for m in (await self.me(h))['materials'] if m['day'] == 1)['id']
        self.assertEqual((await self.client.post('/api/complete', json={'id': mid, 'done': True}, headers=h)).status, 200)
        await self.pay(h, admin)  # renewal inside grace continues from the end date: grace days are not free
        self.assertAlmostEqual(self.db.user(1001)['until'], ended + 30 * DAY, delta=1)
        # After grace: renewal counts from today and access is closed meanwhile.
        self.db.run('UPDATE users SET until=? WHERE id=1001', (time.time() - 6 * DAY,))
        self.assertFalse((await self.me(h))['user']['active'])
        self.assertEqual((await self.client.post('/api/complete', json={'id': mid, 'done': False}, headers=h)).status, 403)
        before = time.time(); await self.pay(h, admin)
        self.assertGreaterEqual(self.db.user(1001)['until'], before + 30 * DAY - 1)

    async def test_stream_start_capacity_and_events(self):
        admin = await self.auth('admin'); h = await self.auth()
        start = time.time() + 3 * DAY
        r = await self.client.post('/api/streams', json={'action': 'save', 'title': 'Декабрь', 'program': 'basic', 'starts': start, 'capacity': 1}, headers=admin)
        self.assertEqual(r.status, 200); sid = (await r.json())['id']
        self.assertEqual((await self.client.post('/api/streams', json={'action': 'save', 'title': 'x', 'program': 'нет', 'starts': start}, headers=admin)).status, 400)
        self.assertEqual((await self.client.post('/api/member', json={'uid': 1001, 'action': 'stream', 'stream': sid}, headers=admin)).status, 200)
        state = await self.me(h)
        self.assertEqual(state['user']['day'], 0); self.assertEqual(state['user']['stream']['title'], 'Декабрь')
        self.assertTrue(all(m['locked'] and m['body'] == '' for m in state['materials']))  # nothing opens before the start
        mid = state['materials'][0]['id']
        self.assertEqual((await self.client.post('/api/complete', json={'id': mid, 'done': True}, headers=h)).status, 403)
        # Capacity 1: second member is refused; capacity cannot drop below current members.
        self.assertEqual((await self.client.post('/api/member', json={'uid': 1002, 'action': 'stream', 'stream': sid}, headers=admin)).status, 409)
        # Moving the start to the past opens day 1 for the stream.
        await self.client.post('/api/streams', json={'action': 'save', 'id': sid, 'title': 'Декабрь', 'program': 'basic', 'starts': time.time() - 1, 'capacity': 1}, headers=admin)
        self.assertEqual((await self.me(h))['user']['day'], 1)
        # Events: stream event only for its members; common event for everyone; deleting cancels reminders.
        other = await self.auth_uid(1002)
        e1 = (await (await self.client.post('/api/events', json={'action': 'create', 'title': 'Эфир потока', 'starts': time.time() + DAY, 'url': 'https://example.com/live', 'stream': sid}, headers=admin)).json())['id']
        await self.client.post('/api/events', json={'action': 'create', 'title': 'Общий эфир', 'starts': time.time() + DAY}, headers=admin)
        self.assertEqual({e['title'] for e in (await self.me(h))['events']}, {'Эфир потока', 'Общий эфир'})
        self.assertEqual({e['title'] for e in (await self.me(other))['events']}, {'Общий эфир'})
        self.assertEqual(self.db.rows("SELECT COUNT(*) n FROM jobs WHERE key LIKE ? AND status='pending'", (f'event:{e1}:%',))[0]['n'], 1)
        self.assertEqual((await self.client.post('/api/events', json={'action': 'create', 'title': 'x', 'starts': time.time() + DAY, 'url': 'http://insecure'}, headers=admin)).status, 400)
        await self.client.post('/api/events', json={'action': 'delete', 'id': e1}, headers=admin)
        self.assertEqual(self.db.rows("SELECT COUNT(*) n FROM jobs WHERE key LIKE ? AND status='pending'", (f'event:{e1}:%',))[0]['n'], 0)

    async def auth_uid(self, uid):
        return {'Authorization': 'Bearer ' + self.db.session(uid)}

    async def test_auto_join_on_first_payment_only(self):
        admin = await self.auth('admin')
        full = (await (await self.client.post('/api/streams', json={'action': 'save', 'title': 'Полный', 'program': 'basic', 'starts': time.time() + DAY, 'capacity': 1, 'auto_join': True}, headers=admin)).json())['id']
        self.db.run('UPDATE users SET stream_id=? WHERE id=1002', (full,))  # occupies the only place
        nxt = (await (await self.client.post('/api/streams', json={'action': 'save', 'title': 'Следующий', 'program': 'basic', 'starts': time.time() + 8 * DAY, 'auto_join': True}, headers=admin)).json())['id']
        new = await self.auth('newcomer'); self.db.run('INSERT OR REPLACE INTO account(uid,consent) VALUES(1003,1)')
        await self.pay(new, admin)
        self.assertEqual(self.db.user(1003)['stream_id'], nxt)  # full stream skipped
        self.assertEqual((await self.me(new))['user']['day'], 0)
        member = await self.auth()  # renewal of an existing member never moves her into a stream
        await self.pay(member, admin)
        self.assertIsNone(self.db.user(1001)['stream_id'])
        await self.client.post('/api/streams', json={'action': 'close', 'id': nxt}, headers=admin)
        self.assertEqual((await self.client.post('/api/member', json={'uid': 1001, 'action': 'stream', 'stream': nxt}, headers=admin)).status, 409)

    async def test_admin_only(self):
        for role in ('member', 'trainer', 'doctor', 'partner'):
            h = await self.auth(role)
            for path, payload in (('streams', {'action': 'save'}), ('events', {'action': 'create'}), ('settings', {'grace_days': 3})):
                self.assertEqual((await self.client.post('/api/' + path, json=payload, headers=h)).status, 403)


if __name__ == '__main__':
    unittest.main(verbosity=2)
