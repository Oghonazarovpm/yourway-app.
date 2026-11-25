"""Shared application storage, additive migrations, browser login codes."""
import hashlib
import json
from contextlib import closing
import secrets
import sqlite3
import time
from pathlib import Path
from store import Store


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
        self.db.commit()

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
        held = self.rows("SELECT COUNT(*) n FROM bookings b JOIN slots s ON s.id=b.slot_id WHERE b.uid=? AND b.status='booked' AND s.starts>?", (uid, now))[0]['n']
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

    def backup(self, directory, keep_days=30, external=None, now=None):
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
            if external:
                ext = Path(external); ext.mkdir(parents=True, exist_ok=True)
                if not (ext / target.name).exists():
                    shutil.copy2(target, ext / (target.name + '.part')); (ext / (target.name + '.part')).replace(ext / target.name)
                status['external'] = self.check_file(ext / target.name)
                if not status['external']:
                    status['ok'] = False; status['error'] = 'внешняя копия не прошла проверку'
        except (OSError, RuntimeError, sqlite3.Error) as e:
            status.update(ok=False, error=str(e)[:200])
        self.set_setting('backup_last', json.dumps(status, ensure_ascii=False))
        return status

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
                      'watch_sessions', 'sessions', 'codes', 'referrals'):
                c.execute(f'DELETE FROM {t} WHERE uid=?', (uid,))
            files = [r['file'] for r in c.execute('SELECT file FROM video_reports WHERE uid=? AND file IS NOT NULL', (uid,))]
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

    def seed_demo(self):
        self.run("INSERT OR IGNORE INTO offers(id,title,kind,amount,currency,days,consultations) VALUES(1,'Подписка на 30 дней','subscription',24900,'TJS',30,0)")
        self.run("INSERT OR IGNORE INTO offers(id,title,kind,amount,currency,days,consultations) VALUES(2,'Консультация врача','consultation',18000,'TJS',0,1)")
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
