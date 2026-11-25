"""Browser check of «Все экраны» (demo): every entry opens its screen with the right role, no errors, no sideways scroll.

Usage: python qa_tour.py [base_url] [screens_dir]   (QA_DEPS = Playwright folder). Run on a clean demo DB.
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.environ.get('QA_DEPS', str(Path('.qa-deps').resolve())))
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8783/'
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else 'qa'); OUT.mkdir(parents=True, exist_ok=True)

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda m: m.type == 'error' and errors.append(m.text))
    page.goto(BASE, wait_until='networkidle')
    page.get_by_role('button', name='Посмотреть все экраны').click()
    items = page.locator('dialog[open] .tour-item')
    keys = items.evaluate_all('els => els.map(e => [e.dataset.tour, e.querySelector("span").textContent])')
    assert len(keys) == 34, len(keys)
    report = []
    for n, (key, title) in enumerate(keys):
        if n: page.locator('[data-action="tour"]').first.click()
        page.locator(f'dialog[open] [data-tour="{key}"]').click(); page.wait_for_timeout(700)
        shown = page.evaluate('''() => ({page: typeof page === 'string' ? page : null, role: state?.user?.role || 'opener',
            tab: document.querySelector('.staff-tabs [aria-current="page"]')?.textContent || '',
            dialog: document.querySelector('dialog[open] h2')?.textContent || '',
            heading: document.querySelector('#view h1, .opener h1')?.textContent || '',
            overflow: document.documentElement.scrollWidth > innerWidth})''')
        assert not shown['overflow'], (title, shown)
        assert shown['heading'] or shown['dialog'], (title, shown)
        report.append(f"{title}: {shown['role']}/{shown['page']}{'/' + shown['tab'] if shown['tab'] else ''}{' · ' + shown['dialog'] if shown['dialog'] else ''}")
        page.screenshot(path=str(OUT / f'tour-{n:02}.png'))
        if page.locator('dialog[open]').count(): page.keyboard.press('Escape')
        time.sleep(3.5)  # stay under the 15 logins/minute limit
    print('\n'.join(report))
    print(json.dumps({'screens': len(report), 'errors': errors}, ensure_ascii=False))
    assert not errors, errors
    browser.close()
