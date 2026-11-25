"""Launch readiness: login limit behind a proxy, verified backups with retention and external copy, restore,
erasure on request, receipt retention, pre-launch check."""
import base64
import json
import sqlite3
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from aiohttp.test_utils import TestClient, TestServer
import launch_check
import restore
from server import create_app
from service import Service
from test_product import ProductTests

TOKEN = '123456:' + 'A' * 35  # test-only format, not a real token


class ProxyTests(unittest.IsolatedAsyncioTestCase):
    async def test_login_limit_is_per_visitor_behind_proxy(self):
        with tempfile.TemporaryDirectory() as tmp:
            for trust, expect_blocked_other in ((True, False), (False, True)):
                app = create_app(Path(tmp) / f'p{trust}.sqlite3', {'token': TOKEN, 'admin_ids': [1], 'trust_proxy': trust})
                async with TestClient(TestServer(app)) as c:
                    for _ in range(15):
                        await c.post('/api/login', json={'code': 'x'}, headers={'X-Forwarded-For': '203.0.113.5'})
                    self.assertEqual((await c.post('/api/login', json={'code': 'x'}, headers={'X-Forwarded-For': '203.0.113.5'})).status, 429)
                    other = await c.post('/api/login', json={'code': 'x'}, headers={'X-Forwarded-For': '198.51.100.7'})
                    self.assertEqual(other.status == 429, expect_blocked_other)  # without trust_proxy everyone shares 127.0.0.1
                    # A spoofed left-most value cannot dodge the limit: the proxy-appended right-most address counts.
                    if trust:
                        self.assertEqual((await c.post('/api/login', json={'code': 'x'}, headers={'X-Forwarded-For': '1.2.3.4, 203.0.113.5'})).status, 429)


class BackupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)
        self.db = Service(self.root / 'fitness.sqlite3'); self.db.seed_demo()

    def tearDown(self):
        self.db.db.close(); self.tmp.cleanup()

    def test_verified_backup_retention_external_and_status(self):
        folder, ext = self.root / 'backups', self.root / 'external'
        folder.mkdir()
        for old in ('2020-01-01', '2020-01-02'):
            (folder / f'{old}.sqlite3').write_bytes(b'old')
        (folder / 'notes.txt').write_text('keep me')
        s = self.db.backup(folder, keep_days=30, external=ext)
        self.assertTrue(s['ok'] and s['external']); self.assertGreater(s['size'], 0)
        names = sorted(p.name for p in folder.iterdir())
        self.assertEqual(names, [s['file'], 'notes.txt'])  # old copies pruned, unrelated files untouched
        self.assertTrue(Service.check_file(ext / s['file']))
        self.assertEqual(json.loads(self.db.setting('backup_last'))['file'], s['file'])
        self.assertTrue(self.db.backup(folder, external=ext)['ok'])  # same day: no duplicate, still ok
        (folder / s['file']).write_bytes(b'corrupted')                 # an existing copy is verified as well
        self.assertFalse(self.db.backup(folder)['ok'])

    def test_restore_verifies_and_keeps_current(self):
        s = self.db.backup(self.root / 'backups'); snap = self.root / 'backups' / s['file']
        self.db.run("UPDATE users SET name='После копии' WHERE id=1001"); self.db.db.close()
        target = self.root / 'fitness.sqlite3'
        bad = self.root / 'bad.sqlite3'; bad.write_bytes(b'not a database')
        self.assertEqual(restore.main([str(bad), '--db', str(target), '--yes']), 1)
        self.assertEqual(restore.main([str(snap), '--db', str(target)]), 2)  # refuses without --yes
        self.assertEqual(restore.main([str(snap), '--db', str(target), '--yes']), 0)
        self.db = Service(target)
        self.assertEqual(self.db.user(1001)['name'], 'Амина')
        kept = list(self.root.glob('fitness.before-restore-*.sqlite3'))
        self.assertEqual(len(kept), 1)
        with closing(sqlite3.connect(kept[0])) as c:
            self.assertEqual(c.execute('SELECT name FROM users WHERE id=1001').fetchone()[0], 'После копии')

    def test_receipt_retention(self):
        now = time.time()
        self.db.run("INSERT INTO orders(uid,offer_id,title,kind,amount,currency,days,consultations,created,status,decided,receipt) VALUES(1001,1,'x','subscription',1,'TJS',1,0,?, 'approved',?,?)", (now, now - 400 * 86400, b'%PDF'))
        self.db.run("INSERT INTO orders(uid,offer_id,title,kind,amount,currency,days,consultations,created,status,decided,receipt) VALUES(1001,1,'x','subscription',1,'TJS',1,0,?, 'pending',NULL,?)", (now, b'%PDF'))
        self.assertEqual(self.db.purge_receipts(0), 0)
        self.assertEqual(self.db.purge_receipts(365), 1)
        self.assertEqual([r['receipt'] is None for r in self.db.rows('SELECT receipt FROM orders ORDER BY id')], [True, False])


class EraseTests(ProductTests):
    test_login_required_and_no_secret_files = test_material_completion_and_expiry = None
    test_measurements_persist_and_validation = test_roles_documents_and_assignment_isolation = None
    test_grant_preserves_remaining_days = test_one_use_codes_and_revocable_session = None
    test_backup_restore = test_staff_change_invalid_target_is_atomic = None

    async def test_erase_member_on_request(self):
        member = await self.auth(); admin = await self.auth('admin'); doctor = await self.auth('doctor')
        await self.client.post('/api/food', json={'day': '2026-11-22', 'description': 'Тест'}, headers=member)
        await self.client.post('/api/documents', json={'uid': 1001, 'title': 'Тест', 'content': base64.b64encode(b'%PDF-1.4').decode()}, headers=doctor)
        oid = (await (await self.client.post('/api/orders', json={'offer_id': 1}, headers=member)).json())['id']
        self.db.run("INSERT INTO community VALUES(1001,'member',?,'')", (time.time(),))
        self.assertEqual((await self.client.post('/api/member', json={'uid': 1001, 'action': 'erase'}, headers=admin)).status, 400)  # needs typed confirmation
        self.assertEqual((await self.client.post('/api/member', json={'uid': 1001, 'action': 'erase', 'confirm': 'УДАЛИТЬ'}, headers=doctor)).status, 403)
        self.assertEqual((await self.client.post('/api/member', json={'uid': 9002, 'action': 'erase', 'confirm': 'УДАЛИТЬ'}, headers=admin)).status, 409)
        self.assertEqual((await self.client.post('/api/member', json={'uid': 1001, 'action': 'erase', 'confirm': 'УДАЛИТЬ'}, headers=admin)).status, 200)
        for table in ('measurements', 'food_entries', 'documents', 'answers', 'sessions'):
            self.assertEqual(self.db.rows(f'SELECT COUNT(*) n FROM {table} WHERE uid=1001')[0]['n'], 0, table)
        u = self.db.user(1001); self.assertEqual((u['name'], u['goal'], u['reminders']), ('Данные удалены', '', 0))
        self.assertEqual(self.db.rows('SELECT COUNT(*) n FROM orders WHERE id=?', (oid,))[0]['n'], 1)  # accounting kept
        self.assertEqual(self.db.rows('SELECT status FROM community WHERE uid=1001')[0]['status'], 'remove_requested')
        self.assertEqual((await self.client.get('/api/me', headers=member)).status, 401)  # signed out everywhere


class LaunchCheckTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def run_check(self, cfg, seed=None):
        (self.root / 'config.json').write_text(json.dumps(cfg), encoding='utf-8')
        db_path = self.root / 'fitness.sqlite3'
        if seed:
            db = Service(db_path); seed(db); db.db.close()
        return {t: lvl for lvl, t, _ in launch_check.check(self.root / 'config.json', db_path)}

    def test_example_config_and_demo_db_are_blockers(self):
        cfg = json.loads((Path(launch_check.ROOT) / 'config.example.json').read_text(encoding='utf-8'))
        r = self.run_check(cfg, seed=lambda db: db.seed_demo())
        for title in ('Токен бота не заполнен или в неверном формате', 'admin_ids не заполнены', 'public_url не задан',
                      'Нет текста политики обработки данных', 'Нет реквизитов для оплаты', 'В рабочей базе демонстрационные данные'):
            self.assertEqual(r.get(title), 'fail', title)
        self.assertNotIn(TOKEN, json.dumps(r))

    def test_ready_production_config_passes(self):
        def seed(db):
            db.run("INSERT INTO offers(title,kind,amount,currency,days,active) VALUES('Месяц','subscription',100,'TJS',30,1)")
            db.run("INSERT INTO materials(program,day,title,kind) VALUES('basic',1,'Старт','Тренировка')")
            db.backup(self.root / 'backups')
        cfg = {'token': TOKEN, 'admin_ids': [42], 'bot_username': 'yourway_bot', 'public_url': 'https://app.yourway.tj',
               'privacy_text': 'П' * 250, 'payment_instructions': 'Перевод на карту, в комментарии — номер заявки', 'trust_proxy': True,
               'backup_dir': str(self.root / 'external')}
        r = self.run_check(cfg, seed)
        self.assertFalse([t for t, lvl in r.items() if lvl == 'fail'], r)
        self.assertEqual(r.get('Резервная копия свежая и проверенная'), 'ok')
        self.assertEqual(launch_check.main(['--config', str(self.root / 'config.json'), '--db', str(self.root / 'fitness.sqlite3')]), 0)


if __name__ == '__main__':
    unittest.main(verbosity=2)
