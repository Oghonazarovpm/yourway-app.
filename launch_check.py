"""Pre-launch check for Your Way. Reads config.json and the production database; never prints secrets.

    python launch_check.py                 # offline checks
    python launch_check.py --online        # also checks the HTTPS address and the bot token with Telegram

Exit code 0 — no blockers (warnings may remain), 1 — something must be fixed before launch.
"""
import argparse
import os
import json
import re
import shutil
import sqlite3
import sys
import time
import urllib.request
from contextlib import closing
from pathlib import Path
from urllib.parse import urlparse

ROOT = Path(__file__).resolve().parent
HOME = Path(os.environ.get('YOURWAY_HOME') or ROOT)  # config.json and data/ may live apart from the code (release folder)
DEMO_IDS = (1001, 1002, 1003, 9001, 9002, 9003, 9004)


def check(config_path, db_path, online=False):
    """Returns a list of (level, title, hint); level is 'ok', 'warn' or 'fail'."""
    out = []
    ok = lambda t: out.append(('ok', t, ''))
    warn = lambda t, h: out.append(('warn', t, h))
    bad = lambda t, h: out.append(('fail', t, h))

    # ---------- config.json ----------
    try:
        cfg = json.loads(Path(config_path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        bad('config.json не найден', 'Скопируйте config.example.json в config.json и заполните (или python setup_bot.py).'); return out
    except json.JSONDecodeError as e:
        bad('config.json повреждён', f'Ошибка JSON в строке {e.lineno}.'); return out
    token = str(cfg.get('token', ''))
    if re.fullmatch(r'\d+:[A-Za-z0-9_-]{30,}', token) and 'PASTE' not in token:
        ok('Токен бота заполнен (значение не показывается)')
    else:
        bad('Токен бота не заполнен или в неверном формате', 'Получите токен у @BotFather и впишите в config.json → token.')
    admins = cfg.get('admin_ids')
    if isinstance(admins, list) and admins and all(isinstance(a, int) and a > 0 for a in admins) and 123456789 not in admins:
        ok(f'Администраторов: {len(admins)}')
    else:
        bad('admin_ids не заполнены', 'Числовые Telegram ID владельца/администраторов (узнать у @userinfobot).')
    url = cfg.get('public_url', '')
    p = urlparse(url)
    if p.scheme == 'https' and p.netloc and 'example' not in p.netloc and not p.path.strip('/'):
        ok(f'Публичный адрес: {url}')
    else:
        bad('public_url не задан', 'Нужен постоянный HTTPS-адрес без пути, например https://app.yourdomain.tj — Telegram открывает Mini App только по HTTPS.')
    if not cfg.get('bot_username'):
        warn('bot_username не задан', 'Имя бота без @ — для ссылок «Открыть в Telegram» и партнёрских ссылок.')
    privacy = str(cfg.get('privacy_text', '')).strip()
    if len(privacy) >= 200:
        ok('Текст политики обработки данных заполнен')
    else:
        bad('Нет текста политики обработки данных', 'Без него анкета не сохраняется. Текст готовит владелец (лучше с юристом): кто обрабатывает, какие данные, сроки, как удалить.')
    pay = str(cfg.get('payment_instructions', '')).strip()
    if len(pay) >= 20:
        ok('Реквизиты для оплаты заполнены')
    else:
        bad('Нет реквизитов для оплаты', 'payment_instructions — куда переводить и что указать в комментарии. Без них заказ не создаётся.')
    if url and not cfg.get('trust_proxy'):
        warn('trust_proxy не включён', 'Если перед приложением стоит Caddy/nginx (так и задумано), включите "trust_proxy": true — иначе лимит входов будет общим для всех.')
    chat = cfg.get('community_chat_id')
    if chat is None:
        warn('Telegram-сообщество не подключено', 'Необязательно. Для доступа к чату по подписке — community_chat_id и бот-администратор в группе.')
    elif not (isinstance(chat, int) and chat < 0):
        bad('community_chat_id в неверном формате', 'Числовой ID группы, начинается с -100.')
    else:
        ok('Сообщество: ID чата задан')
    ext = cfg.get('backup_dir')
    if ext:
        try:
            Path(ext).mkdir(parents=True, exist_ok=True); probe = Path(ext) / '.yourway-write-test'; probe.write_text('ok'); probe.unlink()
            ok('Внешняя папка резервных копий доступна')
        except OSError:
            bad('Внешняя папка резервных копий недоступна', 'Проверьте путь backup_dir и права записи.')
    else:
        warn('Нет внешней резервной копии', 'Укажите backup_dir — смонтированный диск или синхронизируемую облачную папку; копия на том же сервере не спасёт при его потере.')

    # ---------- database ----------
    db = Path(db_path)
    if not db.exists():
        warn('Рабочей базы ещё нет', 'Она создастся при первом запуске run_product.py. Затем запустите проверку ещё раз.')
    else:
        with closing(sqlite3.connect(f'file:{db.as_posix()}?mode=ro', uri=True)) as c:
            c.row_factory = sqlite3.Row
            tables = {r['name'] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}

            def one(query, table):
                return c.execute(query).fetchone()[0] if table in tables else 0
            if c.execute('PRAGMA integrity_check').fetchone()[0] == 'ok':
                ok('База проходит проверку целостности')
            else:
                bad('База повреждена', 'Восстановите из резервной копии: python restore.py <файл>.')
            demo = one("SELECT COUNT(*) FROM settings WHERE key='demo_seeded'", 'settings') or one(
                f"SELECT COUNT(*) FROM users WHERE id IN ({','.join(map(str, DEMO_IDS))}) AND name IN ('Амина','Мадина','Новая участница','Администратор','Тренер','Доктор','Партнёр')", 'users')
            if demo:
                bad('В рабочей базе демонстрационные данные', 'Это база демо. Рабочая база — data/fitness.sqlite3, создаётся без демо (не запускайте server.py --demo на ней).')
            else:
                ok('Демонстрационных данных нет')
            if one("SELECT COUNT(*) FROM offers WHERE active=1", 'offers'):
                ok('Есть опубликованные тарифы')
            else:
                bad('Нет опубликованных тарифов', 'Администратор → Чеки → «Добавить тариф». Цены и сроки — от владельца.')
            mats = one("SELECT COUNT(*) FROM materials WHERE published=1", 'materials')
            if mats:
                ok(f'Опубликованных материалов: {mats}')
            else:
                bad('Нет материалов программы', 'Администратор → Контент → «＋ Материал»: занятия по дням, видео — через «Видео занятия».')
            columns = {r[1] for r in c.execute('PRAGMA table_info(materials)')} if 'materials' in tables else set()
            if mats and 'video_file' in columns and not one("SELECT COUNT(*) FROM materials WHERE video_file IS NOT NULL", 'materials'):
                warn('Видео занятий не загружены', 'Без загруженных видео нет аналитики просмотра (внешние ссылки её не дают).')
            last = c.execute("SELECT value FROM settings WHERE key='backup_last'").fetchone() if 'settings' in tables else None
            if last:
                s = json.loads(last[0]); age = (time.time() - s['time']) / 3600
                if not s.get('ok'):
                    bad('Последняя резервная копия с ошибкой', s.get('error') or 'См. Настройки → Резервные копии.')
                elif age > 48:
                    warn('Резервной копии больше 2 суток', 'Копия делается раз в сутки, пока работает сервер. Проверьте, что сервис запущен.')
                else:
                    ok('Резервная копия свежая и проверенная')
    try:
        free = shutil.disk_usage(db.parent if db.parent.exists() else ROOT).free / 1024**3
        if free >= 5:
            ok(f'Свободно на диске: {free:.0f} ГБ')
        else:
            warn(f'Мало места на диске: {free:.1f} ГБ', 'Видео занятий и копии требуют места; нужно хотя бы 5–10 ГБ.')
    except OSError:
        pass

    # ---------- online ----------
    if online and p.scheme == 'https':
        try:
            with urllib.request.urlopen(url.rstrip('/') + '/api/bootstrap', timeout=10) as r:
                boot = json.loads(r.read())
            if boot.get('demo'):
                bad('По публичному адресу работает ДЕМО', 'Запустите run_product.py, а не server.py --demo.')
            else:
                ok('Приложение отвечает по HTTPS')
        except Exception as e:  # network, TLS, proxy
            bad('Приложение не отвечает по HTTPS', f'{type(e).__name__}: проверьте DNS, Caddy/nginx и что run_product.py запущен.')
    if online and 'token' in cfg and re.fullmatch(r'\d+:[A-Za-z0-9_-]{30,}', token):
        try:
            with urllib.request.urlopen(f'https://api.telegram.org/bot{token}/getMe', timeout=10) as r:
                me = json.loads(r.read())['result']
            ok(f"Бот отвечает: @{me['username']}")
            if cfg.get('bot_username') and cfg['bot_username'].lstrip('@').lower() != me['username'].lower():
                bad('bot_username не совпадает с ботом', f"Токен принадлежит @{me['username']}.")
        except Exception as e:
            bad('Telegram не принимает токен', f'{type(e).__name__}: проверьте токен у @BotFather.')
    return out


def main(argv=None):
    a = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    a.add_argument('--config', default=str(HOME / 'config.json')); a.add_argument('--db', default=str(HOME / 'data' / 'fitness.sqlite3'))
    a.add_argument('--online', action='store_true')
    args = a.parse_args(argv)
    results = check(args.config, args.db, args.online)
    mark = {'ok': '✓', 'warn': '!', 'fail': '✗'}
    for level, title, hint in results:
        print(f' {mark[level]} {title}' + (f'\n     → {hint}' if hint else ''))
    fails = sum(1 for r in results if r[0] == 'fail'); warns = sum(1 for r in results if r[0] == 'warn')
    print(f'\nБлокеров: {fails}, предупреждений: {warns}.', 'Можно запускать.' if not fails else 'Исправьте блокеры перед запуском.')
    return 1 if fails else 0


if __name__ == '__main__':
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    sys.exit(main())
