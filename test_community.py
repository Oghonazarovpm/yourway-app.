"""Telegram community access: join requests, removal after access ends, staff exemption, errors, API, dispatcher wiring."""
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace as NS
from aiogram.exceptions import TelegramBadRequest
from aiogram.methods import BanChatMember
import community
from bot import create_dispatcher
from service import Service
from test_product import ProductTests

CHAT = -1001234567890


class FakeBot:
    def __init__(self, fail=()):
        self.calls, self.fail = [], set(fail)

    def __getattr__(self, name):
        async def call(*args, **kw):
            self.calls.append((name, args, kw))
            if name in self.fail:
                raise TelegramBadRequest(method=BanChatMember(chat_id=CHAT, user_id=1), message='not enough rights')
            if name == 'create_chat_invite_link':
                return NS(invite_link=f'https://t.me/+test{len(self.calls)}')
        return call

    def names(self):
        return [c[0] for c in self.calls]


def request(uid, chat=CHAT):
    return NS(chat=NS(id=chat), from_user=NS(id=uid, full_name='Тест'), user_chat_id=uid)


class CommunityLogicTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory(); self.db = Service(Path(self.tmp.name) / 'c.sqlite3'); self.db.seed_demo()

    async def asyncTearDown(self):
        self.db.db.close(); self.tmp.cleanup()

    def status(self, uid):
        r = self.db.rows('SELECT status FROM community WHERE uid=?', (uid,)); return r[0]['status'] if r else None

    async def test_join_request_rules(self):
        bot = FakeBot()
        await community.on_join_request(bot, self.db, request(1001), CHAT, {9001})        # active + consent
        await community.on_join_request(bot, self.db, request(1003), CHAT, {9001})        # no consent, no access
        await community.on_join_request(bot, self.db, request(9002), CHAT, {9001})        # trainer
        await community.on_join_request(bot, self.db, request(1001, chat=-100999), CHAT, {9001})  # other chat: ignored
        self.assertEqual(bot.names(), ['approve_chat_join_request', 'decline_chat_join_request', 'send_message', 'approve_chat_join_request'])
        self.assertEqual((self.status(1001), self.status(1003), self.status(9002)), ('member', 'declined', 'member'))
        self.db.run('UPDATE users SET until=? WHERE id=1001', (time.time() - 2 * 86400,))  # ended: declined unless grace
        self.db.set_setting('grace_days', '5')
        bot = FakeBot(); await community.on_join_request(bot, self.db, request(1001), CHAT, {9001})
        self.assertEqual(bot.names(), ['approve_chat_join_request'])

    async def test_sweep_removes_after_access_and_grace(self):
        for uid in (1001, 1002, 9002):
            community.record(self.db, uid, 'member')
        self.db.set_setting('grace_days', '3')
        self.db.run('UPDATE users SET until=? WHERE id=1001', (time.time() - 1 * 86400,))   # in grace: stays
        self.db.run('UPDATE users SET until=? WHERE id=1002', (time.time() - 4 * 86400,))   # after grace: removed
        bot = FakeBot()
        self.assertEqual(await community.sweep(bot, self.db, CHAT, {9001}), 1)
        self.assertEqual(bot.names(), ['ban_chat_member', 'unban_chat_member'])
        self.assertEqual(bot.calls[1][2], {'only_if_banned': True})  # removal, not a permanent ban
        self.assertEqual((self.status(1001), self.status(1002), self.status(9002)), ('member', 'removed', 'member'))
        self.assertEqual(self.db.rows("SELECT COUNT(*) n FROM jobs WHERE key LIKE 'community-removed:1002:%'")[0]['n'], 1)
        self.assertEqual(await community.sweep(FakeBot(), self.db, CHAT, {9001}), 0)  # idempotent

    async def test_admin_request_staff_exemption_and_errors(self):
        community.record(self.db, 1001, 'remove_requested'); community.record(self.db, 9003, 'remove_requested')
        bot = FakeBot(fail={'ban_chat_member'})
        await community.sweep(bot, self.db, CHAT, {9001})
        self.assertEqual(self.status(1001), 'remove_requested')  # Telegram refused: kept, error stored
        self.assertIn('право банить', self.db.setting('community_error'))
        self.assertEqual(self.status(9003), 'member')  # staff never removed
        await community.sweep(FakeBot(), self.db, CHAT, {9001})
        self.assertEqual(self.status(1001), 'removed')

    async def test_link_creation_reset_and_member_updates(self):
        bot = FakeBot()
        first = await community.ensure_link(bot, self.db, CHAT)
        self.assertEqual(bot.calls[0][2], {'name': 'Your Way · через приложение', 'creates_join_request': True})
        self.assertEqual(await community.ensure_link(bot, self.db, CHAT), first); self.assertEqual(len(bot.calls), 1)
        self.db.set_setting('community_link_reset', '1')
        second = await community.ensure_link(bot, self.db, CHAT)
        self.assertNotEqual(first, second); self.assertIn('revoke_chat_invite_link', bot.names())
        fresh = Service(Path(self.tmp.name) / 'x.sqlite3')
        try:  # bot without rights: no link, readable error for the admin
            self.assertIsNone(await community.ensure_link(FakeBot(fail={'create_chat_invite_link'}), fresh, CHAT))
            self.assertIn('администратором', fresh.setting('community_error'))
        finally:
            fresh.db.close()
        community.record(self.db, 1001, 'member')
        community.on_member_update(self.db, NS(chat=NS(id=CHAT), new_chat_member=NS(user=NS(id=1001), status='left')), CHAT)
        community.on_member_update(self.db, NS(chat=NS(id=CHAT), new_chat_member=NS(user=NS(id=1002), status='member')), CHAT)
        self.assertEqual((self.status(1001), self.status(1002)), ('left', 'external'))
        await community.sweep(FakeBot(), self.db, CHAT, set())  # external members are not managed
        self.assertEqual(self.status(1002), 'external')

    def test_dispatcher_requests_needed_updates(self):
        types = create_dispatcher(self.db, {9001}, CHAT).resolve_used_update_types()
        self.assertIn('chat_join_request', types); self.assertIn('chat_member', types)
        self.assertNotIn('chat_join_request', create_dispatcher(self.db, {9001}).resolve_used_update_types())


class CommunityApiTests(ProductTests):
    test_login_required_and_no_secret_files = test_material_completion_and_expiry = None
    test_measurements_persist_and_validation = test_roles_documents_and_assignment_isolation = None
    test_grant_preserves_remaining_days = test_one_use_codes_and_revocable_session = None
    test_backup_restore = test_staff_change_invalid_target_is_atomic = None

    async def test_link_only_for_active_and_admin_actions(self):
        self.db.set_setting('community_link', 'https://t.me/+demo')
        member = await self.auth(); new = await self.auth('newcomer'); admin = await self.auth('admin')
        self.assertEqual((await (await self.client.get('/api/me', headers=member)).json())['community']['link'], 'https://t.me/+demo')
        self.assertEqual((await (await self.client.get('/api/me', headers=new)).json())['community']['link'], '')  # no access yet
        self.assertEqual((await self.client.get('/api/community', headers=member)).status, 403)
        self.assertEqual((await self.client.post('/api/community', json={'action': 'remove', 'uid': 1001}, headers=admin)).status, 404)
        community.record(self.db, 1001, 'member')
        self.assertEqual((await self.client.post('/api/community', json={'action': 'remove', 'uid': 1001}, headers=admin)).status, 200)
        data = await (await self.client.get('/api/community', headers=admin)).json()
        self.assertEqual(data['members'][0]['status'], 'remove_requested')
        self.assertEqual((await self.client.post('/api/community', json={'action': 'reset-link'}, headers=admin)).status, 200)
        self.assertEqual(self.db.setting('community_link_reset'), '1')


if __name__ == '__main__':
    unittest.main(verbosity=2)
