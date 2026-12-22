"""Browser check of streams, events and the grace period.

Usage: QA_DB=<path to the QA demo sqlite> python qa_streams.py [base_url] [screens_dir]
QA_DB is used only to simulate time passing (move the subscription end date); run on a throwaway demo DB.
"""
import json
import os
import sqlite3
import sys
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, os.environ.get('QA_DEPS', str(Path('.qa-deps').resolve())))
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8783/'
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else 'qa'); OUT.mkdir(parents=True, exist_ok=True)
DB = os.environ['QA_DB']
done = []


def step(name):
    done.append(name); print('ok:', name, flush=True)


def set_until(uid, days_from_now):
    with sqlite3.connect(DB) as c:
        c.execute('UPDATE users SET until=? WHERE id=?', (time.time() + days_from_now * 86400, uid))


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

    dlg = lambda: page.locator('dialog[open]')
    page.goto(BASE, wait_until='networkidle')
    as_role('admin'); go('staff'); tab('Настройки')
    page.locator('#grace-form [name=grace_days]').fill('5'); page.locator('#grace-form').get_by_role('button', name='Сохранить').click()
    page.get_by_text('Сохранено', exact=True).wait_for(); step('admin sets 5 grace days')

    tab('Контент'); page.get_by_role('button', name='＋ Поток').click()
    dlg().locator('[name=title]').fill('Тест: Декабрь')
    dlg().locator('[name=starts]').fill((date.today() + timedelta(days=3)).isoformat())
    dlg().locator('[name=capacity]').fill('10'); dlg().locator('[name=auto_join]').check()
    dlg().get_by_role('button', name='Сохранить поток').click(); page.get_by_text('Сохранено', exact=True).wait_for()
    page.get_by_text('Тест: Декабрь', exact=True).wait_for(); step('admin creates stream with start in 3 days')

    page.get_by_role('button', name='＋ Событие').click()
    dlg().locator('[name=title]').fill('Тест: эфир потока'); dlg().locator('[name=url]').fill('https://example.com/live')
    dlg().locator('[name=stream]').select_option(label='Поток «Тест: Декабрь»')
    dlg().get_by_role('button', name='Создать событие').click(); page.get_by_text('Сохранено', exact=True).wait_for()
    page.get_by_role('button', name='＋ Событие').click()
    dlg().locator('[name=title]').fill('Тест: общий разбор'); dlg().get_by_role('button', name='Создать событие').click(); page.get_by_text('Сохранено', exact=True).wait_for()
    shot('s1-admin'); step('admin creates stream event and common event')

    tab('Участницы'); page.locator('[data-member="1001"]').click()
    dlg().locator('[name=action]').select_option('stream')
    dlg().locator('[name=stream]').select_option(label=dlg().locator('[name=stream] option', has_text='Тест: Декабрь').inner_text())
    dlg().get_by_role('button', name='Применить').click(); page.get_by_text('Сохранено', exact=True).wait_for(); step('admin moves Амина into the stream')

    as_role('member')
    page.get_by_text('«Тест: Декабрь» стартует', exact=False).wait_for()
    assert page.get_by_role('button', name='Начать занятие').count() == 0
    assert page.locator('.topbar .tag').inner_text() == 'Скоро старт' and page.get_by_role('heading', name='Скоро старт').count() == 1
    shot('s2-member-before-start'); go('program')
    page.get_by_role('heading', name='Дни 1–7').wait_for()  # never negative days before the start
    page.get_by_text('Тест: эфир потока').wait_for(); page.get_by_text('Тест: общий разбор').wait_for()
    assert page.locator('.live-card').count() == 2 and page.get_by_text('Кнопка подключения появится за час до начала').count() >= 1
    shot('s3-member-program-events'); step('before start: countdown, lessons closed, stream and common events')

    as_role('admin'); go('staff'); tab('Контент')
    page.locator('.list-item', has_text='Тест: Декабрь').get_by_role('button', name='Изменить').click()
    dlg().locator('[name=starts]').fill(date.today().isoformat())
    dlg().get_by_role('button', name='Сохранить поток').click(); page.get_by_text('Сохранено', exact=True).wait_for()
    as_role('member'); page.get_by_role('button', name='Начать занятие').wait_for(); step('start moved to today → day 1 opens')

    set_until(1001, -2); page.reload(wait_until='networkidle'); page.wait_for_timeout(400)
    page.get_by_text('Льготный период', exact=True).wait_for()
    assert page.get_by_role('button', name='Начать занятие').count() == 1, 'lessons stay open during grace'
    shot('s4-grace'); step('ended 2 days ago: grace card, lessons still open')

    set_until(1001, -10); page.reload(wait_until='networkidle'); page.wait_for_timeout(400)
    page.get_by_role('heading', name='Вернуться в свой ритм').wait_for()
    shot('s5-expired'); step('after grace: return screen without first-run stepper')
    set_until(1001, 20)

    as_role('newcomer'); page.evaluate("api('profile',{name:'Тест',goal:'Тест',start_weight:60,height:165,consent:true,answers:Object.fromEntries(state.questions.filter(q=>q.form==='intake'&&q.required).map(q=>[q.id,q.options[0]]))})")
    page.evaluate("api('orders',{offer_id:1}).then(o=>api('receipts',{id:o.id,content:btoa('%PDF-1.4 TEST')}))"); page.wait_for_timeout(400)
    as_role('admin'); go('staff'); tab('Чеки'); page.get_by_role('button', name='Подтвердить перевод').first.click(); page.get_by_text('Перевод подтверждён').wait_for()
    as_role('newcomer')
    assert page.evaluate('state.user.stream && state.user.stream.title') == 'Тест: Декабрь'; step('first payment → auto-joined to open stream')

    print(json.dumps({'errors': errors, 'steps': done}, ensure_ascii=False))
    assert not errors, errors
    browser.close()
