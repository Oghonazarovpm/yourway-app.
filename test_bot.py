"""The bot's real handlers, fed with messages through the dispatcher. Telegram is replaced by a recorder: nothing is sent.
Checks that the bot and the Mini App read and write the same program, marks, documents and subscription."""
import asyncio
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import GetFile, SendDocument, SendMessage
from aiogram.types import Chat, Document, File, Message, Update, User

import bot as bot_mod
from service import Service

ADMIN = 9001


class Recorder(BaseSession):
    """Instead of the network: remembers every method and answers like Telegram would."""
    def __init__(self):
        super().__init__(); self.sent = []; self.file = b''

    async def close(self): pass

    async def make_request(self, bot, method, timeout=None):
        self.sent.append(method)
        if isinstance(method, GetFile):
            return File(file_id='f', file_unique_id='u', file_path='doc.pdf')
        if isinstance(method, (SendMessage, SendDocument)):
            return Message(message_id=1, date=datetime.now(), chat=Chat(id=method.chat_id, type='private'))
        return True

    async def stream_content(self, url, headers=None, timeout=30, chunk_size=65536, raise_for_status=True):
        yield self.file


class BotHandlerTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Service(Path(self.tmp.name) / 'b.sqlite3'); self.db.seed_demo()
        self.session = Recorder(); self.bot = Bot('42:TESTTOKEN', session=self.session)
        self.dp = bot_mod.create_dispatcher(self.db, {ADMIN}); self.n = 0

    async def asyncTearDown(self):
        self.db.db.close(); self.tmp.cleanup()

    async def say(self, uid, text=None, **kw):
        self.n += 1; self.session.sent.clear()
        m = Message(message_id=self.n, date=datetime.now(), chat=Chat(id=uid, type='private'),
                    from_user=User(id=uid, is_bot=False, first_name='Тест'), text=text, **kw)
        await self.dp.feed_update(self.bot, Update(update_id=self.n, message=m))
        return '\n'.join(x.text for x in self.session.sent if isinstance(x, SendMessage))

    async def test_my_day_done_and_progress_match_the_app(self):
        today = self.db.today_materials(1001)
        out = await self.say(1001, '📅 Мой день')
        for m in today: self.assertIn(m['title'], out)
        self.assertNotIn('✅', out)
        self.assertIn('отмечено', await self.say(1001, '✅ Выполнено'))
        self.assertEqual({r['material_id'] for r in self.db.rows('SELECT material_id FROM finished WHERE uid=1001')}, {m['id'] for m in today})
        self.assertIn('уже отмечен', await self.say(1001, '✅ Выполнено'))
        self.assertIn('✅', await self.say(1001, '📅 Мой день'))
        self.assertIn(f'{len(today)} из 7', await self.say(1001, '📈 Прогресс'))
        self.db.finish(1001, 1)                                                   # marked in the app → the bot sees it
        self.assertIn(f'{len(today) + 1} из 7', await self.say(1001, '📈 Прогресс'))

    async def test_start_subscription_and_no_access(self):
        self.assertIn('Ваш ID: 555', await self.say(555, '/start'))
        self.assertTrue(self.db.user(555))
        self.assertIn('не активен', await self.say(555, '📅 Мой день'))
        self.assertIn('активен', await self.say(1001, '💳 Подписка'))
        self.assertIn('приложении', await self.say(555, '⚖️ Добавить замер'))     # no consent → no data collected in the bot
        self.assertFalse(self.db.user(555)['state'])

    async def test_conclusions_follow_consent_and_send_the_real_file(self):
        self.db.run('INSERT INTO documents(uid,author,title,filename,created,content) VALUES(1001,9003,?,?,?,?)', ('Заключение', 'z.pdf', time.time(), b'%PDF-1.4 body'))
        await self.say(1001, '📎 Заключения')
        docs = [x for x in self.session.sent if isinstance(x, SendDocument)]
        self.assertEqual((len(docs), docs[0].document.data, docs[0].caption), (1, b'%PDF-1.4 body', 'Заключение'))
        self.db.set_consent(1001, 'medical', False)
        self.assertIn('согласие', await self.say(1001, '📎 Заключения'))
        self.assertFalse([x for x in self.session.sent if isinstance(x, SendDocument)])

    async def test_admin_assign_lesson_and_report_reach_the_app(self):
        self.assertIn('администратору', await self.say(1001, '/assign 1002 basic'))   # members cannot
        await self.say(ADMIN, '/lesson strong 1 Сила\nПриседания')
        self.assertTrue(self.db.rows("SELECT 1 FROM materials WHERE program='strong' AND day=1 AND title='Сила'"))
        await self.say(ADMIN, '/assign 1001 strong')
        self.assertEqual([m['title'] for m in self.db.today_materials(1001)], ['Сила'])
        self.assertIn('Сила', await self.say(1001, '📅 Мой день'))
        self.assertIn('нет опубликованных', await self.say(ADMIN, '/assign 1001 empty'))
        self.session.file = b'%PDF-1.4 report'
        await self.say(ADMIN, caption='/report 1001 Осмотр', document=Document(file_id='f', file_unique_id='u', file_name='o.pdf', file_size=15))
        row = self.db.rows("SELECT title,content FROM documents WHERE uid=1001")[0]
        self.assertEqual((row['title'], bytes(row['content'])), ('Осмотр', b'%PDF-1.4 report'))

    async def test_worker_sends_each_reminder_once(self):
        self.db.run("UPDATE users SET until=0 WHERE id<>1001")
        self.db.run('INSERT INTO events(title,starts,url) VALUES(?,?,?)', ('Эфир', time.time() + 1800, 'https://x.example'))
        real = asyncio.sleep; loops = 0

        async def fast(s):                                                      # three worker loops, then stop
            nonlocal loops
            if s >= 30:
                loops += 1
                if loops == 3: raise asyncio.CancelledError
            await real(0)
        with mock.patch.object(bot_mod.asyncio, 'sleep', fast), self.assertRaises(asyncio.CancelledError):
            await bot_mod.worker(self.bot, self.db)
        texts = [x.text for x in self.session.sent if isinstance(x, SendMessage) and x.chat_id == 1001 and 'Эфир' in x.text or isinstance(x, SendMessage) and 'эфир «Эфир»' in x.text]
        self.assertEqual(len(texts), 1, texts)


if __name__ == '__main__':
    unittest.main(verbosity=2)
