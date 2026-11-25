import sqlite3
import time
from pathlib import Path


class Store:
    def __init__(self, path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, goal TEXT DEFAULT '',
          start_weight REAL, until REAL DEFAULT 0, started REAL DEFAULT 0,
          program TEXT DEFAULT 'basic', state TEXT DEFAULT '', reminders INTEGER DEFAULT 1);
        CREATE TABLE IF NOT EXISTS measurements(id INTEGER PRIMARY KEY, uid INTEGER,
          created REAL, weight REAL, waist REAL);
        CREATE TABLE IF NOT EXISTS completed(uid INTEGER, program TEXT, day INTEGER,
          created REAL, PRIMARY KEY(uid,program,day));
        CREATE TABLE IF NOT EXISTS lessons(program TEXT, day INTEGER, body TEXT,
          PRIMARY KEY(program,day));
        CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY, uid INTEGER, file_id TEXT, title TEXT);
        CREATE TABLE IF NOT EXISTS jobs(id INTEGER PRIMARY KEY, uid INTEGER, due REAL,
          body TEXT, status TEXT DEFAULT 'pending', attempts INTEGER DEFAULT 0, key TEXT UNIQUE);
        ''')
        self.db.commit()

    def run(self, sql, args=()):
        cur = self.db.execute(sql, args)
        self.db.commit()
        return cur

    def rows(self, sql, args=()):
        return self.db.execute(sql, args).fetchall()

    def user(self, uid):
        return self.db.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()

    def register(self, uid, name):
        self.run('INSERT OR IGNORE INTO users(id,name) VALUES(?,?)', (uid, name))

    def active(self, uid, now=None):
        u = self.user(uid)
        return bool(u and u['until'] > (time.time() if now is None else now))

    def grant(self, uid, days, now=None):
        now = time.time() if now is None else now
        u = self.user(uid)
        if not u or not 1 <= days <= 366:
            raise ValueError('Участник не найден или срок вне диапазона 1–366 дней.')
        until = max(now, u['until']) + days * 86400
        self.run('UPDATE users SET until=?, started=? WHERE id=?',
                 (until, u['started'] or now, uid))
        return until

    def day(self, uid, now=None):
        u = self.user(uid)
        now = time.time() if now is None else now
        return max(1, int((now - u['started']) // 86400) + 1) if u['started'] else 1

    def enqueue(self, uid, due, body, key=None):
        self.run('INSERT OR IGNORE INTO jobs(uid,due,body,key) VALUES(?,?,?,?)',
                 (uid, due, body, key))
