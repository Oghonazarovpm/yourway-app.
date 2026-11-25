'use strict';
/* Telegram community: member page and admin section. The bot approves requests and removes members (community.py). */
let communityAdmin = null;
const C_STATUS = { member: ['В сообществе', 'blue'], declined: ['Заявка отклонена', ''], removed: ['Удалена', ''], left: ['Вышла сама', ''], remove_requested: ['Будет удалена', ''], external: ['Вступила не через приложение', ''] };

function communityView() {
  const c = state.community || {}, u = state.user;
  let body;
  if (!c.available) {
    body = `<h2>Сообщество скоро откроется</h2><p class="muted">Здесь появится вход в закрытый чат участниц: поддержка, эфиры и общие вопросы.</p>
      ${boot.demo ? '<p class="notice">Демо: в рабочей версии здесь будет кнопка «Вступить», а заявки проверяет бот.</p>' : ''}`;
  } else if (c.link) {
    const inside = c.status === 'member';
    body = `<h2>${inside ? 'Вы в сообществе' : 'Закрытый чат участниц'}</h2><p class="muted">${inside ? 'Если вы вышли из чата, можно вернуться по той же кнопке.' : 'Нажмите «Вступить» — в Telegram откроется заявка. Бот одобрит её сразу, если подписка активна.'}</p>
      <a class="primary full" href="${esc(c.link)}" target="_blank" rel="noopener noreferrer">${inside ? 'Открыть чат' : 'Вступить в сообщество'} ${icon('arrow')}</a>
      <p class="small muted">${u.in_grace ? `Сейчас идёт льготный период до ${dayMonth(u.grace_until)}. ` : ''}Когда доступ к программе заканчивается, доступ к чату закрывается автоматически. После продления можно вступить снова.</p>`;
  } else {
    body = `<h2>Сообщество для участниц с подпиской</h2><p class="muted">${c.status === 'removed' ? 'Доступ к чату закрыт, потому что подписка закончилась. ' : ''}Продлите подписку — и сможете вступить снова.</p>
      <button class="primary full" data-page="subscription">К подписке ${icon('arrow')}</button>`;
  }
  return head('Сообщество', 'Вместе — в своём ритме', 'Чат участниц Your Way в Telegram.') + `<article class="card community-card"><img src="${sticker('yourway')}" alt="Your Way — Your Health">${body}</article>`;
}

function communityAdminBlock() {
  if (state.user.role !== 'admin') return '';
  const c = communityAdmin;
  if (!c) return '<div class="section-head"><h2>Telegram-сообщество</h2></div><p class="empty">Загрузка…</p>';
  const setup = `<ol class="setup"><li>Создайте группу (или канал) в Telegram.</li><li>Добавьте бота администратором с правами «Приглашать» и «Блокировать участников».</li>
    <li>Укажите в config.json <code>community_chat_id</code> — числовой ID группы (начинается с -100).</li><li>Перезапустите <code>run_product.py</code>: бот создаст ссылку с заявками, и она появится у участниц.</li></ol>`;
  return `<div class="section-head"><h2>Telegram-сообщество</h2>${c.link ? '<button class="secondary" data-community-reset="1">Обновить ссылку</button>' : ''}</div>
    <div class="card">${c.error ? `<p class="form-error" role="alert">${esc(c.error)}</p>` : ''}
      ${!c.configured ? `<p><strong>Сообщество не подключено.</strong></p>${setup}` : !c.link ? `<p><strong>Ждём ссылку от бота.</strong> Бот создаёт её при запуске и затем раз в 10 минут проверяет доступ.</p>${setup}`
      : `<p class="small muted">Ссылка с заявками: <code>${esc(c.link)}</code>. Бот одобряет заявки участниц с активной подпиской (с учётом льготного периода) и раз в 10 минут удаляет тех, у кого доступ закончился. Сотрудников не удаляет. Тех, кто вступил не через приложение, не трогает.</p>`}
      ${c.members.length ? `<div class="table-wrap"><table><thead><tr><th>Участница</th><th>Статус</th><th></th></tr></thead><tbody>${c.members.map(m => {
        const [label, cls] = C_STATUS[m.status] || [m.status, ''];
        return `<tr><td><strong>${esc(m.name || m.uid)}</strong><small>${date(m.updated)}${m.note ? ' · ' + esc(m.note) : ''}</small></td><td><span class="tag ${cls}">${label}</span></td>
          <td>${m.status === 'member' ? `<button class="text-btn" data-community-remove="${m.uid}">Убрать</button>` : ''}</td></tr>`;
      }).join('')}</tbody></table></div>` : '<p class="muted">Заявок через приложение пока не было.</p>'}</div>`;
}

const baseAdminC = adminView, baseRefreshC = refresh, baseProfileC = profile;
adminView = function () { return baseAdminC() + communityAdminBlock() };
profile = function () { return baseProfileC().replace('<div class="quick-links">', `<div class="quick-links"><button data-page="community">${icon('heart')}Сообщество ${icon('arrow')}</button>`) };
refresh = async function () { await baseRefreshC(); if (page === 'staff' && state?.user.role === 'admin') { communityAdmin = await api('community'); render() } };
window.communityView = communityView;

document.addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b || b.disabled) return;
  try {
    if (b.dataset.communityRemove) return show(`<h2>Убрать из сообщества?</h2><p class="muted">Бот удалит участницу из чата при ближайшей проверке (до 10 минут) и сообщит ей. Подписку это не меняет; вступить снова она сможет по ссылке в приложении.</p>
      <button class="primary full" data-community-remove-yes="${b.dataset.communityRemove}">Убрать</button><button class="secondary full" style="margin-top:10px" data-action="close">Отмена</button>`);
    if (b.dataset.communityRemoveYes) { await api('community', { action: 'remove', uid: +b.dataset.communityRemoveYes }); modal.close(); await refresh(); return toast('Участница будет удалена при ближайшей проверке') }
    if (b.dataset.communityReset) return show(`<h2>Обновить ссылку?</h2><p class="muted">Бот создаст новую ссылку и отключит старую (до 10 минут). Используйте, если ссылку переслали посторонним. Участницы увидят новую ссылку в приложении.</p>
      <button class="primary full" data-community-reset-yes="1">Обновить ссылку</button><button class="secondary full" style="margin-top:10px" data-action="close">Отмена</button>`);
    if (b.dataset.communityResetYes) { await api('community', { action: 'reset-link' }); modal.close(); await refresh(); return toast('Бот обновит ссылку при ближайшей проверке') }
  } catch (err) { toast(err.message) }
});
