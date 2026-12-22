"""End-to-end browser check of the member journey against a running demo server.

Usage: python qa_journey.py [base_url] [screens_dir]
Needs Playwright (set QA_DEPS to a folder with it) and local Chrome. Use only demo data.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ.get('QA_DEPS', str(Path('.qa-deps').resolve())))
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8783/'
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else 'qa'); OUT.mkdir(parents=True, exist_ok=True)
PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64  # magic bytes only: a test receipt, not a real document
done = []


def step(name):
    done.append(name); print('ok:', name, flush=True)


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    # 429 is the expected login rate limit handled in as_role; anything else is a real error.
    page.on('console', lambda m: m.type == 'error' and '429' not in m.text and errors.append(m.text))

    def shot(name):
        page.wait_for_timeout(450)  # let the short reveal animation finish
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'), name + ': horizontal overflow'
        page.screenshot(path=str(OUT / f'{name}.png'), full_page=True)

    def as_role(role):
        # The server allows 15 logins per minute per address; the scenario switches roles often.
        for attempt in range(3):
            try:
                page.evaluate('r=>login({demo:r})', role); break
            except Exception as e:
                if 'Слишком много попыток' not in str(e) or attempt == 2: raise
                print('rate limit: waiting 61 s', flush=True); page.wait_for_timeout(61000)
        page.wait_for_timeout(250)

    def go(route):
        page.evaluate('p=>navigate(p)', route); page.wait_for_timeout(200)

    def tab(label):  # staff cabinet is split into sections
        page.locator('.staff-tabs').get_by_role('button', name=label, exact=True).click(); page.wait_for_timeout(250)

    def state():
        return page.evaluate('state')

    def approve_latest():
        as_role('admin'); go('staff'); tab('Чеки')
        page.get_by_role('button', name='Подтвердить перевод').first.click()
        page.get_by_text('Перевод подтверждён', exact=False).wait_for()

    page.goto(BASE, wait_until='networkidle')
    page.get_by_role('heading', name='Ваш путь. Ваш ритм').wait_for()
    assert page.evaluate("document.fonts.check('14px \"Inter Tight\"')")
    shot('01-opener'); step('opener with silhouette and sticker')

    page.get_by_role('button', name='Начать', exact=True).click()
    page.get_by_role('heading', name='Расскажите о себе').wait_for()
    shot('02-onboarding-consent'); step('first run starts with consent step')
    page.get_by_role('button', name='Условия и анкета').click()
    page.locator('#intake-form [name=name]').fill('Тестовая участница')
    page.locator('#intake-form [name=goal]').fill('Тест: регулярное движение')
    page.locator('#intake-form [name=start_weight]').fill('64')
    page.locator('#intake-form [name=height]').fill('166')
    page.locator('#intake-form .q-option', has_text='Начинаю').click()  # required editable questions (demo set)
    page.locator('#intake-form .q-option', has_text='3 раза в неделю').click()
    page.locator('#intake-form [name=consent]').check()
    page.get_by_role('button', name='Сохранить анкету').click()
    page.get_by_role('heading', name='Выберите свой ритм').wait_for(); step('consent → tariff step')

    page.get_by_role('button', name='Посмотреть тарифы').click()
    page.locator('[data-buy="1"]').click()
    page.locator('dialog[open] #receipt-form [name=file]').set_input_files(files=[{'name': 'test.png', 'mimeType': 'image/png', 'buffer': PNG}])
    page.locator('dialog[open]').get_by_role('button', name='Отправить на проверку').click(); page.wait_for_selector('dialog[open]', state='detached')
    page.wait_for_timeout(300); go('home')
    page.get_by_role('heading', name='Заявка на проверке').wait_for()
    shot('03-onboarding-review'); step('receipt → waiting for admin')

    as_role('admin'); go('staff'); tab('Настройки')
    page.get_by_role('button', name='Вручную').click(); page.get_by_text('Настройка сохранена').wait_for()
    tab('Партнёры'); page.locator('#partner-terms-form [name=hold_days]').fill('0')  # so the demo payout can be shown at once
    page.get_by_role('button', name='Сохранить условия').click(); page.get_by_text('Сохранено', exact=True).wait_for()
    approve_latest()
    as_role('newcomer')
    page.get_by_role('heading', name='Программа готовится').wait_for()
    shot('04-onboarding-program'); step('manual mode: access open, program pending')

    as_role('admin'); go('staff')
    page.evaluate("api('member',{uid:1003,action:'assign',program:'basic'})")
    page.evaluate("api('settings',{program_assignment:'auto'})")
    page.evaluate("api('staff-role',{uid:9003,role:'doctor',members:'1001,1003'})")
    as_role('newcomer')
    page.get_by_role('button', name='Начать занятие').wait_for()
    shot('05-home-ready'); step('program assigned → home with first lesson')

    page.get_by_role('button', name='Начать занятие').click()
    page.get_by_role('button', name='Отметить «Выполнила»').click()
    page.get_by_role('heading', name='Занятие отмечено').wait_for()
    shot('06-reaction-empty'); step('completion opens reaction sheet')
    tile = lambda label: page.locator('.reaction', has_text=label)
    tile('Всё идёт по плану').click(); page.wait_for_timeout(300)
    assert tile('Всё идёт по плану').get_attribute('aria-pressed') == 'true'
    shot('07-reaction-selected')
    tile('В своём ритме').click(); page.wait_for_timeout(300)
    assert tile('В своём ритме').get_attribute('aria-pressed') == 'true' and tile('Всё идёт по плану').get_attribute('aria-pressed') == 'false'
    tile('В своём ритме').click(); page.wait_for_timeout(300)
    assert page.locator('.reaction.selected').count() == 0
    tile('Качаю силу воли').click(); page.wait_for_timeout(300)
    step('select, change and deselect reaction')
    page.get_by_role('button', name='Сохранить и к истории').click()
    page.get_by_text('Качаю силу воли').first.wait_for()
    shot('08-history'); step('history shows saved reaction')
    page.get_by_role('button', name='Изменить').first.click()
    page.get_by_role('button', name='Пропустить').click()
    assert not page.evaluate('modal.open'); step('skip closes without changes')

    go('week'); page.get_by_text('Ваши отклики').wait_for(); shot('09-week'); step('week summary')
    go('food'); shot('10-food-empty'); go('activity'); shot('11-activity'); step('food & steps stickers')

    go('health'); page.get_by_text('Нужно согласие на медицинские данные').wait_for()   # medical data need their own consent
    page.get_by_role('button', name='Даю согласие').click(); page.wait_for_timeout(600)
    page.get_by_text('Нет свободных консультаций').wait_for(); shot('12-health-no-consult')
    go('subscription'); page.locator('[data-buy="2"]').click()
    page.locator('dialog[open] #receipt-form [name=file]').set_input_files(files=[{'name': 'test.png', 'mimeType': 'image/png', 'buffer': PNG}])
    page.locator('dialog[open]').get_by_role('button', name='Отправить на проверку').click(); page.wait_for_selector('dialog[open]', state='detached'); page.wait_for_timeout(300)
    approve_latest(); as_role('newcomer'); go('health')
    page.get_by_role('button', name='Очно').click()
    page.locator('.slot').first.click()
    page.get_by_role('button', name='Подтвердить запись').click()
    page.get_by_text('Вы записаны').wait_for(); shot('13-health-booked'); step('book doctor, offline')
    first = state()['bookings'][0]['starts']
    page.get_by_role('button', name='Перенести').click()
    page.locator('.slot').nth(1).click()
    page.get_by_role('button', name='Перенести запись').click()
    page.get_by_text('Запись перенесена').wait_for()
    assert state()['bookings'][0]['starts'] != first; step('reschedule keeps one booking')
    page.get_by_role('button', name='Отменить').first.click()
    page.get_by_role('button', name='Подтвердить отмену').click()
    page.get_by_text('Запись отменена').wait_for()
    assert state()['user']['free_consultations'] == 1; shot('14-health-cancelled'); step('cancel returns consultation')

    as_role('doctor'); go('staff'); tab('Расписание')
    page.get_by_role('heading', name='Моё расписание').wait_for()
    page.get_by_role('button', name='＋ Окно для записи').click()
    page.locator('#slot-form [name=starts]').fill('2027-01-15T10:00')
    page.get_by_role('button', name='Добавить окно').click()
    page.get_by_text('Окно добавлено').wait_for(); shot('15-doctor-schedule'); step('doctor adds a slot')

    # Renewal then consultation for the returning member: both the date and the balance must survive.
    as_role('member'); before = state()['user']
    go('subscription'); page.locator('[data-buy="1"]').click()
    page.locator('dialog[open] #receipt-form [name=file]').set_input_files(files=[{'name': 'test.png', 'mimeType': 'image/png', 'buffer': PNG}])
    page.locator('dialog[open]').get_by_role('button', name='Отправить на проверку').click(); page.wait_for_selector('dialog[open]', state='detached'); page.wait_for_timeout(300)
    approve_latest(); as_role('member'); go('subscription'); page.locator('[data-buy="2"]').click()
    page.locator('dialog[open] #receipt-form [name=file]').set_input_files(files=[{'name': 'test.png', 'mimeType': 'image/png', 'buffer': PNG}])
    page.locator('dialog[open]').get_by_role('button', name='Отправить на проверку').click(); page.wait_for_selector('dialog[open]', state='detached'); page.wait_for_timeout(300)
    approve_latest(); as_role('member'); after = state()['user']
    assert round(after['until'] - before['until']) == 30 * 86400, (before['until'], after['until'])
    assert after['account']['consultations'] == before['account']['consultations'] + 1
    go('profile'); shot('16-profile-after-renewal'); step('renewal +30 days and consultation +1 kept together')

    # Partner: the newcomer came by the demo link; 10% of 249 + 180 TJS = 42,90 TJS.
    as_role('partner'); go('partner')
    page.get_by_role('heading', name='Ваша партнёрская ссылка').wait_for()
    page.locator('.stat-row .card', has_text='доступно к выплате').filter(has_text='42,90 TJS').wait_for()
    assert page.get_by_text('Оплатила', exact=True).count() == 1
    page.locator('#payout-details-form [name=payout_details]').fill('Тест: перевод по номеру телефона')
    page.get_by_role('button', name='Сохранить', exact=True).click(); page.get_by_text('Сохранено', exact=True).wait_for()
    shot('19-partner'); step('partner sees link, referral and 42,90 TJS available')
    as_role('admin'); go('staff'); tab('Партнёры')
    page.get_by_role('button', name='Отметить выплату 42,90 TJS').click()
    page.locator('dialog[open] [name=reference]').fill('Тест: перевод №1')
    page.get_by_role('button', name='Подтвердить: выплачено 42,90 TJS').click()
    page.get_by_text('Выплата отмечена').wait_for()
    assert page.get_by_role('button', name='Отметить выплату 42,90 TJS').count() == 0
    shot('20-admin-payouts'); step('admin records payout once')
    as_role('partner'); go('partner')
    page.locator('.stat-row .card', has_text='выплачено').filter(has_text='42,90 TJS').wait_for()
    step('partner sees payout')

    as_role('member'); page.set_viewport_size({'width': 1280, 'height': 900}); go('home'); shot('17-home-desktop')
    go('health'); shot('18-health-desktop'); step('desktop layout')

    print(json.dumps({'errors': errors, 'steps': done}, ensure_ascii=False))
    assert not errors, errors
    browser.close()
