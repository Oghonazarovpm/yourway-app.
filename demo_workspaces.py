"""Public demo isolation: every visitor gets their own demo workspace — a separate SQLite database and file folder,
seeded with the demo data. The workspace is addressed only by a random 256-bit secret kept in an HttpOnly cookie;
on disk the folder is named by a hash of the secret, so the secret itself is never stored. Demo roles (participant,
admin, trainer, doctor, partner) exist only inside a workspace, so switching roles never reaches another visitor.
A workspace and everything in it (receipts, videos, answers, unfinished orders) is deleted 24 hours after creation.
"""
import contextvars
import hashlib
import json
import os
import re
import secrets
import shutil
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from service import Service

COOKIE = 'yw_demo'
CURRENT = contextvars.ContextVar('demo_workspace', default=None)
_SECRET = re.compile(r'[0-9a-f]{64}')


class LimitError(Exception):
    def __init__(self, message, status):
        super().__init__(message); self.message, self.status = message, status


class QuotaError(LimitError):
    pass


def folder_usage(folder, receipts):
    """Stored visitor data: finished uploads (not in-flight .part files, not shared demo clips, which are hard links)
    plus receipts kept in SQLite."""
    up = Path(folder) / 'uploads'
    files = sum(f.stat().st_size for f in up.rglob('*')
                if f.is_file() and not f.name.endswith('.part') and f.stat().st_nlink == 1) if up.exists() else 0
    return files + receipts


class Workspace:
    def __init__(self, folder, created):
        self.folder, self.created = Path(folder), created
        self.db = Service(self.folder / 'demo.sqlite3')
        self.used = None      # stored bytes, kept current by commits; counted from disk when unknown
        self.reserved = 0     # bytes of uploads still in flight

    def uploads_bytes(self):
        return folder_usage(self.folder, self.db.rows('SELECT COALESCE(SUM(LENGTH(receipt)),0) n FROM orders')[0]['n'])

    def usage(self):
        if self.used is None:
            self.used = self.uploads_bytes()
        return self.used


class CurrentDB:
    """Stands in for the single `db` of the app: every call goes to the workspace of the current request."""
    def __getattr__(self, name):
        w = CURRENT.get()
        if w is None:
            raise RuntimeError('No demo workspace bound to this request')
        return getattr(w.db, name)


class Workspaces:
    def __init__(self, root, seed, ttl=86400, max_live=100, per_ip_hour=10):
        self.root = Path(root); self.root.mkdir(parents=True, exist_ok=True)
        self.seed, self.ttl, self.max_live, self.per_ip_hour = seed, ttl, max_live, per_ip_hour
        self._open, self._created_by = {}, {}
        self.reserved, self._total, self._total_at = 0, None, 0.0
        self.workspace_cap, self.total_cap = float('inf'), float('inf')

    # ---- storage accounting ----
    # Every accepted byte is reserved before it is written, against both limits, in one synchronous step. The server
    # runs on one event loop, so no other request can run between the check and the reservation, and parallel
    # uploads cannot overshoot. A stored upload turns its reservation into stored bytes (commit); an error,
    # a refusal or a dropped connection gives the reservation back (release).
    def total_used(self, now=None):
        now = time.time() if now is None else now
        if self._total is None or now - self._total_at > 60:
            total = sum(w.usage() for w in self._open.values())
            for p in self.live():
                if p.name not in self._open:
                    total += self._closed_usage(p)
            self._total, self._total_at = total, now
        return self._total

    @staticmethod
    def _closed_usage(folder):
        try:
            with closing(sqlite3.connect(f'file:{folder / "demo.sqlite3"}?mode=ro', uri=True)) as c:
                receipts = c.execute('SELECT COALESCE(SUM(LENGTH(receipt)),0) FROM orders').fetchone()[0]
        except sqlite3.Error:
            receipts = 0
        return folder_usage(folder, receipts)

    def reserve(self, w, n):
        if w.usage() + w.reserved + n > self.workspace_cap:
            raise QuotaError('Место для файлов в этом демо закончилось. Удалите что-нибудь или начните демо заново завтра.', 507)
        if self.total_used() + self.reserved + n > self.total_cap:
            raise QuotaError('Место для файлов в демо закончилось — попробуйте позже.', 507)
        w.reserved += n; self.reserved += n

    def release(self, w, n):
        w.reserved -= n; self.reserved -= n

    def commit(self, w, reserved, delta):
        """The upload is stored: give back its reservation and count `delta` (stored bytes minus replaced bytes)."""
        self.release(w, reserved)
        self.adjust(w, delta)

    def adjust(self, w, delta):
        w.used = w.usage() + delta
        if self._total is not None:
            self._total += delta

    @staticmethod
    def _key(secret):
        return hashlib.sha256(secret.encode()).hexdigest()[:40]

    def _created(self, folder):
        try:
            return float(json.loads((folder / 'meta.json').read_text(encoding='utf-8'))['created'])
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def get(self, secret, now=None):
        """The workspace for this secret, or None if the secret is malformed, unknown or expired."""
        now = time.time() if now is None else now
        if not isinstance(secret, str) or not _SECRET.fullmatch(secret):
            return None
        key = self._key(secret)
        w = self._open.get(key)
        if w is None:
            created = self._created(self.root / key)
            if created is None:
                return None
            w = self._open[key] = Workspace(self.root / key, created)
        if now - w.created > self.ttl:
            self._drop(key); return None
        return w

    def create(self, ip, now=None):
        now = time.time() if now is None else now
        hits = [t for t in self._created_by.get(ip, []) if now - t < 3600]
        if len(hits) >= self.per_ip_hour:
            raise LimitError('Слишком много новых демо с одного адреса. Попробуйте через час.', 429)
        if len(self.live()) >= self.max_live:
            self.sweep(now)
            if len(self.live()) >= self.max_live:
                raise LimitError('Демо сейчас заполнено. Попробуйте немного позже.', 503)
        secret = secrets.token_hex(32)
        key = self._key(secret)
        folder = self.root / key
        folder.mkdir()
        w = Workspace(folder, now)
        try:
            self.seed(w)
        except BaseException:
            w.db.db.close(); shutil.rmtree(folder, ignore_errors=True); raise
        (folder / 'meta.json').write_text(json.dumps({'created': now}), encoding='utf-8')  # written last: half-made folders are never served
        self._open[key] = w
        hits.append(now); self._created_by[ip] = hits
        return secret, w

    def live(self):
        return [p for p in self.root.iterdir() if p.is_dir() and (p / 'meta.json').exists()]

    def total_bytes(self):
        return sum(f.stat().st_size for f in self.root.rglob('*') if f.is_file() and f.stat().st_nlink == 1)

    def _drop(self, key):
        w = self._open.pop(key, None)
        if w:
            w.db.db.close()
            self.reserved -= w.reserved; w.reserved = 0
        shutil.rmtree(self.root / key, ignore_errors=True)
        self._total = None

    def sweep(self, now=None):
        """Deletes expired workspaces (with all their data) and leftovers of interrupted creations."""
        now = time.time() if now is None else now
        for p in list(self.root.iterdir()):
            if not p.is_dir():
                continue
            created = self._created(p)
            if (created is None and now - p.stat().st_mtime > 600) or (created is not None and now - created > self.ttl):
                self._drop(p.name)
        self._created_by = {ip: [t for t in ts if now - t < 3600] for ip, ts in self._created_by.items() if any(now - t < 3600 for t in ts)}

    def close(self):
        for w in self._open.values():
            w.db.db.close()
        self._open.clear()


def link_or_copy(src, dst):
    """Shared demo clip without using the visitor's space: a hard link when the filesystem allows it."""
    try:
        os.link(src, dst)
    except OSError:
        shutil.copyfile(src, dst)
