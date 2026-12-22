"""Two independent browsers against the public demo: each visitor's data stays in their own workspace.

The public demo only runs on HTTPS, so the browsers open https://demo.test and every request is answered by a local
throwaway public-demo server (qa_public_server on 8785, public_url=https://demo.test).
Usage: python qa_isolation.py [local_base]   (QA_DEPS = Playwright folder)
"""
import json
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, os.environ.get('QA_DEPS', str(Path('.qa-deps').resolve())))
from playwright.sync_api import sync_playwright  # noqa: E402

LOCAL = (sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8785').rstrip('/')
PUBLIC = 'https://demo.test'
done = []


def step(name):
    done.append(name); print('ok:', name, flush=True)


def browser_context(browser, errors, who):
    ctx = browser.new_context(viewport={'width': 390, 'height': 844})
    ctx.route(f'{PUBLIC}/**', lambda route: route.fulfill(response=route.fetch(url=route.request.url.replace(PUBLIC, LOCAL))))
    page = ctx.new_page()
    page.on('pageerror', lambda e: errors.append(f'{who}: {e}'))
    page.on('console', lambda m: m.type == 'error' and 'status of 40' not in m.text and errors.append(f'{who}: {m.text}'))
    page.goto(PUBLIC + '/', wait_until='networkidle')
    return ctx, page


def as_role(page, role):
    page.evaluate('async r => { await login({demo: r}) }', role); page.wait_for_timeout(300)


def tab(page, label):
    page.locator('.staff-tabs').get_by_role('button', name=label, exact=True).click(); page.wait_for_timeout(300)


with sync_playwright() as p, tempfile.TemporaryDirectory() as tmp:
    pdf = Path(tmp) / 'check.pdf'; pdf.write_bytes(b'%PDF-1.4 receipt of visitor A')
    browser = p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
    errors = []
    ctx_a, a = browser_context(browser, errors, 'A')
    ctx_b, b = browser_context(browser, errors, 'B')
    cookie = lambda ctx: [c for c in ctx.cookies(PUBLIC) if c['name'] == 'yw_demo']

    # ---- Visitor A: full payment path inside one workspace ----
    a.get_by_role('button', name='Начать').click(); a.wait_for_function('() => !!state?.user'); a.wait_for_timeout(300)
    c = cookie(ctx_a); assert c and c[0]['httpOnly'] and c[0]['secure'] and len(c[0]['value']) == 64, c
    step('A: «Начать» creates own workspace (HttpOnly, Secure, 256-bit secret)')
    a.evaluate('profileForm()'); a.wait_for_timeout(300)
    f = a.locator('dialog[open] form')
    f.locator('[name=name]').fill('Алиса из демо A'); f.locator('[name=goal]').fill('Проверка изоляции')
    f.locator('[name=start_weight]').fill('60'); f.locator('[name=height]').fill('165')
    a.evaluate('''() => { const f = document.querySelector('dialog[open] form');
        f.querySelectorAll('.q-opts, fieldset').forEach(g => { const i = g.querySelector('input[type=radio],input[type=checkbox]'); if (i) i.checked = true });
        f.querySelectorAll('input[type=number][name^=q]').forEach(i => i.value = i.min || 1);
        f.querySelectorAll('textarea[name^=q], input[type=text][name^=q]').forEach(i => i.value = i.value || 'демо') }''')
    f.locator('[name=consent]').check(); f.locator('button.primary').click(); a.wait_for_timeout(800)
    a.evaluate("navigate('subscription')"); a.wait_for_timeout(400)
    a.locator('[data-buy]').first.click(); a.wait_for_timeout(600)
    a.locator('#receipt-form [name=file]').set_input_files(str(pdf)); a.locator('#receipt-form button.primary').click(); a.wait_for_timeout(900)
    assert a.locator('.tag', has_text='проверке').count() >= 1 or 'провер' in a.locator('#view').inner_text(), a.locator('#view').inner_text()[:400]
    order_id = a.evaluate('state.orders[0].id')
    step(f'A: anketa → tariff → receipt uploaded (order YW-{order_id} waits for review)')

    # ---- Visitor B: own workspace, sees nothing of A ----
    as_role(b, 'admin')
    assert cookie(ctx_b) and cookie(ctx_b)[0]['value'] != cookie(ctx_a)[0]['value']
    tab(b, 'Чеки')
    text_b = b.locator('#view').inner_text()
    # With examples on, B has its own sample receipt — but never A's order or name.
    assert 'Алиса из демо A' not in text_b and f'YW-{order_id} ' not in text_b, text_b[:400]
    tab(b, 'Участницы'); assert 'Алиса из демо A' not in b.locator('#view').inner_text()
    step("B: demo admin sees no receipt and no participant of A")
    probes = b.evaluate('''async id => {
        const h = {Authorization: 'Bearer ' + token};
        const r1 = await fetch('/api/receipts/' + id, {headers: h});
        const r2 = await fetch('/api/login', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({demo: 'newcomer', guest: 1003})});
        const t = (await r2.json()).token; const me = await (await fetch('/api/me', {headers: {Authorization: 'Bearer ' + t}})).json();
        return [r1.status, me.orders.length, me.user.name] }''', order_id)
    assert probes[0] in (403, 404) and probes[1] == 0 and probes[2] != 'Алиса из демо A', probes
    step(f'B: direct API to A\'s receipt → {probes[0]}; «guest» id in login gives B its own participant')
    stolen = a.evaluate('token')
    st = b.evaluate("async t => (await fetch('/api/me', {headers: {Authorization: 'Bearer ' + t}})).status", stolen)
    assert st == 401, st; step("B: A's session token is useless without A's workspace secret → 401")

    # ---- Visitor A: admin of own workspace approves; reload keeps the workspace ----
    as_role(a, 'admin'); tab(a, 'Чеки')
    assert 'Алиса из демо A' in a.locator('#view').inner_text()
    a.get_by_role('button', name='Подтвердить перевод').first.click(); a.wait_for_timeout(800)
    step('A: own demo admin sees the receipt and approves it')
    a.reload(wait_until='networkidle'); a.wait_for_timeout(500)
    as_role(a, 'newcomer'); a.evaluate("navigate('subscription')"); a.wait_for_timeout(400)
    assert a.evaluate('state.orders[0].status') == 'approved' and a.evaluate('state.user.active'), a.evaluate('state.orders')
    step('A: after reload the same workspace is back — order approved, access open')

    print(json.dumps({'steps': done, 'errors': errors}, ensure_ascii=False))
    assert not errors, errors
    browser.close()
