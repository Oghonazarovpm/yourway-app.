"""Browser check of lesson video hosting and view analytics.

Usage: python qa_analytics.py [base_url] [screens_dir]  (QA_DEPS = Playwright folder, QA_VIDEO = MP4, default: Windows system clip).
Run on a clean demo DB.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ.get('QA_DEPS', str(Path('.qa-deps').resolve())))
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8783/'
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else 'qa'); OUT.mkdir(parents=True, exist_ok=True)
VIDEO = Path(os.environ.get('QA_VIDEO', r'C:\Windows\SystemApps\Microsoft.Windows.CloudExperienceHost_cw5n1h2txyewy\media\oobe-intro.mp4'))
done, watch_calls = [], []


def step(name):
    done.append(name); print('ok:', name, flush=True)


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True,
                                args=['--autoplay-policy=no-user-gesture-required'])
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda m: m.type == 'error' and '429' not in m.text and errors.append(m.text))
    page.on('response', lambda r: ('/api/watch' in r.url and watch_calls.append(r.status)) or (r.status >= 400 and r.status != 429 and print('HTTP', r.status, r.url, flush=True)))

    def shot(name):
        page.wait_for_timeout(450)
        assert page.evaluate('document.documentElement.scrollWidth<=innerWidth'), name + ': overflow'
        page.screenshot(path=str(OUT / f'{name}.png'), full_page=True)

    def as_role(role):
        page.evaluate('r=>login({demo:r})', role); page.wait_for_timeout(300)

    def go(route):
        page.evaluate('p=>navigate(p)', route); page.wait_for_timeout(250)

    def tab(label):  # staff cabinet is split into sections
        page.locator('.staff-tabs').get_by_role('button', name=label, exact=True).click(); page.wait_for_timeout(250)

    dlg = lambda: page.locator('dialog[open]')
    vid = "document.querySelector('dialog[open] .lesson-player video')"
    page.goto(BASE, wait_until='networkidle')
    as_role('admin'); go('staff'); tab('Контент')
    page.locator('.material', has_text='Добро пожаловать').click()
    dlg().locator('#lesson-video-form [name=file]').set_input_files(str(VIDEO))
    dlg().get_by_role('button', name='Загрузить видео').click()
    page.get_by_text('Видео занятия загружено').wait_for()
    tab('Аналитика'); page.get_by_text('Пока никто не смотрел.').wait_for(); step('admin uploads lesson video, analytics empty')

    as_role('member'); go('program')
    page.locator('.lesson-row', has_text='Добро пожаловать').click()
    page.wait_for_selector('dialog[open] .lesson-player video')
    assert page.evaluate(vid + ".getAttribute('controlslist')") == 'nodownload'
    assert dlg().get_by_text('Видео или аудио пока не прикреплено.').count() == 0, 'stale «no video» text under the player'
    page.evaluate(vid + '.muted=true'); page.evaluate(vid + '.play()'); page.wait_for_timeout(1800)
    page.evaluate(vid + '.pause()'); page.wait_for_timeout(600)       # pause → flush
    page.evaluate(vid + '.currentTime=0.2'); page.evaluate(vid + '.play()'); page.wait_for_timeout(1200)  # seek back and rewatch
    page.evaluate(vid + '.pause()'); page.wait_for_timeout(600)
    shot('a1-member-player')
    dlg().get_by_role('button', name='Закрыть').click(); page.wait_for_timeout(800)  # close → final flush
    assert watch_calls and all(s == 200 for s in watch_calls), watch_calls; step(f'member watches with pause and seek, {len(watch_calls)} reports accepted')

    state = page.evaluate("(async()=>{await refresh();return state.materials.find(m=>m.title==='Добро пожаловать')})()")
    assert state['watch'] and state['watch']['percent'] > 0 and not state['done'], state
    page.locator('.lesson-row', has_text='Добро пожаловать').click(); page.wait_for_selector('dialog[open] .lesson-player video')
    page.get_by_text('Просмотрено', exact=False).wait_for()
    note = dlg().locator('.lesson-player .small').inner_text()
    dlg().get_by_role('button', name='Закрыть').click()
    step(f"reopen: {note.split('.')[0]}; watching did not mark the lesson done")

    as_role('admin'); go('staff'); tab('Аналитика')
    card = page.locator('.view-card', has_text='Добро пожаловать')
    card.locator('.view-stats').get_by_text('смотрели', exact=True).wait_for()
    assert card.locator('.view-stats div').first.locator('b').inner_text() == '1'
    card.get_by_role('button', name='По участницам →').click()
    page.locator('.view-card', has_text='Добро пожаловать').get_by_text('Амина').wait_for()
    assert page.locator('.view-card', has_text='Добро пожаловать').get_by_text('без отметки').count() == 1
    shot('a2-admin-analytics'); step('admin sees viewers, retention bars, per-member row, separate from «Выполнила»')

    as_role('trainer'); go('staff'); tab('Аналитика')
    page.locator('.view-card', has_text='Добро пожаловать').locator('.retention').wait_for(); step('trainer sees analytics of assigned members')

    print(json.dumps({'errors': errors, 'steps': done, 'watch_reports': watch_calls}, ensure_ascii=False))
    assert not errors, errors
    browser.close()
