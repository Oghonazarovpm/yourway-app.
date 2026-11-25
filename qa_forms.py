"""Browser check of the questionnaire/survey editor and dynamic forms.

Usage: python qa_forms.py [base_url] [screens_dir]  (QA_DEPS = folder with Playwright). Run on a clean demo DB.
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ.get('QA_DEPS', str(Path('.qa-deps').resolve())))
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8783/'
OUT = Path(sys.argv[2] if len(sys.argv) > 2 else 'qa'); OUT.mkdir(parents=True, exist_ok=True)
done = []


def step(name):
    done.append(name); print('ok:', name, flush=True)


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda m: m.type == 'error' and '429' not in m.text and errors.append(m.text + ' @ ' + str(m.location.get('url'))))
    page.on('requestfailed', lambda r: print('request failed:', r.url, r.failure, flush=True))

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
    page.goto(BASE, wait_until='networkidle')
    as_role('admin'); go('staff'); tab('Контент')
    page.get_by_role('heading', name='Анкета и опросы').wait_for()
    shot('f1-editor'); step('admin sees editor with demo questions')

    page.get_by_role('button', name='＋ Вопрос').click()
    dlg().locator('[name=label]').fill('Тест: где удобнее заниматься?')
    dlg().locator('[name=kind]').select_option('choice')
    assert not dlg().locator('.q-opts').is_hidden()
    dlg().locator('[name=options]').fill('Дома\nВ зале\nНа улице')
    dlg().locator('[name=required]').check()
    dlg().get_by_role('button', name='Сохранить вопрос').click()
    page.get_by_text('Вопрос сохранён').wait_for()
    page.locator('.q-row', has_text='Тест: где удобнее заниматься?').wait_for(); step('admin adds required choice question')

    page.get_by_role('button', name='＋ Вопрос').click()
    dlg().locator('[name=kind]').select_option('number')
    assert dlg().locator('.q-opts').is_hidden() and not dlg().locator('.q-range').is_hidden()
    dlg().locator('[name=label]').fill('Тест: оставить и удалить')
    dlg().get_by_role('button', name='Сохранить вопрос').click(); page.get_by_text('Вопрос сохранён').wait_for()
    page.locator('.q-row', has_text='Тест: оставить и удалить').get_by_role('button', name='Удалить').click()
    dlg().get_by_role('button', name='Удалить вопрос').click(); page.get_by_text('Вопрос удалён').wait_for()
    assert page.locator('.q-row', has_text='Тест: оставить и удалить').count() == 0; step('type switch shows right fields; unanswered question deleted')

    row = page.locator('.q-row', has_text='Тест: где удобнее заниматься?')
    row.get_by_role('button', name='Выше').click(); page.get_by_text('Порядок изменён').wait_for()
    page.get_by_role('button', name='Как видит участница →').click()
    dlg().get_by_text('Тест: где удобнее заниматься?').wait_for(); shot('f2-preview'); page.keyboard.press('Escape'); step('reorder and preview')

    as_role('member'); go('profile')
    page.get_by_role('button', name='Моя анкета').click()
    form = page.locator('#intake-form')
    form.get_by_text('Тест: где удобнее заниматься?').wait_for()
    form.locator('.q-option', has_text='Занималась раньше').click()
    form.locator('.q-option', has_text='4–5 раз в неделю').click()
    form.locator('.q-option', has_text='Больше энергии').click(); form.locator('.q-option', has_text='Гибкость').click()
    form.locator('.q-option', has_text='В зале').click()
    form.locator('[name=consent]').check()
    shot('f3-member-intake')
    form.get_by_role('button', name='Сохранить анкету').click(); page.get_by_text('Сохранено', exact=True).wait_for()
    answers = page.evaluate('state.answers')
    assert ['Больше энергии', 'Гибкость'] in answers.values() and 'В зале' in answers.values(), answers; step('member answers all types, saved')

    page.get_by_role('button', name='Опрос самочувствия').click()
    survey = page.locator('#survey-form'); survey.wait_for()
    survey.locator('input[type=number]').fill('7.5')
    survey.locator('.q-option', has_text='Нет').click()
    shot('f4-member-survey')
    survey.get_by_role('button', name='Сохранить ответ').click(); page.get_by_text('Сохранено', exact=True).wait_for(); step('member fills survey with number and yes/no')

    as_role('admin'); go('staff'); tab('Контент')
    page.locator('.q-row', has_text='Тест: где удобнее заниматься?').get_by_role('button', name='Изменить').click()
    assert dlg().get_by_text('форму и тип изменить нельзя').count() == 1
    dlg().locator('[name=label]').fill('Тест: формат занятий'); dlg().get_by_role('button', name='Сохранить вопрос').click(); page.get_by_text('Вопрос сохранён').wait_for()
    page.locator('.q-row', has_text='Тест: формат занятий').get_by_role('button', name='В архив').click(); page.get_by_text('Вопрос в архиве').wait_for()
    step('rename answered question, then archive')

    as_role('trainer'); go('staff'); tab('Участницы')
    page.locator('[data-member="1001"]').click()
    box = dlg().locator('.staff-profile')
    box.get_by_text('Тест: где удобнее заниматься?', exact=True).wait_for()  # answer keeps the wording it was given under
    box.get_by_text('Больше энергии, Гибкость').wait_for()
    box.get_by_text('Сколько часов спали прошлой ночью?', exact=True).wait_for()  # latest survey answers
    assert '7,5' in box.inner_text()
    shot('f5-trainer-answers'); step('trainer sees answers with original wording and latest survey')

    as_role('member'); go('profile'); page.get_by_role('button', name='Моя анкета').click()
    assert page.locator('#intake-form').get_by_text('Тест: формат занятий').count() == 0; step('archived question hidden from member')

    print(json.dumps({'errors': errors, 'steps': done}, ensure_ascii=False))
    assert not errors, errors
    browser.close()
