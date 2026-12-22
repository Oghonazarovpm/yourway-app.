"""Client revision 12.2026: one data source for the bot and the app, consents, self-service deletion, consultations."""
import base64
import json
import tempfile
import time
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from server import create_app
from service import Service


def fresh(tmp):
    s = Service(Path(tmp) / 'x.sqlite3'); s.seed_demo(); return s


class BotUnifiedTests(unittest.TestCase):
    def test_bot_and_app_share_lessons_and_marks(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = fresh(tmp)
            today = s.today_materials(1001)
            self.assertTrue(today and all(m['day'] == s.day(1001) for m in today))
            for m in today: s.finish(1001, m['id'])                          # «✅ Выполнено» in the bot
            done = {r['material_id'] for r in s.rows('SELECT material_id FROM finished WHERE uid=1001')}
            self.assertTrue({m['id'] for m in today} <= done)                 # the app reads the same table
            self.assertEqual(s.finish(1001, today[0]['id']), 0)               # no double marks
            d, total = s.program_progress(1001); self.assertEqual((d, total), (len(today), 7))
            self.assertFalse(s.today_materials(1003))                         # no access → nothing, like the app
            s.db.close()

    def test_assign_program_needs_materials_and_keeps_marks(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = fresh(tmp)
            with self.assertRaises(ValueError): s.assign_program(1001, 'nothing_here')
            s.finish(1001, 1); s.assign_program(1001, 'basic')
            self.assertEqual(s.user(1001)['program'], 'basic'); self.assertTrue(s.user(1001)['assigned'])
            self.assertTrue(s.rows('SELECT 1 FROM finished WHERE uid=1001 AND material_id=1'))
            s.db.close()

    def test_legacy_migration_is_reversible_and_keeps_old_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = fresh(tmp)
            s.run("INSERT INTO lessons VALUES('old',1,'Старый урок\nТекст')"); s.run("INSERT INTO lessons VALUES('basic',1,'дубль')")
            s.run("INSERT INTO completed VALUES(1001,'old',1,?)", (time.time(),))
            s.run("INSERT INTO reports(uid,file_id,title) VALUES(1001,'tg-file','Старое заключение')")
            moved = s.migrate_legacy()
            self.assertEqual(moved, 2)                                       # one lesson (basic day 1 already exists) + one mark
            mid = s.rows("SELECT id,title FROM materials WHERE program='old'")[0]
            self.assertEqual(mid['title'], 'Старый урок')
            self.assertTrue(s.rows('SELECT 1 FROM finished WHERE uid=1001 AND material_id=?', (mid['id'],)))
            self.assertEqual(s.migrate_legacy(), 0)                           # idempotent
            self.assertEqual(s.rows('SELECT COUNT(*) n FROM lessons')[0]['n'], 2)    # old tables untouched
            s.rollback_legacy()
            self.assertFalse(s.rows("SELECT 1 FROM materials WHERE program='old'"))
            self.assertTrue(s.rows("SELECT 1 FROM materials WHERE program='basic' AND day=1"))  # app data kept
            self.assertEqual(s.rows('SELECT COUNT(*) n FROM completed')[0]['n'], 1)
            s.db.close()

    def test_bot_code_uses_app_tables(self):
        src = (Path(__file__).parent / 'bot.py').read_text(encoding='utf-8')
        for old in ('FROM lessons', 'INTO lessons', 'FROM completed', 'INTO completed', 'INTO reports'):
            self.assertNotIn(old, src)
        for new in ('today_materials', 'db.finish', 'program_progress', 'FROM documents', 'assign_program'):
            self.assertIn(new, src)


class ApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app(Path(self.tmp.name) / 'a.sqlite3', {'admin_ids': [9001]}, demo=True)
        self.c = TestClient(TestServer(self.app)); await self.c.start_server(); self.db = self.app['db']

    async def asyncTearDown(self):
        await self.c.close(); self.tmp.cleanup()

    async def as_role(self, role):
        r = await self.c.post('/api/login', json={'demo': role})
        return {'Authorization': 'Bearer ' + (await r.json())['token']}

    async def test_one_consultation_cannot_be_booked_twice_after_start(self):
        h = await self.as_role('member')
        self.db.run('UPDATE account SET consultations=1 WHERE uid=1001')
        slots = [r['id'] for r in self.db.rows('SELECT id FROM slots ORDER BY starts')]
        r = await self.c.post('/api/booking', json={'action': 'book', 'slot_id': slots[0], 'format': 'online'}, headers=h)
        self.assertEqual(r.status, 200, await r.text())
        self.db.run('UPDATE slots SET starts=? WHERE id=?', (time.time() - 600, slots[0]))  # the time has come, not closed yet
        r = await self.c.post('/api/booking', json={'action': 'book', 'slot_id': slots[1], 'format': 'online'}, headers=h)
        self.assertEqual(r.status, 409)
        self.assertEqual(self.db.free_consultations(1001), 0)

    async def test_medical_consent_view_revoke_and_effects(self):
        h = await self.as_role('member')
        me = await (await self.c.get('/api/me', headers=h)).json()
        self.assertIn('medical', me['user']['consents'])
        self.db.run("INSERT INTO documents(uid,author,title,filename,created,content) VALUES(1001,9003,'Заключение','r.pdf',?,?)", (time.time(), b'%PDF-1.4'))
        did = self.db.rows('SELECT id FROM documents')[0]['id']
        hd = await self.as_role('doctor')
        self.assertEqual((await self.c.get(f'/api/documents/{did}', headers=hd)).status, 200)
        h = await self.as_role('member')
        r = await self.c.post('/api/consent', json={'kind': 'medical', 'granted': False}, headers=h); self.assertEqual(r.status, 200)
        self.assertEqual((await self.c.post('/api/checkin', json={'energy': 3, 'mood': 3}, headers=h)).status, 409)
        self.assertEqual((await self.c.post('/api/booking', json={'action': 'book', 'slot_id': 1, 'format': 'online'}, headers=h)).status, 409)
        self.assertEqual((await self.c.get(f'/api/documents/{did}', headers=h)).status, 200)      # her own document stays hers
        hd = await self.as_role('doctor')
        self.assertEqual((await self.c.get(f'/api/documents/{did}', headers=hd)).status, 403)     # the doctor loses access
        staff = await (await self.c.get('/api/staff', headers=hd)).json()
        amina = next(m for m in staff['members'] if m['id'] == 1001)
        self.assertEqual((amina['documents'], amina['last_checkin'], amina['medical_consent']), ([], None, False))
        h = await self.as_role('member')
        self.assertEqual((await self.c.post('/api/consent', json={'kind': 'medical', 'granted': True}, headers=h)).status, 200)
        self.assertTrue(self.db.consent(1001, 'medical'))
        r = await self.c.post('/api/consent', json={'kind': 'personal', 'granted': False}, headers=h)
        self.assertEqual(r.status, 200)
        self.assertEqual((await self.c.post('/api/food', json={'description': 'x'}, headers=h)).status, 409)

    async def test_member_deletes_own_account_including_legacy_tables(self):
        self.db.run("INSERT INTO completed VALUES(1001,'basic',1,?)", (time.time(),))
        self.db.run("INSERT INTO reports(uid,file_id,title) VALUES(1001,'tg','x')")
        h = await self.as_role('member')
        self.assertEqual((await self.c.post('/api/account-delete', json={'confirm': 'удалить'}, headers=h)).status, 400)
        self.assertEqual((await self.c.post('/api/account-delete', json={'confirm': 'УДАЛИТЬ'}, headers=h)).status, 200)
        for t in ('completed', 'reports', 'consents', 'measurements', 'finished'):
            self.assertFalse(self.db.rows(f'SELECT 1 FROM {t} WHERE uid=1001'), t)
        self.assertEqual((await self.c.get('/api/me', headers=h)).status, 401)                 # logged out everywhere
        ha = await self.as_role('admin')
        self.assertEqual((await self.c.post('/api/account-delete', json={'confirm': 'УДАЛИТЬ'}, headers=ha)).status, 409)


if __name__ == '__main__':
    unittest.main(verbosity=2)


PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64


class FakeAI:
    """Stands in for Claude in tests only. The real provider is never called here."""
    def __init__(self):
        self.calls = []

    async def analyze_food(self, text=None, image=None):
        self.calls.append(('food', text, bool(image)))
        if text == 'суп':
            return {'status': 'needs_clarification', 'items': [{'name': 'Суп', 'grams': 300, 'grams_known': False, 'calories': 150,
                    'protein': 6, 'fat': 5, 'carbs': 18, 'confidence': 'low'}], 'questions': ['Сколько примерно было супа?'], 'note': ''}
        return {'status': 'ok', 'items': [
            {'name': 'Яйцо куриное', 'grams': 110, 'grams_known': True, 'calories': 157, 'protein': 14, 'fat': 11, 'carbs': 1, 'confidence': 'high'},
            {'name': 'Авокадо', 'grams': 80, 'grams_known': True, 'calories': 128, 'protein': 2, 'fat': 12, 'carbs': 7, 'confidence': 'medium'}],
            'questions': [], 'note': ''}

    async def read_steps(self, image):
        self.calls.append(('steps',))
        return {'status': 'ok', 'steps': 8432, 'date': '2026-12-20', 'source_app': 'Apple Health', 'note': ''}

    async def make_menu(self, profile, days):
        self.calls.append(('menu', profile, days))
        meal = lambda m, n: {'meal': m, 'name': n, 'ingredients': [{'name': 'Гречка', 'grams': 60}, {'name': 'Курица', 'grams': 120}],
                             'method': 'Отварить.', 'calories': 420, 'protein': 35, 'fat': 8, 'carbs': 45}
        return {'days': [{'day': d + 1, 'meals': [meal('breakfast', 'Овсянка'), meal('lunch', 'Гречка с курицей'), meal('dinner', 'Рыба с овощами')]}
                         for d in range(days)], 'shopping_list': [], 'note': ''}

    async def replace_meal(self, profile, meal, avoid):
        return {'meal': 'lunch', 'name': 'Булгур с индейкой', 'ingredients': [{'name': 'Булгур', 'grams': 60}], 'method': 'Сварить.',
                'calories': 410, 'protein': 30, 'fat': 9, 'carbs': 50}


class RevisionApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.app = create_app(Path(self.tmp.name) / 'a.sqlite3', {'admin_ids': [9001]}, demo=True)
        self.ai = self.app['ai'] = FakeAI()
        self.c = TestClient(TestServer(self.app)); await self.c.start_server(); self.db = self.app['db']

    async def asyncTearDown(self):
        await self.c.close(); self.tmp.cleanup()

    async def as_role(self, role):
        r = await self.c.post('/api/login', json={'demo': role})
        return {'Authorization': 'Bearer ' + (await r.json())['token']}

    async def test_ai_unavailable_is_said_plainly(self):
        self.app['ai'] = None  # (server already started: the endpoint reads the provider per request)
        h = await self.as_role('member')
        r = await self.c.post('/api/food/analyze', json={'text': 'два яйца'}, headers=h)
        self.assertEqual(r.status, 503); self.assertIn('ИИ пока не подключён', (await r.json())['error'])
        me = await (await self.c.get('/api/me', headers=h)).json()
        self.assertFalse(me['ai_available'])

    async def test_text_and_photo_drafts_then_save_edit_repeat_delete(self):
        h = await self.as_role('member')
        draft = await (await self.c.post('/api/food/analyze', json={'text': 'Сегодня съела два яйца и авокадо'}, headers=h)).json()
        self.assertEqual((draft['totals']['calories'], draft['approximate'], draft['needs_clarification']), (285, True, False))
        self.assertFalse(self.db.rows('SELECT 1 FROM food_entries WHERE uid=1001 AND source<>?', ('manual',)))   # nothing saved yet
        unclear = await (await self.c.post('/api/food/analyze', json={'text': 'суп'}, headers=h)).json()
        self.assertTrue(unclear['needs_clarification']); self.assertTrue(unclear['questions'])
        photo = await (await self.c.post('/api/food/analyze', json={'image': base64.b64encode(PNG).decode()}, headers=h)).json()
        self.assertEqual(photo['source'], 'ai_photo')
        items = draft['items']; items[1]['grams'] = 40; items[1]['calories'] = 64           # the member corrects before saving
        r = await self.c.post('/api/food/entry', json={'meal': 'breakfast', 'day': '2026-12-22', 'items': items, 'source': 'ai_text'}, headers=h)
        eid = (await r.json())['id']
        row = self.db.rows('SELECT * FROM food_entries WHERE id=?', (eid,))[0]
        self.assertEqual((row['calories'], row['meal'], row['approximate']), (221, 'breakfast', 1))  # totals computed by the server
        r = await self.c.post('/api/food/entry', json={'action': 'update', 'id': eid, 'meal': 'snack', 'day': '2026-12-22', 'items': items}, headers=h)
        self.assertEqual(self.db.rows('SELECT meal FROM food_entries WHERE id=?', (eid,))[0]['meal'], 'snack')
        r = await self.c.post('/api/food/entry', json={'action': 'repeat', 'id': eid, 'day': '2026-12-23', 'meal': 'lunch'}, headers=h)
        self.assertEqual(self.db.rows('SELECT COUNT(*) n FROM food_entries WHERE uid=1001 AND description=?', (row['description'],))[0]['n'], 2)
        self.assertEqual((await self.c.post('/api/food/entry', json={'action': 'delete', 'id': eid}, headers=h)).status, 200)
        bad = await self.c.post('/api/food/entry', json={'meal': 'brunch', 'day': '2026-12-22', 'description': 'x'}, headers=h)
        self.assertEqual(bad.status, 400)
        bad = await self.c.post('/api/food/analyze', json={'image': base64.b64encode(b'GIF89a').decode()}, headers=h)
        self.assertEqual(bad.status, 400)

    async def test_menu_needs_specialist_norm_then_generate_replace_add_to_diary(self):
        h = await self.as_role('member')
        r = await self.c.post('/api/menu', json={'action': 'generate', 'days': 1}, headers=h)
        self.assertEqual(r.status, 409)                                                     # no norm from a specialist → no menu
        self.assertFalse([c for c in self.ai.calls if c[0] == 'menu'])
        await self.c.post('/api/food/prefs', json={'birth_year': 1990, 'activity': 'moderate', 'allergies': 'орехи', 'dislikes': 'печень'}, headers=h)
        ht = await self.as_role('trainer')
        r = await self.c.post('/api/nutrition-targets', json={'uid': 1001, 'calories': 1800, 'protein': 100, 'fat': 60, 'carbs': 200,
                                                              'restrictions': 'без сахара'}, headers=ht)
        self.assertEqual(r.status, 200, await r.text())
        h = await self.as_role('member')
        r = await self.c.post('/api/menu', json={'action': 'generate', 'days': 7}, headers=h); self.assertEqual(r.status, 200, await r.text())
        profile = [c for c in self.ai.calls if c[0] == 'menu'][0][1]
        self.assertEqual((profile['specialist_norm_per_day']['calories'], profile['allergies'], profile['specialist_restrictions']), (1800, 'орехи', 'без сахара'))
        me = await (await self.c.get('/api/me', headers=h)).json()
        menu = me['menu']; self.assertEqual(len(menu['plan']['days']), 7)
        self.assertEqual(menu['plan']['shopping_list'][0]['name'], 'Гречка')                  # built from ingredients when not given
        mid = menu['id']
        r = await self.c.post('/api/menu', json={'action': 'replace', 'id': mid, 'menu_day': 1, 'index': 1}, headers=h)
        self.assertEqual((await r.json())['meal']['name'], 'Булгур с индейкой')
        r = await self.c.post('/api/menu', json={'action': 'to_diary', 'id': mid, 'menu_day': 1, 'index': 0}, headers=h)
        self.assertEqual(r.status, 400)                                                     # needs the diary date
        r = await self.c.post('/api/menu', json={'action': 'to_diary', 'id': mid, 'menu_day': 1, 'index': 0, 'day': '2026-12-22'}, headers=h)
        self.assertEqual(r.status, 200, await r.text())
        row = self.db.rows("SELECT * FROM food_entries WHERE source='menu' AND uid=1001")[0]
        self.assertEqual((row['meal'], row['calories'], row['approximate']), ('breakfast', 420, 1))
        # Specialist writes a menu by hand for the member.
        hd = await self.as_role('trainer')
        plan = {'days': [{'meals': [{'meal': 'dinner', 'name': 'Творог', 'ingredients': [{'name': 'Творог 5%', 'grams': 200}], 'method': '',
                                     'calories': 240, 'protein': 34, 'fat': 10, 'carbs': 6}]}]}
        r = await self.c.post('/api/menu', json={'action': 'save', 'uid': 1001, 'days': 1, 'plan': plan}, headers=hd)
        self.assertEqual(r.status, 200, await r.text())
        h = await self.as_role('member')
        me = await (await self.c.get('/api/me', headers=h)).json()
        self.assertEqual((me['menu']['source'], me['menu']['plan']['days'][0]['meals'][0]['name']), ('specialist', 'Творог'))
        hp = await self.as_role('partner')
        self.assertEqual((await self.c.post('/api/nutrition-targets', json={'uid': 1001, 'calories': 1, 'protein': 1, 'fat': 1, 'carbs': 1}, headers=hp)).status, 403)

    async def test_steps_screenshot_confirm_no_double_count_and_goal(self):
        h = await self.as_role('member')
        img = base64.b64encode(PNG).decode()
        draft = await (await self.c.post('/api/steps/analyze', json={'image': img}, headers=h)).json()
        self.assertEqual((draft['steps'], draft['day']), (8432, '2026-12-20'))
        self.assertFalse(self.db.rows("SELECT 1 FROM activity WHERE uid=1001 AND day='2026-12-20'"))      # confirm first
        r = await self.c.post('/api/steps', json={'day': '2026-12-20', 'steps': 8400, 'proof': draft['proof']}, headers=h)
        self.assertEqual(r.status, 200)
        self.assertEqual((await self.c.post('/api/steps/analyze', json={'image': img}, headers=h)).status, 409)     # same screenshot again
        self.assertEqual((await self.c.post('/api/steps', json={'day': '2026-12-20', 'steps': 8400, 'proof': draft['proof']}, headers=h)).status, 409)
        await self.c.post('/api/steps', json={'day': '2026-12-20', 'steps': 9000}, headers=h)                     # manual correction replaces
        self.assertEqual(self.db.rows("SELECT steps FROM activity WHERE uid=1001 AND day='2026-12-20'")[0]['steps'], 9000)
        self.assertEqual((await self.c.post('/api/step-goal', json={'steps': 8000}, headers=h)).status, 200)
        r = await (await self.c.post('/api/steps', json={'day': '2026-12-21', 'steps': 8100}, headers=h)).json()
        self.assertTrue(r['goal_reached'])
        self.assertEqual((await self.c.post('/api/steps', json={'day': '2099-01-01', 'steps': 1}, headers=h)).status, 400)

    async def test_live_event_states_links_and_notifications(self):
        ha = await self.as_role('admin'); now = time.time()
        bad = await self.c.post('/api/live', json={'action': 'create', 'title': 'x', 'starts': now + 7200, 'minutes': 60, 'url': 'http://x'}, headers=ha)
        self.assertEqual(bad.status, 400)
        eid = (await (await self.c.post('/api/live', json={'action': 'create', 'title': 'Растяжка вместе', 'description': 'Коврик и вода',
                                                           'starts': now + 7200, 'minutes': 60, 'url': 'https://meet.example/x'}, headers=ha)).json())['id']
        state = lambda: next(e for e in self.app['me_extra'](1001, {'stream_id': None, 'active': True})['live'] if e['id'] == eid)
        self.assertEqual(state()['state'], 'scheduled')
        self.db.run('UPDATE events SET starts=? WHERE id=?', (now + 1800, eid)); self.assertEqual(state()['state'], 'soon')
        self.db.plan_reminders(now)
        self.assertTrue(self.db.rows("SELECT 1 FROM jobs WHERE uid=1001 AND key=?", (f'event:{eid}:1h:{int(now + 1800)}:1001',)))
        self.assertEqual(self.db.plan_reminders(now), 0)                                       # no duplicates on a second run
        self.db.run('UPDATE events SET starts=? WHERE id=?', (now - 600, eid)); self.assertEqual(state()['state'], 'live')
        self.db.run('UPDATE events SET starts=? WHERE id=?', (now - 7200, eid)); self.assertEqual(state()['state'], 'ended')
        await self.c.post('/api/live', json={'action': 'update', 'id': eid, 'title': 'Растяжка вместе', 'starts': now - 7200, 'minutes': 60,
                                             'url': 'https://meet.example/x', 'recording_url': 'https://video.example/rec'}, headers=ha)
        s = state(); self.assertEqual((s['state'], s['recording_url'], s['url']), ('recording', 'https://video.example/rec', ''))
        self.assertTrue(self.db.rows("SELECT 1 FROM jobs WHERE uid=1001 AND key=?", (f'event:{eid}:recording:1001',)))
        await self.c.post('/api/live', json={'action': 'cancel', 'id': eid}, headers=ha); self.assertEqual(state()['state'], 'cancelled')
        locked = self.app['me_extra'](1001, {'stream_id': None, 'active': False})['live']
        self.assertFalse([e for e in locked if e['url'] or e['recording_url']])                # no links without access

    async def test_payment_decisions_and_booking_reach_both_sides_once(self):
        hm = await self.as_role('member')
        oid = (await (await self.c.post('/api/orders', json={'offer_id': 1}, headers=hm)).json())['id']
        await self.c.post('/api/receipts', json={'id': oid, 'content': base64.b64encode(b'%PDF-1.4').decode()}, headers=hm)
        ha = await self.as_role('admin')
        await self.c.post('/api/order-decision', json={'id': oid, 'action': 'reject', 'note': 'Не видно суммы.'}, headers=ha)
        self.assertTrue(self.db.rows("SELECT 1 FROM jobs WHERE uid=1001 AND body LIKE '%вернули на исправление%'"))
        await self.c.post('/api/receipts', json={'id': oid, 'content': base64.b64encode(b'%PDF-1.4 v2').decode()}, headers=hm)
        await self.c.post('/api/order-decision', json={'id': oid, 'action': 'approve'}, headers=ha)
        await self.c.post('/api/order-decision', json={'id': oid, 'action': 'approve'}, headers=ha)
        self.assertEqual(self.db.rows("SELECT COUNT(*) n FROM jobs WHERE key=?", (f'order:{oid}:approved',))[0]['n'], 1)
        self.db.run('UPDATE account SET consultations=1 WHERE uid=1001')
        slot = self.db.rows('SELECT id FROM slots ORDER BY starts')[0]['id']
        bid = (await (await self.c.post('/api/booking', json={'action': 'book', 'slot_id': slot, 'format': 'online'}, headers=hm)).json())['id']
        self.assertTrue(self.db.rows("SELECT 1 FROM jobs WHERE uid=9003 AND key=?", (f'booking:{bid}:doctor:new',)))
        self.db.run('UPDATE slots SET starts=? WHERE id=?', (time.time() + 3600, slot))
        self.db.plan_reminders()
        self.assertEqual({r['uid'] for r in self.db.rows("SELECT uid FROM jobs WHERE key LIKE ?", (f'booking:{bid}:2h:%',))}, {1001, 9003})

    async def test_lesson_and_survey_reminders(self):
        from datetime import datetime
        from service import LOCAL_TZ
        evening = datetime.now(LOCAL_TZ).replace(hour=20, minute=0).timestamp()
        self.db.run("UPDATE materials SET kind='Тренировка' WHERE day=5")
        self.db.run('UPDATE users SET started=? WHERE id=1001', (evening - 4 * 86400 - 3600,))
        self.db.run('DELETE FROM checkins WHERE uid=1001')
        self.db.run('UPDATE users SET started=? WHERE id=1001', (evening - 34 * 86400,))
        self.db.run('UPDATE users SET until=? WHERE id=1001', (evening + 86400 * 30,))
        self.db.plan_reminders(evening)
        keys = {r['key'] for r in self.db.rows('SELECT key FROM jobs WHERE uid=1001')}
        self.assertTrue(any(k.startswith('survey:1001:') for k in keys))
        made = self.db.plan_reminders(evening); self.assertEqual(made, 0)


class StabilityTests(unittest.TestCase):
    def test_run_product_exit_codes(self):
        import run_product
        async def ok(): return None
        async def bad_config(): raise ValueError('Заполните token')
        async def crash(): raise RuntimeError('network')
        self.assertEqual(run_product.run(ok), 0)
        self.assertEqual(run_product.run(bad_config), 1)
        self.assertEqual(run_product.run(crash), 2)

    def test_full_backup_with_files_and_verified_trial_restore(self):
        import json as _json
        import restore
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp); s = Service(tmp / 'fitness.sqlite3'); s.seed_demo()
            up = tmp / 'uploads'; (up / 'video').mkdir(parents=True); (up / 'lessons').mkdir()
            (up / 'video' / 'a1').write_bytes(b'video-report' * 1000); (up / 'lessons' / 'b2').write_bytes(b'lesson' * 5000)
            (up / 'video' / 'x.part').write_bytes(b'in flight')                         # unfinished uploads are not backed up
            st = s.backup(tmp / 'backups', uploads=up)
            self.assertTrue(st['ok'], st); self.assertEqual(st['files'], 2)
            day = st['file'][:10]
            self.assertEqual(Service.verify_files(tmp / 'backups', day), [])
            self.assertEqual(restore.check(tmp / 'backups' / st['file']), [])       # trial restore into a throwaway folder
            # The real restore puts DB and files back; the current folder is kept aside.
            (up / 'video' / 'a1').write_bytes(b'damaged')
            s.db.close()
            code = restore.main([str(tmp / 'backups' / st['file']), '--db', str(tmp / 'restored.sqlite3'), '--uploads', str(up), '--yes'])
            self.assertEqual(code, 0)
            self.assertEqual((up / 'video' / 'a1').read_bytes(), b'video-report' * 1000)
            self.assertTrue(list(tmp.glob('uploads.before-restore-*')))
            # A broken blob is detected before anything is replaced.
            blob = next((tmp / 'backups' / 'files').iterdir()); blob.write_bytes(b'bitrot')
            self.assertTrue(Service.verify_files(tmp / 'backups', day))
            self.assertEqual(restore.main([str(tmp / 'backups' / st['file']), '--db', str(tmp / 'r2.sqlite3'), '--uploads', str(tmp / 'u2'), '--yes']), 1)
            self.assertFalse((tmp / 'r2.sqlite3').exists())


class PlayerAccessTests(unittest.IsolatedAsyncioTestCase):
    async def test_lesson_media_stops_when_access_ends_and_link_is_personal(self):
        with tempfile.TemporaryDirectory() as tmp:
            app = create_app(Path(tmp) / 'p.sqlite3', {'admin_ids': [9001]}, demo=True)
            async with TestClient(TestServer(app)) as c:
                db = app['db']
                (Path(tmp) / 'uploads' / 'lessons').mkdir(parents=True)
                (Path(tmp) / 'uploads' / 'lessons' / 'clip').write_bytes(b'\x1aE\xdf\xa3' + b'\x00' * 5000)
                db.run("UPDATE materials SET video_file='clip',video_mime='video/webm',video_size=5004,video_duration=1800 WHERE day=2")
                h = {'Authorization': 'Bearer ' + (await (await c.post('/api/login', json={'demo': 'member'})).json())['token']}
                link = (await (await c.get('/api/materials/2/video-link', headers=h)).json())['url']
                self.assertEqual((await c.get(link, headers={'Range': 'bytes=4000-'})).status, 206)       # seek works
                forged = link.replace('u=1001', 'u=1002')
                self.assertEqual((await c.get(forged)).status, 403)                                      # not someone else's
                db.run('UPDATE users SET until=? WHERE id=1001', (time.time() - 86400 * 30,))
                self.assertEqual((await c.get(link, headers={'Range': 'bytes=0-'})).status, 403)        # access ended → stops


class ClaudeProviderTests(unittest.IsolatedAsyncioTestCase):
    """The real provider's request, with the network call replaced: model, image block, JSON schema, fallback, refusals."""
    async def asyncSetUp(self):
        try:
            import anthropic  # noqa: F401
        except ImportError:
            self.skipTest('anthropic SDK not installed in this interpreter')
        import ai, anthropic
        from aiohttp import web
        self.ai, self.sent = ai, []
        self.text, self.stop, self.status = '{}', 'end_turn', 200

        async def messages(req):                                  # a local stand-in for the API, speaking its SSE format
            self.sent.append((await req.json(), req.headers.get('anthropic-beta', '')))
            if self.status != 200:
                return web.json_response({'type': 'error', 'error': {'type': 'x', 'message': 'x'}}, status=self.status)
            r = web.StreamResponse(headers={'Content-Type': 'text/event-stream'}); await r.prepare(req)
            for ev in ({'type': 'message_start', 'message': {'id': 'm', 'type': 'message', 'role': 'assistant', 'model': 'claude-opus-5-5', 'content': [],
                                                            'stop_reason': None, 'stop_sequence': None, 'usage': {'input_tokens': 1, 'output_tokens': 1}}},
                       {'type': 'content_block_start', 'index': 0, 'content_block': {'type': 'text', 'text': ''}},
                       {'type': 'content_block_delta', 'index': 0, 'delta': {'type': 'text_delta', 'text': self.text}},
                       {'type': 'content_block_stop', 'index': 0},
                       {'type': 'message_delta', 'delta': {'stop_reason': self.stop, 'stop_sequence': None}, 'usage': {'output_tokens': 5}},
                       {'type': 'message_stop'}):
                await r.write(f"event: {ev['type']}\ndata: {json.dumps(ev)}\n\n".encode())
            return r
        app = web.Application(); app.router.add_post('/v1/messages', messages)
        self.srv = TestServer(app); await self.srv.start_server()
        self.p = ai.ClaudeProvider('test-key')
        self.p.client = anthropic.AsyncAnthropic(api_key='test-key', base_url=str(self.srv.make_url('')).rstrip('/'), max_retries=0)

    async def asyncTearDown(self):
        if hasattr(self, 'srv'): await self.srv.close()

    async def test_request_shape_week_menu_and_failures(self):
        self.text = json.dumps({'status': 'ok', 'steps': 7000, 'date': '2026-12-20', 'source_app': 'Health', 'note': ''})
        self.assertEqual((await self.p.read_steps((PNG, 'image/png')))['steps'], 7000)
        body, beta = self.sent[0]
        self.assertEqual((body['model'], body['output_config']['format']['type'], body['fallbacks']), ('claude-opus-5-5', 'json_schema', 'default'))
        self.assertIn('server-side-fallback-2026-07-01', beta)
        self.assertEqual(body['messages'][0]['content'][0]['source']['media_type'], 'image/png')
        self.text = json.dumps({'days': [], 'shopping_list': [], 'note': ''})
        self.assertEqual((await self.p.make_menu({'goal': 'x'}, 7))['days'], [])          # a week: long answers must be streamed
        for stop, text in (('refusal', ''), ('max_tokens', '{"days": ['), ('end_turn', 'not json')):
            self.stop, self.text = stop, text
            with self.assertRaises(self.ai.AIUnavailable): await self.p.analyze_food('яблоко')
        for status in (401, 429, 500):                                                     # bad key, overload, outage → a plain message
            self.status = status
            with self.assertRaises(self.ai.AIUnavailable): await self.p.analyze_food('яблоко')

    def test_no_key_means_no_provider(self):
        import os
        old = os.environ.pop('ANTHROPIC_API_KEY', None)
        try:
            self.assertIsNone(self.ai.provider_from_config({}))
            self.assertIsNotNone(self.ai.provider_from_config({'anthropic_api_key': 'k'}))
            self.assertIsNone(self.ai.provider_from_config({'anthropic_api_key': 'k', 'ai_enabled': False}))
        finally:
            if old is not None: os.environ['ANTHROPIC_API_KEY'] = old


class GapTests(RevisionApiTests):
    """Only the gaps found when checking the revision against the brief (the inherited tests are not repeated)."""
    async def test_old_and_new_event_forms_give_one_reminder_and_moves_cancel_it(self):
        ha = await self.as_role('admin'); now = time.time()
        eid = (await (await self.c.post('/api/events', json={'action': 'create', 'title': 'Старый эфир', 'starts': int(now + 1800), 'url': 'https://x.example'}, headers=ha)).json())['id']
        self.db.plan_reminders(now)
        q = "SELECT status FROM jobs WHERE uid=1001 AND key LIKE ?"
        self.assertEqual([r['status'] for r in self.db.rows(q, (f'event:{eid}:%',))], ['pending'])
        await self.c.post('/api/live', json={'action': 'update', 'id': eid, 'title': 'Старый эфир', 'starts': int(now + 86400 * 3), 'minutes': 60, 'url': 'https://x.example'}, headers=ha)
        self.assertEqual([r['status'] for r in self.db.rows(q, (f'event:{eid}:%',))], ['cancelled'])

    async def test_body_volumes_are_optional(self):
        h = await self.as_role('member')
        self.assertEqual((await self.c.post('/api/measurements', json={'weight': 67, 'waist': 76, 'hips': 98, 'chest': 90}, headers=h)).status, 200)
        self.assertEqual((await self.c.post('/api/measurements', json={'weight': 67, 'waist': 76, 'hips': '', 'chest': ''}, headers=h)).status, 200)
        self.assertEqual((await self.c.post('/api/measurements', json={'weight': 67, 'waist': 76, 'hips': 5}, headers=h)).status, 400)
        m = (await (await self.c.get('/api/me', headers=h)).json())['measurements']
        self.assertEqual([(x['hips'], x['chest']) for x in m[-2:]], [(98, 90), (None, None)])

    async def test_medical_restrictions_need_medical_consent(self):
        norm = {'uid': 1001, 'calories': 1800, 'protein': 100, 'fat': 60, 'carbs': 200}
        ht = await self.as_role('trainer')
        self.assertEqual((await self.c.post('/api/nutrition-targets', json={**norm, 'restrictions': 'диабет'}, headers=ht)).status, 200)
        self.db.set_consent(1001, 'medical', False)
        self.assertEqual((await self.c.post('/api/nutrition-targets', json={**norm, 'restrictions': 'диабет'}, headers=ht)).status, 409)
        self.assertEqual((await (await self.c.get('/api/staff/nutrition/1001', headers=ht)).json())['targets']['restrictions'], '')
        h = await self.as_role('member'); await self.c.post('/api/menu', json={'action': 'generate', 'days': 1}, headers=h)
        self.assertEqual([c for c in self.ai.calls if c[0] == 'menu'][0][1]['specialist_restrictions'], '')     # not sent to the AI either

    async def test_erase_scrubs_the_name_from_staff_messages(self):
        h = await self.as_role('member'); self.db.run('UPDATE account SET consultations=1 WHERE uid=1001')
        slot = self.db.rows('SELECT id FROM slots ORDER BY starts')[0]['id']
        await self.c.post('/api/booking', json={'action': 'book', 'slot_id': slot, 'format': 'online'}, headers=h)
        self.assertTrue(self.db.rows("SELECT 1 FROM jobs WHERE body LIKE '%Амина%'"))
        self.assertEqual((await self.c.post('/api/account-delete', json={'confirm': 'УДАЛИТЬ'}, headers=h)).status, 200)
        self.assertFalse(self.db.rows("SELECT 1 FROM jobs WHERE body LIKE '%Амина%'"))


for _n in [n for n in dir(RevisionApiTests) if n.startswith('test_')]:
    setattr(GapTests, _n, None)
