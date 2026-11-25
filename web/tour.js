/* Demo only: «Все экраны» — a map of every screen from the Figma design, each opened in the working app with the right role. */
const TOUR = [
  ['Первый вход', [
    ['Открывашка', 'opener'],
    ['Знакомство и анкета', 'newcomer', 'home'],
    ['Тарифы, оплата и чек', 'newcomer', 'subscription'],
  ]],
  ['Участница · каждый день', [
    ['Сегодня', 'member', 'home'],
    ['Календарь программы', 'member', 'program'],
    ['Карточка занятия', 'member', 'program', null, 'lesson'],
    ['Реакция после занятия', 'member', 'program', null, 'reaction'],
    ['Опрос самочувствия', 'member', 'home', null, 'checkin'],
    ['Итоги недели', 'member', 'week'],
    ['История занятий', 'member', 'history'],
    ['Прогресс и замеры', 'member', 'progress'],
    ['Питание', 'member', 'food'],
    ['Активность', 'member', 'activity'],
    ['Здоровье и запись к врачу', 'member', 'health'],
    ['Видео тренеру', 'member', 'video'],
    ['Сообщество', 'member', 'community'],
    ['Профиль', 'member', 'profile'],
    ['Моя анкета', 'member', 'profile', null, 'anketa'],
    ['Подписка', 'member', 'subscription'],
  ]],
  ['Администратор', [
    ['Обзор дня', 'admin', 'staff', 'overview'], ['Участницы', 'admin', 'staff', 'members'], ['Чеки и тарифы', 'admin', 'staff', 'checks'],
    ['Контент, потоки, анкета', 'admin', 'staff', 'content'], ['Записи к врачам', 'admin', 'staff', 'bookings'],
    ['Аналитика просмотра', 'admin', 'staff', 'analytics'], ['Партнёры и выплаты', 'admin', 'staff', 'partners'],
    ['Telegram-сообщество', 'admin', 'staff', 'community'], ['Настройки и копии', 'admin', 'staff', 'settings'],
  ]],
  ['Тренер', [['Обзор тренера', 'trainer', 'staff', 'overview'], ['Видеоотчёты', 'trainer', 'staff', 'videos'], ['Аналитика', 'trainer', 'staff', 'analytics']]],
  ['Врач', [['Обзор врача', 'doctor', 'staff', 'overview'], ['Расписание и записи', 'doctor', 'staff', 'bookings']]],
  ['Партнёр', [['Кабинет партнёра', 'partner', 'partner']]],
];
const ROLE_NAMES = { opener: 'Вход', newcomer: 'Вы — новая участница', member: 'Участница Амина', admin: 'Администратор', trainer: 'Тренер', doctor: 'Врач', partner: 'Партнёр' };

function tourView() {
  show(`<h2>Все экраны</h2><p class="muted small">Каждый экран открывается в рабочем приложении с нужной ролью. Данные вымышленные. Это ваше личное демо: другие посетители его не видят, через сутки оно удаляется.</p>
    ${TOUR.map(([group, items]) => `<p class="overline tour-group">${group}</p><div class="tour-list">${items.map((it, i) =>
      `<button class="tour-item" data-tour="${esc(group)}|${i}"><span>${esc(it[0])}</span><small>${ROLE_NAMES[it[1]]}</small>${icon('arrow')}</button>`).join('')}</div>`).join('')}`);
}

async function openTour(key) {
  const [group, i] = key.split('|'), [, role, pg, tab, extra] = TOUR.find(([g]) => g === group)[1][+i];
  if (modal.open) modal.close();
  if (role === 'opener') { token = ''; sessionStorage.removeItem('fitness-session'); state = null; return loginView() }
  await login({ demo: role });
  if (pg && page !== pg) await navigate(pg);
  if (tab) { staffTab = tab; render() }
  const mats = state.materials || [];
  if (extra === 'lesson') { const m = mats.find(x => !x.locked && x.has_video) || mats.find(x => !x.locked); if (m) document.querySelector(`[data-material="${m.id}"]`)?.click() }
  if (extra === 'reaction') {  // the sheet follows «Выполнила», so mark a lesson done first if none is
    let m = mats.find(x => x.done) || mats.find(x => !x.locked);
    if (m && !m.done) { await api('complete', { id: m.id, done: true }); await refresh() }
    if (m) reactionSheet(m.id);
  }
  if (extra === 'checkin') checkinForm();
  if (extra === 'anketa') profileForm();
  scrollTo(0, 0);
}

// Public demo: each visitor's roles live in their own server-side workspace (HttpOnly cookie), nothing to keep here.

const baseRenderTour = render;
render = function () {
  baseRenderTour();
  const sel = document.getElementById('demo-role');
  if (!sel || !state) return;
  const id = state.user.id, mine = id === 1003;
  sel.insertAdjacentHTML('afterbegin', `<option value="newcomer" ${mine ? 'selected' : ''}>Новая участница</option>`);
  if (mine) sel.querySelector('option[value="member"]').selected = false, sel.value = 'newcomer';
  sel.insertAdjacentHTML('afterend', '<button class="text-btn tour-open" data-action="tour">Все экраны</button>');
};

function addOpenerTour() {
  if (!boot?.demo || document.querySelector('.opener .tour-open')) return;
  document.querySelector('.opener [data-action="demo-login"]')?.insertAdjacentHTML('afterend', '<button class="text-btn full tour-open" data-action="tour">Посмотреть все экраны</button>');
}
const baseLoginViewTour = loginView;
loginView = function () { baseLoginViewTour(); addOpenerTour() };
// Over a slow link the app can draw its first screen before this file arrives — add the entry points to what is already shown.
addOpenerTour();
if (state && !document.querySelector('.tour-open')) render();

document.addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b) return;
  try {
    if (b.dataset.action === 'tour') { e.stopImmediatePropagation(); return tourView() }
    if (b.dataset.tour) { e.stopImmediatePropagation(); return await openTour(b.dataset.tour) }
  } catch (err) { toast(err.message) }
}, true);
