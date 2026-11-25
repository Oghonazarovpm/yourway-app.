import getpass
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
path = ROOT / 'config.json'
if path.exists():
    print('Настройки уже существуют. Для изменения откройте config.json локально.')
else:
    print('Создайте бота у @BotFather командой /newbot. Токен вводится скрыто.')
    token = getpass.getpass('Токен бота: ').strip()
    if not re.fullmatch(r'\d+:[A-Za-z0-9_-]{20,}', token):
        raise SystemExit('Неверный формат токена. Повторите настройку.')
    admin = input('Ваш числовой Telegram ID (можно узнать у @userinfobot): ').strip()
    if not admin.isdigit() or int(admin) <= 0:
        raise SystemExit('Нужен положительный числовой ID.')
    path.write_text(json.dumps({'token': token, 'admin_ids': [int(admin)]}, indent=2), encoding='utf-8')
    print('Настройки сохранены локально. Не отправляйте config.json другим людям.')
