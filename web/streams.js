'use strict';
/* Streams (cohorts with a common start), shared events and the grace period. */
const dayMonth = t => new Date(t * 1000).toLocaleDateString('ru-RU', { day: 'numeric', month: 'long' });
const toLocalInput = t => { const d = new Date(t * 1000); d.setMinutes(d.getMinutes() - d.getTimezoneOffset()); return d.toISOString().slice(0, 16) };

/* ---------- Member ---------- */
function graceCard() {
  const u = state.user; if (!u.in_grace) return '';
  return `<article class="card grace-card"><p class="overline">Льготный период</p><h3>Подписка закончилась ${dayMonth(u.until)}</h3>
    <p>Доступ сохранён до ${dayMonth(u.grace_until)}. Продлите подписку — новый срок продолжится с даты окончания, без перерыва в программе.</p>
    <button class="primary full" data-page="subscription">Продлить подписку</button></article>`;
}
function streamCard() {
  const u = state.user; if (!u.stream || u.day !== 0) return '';
  const days = Math.max(1, Math.ceil((u.stream.starts - Date.now() / 1000) / 86400));
  return `<article class="card stream-card"><img src="${sticker('smallsteps')}" alt="Маленькие шаги — большие перемены"><p class="overline">Ваш поток</p>
    <h3>«${esc(u.stream.title)}» стартует ${dayMonth(u.stream.starts)}</h3><p>${days === 1 ? 'Завтра' : 'Через ' + days + ' дн.'} откроется первый день программы — вместе со всем потоком. Пока можно заполнить анкету и посмотреть план.</p></article>`;
}
function eventsBlock() {
  const ev = state.events || []; if (!ev.length) return '';
  return `<div class="section-head"><h2>События</h2></div><div class="card">${ev.map(e => `<div class="list-item"><div class="grow"><strong>${esc(e.title)}</strong>
    <p class="small muted">${when(e.starts)} · ${e.stream_id ? 'ваш поток' : 'для всех'}</p></div>${e.url ? `<a class="secondary" href="${esc(e.url)}" target="_blank" rel="noopener noreferrer">Подключиться</a>` : state.user.active ? '<span class="tag">Ссылка позже</span>' : '<span class="tag">Нужна подписка</span>'}</div>`).join('')}
    <p class="small muted">Напоминание приходит в Telegram за час до начала.</p></div>`;
}

/* ---------- Admin ---------- */
function streamsAdminBlock() {
  if (state.user.role !== 'admin' || !staff) return '';
  const st = staff.streams || [], ev = staff.events || [];
  return `<div class="section-head"><h2>Потоки</h2><button class="secondary" data-stream-new="1">＋ Поток</button></div>
    <div class="card">${st.map(s => `<div class="list-item"><div class="grow"><strong>${esc(s.title)}</strong>
      <p class="small muted">${esc(s.program)} · старт ${dayMonth(s.starts)} · участниц ${s.members}${s.capacity ? ' из ' + s.capacity : ''}${s.auto_join ? ' · новые оплатившие попадают сюда автоматически' : ''}</p></div>
      <span class="tag ${s.status === 'open' ? 'blue' : ''}">${s.status === 'open' ? 'Набор открыт' : 'Закрыт'}</span>
      <button class="text-btn" data-stream-edit="${s.id}">Изменить</button><button class="text-btn" data-stream-toggle="${s.id}:${s.status === 'open' ? 'close' : 'open'}">${s.status === 'open' ? 'Закрыть набор' : 'Открыть набор'}</button></div>`).join('')
      || '<p class="muted">Потоков пока нет. Участницы без потока начинают программу со дня оплаты.</p>'}
      <p class="small muted">Перевести участницу в поток — в её карточке («Открыть →» → «Перевести в поток»). Перенос даты старта сдвигает первый день для всего потока.</p></div>
    <div class="section-head"><h2>События и эфиры</h2><button class="secondary" data-event-new="1">＋ Событие</button></div>
    <div class="card">${ev.map(e => `<div class="list-item"><div class="grow"><strong>${esc(e.title)}</strong><p class="small muted">${when(e.starts)} · ${e.stream ? 'поток «' + esc(e.stream) + '»' : 'для всех'}${e.url ? '' : ' · без ссылки'}</p></div>
      <button class="text-btn danger" data-event-delete="${e.id}">Удалить</button></div>`).join('') || '<p class="muted">Ближайших событий нет.</p>'}</div>
    <div class="section-head"><h2>Льготный период</h2></div>
    <form class="card" id="grace-form"><p class="small muted">Сколько дней после окончания подписки участница сохраняет доступ. Продление в эти дни продолжается с даты окончания (льготные дни не бесплатные). 0 — без льготного периода. Значение нужно согласовать с владельцем.</p>
      <label>Дней<input name="grace_days" type="number" min="0" max="30" value="${staff.grace_days}" required></label><button class="secondary full">Сохранить</button>${errorBlock}</form>`;
}
function streamForm(s = {}) {
  const d = s.starts ? new Date(s.starts * 1000) : new Date(Date.now() + 7 * 86400000);
  const iso = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
  show(`<h2>${s.id ? 'Изменить поток' : 'Новый поток'}</h2><form id="stream-form"><input type="hidden" name="id" value="${s.id || ''}">
    <label>Название<input name="title" maxlength="80" value="${esc(s.title || '')}" placeholder="Например: Декабрь" required></label>
    <div class="forms"><label>Код программы<input name="program" maxlength="40" value="${esc(s.program || 'basic')}" required></label><label>Дата старта<input name="starts" type="date" value="${iso}" required></label></div>
    <label>Мест (пусто — без ограничения)<input name="capacity" type="number" min="1" max="10000" value="${s.capacity || ''}"></label>
    <label class="check"><input name="auto_join" type="checkbox" ${s.auto_join ? 'checked' : ''}>Новые участницы после первой оплаты попадают сюда автоматически</label>
    ${s.id && s.members ? `<p class="small muted">В потоке ${s.members} участниц: новая дата старта изменит их первый день.</p>` : ''}
    <button class="primary full">Сохранить поток</button>${errorBlock}</form>`);
}

/* ---------- Wiring ---------- */
const baseHomeS = home, baseProgramS = program, baseSubS = subscriptionView, baseAdminS = adminView, baseMemberDialogS = memberDialog;
home = function () {
  let h = baseHomeS(); const u = state.user;
  if (journeyStep() !== 'ready') return h;
  if (u.stream && u.day === 0) h = h.replace('На сегодня всё', 'Скоро старт').replace('Открывай план и возвращайся к любимым занятиям.', `Первое занятие откроется ${dayMonth(u.stream.starts)} — вместе со всем потоком.`);
  return graceCard() + streamCard() + h;
};
program = function () { return streamCard() + baseProgramS() + eventsBlock() };
subscriptionView = function () { return graceCard() + baseSubS() };
adminView = function () { return baseAdminS() + streamsAdminBlock() };
memberDialog = function (uid) {
  baseMemberDialogS(uid);
  const sel = modal.querySelector('#member-form select[name=action]'); if (!sel || !staff.streams) return;
  sel.insertAdjacentHTML('beforeend', '<option value="stream">Перевести в поток</option>');
  const u = staff.members.find(v => v.id === uid);
  sel.closest('label').insertAdjacentHTML('afterend', `<label>Поток<select name="stream"><option value="0">Без потока</option>${staff.streams.filter(s => s.status === 'open' || s.id === u.stream_id).map(s =>
    `<option value="${s.id}" ${u.stream_id === s.id ? 'selected' : ''}>${esc(s.title)} · старт ${dayMonth(s.starts)}${s.capacity ? ` · ${s.members}/${s.capacity}` : ''}</option>`).join('')}</select></label>`);
};

document.addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b || b.disabled) return;
  try {
    if (b.dataset.streamNew) return streamForm();
    if (b.dataset.streamEdit) return streamForm(staff.streams.find(s => s.id === +b.dataset.streamEdit));
    if (b.dataset.streamToggle) { const [id, action] = b.dataset.streamToggle.split(':'); await api('streams', { action, id: +id }); await refresh(); return toast(action === 'close' ? 'Набор закрыт' : 'Набор открыт') }
    if (b.dataset.eventNew) {
      return show(`<h2>Новое событие</h2><form id="event-form"><label>Название<input name="title" maxlength="120" placeholder="Например: Разбор вопросов" required></label>
        <label>Дата и время (на вашем устройстве)<input name="starts" type="datetime-local" value="${toLocalInput(Date.now() / 1000 + 86400)}" required></label>
        <label>Ссылка на эфир (HTTPS, можно добавить позже)<input name="url" type="url" maxlength="1000" placeholder="https://"></label>
        <label>Для кого<select name="stream"><option value="">Для всех</option>${(staff.streams || []).map(s => `<option value="${s.id}">Поток «${esc(s.title)}»</option>`).join('')}</select></label>
        <p class="small muted">Участницам с активной подпиской придёт напоминание за час.</p><button class="primary full">Создать событие</button>${errorBlock}</form>`);
    }
    if (b.dataset.eventDelete) { await api('events', { action: 'delete', id: +b.dataset.eventDelete }); await refresh(); return toast('Событие удалено, напоминания отменены') }
  } catch (err) { toast(err.message) }
});
document.addEventListener('submit', async e => {
  const f = e.target, id = f.getAttribute('id');
  if (!['stream-form', 'event-form', 'grace-form'].includes(id)) return;
  e.preventDefault(); const d = Object.fromEntries(new FormData(f)), btn = f.querySelector('button'), out = f.querySelector('.form-error');
  btn.disabled = true; out.textContent = '';
  try {
    if (id === 'stream-form') {
      const payload = { action: 'save', title: d.title, program: d.program, starts: new Date(d.starts + 'T00:00:00').getTime() / 1000, capacity: d.capacity ? +d.capacity : null, auto_join: !!d.auto_join };
      if (d.id) payload.id = +d.id;
      await api('streams', payload);
    }
    if (id === 'event-form') await api('events', { action: 'create', title: d.title, starts: new Date(d.starts).getTime() / 1000, url: d.url, stream: d.stream ? +d.stream : 0 });
    if (id === 'grace-form') await api('settings', { grace_days: +d.grace_days });
    if (modal.open) modal.close(); await refresh(); toast('Сохранено');
  } catch (err) { out.textContent = err.message } finally { btn.disabled = false }
});
