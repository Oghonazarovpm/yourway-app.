"""Partner programme: attribution, commission accrual, hold period, payouts and access."""
import base64
import time
import unittest
from test_product import ProductTests


class PartnerTests(ProductTests):
    test_login_required_and_no_secret_files = test_material_completion_and_expiry = None
    test_measurements_persist_and_validation = test_roles_documents_and_assignment_isolation = None
    test_grant_preserves_remaining_days = test_one_use_codes_and_revocable_session = None
    test_backup_restore = test_staff_change_invalid_target_is_atomic = None

    async def pay(self, h, admin, offer):
        oid = (await (await self.client.post('/api/orders', json={'offer_id': offer}, headers=h)).json())['id']
        await self.client.post('/api/receipts', json={'id': oid, 'content': base64.b64encode(b'%PDF-1.4\nDEMO').decode()}, headers=h)
        for _ in range(2):  # repeated approval must not accrue twice
            self.assertEqual((await self.client.post('/api/order-decision', json={'id': oid, 'action': 'approve'}, headers=admin)).status, 200)
        return oid

    async def test_commission_hold_and_payout(self):
        admin = await self.auth('admin'); partner = await self.auth('partner')
        new = await self.auth('newcomer')  # demo: referred by partner 'demo'
        self.db.run('INSERT OR REPLACE INTO account(uid,consent) VALUES(1003,1)')
        await self.pay(new, admin, 1)
        rows = self.db.rows('SELECT amount,currency,payout_id FROM commissions')
        self.assertEqual([(r['amount'], r['currency']) for r in rows], [(2490, 'TJS')])  # 10% of 249.00
        data = await (await self.client.get('/api/partner', headers=partner)).json()
        self.assertEqual(data['totals'][0]['hold'], 2490)
        self.assertEqual(data['referrals'], [{'name': 'Н.', 'created': data['referrals'][0]['created'], 'paid': True}])
        self.assertTrue(data['bot_link'].endswith('?start=ref_demo'))
        # Still in hold: nothing to pay.
        self.assertEqual((await self.client.post('/api/payout', json={'partner': 9004, 'currency': 'TJS', 'reference': 'перевод №1'}, headers=admin)).status, 409)
        self.db.run('UPDATE commissions SET available_at=?', (time.time() - 1,))
        self.assertEqual((await self.client.post('/api/payout', json={'partner': 9004, 'currency': 'TJS', 'reference': 'x', 'expected': 1}, headers=admin)).status, 409)
        r = await self.client.post('/api/payout', json={'partner': 9004, 'currency': 'TJS', 'reference': 'перевод №1', 'expected': 2490}, headers=admin)
        self.assertEqual(r.status, 200); self.assertEqual((await r.json())['amount'], 2490)
        self.assertEqual((await self.client.post('/api/payout', json={'partner': 9004, 'currency': 'TJS', 'reference': 'again'}, headers=admin)).status, 409)
        totals = (await (await self.client.get('/api/partner', headers=partner)).json())['totals'][0]
        self.assertEqual((totals['hold'], totals['available'], totals['paid']), (0, 0, 2490))

    async def test_attribution_rules(self):
        self.assertFalse(self.db.attribute(1003, 'ref_demo', 'bot'))   # already attributed: first touch wins
        self.assertFalse(self.db.attribute(9004, 'ref_demo', 'bot'))   # no self-referral / staff
        self.assertFalse(self.db.attribute(1001, 'ref_nope', 'bot'))   # unknown code
        self.db.register(5555, 'Тест')
        self.assertTrue(self.db.attribute(5555, 'ref_demo', 'mini_app'))
        self.db.register(5556, 'Тест 2')
        self.db.run("INSERT INTO orders(uid,offer_id,title,kind,amount,currency,days,consultations,created,status) VALUES(5556,1,'x','subscription',1,'TJS',1,0,0,'approved')")
        self.assertFalse(self.db.attribute(5556, 'ref_demo', 'bot'))   # already a paying member
        self.db.run("DELETE FROM staff WHERE uid=9004")
        self.db.register(5557, 'Тест 3')
        self.assertFalse(self.db.attribute(5557, 'ref_demo', 'bot'))   # role removed: link inactive

    async def test_no_commission_without_terms_or_referral(self):
        admin = await self.auth('admin'); member = await self.auth()
        await self.pay(member, admin, 1)  # 1001 has no partner
        self.assertEqual(self.db.rows('SELECT COUNT(*) n FROM commissions')[0]['n'], 0)
        self.assertEqual((await self.client.post('/api/partner-settings', json={'percent': 0, 'hold_days': 0}, headers=admin)).status, 200)
        new = await self.auth('newcomer'); self.db.run('INSERT OR REPLACE INTO account(uid,consent) VALUES(1003,1)')
        await self.pay(new, admin, 2)
        self.assertEqual(self.db.rows('SELECT COUNT(*) n FROM commissions')[0]['n'], 0)

    async def test_access(self):
        partner = await self.auth('partner'); member = await self.auth(); trainer = await self.auth('trainer')
        self.assertEqual((await self.client.get('/api/partner', headers=member)).status, 403)
        self.assertEqual((await self.client.get('/api/partners', headers=partner)).status, 403)
        self.assertEqual((await self.client.get('/api/partners', headers=trainer)).status, 403)
        self.assertEqual((await self.client.get('/api/staff', headers=partner)).status, 403)
        self.assertEqual((await self.client.post('/api/payout', json={'partner': 9004, 'currency': 'TJS', 'reference': 'x'}, headers=partner)).status, 403)
        self.assertEqual((await self.client.post('/api/partner-settings', json={'percent': 90, 'hold_days': 0}, headers=await self.auth('admin'))).status, 400)
        self.assertEqual((await self.client.post('/api/partner', json={'payout_details': 'Телефон для перевода: тест'}, headers=partner)).status, 200)
        admin = await self.auth('admin')
        listed = (await (await self.client.get('/api/partners', headers=admin)).json())['partners']
        self.assertEqual(listed[0]['payout_details'], 'Телефон для перевода: тест')


if __name__ == '__main__':
    unittest.main(verbosity=2)
