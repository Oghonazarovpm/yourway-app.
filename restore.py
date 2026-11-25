"""Restore the production database from a backup copy.

    1. Stop the service (systemctl stop yourway, or close run_product.py).
    2. python restore.py data/backups/2026-12-01.sqlite3 --yes
    3. Start the service again and open the app.

The backup is verified first; the current database is kept next to it as fitness.before-restore-<time>.sqlite3.
"""
import argparse
import sys
from pathlib import Path
from service import Service

ROOT = Path(__file__).resolve().parent


def main(argv=None):
    a = argparse.ArgumentParser(description='Восстановление базы Your Way из резервной копии')
    a.add_argument('backup'); a.add_argument('--db', default=str(ROOT / 'data' / 'fitness.sqlite3'))
    a.add_argument('--yes', action='store_true', help='подтверждаю: сервис остановлен')
    args = a.parse_args(argv)
    if not args.yes:
        print('Сначала остановите сервис, затем повторите команду с --yes.'); return 2
    try:
        kept = Service.restore(args.backup, args.db)
    except (ValueError, OSError) as e:
        print('Не восстановлено:', e); return 1
    print('Готово. База восстановлена из', Path(args.backup).name)
    if kept:
        print('Прежняя база сохранена как', kept.name)
    print('Запустите сервис и проверьте вход и последние заявки.')
    return 0


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
