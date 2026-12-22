
import sys
if sys.platform == "win32":
    import truststore
    truststore.inject_into_ssl()

import asyncio
import contextlib
import json
import logging
import math
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramAPIError, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import Message, KeyboardButton, ReplyKeyboardMarkup, BotCommand, MenuButtonWebApp, WebAppInfo, BufferedInputFile
from store import Store
from service import Service
import community

ROOT = Path(__file__).resolve().parent
HOME = Path(os.environ.get('YOURWAY_HOME') or ROOT)  # config.json and data/ may live apart from the code (release folder)
TZ = timezone(timedelta(hours=5))
MENU = ['🏠 Кабинет', '📝 Анкета', '📅 Мой день', '✅ Выполнено',
        '⚖️ Добавить замер', '📈 Прогресс', '📎 Заключения', '💳 Подписка', '🔔 Напоминания']


def stamp(value):
    return datetime.fromtimestamp(value, TZ).strftime('%d.%m.%Y %H:%M') if value else 'нет'


def keyboard():
    return ReplyKeyboardMarkup(keyboard=[[KeyboardButton(text=t) for t in MENU[i:i+2]]
                                         for i in range(0, len(MENU), 2)], resize_keyboard=True)


def number(text, low, high):
    n = float(text.replace(',', '.'))
    if not math.isfinite(n) or not low <= n <= high:
        raise ValueError('Значение вне допустимого диапазона.')
    return n


HELP = '''Управление проектом
/members — последние 30 участников (ID, имя, срок)
/grant ID ДНИ — выдать / продлить доступ после проверки оплаты
/revoke ID — закрыть доступ к программе
/assign ID КОД — назначить программу, начать с дня 1
/lesson КОД ДЕНЬ ТЕКСТ — добавить материал в программу (как в приложении: Команда → Контент)
/person ID — анкета и последние замеры
/report ID НАЗВАНИЕ — подпись к PDF-документу (появится и в приложении)
/notify ID ГГГГ-ММ-ДД ЧЧ:ММ ТЕКСТ — уведомление по времени Душанбе
/canceljob НОМЕР — отменить уведомление
/jobs — последние уведомления

Пример: /lesson basic 1 Вводный день. Здесь будет ссылка на видео.
Пример: /grant 123456789 30
Пример: /assign 123456789 basic
Для собственного теста выдайте доступ своему ID из /start.
Оплаты проверяются вручную. Команды доступны только администраторам.'''


def create_dispatcher(db, admins, community_chat=None):
    dp = Dispatcher()
    dp.message.filter(F.chat.type == 'private')

    if community_chat:
        @dp.chat_join_request()
        async def join_request(req, bot: Bot):
            await community.on_join_request(bot, db, req, community_chat, admins)

        @dp.chat_member()
        async def member_update(upd):
            community.on_member_update(db, upd, community_chat)

    @dp.message(Command('web'))
    async def web_login(m: Message):
        db.register(m.from_user.id, m.from_user.full_name[:150])
        service = Service(HOME / 'data' / 'fitness.sqlite3')
        try:
            code = service.code(m.from_user.id)
        finally:
            service.db.close()
        await m.answer('Код входа в личный кабинет (действует 5 минут, одноразовый):\n\n'
                       + code + '\n\nВведите его в браузере. Не пересылайте код другим людям.',
                       protect_content=True)

    @dp.message(Command('start', 'cancel', 'help'))
    async def start(m: Message):
        db.register(m.from_user.id, m.from_user.full_name[:150])
        db.run('UPDATE users SET state=? WHERE id=?', ('', m.from_user.id))
        payload = (m.text or '').split(maxsplit=1)
        if len(payload) == 2 and payload[1].startswith('ref_'):
            # Partner link t.me/<bot>?start=ref_<code>; first touch wins, rules in Service.attribute.
            service = Service(HOME / 'data' / 'fitness.sqlite3')
            try:
                service.attribute(m.from_user.id, payload[1], 'bot')
            finally:
                service.db.close()
        await m.answer('Добро пожаловать в фитнес-проект!\n'
                       'Начните с анкеты. Затем администратор назначит программу и доступ.\n'
                       f'Ваш ID: {m.from_user.id}\n'
                       'Отмена ввода: /cancel. Управление для администратора: /admin.\n'
                       'Анкета, согласия и удаление аккаунта — в приложении: Профиль → Мои данные.', reply_markup=keyboard())

    @dp.message(Command('admin', 'members', 'grant', 'revoke', 'assign', 'lesson', 'person',
                        'report', 'notify', 'jobs', 'canceljob'))
    async def admin(m: Message):
        if m.from_user.id not in admins:
            await m.answer('Эта команда доступна только администратору.')
            return
        text = m.text or m.caption or ''
        cmd = text.split()[0].split('@')[0][1:]
        args = text.split(maxsplit=1)[1] if len(text.split(maxsplit=1)) > 1 else ''
        try:
            if cmd == 'admin':
                await m.answer(HELP)
            elif cmd == 'members':
                rows = db.rows('SELECT * FROM users ORDER BY id DESC LIMIT 30')
                await m.answer('\n'.join(f"{u['id']} · {u['name'][:40]} · до {stamp(u['until'])}" for u in rows) or 'Участников пока нет.')
            elif cmd == 'lesson':
                code, day, body = args.split(maxsplit=2)
                if not code.isascii() or not code.replace('_', '').isalnum() or len(code) > 32:
                    raise ValueError('Код программы: латиница, цифры и _, до 32 символов.')
                day = int(day)
                if not 1 <= day <= 366 or len(body) > 3000:
                    raise ValueError('День 1–366; текст до 3000 символов.')
                title = body.strip().split('\n', 1)[0][:80] or f'День {day}'
                db.run('INSERT INTO materials(program,day,title,kind,minutes,body) VALUES(?,?,?,?,?,?)', (code, day, title, 'Лекция', 0, body))
                await m.answer(f'Материал «{title}» добавлен в программу {code}, день {day}. Он виден и в приложении.')
            elif cmd == 'jobs':
                rows = db.rows('SELECT * FROM jobs ORDER BY id DESC LIMIT 15')
                await m.answer('\n'.join(f"№{j['id']} · {j['uid']} · {stamp(j['due'])} · {j['status']}" for j in rows) or 'Уведомлений нет.')
            elif cmd == 'canceljob':
                cur = db.run("UPDATE jobs SET status='cancelled' WHERE id=? AND status='pending'", (int(args),))
                await m.answer('Отменено.' if cur.rowcount else 'Ожидающее уведомление не найдено.')
            else:
                parts = args.split(maxsplit=1)
                uid = int(parts[0])
                u = db.user(uid)
                if not u:
                    raise ValueError('Участник должен сначала нажать /start.')
                rest = parts[1] if len(parts) > 1 else ''
                if cmd == 'grant':
                    until = db.grant(uid, int(rest))
                    await m.answer(f'Доступ {uid} продлён до {stamp(until)}. Оплата отмечена администратором.')
                elif cmd == 'revoke':
                    db.run('UPDATE users SET until=0 WHERE id=?', (uid,))
                    await m.answer('Доступ к программе закрыт.')
                elif cmd == 'assign':
                    try:
                        db.assign_program(uid, rest)
                    except ValueError as e:
                        await m.answer(str(e) + ' Добавьте материалы через /lesson или в приложении.'); return
                    await m.answer('Программа назначена с первого дня — так же в приложении. Прежние отметки и замеры сохранены.')
                elif cmd == 'person':
                    rows = db.rows('SELECT * FROM measurements WHERE uid=? ORDER BY id DESC LIMIT 5', (uid,))
                    await m.answer(f"{u['name']} · {uid}\nЦель: {u['goal'] or 'не заполнена'}\n"
                                   f"Стартовый вес: {u['start_weight'] or 'не указан'}\n"
                                   f"Программа: {u['program']}\nДоступ до: {stamp(u['until'])}\n" +
                                   '\n'.join(f"{stamp(r['created'])}: {r['weight']} кг, талия {r['waist']} см" for r in rows))
                elif cmd == 'report':
                    if not m.document or not rest or len(rest) > 150:
                        raise ValueError('Отправьте документ с подписью /report ID Название (до 150 символов).')
                    if (m.document.file_size or 0) > 5 * 1024 ** 2:
                        raise ValueError('Документ до 5 МБ.')
                    buf = await m.bot.download(m.document)
                    content = buf.read()
                    if not content.startswith(b'%PDF-'):
                        raise ValueError('Нужен PDF.')
                    db.run('INSERT INTO documents(uid,author,title,filename,created,content) VALUES(?,?,?,?,?,?)',
                           (uid, m.from_user.id, rest, (m.document.file_name or 'документ.pdf')[:120], time.time(), content))
                    await m.answer('Документ сохранён: участница увидит его и в боте, и в приложении (Здоровье).')
                elif cmd == 'notify':
                    date, clock, body = rest.split(maxsplit=2)
                    due = datetime.strptime(date + ' ' + clock, '%Y-%m-%d %H:%M').replace(tzinfo=TZ).timestamp()
                    if due <= time.time() or len(body) > 3000:
                        raise ValueError('Нужна будущая дата; текст до 3000 символов.')
                    db.enqueue(uid, due, body)
                    await m.answer('Уведомление запланировано. Время Душанбе. Список: /jobs')
        except (ValueError, IndexError):
            await m.answer('Проверьте формат, ID и значения. Инструкция: /admin')

    @dp.message()
    async def member(m: Message):
        uid = m.from_user.id
        db.register(uid, m.from_user.full_name[:150])
        u = db.user(uid)
        text = (m.text or '').strip()
        if text in MENU:
            db.run('UPDATE users SET state=? WHERE id=?', ('', uid))
        elif u['state']:
            try:
                if u['state'] == 'goal':
                    if not 3 <= len(text) <= 500:
                        raise ValueError()
                    db.run("UPDATE users SET goal=?, state='weight' WHERE id=?", (text, uid))
                    await m.answer('Введите стартовый вес в кг, например 68,5.')
                elif u['state'] == 'weight':
                    weight = number(text, 20, 400)
                    db.run("UPDATE users SET start_weight=?, state='' WHERE id=?", (weight, uid))
                    await m.answer('Анкета сохранена. Замеры талии добавляются через «Добавить замер».', reply_markup=keyboard())
                elif u['state'] == 'measure':
                    weight, waist = text.split()
                    weight, waist = number(weight, 20, 400), number(waist, 30, 300)
                    db.run('INSERT INTO measurements(uid,created,weight,waist) VALUES(?,?,?,?)', (uid, time.time(), weight, waist))
                    db.run("UPDATE users SET state='' WHERE id=?", (uid,))
                    await m.answer('Замер сохранён. История — в разделе «Прогресс».', reply_markup=keyboard())
            except ValueError:
                await m.answer('Проверьте ввод: цель 3–500 символов; вес 20–400 кг; талия 30–300 см. Отмена: /cancel.')
            return
        if text == '📝 Анкета':
            # One intake for both: the app asks for consent first and keeps the answers on the server.
            await m.answer('Анкета и согласие на обработку данных — в приложении: кнопка «Открыть приложение» внизу. '
                           'Заполненная анкета сохраняется, повторно заполнять её не нужно.')
        elif text == '⚖️ Добавить замер' and not db.consent(uid, 'personal'):
            await m.answer('Сначала заполните анкету и дайте согласие в приложении — после этого замеры можно добавлять и здесь.')
        elif text == '⚖️ Добавить замер':
            db.run("UPDATE users SET state='measure' WHERE id=?", (uid,))
            await m.answer('Введите вес и обхват талии через пробел, например: 68,5 78. Отмена: /cancel.')
        elif text in ('📅 Мой день', '✅ Выполнено'):
            # Same rules and data as the Mini App: Service.visible_materials / finished.
            if not db.active(uid):
                await m.answer('Доступ к программе не активен. Продлить можно в приложении: Профиль → Подписка.')
                return
            if not db.program_ready(uid):
                await m.answer('Оплата учтена. Команда назначит программу — мы напишем, когда она откроется.')
                return
            day = db.day(uid)
            if day == 0:
                await m.answer('Ваш поток ещё не начался. Занятия откроются в день старта.')
                return
            today = db.today_materials(uid)
            if text == '✅ Выполнено':
                if not today:
                    await m.answer('На сегодня занятий нет — отмечать нечего.')
                    return
                new = sum(db.finish(uid, x['id']) for x in today)
                await m.answer(f'День {day}: отмечено выполненным ✅ ({len(today)} из {len(today)}). Отметка видна и в приложении.'
                               if new else f'День {day} уже отмечен выполненным ✅')
            elif not today:
                await m.answer(f'Сегодня день {day}. Новых занятий нет — можно повторить прошлые в приложении (План).')
            else:
                done = {r['material_id'] for r in db.rows('SELECT material_id FROM finished WHERE uid=?', (uid,))}
                await m.answer(f'Сегодня день {day}:')
                for x in today:
                    mark = '✅ ' if x['id'] in done else ''
                    video = '\nВидео — в приложении: «Открыть приложение».' if x['video_file'] else ''
                    await m.answer(f"{mark}{x['title']} · {x['kind']}{' · ' + str(x['minutes']) + ' мин' if x['minutes'] else ''}\n\n"
                                   f"{x['body'] or ''}{video}", protect_content=True)
        elif text == '📈 Прогресс':
            rows = db.rows('SELECT * FROM measurements WHERE uid=? ORDER BY created DESC LIMIT 15', (uid,))
            done, total = db.program_progress(uid)
            await m.answer(f'Выполнено занятий программы: {done} из {total}\nСтартовый вес: {u["start_weight"] or "не указан"}\n' +
                           ('\n'.join(f"{stamp(r['created'])}: {r['weight']} кг · талия {r['waist']} см" for r in rows) or 'Замеров пока нет.') +
                           '\nГрафики и карточка прогресса — в приложении.')
        elif text == '📎 Заключения':
            if not db.consent(uid, 'medical'):
                await m.answer('Заключения врача — медицинские данные. Дайте согласие на их обработку в приложении: Профиль → Согласия.')
                return
            docs = db.rows('SELECT id,title,filename,content FROM documents WHERE uid=? ORDER BY created DESC LIMIT 10', (uid,))
            legacy = db.rows('SELECT * FROM reports WHERE uid=? ORDER BY id DESC LIMIT 10', (uid,))  # older bot uploads
            if not docs and not legacy:
                await m.answer('Заключений пока нет.')
            for d in docs:
                await m.answer_document(BufferedInputFile(d['content'], filename=d['filename'] or 'заключение.pdf'),
                                        caption=d['title'], protect_content=True)
            for report in legacy:
                await m.answer_document(report['file_id'], caption=report['title'], protect_content=True)
        elif text == '🔔 Напоминания':
            enabled = not u['reminders']
            db.run('UPDATE users SET reminders=? WHERE id=?', (int(enabled), uid))
            await m.answer('Напоминания включены.' if enabled else 'Напоминания выключены.')
        elif text == '💳 Подписка':
            await m.answer(f"Доступ: {'активен' if db.active(uid) else 'не активен'}\nДо: {stamp(u['until'])}\n"
                           f'Ваш ID: {uid}\nПродлить: приложение → Профиль → Подписка (оплата переводом, доступ после проверки чека).')
        else:
            await m.answer(f"{u['name']}, ваш кабинет\nЦель: {u['goal'] or 'заполните анкету'}\n"
                           f"Программа: {u['program']} · день {db.day(uid)}\nДоступ до: {stamp(u['until'])}\n"
                           'Выберите раздел:', reply_markup=keyboard())
    return dp


async def worker(bot, db, community_chat=None, admins=frozenset()):
    last_sweep = 0
    while True:
        now = time.time()
        if community_chat and now - last_sweep >= 600:
            # Every 10 minutes: refresh the link if the admin asked, remove members whose access ended.
            await community.ensure_link(bot, db, community_chat)
            await community.sweep(bot, db, community_chat, admins, now)
            last_sweep = now
        db.plan_reminders(now)  # events, consultations (both sides), new lessons, unfinished training, monthly survey
        grace = db.grace_days() * 86400
        for u in db.rows('SELECT * FROM users WHERE reminders=1 AND until>0'):
            end = u['until']
            if now < end <= now + 86400:
                db.enqueue(u['id'], now, 'Доступ закончится в течение суток. Продлить можно в приложении: Профиль → Подписка.', f"expiry:{u['id']}:{end}")
            elif grace and end <= now < end + grace:
                last = datetime.fromtimestamp(end + grace, timezone(timedelta(hours=5))).strftime('%d.%m')
                db.enqueue(u['id'], now, f'Подписка закончилась. Льготный период до {last}: доступ пока сохранён. '
                           'Продлите в приложении — срок продолжится с даты окончания, без перерыва.', f"grace:{u['id']}:{end}")
                if end + grace - 86400 <= now:
                    db.enqueue(u['id'], now, 'Завтра заканчивается льготный период. Продлить: Профиль → Подписка.', f"grace-last:{u['id']}:{end}")
            elif end + grace <= now:
                db.enqueue(u['id'], now, 'Срок доступа к программе закончился. Анкета и прогресс сохранены.', f"expired:{u['id']}:{end}")
        for job in db.rows("SELECT j.* FROM jobs j WHERE status='pending' AND due<=? ORDER BY due LIMIT 20", (now,)):
            u = db.user(job['uid'])
            if not u or not u['reminders']:
                db.run("UPDATE jobs SET status='skipped' WHERE id=?", (job['id'],))
                continue
            try:
                await bot.send_message(job['uid'], job['body'])
            except TelegramRetryAfter as e:
                db.run('UPDATE jobs SET due=? WHERE id=?', (time.time() + e.retry_after + 1, job['id']))
                break
            except TelegramForbiddenError:
                db.run("UPDATE jobs SET status='blocked' WHERE id=?", (job['id'],))
            except TelegramAPIError:
                db.run("UPDATE jobs SET attempts=attempts+1, due=?, status=? WHERE id=?",
                       (now + 300, 'failed' if job['attempts'] >= 4 else 'pending', job['id']))
            else:
                db.run("UPDATE jobs SET status='sent' WHERE id=?", (job['id'],))
            await asyncio.sleep(0.1)
        await asyncio.sleep(30)


async def main():
    config = json.loads((HOME / 'config.json').read_text(encoding='utf-8'))
    admins = set(config['admin_ids'])
    if not admins or not all(isinstance(x, int) and x > 0 for x in admins):
        raise ValueError('Укажите числовые admin_ids в config.json.')
    db = Service(HOME / 'data' / 'fitness.sqlite3')
    moved = db.migrate_legacy()  # old bot lessons/completed → the app's tables; reversible, old tables untouched
    if moved:
        print(f'Перенесено из старых таблиц бота: {moved} записей (откат: Service.rollback_legacy).')
    chat = config.get('community_chat_id')
    if chat is not None and not (isinstance(chat, int) and chat < 0):
        raise ValueError('community_chat_id — числовой ID группы или канала (начинается с -100).')
    db.set_setting('community_configured', '1' if chat else '0')
    dp = create_dispatcher(db, admins, chat)
    async with Bot(config['token']) as bot:
        try:
            me = await bot.get_me()
            webhook = await bot.get_webhook_info()
        except Exception:
            db.db.close()
            raise
        if webhook.url:
            print('У бота настроен webhook. Используйте отдельного нового бота или отключите webhook осознанно.')
            return
        if config.get("public_url", "").startswith("https://"):
            await bot.set_chat_menu_button(menu_button=MenuButtonWebApp(text="Открыть приложение", web_app=WebAppInfo(url=config["public_url"])))
        await bot.set_my_commands([BotCommand(command='start', description='Личный кабинет'),
                                   BotCommand(command='web', description='Код входа в приложение'),
                                   BotCommand(command='cancel', description='Отмена ввода'),
                                   BotCommand(command='admin', description='Администратору')])
        print(f'Бот @{me.username} запущен. Откройте его в Telegram и нажмите /start. Остановка: Ctrl+C.')
        task = asyncio.create_task(worker(bot, db, chat, admins))
        try:
            # chat_member and chat_join_request are delivered only when listed explicitly.
            await dp.start_polling(bot, handle_as_tasks=False, close_bot_session=False,
                                   allowed_updates=dp.resolve_used_update_types())
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            db.db.close()


if __name__ == '__main__':
    logging.basicConfig(level=logging.CRITICAL)
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception as exc:
        print(f'Не удалось запустить бот ({type(exc).__name__}). Проверьте настройки, интернет и отсутствие второго процесса бота.')
