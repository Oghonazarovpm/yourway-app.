"""Browser check of the staff cabinets: every role, every section, overview metrics, phone width without sideways scroll.

Usage: python qa_staff.py [base_url] [screens_dir]  (QA_DEPS = Playwright folder). Run on a clean demo DB.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ.get('QA_DEPS', str(Path('.qa-deps').resolve())))
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8783/'
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else 'qa'); OUT.mkdir(parents=True, exist_ok=True)
TABS = {'admin': ['Обзор', 'Участницы', 'Чеки', 'Контент', 'Записи', 'Аналитика', 'Партнёры', 'Сообщество', 'Настройки'],
        'trainer': ['Обзор', 'Участницы', 'Видеоотчёты', 'Аналитика'], 'doctor': ['Обзор', 'Участницы', 'Расписание']}
done = []


def step(name):
    done.append(name); print('ok:', name, flush=True)


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    expected = {'status': None}  # a response the scenario provokes on purpose (wrong confirmation word → 400)
    page.on('console', lambda m: m.type == 'error' and '429' not in m.text and not (expected['status'] and f"status of {expected['status']}" in m.text) and errors.append(m.text))
    page.on('response', lambda r: r.status >= 400 and r.status != 429 and print('HTTP', r.status, r.url, flush=True))

    def as_role(role):
        page.evaluate('r=>login({demo:r})', role); page.wait_for_timeout(400)

    def tab(label):
        page.locator('.staff-tabs').get_by_role('button', name=label, exact=True).click(); page.wait_for_timeout(300)

    def no_overflow(where):
        bad = page.evaluate('''() => document.documentElement.scrollWidth > innerWidth ? [...document.querySelectorAll('#view *')]
            .filter(e => e.getBoundingClientRect().right > innerWidth + 1).slice(0, 3).map(e => e.tagName + '.' + e.className) : []''')
        assert not bad, f'{where}: horizontal overflow {bad}'

    page.goto(BASE, wait_until='networkidle')
    # One pending receipt so the admin overview has something that needs attention.
    as_role('member')
    page.evaluate("api('orders',{offer_id:1}).then(o=>api('receipts',{id:o.id,content:btoa('%PDF-1.4 TEST')}))"); page.wait_for_timeout(500)

    for role, tabs in TABS.items():
        as_role(role)
        assert page.evaluate('page') == 'staff'
        got = page.locator('.staff-tabs button').all_inner_texts()
        assert got == tabs, (role, got)
        for label in tabs:
            tab(label); no_overflow(f'{role}/{label}')
            assert page.locator('.staff-section h1').count() == 1, f'{role}/{label}: one page title'
            dup = page.evaluate("[...document.querySelectorAll('.staff-section h1,.staff-section h2')].map(h=>h.textContent.trim()).filter((t,i,a)=>a.indexOf(t)!==i)")
            assert not dup, f'{role}/{label}: duplicate headings {dup}'
            page.screenshot(path=str(OUT / f'st-{role}-{tabs.index(label)}.png'), full_page=True)
        step(f'{role}: {len(tabs)} sections open at 390 px, no sideways scroll, no duplicate headings')

    as_role('admin')
    kpi = page.locator('.kpi', has_text='чеков на проверке')
    assert kpi.locator('b').inner_text() == '1' and 'alert' in kpi.get_attribute('class')
    page.locator('.attention', has_text='YW-').click(); page.wait_for_timeout(300)
    assert page.locator('.staff-tabs [aria-current="page"]').inner_text() == 'Чеки'
    page.get_by_role('button', name='Подтвердить перевод').first.wait_for(); step('overview: pending receipt highlighted, click opens Чеки')

    tab('Участницы'); page.locator('#search').fill('Мад'); page.wait_for_timeout(300)
    assert page.locator('[data-member]').count() == 1 and page.locator('#search').evaluate('e=>e===document.activeElement'); step('participants search keeps focus and filters')
    page.locator('[data-member]').first.click(); page.locator('dialog[open] #member-form').wait_for(); page.keyboard.press('Escape'); step('member card opens from section')

    tab('Настройки'); page.get_by_role('heading', name='Резервные копии').wait_for()
    assert page.locator('.card', has_text='Последняя:').locator('.tag').inner_text() == 'Проверена'; step('settings: last backup verified')

    tab('Участницы'); page.locator('#search').fill(''); page.wait_for_timeout(200)
    page.locator('[data-member="1002"]').click(); page.get_by_role('button', name='Удалить персональные данные…').click()
    expected['status'] = 400
    dlg = page.locator('dialog[open]'); dlg.locator('[name=confirm]').fill('удалить'); dlg.get_by_role('button', name='Удалить данные').click()
    dlg.locator('.form-error', has_text='УДАЛИТЬ').wait_for()                      # wrong word → refused by the server
    expected['status'] = None
    dlg.locator('[name=confirm]').fill('УДАЛИТЬ'); dlg.get_by_role('button', name='Удалить данные').click()
    page.get_by_text('Персональные данные удалены').wait_for()
    assert page.locator('tr', has_text='Данные удалены').count() == 1; step('erase on request: typed confirmation, name replaced')

    as_role('member'); assert page.evaluate('page') == 'home' and page.locator('.staff-tabs').count() == 0; step('member never sees staff sections')

    page.set_viewport_size({'width': 1280, 'height': 900}); as_role('admin'); page.wait_for_timeout(300)
    page.screenshot(path=str(OUT / 'st-admin-desktop.png'), full_page=True); no_overflow('admin desktop'); step('desktop overview')

    print(json.dumps({'errors': errors, 'steps': done}, ensure_ascii=False))
    assert not errors, errors
    browser.close()
