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
from server import ROOT, create_app
import bot


async def main():
    config=json.loads((ROOT/'config.json').read_text(encoding='utf-8'))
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


if __name__=='__main__':
    logging.basicConfig(level=logging.CRITICAL)
    try:asyncio.run(main())
    except KeyboardInterrupt:pass
    except Exception as e:
        print('Ошибка запуска: '+type(e).__name__+'. Проверьте настройки и отсутствие второго экземпляра бота.')
