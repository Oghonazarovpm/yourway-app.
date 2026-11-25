'use strict';
/* Partner cabinet and admin «Партнёры и выплаты». Money moves outside the app; here — attribution and accounting. */
let partnerData = null, partnersAdmin = null;
const money = (minor, cur) => new Intl.NumberFormat('ru-RU', { minimumFractionDigits: 2, maximumFractionDigits: 2 }).format(minor / 100) + ' ' + cur;
const termsText = t => t.percent
  ? `${String(t.percent).replace('.', ',')}% от подтверждённых оплат приглашённых участниц. Начисление становится доступным через ${t.hold_days} дн.`
  : 'Ставка вознаграждения ещё не установлена организатором — начисления не создаются.';

function partnerView() {
  if (!partnerData) return '<p class="empty">Загрузка…</p>';
  const d = partnerData, now = Date.now() / 1000;
  const status = c => c.payout_id ? 'Выплачено' : c.available_at <= now ? 'Доступно' : 'До ' + date(c.available_at);
  return head('Партнёрам', 'Ваша партнёрская ссылка', 'Приглашайте тех, кому подойдёт Your Way.') +
    `<article class="card partner-link"><img src="${sticker('yourway')}" alt="Your Way — Your Health">
      <p class="overline">Ссылка на бота</p><div class="copy-row"><code>${esc(d.bot_link)}</code><button class="secondary" data-copy="${esc(d.bot_link)}">Скопировать</button></div>
      <p class="overline">Ссылка на приложение</p><div class="copy-row"><code>${esc(d.app_link)}</code><button class="secondary" data-copy="${esc(d.app_link)}">Скопировать</button></div>
      <p class="small muted">Учитывается первый переход новой участницы. Повторные переходы и уже оплатившие участницы не учитываются.</p></article>
    <article class="card terms"><h3>Условия</h3><p>${termsText(d.terms)}</p><p class="small muted">Условия на согласовании с организатором и могут измениться. Уже созданные начисления сохраняют свою ставку.</p></article>
    <div class="section-head"><h2>Начисления</h2></div>
    ${d.totals.length ? d.totals.map(t => `<div class="stat-row"><div class="card"><strong>${money(t.hold, t.currency)}</strong><small>на удержании</small></div><div class="card"><strong>${money(t.available, t.currency)}</strong><small>доступно к выплате</small></div><div class="card"><strong>${money(t.paid, t.currency)}</strong><small>выплачено</small></div></div>`).join('')
      : '<div class="card empty"><h3>Начислений пока нет</h3><p>Они появятся после того, как приглашённая участница оплатит тариф и администратор подтвердит перевод.</p></div>'}
    <div class="section-head"><h2>Приглашённые</h2><span class="tag">${d.referrals.length}</span></div>
    <div class="card">${d.referrals.map(r => `<div class="list-item"><span class="grow">${esc(r.name)} · с ${date(r.created)}</span><span class="tag ${r.paid ? 'blue' : ''}">${r.paid ? 'Оплатила' : 'Ещё не оплатила'}</span></div>`).join('')
      || '<p class="muted">Пока никто не пришёл по вашей ссылке.</p>'}<p class="small muted">Мы не показываем партнёрам контакты и данные участниц — только первую букву имени.</p></div>
    <div class="section-head"><h2>История начислений</h2></div>
    <div class="card">${d.commissions.map(c => `<div class="list-item"><span class="grow">${date(c.created)} · ${String(c.percent).replace('.', ',')}%</span><strong>${money(c.amount, c.currency)}</strong><span class="tag">${status(c)}</span></div>`).join('') || '<p class="muted">Здесь появятся начисления.</p>'}</div>
    <div class="section-head"><h2>Выплаты</h2></div>
    <div class="card">${d.payouts.map(p => `<div class="list-item"><span class="grow">${date(p.created)} · ${esc(p.reference)}</span><strong>${money(p.amount, p.currency)}</strong></div>`).join('') || '<p class="muted">Выплат пока не было.</p>'}</div>
    <div class="section-head"><h2>Как получать выплаты</h2></div>
    <form class="card" id="payout-details-form"><label>Способ получения<textarea name="payout_details" maxlength="300" placeholder="Например: перевод по номеру телефона, банк">${esc(d.payout_details)}</textarea></label>
      <p class="small muted">Не указывайте полный номер карты, CVV и коды из SMS. Выплату делает организатор вне приложения.</p><button class="primary full">Сохранить</button>${errorBlock}</form>`;
}

function partnersAdminBlock() {
  if (state.user.role !== 'admin') return '';
  if (!partnersAdmin) return '<div class="section-head"><h2>Партнёры и выплаты</h2></div><p class="empty">Загрузка…</p>';
  const t = partnersAdmin.terms;
  return `<div class="section-head"><h2>Партнёры и выплаты</h2></div>
    <form class="card" id="partner-terms-form"><p class="small muted">${termsText(t)} Условия нужно согласовать с владельцем проекта. Деньги переводятся вне приложения — здесь учёт начислений и отметка выплат.</p>
      <div class="forms"><label>Ставка, % (0 — выключено)<input name="percent" type="number" min="0" max="50" step="0.5" value="${esc(t.percent || 0)}" required></label>
      <label>Удержание, дней<input name="hold_days" type="number" min="0" max="90" value="${esc(t.hold_days)}" required></label></div>
      <button class="secondary full">Сохранить условия</button>${errorBlock}</form>
    <div class="card" style="margin-top:16px"><div class="table-wrap"><table><thead><tr><th>Партнёр</th><th>Приглашено</th><th>Начисления</th><th></th></tr></thead><tbody>
    ${partnersAdmin.partners.map(p => `<tr><td><strong>${esc(p.name || p.uid)}</strong><small>код ${esc(p.code)}${p.active ? '' : ' · роль снята'}</small>${p.payout_details ? `<small>${esc(p.payout_details)}</small>` : '<small>способ выплаты не указан</small>'}</td>
      <td>${p.referrals}</td><td>${p.totals.map(x => `<small>${money(x.available, x.currency)} доступно · ${money(x.hold, x.currency)} удерж. · ${money(x.paid, x.currency)} выпл.</small>`).join('') || '<small>—</small>'}</td>
      <td>${p.totals.filter(x => x.available > 0).map(x => `<button class="primary" data-payout="${p.uid}:${x.currency}:${x.available}">Отметить выплату ${money(x.available, x.currency)}</button>`).join('')}</td></tr>`).join('')}
    </tbody></table></div>${partnersAdmin.partners.length ? '' : '<p class="empty">Партнёров пока нет. Назначьте роль «Партнёр» в разделе «Сотрудники».</p>'}</div>
    ${partnersAdmin.payouts.length ? `<div class="card" style="margin-top:16px"><h3>Последние выплаты</h3>${partnersAdmin.payouts.map(p => `<div class="list-item"><span class="grow">${date(p.created)} · ${esc(p.name || p.partner)} · ${esc(p.reference)}</span><strong>${money(p.amount, p.currency)}</strong></div>`).join('')}</div>` : ''}`;
}

/* ---------- Wiring ---------- */
const baseRefreshP = refresh, baseAdminP = adminView;
refresh = async function () {
  await baseRefreshP();
  const role = state?.user.role;
  if (page === 'partner' && role === 'partner') { partnerData = await api('partner'); render() }
  if (page === 'staff' && role === 'admin') { partnersAdmin = await api('partners'); render() }
};
adminView = function () { return baseAdminP() + partnersAdminBlock() };
window.partnerView = partnerView;

document.addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b || b.disabled) return;
  try {
    if (b.dataset.copy) {
      toast(await copyText(b.dataset.copy) ? 'Ссылка скопирована' : 'Не удалось скопировать автоматически — выделите ссылку вручную')
    }
    if (b.dataset.payout) {
      const [uid, cur, amount] = b.dataset.payout.split(':'), p = partnersAdmin.partners.find(x => x.uid === +uid);
      show(`<h2>Отметить выплату</h2><p>${esc(p.name || uid)} · <strong>${money(+amount, cur)}</strong></p>
        <p class="muted-block">${p.payout_details ? 'Способ получения: ' + esc(p.payout_details) : 'Партнёр не указал способ получения.'}</p>
        <p class="small muted">Сначала переведите деньги вне приложения. Здесь фиксируется уже сделанная выплата — отменить отметку нельзя.</p>
        <form id="payout-form"><input type="hidden" name="partner" value="${uid}"><input type="hidden" name="currency" value="${cur}"><input type="hidden" name="expected" value="${amount}">
        <label>Номер или описание перевода<input name="reference" maxlength="200" required placeholder="Например: перевод от 23.11, №…"></label>
        <button class="primary full">Подтвердить: выплачено ${money(+amount, cur)}</button>${errorBlock}</form>`);
    }
  } catch (err) { toast(err.message) }
});
document.addEventListener('submit', async e => {
  const f = e.target, id = f.getAttribute('id');
  if (!['payout-details-form', 'partner-terms-form', 'payout-form'].includes(id)) return;
  e.preventDefault(); const d = Object.fromEntries(new FormData(f)), btn = f.querySelector('button'); btn.disabled = true;
  try {
    if (id === 'payout-details-form') await api('partner', d);
    if (id === 'partner-terms-form') await api('partner-settings', { percent: Number(d.percent), hold_days: Number(d.hold_days) });
    if (id === 'payout-form') { await api('payout', { partner: +d.partner, currency: d.currency, expected: +d.expected, reference: d.reference }); modal.close() }
    await refresh(); toast(id === 'payout-form' ? 'Выплата отмечена. Партнёр получит уведомление.' : 'Сохранено');
  } catch (err) { const out = f.querySelector('.form-error'); if (out) out.textContent = err.message; else toast(err.message) }
  finally { btn.disabled = false }
});

// Clipboard API can hang without permission (some WebViews) — give it a moment, then fall back to a hidden field.
async function copyText(text) {
  try {
    if (navigator.clipboard) { await Promise.race([navigator.clipboard.writeText(text), new Promise((_, no) => setTimeout(no, 700))]); return true }
  } catch (e) {}
  const t = document.createElement('textarea'); t.value = text; t.setAttribute('readonly', ''); t.style.cssText = 'position:fixed;opacity:0';
  document.body.append(t); t.select(); let ok = false; try { ok = document.execCommand('copy') } catch (e) {} t.remove(); return ok;
}
