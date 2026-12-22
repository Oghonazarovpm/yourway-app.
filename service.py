"""Shared application storage, additive migrations, browser login codes."""
import hashlib
import json
from contextlib import closing
import secrets
import sqlite3
import time
from pathlib import Path
from datetime import datetime, timedelta, timezone
from store import Store

LOCAL_TZ = timezone(timedelta(hours=5))  # Dushanbe


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


class Service(Store):
    def __init__(self, path):
        super().__init__(path)
        self.db.execute('PRAGMA busy_timeout=5000')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS account(uid INTEGER PRIMARY KEY, consent REAL,
          height REAL, about TEXT DEFAULT '', consultations INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS staff(uid INTEGER PRIMARY KEY, role TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS assignments(staff_id INTEGER, uid INTEGER, PRIMARY KEY(staff_id,uid));
        CREATE TABLE IF NOT EXISTS codes(hash TEXT PRIMARY KEY, uid INTEGER, expires REAL);
        CREATE TABLE IF NOT EXISTS sessions(hash TEXT PRIMARY KEY, uid INTEGER, expires REAL);
        CREATE TABLE IF NOT EXISTS materials(id INTEGER PRIMARY KEY, program TEXT NOT NULL,
          day INTEGER NOT NULL, title TEXT NOT NULL, kind TEXT NOT NULL,
          minutes INTEGER DEFAULT 0, body TEXT DEFAULT '', url TEXT DEFAULT '',
          published INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS finished(uid INTEGER, material_id INTEGER, created REAL,
          PRIMARY KEY(uid,material_id));
        CREATE TABLE IF NOT EXISTS documents(id INTEGER PRIMARY KEY, uid INTEGER,
          author INTEGER, title TEXT, filename TEXT, created REAL, content BLOB);
        CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY,title TEXT,starts REAL,url TEXT);
        CREATE TABLE IF NOT EXISTS checkins(id INTEGER PRIMARY KEY,uid INTEGER,created REAL,
          energy INTEGER,mood INTEGER,note TEXT);
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,actor INTEGER,action TEXT,
          target INTEGER,created REAL);
        CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT);
        CREATE TABLE IF NOT EXISTS offers(id INTEGER PRIMARY KEY,title TEXT NOT NULL,kind TEXT NOT NULL,
          amount INTEGER NOT NULL,currency TEXT NOT NULL,days INTEGER NOT NULL DEFAULT 0,
          consultations INTEGER NOT NULL DEFAULT 0,active INTEGER NOT NULL DEFAULT 1);
        CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY,uid INTEGER NOT NULL,offer_id INTEGER NOT NULL,
          title TEXT NOT NULL,kind TEXT NOT NULL,amount INTEGER NOT NULL,currency TEXT NOT NULL,
          days INTEGER NOT NULL,consultations INTEGER NOT NULL,status TEXT NOT NULL DEFAULT 'draft',
          created REAL NOT NULL,decided REAL,reviewer INTEGER,note TEXT NOT NULL DEFAULT '',
          receipt BLOB,receipt_type TEXT);
        CREATE TABLE IF NOT EXISTS food_entries(id INTEGER PRIMARY KEY,uid INTEGER NOT NULL,
          day TEXT NOT NULL,description TEXT NOT NULL,calories REAL,protein REAL,fat REAL,carbs REAL,created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS activity(uid INTEGER NOT NULL,day TEXT NOT NULL,steps INTEGER NOT NULL,
          PRIMARY KEY(uid,day));
        CREATE TABLE IF NOT EXISTS reactions(uid INTEGER NOT NULL,material_id INTEGER NOT NULL,
          reaction TEXT NOT NULL,updated REAL NOT NULL,PRIMARY KEY(uid,material_id));
        CREATE TABLE IF NOT EXISTS slots(id INTEGER PRIMARY KEY,doctor INTEGER NOT NULL,starts REAL NOT NULL,
          minutes INTEGER NOT NULL DEFAULT 30,created REAL NOT NULL,removed INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS bookings(id INTEGER PRIMARY KEY,uid INTEGER NOT NULL,slot_id INTEGER NOT NULL,
          format TEXT NOT NULL,status TEXT NOT NULL DEFAULT 'booked',created REAL NOT NULL,changed REAL);
        CREATE UNIQUE INDEX IF NOT EXISTS bookings_one_per_slot ON bookings(slot_id) WHERE status='booked';
        CREATE TABLE IF NOT EXISTS partners(uid INTEGER PRIMARY KEY,code TEXT NOT NULL UNIQUE,
          payout_details TEXT NOT NULL DEFAULT '',created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS referrals(uid INTEGER PRIMARY KEY,partner INTEGER NOT NULL,
          created REAL NOT NULL,source TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS commissions(id INTEGER PRIMARY KEY,partner INTEGER NOT NULL,
          order_id INTEGER NOT NULL UNIQUE,uid INTEGER NOT NULL,base_amount INTEGER NOT NULL,amount INTEGER NOT NULL,
          currency TEXT NOT NULL,percent REAL NOT NULL,created REAL NOT NULL,available_at REAL NOT NULL,payout_id INTEGER);
        CREATE TABLE IF NOT EXISTS video_reports(id INTEGER PRIMARY KEY,uid INTEGER NOT NULL,material_id INTEGER,
          note TEXT NOT NULL DEFAULT '',file TEXT,mime TEXT NOT NULL,size INTEGER NOT NULL,created REAL NOT NULL,
          status TEXT NOT NULL DEFAULT 'sent',trainer INTEGER,feedback TEXT NOT NULL DEFAULT '',reviewed REAL,deleted REAL);
        CREATE TABLE IF NOT EXISTS questions(id INTEGER PRIMARY KEY,form TEXT NOT NULL,kind TEXT NOT NULL,
          label TEXT NOT NULL,help TEXT NOT NULL DEFAULT '',options TEXT NOT NULL DEFAULT '[]',required INTEGER NOT NULL DEFAULT 0,
          min REAL,max REAL,position INTEGER NOT NULL DEFAULT 0,active INTEGER NOT NULL DEFAULT 1,updated REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS answers(id INTEGER PRIMARY KEY,uid INTEGER NOT NULL,form TEXT NOT NULL,
          question_id INTEGER NOT NULL,label TEXT NOT NULL,value TEXT NOT NULL,created REAL NOT NULL,checkin_id INTEGER);
        CREATE UNIQUE INDEX IF NOT EXISTS answers_intake_once ON answers(uid,question_id) WHERE checkin_id IS NULL;
        CREATE TABLE IF NOT EXISTS streams(id INTEGER PRIMARY KEY,title TEXT NOT NULL,program TEXT NOT NULL,
          starts REAL NOT NULL,capacity INTEGER,auto_join INTEGER NOT NULL DEFAULT 0,status TEXT NOT NULL DEFAULT 'open',created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS community(uid INTEGER PRIMARY KEY,status TEXT NOT NULL,updated REAL NOT NULL,note TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS watch_sessions(id TEXT PRIMARY KEY,uid INTEGER NOT NULL,material_id INTEGER NOT NULL,
          started REAL NOT NULL,updated REAL NOT NULL,coverage TEXT NOT NULL DEFAULT '[]',last_position REAL NOT NULL DEFAULT 0,
          pauses INTEGER NOT NULL DEFAULT 0,seeks INTEGER NOT NULL DEFAULT 0,rate_changes INTEGER NOT NULL DEFAULT 0,
          max_rate REAL NOT NULL DEFAULT 1,ended INTEGER NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS watch_by_member ON watch_sessions(uid,material_id);
        CREATE TABLE IF NOT EXISTS payouts(id INTEGER PRIMARY KEY,partner INTEGER NOT NULL,amount INTEGER NOT NULL,
          currency TEXT NOT NULL,created REAL NOT NULL,admin INTEGER NOT NULL,reference TEXT NOT NULL DEFAULT '');
        ''')
        # Additive column: when the program was assigned. Existing users keep their current access.
        if 'assigned' not in {r['name'] for r in self.db.execute('PRAGMA table_info(users)')}:
            self.db.execute('ALTER TABLE users ADD COLUMN assigned REAL')
            self.db.execute("UPDATE users SET assigned=CASE WHEN started>0 THEN started ELSE ? END WHERE until>0 OR started>0",(time.time(),))
        for table, column, kind in (('users', 'stream_id', 'INTEGER'), ('events', 'stream_id', 'INTEGER'),
                                    ('materials', 'video_file', 'TEXT'), ('materials', 'video_mime', 'TEXT'),
                                    ('materials', 'video_size', 'INTEGER'), ('materials', 'video_duration', 'REAL')):
            if column not in {r['name'] for r in self.db.execute(f'PRAGMA table_info({table})')}:
                self.db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {kind}')
        self._revision_schema()
        self.db.commit()

    def _revision_schema(self):
        """Client revision (12.2026): additive tables and columns only. Nothing existing is dropped or rewritten."""
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS consents(uid INTEGER NOT NULL,kind TEXT NOT NULL,granted REAL,revoked REAL,
          version TEXT NOT NULL DEFAULT '',PRIMARY KEY(uid,kind));
        CREATE TABLE IF NOT EXISTS nutrition_targets(uid INTEGER PRIMARY KEY,calories REAL,protein REAL,fat REAL,carbs REAL,
          restrictions TEXT NOT NULL DEFAULT '',set_by INTEGER,updated REAL);
        CREATE TABLE IF NOT EXISTS food_prefs(uid INTEGER PRIMARY KEY,birth_year INTEGER,activity TEXT NOT NULL DEFAULT '',
          likes TEXT NOT NULL DEFAULT '',dislikes TEXT NOT NULL DEFAULT '',allergies TEXT NOT NULL DEFAULT '',updated REAL);
        CREATE TABLE IF NOT EXISTS menus(id INTEGER PRIMARY KEY,uid INTEGER NOT NULL,days INTEGER NOT NULL,plan TEXT NOT NULL,
          source TEXT NOT NULL,author INTEGER,created REAL NOT NULL,updated REAL NOT NULL,status TEXT NOT NULL DEFAULT 'active',
          note TEXT NOT NULL DEFAULT '');
        CREATE TABLE IF NOT EXISTS step_goals(uid INTEGER PRIMARY KEY,steps INTEGER NOT NULL,updated REAL);
        CREATE TABLE IF NOT EXISTS step_proofs(uid INTEGER NOT NULL,hash TEXT NOT NULL,day TEXT NOT NULL,steps INTEGER NOT NULL,
          created REAL NOT NULL,PRIMARY KEY(uid,hash));
        CREATE TABLE IF NOT EXISTS ai_calls(id INTEGER PRIMARY KEY,uid INTEGER NOT NULL,kind TEXT NOT NULL,created REAL NOT NULL,ok INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS legacy_migration(id INTEGER PRIMARY KEY,kind TEXT NOT NULL,source TEXT NOT NULL,target TEXT NOT NULL,
          created REAL NOT NULL);
        ''')
        for table, column, kind in (
                ('food_entries', 'meal', "TEXT NOT NULL DEFAULT ''"), ('food_entries', 'items', "TEXT NOT NULL DEFAULT '[]'"),
                ('food_entries', 'source', "TEXT NOT NULL DEFAULT 'manual'"), ('food_entries', 'approximate', 'INTEGER NOT NULL DEFAULT 0'),
                ('food_entries', 'updated', 'REAL'),
                ('activity', 'source', "TEXT NOT NULL DEFAULT 'manual'"), ('activity', 'updated', 'REAL'),
                ('events', 'description', "TEXT NOT NULL DEFAULT ''"), ('events', 'recording_url', "TEXT NOT NULL DEFAULT ''"),
                ('events', 'status', "TEXT NOT NULL DEFAULT 'scheduled'"), ('events', 'minutes', 'INTEGER NOT NULL DEFAULT 60'),
                ('events', 'offer_id', 'INTEGER'),
                ('offers', 'service', "TEXT NOT NULL DEFAULT ''"),
                ('measurements', 'hips', 'REAL'), ('measurements', 'chest', 'REAL')):
            if column not in {r['name'] for r in self.db.execute(f'PRAGMA table_info({table})')}:
                self.db.execute(f'ALTER TABLE {table} ADD COLUMN {column} {kind}')
        # Existing single consent becomes the personal-data consent; medical consent was never asked, so it stays absent.
        self.db.execute("""INSERT OR IGNORE INTO consents(uid,kind,granted,version)
                           SELECT uid,'personal',consent,'до 12.2026' FROM account WHERE consent IS NOT NULL""")

    # ---------- Consents ----------
    def consent(self, uid, kind):
        r = self.rows('SELECT granted,revoked FROM consents WHERE uid=? AND kind=?', (uid, kind))
        return bool(r and r[0]['granted'] and not r[0]['revoked'])

    def set_consent(self, uid, kind, granted, version='', now=None):
        now = time.time() if now is None else now
        with self.db:
            if granted:
                self.db.execute('''INSERT INTO consents(uid,kind,granted,revoked,version) VALUES(?,?,?,NULL,?)
                                   ON CONFLICT(uid,kind) DO UPDATE SET granted=excluded.granted,revoked=NULL,version=excluded.version''',
                                (uid, kind, now, version))
            else:
                self.db.execute('UPDATE consents SET revoked=? WHERE uid=? AND kind=? AND revoked IS NULL', (now, uid, kind))
            if kind == 'personal':  # account.consent stays the single gate the rest of the app already checks
                if granted:
                    self.db.execute('INSERT INTO account(uid,consent) VALUES(?,?) ON CONFLICT(uid) DO UPDATE SET consent=excluded.consent', (uid, now))
                else:
                    self.db.execute('UPDATE account SET consent=NULL WHERE uid=?', (uid,))
            self.db.execute('INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)',
                            (uid, f'consent_{kind}_{"granted" if granted else "revoked"}', uid, now))

    # ---------- One program source for the bot and the Mini App ----------
    def visible_materials(self, uid, now=None):
        """Lessons the member may open now: own program, published, access active, program ready, day reached."""
        u = self.user(uid)
        if not u or not self.active(uid, now) or not self.program_ready(uid):
            return []
        return self.rows('SELECT * FROM materials WHERE program=? AND published=1 AND day<=? ORDER BY day,id', (u['program'], self.day(uid, now)))

    def today_materials(self, uid, now=None):
        day = self.day(uid, now)
        return [m for m in self.visible_materials(uid, now) if m['day'] == day]

    def finish(self, uid, material_id, now=None):
        now = time.time() if now is None else now
        return self.run('INSERT OR IGNORE INTO finished(uid,material_id,created) VALUES(?,?,?)', (uid, material_id, now)).rowcount

    def program_progress(self, uid):
        u = self.user(uid)
        total = self.rows('SELECT COUNT(*) n FROM materials WHERE program=? AND published=1', (u['program'],))[0]['n']
        done = self.rows('''SELECT COUNT(*) n FROM finished f JOIN materials m ON m.id=f.material_id
                            WHERE f.uid=? AND m.program=?''', (uid, u['program']))[0]['n']
        return done, total

    def assign_program(self, uid, program, now=None):
        now = time.time() if now is None else now
        if not self.rows('SELECT 1 FROM materials WHERE program=? AND published=1', (program,)):
            raise ValueError('В этой программе ещё нет опубликованных материалов.')
        self.run('UPDATE users SET program=?,started=?,assigned=? WHERE id=?', (program, now, now, uid))

    # ---------- Notifications planned by time (the bot's worker calls plan_reminders every loop) ----------
    def event_audience(self, e, now=None):
        """Members with access who can see this event: its stream, its tariff, or everyone with active access."""
        out = []
        for u in self.rows("SELECT id,stream_id FROM users WHERE until>0"):
            if not self.active(u['id'], now) or self.rows('SELECT 1 FROM staff WHERE uid=?', (u['id'],)):
                continue
            if e['stream_id'] and u['stream_id'] != e['stream_id']:
                continue
            if e['offer_id'] and not self.rows("SELECT 1 FROM orders WHERE uid=? AND offer_id=? AND status='approved'", (u['id'], e['offer_id'])):
                continue
            out.append(u['id'])
        return out

    def plan_reminders(self, now=None):
        """Enqueues time-based reminders. Every message has a key, so a repeated run never sends the same thing twice."""
        now = time.time() if now is None else now
        local = datetime.fromtimestamp(now, LOCAL_TZ)
        today = local.date().isoformat()
        made = 0

        def put(uid, body, key):
            nonlocal made
            made += self.run('INSERT OR IGNORE INTO jobs(uid,due,body,key) VALUES(?,?,?,?)', (uid, now, body, key)).rowcount

        # Live events: a day before and an hour before.
        for e in self.rows("SELECT * FROM events WHERE status<>'cancelled' AND starts>? AND starts<=?", (now, now + 86400)):
            when = datetime.fromtimestamp(e['starts'], LOCAL_TZ).strftime('%d.%m в %H:%M')
            soon = e['starts'] - now <= 3600
            for uid in self.event_audience(e, now):
                if soon:
                    put(uid, f"Через час эфир «{e['title']}». Ссылка — в приложении: План → Эфиры.", f"event:{e['id']}:1h:{int(e['starts'])}:{uid}")
                else:
                    put(uid, f"Завтра эфир «{e['title']}» — {when} (время Душанбе).", f"event:{e['id']}:24h:{int(e['starts'])}:{uid}")
        # Doctor's consultations: both sides, two hours before.
        for b in self.rows("""SELECT b.id,b.uid,b.format,s.starts,s.doctor FROM bookings b JOIN slots s ON s.id=b.slot_id
                              WHERE b.status='booked' AND s.starts>? AND s.starts<=?""", (now, now + 7200)):
            when = datetime.fromtimestamp(b['starts'], LOCAL_TZ).strftime('%H:%M')
            put(b['uid'], f'Сегодня в {when} консультация врача. Если планы изменились, перенесите запись в разделе «Здоровье».', f"booking:{b['id']}:2h:member")
            put(b['doctor'], f'Сегодня в {when} консультация: {self.user(b["uid"])["name"]}.', f"booking:{b['id']}:2h:doctor")
        for u in self.rows("SELECT id FROM users WHERE until>0 AND reminders=1"):
            uid = u['id']
            if self.rows('SELECT 1 FROM staff WHERE uid=?', (uid,)) or not self.active(uid, now) or not self.program_ready(uid):
                continue
            todays = self.today_materials(uid, now)
            # New training or podcast of the day — once per lesson.
            for m in todays:
                if m['kind'] in ('Тренировка', 'Подкаст'):
                    what = 'новая тренировка' if m['kind'] == 'Тренировка' else 'новый подкаст'
                    put(uid, f"Сегодня {what}: «{m['title']}». Откройте Your Way.", f"lesson:{m['id']}:{uid}")
            # Evening nudge for an unfinished training of today (after 19:00 Dushanbe), once a day.
            if local.hour >= 19:
                left = [m for m in todays if m['kind'] == 'Тренировка' and not self.rows('SELECT 1 FROM finished WHERE uid=? AND material_id=?', (uid, m['id']))]
                if left:
                    put(uid, f"Тренировка «{left[0]['title']}» ещё ждёт вас. Даже 10 минут сегодня — это шаг в своём ритме.", f'unfinished:{uid}:{today}')
            # Monthly wellbeing survey: a month after start and every 30 days after the last one (medical consent needed).
            if self.consent(uid, 'medical'):
                last = self.rows('SELECT MAX(created) t FROM checkins WHERE uid=?', (uid,))[0]['t'] or self.user(uid)['started'] or now
                if now - last >= 30 * 86400:
                    put(uid, 'Пора заполнить ежемесячный опрос самочувствия: Главная → «Как ты себя чувствуешь?». Это займёт минуту.',
                        f'survey:{uid}:{local.strftime("%Y-%m")}')
        return made

    def migrate_legacy(self, now=None):
        """Old bot data → the app's tables, once and reversibly. lessons → materials, completed → finished.
        Old tables stay untouched; every created row is recorded in legacy_migration so rollback_legacy() can remove it.
        reports (Telegram file ids) cannot become documents (no file bytes here) and are shown by the bot as they are."""
        now = time.time() if now is None else now
        made = 0
        with self.db:
            c = self.db
            for l in c.execute('SELECT program,day,body FROM lessons').fetchall():
                key = f"{l['program']}:{l['day']}"
                if c.execute("SELECT 1 FROM legacy_migration WHERE kind='lesson' AND source=?", (key,)).fetchone():
                    continue
                if c.execute('SELECT 1 FROM materials WHERE program=? AND day=?', (l['program'], l['day'])).fetchone():
                    continue  # the app already has a lesson for that day; keep it
                first = (l['body'] or '').strip().split('\n', 1)[0][:80] or f"День {l['day']}"
                mid = c.execute('INSERT INTO materials(program,day,title,kind,minutes,body) VALUES(?,?,?,?,?,?)',
                                (l['program'], l['day'], first, 'Лекция', 0, l['body'] or '')).lastrowid
                c.execute("INSERT INTO legacy_migration(kind,source,target,created) VALUES('lesson',?,?,?)", (key, str(mid), now))
                made += 1
            for r in c.execute('SELECT uid,program,day,created FROM completed').fetchall():
                key = f"{r['uid']}:{r['program']}:{r['day']}"
                if c.execute("SELECT 1 FROM legacy_migration WHERE kind='completed' AND source=?", (key,)).fetchone():
                    continue
                for m in c.execute('SELECT id FROM materials WHERE program=? AND day=?', (r['program'], r['day'])).fetchall():
                    if c.execute('INSERT OR IGNORE INTO finished(uid,material_id,created) VALUES(?,?,?)', (r['uid'], m['id'], r['created'] or now)).rowcount:
                        c.execute("INSERT INTO legacy_migration(kind,source,target,created) VALUES('completed',?,?,?)",
                                  (key, f"{r['uid']}:{m['id']}", now))
                        made += 1
        return made

    def rollback_legacy(self):
        """Undo migrate_legacy(): removes only the rows it created (finished marks, then lessons nobody has finished since)."""
        removed = 0
        with self.db:
            c = self.db
            for r in c.execute("SELECT id,target FROM legacy_migration WHERE kind='completed'").fetchall():
                uid, mid = r['target'].split(':')
                removed += c.execute('DELETE FROM finished WHERE uid=? AND material_id=?', (int(uid), int(mid))).rowcount
                c.execute('DELETE FROM legacy_migration WHERE id=?', (r['id'],))
            for r in c.execute("SELECT id,target FROM legacy_migration WHERE kind='lesson'").fetchall():
                removed += c.execute('DELETE FROM materials WHERE id=? AND id NOT IN (SELECT material_id FROM finished)', (int(r['target']),)).rowcount
                c.execute('DELETE FROM legacy_migration WHERE id=?', (r['id'],))
        return removed

    # ---------- Access: grace period and stream start ----------
    def grace_days(self):
        try:
            return max(0, min(30, int(self.setting('grace_days', '0') or 0)))
        except ValueError:
            return 0

    def active(self, uid, now=None):
        """Access continues for grace_days after the paid date (0 = no grace)."""
        u = self.user(uid); now = time.time() if now is None else now
        return bool(u and u['until'] > 0 and u['until'] + self.grace_days() * 86400 > now)

    def in_grace(self, uid, now=None):
        u = self.user(uid); now = time.time() if now is None else now
        return bool(u and 0 < u['until'] <= now < u['until'] + self.grace_days() * 86400)

    def renewal_base(self, u, now):
        """Renewal continues from the paid end date while access is active or in grace; grace days are not free."""
        return u['until'] if u['until'] > 0 and now < u['until'] + self.grace_days() * 86400 else now

    def grant(self, uid, days, now=None):
        now = time.time() if now is None else now
        u = self.user(uid)
        if not u or not 1 <= days <= 366:
            raise ValueError('Участник не найден или срок вне диапазона 1–366 дней.')
        until = self.renewal_base(u, now) + days * 86400
        self.run('UPDATE users SET until=?, started=? WHERE id=?', (until, u['started'] or now, uid))
        return until

    def day(self, uid, now=None):
        """0 until the member's stream starts: everything stays locked before the start date."""
        u = self.user(uid); now = time.time() if now is None else now
        if u and u['started'] and u['started'] > now:
            return 0
        return super().day(uid, now)

    def join_stream(self, uid, sid, now=None):
        now = time.time() if now is None else now
        with self.db:
            s = self.db.execute("SELECT * FROM streams WHERE id=? AND status='open'", (sid,)).fetchone()
            if not s:
                raise ValueError('Поток закрыт или не найден')
            taken = self.db.execute('SELECT COUNT(*) FROM users WHERE stream_id=? AND id<>?', (sid, uid)).fetchone()[0]
            if s['capacity'] and taken >= s['capacity']:
                raise ValueError('В потоке нет свободных мест')
            # Stream defines program and day 1; members who join late start from the stream's day, not their own.
            self.db.execute('UPDATE users SET stream_id=?,program=?,started=?,assigned=? WHERE id=?', (sid, s['program'], s['starts'], now, uid))
        return dict(s)

    def auto_join(self, uid, now=None):
        """First paid access: put the member into the nearest open auto-join stream with a free place."""
        if self.user(uid)['stream_id']:
            return None
        for s in self.rows("SELECT * FROM streams WHERE status='open' AND auto_join=1 ORDER BY starts"):
            try:
                return self.join_stream(uid, s['id'], now)
            except ValueError:
                continue
        return None

    def setting(self, key, default=''):
        r = self.rows('SELECT value FROM settings WHERE key=?', (key,))
        return r[0]['value'] if r else default

    def set_setting(self, key, value):
        self.run('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (key, value))

    def program_ready(self, uid):
        """Manual mode: the member waits until staff assigns a program. Auto mode keeps the previous behaviour."""
        u = self.user(uid)
        return bool(u and (self.setting('program_assignment', 'auto') == 'auto' or u['assigned']))

    def partner_code(self, uid):
        r = self.rows('SELECT code FROM partners WHERE uid=?', (uid,))
        if r:
            return r[0]['code']
        code = secrets.token_hex(4)
        self.run('INSERT INTO partners(uid,code,created) VALUES(?,?,?)', (uid, code, time.time()))
        return code

    def attribute(self, uid, code, source):
        """First touch wins. Only new members without paid orders; no self-referral; partner role must be active."""
        code = (code or '').strip()
        if code.startswith('ref_'):
            code = code[4:]
        if not code or len(code) > 32:
            return False
        p = self.rows("SELECT p.uid FROM partners p JOIN staff s ON s.uid=p.uid AND s.role='partner' WHERE p.code=?", (code,))
        if not p or p[0]['uid'] == uid:
            return False
        if self.rows('SELECT 1 FROM staff WHERE uid=?', (uid,)) or self.rows("SELECT 1 FROM orders WHERE uid=? AND status='approved'", (uid,)):
            return False
        cur = self.run('INSERT OR IGNORE INTO referrals(uid,partner,created,source) VALUES(?,?,?,?)', (uid, p[0]['uid'], time.time(), source))
        return cur.rowcount == 1

    def accrue_commission(self, order, now):
        """Called inside the order-approval transaction. UNIQUE(order_id) makes it idempotent."""
        percent = self.setting('partner_percent', '')
        if not percent:
            return
        ref = self.db.execute('SELECT partner FROM referrals WHERE uid=?', (order['uid'],)).fetchone()
        if not ref:
            return
        hold = float(self.setting('partner_hold_days', '14') or 0)
        amount = round(order['amount'] * float(percent) / 100)
        if amount > 0:
            self.db.execute('INSERT OR IGNORE INTO commissions(partner,order_id,uid,base_amount,amount,currency,percent,created,available_at) VALUES(?,?,?,?,?,?,?,?,?)',
                            (ref['partner'], order['id'], order['uid'], order['amount'], amount, order['currency'], float(percent), now, now + hold * 86400))

    @staticmethod
    def merge(intervals):
        """Union of [start, end] intervals: unique watched time, rewatching does not inflate it."""
        out = []
        for a, b in sorted((float(a), float(b)) for a, b in intervals if b > a):
            if out and a <= out[-1][1] + 0.5:
                out[-1][1] = max(out[-1][1], b)
            else:
                out.append([a, b])
        return out

    def watch_summary(self, uid, mid, duration):
        rows = self.rows('SELECT * FROM watch_sessions WHERE uid=? AND material_id=? ORDER BY updated', (uid, mid))
        if not rows:
            return None
        cov = self.merge([iv for r in rows for iv in json.loads(r['coverage'])])
        watched = sum(b - a for a, b in cov)
        pct = min(100, round(watched / duration * 100)) if duration else 0
        return {'sessions': len(rows), 'watched': round(watched), 'percent': pct, 'coverage': cov,
                'last_position': rows[-1]['last_position'], 'last_viewed': rows[-1]['updated'],
                'pauses': sum(r['pauses'] for r in rows), 'seeks': sum(r['seeks'] for r in rows),
                'max_rate': max(r['max_rate'] for r in rows), 'completed': pct >= 90}

    def media_secret(self):
        s = self.setting('media_secret', '')
        if not s:
            s = secrets.token_hex(32)
            self.run('INSERT OR IGNORE INTO settings VALUES(?,?)', ('media_secret', s))
            s = self.setting('media_secret')
        return s

    def purge_videos(self, folder, retention_days, now=None):
        """Delete video files retention_days after the trainer's answer, or twice that if never answered."""
        now = time.time() if now is None else now
        rows = self.rows('''SELECT id,file FROM video_reports WHERE deleted IS NULL AND
            ((reviewed IS NOT NULL AND reviewed<?) OR (reviewed IS NULL AND created<?))''',
                         (now - retention_days * 86400, now - 2 * retention_days * 86400))
        for r in rows:
            self.delete_video_file(folder, r['id'], r['file'], now)
        return len(rows)

    def delete_video_file(self, folder, vid, name, now=None):
        if name:
            try:
                (Path(folder) / name).unlink()
            except FileNotFoundError:
                pass
        self.run('UPDATE video_reports SET deleted=?,file=NULL WHERE id=?', (time.time() if now is None else now, vid))

    def free_consultations(self, uid, now=None):
        now = time.time() if now is None else now
        a = self.rows('SELECT consultations FROM account WHERE uid=?', (uid,))
        # Every booking that is not closed holds a consultation, also after its start time until the doctor marks it
        # done (which spends it) or it is cancelled — otherwise one paid consultation could be booked twice.
        held = self.rows("SELECT COUNT(*) n FROM bookings WHERE uid=? AND status='booked'", (uid,))[0]['n']
        return (a[0]['consultations'] if a else 0) - held

    def log(self, actor, action, target=0):
        self.run('INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)',
                 (actor, action, target, time.time()))

    def code(self, uid):
        code = secrets.token_urlsafe(18)
        self.run('DELETE FROM codes WHERE uid=? OR expires<?', (uid, time.time()))
        self.run('INSERT INTO codes VALUES(?,?,?)', (digest(code), uid, time.time()+300))
        return code

    def session(self, uid):
        token = secrets.token_urlsafe(32)
        self.run('DELETE FROM sessions WHERE expires<?', (time.time(),))
        self.run('INSERT INTO sessions VALUES(?,?,?)', (digest(token), uid, time.time()+43200))
        return token

    def redeem(self, code):
        with self.db:
            row = self.db.execute('DELETE FROM codes WHERE hash=? AND expires>? RETURNING uid',
                                  (digest(code), time.time())).fetchone()
        return row['uid'] if row else None

    @staticmethod
    def check_file(path):
        """True if the SQLite file opens and passes integrity_check."""
        try:
            with closing(sqlite3.connect(f'file:{Path(path).as_posix()}?mode=ro', uri=True)) as c:
                return c.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
        except sqlite3.Error:
            return False

    def backup(self, directory, keep_days=30, external=None, now=None, uploads=None):
        """Daily snapshot (receipts and documents live inside the DB): verified, pruned, optionally copied to an
        external folder (mounted disk or synced cloud folder). Result is stored for the admin overview."""
        import shutil
        now = time.time() if now is None else now
        folder = Path(directory); folder.mkdir(parents=True, exist_ok=True)
        day = time.strftime('%Y-%m-%d', time.localtime(now)); target = folder / f'{day}.sqlite3'
        status = {'time': now, 'file': target.name, 'ok': True, 'external': None, 'error': ''}
        try:
            if not target.exists():
                tmp = folder / f'{day}.sqlite3.part'
                with closing(sqlite3.connect(tmp)) as dest:
                    self.db.backup(dest)
                    dest.execute('PRAGMA journal_mode=DELETE')  # one self-contained file, no -wal/-shm beside it
                if not self.check_file(tmp):
                    tmp.replace(folder / f'{day}.bad.sqlite3'); raise RuntimeError('копия не прошла проверку целостности')
                tmp.replace(target)
            elif not self.check_file(target):  # a copy made earlier (e.g. by an older version) is verified too
                raise RuntimeError('сегодняшняя копия не прошла проверку целостности')
            status['size'] = target.stat().st_size
            for old in folder.glob('????-??-??.sqlite3'):  # keep_days of history, never today's
                try:
                    if keep_days and now - time.mktime(time.strptime(old.stem, '%Y-%m-%d')) > keep_days * 86400:
                        old.unlink()
                except ValueError:
                    pass
            if uploads is not None:  # videos and other uploaded files: same day, same rotation, verified by hash
                fs = self.backup_files(uploads, folder, day, keep_days, now)
                status['files'] = fs['files']; status['files_size'] = fs['size']
            if external:
                ext = Path(external); ext.mkdir(parents=True, exist_ok=True)
                if uploads is not None:
                    status['external_files'] = self.copy_file_backup(folder, day, ext)
                if not (ext / target.name).exists():
                    shutil.copy2(target, ext / (target.name + '.part')); (ext / (target.name + '.part')).replace(ext / target.name)
                status['external'] = self.check_file(ext / target.name)
                if not status['external']:
                    status['ok'] = False; status['error'] = 'внешняя копия не прошла проверку'
        except (OSError, RuntimeError, sqlite3.Error) as e:
            status.update(ok=False, error=str(e)[:200])
        self.set_setting('backup_last', json.dumps(status, ensure_ascii=False))
        return status

    # ---------- Uploaded files (video reports, lesson videos): content-addressed, deduplicated ----------
    @staticmethod
    def _sha(path):
        h = hashlib.sha256()
        with open(path, 'rb') as f:
            for chunk in iter(lambda: f.read(1024 * 1024), b''):
                h.update(chunk)
        return h.hexdigest()

    def backup_files(self, uploads, folder, day, keep_days=30, now=None):
        """<folder>/files/<sha256> holds each file once; <folder>/<day>.files.json lists path → hash, size.
        A day's manifest is written only after every blob was copied and re-hashed. Unreferenced blobs are pruned."""
        import shutil
        now = time.time() if now is None else now
        uploads, folder = Path(uploads), Path(folder)
        blobs = folder / 'files'; blobs.mkdir(parents=True, exist_ok=True)
        manifest = {}
        if uploads.exists():
            for f in sorted(uploads.rglob('*')):
                if not f.is_file() or f.name.endswith('.part'):
                    continue
                sha = self._sha(f)
                blob = blobs / sha
                if not blob.exists():
                    shutil.copy2(f, blobs / (sha + '.part'))
                    if self._sha(blobs / (sha + '.part')) != sha:
                        (blobs / (sha + '.part')).unlink(); raise RuntimeError(f'копия файла {f.name} не совпала с оригиналом')
                    (blobs / (sha + '.part')).replace(blob)
                manifest[f.relative_to(uploads).as_posix()] = {'sha256': sha, 'size': f.stat().st_size}
        out = folder / f'{day}.files.json'
        (folder / (out.name + '.part')).write_text(json.dumps({'created': now, 'files': manifest}, ensure_ascii=False), encoding='utf-8')
        (folder / (out.name + '.part')).replace(out)
        keep = set()
        for m in folder.glob('????-??-??.files.json'):
            try:
                if m != out and keep_days and now - time.mktime(time.strptime(m.name[:10], '%Y-%m-%d')) > keep_days * 86400:
                    m.unlink(); continue
                keep |= {v['sha256'] for v in json.loads(m.read_text(encoding='utf-8'))['files'].values()}
            except (ValueError, KeyError, OSError):
                continue
        for b in blobs.iterdir():
            if b.is_file() and b.name not in keep:
                b.unlink()
        return {'files': len(manifest), 'size': sum(v['size'] for v in manifest.values())}

    @staticmethod
    def verify_files(folder, day_or_manifest):
        """Every file of a day's manifest is present and has its recorded hash. Returns a list of problems (empty = ok)."""
        folder = Path(folder)
        m = Path(day_or_manifest) if str(day_or_manifest).endswith('.json') else folder / f'{day_or_manifest}.files.json'
        try:
            files = json.loads(m.read_text(encoding='utf-8'))['files']
        except (OSError, ValueError, KeyError):
            return ['нет списка файлов за этот день']
        problems = []
        for rel, v in files.items():
            blob = folder / 'files' / v['sha256']
            if not blob.exists():
                problems.append(f'нет файла {rel}')
            elif Service._sha(blob) != v['sha256']:
                problems.append(f'файл {rel} повреждён')
        return problems

    def copy_file_backup(self, folder, day, external):
        import shutil
        folder, external = Path(folder), Path(external)
        m = folder / f'{day}.files.json'
        if not m.exists():
            return False
        (external / 'files').mkdir(parents=True, exist_ok=True)
        for v in json.loads(m.read_text(encoding='utf-8'))['files'].values():
            dst = external / 'files' / v['sha256']
            if not dst.exists():
                shutil.copy2(folder / 'files' / v['sha256'], external / 'files' / (v['sha256'] + '.part'))
                (external / 'files' / (v['sha256'] + '.part')).replace(dst)
        shutil.copy2(m, external / m.name)
        return not self.verify_files(external, day)

    @staticmethod
    def restore_files(folder, day_or_manifest, target_uploads):
        """Puts a day's files back into target_uploads after checking every hash. The current folder is kept aside."""
        import shutil
        folder, target = Path(folder), Path(target_uploads)
        problems = Service.verify_files(folder, day_or_manifest)
        if problems:
            raise ValueError('Копия файлов неполная: ' + '; '.join(problems[:5]))
        m = Path(day_or_manifest) if str(day_or_manifest).endswith('.json') else folder / f'{day_or_manifest}.files.json'
        files = json.loads(m.read_text(encoding='utf-8'))['files']
        kept = None
        if target.exists() and any(target.rglob('*')):
            kept = target.with_name(f'{target.name}.before-restore-{time.strftime("%Y%m%d-%H%M%S")}')
            target.rename(kept)
        for rel, v in files.items():
            dst = target / rel; dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(folder / 'files' / v['sha256'], dst)
        return kept, len(files)

    @staticmethod
    def restore(backup_file, target_db):
        """Replace target_db with a verified backup; the current DB is kept next to it. Server must be stopped."""
        import shutil
        backup_file, target_db = Path(backup_file), Path(target_db)
        if not Service.check_file(backup_file):
            raise ValueError('Файл копии повреждён или не является базой Your Way')
        with closing(sqlite3.connect(f'file:{backup_file.as_posix()}?mode=ro', uri=True)) as c:
            if not c.execute("SELECT 1 FROM sqlite_master WHERE name='users'").fetchone():
                raise ValueError('В файле нет таблиц Your Way')
        kept = None
        if target_db.exists():
            kept = target_db.with_name(f'{target_db.stem}.before-restore-{time.strftime("%Y%m%d-%H%M%S")}{target_db.suffix}')
            with closing(sqlite3.connect(target_db)) as src, closing(sqlite3.connect(kept)) as dst:
                src.backup(dst)  # consistent copy including WAL content
                dst.execute('PRAGMA journal_mode=DELETE')
        for side in ('-wal', '-shm'):
            p = target_db.with_name(target_db.name + side)
            if p.exists():
                p.unlink()
        shutil.copy2(backup_file, target_db)
        return kept

    def erase_member(self, uid, video_dirs=(), now=None):
        """Delete a member's personal data on request. Kept: orders and commissions (accounting) with the name removed.
        Backups still contain the data until they rotate out (keep_days)."""
        now = time.time() if now is None else now
        files = []
        with self.db:
            c = self.db
            for t in ('measurements', 'checkins', 'answers', 'food_entries', 'activity', 'documents', 'reactions', 'finished',
                      'watch_sessions', 'sessions', 'codes', 'referrals',
                      # legacy bot tables and the revision's own tables
                      'completed', 'reports', 'consents', 'nutrition_targets', 'food_prefs', 'menus', 'step_goals',
                      'step_proofs', 'ai_calls'):
                c.execute(f'DELETE FROM {t} WHERE uid=?', (uid,))
            files = [r['file'] for r in c.execute('SELECT file FROM video_reports WHERE uid=? AND file IS NOT NULL', (uid,))]
            # Messages about her: her own queue, and staff notices that carry her booking (they contain the name).
            for b in c.execute('SELECT id FROM bookings WHERE uid=?', (uid,)).fetchall():
                c.execute("UPDATE jobs SET body='[данные удалены]' WHERE key LIKE ?", (f"booking:{b['id']}:%",))
            c.execute("UPDATE jobs SET body='[данные удалены]' WHERE uid=?", (uid,))
            c.execute('DELETE FROM video_reports WHERE uid=?', (uid,))
            c.execute("UPDATE bookings SET status='cancelled',changed=? WHERE uid=? AND status='booked'", (now, uid))
            c.execute("UPDATE jobs SET status='cancelled' WHERE uid=? AND status='pending'", (uid,))
            c.execute("UPDATE community SET status='remove_requested',updated=?,note='Удаление данных' WHERE uid=? AND status='member'", (now, uid))
            c.execute("UPDATE account SET consent=NULL,height=NULL,about='' WHERE uid=?", (uid,))
            c.execute("UPDATE users SET name='Данные удалены',goal='',start_weight=NULL,state='',reminders=0 WHERE id=?", (uid,))
            c.execute('INSERT INTO audit(actor,action,target,created) VALUES(?,?,?,?)', (0, 'member_erased', uid, now))
        for name in files:
            for d in video_dirs:
                p = Path(d) / name
                if p.exists():
                    p.unlink()
        return len(files)

    def purge_receipts(self, retention_days, now=None):
        """Optional: drop receipt files of decided orders after retention_days (0 = keep). Order records stay."""
        if not retention_days:
            return 0
        now = time.time() if now is None else now
        return self.run("UPDATE orders SET receipt=NULL WHERE receipt IS NOT NULL AND status IN ('approved','rejected') AND decided<?",
                        (now - retention_days * 86400,)).rowcount

    def demo_consents(self):
        """Demo only: fictional participants who filled the intake have both consents, so every screen can be tried."""
        for r in self.rows('SELECT uid,consent FROM account WHERE consent IS NOT NULL'):
            for kind in ('personal', 'medical'):
                self.run("INSERT OR IGNORE INTO consents(uid,kind,granted,version) VALUES(?,?,?,'демо')", (r['uid'], kind, r['consent']))

    def seed_demo(self):
        self.run("INSERT OR IGNORE INTO offers(id,title,kind,amount,currency,days,consultations) VALUES(1,'Подписка на 30 дней','subscription',24900,'TJS',30,0)")
        self.run("INSERT OR IGNORE INTO offers(id,title,kind,amount,currency,days,consultations) VALUES(2,'Консультация врача','consultation',18000,'TJS',0,1)")
        self.run("INSERT OR IGNORE INTO offers(id,title,kind,amount,currency,days,consultations,service) VALUES(3,'Персональный расчёт питания','service',15000,'TJS',0,0,'nutrition')")
        # Demo-only additions that are safe to apply to an already seeded preview database.
        self.register(1003, 'Новая участница')
        self.register(9004, 'Партнёр')
        self.run("INSERT OR IGNORE INTO staff VALUES(9004,'partner')")
        self.run("INSERT OR IGNORE INTO partners(uid,code,created) VALUES(9004,'demo',?)", (time.time(),))
        for key, value in (('partner_percent', '10'), ('partner_hold_days', '14')):
            self.run('INSERT OR IGNORE INTO settings VALUES(?,?)', (key, value))  # demo-only example terms
        self.run("INSERT OR IGNORE INTO referrals(uid,partner,created,source) VALUES(1003,9004,?,'demo')", (time.time(),))
        if not self.rows('SELECT 1 FROM questions'):
            # Demo questions follow the Figma intake screen; a real project starts empty and the admin adds its own.
            demo_q = [('intake', 'choice', 'Опыт тренировок', '', ['Начинаю', 'Занималась раньше', 'Тренируюсь регулярно'], 1, None, None),
                      ('intake', 'choice', 'Сколько дней удобно заниматься?', '', ['2 раза в неделю', '3 раза в неделю', '4–5 раз в неделю'], 1, None, None),
                      ('intake', 'multi', 'Что хочется получить', 'Можно выбрать несколько', ['Больше энергии', 'Сила и тонус', 'Снижение веса', 'Гибкость', 'Спокойный сон'], 0, None, None),
                      ('intake', 'textarea', 'Что важно учесть?', 'Травмы, ограничения, режим дня — всё, что поможет тренеру', [], 0, None, None),
                      ('checkin', 'number', 'Сколько часов спали прошлой ночью?', '', [], 0, 0, 24),
                      ('checkin', 'yesno', 'Были ли неприятные ощущения во время занятий?', 'Если да — напишите тренеру', [], 0, None, None)]
            for pos, (form, kind, label, help_, opts, req, lo, hi) in enumerate(demo_q):
                self.run('INSERT INTO questions(form,kind,label,help,options,required,min,max,position,updated) VALUES(?,?,?,?,?,?,?,?,?,?)',
                         (form, kind, label, help_, json.dumps(opts, ensure_ascii=False), req, lo, hi, pos, time.time()))
        if not self.rows('SELECT 1 FROM slots'):
            day = time.time() // 86400 * 86400
            for d in range(1, 6):
                for hour in (5, 6, 10):  # 10:00, 11:00, 15:00 in Dushanbe (UTC+5)
                    self.run('INSERT INTO slots(doctor,starts,minutes,created) VALUES(?,?,?,?)', (9003, day + d*86400 + hour*3600, 30, time.time()))
        if self.rows('SELECT 1 FROM settings WHERE key=?', ('demo_seeded',)):
            return
        now=time.time()
        for uid,name,role in [(1001,'Амина','member'),(1002,'Мадина','member'),(9001,'Администратор','admin'),(9002,'Тренер','trainer'),(9003,'Доктор','doctor')]:
            self.register(uid,name)
            if role!='member':
                self.run('INSERT OR REPLACE INTO staff VALUES(?,?)',(uid,role))
            else:
                self.grant(uid,30)
                self.run('UPDATE users SET started=?,goal=?,start_weight=? WHERE id=?',
                         (now-4*86400,'Больше энергии и регулярного движения',68.5,uid))
                self.run('INSERT OR REPLACE INTO account(uid,consent,height) VALUES(?,?,?)',(uid,now,165))
                for i,w in enumerate([68.5,68.3,68.2]):
                    self.run('INSERT INTO measurements(uid,created,weight,waist) VALUES(?,?,?,?)',
                             (uid,now-(6-i*2)*86400,w,78-i*.5))
        for staff in (9002,9003):
            self.run('INSERT OR IGNORE INTO assignments VALUES(?,?)',(staff,1001))
        titles=[('Добро пожаловать','Лекция',8),('Мягкий старт','Тренировка',25),('Свободное движение','Растяжка',12),('Привычки на каждый день','Лекция',10),('Сила и баланс','Тренировка',30),('Восстановление','Растяжка',15),('Итоги первой недели','Лекция',8)]
        for day,(title,kind,minutes) in enumerate(titles,1):
            self.run('INSERT INTO materials(program,day,title,kind,minutes,body) VALUES(?,?,?,?,?,?)',
                     ('basic',day,title,kind,minutes,'Демонстрационный материал. В рабочей программе организатор добавит сюда инструкцию и видео.'))
        self.run('INSERT INTO settings VALUES(?,?)',('demo_seeded','1'))
        self.demo_consents()
