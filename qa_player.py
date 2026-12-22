"""Lesson player: an expired link is renewed and playback continues from the same second; after access ends it stops.

Usage: python qa_player.py [base_url] [screens_dir]   (QA_DEPS, QA_DB = the demo DB of that server; clips on)
"""
import os, sqlite3, sys, time
sys.path.insert(0, os.environ['QA_DEPS'])
from playwright.sync_api import sync_playwright  # noqa: E402
BASE = sys.argv[1]
with sync_playwright() as p:
    b = p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
    pg = b.new_page(viewport={'width': 390, 'height': 844})
    pg.goto(BASE, wait_until='networkidle'); pg.evaluate("async () => { await login({demo:'member'}) }"); pg.wait_for_timeout(300)
    pg.evaluate("navigate('program')"); pg.wait_for_timeout(400)
    pg.evaluate("document.querySelector(`[data-material='${state.materials.find(m=>m.has_video&&!m.locked).id}']`).click()")
    v = "document.querySelector('.lesson-player video')"
    pg.wait_for_function('() => ' + v + '?.readyState >= 2')  # a function, not a string: the CSP forbids eval
    pg.evaluate(f"(async()=>{{const v={v}; v.muted=true; await v.play(); v.currentTime=12}})()"); pg.wait_for_timeout(700)
    # What the browser meets after 15 minutes: the server refuses the old address, the element reports a media error.
    old = pg.evaluate(v + '.src'); stale = old.split('sig=')[1]
    pg.route('**/media/lesson/**', lambda r: r.fulfill(status=403, body='') if stale in r.request.url and 'again' in r.request.url else r.continue_())
    with pg.expect_response(lambda r: 'video-link' in r.url and r.status == 200):
        # Same expired link asked again; the element keeps reporting the second it stopped at, as it does mid-lesson.
        pg.evaluate(f"""u => {{ const v = {v}; Object.defineProperty(v, 'currentTime', {{ get: () => 12, set() {{}}, configurable: true }});
            v.addEventListener('error', () => {{ delete v.currentTime }}, {{ once: true }}); v.src = u }}""", old + '&again=1')
    pg.wait_for_function(f"() => {v}.readyState >= 2 && !{v}.src.includes('again=1')"); pg.wait_for_timeout(900)
    at = pg.evaluate(v + '.currentTime'); assert at >= 11, at
    print('ok: expired link renewed, continues from', round(at), 's')
    pg.evaluate(v + '.currentTime = 25'); pg.wait_for_timeout(700); assert pg.evaluate(v + '.currentTime') >= 24.5; print('ok: seek after renewal')
    c = sqlite3.connect(os.environ['QA_DB'], timeout=10); c.execute('UPDATE users SET until=? WHERE id=1001', (time.time() - 40 * 86400,)); c.commit(); c.close()
    pg.wait_for_timeout(5200)
    status = pg.evaluate(f"async () => (await fetch({v}.src, {{headers: {{Range: 'bytes=0-99'}}}})).status"); assert status == 403, status
    pg.evaluate(f"() => {{ {v}.load() }}"); pg.locator('.lesson-player .form-error, dialog .form-error[role=alert]:not(:empty)').first.wait_for()
    print('ok: access ended → file refused and the reason is shown'); b.close()
