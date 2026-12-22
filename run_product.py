"""Run API and the existing aiogram bot together; only one polling instance allowed."""
import sys
if sys.platform == "win32":
    import truststore
    truststore.inject_into_ssl()

import asyncio
import json
import logging
import os
from aiohttp import web
from aiogram.exceptions import TelegramNetworkError
from server import HOME, create_app
import bot


async def main():
    config=json.loads((HOME/'config.json').read_text(encoding='utf-8'))
    if not config.get('token') or not config.get('admin_ids'):
        raise ValueError('Заполните token и admin_ids в config.json')
    runner=web.AppRunner(create_app(config=config),access_log=None)
    await runner.setup()
    site=web.TCPSite(runner,os.getenv('APP_HOST','127.0.0.1'),int(os.getenv('APP_PORT','8780')))
    await site.start()
    print('Приложение запущено на порту '+os.getenv('APP_PORT','8780')+'. Вход в браузере: команда /web в боте.')
    try:
        while True:
            try:
                await bot.main()
                break
            except TelegramNetworkError:
                print("Telegram временно недоступен. Сервер продолжает работать, повтор через 30 секунд.")
                await asyncio.sleep(30)
    finally:
        await runner.cleanup()


def run(entry=None):
    """Exit codes for systemd / the Windows watchdog: 0 — stopped on purpose, 1 — configuration error (fix it; restarting
    does not help), 2 — runtime failure (restart is useful). A crash must never look like a clean stop."""
    try:
        asyncio.run((entry or main)())
        return 0
    except KeyboardInterrupt:
        return 0
    except (ValueError,KeyError,FileNotFoundError,json.JSONDecodeError) as e:
        print('Ошибка настройки: '+type(e).__name__+' — '+str(e)[:200]+'. Проверьте config.json.',file=sys.stderr)
        return 1
    except Exception as e:
        print('Сбой работы: '+type(e).__name__+'. Сервис будет перезапущен.',file=sys.stderr)
        return 2


if __name__=='__main__':
    logging.basicConfig(level=logging.CRITICAL)
    sys.exit(run())
