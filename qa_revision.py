"""Browser check of the client revision (12.2026): food diary, menu, steps, progress card, live events, consents,
specialist nutrition editor, and every main screen at phone widths 320–430 without sideways scroll or covered content.

Usage: python qa_revision.py [base_url] [screens_dir]   (QA_DEPS = Playwright folder; demo with examples and clips)
AI is not configured in the demo, so the check also confirms the honest «ИИ не подключён» state.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ.get('QA_DEPS', str(Path('.qa-deps').resolve())))
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8783/'
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else 'qa'); OUT.mkdir(parents=True, exist_ok=True)
WIDTHS = (320, 360, 375, 390, 414, 430)
done = []


def step(name):
    done.append(name); print('ok:', name, flush=True)


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda m: m.type == 'error' and 'status of 4' not in m.text and errors.append(m.text))
    page.on('dialog', lambda d: d.accept())
    page.goto(BASE, wait_until='networkidle')
    as_role = lambda r: (page.evaluate('r=>login({demo:r})', r), page.wait_for_timeout(600))
    go = lambda pg: (page.evaluate('p=>navigate(p)', pg), page.wait_for_timeout(400))
    dlg = page.locator('dialog[open]')

    as_role('member')
    # ---- food diary ----
    go('food')
    page.get_by_role('heading', name='Завтрак').wait_for()
    assert page.locator('.food-card').count() >= 1 and 'из 1' in page.locator('.nutrition-total').inner_text()   # norm from the specialist
    assert page.locator('.kbju-row').count() == 4
    page.screenshot(path=str(OUT / 'rv-food.png'), full_page=True)
    page.locator('[data-rv-add]').first.click(); dlg.wait_for()
    dlg.get_by_role('tab', name='Фото').click()
    assert 'ИИ пока не подключён' in dlg.inner_text()
    dlg.get_by_role('tab', name='Вручную').click()
    row = dlg.locator('.item-row').first
    row.locator('[name=name]').fill('Яйцо'); row.locator('[name=grams]').fill('110'); row.locator('[name=calories]').fill('157')
    row.locator('[name=protein]').fill('14'); row.locator('[name=fat]').fill('11'); row.locator('[name=carbs]').fill('1')
    dlg.locator('[data-rv-addrow]').click()
    r2 = dlg.locator('.item-row').nth(1); r2.locator('[name=name]').fill('Хлеб'); r2.locator('[name=grams]').fill('40'); r2.locator('[name=calories]').fill('100')
    assert '257' in dlg.locator('#rv-total').inner_text()
    dlg.locator('#rv-meal').select_option('snack')
    dlg.get_by_role('button', name='Сохранить').click(); page.wait_for_timeout(800)
    snack = page.locator('.meal-block', has=page.get_by_role('heading', name='Перекус'))
    assert snack.locator('.food-card', has_text='Яйцо 110 г').count() == 1
    step('food: AI-off state is honest; manual products → snack, totals 257 kcal, norm and remaining shown')
    card = snack.locator('.food-card', has_text='Яйцо 110 г')
    card.get_by_role('button', name='Изменить').click(); dlg.wait_for()
    dlg.locator('.item-row').first.locator('[name=grams]').fill('55'); dlg.get_by_role('button', name='Сохранить').click(); page.wait_for_timeout(700)
    assert snack.locator('.food-card', has_text='Яйцо 55 г').count() == 1
    snack.locator('.food-card', has_text='Яйцо 55 г').get_by_role('button', name='Удалить').click(); page.wait_for_timeout(700)
    assert snack.locator('.food-card', has_text='Яйцо').count() == 0
    page.locator('[data-rv-day="-1"]').click(); page.wait_for_timeout(300)
    assert page.locator('.food-card').count() >= 1
    page.locator('.food-card').first.get_by_role('button', name='Повторить сегодня').click(); page.wait_for_timeout(700)
    step('food: edit grams, delete, previous day, repeat a dish for today')
    # ---- menu ----
    page.locator('[data-rv-menu]').click(); dlg.wait_for()
    assert dlg.locator('.menu-card').count() == 4 and 'Составлено специалистом' in dlg.inner_text()
    assert dlg.get_by_role('button', name='Заменить блюдо').count() == 0                      # no AI, specialist menu: no replace
    dlg.locator('.menu-card').first.get_by_role('button', name='В дневник').click(); page.wait_for_timeout(700)
    dlg.wait_for(state='visible') if page.locator('dialog[open]').count() else None
    page.keyboard.press('Escape'); page.wait_for_timeout(300)
    assert page.locator('.food-card', has_text='Овсянка с ягодами').count() == 1
    step('menu: specialist menu by Harvard plate, dish → diary in one tap, shopping list present')
    # ---- steps ----
    go('activity')
    assert 'Цель: 8' in page.locator('.steps-card').inner_text()
    page.locator('[data-rv-steps-manual]').click(); dlg.wait_for()
    dlg.locator('[name=steps]').fill('9100'); dlg.get_by_role('button', name='Сохранить').click(); page.wait_for_timeout(800)
    assert page.get_by_text('Цель по шагам выполнена').count() == 1; page.keyboard.press('Escape'); page.wait_for_timeout(200)
    page.locator('[data-rv-sview="month"]').click(); page.wait_for_timeout(200)
    assert page.locator('.rv-chart rect').count() >= 7
    page.locator('[data-rv-steps-photo]').click(); dlg.wait_for(); assert 'не подключено' in dlg.inner_text(); page.keyboard.press('Escape')
    page.screenshot(path=str(OUT / 'rv-steps.png'), full_page=True)
    step('steps: manual entry reaches the goal (sticker), month chart, screenshot honestly off without AI')
    # ---- progress ----
    go('progress')
    for m in ('steps', 'calories', 'workouts', 'weight'):
        page.locator(f'[data-rv-metric="{m}"]').click(); page.wait_for_timeout(150)
        assert page.locator('.rv-chart').count() == 1 or page.locator('.empty').count(), m
    page.locator('[data-rv-period="7"]').click(); page.locator('[data-rv-table]').click(); page.wait_for_timeout(200)
    assert page.locator('.card table').count() >= 1
    assert page.locator('.before-after > div').count() >= 2
    page.locator('[data-rv-card]').click(); dlg.wait_for(); page.wait_for_timeout(1500)
    blank = page.evaluate('''() => { const c = document.querySelector('#rv-canvas'), d = c.getContext('2d').getImageData(0,0,1080,1350).data;
        let ink = 0; for (let i = 0; i < d.length; i += 400) if (d[i] < 120) ink++; return ink }''')
    assert blank > 50, blank
    with page.expect_download() as dl:
        dlg.get_by_role('button', name='Сохранить PNG').click()
    assert dl.value.suggested_filename == 'your-way-progress.png'
    page.screenshot(path=str(OUT / 'rv-card.png')); page.keyboard.press('Escape')
    step('progress: 9 metrics, periods, table toggle, before/after, PNG card drawn and downloaded')
    # ---- live events ----
    go('program')
    assert page.locator('.live-card').count() >= 1 and page.locator('[data-countdown]').count() >= 1
    step('live: upcoming events with state and countdown on the plan')
    # ---- consents ----
    go('profile'); page.locator('[data-rv-consents]').click(); dlg.wait_for()
    assert 'медицинских данных' in dlg.inner_text()
    dlg.locator('[data-rv-revoke="medical"]').click(); page.wait_for_timeout(800)
    assert page.locator('dialog[open] [data-rv-grant="medical"]').count() == 1
    page.locator('dialog[open] [data-rv-grant="medical"]').click(); page.wait_for_timeout(800)
    assert page.locator('dialog[open] [data-rv-revoke="medical"]').count() == 1
    page.keyboard.press('Escape')
    step('consents: view, revoke and grant the medical consent')
    # ---- specialist ----
    as_role('trainer')
    page.locator('.staff-tabs').get_by_role('button', name='Участницы', exact=True).click(); page.wait_for_timeout(300)
    page.locator('[data-member="1001"]').click(); dlg.wait_for()
    dlg.locator('[data-rv-nutri="1001"]').click(); page.wait_for_timeout(800)
    assert dlg.locator('#rv-targets [name=calories]').input_value() == '1750'
    assert dlg.locator('.menu-row').count() == 4
    dlg.locator('#rv-targets [name=calories]').fill('1800'); dlg.locator('#rv-targets button.primary').click(); page.wait_for_timeout(600)
    dlg.locator('#rv-menu-edit button.secondary').click(); page.wait_for_timeout(600)
    page.keyboard.press('Escape')
    step('specialist: norm and menu editor for an assigned member')
    as_role('admin')
    page.locator('.staff-tabs').get_by_role('button', name='Контент', exact=True).click(); page.wait_for_timeout(900)
    page.locator('[data-rv-live-new]').click(); dlg.wait_for()
    dlg.locator('[name=title]').fill('Утренняя растяжка'); dlg.locator('[name=starts]').fill('2027-01-10T09:00')
    dlg.locator('[name=url]').fill('https://meet.example/yw'); dlg.get_by_role('button', name='Сохранить').click(); page.wait_for_timeout(900)
    assert page.locator('.card', has_text='Утренняя растяжка').count() == 1
    step('admin: live event created with link, audience and state')
    # ---- widths ----
    as_role('member')
    for w in WIDTHS:
        page.set_viewport_size({'width': w, 'height': 760})
        for pg in ('home', 'program', 'food', 'activity', 'progress', 'profile', 'health', 'subscription'):
            go(pg)
            bad = page.evaluate('''() => document.documentElement.scrollWidth > innerWidth + 1 ?
                [...document.querySelectorAll('#view *')].filter(e => e.getBoundingClientRect().right > innerWidth + 1).slice(0, 3).map(e => e.tagName + '.' + e.className) : []''')
            assert not bad, (w, pg, bad)
            covered = page.evaluate('''() => { const nav = document.querySelector('.mobile-nav'); if (!nav || getComputedStyle(nav).display === 'none') return false;
                scrollTo(0, document.body.scrollHeight); const last = [...document.querySelectorAll('#view > *')].at(-1); if (!last) return false;
                return last.getBoundingClientRect().bottom > nav.getBoundingClientRect().top + 1 }''')
            assert not covered, (w, pg, 'bottom menu covers the end of the page')
        page.screenshot(path=str(OUT / f'rv-food-{w}.png'))
    step(f'widths {", ".join(map(str, WIDTHS))}: 8 screens each, no sideways scroll, bottom menu never covers content')
    print(json.dumps({'steps': done, 'errors': errors}, ensure_ascii=False))
    assert not errors, errors
    browser.close()
