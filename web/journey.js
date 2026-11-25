'use strict';
/* Journey screens from the final Figma: opener, onboarding steps, reactions, week summary,
   lesson history, health & doctor booking, doctor schedule. Data always comes from the server. */
const sticker = n => `${brand}stickers/sticker-${n}.svg`;
const REACTIONS = [['plan', 'ok', 'Всё идёт по плану'], ['rhythm', 'rhythm', 'В своём ритме'], ['will', 'dumbbells', 'Качаю силу воли']];
const reactionLabel = v => (REACTIONS.find(r => r[0] === v) || [])[2];
const FORMATS = { online: 'Видеозвонок', offline: 'Очно' };
const when = t => new Date(t * 1000).toLocaleString('ru-RU', { weekday: 'short', day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit' });
const dayKey = t => new Date(t * 1000).toLocaleDateString('ru-RU', { weekday: 'long', day: 'numeric', month: 'long' });
let pickedSlot = null, pickedFormat = 'online', movingBooking = null;

/* ---------- Opener (signed out) ---------- */
loginView = function () {
  const demo = boot?.demo;
  root.innerHTML = `<main class="opener"><img class="opener-bg" src="${brand}silhouette-butter-stretch.jpg" alt="">
  <div class="opener-top"><img class="wordmark" src="${brand}5af97.svg" alt="your way"></div>
  <div class="opener-body"><img class="opener-sticker" src="${sticker('smallsteps')}" alt="Маленькие шаги — большие перемены">
  <p class="overline">Первое знакомство</p><h1>Ваш путь. Ваш ритм</h1>
  <p>Тренировки, питание и поддержка команды — в одном месте. Двигаемся шаг за шагом.</p>
  ${demo ? `<p class="notice">Демонстрационная версия: данные вымышленные, не вводите личные сведения.</p>
    <button class="primary full" data-action="demo-new">Начать</button>
    <button class="secondary full" data-action="demo-login">Я уже участница</button>`
    : `<a class="primary full" href="https://t.me/${esc(boot?.bot_username || 'v_svoem_tempe_fit_bot')}?startapp">Открыть в Telegram ${icon('arrow')}</a>`}
  <p class="small muted opener-note">Займёт около 3 минут: согласие, анкета, выбор тарифа.</p>
  <details><summary>Войти по коду из бота</summary><form id="login-form"><label for="code">Получите код командой /web</label><input id="code" name="code" required autocomplete="off"><button class="secondary full">Войти</button>${errorBlock}</form></details></div></main>`;
};

/* ---------- Where the member is on the first-run path ---------- */
function journeyStep() {
  const u = state.user;
  if (u.role !== 'member') return 'ready';
  if (!u.account.consent) return 'consent';
  const pending = (state.orders || []).find(o => o.kind !== 'consultation' && ['draft', 'pending', 'rejected'].includes(o.status));
  if (!u.active) return pending ? (pending.status === 'pending' ? 'review' : 'receipt') : 'tariff';
  if (!u.program_ready) return 'program';
  return 'ready';
}
const STEPS = ['Согласие и анкета', 'Тариф и чек', 'Проверка', 'Программа'];
const stepIndex = s => ({ consent: 0, tariff: 1, receipt: 1, review: 2, program: 3 }[s]);
function stepper(s) {
  const i = stepIndex(s);
  return `<ol class="stepper" aria-label="Шаг ${i + 1} из ${STEPS.length}">${STEPS.map((t, n) => `<li class="${n < i ? 'done' : n === i ? 'current' : ''}"><span>${n < i ? '✓' : n + 1}</span>${t}</li>`).join('')}</ol>`;
}
function onboardingView() {
  const s = journeyStep(), u = state.user;
  const order = (state.orders || []).find(o => o.kind !== 'consultation' && ['draft', 'pending', 'rejected'].includes(o.status));
  if (s === 'tariff' && u.until) {
    // Returning member whose access (and grace period) ended: no first-run stepper.
    return `<div class="onboarding"><article class="card onboarding-card expired-card"><img src="${sticker('rhythm')}" alt="В своём ритме"><p class="overline">Подписка закончилась ${date(u.until)}</p>
      <h1>Вернуться в свой ритм</h1><p class="muted">Анкета, замеры, история занятий и отклики сохранены. После продления программа продолжится с того места, где вы остановились.</p>
      <button class="primary full" data-page="subscription">Продлить подписку ${icon('arrow')}</button><button class="secondary full" style="margin-top:10px" data-page="progress">Мой прогресс</button></article></div>`;
  }
  let body = '';
  if (s === 'consent') body = `<h1>Расскажите о себе</h1><p class="muted">Ответы помогут подобрать ритм занятий. Сначала прочитайте условия обработки данных.</p>
    <button class="primary full" data-action="edit">Условия и анкета ${icon('arrow')}</button>`;
  if (s === 'tariff') body = `<h1>Выберите свой ритм</h1><p class="muted">Доступ откроется после проверки перевода администратором.</p>
    <button class="primary full" data-page="subscription">Посмотреть тарифы ${icon('arrow')}</button>`;
  if (s === 'receipt') body = `<h1>${order?.status === 'rejected' ? 'Чек нужно заменить' : 'Прикрепите чек'}</h1>
    ${order?.note ? `<p class="muted-block">${esc(order.note)}</p>` : '<p class="muted">Заявка создана. Переведите оплату по реквизитам и приложите чек.</p>'}
    <button class="primary full" data-upload-receipt="${order.id}">${order.status === 'rejected' ? 'Заменить чек' : 'Загрузить чек'} ${icon('arrow')}</button>
    <p class="small muted">Заявка YW-${order.id} сохраняется: повторная отправка относится к ней же.</p>`;
  if (s === 'review') body = `<h1>Заявка на проверке</h1><p class="muted">Администратор проверит перевод YW-${order.id}. Мы напишем в Telegram, когда доступ откроется.</p>
    <button class="secondary full" data-page="subscription">Мои заявки ${icon('arrow')}</button>`;
  if (s === 'program') body = `<h1>Программа готовится</h1><p class="muted">Доступ открыт. Тренер подбирает программу по вашей анкете — мы напишем в Telegram, когда она будет готова.</p>
    <div class="card status-list"><div><span>Оплата подтверждена</span><span class="tag">Готово</span></div><div><span>Анкета получена</span><span class="tag">Готово</span></div><div><span>Программа назначается</span><span class="tag blue">В работе</span></div></div>`;
  return `<div class="onboarding"><p class="overline">Добро пожаловать, ${esc(u.name.split(' ')[0])}</p>${stepper(s)}<div class="card onboarding-card">${body}</div>
    <p class="small muted">Тренировки, питание и поддержка откроются после этих шагов.</p></div>`;
}

/* ---------- Reactions ---------- */
function reactionTiles(m) {
  return `<div class="reaction-tiles" role="group" aria-label="Как прошло занятие?">${REACTIONS.map(([v, img, label]) =>
    `<button class="reaction ${m.reaction === v ? 'selected' : ''}" data-react="${m.id}:${v}" aria-pressed="${m.reaction === v}">
      <img src="${sticker(img)}" alt=""><span>${label}</span>${m.reaction === v ? '<i aria-hidden="true">✓</i>' : ''}</button>`).join('')}</div>`;
}
function reactionBlock(m) {
  return `<section class="reaction-block"><h3>Как прошло занятие?</h3>
    <p class="small muted">${m.reaction ? `Выбрано: «${reactionLabel(m.reaction)}». Можно изменить.` : 'Необязательно: можно пропустить или изменить позже.'}</p>
    ${reactionTiles(m)}<p class="small muted">Это ваш отклик, а не оценка нагрузки и не данные просмотра видео.</p></section>`;
}
function reactionSheet(id) {
  const m = state.materials.find(v => v.id === id);
  show(`<h2>Занятие отмечено</h2><p class="muted">${esc(m.title)} · ${m.minutes} мин</p>${reactionBlock(m)}
    <button class="primary full" data-reaction-done="1">${m.reaction ? 'Сохранить и к истории' : 'Готово · к истории'}</button>
    <button class="text-btn full skip" data-action="close">Пропустить</button>`);
}

/* ---------- Week summary & history ---------- */
function weekStats() {
  const u = state.user, start = Math.floor((Math.max(1, u.day) - 1) / 7) * 7 + 1;
  const weekly = state.materials.filter(m => m.day >= start && m.day < start + 7);
  const done = weekly.filter(m => m.done);
  const days = Array.from({ length: 7 }, (_, i) => { const d = new Date(); d.setDate(d.getDate() - i); return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}` });
  const steps = (state.activity || []).filter(a => days.includes(a.day));
  return { start, weekly, done, minutes: done.reduce((n, m) => n + (m.minutes || 0), 0), steps, stepDays: steps.length, stepTotal: steps.reduce((n, a) => n + a.steps, 0) };
}
function weekView() {
  const w = weekStats(), reacted = w.done.filter(m => m.reaction);
  return `<section class="week-hero"><img src="${brand}silhouette-blue-yoga.jpg" alt=""><div><p class="overline">Неделя ${Math.ceil(Math.max(1, state.user.day) / 7)} · дни ${w.start}–${w.start + 6}</p>
    <h1>${w.done.length ? 'Неделя в своём ритме' : 'Неделя только начинается'}</h1></div>
    <img class="week-sticker" src="${sticker('balance')}" alt="Когда важны баланс и результат"></section>
    <div class="stat-row"><div class="card"><strong>${w.done.length} из ${w.weekly.length}</strong><small>занятий отмечено</small></div>
    <div class="card"><strong>${w.minutes} мин</strong><small>в движении</small></div>
    <div class="card"><strong>${w.stepDays ? Math.round(w.stepTotal / w.stepDays).toLocaleString('ru-RU') : '—'}</strong><small>${w.stepDays ? 'шагов в среднем за ' + w.stepDays + ' дн.' : 'шаги не внесены'}</small></div></div>
    <div class="section-head"><h2>Ваши отклики</h2></div>
    <div class="stack">${reacted.map(m => `<article class="card reacted"><img src="${sticker(REACTIONS.find(r => r[0] === m.reaction)[1])}" alt=""><div><strong>${reactionLabel(m.reaction)}</strong><small>День ${m.day} · ${esc(m.title)}</small></div></article>`).join('')
      || '<div class="card empty">Отклики появятся после занятий. Это необязательно — просто ваше ощущение.</div>'}</div>
    ${w.done.length > reacted.length && reacted.length ? `<p class="small muted">Ещё ${w.done.length - reacted.length} — без отклика. Это нормально.</p>` : ''}
    <div class="button-pair"><button class="primary full" data-page="history">История занятий</button><button class="secondary full" data-page="program">Открыть план</button></div>`;
}
function historyView() {
  const done = state.materials.filter(m => m.done).sort((a, b) => (b.done_at || 0) - (a.done_at || 0));
  return head('План / история', 'Ваши занятия', 'Отмеченные занятия и ваши отклики.') + `<div class="stack">${done.map(m => `<article class="card history-item">
    <p class="overline">День ${m.day}${m.done_at ? ' · ' + date(m.done_at) : ''}</p><h3>${esc(m.title)}</h3><p class="small muted">${esc(m.kind)} · ${m.minutes} мин · отмечено «Выполнила»</p>
    <div class="reaction-row">${m.reaction ? `<img src="${sticker(REACTIONS.find(r => r[0] === m.reaction)[1])}" alt=""><span>Ваш отклик:<br><strong>${reactionLabel(m.reaction)}</strong></span>` : '<span>Без отклика</span>'}
    <button class="text-btn" data-reaction-edit="${m.id}">${m.reaction ? 'Изменить' : 'Добавить отклик'}</button></div></article>`).join('')
    || '<div class="card empty"><h3>Пока нет отмеченных занятий</h3><p>Откройте занятие в плане и отметьте «Выполнила».</p></div>'}</div>
    <p class="small muted">Отклик — ваше личное ощущение после занятия. Это не медицинская оценка и не подтверждение выполнения; данные просмотра видео учитываются отдельно.</p>`;
}

/* ---------- Health: documents & doctor booking ---------- */
function healthView() {
  const u = state.user, now = Date.now() / 1000;
  const upcoming = (state.bookings || []).filter(b => b.status === 'booked' && b.starts > now);
  const past = (state.bookings || []).filter(b => !(b.status === 'booked' && b.starts > now)).slice(0, 5);
  const groups = {};
  for (const s of state.slots || []) (groups[dayKey(s.starts)] ||= []).push(s);
  const canBook = u.free_consultations > 0 || movingBooking;
  const statusText = { booked: 'Запись', done: 'Проведена', cancelled: 'Отменена вами', cancelled_by_doctor: 'Отменена врачом' };
  return head('Здоровье', 'Консультации и документы', 'Запись к врачу, перенос и заключения.') +
    `<div class="card"><div class="row"><h3>Консультации</h3><span class="tag">доступно: ${Math.max(0, u.free_consultations)}</span></div>
    ${upcoming.map(b => `<div class="booking"><div><strong>${when(b.starts)}</strong><small>${FORMATS[b.format]} · ${b.minutes} мин${b.doctor_name ? ' · ' + esc(b.doctor_name) : ''}</small></div>
      <div class="booking-actions"><button class="secondary" data-booking-move="${b.id}">Перенести</button><button class="text-btn" data-booking-cancel="${b.id}">Отменить</button></div></div>`).join('')
      || '<p class="small muted" style="margin-top:12px">Ближайших записей нет.</p>'}</div>
    <div class="section-head"><h2>${movingBooking ? 'Новое время для записи' : 'Записаться к врачу'}</h2>${movingBooking ? '<button class="text-btn" data-booking-move="0">Не переносить</button>' : ''}</div>
    ${!canBook ? `<div class="card empty"><h3>Нет свободных консультаций</h3><p>Оформите консультацию — после подтверждения оплаты можно выбрать время.</p><button class="primary" data-page="subscription">Оформить консультацию</button></div>`
    : !Object.keys(groups).length ? '<div class="card empty"><h3>Свободного времени пока нет</h3><p>Врач ещё не открыл окна для записи или врач не назначен. Напишите команде, если нужна срочная консультация.</p></div>'
    : `<div class="card slots"><fieldset class="formats"><legend>Формат консультации</legend>${Object.entries(FORMATS).map(([k, l]) => `<button class="chip ${pickedFormat === k ? 'selected' : ''}" data-format="${k}" aria-pressed="${pickedFormat === k}">${l}</button>`).join('')}</fieldset>
      ${Object.entries(groups).map(([d, list]) => `<p class="overline slot-day">${d}</p><div class="slot-row">${list.map(s => `<button class="slot ${pickedSlot === s.id ? 'selected' : ''}" data-slot="${s.id}" aria-pressed="${pickedSlot === s.id}">${new Date(s.starts * 1000).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })}</button>`).join('')}</div>`).join('')}
      <p class="small muted">Время показано по часам вашего устройства. Напоминание придёт в Telegram за сутки.</p>
      <button class="primary full" data-booking-confirm="1" ${pickedSlot ? '' : 'disabled'}>${movingBooking ? 'Перенести запись' : 'Подтвердить запись'}</button></div>`}
    ${past.length ? `<div class="section-head"><h2>История</h2></div><div class="card">${past.map(b => `<div class="list-item"><span class="grow">${when(b.starts)} · ${FORMATS[b.format]}</span><span class="tag">${statusText[b.status] || esc(b.status)}</span></div>`).join('')}</div>` : ''}
    <div class="section-head"><h2>Документы</h2></div><div class="card">${state.documents.length ? state.documents.map(d => `<button class="lesson-row" data-document="${d.id}"><span><strong>${esc(d.title)}</strong><small>${date(d.created)} · PDF</small></span>${icon('arrow')}</button>`).join('') : '<p class="empty">Здесь появятся заключения, которые загрузит ваш врач. Тренер их не видит.</p>'}</div>`;
}

/* ---------- Doctor schedule & admin settings inside the staff view ---------- */
const hhmm = t => new Date(t * 1000).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' });
function scheduleDays(doctor) {
  const days = {};
  for (const s of staff.schedule) (days[dayKey(s.starts)] ||= []).push(s);
  return Object.entries(days).map(([d, list]) => {
    const booked = list.filter(s => s.booking_id), free = list.filter(s => !s.booking_id);
    return `<div class="sched-day"><p class="overline">${d}</p>${booked.map(s => `<div class="list-item"><div class="grow"><strong>${hhmm(s.starts)} · ${esc(s.name)}</strong><p class="small muted">${FORMATS[s.format]} · ${s.minutes} мин</p></div>
      ${doctor ? `<button class="secondary" data-booking-done="${s.booking_id}">Проведена</button><button class="text-btn" data-booking-doctor-cancel="${s.booking_id}">Отменить</button>` : '<span class="tag">Запись</span>'}</div>`).join('')}
      ${free.length ? `<div class="sched-free" aria-label="Свободные окна">${free.map(s => `<span>${hhmm(s.starts)}${doctor ? `<button class="text-btn" data-slot-remove="${s.id}" aria-label="Убрать окно ${hhmm(s.starts)}">×</button>` : ''}</span>`).join('')}</div>` : ''}</div>`;
  }).join('');
}
function scheduleBlock() {
  if (!staff || !['doctor', 'admin'].includes(state.user.role)) return '';
  const doctor = state.user.role === 'doctor';
  return `<div class="section-head"><h2>${doctor ? 'Моё расписание' : 'Расписание врачей'}</h2>${doctor ? '<button class="secondary" data-action="new-slot">＋ Окно для записи</button>' : ''}</div>
    <div class="card">${scheduleDays(doctor) || `<p class="muted">${doctor ? 'Добавьте окна, чтобы участницы могли записаться.' : 'Врачи ещё не открыли окна для записи.'}</p>`}</div>
    ${state.user.role === 'admin' ? assignmentBlock() : ''}`;
}
function assignmentBlock() {
  if (!staff || state.user.role !== 'admin') return '';
  return `<div class="section-head"><h2>Назначение программ</h2></div><div class="card"><p class="small muted">«Автоматически» — программа открывается сразу после оплаты. «Вручную» — новая участница ждёт, пока тренер или администратор назначит программу (действие «Назначить программу» в карточке участницы).</p>
      <div class="chip-row">${[['auto', 'Автоматически'], ['manual', 'Вручную']].map(([k, l]) => `<button class="chip ${staff.program_assignment === k ? 'selected' : ''}" data-assignment="${k}" aria-pressed="${staff.program_assignment === k}">${l}</button>`).join('')}</div></div>`;
}
function doctorScheduleBlock() {  // schedule only, without the admin setting
  if (!staff || !['doctor', 'admin'].includes(state.user.role)) return '';
  return scheduleBlock().replace(state.user.role === 'admin' ? assignmentBlock() : '\u0000', '');
}

/* ---------- Wire into existing renderer ---------- */
const baseHome = home, baseAdmin = adminView, baseFood = foodView, baseActivity = activityView, baseProfile = profile;
home = function () { return journeyStep() === 'ready' ? baseHome().replace('data-page="progress">Итоги недели', 'data-page="week">Итоги недели') : onboardingView() };
adminView = function () { return baseAdmin() + scheduleBlock() };
foodView = function () {
  const html = baseFood().replace('Добавить приём пищи</button>', 'Добавить приём пищи</button><button class="secondary full food-menu" data-action="food-menu">Персональное меню</button>');
  return html.replace('<div class="card empty"><h3>Начни с одного приёма пищи</h3>', `<div class="card empty food-empty"><img src="${sticker('avocado')}" alt=""><h3>Начни с одного приёма пищи</h3>`);
};
activityView = function () { return baseActivity().replace('<h3>Шаги сегодня</h3>', `<div class="row"><h3>Шаги сегодня</h3><img class="inline-sticker" src="${sticker('rope')}" alt=""></div>`) };
profile = function () { return baseProfile().replace('<div class="quick-links">', `<div class="quick-links"><button data-page="health">${icon('file')}Здоровье и запись к врачу ${icon('arrow')}</button><button data-page="history">${icon('check')}История занятий ${icon('arrow')}</button>`) };
Object.assign(window, { weekView, historyView, healthView });

async function setReaction(id, value) { await api('reaction', { id, reaction: value }); await refresh() }

document.addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b || b.disabled) return;
  try {
    if (b.dataset.action === 'demo-new') return await login({ demo: 'newcomer' });
    if (b.dataset.react) {
      const [id, value] = b.dataset.react.split(':'), m = state.materials.find(v => v.id === +id);
      await setReaction(+id, m.reaction === value ? null : value);
      const inSheet = modal.open && modal.querySelector('[data-reaction-done]');
      if (inSheet) reactionSheet(+id); else if (modal.open) modal.querySelector('.reaction-block').outerHTML = reactionBlock(state.materials.find(v => v.id === +id));
      return;
    }
    if (b.dataset.reactionDone) { modal.close(); return await navigate('history') }
    if (b.dataset.reactionEdit) return reactionSheet(+b.dataset.reactionEdit);
    if (b.dataset.slot) { pickedSlot = +b.dataset.slot; return render() }
    if (b.dataset.format) { pickedFormat = b.dataset.format; return render() }
    if (b.dataset.bookingMove !== undefined) { movingBooking = +b.dataset.bookingMove || null; pickedSlot = null; render(); return }
    if (b.dataset.bookingConfirm) {
      b.disabled = true;
      if (movingBooking) await api('booking', { action: 'move', id: movingBooking, slot_id: pickedSlot, format: pickedFormat });
      else await api('booking', { action: 'book', slot_id: pickedSlot, format: pickedFormat });
      const moved = movingBooking; movingBooking = null; pickedSlot = null; await refresh();
      return toast(moved ? 'Запись перенесена. Напоминание обновлено.' : 'Вы записаны. Напоминание придёт в Telegram за сутки.');
    }
    if (b.dataset.bookingCancel) {
      return show(`<h2>Отменить запись?</h2><p class="muted">Консультация вернётся в доступные — можно выбрать другое время.</p>
        <button class="primary full" data-booking-cancel-yes="${b.dataset.bookingCancel}">Подтвердить отмену</button><button class="secondary full" style="margin-top:10px" data-action="close">Оставить запись</button>`);
    }
    if (b.dataset.bookingCancelYes) { await api('booking', { action: 'cancel', id: +b.dataset.bookingCancelYes }); modal.close(); await refresh(); return toast('Запись отменена') }
    if (b.dataset.bookingDone) { await api('booking', { action: 'done', id: +b.dataset.bookingDone }); await refresh(); return toast('Консультация отмечена проведённой') }
    if (b.dataset.bookingDoctorCancel) { await api('booking', { action: 'doctor-cancel', id: +b.dataset.bookingDoctorCancel }); await refresh(); return toast('Запись отменена. Участница получит уведомление.') }
    if (b.dataset.slotRemove) { await api('slots', { action: 'remove', id: +b.dataset.slotRemove }); await refresh(); return toast('Окно убрано') }
    if (b.dataset.assignment) { await api('settings', { program_assignment: b.dataset.assignment }); await refresh(); return toast('Настройка сохранена') }
    if (b.dataset.action === 'new-slot') {
      return show(`<h2>Окно для записи</h2><form id="slot-form"><label>Дата и время (на вашем устройстве)<input name="starts" type="datetime-local" required></label>
        <label>Длительность, минут<input name="minutes" type="number" min="15" max="180" value="30" required></label><button class="primary full">Добавить окно</button>${errorBlock}</form>`);
    }
  } catch (err) { toast(err.message) }
});
document.addEventListener('submit', async e => {
  const f = e.target; if (f.getAttribute('id') !== 'slot-form') return;
  e.preventDefault(); const d = Object.fromEntries(new FormData(f));
  try { await api('slots', { action: 'add', starts: new Date(d.starts).getTime() / 1000, minutes: Number(d.minutes) }); modal.close(); await refresh(); toast('Окно добавлено') }
  catch (err) { f.querySelector('.form-error').textContent = err.message }
});

/* ---------- «Персональное меню» (Figma): asked from the trainer, nothing is generated automatically ---------- */
document.addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b) return;
  if (b.dataset.action === 'food-menu') {
    e.stopImmediatePropagation();
    return show(`<h2>Персональное меню</h2><p>Меню под вашу цель и ограничения составляет тренер — по анкете и дневнику питания.</p>
      <p class="small muted">Автоматическое меню от ИИ пока не подключено, поэтому здесь нет готовых рецептов «от машины».</p>
      <button class="primary full" data-action="menu-request" style="margin-top:18px">Попросить меню у тренера</button>${errorBlock}`);
  }
  if (b.dataset.action === 'menu-request') {
    e.stopImmediatePropagation(); b.disabled = true;
    try { await api('menu-request', {}); modal.close(); toast('Запрос отправлен — тренер ответит в Telegram') }
    catch (err) { b.disabled = false; const box = modal.querySelector('.form-error'); if (box) { box.textContent = err.message; box.hidden = false } else toast(err.message) }
  }
}, true);
