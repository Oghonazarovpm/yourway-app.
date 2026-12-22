"""Reactions, doctor schedule/bookings and manual program assignment."""
import time
import unittest
from test_product import ProductTests


class FeatureTests(ProductTests):
    # Do not re-run the inherited product tests in this module.
    test_login_required_and_no_secret_files = test_material_completion_and_expiry = None
    test_measurements_persist_and_validation = test_roles_documents_and_assignment_isolation = None
    test_grant_preserves_remaining_days = test_one_use_codes_and_revocable_session = None
    test_backup_restore = test_staff_change_invalid_target_is_atomic = None

    async def me(self, h):
        return await (await self.client.get('/api/me', headers=h)).json()

    async def test_reaction_requires_completion_and_is_removed_with_it(self):
        h = await self.auth()
        mid = next(m for m in (await self.me(h))['materials'] if m['day'] == 1)['id']
        self.assertEqual((await self.client.post('/api/reaction', json={'id': mid, 'reaction': 'plan'}, headers=h)).status, 409)
        await self.client.post('/api/complete', json={'id': mid, 'done': True}, headers=h)
        for value in ('plan', 'will'):
            self.assertEqual((await self.client.post('/api/reaction', json={'id': mid, 'reaction': value}, headers=h)).status, 200)
        self.assertEqual((await self.client.post('/api/reaction', json={'id': mid, 'reaction': 'bad'}, headers=h)).status, 400)
        self.assertEqual(next(m for m in (await self.me(h))['materials'] if m['id'] == mid)['reaction'], 'will')
        self.assertEqual((await self.client.post('/api/reaction', json={'id': mid, 'reaction': None}, headers=h)).status, 200)
        self.assertIsNone(next(m for m in (await self.me(h))['materials'] if m['id'] == mid)['reaction'])
        await self.client.post('/api/reaction', json={'id': mid, 'reaction': 'rhythm'}, headers=h)
        await self.client.post('/api/complete', json={'id': mid, 'done': False}, headers=h)
        self.assertEqual(self.db.rows('SELECT COUNT(*) n FROM reactions')[0]['n'], 0)

    async def test_booking_needs_consultation_and_slot_is_exclusive(self):
        h = await self.auth(); doctor = await self.auth('doctor')
        slots = (await self.me(h))['slots']
        self.assertTrue(slots)
        r = await self.client.post('/api/booking', json={'action': 'book', 'slot_id': slots[0]['id'], 'format': 'online'}, headers=h)
        self.assertEqual(r.status, 409)  # no paid consultation yet
        self.db.run('UPDATE account SET consultations=1 WHERE uid=1001')
        r = await self.client.post('/api/booking', json={'action': 'book', 'slot_id': slots[0]['id'], 'format': 'online'}, headers=h)
        self.assertEqual(r.status, 200); bid = (await r.json())['id']
        state = await self.me(h)
        self.assertNotIn(slots[0]['id'], [s['id'] for s in state['slots']])
        self.assertEqual(state['user']['free_consultations'], 0)
        # Second booking is refused while the only consultation is reserved.
        r = await self.client.post('/api/booking', json={'action': 'book', 'slot_id': slots[1]['id'], 'format': 'offline'}, headers=h)
        self.assertEqual(r.status, 409)
        # Another member cannot take the same slot even with a consultation.
        self.db.run('INSERT OR IGNORE INTO assignments VALUES(9003,1002)')
        self.db.run('INSERT OR REPLACE INTO account(uid,consent,consultations) VALUES(1002,1,1)')
        self.assertNotIn(slots[0]['id'], [s['id'] for s in (await self.me(await self.auth_uid(1002)))['slots']])
        # Move keeps the booking id and frees the old slot; reminder is rescheduled.
        r = await self.client.post('/api/booking', json={'action': 'move', 'id': bid, 'slot_id': slots[1]['id']}, headers=h)
        self.assertEqual(r.status, 200)
        self.assertIn(slots[0]['id'], [s['id'] for s in (await self.me(h))['slots']])
        jobs = self.db.rows("SELECT status FROM jobs WHERE key LIKE ? AND key NOT LIKE ? ORDER BY id", (f'booking:{bid}:%', '%:doctor:%'))  # member reminders; the doctor's own messages are checked in test_revision
        self.assertEqual([j['status'] for j in jobs], ['cancelled', 'pending'])
        # Doctor marks it held: balance decreases once.
        self.assertEqual((await self.client.post('/api/booking', json={'action': 'done', 'id': bid}, headers=doctor)).status, 200)
        self.assertEqual((await self.client.post('/api/booking', json={'action': 'done', 'id': bid}, headers=doctor)).status, 409)
        self.assertEqual(self.db.rows('SELECT consultations FROM account WHERE uid=1001')[0]['consultations'], 0)

    async def auth_uid(self, uid):
        return {'Authorization': 'Bearer ' + self.db.session(uid)}

    async def test_cancel_and_access_rules(self):
        h = await self.auth(); trainer = await self.auth('trainer'); doctor = await self.auth('doctor')
        self.db.run('UPDATE account SET consultations=2 WHERE uid=1001')
        sid = (await self.me(h))['slots'][0]['id']
        bid = (await (await self.client.post('/api/booking', json={'action': 'book', 'slot_id': sid, 'format': 'offline'}, headers=h)).json())['id']
        other = await self.auth_uid(1002)
        self.assertEqual((await self.client.post('/api/booking', json={'action': 'cancel', 'id': bid}, headers=other)).status, 404)
        self.assertEqual((await self.client.post('/api/slots', json={'action': 'remove', 'id': sid}, headers=doctor)).status, 409)
        self.assertEqual((await self.client.post('/api/slots', json={'action': 'add', 'starts': time.time() + 86400, 'minutes': 30}, headers=trainer)).status, 403)
        self.assertEqual((await self.client.post('/api/booking', json={'action': 'cancel', 'id': bid}, headers=h)).status, 200)
        self.assertEqual((await self.client.post('/api/booking', json={'action': 'cancel', 'id': bid}, headers=h)).status, 409)
        self.assertEqual(self.db.rows('SELECT consultations FROM account WHERE uid=1001')[0]['consultations'], 2)
        self.assertEqual((await self.client.post('/api/slots', json={'action': 'remove', 'id': sid}, headers=doctor)).status, 200)
        start = time.time() + 20 * 86400
        self.assertEqual((await self.client.post('/api/slots', json={'action': 'add', 'starts': start, 'minutes': 30}, headers=doctor)).status, 200)
        self.assertEqual((await self.client.post('/api/slots', json={'action': 'add', 'starts': start + 600, 'minutes': 30}, headers=doctor)).status, 409)
        staff = await (await self.client.get('/api/staff', headers=trainer)).json()
        self.assertEqual(staff['schedule'], [])

    async def test_manual_program_assignment(self):
        h = await self.auth(); admin = await self.auth('admin')
        new = await self.auth('newcomer')
        self.assertEqual((await self.client.post('/api/settings', json={'program_assignment': 'manual'}, headers=h)).status, 403)
        self.assertEqual((await self.client.post('/api/settings', json={'program_assignment': 'manual'}, headers=admin)).status, 200)
        self.assertTrue((await self.me(h))['user']['program_ready'])  # existing member keeps access (migration backfill)
        self.db.grant(1003, 30)
        state = await self.me(new)
        self.assertFalse(state['user']['program_ready'])
        self.assertTrue(all(m['locked'] and m['body'] == '' for m in state['materials']))
        self.assertEqual((await self.client.post('/api/member', json={'uid': 1003, 'action': 'assign', 'program': 'basic'}, headers=admin)).status, 200)
        state = await self.me(new)
        self.assertTrue(state['user']['program_ready'])
        self.assertFalse(next(m for m in state['materials'] if m['day'] == 1)['locked'])


if __name__ == '__main__':
    unittest.main(verbosity=2)


class MenuRequestTests(unittest.IsolatedAsyncioTestCase):
    async def test_menu_request_goes_to_trainer_once_a_week(self):
        import tempfile
        from pathlib import Path
        from aiohttp.test_utils import TestClient, TestServer
        from server import create_app
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp) / 'm.sqlite3', {}, demo=True)
            async with TestClient(TestServer(app)) as c:
                h = {'Authorization': 'Bearer ' + (await (await c.post('/api/login', json={'demo': 'member'})).json())['token']}
                self.assertEqual((await c.post('/api/menu-request', json={}, headers=h)).status, 200)
                self.assertEqual((await c.post('/api/menu-request', json={}, headers=h)).status, 409)
                jobs = app['db'].rows("SELECT uid FROM jobs WHERE body LIKE '%персональное меню%'")
                self.assertEqual([j['uid'] for j in jobs], [9002])
