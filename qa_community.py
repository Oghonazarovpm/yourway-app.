"""Browser check of the community screens (member and admin). Telegram itself is covered by test_community.py.

Usage: QA_DB=<QA demo sqlite> python qa_community.py [base_url] [screens_dir]
QA_DB is used to simulate what the bot writes (link, statuses, an error); run on a throwaway demo DB.
"""
import json
import os
import sqlite3
import sys
import time
from pathlib import Path

sys.path.insert(0, os.environ.get('QA_DEPS', str(Path('.qa-deps').resolve())))
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8783/'
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else 'qa'); OUT.mkdir(parents=True, exist_ok=True)
DB = os.environ['QA_DB']; LINK = 'https://t.me/+QA_TEST_ONLY'
done = []


def step(name):
    done.append(name); print('ok:', name, flush=True)


def sql(q, args=()):
    with sqlite3.connect(DB) as c:
        c.execute(q, args)


def setting(k, v):
    sql('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value', (k, v))


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda m: m.type == 'error' and '429' not in m.text and errors.append(m.text))
    page.on('response', lambda r: r.status >= 400 and r.status != 429 and print('HTTP', r.status, r.request.method, r.url, flush=True))

    def shot(name):
        page.wait_for_timeout(450)
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'), name + ': overflow'
        page.screenshot(path=str(OUT / f'{name}.png'), full_page=True)

    def as_role(role):
        for attempt in range(3):
            try:
                page.evaluate('r=>login({demo:r})', role); break
            except Exception as e:
                if 'Слишком много попыток' not in str(e) or attempt == 2: raise
                page.wait_for_timeout(61000)
        page.wait_for_timeout(300)

    def go(route):
        page.evaluate('p=>navigate(p)', route); page.wait_for_timeout(250)

    def tab(label):  # staff cabinet is split into sections
        page.locator('.staff-tabs').get_by_role('button', name=label, exact=True).click(); page.wait_for_timeout(250)

    page.goto(BASE, wait_until='networkidle')
    as_role('member'); go('profile'); page.get_by_role('button', name='Сообщество').click()
    page.get_by_role('heading', name='Сообщество скоро откроется').wait_for(); shot('c1-not-connected'); step('not connected: honest placeholder')

    as_role('admin'); go('staff'); tab('Сообщество')
    page.get_by_text('Сообщество не подключено.').wait_for(); step('admin sees setup steps')

    setting('community_configured', '1'); setting('community_link', LINK)
    as_role('member'); go('community')
    link = page.get_by_role('link', name='Вступить в сообщество'); link.wait_for()
    assert link.get_attribute('href') == LINK; shot('c2-member-join'); step('active member gets join-request link')

    sql('UPDATE users SET until=0 WHERE id=1003')  # precondition: no subscription (other scenarios may have paid for her)
    as_role('newcomer'); go('community')
    page.get_by_role('heading', name='Сообщество для участниц с подпиской').wait_for()
    assert page.get_by_role('link', name='Вступить в сообщество').count() == 0; step('no access: no link, offer subscription')

    now = time.time()
    sql("INSERT OR REPLACE INTO community VALUES(1001,'member',?,'')", (now,)); sql("INSERT OR REPLACE INTO community VALUES(1002,'removed',?,'Доступ закончился')", (now,))
    setting('community_error', '23.11 10:00 · Не удалось удалить участницу 1: бот должен иметь право банить.')
    as_role('admin'); go('staff'); tab('Сообщество')
    page.get_by_text('бот должен иметь право банить', exact=False).wait_for()
    page.get_by_role('button', name='Убрать').click(); page.locator('dialog[open]').get_by_role('button', name='Убрать').click()
    page.get_by_text('Участница будет удалена', exact=False).wait_for()
    page.get_by_text('Будет удалена', exact=True).wait_for()
    page.get_by_role('button', name='Обновить ссылку').click(); page.locator('dialog[open]').get_by_role('button', name='Обновить ссылку').click()
    page.get_by_text('Бот обновит ссылку', exact=False).wait_for()
    with sqlite3.connect(DB) as c:
        assert c.execute("SELECT status FROM community WHERE uid=1001").fetchone()[0] == 'remove_requested'
        assert c.execute("SELECT value FROM settings WHERE key='community_link_reset'").fetchone()[0] == '1'
    shot('c3-admin'); step('admin sees error, removes member, requests new link')

    as_role('member'); go('community')
    page.get_by_role('heading', name='Закрытый чат участниц').wait_for(); step('member page still works after admin action')

    print(json.dumps({'errors': errors, 'steps': done}, ensure_ascii=False))
    assert not errors, errors
    browser.close()
