"""Extended demo: fictional example data so every tab of the demo shows a lived-in project, not empty states.

Only for demo mode (config 'demo_examples'); never used with the working database. All names and figures are made up.
Idempotent: runs once per demo database (setting 'demo_examples').
"""
import json
import secrets
import time
from datetime import date, timedelta

from demo_workspaces import link_or_copy

PDF = b'%PDF-1.4\n% demo document: fictional example, not a real receipt or medical record\n'

WEEK2 = [('Сила и устойчивость', 'Тренировка', 24, 'Приседания у опоры, ягодичный мост, планка на коленях. Три круга, отдых — сколько нужно.'),
         ('Мягкое восстановление', 'Растяжка', 18, 'Спокойная растяжка спины и бёдер. Дыхание ровное, без боли.'),
         ('Тарелка баланса', 'Рецепт', 10, 'Половина тарелки — овощи, четверть — белок, четверть — крупа. Пример: гречка, курица, салат.'),
         ('Кардио в своём темпе', 'Тренировка', 20, 'Ходьба на месте, шаги в сторону, лёгкие выпады. Темп — чтобы можно было говорить.'),
         ('Сон и восстановление', 'Лекция', 12, 'Почему сон влияет на голод и энергию, и три простых вечерних ритуала.'),
         ('Вода и привычки', 'Подкаст', 15, 'Разговор тренера и нутрициолога о том, как не забывать пить воду.'),
         ('Итог второй недели', 'Тренировка', 22, 'Повторяем лучшие упражнения недели и отмечаем, что стало легче.')]

MEMBERS = [  # uid, name, goal, start weight, started days ago, paid days left
    (1004, 'Дильноза', 'Сила и тонус после перерыва', 72.0, 11, 19),
    (1005, 'Зарина', 'Снижение веса без жёстких диет', 81.5, 2, 28),
    (1006, 'Нигора', 'Больше энергии днём', 64.0, 31, -2),     # access ended 2 days ago — grace period
    (1007, 'Мехри', 'Регулярное движение', 58.0, 0, None),     # new, sent a receipt, waits for review
]


def add_examples(db, video_dir, clip):
    if db.setting('demo_examples'):
        return
    now = time.time()
    today = date.fromtimestamp(now)

    # ---- program: a second week of lessons ----
    for d, (title, kind, minutes, body) in enumerate(WEEK2, 8):
        if not db.rows('SELECT 1 FROM materials WHERE program=? AND day=?', ('basic', d)):
            db.run('INSERT INTO materials(program,day,title,kind,minutes,body) VALUES(?,?,?,?,?,?)', ('basic', d, title, kind, minutes, body))
    mats = {r['day']: r for r in db.rows("SELECT * FROM materials WHERE program='basic' ORDER BY day")}
    db.set_setting('grace_days', '3')

    # ---- participants ----
    for uid, name, goal, weight, ago, left in MEMBERS:
        db.register(uid, name)
        db.run('UPDATE users SET goal=?,start_weight=? WHERE id=?', (goal, weight, uid))
        if left is not None:
            db.run('UPDATE users SET started=?,until=? WHERE id=?', (now - ago * 86400, now + left * 86400, uid))
            db.run('INSERT OR REPLACE INTO account(uid,consent,height) VALUES(?,?,?)', (uid, now - ago * 86400, 160 + uid % 10))
            for i in range(3):
                db.run('INSERT INTO measurements(uid,created,weight,waist) VALUES(?,?,?,?)',
                       (uid, now - (ago - i * 3) * 86400, weight - i * 0.4, 80 - i * 0.6))
        else:
            db.run('INSERT OR REPLACE INTO account(uid,consent,height) VALUES(?,?,?)', (uid, now - 3600, 163))
        for staff in (9002, 9003):
            db.run('INSERT OR IGNORE INTO assignments VALUES(?,?)', (staff, uid))

    # ---- Амина: lessons done with reactions, wellbeing, food, steps ----
    for d, reaction in ((1, 'plan'), (2, 'will'), (3, 'rhythm'), (4, None)):
        db.run('INSERT INTO finished(uid,material_id,created) VALUES(?,?,?)', (1001, mats[d]['id'], now - (5 - d) * 86400))
        if reaction:
            db.run('INSERT OR REPLACE INTO reactions(uid,material_id,reaction,updated) VALUES(?,?,?,?)', (1001, mats[d]['id'], reaction, now - (5 - d) * 86400))
    for d in range(1, 12):
        db.run('INSERT INTO finished(uid,material_id,created) VALUES(?,?,?)', (1004, mats[d]['id'], now - (12 - d) * 86400))
    for i, (energy, mood, note) in enumerate(((3, 3, 'Немного устала после работы'), (4, 4, ''), (4, 5, 'Хорошо спала, тренировка зашла'))):
        db.run('INSERT INTO checkins(uid,created,energy,mood,note) VALUES(?,?,?,?,?)', (1001, now - (4 - i * 2) * 86400, energy, mood, note))
    db.run('INSERT INTO checkins(uid,created,energy,mood,note) VALUES(?,?,?,?,?)', (1004, now - 86400, 5, 4, 'Колено не беспокоит'))
    meals = [(0, 'Овсянка на молоке с бананом', 320, 11, 7, 54), (0, 'Гречка с курицей и салатом', 520, 38, 14, 58),
             (1, 'Творог с ягодами', 210, 24, 5, 16), (1, 'Плов, небольшая порция', 610, 19, 24, 78), (1, 'Яблоко и горсть орехов', 260, 6, 16, 25)]
    for back, text, kcal, p, f, c in meals:
        db.run('INSERT INTO food_entries(uid,day,description,calories,protein,fat,carbs,created) VALUES(?,?,?,?,?,?,?,?)',
               (1001, (today - timedelta(days=back)).isoformat(), text, kcal, p, f, c, now - back * 86400))
    for back, steps in enumerate((6420, 8130, 5210, 9870, 7340, 4120, 10250)):
        db.run('INSERT OR REPLACE INTO activity(uid,day,steps) VALUES(?,?,?)', (1001, (today - timedelta(days=back)).isoformat(), steps))

    # ---- payments: approved, pending (in «Чеки»), rejected ----
    def order(uid, offer_id, status, created, note=''):
        o = db.rows('SELECT * FROM offers WHERE id=?', (offer_id,))[0]
        oid = db.run('''INSERT INTO orders(uid,offer_id,title,kind,amount,currency,days,consultations,status,created,decided,reviewer,note,receipt,receipt_type)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                     (uid, offer_id, o['title'], o['kind'], o['amount'], o['currency'], o['days'], o['consultations'], status, created,
                      None if status == 'pending' else created + 3600, None if status == 'pending' else 9001, note, PDF, 'application/pdf')).lastrowid
        return dict(db.rows('SELECT * FROM orders WHERE id=?', (oid,))[0])
    order(1001, 1, 'approved', now - 5 * 86400)
    order(1001, 2, 'approved', now - 3 * 86400)
    db.run('UPDATE account SET consultations=1 WHERE uid IN (1001,1004)')  # each booked consultation is covered
    approved_d = order(1004, 1, 'approved', now - 12 * 86400)
    approved_z = order(1005, 1, 'approved', now - 2 * 86400)
    order(1006, 1, 'rejected', now - 86400, 'Не видно суммы перевода — пришлите, пожалуйста, полный скриншот')
    order(1007, 1, 'pending', now - 2 * 3600)

    # ---- partner: invited members, accruals on hold and available, one payout ----
    for uid in (1004, 1005):
        db.run("INSERT OR IGNORE INTO referrals(uid,partner,created,source) VALUES(?,9004,?,'demo')", (uid, now - 14 * 86400))
    with db.db:
        db.accrue_commission(approved_d, approved_d['created'] + 3600)
        db.accrue_commission(approved_z, approved_z['created'] + 3600)
    first = db.rows('SELECT * FROM commissions WHERE uid=1004')
    if first:
        db.run('UPDATE commissions SET available_at=? WHERE id=?', (now - 86400, first[0]['id']))
    db.run("INSERT INTO payouts(partner,amount,currency,created,admin,reference) VALUES(9004,1500,'TJS',?,9001,'Перевод №4471, ноябрь')", (now - 20 * 86400,))

    # ---- streams and events ----
    sid = db.run("INSERT INTO streams(title,program,starts,capacity,auto_join,status,created) VALUES(?,?,?,?,?,'open',?)",
                 ('Ноябрьский поток', 'basic', now - 4 * 86400, 30, 0, now - 20 * 86400)).lastrowid
    db.run("INSERT INTO streams(title,program,starts,capacity,auto_join,status,created) VALUES(?,?,?,?,?,'open',?)",
           ('Декабрьский поток', 'basic', now + 9 * 86400, 25, 1, now - 2 * 86400))
    db.run('UPDATE users SET stream_id=? WHERE id IN (1001,1002)', (sid,))
    db.run('INSERT INTO events(title,starts,url,stream_id) VALUES(?,?,?,?)', ('Эфир с тренером: вопросы о технике', now + 2 * 86400 + 4 * 3600, 'https://t.me/', sid))
    db.run('INSERT INTO events(title,starts,url,stream_id) VALUES(?,?,?,NULL)', ('Разбор питания с нутрициологом', now + 5 * 86400 + 5 * 3600, 'https://t.me/'))

    # ---- doctor: a booked consultation, a past one, a conclusion ----
    slots = db.rows('SELECT id FROM slots WHERE removed=0 AND starts>? ORDER BY starts', (now,))
    if slots:
        db.run("INSERT INTO bookings(uid,slot_id,format,status,created) VALUES(1001,?,'online','booked',?)", (slots[0]['id'], now - 86400))
    if len(slots) > 3:
        db.run("INSERT INTO bookings(uid,slot_id,format,status,created) VALUES(1004,?,'offline','booked',?)", (slots[3]['id'], now - 3600))
    past = db.run('INSERT INTO slots(doctor,starts,minutes,created) VALUES(9003,?,30,?)', (now - 6 * 86400, now - 9 * 86400)).lastrowid
    db.run("INSERT INTO bookings(uid,slot_id,format,status,created,changed) VALUES(1004,?,'online','done',?,?)", (past, now - 8 * 86400, now - 6 * 86400))
    db.run('INSERT INTO documents(uid,author,title,filename,created,content) VALUES(1001,9003,?,?,?,?)',
           ('Заключение: рекомендации по нагрузке (пример)', 'заключение.pdf', now - 2 * 86400, PDF))

    # ---- video reports: one answered by the trainer, one waiting ----
    if clip and clip.exists():
        video_dir.mkdir(parents=True, exist_ok=True)
        for uid, mid, note, reviewed, feedback in (
                (1001, mats[2]['id'], 'Проверьте, пожалуйста, присед — не заваливаются ли колени?', now - 86400,
                 'Амина, колени идут ровно, спина нейтральная — отлично! Попробуйте опускаться чуть медленнее, на счёт «три».'),
                (1004, mats[8]['id'], 'Планка на коленях — правильно держу поясницу?', None, None)):
            name = secrets.token_hex(16); link_or_copy(clip, video_dir / name)
            db.run('''INSERT INTO video_reports(uid,material_id,note,file,mime,size,created,status,trainer,feedback,reviewed)
                      VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                   (uid, mid, note, name, 'video/webm', clip.stat().st_size, now - 2 * 86400, 'reviewed' if reviewed else 'sent',
                    9002, feedback or '', reviewed))

    # ---- viewing analytics on lesson videos ----
    for uid, day, parts, pauses, seeks in ((1001, 2, [[0, 30]], 1, 0), (1004, 2, [[0, 22]], 2, 1), (1004, 3, [[0, 30]], 0, 0),
                                           (1001, 3, [[0, 12]], 1, 2), (1005, 2, [[0, 8]], 0, 0)):
        m = mats.get(day)
        if m and m['video_file']:
            db.run('''INSERT INTO watch_sessions(id,uid,material_id,started,updated,coverage,last_position,pauses,seeks,rate_changes,max_rate,ended)
                      VALUES(?,?,?,?,?,?,?,?,?,0,1,?)''',
                   (secrets.token_hex(8), uid, m['id'], now - 3 * 86400, now - 3 * 86400 + 60, json.dumps(parts), parts[-1][1], pauses, seeks,
                    1 if parts[-1][1] >= 29 else 0))

    # ---- Telegram community statuses ----
    for uid, status, note in ((1001, 'member', ''), (1004, 'member', ''), (1006, 'removed', 'Доступ закончился'), (1005, 'left', '')):
        db.run('INSERT OR REPLACE INTO community(uid,status,updated,note) VALUES(?,?,?,?)', (uid, status, now - 86400, note))

    # ---- revision 12.2026: meals, a specialist's norm and menu, a step goal (fictional) ----
    rows = db.rows("SELECT id FROM food_entries WHERE uid=1001 ORDER BY created DESC, id")
    for r, meal in zip(rows, ('breakfast', 'lunch', 'breakfast', 'dinner', 'snack')):
        db.run('UPDATE food_entries SET meal=? WHERE id=?', (meal, r['id']))
    db.run("""INSERT OR REPLACE INTO nutrition_targets(uid,calories,protein,fat,carbs,restrictions,set_by,updated)
              VALUES(1001,1750,105,58,200,'Без жареного; ограничить сахар',9002,?)""", (now - 3 * 86400,))
    db.run("INSERT OR REPLACE INTO food_prefs(uid,birth_year,activity,likes,dislikes,allergies,updated) VALUES(1001,1994,'moderate','рыба, гречка','печень','орехи',?)", (now,))
    db.run('INSERT OR REPLACE INTO step_goals(uid,steps,updated) VALUES(1001,8000,?)', (now,))
    plan = {'days': [{'day': 1, 'meals': [
        {'meal': 'breakfast', 'name': 'Овсянка с ягодами и йогуртом', 'ingredients': [{'name': 'Овсяные хлопья', 'grams': 50}, {'name': 'Йогурт натуральный', 'grams': 150}, {'name': 'Ягоды', 'grams': 100}],
         'method': 'Залить хлопья горячей водой на 5 минут, добавить йогурт и ягоды.', 'calories': 390, 'protein': 18, 'fat': 8, 'carbs': 60},
        {'meal': 'lunch', 'name': 'Гречка с индейкой и салатом', 'ingredients': [{'name': 'Гречка', 'grams': 60}, {'name': 'Филе индейки', 'grams': 130}, {'name': 'Огурцы и томаты', 'grams': 200}, {'name': 'Оливковое масло', 'grams': 7}],
         'method': 'Отварить гречку, индейку запечь 20 минут при 190 °C, овощи нарезать и заправить маслом.', 'calories': 560, 'protein': 42, 'fat': 14, 'carbs': 55},
        {'meal': 'snack', 'name': 'Творог с яблоком', 'ingredients': [{'name': 'Творог 5%', 'grams': 150}, {'name': 'Яблоко', 'grams': 150}],
         'method': 'Нарезать яблоко, смешать с творогом.', 'calories': 270, 'protein': 26, 'fat': 8, 'carbs': 22},
        {'meal': 'dinner', 'name': 'Рыба на пару с овощами и булгуром', 'ingredients': [{'name': 'Хек', 'grams': 160}, {'name': 'Брокколи и морковь', 'grams': 250}, {'name': 'Булгур', 'grams': 40}],
         'method': 'Рыбу и овощи готовить на пару 15 минут, булгур отварить.', 'calories': 470, 'protein': 38, 'fat': 7, 'carbs': 55}]}],
        'shopping_list': [{'name': 'Овсяные хлопья', 'grams': 50}, {'name': 'Йогурт натуральный', 'grams': 150}, {'name': 'Ягоды', 'grams': 100}, {'name': 'Гречка', 'grams': 60},
                          {'name': 'Филе индейки', 'grams': 130}, {'name': 'Огурцы и томаты', 'grams': 200}, {'name': 'Оливковое масло', 'grams': 7}, {'name': 'Творог 5%', 'grams': 150},
                          {'name': 'Яблоко', 'grams': 150}, {'name': 'Хек', 'grams': 160}, {'name': 'Брокколи и морковь', 'grams': 250}, {'name': 'Булгур', 'grams': 40}],
        'note': 'Пример меню специалиста по принципу гарвардской тарелки.'}
    db.run("INSERT INTO menus(uid,days,plan,source,author,created,updated,note) VALUES(1001,1,?,'specialist',9002,?,?,'Составлено тренером')",
           (json.dumps(plan, ensure_ascii=False), now - 86400, now - 86400))
    db.run("UPDATE events SET description='Отвечаем на вопросы о технике приседа и планки. Возьмите коврик.', minutes=60 WHERE title LIKE 'Эфир с тренером%'")
    db.demo_consents()
    db.set_setting('demo_examples', '1')
