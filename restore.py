"""Restore Your Way from a backup: the database and, if the day has one, the uploaded files (videos).

    1. Stop the service (systemctl stop yourway, or close run_product.py).
    2. python restore.py data/backups/2026-12-01.sqlite3 --yes
    3. Start the service again and open the app.

Check a backup without touching anything (restores into a temporary folder and verifies every file):
    python restore.py data/backups/2026-12-01.sqlite3 --check

The backup is verified first; the current database is kept next to it as fitness.before-restore-<time>.sqlite3,
the current uploads folder as uploads.before-restore-<time>.
"""
import argparse
import os
import sqlite3
import sys
import tempfile
from contextlib import closing
from pathlib import Path
from service import Service

ROOT = Path(__file__).resolve().parent
HOME = Path(os.environ.get('YOURWAY_HOME') or ROOT)  # config.json and data/ may live apart from the code (release folder)


def check(backup):
    """Full trial restore into a throwaway folder: DB integrity, tables, every file hash. Returns problems."""
    backup = Path(backup); day = backup.name[:10]; problems = []
    with tempfile.TemporaryDirectory() as tmp:
        try:
            Service.restore(backup, Path(tmp) / 'fitness.sqlite3')
            with closing(sqlite3.connect(Path(tmp) / 'fitness.sqlite3')) as c:
                users = c.execute('SELECT COUNT(*) FROM users').fetchone()[0]
            print(f'База: в порядке, участниц и сотрудников — {users}.')
        except (ValueError, OSError, sqlite3.Error) as e:
            problems.append(f'база: {e}')
        if (backup.parent / f'{day}.files.json').exists():
            try:
                _, n = Service.restore_files(backup.parent, day, Path(tmp) / 'uploads')
                print(f'Файлы: восстановлено и проверено {n}.')
            except (ValueError, OSError) as e:
                problems.append(f'файлы: {e}')
        else:
            print('Файлы: за этот день копии файлов нет (копия сделана до 12.2026 или файлов не было).')
    return problems


def main(argv=None):
    a = argparse.ArgumentParser(description='Восстановление базы и файлов Your Way из резервной копии')
    a.add_argument('backup'); a.add_argument('--db', default=str(HOME / 'data' / 'fitness.sqlite3'))
    a.add_argument('--uploads', default=str(HOME / 'data' / 'uploads'))
    a.add_argument('--yes', action='store_true', help='подтверждаю: сервис остановлен')
    a.add_argument('--check', action='store_true', help='только проверить копию, ничего не меняя')
    args = a.parse_args(argv)
    if args.check:
        problems = check(args.backup)
        print('Копия пригодна для восстановления.' if not problems else 'Проблемы: ' + '; '.join(problems))
        return 0 if not problems else 1
    if not args.yes:
        print('Сначала остановите сервис, затем повторите команду с --yes. Проверка без изменений: --check'); return 2
    backup = Path(args.backup); day = backup.name[:10]
    has_files = (backup.parent / f'{day}.files.json').exists()
    if has_files:
        problems = Service.verify_files(backup.parent, day)
        if problems:
            print('Не восстановлено — копия файлов неполная:', '; '.join(problems[:5])); return 1
    try:
        kept = Service.restore(args.backup, args.db)
    except (ValueError, OSError) as e:
        print('Не восстановлено:', e); return 1
    print('Готово. База восстановлена из', backup.name)
    if kept:
        print('Прежняя база сохранена как', kept.name)
    if has_files:
        kept_files, n = Service.restore_files(backup.parent, day, args.uploads)
        print(f'Файлы восстановлены: {n}.' + (f' Прежняя папка: {kept_files.name}' if kept_files else ''))
    print('Запустите сервис и проверьте вход, последние заявки и видео.')
    return 0


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
