"""Browser check of video reports: upload from a lesson, playback via signed link, trainer review, admin metadata-only, delete.

Usage: python qa_video.py [base_url] [screens_dir]  (QA_DEPS = folder with Playwright). Run on a clean demo DB.
The test clip is a Windows system animation (QA_VIDEO to override); no personal recordings are used.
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
done = []


def step(name):
    done.append(name); print('ok:', name, flush=True)


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
    clip = VIDEO.read_bytes()
    assert clip[4:8] == b'ftyp', 'QA_VIDEO must be an MP4/MOV file'

    page = browser.new_page(viewport={'width': 390, 'height': 844})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda m: m.type == 'error' and '429' not in m.text and errors.append(m.text))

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

    def video_ready():
        for _ in range(40):
            state = page.evaluate("(()=>{const v=document.querySelector('dialog[open] video.report-video');return v?[v.readyState,v.duration,v.error&&v.error.code]:null})()")
            if state and state[2]: raise AssertionError('video error ' + str(state))
            if state and state[0] >= 1: return state
            page.wait_for_timeout(250)
        raise AssertionError('video did not load: ' + str(state))

    page.goto(BASE, wait_until='networkidle')
    page.get_by_role('button', name='Я уже участница').click()
    page.get_by_role('button', name='Начать занятие').click()
    page.get_by_role('button', name='Отправить видео тренеру').click()
    page.get_by_role('heading', name='Видео тренеру').wait_for()
    assert page.locator('#video-form [name=material_id]').input_value() != '', 'lesson should be preselected'
    shot('v1-form'); step('lesson → video form with lesson preselected')
    page.locator('#video-form [name=file]').set_input_files(files=[{'name': 'test.mp4', 'mimeType': 'video/mp4', 'buffer': clip}])
    page.locator('#video-form [name=note]').fill('Тест: проверьте технику')
    page.get_by_role('button', name='Отправить видео').click()
    page.get_by_role('heading', name='Видео отправлено').wait_for()
    shot('v2-sent'); step('upload → «Видео отправлено»')
    page.get_by_role('button', name='Смотреть').first.click()
    ready = video_ready(); assert ready[1] > 0 or ready[1] is None or str(ready[1]) == 'Infinity', ready
    page.get_by_role('button', name='Закрыть').click(); step('member plays own video via signed link')

    as_role('trainer'); go('staff'); tab('Видеоотчёты')
    page.get_by_role('button', name='Смотреть и ответить').first.click()
    video_ready(); shot('v3-trainer-review')
    page.locator('dialog[open] [name=feedback]').fill('Тест: колени не выходят за носки, спина ровная')
    page.get_by_role('button', name='Отправить ответ').click()
    page.get_by_text('Ответ отправлен участнице').wait_for(); step('trainer watches and replies')

    as_role('admin'); go('staff'); tab('Аналитика')
    page.get_by_role('heading', name='Видеоотчёты', exact=True).wait_for()
    assert page.locator('[data-video-review]').count() == 0, 'admin must not get playback buttons'
    admin_token = page.evaluate("sessionStorage.getItem('fitness-session')")
    assert page.request.get(BASE + 'api/video-reports/1/link', headers={'Authorization': 'Bearer ' + admin_token}).status == 403
    assert page.get_by_text('Ответ дан', exact=True).count() >= 1; step('admin sees status only')

    as_role('member'); go('video')
    page.get_by_text('Тест: колени не выходят за носки, спина ровная').wait_for()
    shot('v4-feedback'); step('member sees trainer reply')
    page.get_by_role('button', name='Удалить').first.click()
    page.get_by_role('button', name='Удалить видео').click()
    page.get_by_text('Файл удалён. Ответ тренера сохранён.').wait_for(); step('member deletes file, reply kept')

    as_role('newcomer'); go('video')
    page.get_by_text('Тренер ещё не назначен').wait_for(); shot('v5-no-trainer'); step('no trainer → clear empty state')

    print(json.dumps({'errors': errors, 'steps': done, 'clip_bytes': len(clip)}, ensure_ascii=False))
    assert not errors, errors
    browser.close()
