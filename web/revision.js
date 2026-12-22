/* Client revision 12.2026: AI food diary, personal menu, steps, progress charts and card, live events, consents.
   Server data only (state from /api/me); localStorage is not used for anything here. */
const MEAL = { breakfast: 'Завтрак', lunch: 'Обед', dinner: 'Ужин', snack: 'Перекус' };
const MEAL_ORDER = ['breakfast', 'lunch', 'dinner', 'snack'];
const KB = [['calories', 'Ккал', 'ккал'], ['protein', 'Белки', 'г'], ['fat', 'Жиры', 'г'], ['carbs', 'Углеводы', 'г']];
const plural = (n, one, few, many) => { const a = Math.abs(n) % 100, b = a % 10; return a > 10 && a < 20 ? many : b === 1 ? one : b > 1 && b < 5 ? few : many };
const nf = n => Math.round(n || 0).toLocaleString('ru-RU');
const rv = { draft: null, addTab: 'text', stepsView: 'week', period: 30, metric: 'weight', table: false, menuDay: 1 };
const shiftDay = (iso, n) => { const d = new Date(iso + 'T12:00:00'); d.setDate(d.getDate() + n); return d.toISOString().slice(0, 10) };
const tsDay = ts => { const d = new Date(ts * 1000); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` };
const dayLabel = iso => new Date(iso + 'T12:00:00').toLocaleDateString('ru-RU', { day: 'numeric', month: 'short' });
const openExternal = url => (window.Telegram?.WebApp?.openLink ? Telegram.WebApp.openLink(url) : window.open(url, '_blank', 'noopener'));

/* ---------- small charts (SVG, fit any width) ---------- */
function rvChart(points, { kind = 'line', unit = '', goal = null } = {}) {
  const pts = points.filter(p => p.v != null && isFinite(p.v));
  if (pts.length < 1) return '<div class="empty small">Пока нет данных за этот период.</div>';
  const W = 340, H = 150, pad = 26, vals = pts.map(p => p.v).concat(goal ? [goal] : []);
  let lo = Math.min(...vals), hi = Math.max(...vals);
  if (kind === 'bar') lo = 0;
  if (hi === lo) { hi += 1; lo = Math.max(0, lo - 1) }
  const x = i => pad + (pts.length === 1 ? (W - 2 * pad) / 2 : i * (W - 2 * pad) / (pts.length - 1));
  const y = v => H - 18 - (v - lo) / (hi - lo) * (H - 38);
  const fmt = v => (Math.abs(v) >= 100 ? nf(v) : String(Math.round(v * 10) / 10).replace('.', ','));
  let body = '';
  if (kind === 'bar') {
    const bw = Math.max(3, Math.min(22, (W - 2 * pad) / pts.length * .62));
    body = pts.map((p, i) => `<rect x="${x(i) - bw / 2}" y="${y(p.v)}" width="${bw}" height="${Math.max(1, H - 18 - y(p.v))}" rx="3" class="${goal && p.v >= goal ? 'bar-hit' : 'bar'}"><title>${p.label}: ${fmt(p.v)} ${unit}</title></rect>`).join('');
  } else {
    body = `<polyline class="line" points="${pts.map((p, i) => `${x(i)},${y(p.v)}`).join(' ')}"/>` +
      pts.map((p, i) => `<circle cx="${x(i)}" cy="${y(p.v)}" r="3.2" class="dot"><title>${p.label}: ${fmt(p.v)} ${unit}</title></circle>`).join('');
  }
  const goalLine = goal ? `<line x1="${pad}" x2="${W - pad}" y1="${y(goal)}" y2="${y(goal)}" class="goal"/><text x="${W - pad}" y="${y(goal) - 4}" text-anchor="end" class="goal-text">цель ${fmt(goal)}</text>` : '';
  return `<svg class="rv-chart" viewBox="0 0 ${W} ${H}" role="img" aria-label="График">${goalLine}${body}
    <text x="${pad}" y="${H - 4}" class="axis">${pts[0].label}</text><text x="${W - pad}" y="${H - 4}" text-anchor="end" class="axis">${pts.at(-1).label}</text>
    <text x="2" y="${y(hi) + 4}" class="axis">${fmt(hi)}</text><text x="2" y="${y(lo)}" class="axis">${fmt(lo)}</text></svg>`;
}

/* ---------- food: aggregates ---------- */
function dayTotals(day) {
  const t = { calories: 0, protein: 0, fat: 0, carbs: 0, entries: 0 };
  for (const e of state.food || []) if (e.day === day) { for (const [k] of KB) t[k] += e[k] || 0; t.entries++ }
  return t;
}
const itemsOf = e => { try { return JSON.parse(e.items || '[]') } catch { return [] } };

function remainingBlock(t) {
  const n = state.nutrition_targets;
  if (!n) return `<p class="small muted">Норму калорий и БЖУ назначает специалист. ${state.user.active ? 'Её можно заказать в «Персональном меню».' : ''}</p>`;
  return `<div class="kbju">${KB.map(([k, label, unit]) => {
    const left = Math.round(n[k] - t[k]), pct = Math.min(100, t[k] / n[k] * 100 || 0);
    return `<div class="kbju-row"><div class="row"><span>${label}</span><span class="small">${nf(t[k])} / ${nf(n[k])} ${unit}</span></div>
      <div class="meter"><i style="width:${pct}%" class="${t[k] > n[k] * 1.1 ? 'over' : ''}"></i></div>
      <span class="small muted">${left >= 0 ? `осталось ${nf(left)} ${unit}` : `больше нормы на ${nf(-left)} ${unit}`}</span></div>`;
  }).join('')}</div><p class="small muted">Норма назначена специалистом${n.restrictions ? ` · ограничения: ${esc(n.restrictions)}` : ''}.</p>`;
}

function entryCard(e) {
  const items = itemsOf(e), approx = e.approximate || e.source?.startsWith('ai');
  return `<article class="food-card"><div class="row"><strong>${esc(e.description)}</strong>${approx ? '<span class="tag soft">оценка</span>' : ''}</div>
    ${items.length ? `<p class="small muted">${items.map(i => `${esc(i.name)} ${String(i.grams).replace('.', ',')} г`).join(' · ')}</p>` : ''}
    <p class="small">${e.calories != null ? `${nf(e.calories)} ккал` : 'ккал не указаны'}${e.protein != null ? ` · Б ${nf(e.protein)} · Ж ${nf(e.fat)} · У ${nf(e.carbs)}` : ''}</p>
    <div class="food-actions"><button class="text-btn" data-rv-edit="${e.id}">Изменить</button><button class="text-btn" data-rv-repeat="${e.id}">Повторить сегодня</button>
      <button class="text-btn danger" data-rv-del="${e.id}">Удалить</button></div></article>`;
}

foodView = function () {
  const day = foodDay, t = dayTotals(day), entries = (state.food || []).filter(e => e.day === day);
  const week = Array.from({ length: 7 }, (_, i) => shiftDay(day, i - 6)).map(d => ({ label: dayLabel(d), v: dayTotals(d).calories || null, d }));
  const logged = week.filter(w => w.v), avg = logged.length ? logged.reduce((s, w) => s + w.v, 0) / logged.length : 0;
  const days = [...new Set((state.food || []).map(e => e.day))].sort().reverse().slice(0, 14);
  const full = MEAL_ORDER.filter(m => entries.some(e => e.meal === m)).length >= 3;
  return head('Питание / дневник', 'Баланс каждый день', 'Фото, текст или продукты с граммами — как удобнее.') + `
  <div class="card"><div class="row"><button class="icon-btn" data-rv-day="-1" aria-label="Предыдущий день">‹</button>
    <label class="day-pick"><span class="sr-only">Дата</span><input type="date" id="rv-food-day" value="${day}" max="${localDay()}"></label>
    <button class="icon-btn" data-rv-day="1" aria-label="Следующий день" ${day >= localDay() ? 'disabled' : ''}>›</button></div>
    <p class="nutrition-total">${nf(t.calories)} <small>ккал${state.nutrition_targets ? ` из ${nf(state.nutrition_targets.calories)}` : ''}</small></p>
    ${remainingBlock(t)}
    ${full ? `<div class="cheer"><img src="${sticker('balance')}" alt=""><span>Дневник за день заполнен — отличная привычка!</span></div>` : ''}
    <div class="button-pair"><button class="primary full" data-rv-add>${icon('plus')}Добавить приём пищи</button>
      <button class="secondary full food-menu" data-rv-menu>Персональное меню</button></div>
    ${state.ai_available ? '' : '<p class="small muted">Распознавание фото и текста ИИ пока не подключено — продукты и граммы вносятся вручную.</p>'}</div>
  ${MEAL_ORDER.map(m => { const list = entries.filter(e => e.meal === m); const kcal = list.reduce((s, e) => s + (e.calories || 0), 0);
    return `<section class="meal-block"><div class="section-head"><h2>${MEAL[m]}</h2><span class="small muted">${list.length ? nf(kcal) + ' ккал' : ''}</span></div>
      ${list.map(entryCard).join('') || `<button class="add-meal" data-rv-add="${m}">＋ Добавить ${MEAL[m].toLowerCase()}</button>`}</section>` }).join('')}
  ${entries.filter(e => !e.meal).length ? `<section class="meal-block"><div class="section-head"><h2>Без категории</h2></div>${entries.filter(e => !e.meal).map(entryCard).join('')}</section>` : ''}
  ${!entries.length ? `<div class="card empty food-empty"><img src="${sticker('avocado')}" alt=""><h3>Начни с одного приёма пищи</h3><p class="small muted">Например: «Два яйца, авокадо, хлеб и кофе».</p></div>` : ''}
  <div class="card"><div class="row"><h3>Неделя</h3><span class="small muted">${logged.length ? `в среднем ${nf(avg)} ккал в день` : 'нет записей'}</span></div>
    ${rvChart(week.map(w => ({ label: w.label, v: w.v })), { kind: 'bar', unit: 'ккал', goal: state.nutrition_targets?.calories })}</div>
  <div class="card"><h3>История</h3><div class="history-days">${days.map(d => `<button class="chip ${d === day ? 'selected' : ''}" data-rv-goto="${d}">${dayLabel(d)} · ${nf(dayTotals(d).calories)} ккал</button>`).join('') || '<p class="small muted">Здесь появятся прошлые дни.</p>'}</div></div>`;
};

/* ---------- food: add / edit dialog ---------- */
function addDialog(meal = '', entry = null, fresh = false) {
  rv.draft = entry ? { id: entry.id, meal: entry.meal || meal || 'breakfast', items: itemsOf(entry), description: entry.description, source: entry.source,
    manualTotals: itemsOf(entry).length ? null : { calories: entry.calories, protein: entry.protein, fat: entry.fat, carbs: entry.carbs } } : null;
  if (rv.draft) return draftDialog();
  rv.addMeal = meal || guessMeal();
  const tabs = [['photo', 'Фото'], ['text', 'Текстом'], ['manual', 'Вручную']];
  if (fresh) rv.addTab = state.ai_available ? 'text' : 'manual';  // without AI the manual tab opens first
  show(`<h2>Приём пищи</h2>${mealSelect(rv.addMeal)}
    <div class="seg" role="tablist">${tabs.map(([k, l]) => `<button role="tab" aria-selected="${rv.addTab === k}" class="${rv.addTab === k ? 'selected' : ''}" data-rv-tab="${k}">${l}</button>`).join('')}</div>
    ${rv.addTab === 'photo' ? (state.ai_available ? `<form id="rv-photo"><label class="upload">${icon('plus')}<span>Сфотографировать или выбрать фото блюда</span><input type="file" name="file" accept="image/*" capture="environment" required></label>
        <p class="small muted">ИИ оценит продукты, граммы и КБЖУ. Перед сохранением всё можно исправить.</p><button class="primary full">Распознать</button>${errorBlock}</form>` : aiOff())
    : rv.addTab === 'text' ? (state.ai_available ? `<form id="rv-text"><label>Что вы съели?<textarea name="text" maxlength="1000" required placeholder="Сегодня съела два яйца, авокадо, хлеб и выпила кофе"></textarea></label>
        <p class="small muted">Укажите количество, если знаете: «150 г гречки», «2 ложки».</p><button class="primary full">Распознать</button>${errorBlock}</form>` : aiOff())
    : manualForm([])}`);
}
const aiOff = () => '<div class="notice">ИИ пока не подключён. Внесите продукты и граммы на вкладке «Вручную».</div>';
const guessMeal = () => { const h = new Date().getHours(); return h < 11 ? 'breakfast' : h < 16 ? 'lunch' : h < 21 ? 'dinner' : 'snack' };
const mealSelect = v => `<label>Приём пищи<select id="rv-meal">${MEAL_ORDER.map(m => `<option value="${m}" ${m === v ? 'selected' : ''}>${MEAL[m]}</option>`).join('')}</select></label>`;
const itemRow = (i = {}) => `<div class="item-row"><input name="name" placeholder="Продукт" value="${esc(i.name || '')}" required aria-label="Продукт">
  <input name="grams" type="number" min="0" max="5000" step="1" placeholder="г" value="${i.grams ?? ''}" aria-label="Граммы">
  ${KB.map(([k, l]) => `<input name="${k}" type="number" min="0" max="10000" step="0.1" placeholder="${l.slice(0, 1) === 'К' ? 'ккал' : l.slice(0, 1)}" value="${i[k] ?? ''}" aria-label="${l}">`).join('')}
  <button type="button" class="icon-btn" data-rv-rmrow aria-label="Убрать продукт">×</button></div>`;
const manualForm = items => `<form id="rv-items"><p class="small muted">Продукт, граммы и, если знаете, КБЖУ (ккал, белки, жиры, углеводы).</p>
  <div class="item-head small muted"><span>Продукт</span><span>г</span><span>ккал</span><span>Б</span><span>Ж</span><span>У</span></div>
  <div id="rv-rows">${(items.length ? items : [{}]).map(itemRow).join('')}</div>
  <button type="button" class="text-btn" data-rv-addrow>＋ Ещё продукт</button>
  <p class="draft-total" id="rv-total"></p><button class="primary full">Сохранить</button>${errorBlock}</form>`;

function draftDialog() {
  const d = rv.draft;
  show(`<h2>${d.id ? 'Изменить запись' : 'Проверьте результат'}</h2>
    ${d.approximate ? '<div class="notice">Это оценка ИИ по справочным значениям, а не точный расчёт. Исправьте продукты и граммы, если нужно.</div>' : ''}
    ${(d.questions || []).length ? `<div class="notice warn"><strong>Уточните порцию:</strong> ${d.questions.map(esc).join(' ')}<br>Поправьте граммы ниже.</div>` : ''}
    ${mealSelect(d.meal)}${d.manualTotals ? `<form id="rv-items" data-simple="1"><label>Описание<textarea name="description" maxlength="1000" required>${esc(d.description || '')}</textarea></label>
      <div class="forms">${KB.map(([k, l]) => `<label>${l}<input name="${k}" type="number" min="0" step="0.1" value="${d.manualTotals[k] ?? ''}"></label>`).join('')}</div>
      <button class="primary full">Сохранить</button>${errorBlock}</form>` : manualForm(d.items)}
    ${d.needs_clarification ? '<label class="check"><input type="checkbox" id="rv-confirm"> Я проверила граммы</label>' : ''}`);
  updateTotal();
}

function readRows() {
  return [...modal.querySelectorAll('#rv-rows .item-row')].map(r => {
    const o = { name: r.querySelector('[name=name]').value.trim() };
    for (const k of ['grams', ...KB.map(x => x[0])]) { const v = r.querySelector(`[name=${k}]`).value; o[k] = v === '' ? 0 : Number(v) }
    return o;
  }).filter(o => o.name);
}
function updateTotal() {
  const el = modal.querySelector('#rv-total'); if (!el) return;
  const items = readRows(), t = Object.fromEntries(KB.map(([k]) => [k, items.reduce((s, i) => s + (i[k] || 0), 0)]));
  el.textContent = items.length ? `Итого: ${nf(t.calories)} ккал · Б ${nf(t.protein)} · Ж ${nf(t.fat)} · У ${nf(t.carbs)}` : '';
}

async function fileToJpeg(file, max = 1600) {
  const url = URL.createObjectURL(file);
  try {
    const img = await new Promise((ok, no) => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => no(Error('Не удалось открыть изображение. Попробуйте JPEG или PNG.')); i.src = url });
    const k = Math.min(1, max / Math.max(img.width, img.height)), c = document.createElement('canvas');
    c.width = Math.round(img.width * k); c.height = Math.round(img.height * k); c.getContext('2d').drawImage(img, 0, 0, c.width, c.height);
    return c.toDataURL('image/jpeg', .85).split(',')[1];
  } finally { URL.revokeObjectURL(url) }
}

/* ---------- personal menu ---------- */
function menuDialog() {
  const m = state.menu, n = state.nutrition_targets, p = state.food_prefs || {};
  const offers = (state.offers || []).filter(o => o.kind === 'service');
  const prefs = `<details class="prefs"><summary>Мои предпочтения и аллергии</summary><form id="rv-prefs">
      <div class="forms"><label>Год рождения<input name="birth_year" type="number" min="1930" max="${new Date().getFullYear() - 14}" value="${p.birth_year || ''}"></label>
      <label>Активность<select name="activity">${[['', '—'], ['low', 'Низкая'], ['moderate', 'Средняя'], ['high', 'Высокая']].map(([v, l]) => `<option value="${v}" ${p.activity === v ? 'selected' : ''}>${l}</option>`).join('')}</select></label></div>
      <label>Люблю<input name="likes" maxlength="500" value="${esc(p.likes || '')}"></label><label>Не ем<input name="dislikes" maxlength="500" value="${esc(p.dislikes || '')}"></label>
      <label>Аллергии и непереносимость<input name="allergies" maxlength="500" value="${esc(p.allergies || '')}"></label>
      <p class="small muted">Медицинские ограничения учитываются только по назначению специалиста.</p><button class="secondary full">Сохранить</button>${errorBlock}</form></details>`;
  if (!m) {
    show(`<h2>Персональное меню</h2><img class="dialog-sticker" src="${sticker('balance')}" alt="">
      <p>Меню по принципу гарвардской тарелки: половина — овощи и фрукты, четверть — белок, четверть — цельные злаки.</p>
      ${!n ? `<div class="notice">Норму калорий и БЖУ назначает специалист — без неё меню не составляется.</div>
        ${offers.map(o => `<button class="primary full" data-buy="${o.id}">${esc(o.title)} · ${price(o)}</button>`).join('')}
        <button class="${offers.length ? 'secondary' : 'primary'} full" data-action="menu-request">Попросить тренера рассчитать норму</button>`
      : state.ai_available ? `<div class="button-pair"><button class="primary full" data-rv-gen="1">Меню на день</button><button class="secondary full" data-rv-gen="7">На неделю</button></div>
        <p class="small muted">Составит ИИ по норме специалиста и вашим предпочтениям. Блюдо можно заменить, а меню специалист может поправить.</p>`
      : '<div class="notice">Автоматическое составление меню (ИИ) пока не подключено. Меню может составить специалист — попросите тренера.</div><button class="primary full" data-action="menu-request">Попросить меню у тренера</button>'}
      ${prefs}${errorBlock}`);
    return;
  }
  const plan = m.plan, d = plan.days[Math.min(rv.menuDay, plan.days.length) - 1];
  show(`<h2>Персональное меню</h2><p class="small muted">${m.source === 'specialist' ? 'Составлено специалистом' : 'Составлено ИИ по норме специалиста'} · ${plan.days.length === 1 ? 'на день' : 'на неделю'}</p>
    ${plan.note ? `<div class="notice">${esc(plan.note)}</div>` : ''}
    ${plan.days.length > 1 ? `<div class="chip-row">${plan.days.map(x => `<button class="chip ${x.day === d.day ? 'selected' : ''}" data-rv-mday="${x.day}">День ${x.day}</button>`).join('')}</div>` : ''}
    ${d.meals.map((x, i) => `<article class="menu-card"><p class="overline muted">${MEAL[x.meal]}</p><h3>${esc(x.name)}</h3>
      <p class="small">${nf(x.calories)} ккал · Б ${nf(x.protein)} · Ж ${nf(x.fat)} · У ${nf(x.carbs)}</p>
      <details><summary>Состав и приготовление</summary><ul class="small">${x.ingredients.map(g => `<li>${esc(g.name)} — ${nf(g.grams)} г</li>`).join('')}</ul><p class="small">${esc(x.method)}</p></details>
      <div class="food-actions"><button class="text-btn" data-rv-todiary="${d.day}:${i}">В дневник</button>${state.ai_available && m.source !== 'specialist' ? `<button class="text-btn" data-rv-replace="${d.day}:${i}">Заменить блюдо</button>` : ''}</div></article>`).join('')}
    <p class="small muted">Итого за день: ${nf(d.meals.reduce((s, x) => s + x.calories, 0))} ккал${n ? ` при норме ${nf(n.calories)}` : ''}. Значения — оценка.</p>
    <details class="shopping"><summary>Список покупок</summary><ul>${plan.shopping_list.map(s => `<li><label class="check"><input type="checkbox"> ${esc(s.name)} — ${nf(s.grams)} г</label></li>`).join('')}</ul></details>
    ${state.ai_available && n ? `<div class="button-pair"><button class="secondary full" data-rv-gen="1">Новое на день</button><button class="secondary full" data-rv-gen="7">Новое на неделю</button></div>` : ''}
    ${prefs}${errorBlock}`);
}

/* ---------- steps ---------- */
activityView = function () {
  const rows = state.activity_all || [], goal = state.step_goal || 8000, today = rows.find(r => r.day === localDay())?.steps || 0;
  const span = rv.stepsView === 'day' ? 1 : rv.stepsView === 'week' ? 7 : 30;
  const series = Array.from({ length: span === 1 ? 7 : span }, (_, i) => shiftDay(localDay(), i - (span === 1 ? 6 : span - 1)))
    .map(d => ({ label: dayLabel(d), v: rows.find(r => r.day === d)?.steps ?? null }));
  const vals = series.filter(s => s.v != null).map(s => s.v), sum = vals.reduce((a, b) => a + b, 0);
  const hit = vals.filter(v => v >= goal).length, pct = Math.min(100, today / goal * 100);
  return head('Движение / активность', 'В своём ритме', 'Каждый шаг имеет значение.') + `
  <article class="card steps-card"><div class="row"><h3>Шаги сегодня</h3><button class="text-btn" data-rv-goal>Цель: ${nf(goal)}</button></div>
    <p class="nutrition-total">${nf(today)} <small>шагов</small></p><div class="meter big"><i style="width:${pct}%" class="${today >= goal ? 'done' : ''}"></i></div>
    ${today >= goal ? `<div class="cheer"><img src="${sticker('rhythm')}" alt=""><span>Цель на сегодня выполнена!</span></div>` : `<p class="small muted">До цели ${nf(goal - today)} шагов.</p>`}
    <div class="button-pair"><button class="primary full" data-rv-steps-photo>Загрузить скриншот</button><button class="secondary full" data-rv-steps-manual>Ввести вручную</button></div>
    <p class="small muted">Автоматической синхронизации с Apple Health и Health Connect в Telegram нет — Telegram не даёт к ним доступа. Скриншот из приложения здоровья распознаётся${state.ai_available ? '' : ' (когда подключат ИИ)'}, а вы подтверждаете число.</p></article>
  <div class="card"><div class="seg">${[['day', 'День'], ['week', 'Неделя'], ['month', 'Месяц']].map(([k, l]) => `<button class="${rv.stepsView === k ? 'selected' : ''}" data-rv-sview="${k}">${l}</button>`).join('')}</div>
    <div class="stat-grid"><div><b>${span === 1 ? nf(today) : nf(vals.length ? sum / vals.length : 0)}</b><span class="small muted">${span === 1 ? 'сегодня' : 'в среднем в день'}</span></div>
      <div><b>${nf(span === 1 ? today : sum)}</b><span class="small muted">${span === 1 ? 'всего за день' : `всего за ${span} дн.`}</span></div>
      <div><b>${hit}</b><span class="small muted">дней с целью</span></div></div>
    ${rvChart(series, { kind: 'bar', unit: 'шагов', goal })}</div>
  <div class="card"><h3>История</h3><div class="table-wrap"><table><thead><tr><th>Дата</th><th>Шаги</th><th>Источник</th></tr></thead><tbody>
    ${rows.slice(0, 31).map(r => `<tr><td>${dayLabel(r.day)}</td><td>${nf(r.steps)}${r.steps >= goal ? ' ✓' : ''}</td><td class="small">${r.source === 'screenshot' ? 'скриншот' : 'вручную'}</td></tr>`).join('') || '<tr><td colspan="3" class="muted">Пока пусто</td></tr>'}</tbody></table></div></div>`;
};

/* ---------- progress: charts, before/after, card ---------- */
function metricSeries(metric, since) {
  const inRange = d => d >= since;
  const byDay = new Map();
  const add = (d, v) => byDay.set(d, (byDay.get(d) || 0) + v);
  switch (metric) {
    case 'weight': case 'waist': case 'hips': case 'chest':
      return (state.measurements || []).filter(m => m[metric] != null && inRange(tsDay(m.created)))
        .map(m => ({ day: tsDay(m.created), v: m[metric] }));
    case 'steps': return (state.activity_all || []).filter(r => inRange(r.day)).map(r => ({ day: r.day, v: r.steps })).reverse();
    case 'calories': case 'protein': case 'fat': case 'carbs':
      for (const e of state.food || []) if (inRange(e.day) && e[metric] != null) add(e.day, e[metric]);
      break;
    case 'workouts':
      for (const m of state.materials || []) if (m.done_at && m.kind === 'Тренировка') { const d = tsDay(m.done_at); if (inRange(d)) add(d, 1) }
      break;
    case 'wellbeing':
      return (state.checkins_all || []).filter(c => inRange(tsDay(c.created)))
        .map(c => ({ day: tsDay(c.created), v: (c.energy + c.mood) / 2 })).reverse();
  }
  return [...byDay].sort().map(([day, v]) => ({ day, v }));
}
const METRICS = { weight: ['Вес', 'кг', 'line'], waist: ['Талия', 'см', 'line'], hips: ['Бёдра', 'см', 'line'], chest: ['Грудь', 'см', 'line'], steps: ['Шаги', 'шагов', 'bar'], calories: ['Калории', 'ккал', 'bar'],
  protein: ['Белки', 'г', 'bar'], fat: ['Жиры', 'г', 'bar'], carbs: ['Углеводы', 'г', 'bar'], workouts: ['Тренировки', 'шт.', 'bar'], wellbeing: ['Самочувствие', 'из 5', 'line'] };
const periodStart = p => p === 'all' ? '0000-00-00' : shiftDay(localDay(), -(p - 1));

function beforeAfter(since) {
  const rows = ['weight', 'waist', 'hips', 'chest'].map(k => { const s = metricSeries(k, since); return s.length > 1 ? [METRICS[k][0], s[0].v, s.at(-1).v, METRICS[k][1]] : null }).filter(Boolean);
  const steps = metricSeries('steps', since), work = metricSeries('workouts', since).reduce((a, b) => a + b.v, 0);
  if (!rows.length && !steps.length && !work) return '<p class="small muted">Добавьте замеры — здесь появится сравнение «Было / Стало».</p>';
  return `<div class="before-after">${rows.map(([l, a, b, u]) => `<div><span class="small muted">${l}</span><p><s class="muted">${String(a).replace('.', ',')}</s> → <b>${String(b).replace('.', ',')}</b> ${u}</p>
      <span class="small ${b - a <= 0 ? 'good' : ''}">${b - a > 0 ? '+' : ''}${String(Math.round((b - a) * 10) / 10).replace('.', ',')} ${u}</span></div>`).join('')}
    ${steps.length ? `<div><span class="small muted">Шаги в день</span><p><b>${nf(steps.reduce((a, b) => a + b.v, 0) / steps.length)}</b></p><span class="small muted">в среднем</span></div>` : ''}
    <div><span class="small muted">Тренировок</span><p><b>${work}</b></p><span class="small muted">выполнено</span></div></div>`;
}

const baseProgressRv = progress;
progress = function () {
  const since = periodStart(rv.period), [label, unit, kind] = METRICS[rv.metric];
  const s = metricSeries(rv.metric, since).map(p => ({ label: dayLabel(p.day), v: p.v, day: p.day }));
  const medical = rv.metric === 'wellbeing' && !state.user.consents?.medical?.granted;
  return head('Замечай свои изменения', 'Мой прогресс', 'Твоё самочувствие важнее цифр.',
    `<button class="secondary" data-action="measure">${icon('plus')}<span class="btn-label">Новый замер</span></button>`) + `
  <div class="card"><div class="chip-row">${[[7, '7 дней'], [30, '30 дней'], [90, '3 месяца'], ['all', 'Всё время']].map(([p, l]) => `<button class="chip ${rv.period === p ? 'selected' : ''}" data-rv-period="${p}">${l}</button>`).join('')}</div>
    <h3>Было / Стало</h3>${beforeAfter(since)}</div>
  <div class="card"><div class="chip-row metric-row">${Object.entries(METRICS).map(([k, [l]]) => `<button class="chip ${rv.metric === k ? 'selected' : ''}" data-rv-metric="${k}">${l}</button>`).join('')}</div>
    <div class="row"><h3>${label}</h3><button class="text-btn" data-rv-table>${rv.table ? 'Показать график' : 'Показать таблицей'}</button></div>
    ${medical ? '<p class="small muted">Опросы самочувствия — медицинские данные: нужно отдельное согласие в «Моих данных».</p>'
      : rv.table ? `<div class="table-wrap"><table><thead><tr><th>Дата</th><th>${label}, ${unit}</th></tr></thead><tbody>${[...s].reverse().map(p => `<tr><td>${p.label}</td><td>${String(Math.round(p.v * 10) / 10).replace('.', ',')}</td></tr>`).join('') || '<tr><td colspan="2" class="muted">Нет данных</td></tr>'}</tbody></table></div>`
      : rvChart(s, { kind, unit, goal: rv.metric === 'steps' ? state.step_goal : rv.metric === 'calories' ? state.nutrition_targets?.calories : null })}</div>
  <button class="primary full" data-rv-card>Карточка прогресса (PNG)</button>
  <div class="card"><h3>История замеров</h3><div class="table-wrap"><table><thead><tr><th>Дата</th><th>Вес, кг</th><th>Талия</th><th>Бёдра</th><th>Грудь</th></tr></thead><tbody>
    ${[...(state.measurements || [])].reverse().slice(0, 30).map(v => `<tr><td>${date(v.created)}</td><td>${v.weight}</td><td>${v.waist}</td><td>${v.hips ?? '—'}</td><td>${v.chest ?? '—'}</td></tr>`).join('') || '<tr><td colspan="5" class="muted">Замеров пока нет</td></tr>'}</tbody></table></div></div>`;
};

const PHRASES = ['Маленькие шаги — большие перемены', 'В своём ритме', 'Когда важны баланс и результат', 'Двигаемся шаг за шагом'];
function cardDialog() {
  show(`<h2>Карточка прогресса</h2><p class="small muted">Выберите, что показать. Карточка сохраняется на телефон — отправить её вы решаете сами.</p>
    <form id="rv-card"><label>Период<select name="period">${[[7, '7 дней'], [30, '30 дней'], [90, '3 месяца'], ['all', 'Всё время']].map(([p, l]) => `<option value="${p}" ${rv.period === p ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
      <fieldset class="checks"><legend>Данные на карточке</legend>${[['weight', 'Вес'], ['waist', 'Талия'], ['hips', 'Бёдра'], ['chest', 'Грудь'], ['steps', 'Шаги'], ['workouts', 'Тренировки']].map(([k, l]) => `<label class="check"><input type="checkbox" name="m" value="${k}" ${['steps', 'workouts'].includes(k) ? 'checked' : ''}> ${l}</label>`).join('')}</fieldset>
      <label>График<select name="chart"><option value="steps">Шаги</option><option value="weight">Вес</option><option value="workouts">Тренировки</option><option value="">Без графика</option></select></label>
      <label>Фраза<select name="phrase">${PHRASES.map(p => `<option>${p}</option>`).join('')}</select></label>
      <canvas id="rv-canvas" width="1080" height="1350" class="card-preview"></canvas>
      <div class="button-pair"><button type="button" class="primary full" data-rv-share>Поделиться</button><button type="button" class="secondary full" data-rv-save>Сохранить PNG</button></div>
      <p class="small muted">Вес и объёмы по умолчанию не включены — это личные данные.</p></form>`);
  drawCard();
}
const loadImg = src => new Promise(ok => { const i = new Image(); i.onload = () => ok(i); i.onerror = () => ok(null); i.src = src });
async function drawCard() {
  const f = modal.querySelector('#rv-card'), c = modal.querySelector('#rv-canvas'); if (!f || !c) return;
  const period = f.period.value === 'all' ? 'all' : Number(f.period.value), since = periodStart(period), g = c.getContext('2d');
  await document.fonts.load('500 40px "Inter Tight"'); await document.fonts.load('300 30px "Inter Tight"');
  g.fillStyle = '#F8EFE6'; g.fillRect(0, 0, 1080, 1350);
  const [logo, st, sil] = await Promise.all([loadImg(brand + '5af97.svg'), loadImg(sticker('smallsteps')), loadImg(brand + 'silhouette-blue-yoga.jpg')]);
  if (sil) { g.globalAlpha = .18; g.drawImage(sil, 560, 90, 480, 480 * sil.height / sil.width); g.globalAlpha = 1 }
  if (logo) g.drawImage(logo, 80, 80, 300, 300 * logo.height / logo.width);
  g.fillStyle = '#3F0E13'; g.font = '300 32px "Inter Tight"';
  g.fillText(period === 'all' ? 'За всё время' : `За ${period === 90 ? '3 месяца' : period + ' дней'}`, 80, 250);
  g.font = '500 64px "Inter Tight"'; g.fillText('Мой прогресс', 80, 330);
  const picked = [...f.querySelectorAll('[name=m]:checked')].map(x => x.value); let y = 430;
  for (const k of picked) {
    const s = metricSeries(k, since); let line = '';
    if (k === 'workouts') { const n = s.reduce((a, b) => a + b.v, 0); line = `${n} ${plural(n, 'тренировка', 'тренировки', 'тренировок')}` }
    else if (k === 'steps') line = s.length ? `${nf(s.reduce((a, b) => a + b.v, 0) / s.length)} шагов в день` : '';
    else if (s.length > 1) line = `${METRICS[k][0]}: ${String(s[0].v).replace('.', ',')} → ${String(s.at(-1).v).replace('.', ',')} ${METRICS[k][1]}`;
    if (!line) continue;
    g.fillStyle = '#FFFFFF'; g.beginPath(); g.roundRect(80, y - 58, 920, 88, 24); g.fill();
    g.fillStyle = '#3F0E13'; g.font = '500 40px "Inter Tight"'; g.fillText(line, 112, y); y += 112;
  }
  const ck = f.chart.value;
  if (ck) {
    const s = metricSeries(ck, since).slice(-30); const top = Math.max(y, 700), h = 300;
    g.fillStyle = '#B6D0E8'; g.beginPath(); g.roundRect(80, top, 920, h + 60, 28); g.fill();
    if (s.length) {
      const mx = Math.max(...s.map(p => p.v)), mn = ck === 'weight' ? Math.min(...s.map(p => p.v)) : 0, bw = 840 / s.length;
      g.fillStyle = '#3F0E13'; g.strokeStyle = '#3F0E13'; g.lineWidth = 6;
      if (ck === 'weight') { g.beginPath(); s.forEach((p, i) => { const px = 110 + i * bw + bw / 2, py = top + 30 + h - (p.v - mn) / ((mx - mn) || 1) * (h - 20); i ? g.lineTo(px, py) : g.moveTo(px, py) }); g.stroke() }
      else s.forEach((p, i) => { const bh = p.v / (mx || 1) * (h - 20); g.beginPath(); g.roundRect(110 + i * bw + bw * .15, top + 30 + h - bh, bw * .7, bh, 6); g.fill() });
    }
    g.fillStyle = '#3F0E13'; g.font = '300 28px "Inter Tight"'; g.fillText(METRICS[ck][0], 112, top + 44);
  }
  if (st) g.drawImage(st, 700, 1110, 300, 300 * st.height / st.width);
  g.fillStyle = '#3F0E13'; g.font = '500 40px "Inter Tight"'; wrapText(g, f.phrase.value, 80, 1190, 580, 50);
  g.font = '300 26px "Inter Tight"'; g.fillText('your way · в своём ритме', 80, 1290);
}
function wrapText(g, t, x, y, w, lh) { let line = ''; for (const word of t.split(' ')) { if (g.measureText(line + word).width > w && line) { g.fillText(line, x, y); y += lh; line = '' } line += word + ' ' } g.fillText(line, x, y) }
const cardBlob = () => new Promise(ok => modal.querySelector('#rv-canvas').toBlob(ok, 'image/png'));
function saveBlob(blob) { const a = document.createElement('a'); a.href = URL.createObjectURL(blob); a.download = 'your-way-progress.png'; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 4000) }

/* ---------- live events ---------- */
const LIVE_STATE = { scheduled: ['Запланирован', ''], soon: ['Скоро начнётся', 'blue'], live: ['Идёт сейчас', 'live'], ended: ['Завершён', ''], recording: ['Запись доступна', 'blue'], cancelled: ['Отменён', 'muted'] };
function countdown(ts) {
  const s = Math.max(0, ts - Date.now() / 1000), d = Math.floor(s / 86400), h = Math.floor(s % 86400 / 3600), m = Math.floor(s % 3600 / 60);
  return d ? `через ${d} дн. ${h} ч` : h ? `через ${h} ч ${m} мин` : `через ${m} мин`;
}
function liveBlock() {
  const list = state.live || []; if (!list.length) return '';
  return `<div class="section-head"><h2>Эфиры</h2><span class="small muted">Напомним в Telegram за сутки и за час</span></div><div class="stack">${list.map(e => {
    const [lbl, cls] = LIVE_STATE[e.state] || ['', ''];
    return `<article class="card live-card ${e.state}"><div class="row"><span class="tag ${cls}">${lbl}</span><span class="small muted">${new Date(e.starts * 1000).toLocaleString('ru-RU', { day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' })}</span></div>
      <h3>${esc(e.title)}</h3>${e.description ? `<p class="small">${esc(e.description)}</p>` : ''}
      ${['scheduled', 'soon'].includes(e.state) ? `<p class="small" data-countdown="${e.starts}">${countdown(e.starts)}</p>` : ''}
      ${e.url && ['soon', 'live'].includes(e.state) ? `<button class="primary full" data-rv-join="${esc(e.url)}">Подключиться</button>` : ''}
      ${e.url && e.state === 'scheduled' ? `<p class="small muted">Кнопка подключения появится за час до начала.</p>` : ''}
      ${e.recording_url ? `<button class="secondary full" data-rv-join="${esc(e.recording_url)}">Смотреть запись</button>` : ''}
      ${!state.user.active && e.state !== 'cancelled' ? '<p class="small muted">Ссылки доступны с активной подпиской.</p>' : ''}</article>` }).join('')}</div>`;
}
// The live block replaces the older events list on the plan (same events, now with states, description and recordings).
program = function () { return streamCard() + baseProgramS() + liveBlock() };

/* Health: booking, conclusions and surveys need the medical consent — ask for it right here instead of failing. */
const baseHealthRv = healthView;
healthView = function () {
  const m = state.user.consents?.medical;
  if (state.user.account?.consent && !(m?.granted && !m?.revoked)) {
    return head('Здоровье', 'Консультации и заключения', 'Запись к врачу и документы.') + `<article class="card"><h3>Нужно согласие на медицинские данные</h3>
      <p class="small">Запись к врачу, заключения и опросы самочувствия — медицинские данные. Мы обрабатываем их только с вашего отдельного согласия; отозвать его можно в «Моих данных».</p>
      <details><summary class="small">Текст согласия</summary><p class="small muted">${esc(boot.medical_consent_text || 'Текст согласия на обработку медицинских данных ещё не согласован организатором.')}</p></details>
      <button class="primary full" data-rv-grant="medical" data-rv-stay="1">Даю согласие</button></article>`;
  }
  return baseHealthRv();
};
setInterval(() => document.querySelectorAll('[data-countdown]').forEach(el => { el.textContent = countdown(+el.dataset.countdown) }), 30000);

function liveAdminBlock() {
  const list = rv.liveAdmin;
  if (!list) { api('live').then(r => { rv.liveAdmin = r.events; render() }).catch(() => {}); return '<p class="empty small">Загрузка эфиров…</p>' }
  return `<div class="section-head"><h2>Эфиры</h2><button class="secondary" data-rv-live-new>＋ Эфир</button></div><div class="stack">${list.map(e =>
    `<article class="card"><div class="row"><strong>${esc(e.title)}</strong><span class="tag">${LIVE_STATE[e.state]?.[0] || ''}</span></div>
      <p class="small muted">${new Date(e.starts * 1000).toLocaleString('ru-RU')} · ${e.minutes} мин${e.stream_id ? ' · поток' : ''}${e.offer_id ? ' · по тарифу' : ''}</p>
      <div class="food-actions"><button class="text-btn" data-rv-live-edit="${e.id}">Изменить${e.state === 'ended' ? ' / добавить запись' : ''}</button>${e.state !== 'cancelled' && e.state !== 'ended' && e.state !== 'recording' ? `<button class="text-btn danger" data-rv-live-cancel="${e.id}">Отменить</button>` : ''}</div></article>`).join('') || '<p class="empty small">Эфиров пока нет.</p>'}</div>`;
}
function liveForm(e = {}) {
  const dt = e.starts ? new Date(e.starts * 1000 - new Date().getTimezoneOffset() * 60000).toISOString().slice(0, 16) : '';
  const streams = staff?.streams || [], offers = state.offers || [];
  show(`<h2>${e.id ? 'Эфир' : 'Новый эфир'}</h2><form id="rv-live"><input type="hidden" name="id" value="${e.id || ''}">
    <label>Название<input name="title" maxlength="150" required value="${esc(e.title || '')}"></label>
    <label>Описание<textarea name="description" maxlength="2000">${esc(e.description || '')}</textarea></label>
    <div class="forms"><label>Дата и время (ваше устройство)<input name="starts" type="datetime-local" required value="${dt}"></label><label>Длительность, мин<input name="minutes" type="number" min="10" max="480" value="${e.minutes || 60}"></label></div>
    <label>Ссылка на трансляцию (https)<input name="url" type="url" placeholder="https://" value="${esc(e.url || '')}"></label>
    <label>Кому показывать<select name="audience"><option value="">Всем с активной подпиской</option>${streams.map(s => `<option value="s${s.id}" ${e.stream_id === s.id ? 'selected' : ''}>Поток «${esc(s.title)}»</option>`).join('')}${offers.map(o => `<option value="o${o.id}" ${e.offer_id === o.id ? 'selected' : ''}>Купившим «${esc(o.title)}»</option>`).join('')}</select></label>
    <label>Запись после эфира (https)<input name="recording_url" type="url" placeholder="https://" value="${esc(e.recording_url || '')}"></label>
    <p class="small muted">Видеосвязь не встроена в приложение: укажите ссылку на согласованную площадку. Участницы увидят адрес сайта перед переходом.</p>
    <button class="primary full">Сохранить</button>${errorBlock}</form>`);
}

/* ---------- consents, my data, account deletion ---------- */
function consentsDialog() {
  const c = state.user.consents || {}, p = c.personal, m = c.medical;
  const line = (x, granted) => granted ? `дано ${date(x.granted)}${x.version ? ` · версия текста ${esc(x.version)}` : ''}` : x?.revoked ? `отозвано ${date(x.revoked)}` : 'не дано';
  show(`<h2>Мои данные и согласия</h2>
    <article class="card"><h3>Обработка персональных данных</h3><p class="small">${line(p, p?.granted && !p?.revoked)}</p>
      <details><summary class="small">Текст согласия</summary><p class="small muted">${esc(boot.privacy || 'Текст политики ещё не согласован организатором.')}</p></details>
      ${p?.granted && !p?.revoked ? '<button class="text-btn danger" data-rv-revoke="personal">Отозвать согласие</button><p class="small muted">После отзыва приложение перестанет обрабатывать ваши данные. Данные можно удалить ниже.</p>' : '<button class="secondary full" data-action="edit">Заполнить анкету и дать согласие</button>'}</article>
    <article class="card"><h3>Обработка медицинских данных</h3><p class="small">${line(m, m?.granted && !m?.revoked)}</p>
      <p class="small muted">Нужно для записи к врачу, заключений и опросов самочувствия. Без него остальное приложение работает.</p>
      <details><summary class="small">Текст согласия</summary><p class="small muted">${esc(boot.medical_consent_text || 'Текст согласия на обработку медицинских данных ещё не согласован организатором.')}</p></details>
      ${m?.granted && !m?.revoked ? '<button class="text-btn danger" data-rv-revoke="medical">Отозвать</button>' : '<button class="secondary full" data-rv-grant="medical">Дать согласие</button>'}</article>
    <article class="card danger-zone"><h3>Удалить аккаунт</h3><p class="small">Удалятся анкета, замеры, дневник, шаги, отметки, видео, заключения и согласия. Записи об оплатах остаются для бухгалтерии без имени. В резервных копиях данные исчезнут после их ротации. Отменить нельзя.</p>
      <form id="rv-delete"><label>Введите слово УДАЛИТЬ<input name="confirm" autocomplete="off" required></label><button class="secondary full danger">Удалить аккаунт</button>${errorBlock}</form></article>`);
}
const baseProfileRv = profile;
profile = function () {
  return baseProfileRv().replace('<div class="quick-links">', `<div class="quick-links"><button data-rv-consents>${icon('user')}<span>Мои данные и согласия</span>${icon('arrow')}</button>`);
};
const baseProfileFormRv = profileForm;
profileForm = function () {
  baseProfileFormRv();
  const consent = modal.querySelector('[name=consent]')?.closest('label'); if (!consent || modal.querySelector('[name=medical]')) return;
  const m = state.user.consents?.medical;
  consent.insertAdjacentHTML('afterend', `<label class="check"><input name="medical" type="checkbox" ${m?.granted && !m?.revoked ? 'checked' : ''}>Согласна на обработку медицинских данных (запись к врачу, заключения, опросы самочувствия). Можно дать позже.</label>`);
};

/* ---------- specialist: norm and menu of a member ---------- */
const baseMemberDialogRv = memberDialog;
memberDialog = function (uid) {
  baseMemberDialogRv(uid);
  if (!['admin', 'trainer', 'doctor'].includes(state.user.role)) return;
  modal.querySelector('h2')?.insertAdjacentHTML('afterend', `<button class="secondary full" style="margin:8px 0" data-rv-nutri="${uid}">Питание: норма и меню</button>`);
};
async function nutritionEditor(uid) {
  const d = await api(`staff/nutrition/${uid}`), t = d.targets || {}, m = d.menu;
  const rows = m ? m.plan.days.flatMap(x => x.meals.map(y => ({ day: x.day, ...y }))) : [];
  const line = (r = {}) => `<div class="menu-row"><select name="day" aria-label="День">${[1, 2, 3, 4, 5, 6, 7].map(n => `<option ${r.day === n ? 'selected' : ''}>${n}</option>`).join('')}</select>
    <select name="meal" aria-label="Приём">${MEAL_ORDER.map(k => `<option value="${k}" ${r.meal === k ? 'selected' : ''}>${MEAL[k]}</option>`).join('')}</select>
    <input name="name" placeholder="Блюдо" value="${esc(r.name || '')}" aria-label="Блюдо"><input name="ingredients" placeholder="Продукт 100; Продукт 50" value="${esc((r.ingredients || []).map(i => `${i.name} ${i.grams}`).join('; '))}" aria-label="Состав, граммы">
    <input name="kbju" placeholder="ккал/Б/Ж/У: 420/30/12/40" value="${r.calories != null ? [r.calories, r.protein, r.fat, r.carbs].join('/') : ''}" aria-label="КБЖУ"><input name="method" placeholder="Приготовление" value="${esc(r.method || '')}" aria-label="Приготовление">
    <button type="button" class="icon-btn" data-rv-rmrow aria-label="Убрать">×</button></div>`;
  rv.menuLine = line;
  show(`<h2>Питание участницы</h2><form id="rv-targets"><input type="hidden" name="uid" value="${uid}"><h3>Норма на день</h3>
      <div class="forms">${KB.map(([k, l, u]) => `<label>${l}, ${u}<input name="${k}" type="number" required value="${t[k] ?? ''}"></label>`).join('')}</div>
      <label>Ограничения и противопоказания (по назначению специалиста)<textarea name="restrictions" maxlength="1000">${esc(t.restrictions || '')}</textarea></label>
      <button class="primary full">Сохранить норму</button>${errorBlock}</form>
    <p class="small muted">Предпочтения участницы: ${esc([d.prefs.likes && 'любит ' + d.prefs.likes, d.prefs.dislikes && 'не ест ' + d.prefs.dislikes, d.prefs.allergies && 'аллергии: ' + d.prefs.allergies].filter(Boolean).join('; ') || 'не указаны')}</p>
    <form id="rv-menu-edit"><input type="hidden" name="uid" value="${uid}"><input type="hidden" name="id" value="${m?.id || ''}"><h3>Меню ${m ? `(${m.source === 'ai' ? 'составлено ИИ, можно поправить' : 'ваше'})` : ''}</h3>
      <div id="rv-menu-rows">${(rows.length ? rows : [{ day: 1, meal: 'breakfast' }]).map(line).join('')}</div>
      <button type="button" class="text-btn" data-rv-menurow>＋ Блюдо</button><button class="secondary full">Сохранить меню</button>${errorBlock}</form>`);
}

/* ---------- events ---------- */
async function refreshKeep(fn) { await refresh(); if (fn) fn() }
document.addEventListener('change', async e => {
  if (e.target.id === 'rv-food-day') { foodDay = e.target.value || localDay(); render() }
  if (e.target.closest('#rv-card')) drawCard();
  if (e.target.id === 'rv-meal' && rv.draft) rv.draft.meal = e.target.value;
  if (e.target.id === 'rv-meal' && !rv.draft) rv.addMeal = e.target.value;
});
document.addEventListener('input', e => { if (e.target.closest('#rv-rows')) updateTotal() });

document.addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b) return;
  const ds = b.dataset; let handled = true;
  try {
    if (ds.rvDay) { foodDay = shiftDay(foodDay, +ds.rvDay); if (foodDay > localDay()) foodDay = localDay(); render() }
    else if (ds.rvGoto) { foodDay = ds.rvGoto; render(); scrollTo(0, 0) }
    else if ('rvAdd' in ds) addDialog(ds.rvAdd || '', null, true)
    else if (ds.rvTab) { rv.addTab = ds.rvTab; addDialog(rv.addMeal) }
    else if (ds.rvEdit) addDialog('', state.food.find(x => x.id === +ds.rvEdit))
    else if (ds.rvRepeat) { await api('food/entry', { action: 'repeat', id: +ds.rvRepeat, day: localDay() }); foodDay = localDay(); await refresh(); toast('Блюдо добавлено на сегодня') }
    else if (ds.rvDel) { if (!confirm('Удалить запись из дневника?')) return; await api('food/entry', { action: 'delete', id: +ds.rvDel }); await refresh(); toast('Запись удалена') }
    else if ('rvAddrow' in ds) { modal.querySelector('#rv-rows').insertAdjacentHTML('beforeend', itemRow()); }
    else if ('rvRmrow' in ds) { const row = b.closest('.item-row,.menu-row'); if (row.parentElement.children.length > 1) row.remove(); updateTotal() }
    else if ('rvMenu' in ds) { rv.menuDay = 1; menuDialog() }
    else if (ds.rvMday) { rv.menuDay = +ds.rvMday; menuDialog() }
    else if (ds.rvGen) { b.disabled = true; b.textContent = 'Составляем меню…'; await api('menu', { action: 'generate', days: +ds.rvGen }); await refresh(); rv.menuDay = 1; menuDialog() }
    else if (ds.rvReplace) { const [d, i] = ds.rvReplace.split(':').map(Number); b.textContent = 'Подбираем…'; await api('menu', { action: 'replace', id: state.menu.id, menu_day: d, index: i }); await refresh(); menuDialog() }
    else if (ds.rvTodiary) { const [d, i] = ds.rvTodiary.split(':').map(Number); await api('menu', { action: 'to_diary', id: state.menu.id, menu_day: d, index: i, day: localDay() }); foodDay = localDay(); await refresh(); toast('Добавлено в дневник') }
    else if ('rvGoal' in ds) show(`<h2>Цель по шагам</h2><form id="rv-goal"><label>Шагов в день<input name="steps" type="number" min="1000" max="50000" step="500" value="${state.step_goal || 8000}" required></label><button class="primary full">Сохранить</button>${errorBlock}</form>`)
    else if ('rvStepsManual' in ds) show(`<h2>Шаги</h2><form id="rv-steps"><div class="forms"><label>Дата<input name="day" type="date" max="${localDay()}" value="${localDay()}" required></label><label>Шагов за день<input name="steps" type="number" min="0" max="200000" required></label></div><p class="small muted">Число заменит записанное за этот день — шаги не суммируются дважды.</p><button class="primary full">Сохранить</button>${errorBlock}</form>`)
    else if ('rvStepsPhoto' in ds) {
      if (!state.ai_available) return show('<h2>Скриншот шагов</h2><div class="notice">Распознавание скриншотов (ИИ) пока не подключено. Введите шаги вручную.</div><button class="primary full" data-rv-steps-manual>Ввести вручную</button>');
      show(`<h2>Скриншот шагов</h2><form id="rv-steps-photo"><label class="upload">${icon('plus')}<span>Скриншот за один день из Apple Health, Google Fit, Samsung Health и т. п.</span><input type="file" name="file" accept="image/*" required></label><button class="primary full">Распознать</button>${errorBlock}</form>`)
    }
    else if (ds.rvSview) { rv.stepsView = ds.rvSview; render() }
    else if (ds.rvPeriod) { rv.period = ds.rvPeriod === 'all' ? 'all' : +ds.rvPeriod; render() }
    else if (ds.rvMetric) { rv.metric = ds.rvMetric; render() }
    else if ('rvTable' in ds) { rv.table = !rv.table; render() }
    else if ('rvCard' in ds) cardDialog()
    else if ('rvSave' in ds) saveBlob(await cardBlob())
    else if ('rvShare' in ds) {
      const blob = await cardBlob(), file = new File([blob], 'your-way-progress.png', { type: 'image/png' });
      if (navigator.canShare?.({ files: [file] })) await navigator.share({ files: [file], title: 'Мой прогресс · Your Way' }).catch(() => {});
      else { saveBlob(blob); toast('Карточка сохранена — отправьте её из галереи в Telegram') }
    }
    else if (ds.rvJoin) {
      const url = ds.rvJoin, host = (() => { try { return new URL(url).host } catch { return '' } })();
      if (!url.startsWith('https://') || !host) return toast('Ссылка недоступна');
      show(`<h2>Переход на внешний сайт</h2><p>Откроется <b>${esc(host)}</b> — площадка эфира, указанная организатором.</p><button class="primary full" data-rv-go="${esc(url)}">Открыть</button>`);
    }
    else if (ds.rvGo) { modal.close(); openExternal(ds.rvGo) }
    else if ('rvLiveNew' in ds) liveForm()
    else if (ds.rvLiveEdit) liveForm(rv.liveAdmin.find(x => x.id === +ds.rvLiveEdit))
    else if (ds.rvLiveCancel) { if (!confirm('Отменить эфир? Участницы получат уведомление.')) return; await api('live', { action: 'cancel', id: +ds.rvLiveCancel }); rv.liveAdmin = null; render(); toast('Эфир отменён') }
    else if ('rvConsents' in ds) consentsDialog()
    else if (ds.rvRevoke) { if (!confirm(ds.rvRevoke === 'personal' ? 'Отозвать согласие на обработку данных? Приложение перестанет работать до нового согласия.' : 'Отозвать согласие на обработку медицинских данных?')) return; await api('consent', { kind: ds.rvRevoke, granted: false }); await refreshKeep(consentsDialog); toast('Согласие отозвано') }
    else if (ds.rvGrant) { await api('consent', { kind: ds.rvGrant, granted: true }); await refreshKeep(ds.rvStay ? null : consentsDialog); toast('Согласие сохранено') }
    else if (ds.rvNutri) await nutritionEditor(+ds.rvNutri)
    else if ('rvMenurow' in ds) modal.querySelector('#rv-menu-rows').insertAdjacentHTML('beforeend', rv.menuLine({ day: 1, meal: 'lunch' }))
    else handled = false;
  } catch (err) {
    const box = modal.open && modal.querySelector('.form-error'); if (box) { box.textContent = err.message; box.hidden = false } else toast(err.message);
    if (b.isConnected) b.disabled = false;
  }
  if (handled) e.stopImmediatePropagation();
}, true);

document.addEventListener('submit', async e => {
  // getAttribute: a field named «id» inside a form shadows form.id
  const f = e.target, fid = f.getAttribute('id') || ''; if (!fid.startsWith('rv-')) return;
  e.preventDefault(); e.stopImmediatePropagation();
  const btn = f.querySelector('button.primary,button:not([type=button])'), out = f.querySelector('.form-error'), label = btn?.textContent;
  const busy = t => { if (btn) { btn.disabled = true; btn.textContent = t } };
  try {
    switch (fid) {
      case 'rv-photo': case 'rv-text': {
        busy('Распознаём…');
        const data = fid === 'rv-photo' ? { image: await fileToJpeg(f.file.files[0]) } : { text: f.text.value };
        const r = await api('food/analyze', data);
        rv.draft = { meal: modal.querySelector('#rv-meal').value, items: r.items, questions: r.questions, needs_clarification: r.needs_clarification, approximate: true, source: r.source };
        draftDialog(); return;
      }
      case 'rv-items': {
        if (rv.draft?.needs_clarification && !modal.querySelector('#rv-confirm')?.checked) throw Error('Проверьте граммы и отметьте «Я проверила граммы»');
        const meal = modal.querySelector('#rv-meal').value, base = { meal, day: foodDay, source: rv.draft?.source || 'manual' };
        const payload = f.dataset.simple ? { ...base, description: f.description.value, ...Object.fromEntries(KB.map(([k]) => [k, f[k].value])) } : { ...base, items: readRows() };
        if (!f.dataset.simple && !payload.items.length) throw Error('Добавьте хотя бы один продукт');
        if (rv.draft?.id) Object.assign(payload, { action: 'update', id: rv.draft.id });
        busy('Сохраняем…'); await api('food/entry', payload); rv.draft = null; modal.close(); await refresh(); toast('Сохранено в дневник'); return;
      }
      case 'rv-prefs': busy('Сохраняем…'); await api('food/prefs', Object.fromEntries(new FormData(f))); await refreshKeep(menuDialog); toast('Предпочтения сохранены'); return;
      case 'rv-goal': busy('Сохраняем…'); await api('step-goal', { steps: +f.steps.value }); modal.close(); await refresh(); toast('Цель сохранена'); return;
      case 'rv-steps': {
        busy('Сохраняем…'); const r = await api('steps', { day: f.day.value, steps: +f.steps.value, proof: f.proof?.value || undefined });
        modal.close(); await refresh();
        if (r.goal_reached) show(`<div class="video-sent"><img src="${sticker('rhythm')}" alt=""><h2>Цель по шагам выполнена!</h2><p class="muted">В своём ритме — так держать.</p><button class="primary full" data-action="close">Отлично</button></div>`);
        else toast('Шаги сохранены'); return;
      }
      case 'rv-steps-photo': {
        busy('Распознаём…'); const r = await api('steps/analyze', { image: await fileToJpeg(f.file.files[0], 1800) });
        show(`<h2>Проверьте</h2><div class="notice">${esc(r.note)}</div>${r.source_app ? `<p class="small muted">Источник: ${esc(r.source_app)}</p>` : ''}
          <form id="rv-steps"><input type="hidden" name="proof" value="${r.proof}"><div class="forms"><label>Дата${r.day ? '' : ' (не видна на скриншоте — укажите)'}<input name="day" type="date" max="${localDay()}" value="${r.day || ''}" required></label>
          <label>Шагов<input name="steps" type="number" min="0" max="200000" value="${r.steps}" required></label></div><button class="primary full">Сохранить</button>${errorBlock}</form>`); return;
      }
      case 'rv-live': {
        const v = Object.fromEntries(new FormData(f)), aud = v.audience || '';
        const data = { action: v.id ? 'update' : 'create', id: v.id ? +v.id : undefined, title: v.title, description: v.description, starts: new Date(v.starts).getTime() / 1000,
          minutes: +v.minutes, url: v.url, recording_url: v.recording_url, stream_id: aud.startsWith('s') ? +aud.slice(1) : null, offer_id: aud.startsWith('o') ? +aud.slice(1) : null };
        busy('Сохраняем…'); await api('live', data); rv.liveAdmin = null; modal.close(); render(); toast('Эфир сохранён'); return;
      }
      case 'rv-delete': {
        if (!confirm('Удалить аккаунт и все данные? Это нельзя отменить.')) return;
        busy('Удаляем…'); await api('account-delete', { confirm: f.confirm.value.trim() }); modal.close();
        token = ''; sessionStorage.removeItem('fitness-session'); state = null; loginView(); toast('Аккаунт удалён'); return;
      }
      case 'rv-targets': busy('Сохраняем…'); await api('nutrition-targets', { uid: +f.uid.value, ...Object.fromEntries(KB.map(([k]) => [k, +f[k].value])), restrictions: f.restrictions.value }); toast('Норма сохранена'); btn.disabled = false; btn.textContent = label; return;
      case 'rv-menu-edit': {
        const byDay = {};
        for (const r of f.querySelectorAll('.menu-row')) {
          const name = r.querySelector('[name=name]').value.trim(); if (!name) continue;
          const [calories, protein, fat, carbs] = (r.querySelector('[name=kbju]').value.split('/').map(Number).concat([0, 0, 0, 0])).slice(0, 4).map(x => x || 0);
          const ingredients = r.querySelector('[name=ingredients]').value.split(';').map(s => s.trim()).filter(Boolean).map(s => { const m = s.match(/^(.*?)\s+(\d+(?:[.,]\d+)?)\s*г?$/); return m ? { name: m[1], grams: +m[2].replace(',', '.') } : { name: s, grams: 0 } });
          (byDay[r.querySelector('[name=day]').value] ||= []).push({ meal: r.querySelector('[name=meal]').value, name, ingredients, method: r.querySelector('[name=method]').value, calories, protein, fat, carbs });
        }
        const days = Math.max(1, ...Object.keys(byDay).map(Number));
        const plan = { days: Array.from({ length: days }, (_, i) => ({ day: i + 1, meals: byDay[i + 1] || [] })) };
        busy('Сохраняем…'); await api('menu', { action: 'save', uid: +f.uid.value, id: f.elements.namedItem('id').value ? +f.elements.namedItem('id').value : undefined, days, plan }); toast('Меню сохранено, участница получит уведомление');
        btn.disabled = false; btn.textContent = label; return;
      }
    }
  } catch (err) {
    if (out) { out.textContent = err.message; out.hidden = false } else toast(err.message);
    if (btn) { btn.disabled = false; btn.textContent = label }
  }
}, true);

/* admin content tab gets the live events editor */
const baseTabContentRv = tabContent;
tabContent = function (tab) { const html = baseTabContentRv(tab); return tab === 'content' && state.user.role === 'admin' ? html + liveAdminBlock() : html };
