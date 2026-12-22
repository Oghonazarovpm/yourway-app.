"""Client revision 12.2026 — API for the AI food diary, personal menus, steps and live events.

Registered from server.create_app with the helpers of that app (h): db, body, fail, num, text, diary_day,
require_consent, require_staff, allowed, config, demo, public_demo. AI comes from app['ai'] (None = not configured).
Nothing here shows numbers that were not produced by the AI provider or typed by a person.
"""
import base64
import hashlib
import json
import time
from datetime import date, timedelta

from aiohttp import web

import ai as ai_mod

MEALS = ('breakfast', 'lunch', 'dinner', 'snack')
AI_PER_DAY = 40
IMAGE_TYPES = {b'\xff\xd8\xff': 'image/jpeg', b'\x89PNG\r\n\x1a\n': 'image/png'}


def image_from(data, fail):
    try:
        raw = base64.b64decode(str(data or ''), validate=True)
    except ValueError:
        fail('Неверный файл')
    if not raw:
        fail('Выберите изображение')
    if len(raw) > 5 * 1024 ** 2:
        fail('Изображение до 5 МБ')
    mime = next((m for sig, m in IMAGE_TYPES.items() if raw.startswith(sig)), None)
    if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP':
        mime = 'image/webp'
    if not mime:
        fail('Нужно фото JPEG, PNG или WebP')
    return raw, mime


def register(app, h):
    db, fail, num, text = h.db, h.fail, h.num, h.text

    def provider():
        p = app.get('ai')
        if p is None or (h.public_demo and not h.config.get('ai_in_public_demo')):
            fail('ИИ пока не подключён. Запись можно внести вручную — продукты и граммы.', 503)
        return p

    async def run_ai(uid, kind, coro_factory):
        p = provider()
        used = db.rows('SELECT COUNT(*) n FROM ai_calls WHERE uid=? AND created>?', (uid, time.time() - 86400))[0]['n']
        if used >= AI_PER_DAY:
            fail('На сегодня лимит запросов к ИИ исчерпан. Внесите запись вручную.', 429)
        try:
            result = await coro_factory(p)
            db.run('INSERT INTO ai_calls(uid,kind,created,ok) VALUES(?,?,?,1)', (uid, kind, time.time()))
            return result
        except ai_mod.AIUnavailable as e:
            db.run('INSERT INTO ai_calls(uid,kind,created,ok) VALUES(?,?,?,0)', (uid, kind, time.time()))
            fail(str(e), 503)

    def targets_of(uid):
        r = db.rows('SELECT calories,protein,fat,carbs,restrictions,set_by,updated FROM nutrition_targets WHERE uid=?', (uid,))
        if not r:
            return None
        t = dict(r[0])
        if not db.consent(uid, 'medical'):
            t['restrictions'] = ''  # consent revoked: neither staff nor the AI see medical restrictions
        return t

    def prefs_of(uid):
        r = db.rows('SELECT birth_year,activity,likes,dislikes,allergies FROM food_prefs WHERE uid=?', (uid,))
        return dict(r[0]) if r else {}

    # ---------- Food diary ----------
    async def food_analyze(req):
        """Draft only — nothing is saved until the member confirms or corrects it."""
        d = await h.body(req); uid = req['uid']; h.require_consent(uid)
        description = str(d.get('text') or '').strip()[:1000]
        image = image_from(d.get('image'), fail) if d.get('image') else None
        if not description and not image:
            fail('Напишите, что съели, или добавьте фото')
        result = await run_ai(uid, 'food_photo' if image else 'food_text', lambda p: p.analyze_food(description or None, image))
        if result.get('status') == 'not_food':
            fail('На фото не видно еды. Попробуйте другое фото или опишите словами.', 422)
        items = []
        for it in result.get('items', [])[:30]:
            try:
                items.append({**ai_mod.clean_items([it])[0], 'grams_known': bool(it.get('grams_known')), 'confidence': it.get('confidence', 'low')})
            except ValueError:
                continue
        if not items:
            fail('Не удалось распознать продукты. Опишите словами или внесите вручную.', 422)
        return web.json_response({'items': items, 'totals': ai_mod.totals(items), 'questions': result.get('questions', [])[:5],
                                  'needs_clarification': result.get('status') == 'needs_clarification' or any(not i['grams_known'] for i in items),
                                  'note': str(result.get('note', ''))[:300], 'source': 'ai_photo' if image else 'ai_text', 'approximate': True})

    async def food_entry(req):
        """save / update / repeat / delete. Entries with products store them; totals are computed here, not trusted."""
        d = await h.body(req); uid = req['uid']; h.require_consent(uid); action = d.get('action') or 'save'
        now = time.time()
        if action == 'delete':
            eid = num(d, 'id', 1, 10 ** 12, True)
            if not db.run('DELETE FROM food_entries WHERE id=? AND uid=?', (eid, uid)).rowcount:
                fail('Запись не найдена', 404)
            return web.json_response({'ok': True})
        if action == 'repeat':
            eid = num(d, 'id', 1, 10 ** 12, True)
            row = db.rows('SELECT * FROM food_entries WHERE id=? AND uid=?', (eid, uid))
            if not row:
                fail('Запись не найдена', 404)
            r = row[0]; meal = d.get('meal') or r['meal']
            if meal not in MEALS + ('',):
                fail('Выберите приём пищи')
            new = db.run('''INSERT INTO food_entries(uid,day,description,calories,protein,fat,carbs,created,meal,items,source,approximate,updated)
                            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                         (uid, h.diary_day(d), r['description'], r['calories'], r['protein'], r['fat'], r['carbs'], now, meal,
                          r['items'], r['source'], r['approximate'], now)).lastrowid
            return web.json_response({'id': new})
        meal = text(d, 'meal', 20)
        if meal not in MEALS:
            fail('Выберите: завтрак, обед, ужин или перекус')
        day = h.diary_day(d)
        source = d.get('source') or 'manual'
        if source not in ('manual', 'ai_text', 'ai_photo', 'menu'):
            fail('Неверный источник записи')
        if d.get('items'):
            try:
                items = ai_mod.clean_items(d['items'])
            except ValueError as e:
                fail(str(e))
            t = ai_mod.totals(items)
            description = str(d.get('description') or ', '.join(f"{i['name']} {i['grams']:g} г" for i in items))[:1000]
        else:
            items = []
            description = text(d, 'description', 1000)
            t = {k: (None if d.get(k) in (None, '') else num(d, k, 0, 10000 if k == 'calories' else 2000)) for k in ('calories', 'protein', 'fat', 'carbs')}
        approximate = 1 if source in ('ai_text', 'ai_photo') or d.get('approximate') else 0
        values = (day, description, t['calories'], t['protein'], t['fat'], t['carbs'], meal, json.dumps(items, ensure_ascii=False), source, approximate, now)
        if action == 'update':
            eid = num(d, 'id', 1, 10 ** 12, True)
            if not db.run('''UPDATE food_entries SET day=?,description=?,calories=?,protein=?,fat=?,carbs=?,meal=?,items=?,source=?,approximate=?,updated=?
                             WHERE id=? AND uid=?''', values + (eid, uid)).rowcount:
                fail('Запись не найдена', 404)
            return web.json_response({'id': eid})
        eid = db.run('''INSERT INTO food_entries(uid,day,description,calories,protein,fat,carbs,meal,items,source,approximate,updated,created)
                        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''', (uid,) + values + (now,)).lastrowid
        return web.json_response({'id': eid})

    async def food_prefs(req):
        d = await h.body(req); uid = req['uid']; h.require_consent(uid)
        year = None if d.get('birth_year') in (None, '') else num(d, 'birth_year', 1930, date.today().year - 14, True)
        activity = text(d, 'activity', 30, False)
        if activity not in ('', 'low', 'moderate', 'high'):
            fail('Выберите уровень активности')
        vals = [text(d, k, 500, False) for k in ('likes', 'dislikes', 'allergies')]
        db.run('''INSERT INTO food_prefs(uid,birth_year,activity,likes,dislikes,allergies,updated) VALUES(?,?,?,?,?,?,?)
                  ON CONFLICT(uid) DO UPDATE SET birth_year=excluded.birth_year,activity=excluded.activity,likes=excluded.likes,
                  dislikes=excluded.dislikes,allergies=excluded.allergies,updated=excluded.updated''', (uid, year, activity, *vals, time.time()))
        return web.json_response({'ok': True})

    async def nutrition_targets(req):
        """Norms and restrictions come from a specialist (assigned trainer or doctor, or the admin) — never from AI."""
        h.require_staff(req); d = await h.body(req); uid = num(d, 'uid', 1, 10 ** 16, True)
        if req['role'] not in ('admin', 'trainer', 'doctor') or not h.allowed(req['uid'], uid):
            fail('Норму задаёт назначенный специалист', 403)
        vals = [num(d, 'calories', 800, 5000, True), num(d, 'protein', 20, 400, True), num(d, 'fat', 20, 300, True), num(d, 'carbs', 30, 800, True)]
        restrictions = text(d, 'restrictions', 1000, False)
        if restrictions and not db.consent(uid, 'medical'):
            fail('Ограничения и противопоказания — медицинские данные. Сохраните норму без них или попросите участницу дать медицинское согласие.', 409)
        db.run('''INSERT INTO nutrition_targets(uid,calories,protein,fat,carbs,restrictions,set_by,updated) VALUES(?,?,?,?,?,?,?,?)
                  ON CONFLICT(uid) DO UPDATE SET calories=excluded.calories,protein=excluded.protein,fat=excluded.fat,carbs=excluded.carbs,
                  restrictions=excluded.restrictions,set_by=excluded.set_by,updated=excluded.updated''', (uid, *vals, restrictions, req['uid'], time.time()))
        db.enqueue(uid, time.time(), 'Специалист назначил вам норму питания. Её видно в разделе «Питание».')
        db.log(req['uid'], 'nutrition_targets', uid)
        return web.json_response({'ok': True})

    # ---------- Personal menu ----------
    def menu_profile(uid):
        u = db.user(uid); acc = db.rows('SELECT height FROM account WHERE uid=?', (uid,))
        last = db.rows('SELECT weight FROM measurements WHERE uid=? ORDER BY created DESC LIMIT 1', (uid,))
        t = targets_of(uid); p = prefs_of(uid)
        return {'goal': u['goal'], 'height_cm': acc[0]['height'] if acc else None, 'weight_kg': last[0]['weight'] if last else u['start_weight'],
                'age': (date.today().year - p['birth_year']) if p.get('birth_year') else None, 'activity': p.get('activity') or None,
                'likes': p.get('likes', ''), 'dislikes': p.get('dislikes', ''), 'allergies': p.get('allergies', ''),
                'specialist_norm_per_day': {k: t[k] for k in ('calories', 'protein', 'fat', 'carbs')},
                'specialist_restrictions': t['restrictions']}

    def clean_plan(plan, days):
        if not isinstance(plan, dict) or not isinstance(plan.get('days'), list) or not plan['days']:
            fail('Меню пустое')
        out = []
        for i, day in enumerate(plan['days'][:days], 1):
            meals = []
            for m in (day.get('meals') or [])[:8]:
                if m.get('meal') not in MEALS:
                    continue
                try:
                    ing = ai_mod.clean_items([{'name': x.get('name'), 'grams': x.get('grams')} for x in m.get('ingredients', [])][:20] or [{'name': m.get('name'), 'grams': 0}])
                except ValueError:
                    continue
                vals = {}
                for k, hi in (('calories', 4000), ('protein', 400), ('fat', 400), ('carbs', 600)):
                    v = m.get(k, 0)
                    vals[k] = round(float(v), 1) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= hi else 0
                meals.append({'meal': m['meal'], 'name': str(m.get('name', ''))[:120], 'ingredients': [{'name': x['name'], 'grams': x['grams']} for x in ing],
                              'method': str(m.get('method', ''))[:1500], **vals})
            out.append({'day': i, 'meals': meals})
        shopping = [{'name': str(x.get('name', ''))[:120], 'grams': x.get('grams', 0) if isinstance(x.get('grams'), (int, float)) else 0}
                    for x in (plan.get('shopping_list') or [])[:150] if isinstance(x, dict) and x.get('name')]
        if not shopping:  # specialist-made menus: build the list from ingredients
            agg = {}
            for day in out:
                for m in day['meals']:
                    for x in m['ingredients']:
                        agg[x['name']] = agg.get(x['name'], 0) + x['grams']
            shopping = [{'name': n, 'grams': round(g)} for n, g in sorted(agg.items())]
        return {'days': out, 'shopping_list': shopping, 'note': str(plan.get('note', ''))[:500]}

    def menu_row(mid, uid=None):
        r = db.rows('SELECT * FROM menus WHERE id=?' + (' AND uid=?' if uid else ''), (mid, uid) if uid else (mid,))
        if not r:
            fail('Меню не найдено', 404)
        return dict(r[0])

    async def menu(req):
        d = await h.body(req); uid = req['uid']; action = text(d, 'action', 20)
        if action in ('generate', 'replace', 'to_diary'):
            h.require_consent(uid)
        if action == 'generate':
            days = num(d, 'days', 1, 7, True)
            if days not in (1, 7):
                fail('Меню на день или на неделю')
            if not targets_of(uid):
                fail('Норму калорий и БЖУ назначает специалист. Закажите персональный расчёт питания или попросите тренера.', 409)
            profile = menu_profile(uid)
            plan = clean_plan(await run_ai(uid, 'menu', lambda p: p.make_menu(profile, days)), days)
            now = time.time()
            with db.db:
                db.db.execute("UPDATE menus SET status='archived' WHERE uid=? AND status='active'", (uid,))
                mid = db.db.execute('INSERT INTO menus(uid,days,plan,source,created,updated,note) VALUES(?,?,?,?,?,?,?)',
                                    (uid, days, json.dumps(plan, ensure_ascii=False), 'ai', now, now, 'Составлено ИИ по нормам специалиста')).lastrowid
            return web.json_response({'id': mid})
        if action == 'replace':
            m = menu_row(num(d, 'id', 1, 10 ** 12, True), uid); plan = json.loads(m['plan'])
            di, mi = num(d, 'menu_day', 1, 7, True) - 1, num(d, 'index', 0, 7, True)
            try:
                old = plan['days'][di]['meals'][mi]
            except (IndexError, KeyError):
                fail('Блюдо не найдено', 404)
            avoid = [x['name'] for day in plan['days'] for x in day['meals']]
            new = await run_ai(uid, 'menu_replace', lambda p: p.replace_meal(menu_profile(uid), old, avoid))
            new['meal'] = old['meal']
            cleaned = clean_plan({'days': [{'meals': [new]}], 'shopping_list': [{'name': '-', 'grams': 0}]}, 1)['days'][0]['meals']
            if not cleaned:
                fail('ИИ не предложил замену. Попробуйте ещё раз.', 503)
            plan['days'][di]['meals'][mi] = cleaned[0]
            plan['shopping_list'] = clean_plan({'days': plan['days']}, len(plan['days']))['shopping_list']
            db.run('UPDATE menus SET plan=?,updated=? WHERE id=?', (json.dumps(plan, ensure_ascii=False), time.time(), m['id']))
            return web.json_response({'meal': cleaned[0]})
        if action == 'to_diary':
            m = menu_row(num(d, 'id', 1, 10 ** 12, True), uid); plan = json.loads(m['plan'])
            try:
                meal = plan['days'][num(d, 'menu_day', 1, 7, True) - 1]['meals'][num(d, 'index', 0, 7, True)]
            except (IndexError, KeyError):
                fail('Блюдо не найдено', 404)
            share = 1 / max(1, sum(x['grams'] for x in meal['ingredients']))
            items = [{'name': x['name'], 'grams': x['grams'], **{k: round(meal[k] * x['grams'] * share, 1) for k in ('calories', 'protein', 'fat', 'carbs')}}
                     for x in meal['ingredients']]
            now = time.time(); day = h.diary_day(d)
            eid = db.run('''INSERT INTO food_entries(uid,day,description,calories,protein,fat,carbs,meal,items,source,approximate,updated,created)
                            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                         (uid, day, meal['name'], meal['calories'], meal['protein'], meal['fat'], meal['carbs'], meal['meal'],
                          json.dumps(items, ensure_ascii=False), 'menu', 1, now, now)).lastrowid
            return web.json_response({'id': eid})
        if action == 'save':  # a specialist writes or corrects a member's menu by hand
            h.require_staff(req); target = num(d, 'uid', 1, 10 ** 16, True)
            if not h.allowed(req['uid'], target):
                fail('Меню составляет назначенный специалист', 403)
            days = num(d, 'days', 1, 7, True)
            plan = clean_plan(d.get('plan'), days)
            if not any(day['meals'] for day in plan['days']):
                fail('Добавьте хотя бы одно блюдо')
            now = time.time()
            with db.db:
                if d.get('id'):
                    cur = db.db.execute('UPDATE menus SET plan=?,days=?,source=?,author=?,updated=? WHERE id=? AND uid=?',
                                        (json.dumps(plan, ensure_ascii=False), days, 'specialist', req['uid'], now, int(d['id']), target))
                    if not cur.rowcount:
                        fail('Меню не найдено', 404)
                    mid = int(d['id'])
                else:
                    db.db.execute("UPDATE menus SET status='archived' WHERE uid=? AND status='active'", (target,))
                    mid = db.db.execute('INSERT INTO menus(uid,days,plan,source,author,created,updated,note) VALUES(?,?,?,?,?,?,?,?)',
                                        (target, days, json.dumps(plan, ensure_ascii=False), 'specialist', req['uid'], now, now,
                                         text(d, 'note', 300, False))).lastrowid
            db.enqueue(target, now, 'Специалист подготовил для вас меню. Откройте раздел «Питание» → «Персональное меню».')
            db.log(req['uid'], 'menu_saved', target)
            return web.json_response({'id': mid})
        fail('Неизвестное действие')

    async def staff_nutrition(req):
        """Targets, preferences and the active menu of one member, for the specialist's editor."""
        h.require_staff(req); uid = int(req.match_info['uid'])
        if not h.allowed(req['uid'], uid):
            fail('Недоступно', 403)
        active = db.rows("SELECT * FROM menus WHERE uid=? AND status='active' ORDER BY id DESC LIMIT 1", (uid,))
        return web.json_response({'targets': targets_of(uid), 'prefs': prefs_of(uid),
                                  'menu': {**dict(active[0]), 'plan': json.loads(active[0]['plan'])} if active else None})

    # ---------- Steps ----------
    async def steps_analyze(req):
        d = await h.body(req); uid = req['uid']; h.require_consent(uid)
        raw, mime = image_from(d.get('image'), fail)
        digest = hashlib.sha256(raw).hexdigest()
        used = db.rows('SELECT day,steps FROM step_proofs WHERE uid=? AND hash=?', (uid, digest))
        if used:
            fail(f"Этот скриншот уже загружен: {used[0]['steps']} шагов за {used[0]['day']}. Повторно шаги не начисляются.", 409)
        result = await run_ai(uid, 'steps', lambda p: p.read_steps((raw, mime)))
        if result.get('status') == 'several_days':
            fail('На скриншоте несколько дней. Откройте в приложении здоровья один день и сделайте скриншот.', 422)
        steps = result.get('steps')
        if result.get('status') != 'ok' or not isinstance(steps, int) or not 0 < steps <= 200000:
            fail('Не получилось прочитать шаги. Введите число вручную.', 422)
        day = str(result.get('date') or '')
        try:
            parsed = date.fromisoformat(day)
            if parsed > date.today() + timedelta(days=1):
                day = ''
        except ValueError:
            day = ''
        return web.json_response({'steps': steps, 'day': day, 'source_app': str(result.get('source_app', ''))[:60], 'proof': digest,
                                  'note': 'Проверьте число и дату перед сохранением: это распознавание, а не данные из приложения здоровья.'})

    async def steps_save(req):
        """Saves the day's total (replaces, never adds): repeated input for the same day cannot double the steps."""
        d = await h.body(req); uid = req['uid']; h.require_consent(uid)
        day = h.diary_day(d); steps = num(d, 'steps', 0, 200000, True)
        if date.fromisoformat(day) > date.today() + timedelta(days=1):
            fail('Нельзя записать шаги на будущую дату')
        proof = str(d.get('proof') or '')
        source = 'screenshot' if proof else 'manual'
        now = time.time()
        with db.db:
            if proof:
                if len(proof) != 64 or db.db.execute('SELECT 1 FROM step_proofs WHERE uid=? AND hash=?', (uid, proof)).fetchone():
                    fail('Этот скриншот уже учтён', 409)
                db.db.execute('INSERT INTO step_proofs(uid,hash,day,steps,created) VALUES(?,?,?,?,?)', (uid, proof, day, steps, now))
            db.db.execute('''INSERT INTO activity(uid,day,steps,source,updated) VALUES(?,?,?,?,?)
                             ON CONFLICT(uid,day) DO UPDATE SET steps=excluded.steps,source=excluded.source,updated=excluded.updated''',
                          (uid, day, steps, source, now))
        goal = db.rows('SELECT steps FROM step_goals WHERE uid=?', (uid,))
        return web.json_response({'ok': True, 'goal_reached': bool(goal and steps >= goal[0]['steps'])})

    async def step_goal(req):
        d = await h.body(req); uid = req['uid']; h.require_consent(uid)
        steps = num(d, 'steps', 1000, 50000, True)
        db.run('INSERT INTO step_goals(uid,steps,updated) VALUES(?,?,?) ON CONFLICT(uid) DO UPDATE SET steps=excluded.steps,updated=excluded.updated',
               (uid, steps, time.time()))
        return web.json_response({'ok': True})

    # ---------- Live events ----------
    def event_state(e, now):
        if e['status'] == 'cancelled':
            return 'cancelled'
        end = e['starts'] + (e['minutes'] or 60) * 60
        if now < e['starts'] - 3600:
            return 'scheduled'
        if now < e['starts']:
            return 'soon'
        if now < end:
            return 'live'
        return 'recording' if e['recording_url'] else 'ended'

    def can_see_event(uid, u, e):
        if e['stream_id'] and u['stream_id'] != e['stream_id']:
            return False
        if e['offer_id']:
            return bool(db.rows("SELECT 1 FROM orders WHERE uid=? AND offer_id=? AND status='approved'", (uid, e['offer_id'])))
        return True

    def live_for(uid, u, active):
        now = time.time(); out = []
        for e in db.rows('SELECT * FROM events WHERE starts>? ORDER BY starts', (now - 30 * 86400,)):
            if not can_see_event(uid, u, e):
                continue
            st = event_state(e, now)
            if st == 'ended' and now - e['starts'] > 3 * 86400:
                continue
            out.append({'id': e['id'], 'title': e['title'], 'description': e['description'], 'starts': e['starts'], 'minutes': e['minutes'],
                        'state': st, 'stream_id': e['stream_id'],
                        # links only with active access, and only when they are useful
                        'url': e['url'] if active and st in ('soon', 'live', 'scheduled') else '',
                        'recording_url': e['recording_url'] if active and st == 'recording' else ''})
        return out[:30]

    def https(value, field):
        v = str(value or '').strip()
        if v and (not v.startswith('https://') or len(v) > 500 or ' ' in v):
            fail(f'{field}: нужна ссылка https://')
        return v

    async def live_admin(req):
        h.require_staff(req, True); d = await h.body(req); action = text(d, 'action', 20); now = time.time()
        if action in ('create', 'update'):
            title = text(d, 'title', 150); description = text(d, 'description', 2000, False)
            starts = num(d, 'starts', now - 86400 * 365, now + 86400 * 400); minutes = num(d, 'minutes', 10, 480, True)
            url = https(d.get('url'), 'Ссылка на трансляцию'); rec = https(d.get('recording_url'), 'Запись')
            sid = d.get('stream_id') or None; oid = d.get('offer_id') or None
            if sid and not db.rows('SELECT 1 FROM streams WHERE id=?', (int(sid),)):
                fail('Поток не найден')
            if oid and not db.rows('SELECT 1 FROM offers WHERE id=?', (int(oid),)):
                fail('Тариф не найден')
            vals = (title, description, starts, minutes, url, rec, int(sid) if sid else None, int(oid) if oid else None)
            if action == 'create':
                if starts < now:
                    fail('Время эфира уже прошло')
                eid = db.run('INSERT INTO events(title,description,starts,minutes,url,recording_url,stream_id,offer_id,status) VALUES(?,?,?,?,?,?,?,?,?)',
                             vals + ('scheduled',)).lastrowid
            else:
                eid = num(d, 'id', 1, 10 ** 12, True)
                old = db.rows('SELECT * FROM events WHERE id=?', (eid,))
                if not old:
                    fail('Эфир не найден', 404)
                db.run('UPDATE events SET title=?,description=?,starts=?,minutes=?,url=?,recording_url=?,stream_id=?,offer_id=? WHERE id=?', vals + (eid,))
                if starts != old[0]['starts']:  # moved: drop reminders for the old time, new ones get new keys
                    db.run("UPDATE jobs SET status='cancelled' WHERE key LIKE ? AND status='pending'", (f'event:{eid}:%',))
                if rec and not old[0]['recording_url']:
                    h.notify_event(eid, 'recording')
            db.log(req['uid'], 'event_' + action, eid)
            return web.json_response({'id': eid})
        if action == 'cancel':
            eid = num(d, 'id', 1, 10 ** 12, True)
            if not db.run("UPDATE events SET status='cancelled' WHERE id=? AND status<>'cancelled'", (eid,)).rowcount:
                fail('Эфир не найден или уже отменён', 404)
            db.run("UPDATE jobs SET status='cancelled' WHERE key LIKE ? AND status='pending'", (f'event:{eid}:%',))
            h.notify_event(eid, 'cancelled')
            return web.json_response({'ok': True})
        fail('Неизвестное действие')

    async def live_list_admin(req):
        h.require_staff(req, True); now = time.time()
        rows = db.rows('SELECT * FROM events ORDER BY starts DESC LIMIT 60')
        return web.json_response({'events': [{**dict(e), 'state': event_state(e, now)} for e in rows]})

    def me_extra(uid, u):
        goal = db.rows('SELECT steps FROM step_goals WHERE uid=?', (uid,))
        active = db.rows("SELECT * FROM menus WHERE uid=? AND status='active' ORDER BY id DESC LIMIT 1", (uid,))
        return {'nutrition_targets': targets_of(uid), 'food_prefs': prefs_of(uid), 'step_goal': goal[0]['steps'] if goal else None,
                'menu': {**{k: active[0][k] for k in ('id', 'days', 'source', 'note', 'updated')}, 'plan': json.loads(active[0]['plan'])} if active else None,
                'ai_available': app.get('ai') is not None and not (h.public_demo and not h.config.get('ai_in_public_demo')),
                'activity_all': [dict(r) for r in db.rows('SELECT day,steps,source FROM activity WHERE uid=? ORDER BY day DESC LIMIT 400', (uid,))],
                'checkins_all': [dict(r) for r in db.rows('SELECT created,energy,mood FROM checkins WHERE uid=? ORDER BY created DESC LIMIT 400', (uid,))]
                if db.consent(uid, 'medical') else [],
                'live': live_for(uid, u, u['active'])}

    app['me_extra'] = me_extra
    app['event_state'] = event_state
    r = app.router
    r.add_post('/api/food/analyze', food_analyze); r.add_post('/api/food/entry', food_entry); r.add_post('/api/food/prefs', food_prefs)
    r.add_post('/api/nutrition-targets', nutrition_targets); r.add_post('/api/menu', menu); r.add_get('/api/staff/nutrition/{uid:\\d+}', staff_nutrition)
    r.add_post('/api/steps/analyze', steps_analyze); r.add_post('/api/steps', steps_save); r.add_post('/api/step-goal', step_goal)
    r.add_post('/api/live', live_admin); r.add_get('/api/live', live_list_admin)
