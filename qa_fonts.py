"""Typography audit against the brandbook: Inter Tight only; Medium (500) headings, Regular (400) text, Light (300) captions;
neutral tracking; line-height 120–140%. Walks every screen and reports what the browser actually renders.

Usage: python qa_fonts.py [base_url]   (QA_DEPS = Playwright folder). Read-only: does not change data.
"""
import collections
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, os.environ.get('QA_DEPS', str(Path('.qa-deps').resolve())))
from playwright.sync_api import sync_playwright  # noqa: E402

BASE = sys.argv[1] if len(sys.argv) > 1 else 'http://127.0.0.1:8782/'
ROUTES = {'member': ['home', 'program', 'progress', 'profile', 'food', 'activity', 'subscription', 'health', 'week', 'history', 'video', 'community'],
          'admin': ['staff'], 'partner': ['partner']}
COLLECT = '''() => {
  const out = [];
  for (const el of document.querySelectorAll('#app *, dialog[open] *, #toast:not([hidden])')) {
    if (!el.childNodes.length || ![...el.childNodes].some(n => n.nodeType === 3 && n.textContent.trim())) continue;
    const r = el.getBoundingClientRect(); if (!r.width || !r.height) continue;
    const s = getComputedStyle(el), size = parseFloat(s.fontSize), lh = s.lineHeight === 'normal' ? null : parseFloat(s.lineHeight) / size;
    out.push({tag: el.tagName.toLowerCase(), cls: el.className && typeof el.className === 'string' ? el.className.split(' ')[0] : '',
      family: s.fontFamily.split(',')[0].replace(/["']/g, '').trim(), weight: +s.fontWeight, size, lh: lh && +lh.toFixed(2),
      tracking: s.letterSpacing, upper: s.textTransform === 'uppercase', text: el.textContent.trim().slice(0, 40)});
  }
  return out;
}'''

with sync_playwright() as p:
    browser = p.chromium.launch(executable_path=r'C:\Program Files\Google\Chrome\Application\chrome.exe', headless=True)
    page = browser.new_page(viewport={'width': 390, 'height': 844})
    page.goto(BASE, wait_until='networkidle')
    items = [dict(x, screen='opener') for x in page.evaluate(COLLECT)]
    loaded = None
    for role, routes in ROUTES.items():
        page.evaluate('r=>login({demo:r})', role); page.wait_for_timeout(500)
        if role == 'member':  # dialogs live outside #app: anketa form, a lesson card, the wellbeing survey, a toast
            for opener in ("profileForm()", "checkinForm()", "document.querySelector('[data-material]').click()", "toast('Сохранено')"):
                page.evaluate(opener); page.wait_for_timeout(400)
                items += [dict(x, screen='member/dialog') for x in page.evaluate(COLLECT)]
                page.evaluate("modal.open && modal.close()")
        for r in routes:
            page.evaluate('p=>navigate(p)', r); page.wait_for_timeout(400)
            tabs = page.locator('.staff-tabs button').all_inner_texts() if r == 'staff' else ['']
            for t in tabs:
                if t:
                    page.locator('.staff-tabs').get_by_role('button', name=t, exact=True).click(); page.wait_for_timeout(300)
                items += [dict(x, screen=f'{role}/{r}{"/" + t if t else ""}') for x in page.evaluate(COLLECT)]
        loaded = page.evaluate("document.fonts.check('300 14px \"Inter Tight\"') && document.fonts.check('500 14px \"Inter Tight\"') && [...document.fonts].some(f=>f.family.replace(/\"/g,'')==='Inter Tight' && f.status==='loaded')")
    browser.close()

problems = collections.defaultdict(list)
for x in items:
    if x['family'] != 'Inter Tight': problems['не Inter Tight: ' + x['family']].append(x)
    if x['weight'] not in (300, 400, 500): problems[f"вес {x['weight']} (в брендбуке только 300/400/500)"].append(x)
    if x['tracking'] not in ('normal', '0px'): problems[f"трекинг {x['tracking']}"].append(x)
    if x['lh'] and not 1.15 <= x['lh'] <= 1.45 and len(x['text']) > 30: problems[f"межстрочный {x['lh']}"].append(x)
weights = collections.Counter(x['weight'] for x in items)
print(json.dumps({'inter_tight_loaded': loaded, 'text_elements': len(items), 'weights_used': dict(weights)}, ensure_ascii=False))
for k, v in sorted(problems.items(), key=lambda kv: -len(kv[1])):
    sample = collections.Counter(f"{x['tag']}.{x['cls']}" for x in v).most_common(6)
    print(f'{len(v):4} × {k}: ' + ', '.join(f'{s} ({n})' for s, n in sample) + f" | напр. «{v[0]['text']}» на {v[0]['screen']}")
light = [x for x in items if x['weight'] == 300]
print(f'Light (300) используется: {len(light)} элементов' + (f", напр. «{light[0]['text']}»" if light else ''))
sys.exit(1 if problems or not loaded else 0)
