"""Clicks every button and link on every screen of «Все экраны» and reports controls that do nothing or throw.

A control "works" if after the click something observable happens: page/section/dialog change, view content change,
a toast, a network request, a download or a link with a real address. Run on a clean demo DB (it changes demo data).
Usage: python qa_buttons.py [base_url]   (QA_DEPS = Playwright folder)
"""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, os.environ.get('QA_DEPS', str(Path('.qa-deps').resolve())))
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8783/'
SKIP = ('logout',)  # checked separately: it ends the session
GOTO = '''async key => {
  const [group, i] = key.split('|'), [, role, pg, tab, extra] = TOUR.find(([g]) => g === group)[1][+i];
  if (modal.open) modal.close();
  if (role === 'opener') { token = ''; sessionStorage.removeItem('fitness-session'); state = null; loginView(); return }
  const want = {member: 1001, newcomer: 1003, admin: 9001, trainer: 9002, doctor: 9003, partner: 9004}[role];
  if (!state || state.user.id !== want) { await login({demo: role}); window.__logins = (window.__logins || 0) + 1 }
  if (pg) await navigate(pg);
  if (tab) { staffTab = tab; render() }
  const mats = state.materials || [];
  if (extra === 'lesson') { const m = mats.find(x => !x.locked); if (m) document.querySelector(`[data-material="${m.id}"]`)?.click() }
  if (extra === 'reaction') { let m = mats.find(x => x.done) || mats.find(x => !x.locked); if (m && !m.done) { await api('complete', {id: m.id, done: true}); await refresh() } if (m) reactionSheet(m.id) }
  if (extra === 'checkin') checkinForm();
  if (extra === 'anketa') profileForm();
  await new Promise(r => setTimeout(r, 250));
}'''
CONTROLS = '''() => { const root = modal.open ? modal : (document.querySelector('#view') || document.querySelector('#app'));
  return [...root.querySelectorAll('button, a[href], summary')].filter(e => { const r = e.getBoundingClientRect(); return r.width && r.height && !e.disabled })
    .map((e, i) => ({i, text: (e.innerText || e.getAttribute('aria-label') || e.title || '').trim().replace(/\\s+/g, ' ').slice(0, 50),
      action: e.dataset.action || '', href: e.getAttribute('href') || '', tag: e.tagName.toLowerCase(), current: e.classList.contains('selected') || e.getAttribute('aria-current') === 'page' || e.getAttribute('aria-pressed') === 'true' || (e.dataset.planDay === 'all' && selectedDay === null), submit: e.type === 'submit' && !!e.form})) }'''
SNAP = '''() => ({page, tab: typeof staffTab === 'string' ? staffTab : '', modal: modal.open ? modal.innerHTML.length + ':' + modal.innerHTML.slice(0, 200) : '',
  view: (document.querySelector('#app')?.innerHTML || '').length, hash: [...(document.querySelector('#app')?.innerHTML || '')].reduce((h, c) => (h * 31 + c.charCodeAt(0)) | 0, 0),
  toast: document.querySelector('#toast:not([hidden])')?.textContent || '', open: !!document.querySelector('details[open]')})'''
CLICK = '''i => { const root = modal.open ? modal : (document.querySelector('#view') || document.querySelector('#app'));
  const el = [...root.querySelectorAll('button, a[href], summary')].filter(e => { const r = e.getBoundingClientRect(); return r.width && r.height && !e.disabled })[i];
  if (el.tagName === 'A' && /^https?:|^tg:/.test(el.getAttribute('href'))) return 'external';
  if (el.closest('details:not([open])') && el.tagName !== 'SUMMARY') return 'validation';
  if (el.type === 'submit' && el.form && !el.form.checkValidity()) { el.form.reportValidity(); return 'validation' }
  el.click(); return 'clicked' }'''

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
    ctx = browser.new_context(viewport={'width': 390, 'height': 844}, accept_downloads=True)
    page = ctx.new_page()
    errors, requests = [], []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.on('console', lambda m: m.type == 'error' and '429' not in m.text and errors.append(m.text))
    page.on('request', lambda r: '/api/' in r.url and r.method == 'POST' and requests.append(r.url))
    page.on('download', lambda d: requests.append('download'))
    page.on('dialog', lambda d: (requests.append('confirm'), d.dismiss()))  # «Удалить?» asked = the button works; answer: no
    page.goto(BASE, wait_until='networkidle')
    keys = page.evaluate('() => TOUR.flatMap(([g, items]) => items.map((it, i) => [g + "|" + i, it[0]]))')
    part, parts = map(int, os.environ.get('QA_PART', '1/1').split('/'))  # split the screens between parallel runs
    keys = keys[part - 1::parts]
    dead, broken, total = [], [], 0
    for key, title in keys:
        page.evaluate(GOTO, key)
        controls = page.evaluate(CONTROLS)
        for c in controls:
            if c['action'] in SKIP: continue
            page.evaluate(GOTO, key)
            now = page.evaluate(CONTROLS)
            match = [x for x in now if x['text'] == c['text'] and x['action'] == c['action'] and x['href'] == c['href']]
            if not match: continue  # list changed by an earlier click (e.g. a slot was booked) — skip
            before, n_req, n_err = page.evaluate(SNAP), len(requests), len(errors)
            page.evaluate("() => { const t = document.querySelector('#toast'); if (t) { t.hidden = true; t.textContent = '' } }")  # an old identical toast would hide the effect
            before = page.evaluate(SNAP)
            how = page.evaluate(CLICK, match[0]['i']); page.wait_for_timeout(1500 if c['text'] == 'Скопировать' else 600)  # copy falls back after 0.7 s
            after = page.evaluate(SNAP); total += 1
            if len(errors) > n_err: broken.append((title, c['text'], errors[n_err:])); continue
            if how in ('external', 'validation'): continue
            if c['current']: continue  # the section/filter already shown — nothing to change is expected
            if before == after and len(requests) == n_req: dead.append((title, c['text'] or c['tag'], c['action'] or c['href']))
    print(json.dumps({'screens': len(keys), 'controls_clicked': total}, ensure_ascii=False))
    for t, b, a in dead: print(f'НИЧЕГО НЕ ДЕЛАЕТ: {t} → «{b}» ({a})')
    for t, b, e in broken: print(f'ОШИБКА: {t} → «{b}»: {e[0][:200]}')
    browser.close()
    sys.exit(1 if dead or broken else 0)
