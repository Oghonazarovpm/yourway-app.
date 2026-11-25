'use strict';
/* Staff cabinets split into sections (Figma: admin · Обзор, checks, participants, content, admin-book, analytics,
   payouts, settings; coach · Мои участницы; doctor · Расписание). Blocks come from the other modules. */
let staffTab = 'overview';
const STAFF_TABS = {
  admin: [['overview', 'Обзор'], ['members', 'Участницы'], ['checks', 'Чеки'], ['content', 'Контент'], ['bookings', 'Записи'], ['analytics', 'Аналитика'], ['partners', 'Партнёры'], ['community', 'Сообщество'], ['settings', 'Настройки']],
  trainer: [['overview', 'Обзор'], ['members', 'Участницы'], ['videos', 'Видеоотчёты'], ['analytics', 'Аналитика']],
  doctor: [['overview', 'Обзор'], ['members', 'Участницы'], ['bookings', 'Расписание']],
};
const DAY_S = 86400, nowS = () => Date.now() / 1000;
const sameDay = (t, d = new Date()) => { const x = new Date(t * 1000); return x.getFullYear() === d.getFullYear() && x.getMonth() === d.getMonth() && x.getDate() === d.getDate() };

function splitAt(html, marker) { const i = html.indexOf(marker); return i < 0 ? [html, ''] : [html.slice(0, i), html.slice(i)] }

function kpi(value, label, tab, alert = false) {
  return `<button class="kpi ${alert ? 'alert' : ''}" data-staff-tab="${tab}"><b>${value}</b><span>${label}</span></button>`;
}

function overviewBlock() {
  const r = state.user.role, m = staff.members, now = nowS();
  const active = m.filter(u => u.active), expiring = m.filter(u => u.active && !u.in_grace && u.until - now < 7 * DAY_S),
    grace = m.filter(u => u.in_grace), notStarted = m.filter(u => u.active && !u.completed);
  const todayBookings = (staff.schedule || []).filter(s => s.booking_id && sameDay(s.starts)),
    waitingVideos = (staff.videos || []).filter(v => v.status !== 'reviewed');
  const attention = [];
  let cards = '';
  if (r === 'admin') {
    const pending = (payments.orders || []).filter(o => o.status === 'pending');
    const payable = (partnersAdmin?.partners || []).reduce((n, p) => n + p.totals.filter(x => x.available > 0).length, 0);
    const comm = communityAdmin ? (communityAdmin.error ? 'Ошибка бота' : communityAdmin.link ? 'Подключено' : communityAdmin.configured ? 'Ждём ссылку' : 'Не подключено') : '…';
    cards = kpi(pending.length, 'чеков на проверке', 'checks', pending.length > 0) + kpi(`${active.length} из ${m.length}`, 'с активным доступом', 'members')
      + kpi(expiring.length, 'заканчивается за 7 дней', 'members', expiring.length > 0) + kpi(grace.length, 'в льготном периоде', 'members')
      + kpi(todayBookings.length, 'записей к врачам сегодня', 'bookings') + kpi(waitingVideos.length, 'видео ждут тренера', 'analytics')
      + kpi(payable, 'выплат партнёрам можно отметить', 'partners', payable > 0) + kpi(comm, 'Telegram-сообщество', 'community', !!communityAdmin?.error);
    pending.slice(0, 5).forEach(o => attention.push([`Чек YW-${o.id} · ${esc(o.name)} · ${price(o)}`, 'checks']));
    expiring.slice(0, 5).forEach(u => attention.push([`${esc(u.name)}: доступ до ${date(u.until)}`, 'members']));
    if (communityAdmin?.error) attention.push([esc(communityAdmin.error), 'community']);
    if (backupProblem()) attention.unshift([backupProblem(), 'settings']);
  } else if (r === 'trainer') {
    cards = kpi(m.length, 'назначенных участниц', 'members') + kpi(waitingVideos.length, 'видео ждут ответа', 'videos', waitingVideos.length > 0)
      + kpi(notStarted.length, 'с доступом, но без отмеченных занятий', 'members', notStarted.length > 0) + kpi(grace.length, 'в льготном периоде', 'members');
    waitingVideos.slice(0, 5).forEach(v => attention.push([`Видео от ${esc(v.name)} · ${date(v.created)}`, 'videos']));
    notStarted.slice(0, 5).forEach(u => attention.push([`${esc(u.name)} ещё не отметила ни одного занятия`, 'members']));
  } else {
    const upcoming = (staff.schedule || []).filter(s => s.booking_id && s.starts > now);
    cards = kpi(todayBookings.length, 'консультаций сегодня', 'bookings', todayBookings.length > 0) + kpi(upcoming.length, 'предстоящих записей', 'bookings')
      + kpi(m.length, 'назначенных участниц', 'members') + kpi((staff.schedule || []).filter(s => !s.booking_id && s.starts > now).length, 'свободных окон', 'bookings');
    todayBookings.forEach(s => attention.push([`${new Date(s.starts * 1000).toLocaleTimeString('ru-RU', { hour: '2-digit', minute: '2-digit' })} · ${esc(s.name)} · ${FORMATS[s.format]}`, 'bookings']));
  }
  const title = r === 'admin' ? 'Управление проектом' : r === 'trainer' ? 'Кабинет тренера' : 'Кабинет врача';
  return head('Команда проекта', title, new Date().toLocaleDateString('ru-RU', { weekday: 'long', day: 'numeric', month: 'long' }))
    + `<div class="kpi-grid">${cards}</div><div class="section-head"><h2>${r === 'doctor' ? 'Сегодня' : 'Требует внимания'}</h2></div>
    <div class="card">${attention.map(([t, tab]) => `<button class="attention" data-staff-tab="${tab}"><span>${t}</span>${icon('arrow')}</button>`).join('') || `<p class="muted">${r === 'doctor' ? 'Сегодня консультаций нет.' : 'Срочных дел нет.'}</p>`}</div>`;
}

function backupBlock() {
  const b = staff.backup;
  const state = !b ? ['Ещё не было', ''] : b.ok ? ['Проверена', 'blue'] : ['Ошибка', ''];
  return `<div class="section-head"><h2>Резервные копии</h2></div><div class="card"><div class="row"><strong>${b ? 'Последняя: ' + new Date(b.time * 1000).toLocaleString('ru-RU') : 'Копий пока нет'}</strong><span class="tag ${state[1]}">${state[0]}</span></div>
    ${b && b.error ? `<p class="form-error" role="alert">${esc(b.error)}</p>` : ''}
    <p class="small muted">Копия базы делается раз в сутки, проверяется на целостность и хранится 30 дней. Чеки и документы входят в копию; видео занятий храните отдельно у себя.
    ${staff.backup_external ? 'Копия дублируется во внешнюю папку.' : '<strong>Внешняя копия не настроена</strong> — укажите backup_dir в config.json (диск или облачная папка), иначе при потере сервера пропадут и копии.'}
    Восстановление: остановить сервис → python restore.py &lt;файл&gt; --yes.</p></div>`;
}
function backupProblem() {
  const b = staff.backup;
  if (!b) return null;
  if (!b.ok) return 'Резервная копия с ошибкой: ' + esc(b.error || '');
  if (nowS() - b.time > 2 * DAY_S) return 'Резервной копии больше двух суток';
  return null;
}

function tabContent(tab) {
  const r = state.user.role;
  switch (tab) {
    case 'overview': return overviewBlock();
    case 'members': return staffHead() + membersBlock();
    case 'checks': return head('Оплата', 'Чеки и тарифы', 'Проверка переводов и условия тарифов.') + paymentsBlock();
    case 'content': { const [streamsEvents] = splitAt(streamsAdminBlock(), '<div class="section-head"><h2>Льготный период</h2>');
      return head('Контент', 'Программа и публикации', 'Материалы, видео занятий, потоки, события, анкета и опросы.')
        + `<div class="admin-toolbar"><button class="secondary" data-action="new-material">＋ Материал</button></div>` + materialsBlock() + streamsEvents + editorBlock() }
    case 'bookings': return head(r === 'doctor' ? 'Врач' : 'Записи', r === 'doctor' ? 'Расписание и консультации' : 'Записи к врачам', r === 'doctor' ? 'Окна для записи и консультации назначенных участниц.' : 'Загрузка врачей без медицинских данных.') + doctorScheduleBlock();
    case 'analytics': return head('Аналитика', 'Просмотры и видеоотчёты', r === 'admin' ? 'Все участницы.' : 'Назначенные вам участницы.') + analyticsBlock() + (r === 'admin' ? trainerVideosBlock() : '');
    case 'videos': return head('Тренер', 'Видео от участниц', 'Вопросы о технике: посмотреть и ответить.') + trainerVideosBlock();
    case 'partners': return head('Партнёры', 'Начисления и выплаты', 'Условия, начисления, удержание и отметка выплат.') + partnersAdminBlock();
    case 'community': return head('Сообщество', 'Доступ к чату', 'Чат участниц в Telegram по подписке.') + communityAdminBlock();
    case 'settings': { const [, grace] = splitAt(streamsAdminBlock(), '<div class="section-head"><h2>Льготный период</h2>');
      return head('Настройки', 'Настройки программы', 'Правила доступа, сотрудники, выгрузка и уведомления.')
        + `<div class="admin-toolbar"><button class="secondary" data-action="staff-role">Сотрудники и роли</button><button class="secondary" data-action="export">Выгрузить CSV</button></div>`
        + backupBlock() + assignmentBlock() + grace + jobsBlock() }
  }
  return '';
}

adminView = function () {
  if (!staff) return '<p class="empty">Загрузка…</p>';
  const tabs = STAFF_TABS[state.user.role] || [];
  if (!tabs.some(([k]) => k === staffTab)) staffTab = 'overview';
  return `<nav class="staff-tabs" aria-label="Разделы кабинета">${tabs.map(([k, l]) => `<button class="chip ${staffTab === k ? 'selected' : ''}" data-staff-tab="${k}" aria-current="${staffTab === k ? 'page' : 'false'}">${l}</button>`).join('')}</nav>
    <div class="staff-section" data-section="${staffTab}">${tabContent(staffTab)}</div>`;
};
// A refresh makes several requests in a row. If the role (token) changes in between, the tail would go out with
// the new token (403) and stale data could overwrite the new user's screen. Sign-in therefore waits for it.
const baseLoginStaff = login, baseRefreshStaff = refresh;
let refreshing = Promise.resolve();
refresh = function () { const p = baseRefreshStaff(); refreshing = p.catch(() => {}); return p };
login = async function (data) { await refreshing; staffTab = 'overview'; return baseLoginStaff(data) };

/* Personal data deletion on the member's request (admin, typed confirmation, irreversible). */
const baseMemberDialogStaff = memberDialog;
memberDialog = function (uid) {
  baseMemberDialogStaff(uid);
  if (state.user.role !== 'admin') return;
  modal.insertAdjacentHTML('beforeend', `<button class="text-btn danger full erase-btn" data-erase-member="${uid}">Удалить персональные данные…</button>`);
};
document.addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b) return;
  try {
    if (b.dataset.eraseMember) {
      const u = staff.members.find(v => v.id === +b.dataset.eraseMember);
      return show(`<h2>Удалить данные ${esc(u.name)}?</h2><p class="muted">Только по просьбе участницы. Удаляются анкета и ответы, замеры, самочувствие, дневник питания, шаги, документы врача, видео тренеру, просмотры, отметки и отклики; будущие записи к врачу отменяются, из сообщества бот удалит её при ближайшей проверке, вход во все сессии закрывается.</p>
        <p class="muted-block small">Остаются: заявки на оплату и начисления партнёрам (бухгалтерский учёт), имя в них заменяется на «Данные удалены». В резервных копиях данные исчезнут по мере их обновления (до 30 дней). Отменить удаление нельзя.</p>
        <form id="erase-form"><input type="hidden" name="uid" value="${u.id}"><label>Введите слово УДАЛИТЬ<input name="confirm" autocomplete="off" required></label>
        <button class="primary full">Удалить данные</button>${errorBlock}</form>`);
    }
  } catch (err) { toast(err.message) }
});
document.addEventListener('submit', async e => {
  const f = e.target; if (f.getAttribute('id') !== 'erase-form') return;
  e.preventDefault(); const d = Object.fromEntries(new FormData(f)), btn = f.querySelector('button'); btn.disabled = true;
  try { await api('member', { uid: +d.uid, action: 'erase', confirm: d.confirm.trim() }); modal.close(); await refresh(); toast('Персональные данные удалены') }
  catch (err) { f.querySelector('.form-error').textContent = err.message } finally { btn.disabled = false }
});

document.addEventListener('click', e => {
  const b = e.target.closest('[data-staff-tab]'); if (!b) return;
  staffTab = b.dataset.staffTab; render();
  document.querySelector('.staff-tabs [aria-current="page"]')?.scrollIntoView({ block: 'nearest', inline: 'center' }); window.scrollTo(0, 0);
});
