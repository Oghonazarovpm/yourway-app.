'use strict';
/* Editable questionnaire (intake) and wellbeing survey (checkin): member forms, admin editor, staff view of answers. */
let questionBank = null, editorForm = 'intake';
const KIND_LABEL = { text: 'Короткий ответ', textarea: 'Развёрнутый ответ', number: 'Число', choice: 'Один вариант', multi: 'Несколько вариантов', yesno: 'Да / нет' };
const FORM_LABEL = { intake: 'Анкета', checkin: 'Самочувствие' };
const shown = v => Array.isArray(v) ? v.join(', ') : typeof v === 'number' ? String(v).replace('.', ',') : String(v ?? '');
const asked = l => /[?:!.]$/.test(l) ? l : l + ':';  // «Сколько дней?» without an extra colon

function questionField(q, value, disabled = false) {
  const n = `q${q.id}`, req = q.required ? ' required' : '', dis = disabled ? ' disabled' : '';
  const title = `${esc(q.label)}${q.required ? ' <span class="req" aria-label="обязательно">*</span>' : ''}`;
  const hint = q.help ? `<small class="hint">${esc(q.help)}</small>` : '';
  if (['choice', 'multi', 'yesno'].includes(q.kind)) {
    const opts = q.kind === 'yesno' ? ['Да', 'Нет'] : q.options, type = q.kind === 'multi' ? 'checkbox' : 'radio';
    const on = o => q.kind === 'multi' ? (value || []).includes(o) : value === o;
    return `<fieldset class="q-field" data-q="${q.id}"><legend>${title}</legend>${hint}<div class="q-options">${opts.map(o =>
      `<label class="q-option"><input type="${type}" name="${n}" value="${esc(o)}" ${on(o) ? 'checked' : ''}${type === 'radio' ? req : ''}${dis}><span>${esc(o)}</span></label>`).join('')}</div></fieldset>`;
  }
  const v = value ?? '';
  const input = q.kind === 'textarea' ? `<textarea name="${n}" maxlength="2000"${req}${dis}>${esc(v)}</textarea>`
    : q.kind === 'number' ? `<input name="${n}" type="number" step="any" inputmode="decimal" ${q.min != null ? `min="${q.min}"` : ''} ${q.max != null ? `max="${q.max}"` : ''} value="${esc(v)}"${req}${dis}>`
    : `<input name="${n}" maxlength="200" value="${esc(v)}"${req}${dis}>`;
  return `<label class="q-field" data-q="${q.id}"><span>${title}</span>${hint}${input}</label>`;
}
function collectAnswers(form, qs) {
  const fd = new FormData(form), out = {};
  for (const q of qs) {
    const n = `q${q.id}`;
    if (q.kind === 'multi') out[q.id] = fd.getAll(n);
    else { const v = fd.get(n); out[q.id] = v === null ? '' : q.kind === 'number' && v !== '' ? Number(v) : String(v) }
  }
  return out;
}
const formQuestions = f => (state.questions || []).filter(q => q.form === f);

/* ---------- Member forms ---------- */
profileForm = function () {
  const u = state.user, qs = formQuestions('intake');
  show(`<h2>Моя анкета</h2><p class="muted small">Ответы помогут подобрать ритм занятий. Поля со звёздочкой обязательны.</p><form id="intake-form">
    <label>Имя<input name="name" maxlength="80" value="${esc(u.name)}" required></label>
    <label>Цель<textarea name="goal" maxlength="500" required>${esc(u.goal)}</textarea></label>
    <div class="forms"><label>Стартовый вес, кг<input name="start_weight" type="number" min="20" max="400" step="0.1" value="${u.start_weight || ''}" required></label>
    <label>Рост, см<input name="height" type="number" min="100" max="240" value="${u.account.height || ''}" required></label></div>
    ${qs.map(q => questionField(q, state.answers?.[q.id])).join('')}
    <label class="check"><input name="reminders" type="checkbox" ${u.reminders ? 'checked' : ''}>Получать напоминания от бота</label>
    <div class="muted-block small" style="margin-top:18px">${esc(boot.demo ? 'Тестовые данные сохраняются в отдельной локальной базе. Не вводите реальные сведения о здоровье.' : boot.privacy || 'Политика обработки данных ещё не настроена организатором.')}</div>
    <label class="check"><input name="consent" type="checkbox" required ${u.account.consent ? 'checked' : ''}>Согласна с условиями обработки моих данных</label>
    <button class="primary full" ${!boot.ready ? 'disabled' : ''}>Сохранить анкету</button>${errorBlock}</form>`);
};
function checkinForm() {
  const qs = formQuestions('checkin'), scale = n => [1, 2, 3, 4, 5].map(v => `<option value="${v}" ${v === 3 ? 'selected' : ''}>${v} из 5</option>`).join('');
  show(`<h2>Как ты себя чувствуешь?</h2><form id="survey-form"><div class="forms"><label>Энергия<select name="energy">${scale()}</select></label><label>Настроение<select name="mood">${scale()}</select></label></div>
    ${qs.map(q => questionField(q)).join('')}<label>Что хочется отметить?<textarea name="note" maxlength="500"></textarea></label>
    <button class="primary full">Сохранить ответ</button>${errorBlock}</form>`);
}
window.checkinForm = checkinForm;

/* ---------- Admin editor ---------- */
function editorBlock() {
  if (state.user.role !== 'admin') return '';
  if (!questionBank) return '<div class="section-head"><h2>Анкета и опросы</h2></div><p class="empty">Загрузка…</p>';
  const list = questionBank.filter(q => q.form === editorForm), active = list.filter(q => q.active), archived = list.filter(q => !q.active);
  const row = (q, i) => `<div class="q-row ${q.active ? '' : 'archived'}"><div class="grow"><strong>${esc(q.label)}</strong>
      <p class="small muted">${KIND_LABEL[q.kind]}${q.required ? ' · обязательный' : ''}${q.options.length ? ' · ' + esc(q.options.join(' / ')) : ''}${q.kind === 'number' && (q.min != null || q.max != null) ? ` · ${q.min ?? '…'}–${q.max ?? '…'}` : ''} · ответов: ${q.answered}</p></div>
    <div class="q-actions">${q.active ? `<button class="icon-btn" data-q-move="${q.id}:up" aria-label="Выше" ${i === 0 ? 'disabled' : ''}>↑</button><button class="icon-btn" data-q-move="${q.id}:down" aria-label="Ниже" ${i === active.length - 1 ? 'disabled' : ''}>↓</button>
      <button class="text-btn" data-q-edit="${q.id}">Изменить</button><button class="text-btn" data-q-act="${q.id}:archive">В архив</button>`
      : `<button class="text-btn" data-q-act="${q.id}:restore">Вернуть</button>`}${q.answered ? '' : `<button class="text-btn danger" data-q-act="${q.id}:delete">Удалить</button>`}</div></div>`;
  return `<div class="section-head"><h2>Анкета и опросы</h2><button class="secondary" data-q-new="1">＋ Вопрос</button></div>
    <div class="card"><div class="chip-row" style="margin-top:0">${Object.entries(FORM_LABEL).map(([k, l]) => `<button class="chip ${editorForm === k ? 'selected' : ''}" data-q-form="${k}" aria-pressed="${editorForm === k}">${l}</button>`).join('')}
      <button class="text-btn" data-q-preview="1">Как видит участница →</button></div>
    <p class="small muted">${editorForm === 'intake' ? 'Имя, цель, вес, рост и согласие всегда есть в анкете — ниже дополнительные вопросы.' : 'Энергия, настроение и заметка всегда есть в опросе — ниже дополнительные вопросы.'}
      Изменение текста не меняет уже сохранённые ответы. Вопрос с ответами нельзя удалить — уберите его в архив.</p>
    ${active.map(row).join('') || '<p class="muted">Дополнительных вопросов пока нет.</p>'}
    ${archived.length ? `<details class="q-archive"><summary>Архив (${archived.length})</summary>${archived.map(row).join('')}</details>` : ''}</div>`;
}
function questionEditor(q = { form: editorForm, kind: 'choice', options: [], required: 0 }) {
  show(`<h2>${q.id ? 'Изменить вопрос' : 'Новый вопрос'}</h2><form id="question-form"><input type="hidden" name="id" value="${q.id || ''}">
    <div class="forms"><label>Форма<select name="form">${Object.entries(FORM_LABEL).map(([k, l]) => `<option value="${k}" ${q.form === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label>
    <label>Тип<select name="kind" id="q-kind">${Object.entries(KIND_LABEL).map(([k, l]) => `<option value="${k}" ${q.kind === k ? 'selected' : ''}>${l}</option>`).join('')}</select></label></div>
    ${q.answered ? '<p class="small muted">На вопрос уже отвечали: форму и тип изменить нельзя.</p>' : ''}
    <label>Вопрос<input name="label" maxlength="200" value="${esc(q.label || '')}" required></label>
    <label>Подсказка<input name="help" maxlength="300" value="${esc(q.help || '')}" placeholder="Необязательно"></label>
    <label class="q-opts">Варианты ответа — каждый с новой строки<textarea name="options" rows="5">${esc(q.options.join('\n'))}</textarea></label>
    <div class="forms q-range"><label>Минимум<input name="min" type="number" step="any" value="${q.min ?? ''}"></label><label>Максимум<input name="max" type="number" step="any" value="${q.max ?? ''}"></label></div>
    <label class="check"><input name="required" type="checkbox" ${q.required ? 'checked' : ''}>Обязательный вопрос</label>
    <button class="primary full">Сохранить вопрос</button>${errorBlock}</form>`);
  syncKind();
}
function syncKind() {
  const k = document.getElementById('q-kind')?.value; if (!k) return;
  modal.querySelector('.q-opts').hidden = !['choice', 'multi'].includes(k);
  modal.querySelector('.q-range').hidden = k !== 'number';
}

/* ---------- Staff: answers inside the member card ---------- */
const baseMemberDialog = memberDialog;
memberDialog = function (uid) {
  baseMemberDialog(uid);
  const u = staff.members.find(v => v.id === uid), box = modal.querySelector('.staff-profile'); if (!u || !box) return;
  const list = (u.answers || []).map(a => `<p class="small"><span class="muted">${esc(asked(a.label))}</span> ${esc(shown(a.value)) || '—'}</p>`).join('');
  const c = u.last_checkin;
  box.insertAdjacentHTML('beforeend', `<strong style="display:block;margin-top:14px">Анкета</strong>${list || '<p class="small muted">Дополнительных ответов нет.</p>'}
    ${c ? `<strong style="display:block;margin-top:14px">Самочувствие · ${date(c.created)}</strong><p class="small">Энергия ${c.energy}/5 · настроение ${c.mood}/5${c.note ? ' · ' + esc(c.note) : ''}</p>${c.answers.map(a => `<p class="small"><span class="muted">${esc(asked(a.label))}</span> ${esc(shown(a.value))}</p>`).join('')}` : ''}`);
};

/* ---------- Wiring ---------- */
const baseAdminF = adminView, baseRefreshF = refresh;
adminView = function () { return baseAdminF() + editorBlock() };
refresh = async function () { await baseRefreshF(); if (page === 'staff' && state?.user.role === 'admin') { questionBank = (await api('questions')).questions; render() } };

document.addEventListener('change', e => { if (e.target.id === 'q-kind') syncKind() });
document.addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b || b.disabled) return;
  try {
    if (b.dataset.qForm) { editorForm = b.dataset.qForm; return render() }
    if (b.dataset.qNew) return questionEditor();
    if (b.dataset.qEdit) return questionEditor(questionBank.find(q => q.id === +b.dataset.qEdit));
    if (b.dataset.qPreview) {
      const qs = questionBank.filter(q => q.form === editorForm && q.active);
      return show(`<h2>${FORM_LABEL[editorForm]} · предпросмотр</h2><p class="small muted">Так дополнительные вопросы видит участница (после постоянных полей).</p>${qs.map(q => questionField(q, undefined, true)).join('') || '<p class="muted">Дополнительных вопросов нет.</p>'}`);
    }
    if (b.dataset.qMove || b.dataset.qAct) {
      const [id, action] = (b.dataset.qMove || b.dataset.qAct).split(':');
      if (action === 'delete' && !b.dataset.confirmed) return show(`<h2>Удалить вопрос?</h2><p class="muted">На него ещё никто не отвечал. Удаление нельзя отменить.</p>
        <button class="primary full" data-q-act="${id}:delete" data-confirmed="1">Удалить вопрос</button><button class="secondary full" style="margin-top:10px" data-action="close">Оставить</button>`);
      await api('questions', { action, id: +id }); if (modal.open) modal.close(); await refresh();
      return toast({ up: 'Порядок изменён', down: 'Порядок изменён', archive: 'Вопрос в архиве. Ответы сохранены.', restore: 'Вопрос снова в форме', delete: 'Вопрос удалён' }[action]);
    }
  } catch (err) { toast(err.message) }
});
document.addEventListener('submit', async e => {
  const f = e.target, id = f.getAttribute('id');
  if (!['intake-form', 'survey-form', 'question-form'].includes(id)) return;
  e.preventDefault(); const d = Object.fromEntries(new FormData(f)), btn = f.querySelector('button.primary'), out = f.querySelector('.form-error');
  btn.disabled = true; out.textContent = '';
  try {
    if (id === 'intake-form') await api('profile', { name: d.name, goal: d.goal, start_weight: d.start_weight, height: d.height, reminders: !!d.reminders, consent: !!d.consent, answers: collectAnswers(f, formQuestions('intake')) });
    if (id === 'survey-form') await api('checkin', { energy: d.energy, mood: d.mood, note: d.note, answers: collectAnswers(f, formQuestions('checkin')) });
    if (id === 'question-form') {
      const payload = { action: 'save', form: d.form, kind: d.kind, label: d.label, help: d.help, required: !!d.required, options: (d.options || '').split('\n').map(s => s.trim()).filter(Boolean), min: d.min, max: d.max };
      if (d.id) payload.id = +d.id;
      await api('questions', payload); editorForm = d.form;
    }
    modal.close(); await refresh(); toast(id === 'question-form' ? 'Вопрос сохранён' : 'Сохранено');
  } catch (err) { out.textContent = err.message } finally { btn.disabled = false }
});
