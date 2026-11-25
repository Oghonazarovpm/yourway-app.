'use strict';
/* Video reports to the trainer. Files go straight to the server; playback uses short-lived signed links. */
let videoMaterial = null, videoSent = null, uploadProgress = null;
const mb = n => (n / 1024 / 1024).toLocaleString('ru-RU', { maximumFractionDigits: 1 }) + ' МБ';
const videoStatus = v => v.deleted ? ['Удалено', ''] : v.status === 'reviewed' ? ['Тренер ответил', 'blue'] : ['Ждёт ответа', ''];

function videoView() {
  const max = boot.video_max_mb, keep = boot.video_retention_days;
  const mats = state.materials.filter(m => !m.locked);
  let top;
  if (videoSent) {
    top = `<article class="card video-sent"><img src="${sticker('dumbbells')}" alt="Качаю силу воли"><h2>Видео отправлено</h2>
      <p class="muted">Тренер посмотрит и ответит здесь же. Мы напишем в Telegram, когда придёт ответ.</p>
      <div class="button-pair"><button class="primary full" data-page="program">К тренировкам</button><button class="secondary full" data-video-again="1">Отправить ещё видео</button></div></article>`;
  } else if (!state.has_trainer) {
    top = '<div class="card empty"><h3>Тренер ещё не назначен</h3><p>Отправить видео можно будет, когда команда назначит вам тренера.</p></div>';
  } else {
    top = `<form class="card" id="video-form"><label>К какому занятию<select name="material_id"><option value="">Без привязки к занятию</option>
      ${mats.map(m => `<option value="${m.id}" ${videoMaterial === m.id ? 'selected' : ''}>День ${m.day} · ${esc(m.title)}</option>`).join('')}</select></label>
      <label>Видео (MP4, MOV или WebM, до ${max} МБ)<input name="file" type="file" accept="video/mp4,video/quicktime,video/webm" required></label>
      <label>Комментарий для тренера<textarea name="note" maxlength="1000" placeholder="Например: проверьте, пожалуйста, технику приседа"></textarea></label>
      <p class="small muted">Видео видите только вы и назначенный тренер. Администратор видит лишь факт отправки. Файл удаляется через ${keep} дн. после ответа тренера (или через ${keep * 2} дн., если ответа не было); удалить можно и раньше.</p>
      <button class="primary full">Отправить видео</button>${errorBlock}</form>`;
  }
  const list = state.videos || [];
  return head('Тренер / обратная связь', 'Видео тренеру', 'Покажите технику — тренер подскажет, что поправить.') + top +
    `<div class="section-head"><h2>Мои видео</h2></div><div class="stack">${list.map(v => {
      const [label, cls] = videoStatus(v);
      return `<article class="card video-item"><div class="row"><strong>${date(v.created)}${v.material ? ' · ' + esc(v.material) : ''}</strong><span class="tag ${cls}">${label}</span></div>
        ${v.note ? `<p class="small muted">${esc(v.note)}</p>` : ''}
        ${v.feedback ? `<div class="feedback"><p class="overline">Ответ тренера</p><p>${esc(v.feedback)}</p></div>` : ''}
        ${v.deleted ? '<p class="small muted">Файл удалён. Ответ тренера сохранён.</p>' : `<div class="booking-actions"><button class="secondary" data-video-watch="${v.id}">Смотреть</button><button class="text-btn" data-video-delete="${v.id}">Удалить</button><span class="small muted">${mb(v.size)}</span></div>`}</article>`;
    }).join('') || '<div class="card empty">Здесь появятся ваши видео и ответы тренера.</div>'}</div>`;
}

function trainerVideosBlock() {
  if (!staff || !['trainer', 'admin'].includes(state.user.role)) return '';
  const trainer = state.user.role === 'trainer', list = staff.videos || [];
  return `<div class="section-head"><h2>Видеоотчёты</h2><span class="tag">${list.filter(v => v.status !== 'reviewed').length} ждут ответа</span></div>
    <div class="card">${list.map(v => `<div class="list-item"><div class="grow"><strong>${esc(v.name)} · ${date(v.created)}</strong><p class="small muted">${v.material ? esc(v.material) + ' · ' : ''}${v.note ? esc(v.note.slice(0, 90)) : 'без комментария'}</p></div>
      <span class="tag ${v.status === 'reviewed' ? 'blue' : ''}">${v.status === 'reviewed' ? 'Ответ дан' : 'Ждёт ответа'}</span>${trainer ? `<button class="secondary" data-video-review="${v.id}">${v.status === 'reviewed' ? 'Открыть' : 'Смотреть и ответить'}</button>` : ''}</div>`).join('')
      || '<p class="muted">Видео от участниц пока нет.</p>'}${trainer ? '' : '<p class="small muted">Администратор видит только факт отправки; смотреть видео может назначенный тренер.</p>'}</div>`;
}

async function playerFor(id) {
  const { url } = await api(`video-reports/${id}/link`);
  return `<video class="report-video" controls preload="metadata" playsinline src="${esc(url)}"></video>`;
}

function uploadVideo(form) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest();
    x.open('POST', '/api/video-reports'); x.setRequestHeader('Authorization', 'Bearer ' + token);
    x.upload.onprogress = e => { if (e.lengthComputable) { uploadProgress = Math.round(e.loaded / e.total * 100); const bar = document.querySelector('.progress i'); if (bar) { bar.style.width = uploadProgress + '%'; bar.parentElement.nextElementSibling.textContent = `Загружается… ${uploadProgress}%` } } };
    x.onload = () => { let d = {}; try { d = JSON.parse(x.responseText) } catch { } x.status === 200 ? resolve(d) : reject(Error(d.error || 'Не удалось загрузить видео')) };
    x.onerror = () => reject(Error('Связь прервалась. Попробуйте ещё раз.'));
    x.send(new FormData(form));
  });
}

/* ---------- Wiring ---------- */
const baseAdminV = adminView, baseProfileV = profile, baseNavigateV = navigate, baseLoginV = login;
// The «sent» confirmation belongs to one visit of the page and one user: forget it on navigation and on sign-in.
navigate = async function (p) { if (p !== 'video') { videoSent = null; videoMaterial = null } return baseNavigateV(p) };
login = async function (data) { videoSent = null; videoMaterial = null; if (modal.open) modal.close(); return baseLoginV(data) };
adminView = function () { return baseAdminV() + trainerVideosBlock() };
profile = function () { return baseProfileV().replace('<div class="quick-links">', `<div class="quick-links"><button data-page="video">${icon('play')}Видео тренеру ${icon('arrow')}</button>`) };
window.videoView = videoView;

document.addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b || b.disabled) return;
  try {
    if (b.dataset.videoFor) { const m = +b.dataset.videoFor; videoSent = null; modal.close(); await navigate('video'); videoMaterial = m; return render() }
    if (b.dataset.videoAgain) { videoSent = null; return render() }
    if (b.dataset.videoWatch) { const p = await playerFor(+b.dataset.videoWatch); return show(`<h2>Моё видео</h2>${p}<p class="small muted">Ссылка на просмотр действует 10 минут.</p>`) }
    if (b.dataset.videoDelete) return show(`<h2>Удалить видео?</h2><p class="muted">Файл будет удалён без возможности восстановления. Ответ тренера, если он есть, сохранится.</p>
      <button class="primary full" data-video-delete-yes="${b.dataset.videoDelete}">Удалить видео</button><button class="secondary full" style="margin-top:10px" data-action="close">Оставить</button>`);
    if (b.dataset.videoDeleteYes) { await api('video-delete', { id: +b.dataset.videoDeleteYes }); modal.close(); await refresh(); return toast('Видео удалено') }
    if (b.dataset.videoReview) {
      const v = staff.videos.find(x => x.id === +b.dataset.videoReview), p = await playerFor(v.id);
      return show(`<h2>${esc(v.name)}</h2><p class="muted small">${date(v.created)}${v.material ? ' · ' + esc(v.material) : ''}</p>${p}
        ${v.note ? `<p class="muted-block">${esc(v.note)}</p>` : ''}<form id="video-review-form"><input type="hidden" name="id" value="${v.id}">
        <label>Ответ участнице<textarea name="feedback" maxlength="2000" required placeholder="Что получается хорошо и что поправить">${esc(v.feedback || '')}</textarea></label>
        <button class="primary full">${v.status === 'reviewed' ? 'Обновить ответ' : 'Отправить ответ'}</button>${errorBlock}</form>`);
    }
  } catch (err) { toast(err.message) }
});
document.addEventListener('submit', async e => {
  const f = e.target, id = f.getAttribute('id');
  if (!['video-form', 'video-review-form'].includes(id)) return;
  e.preventDefault(); const out = f.querySelector('.form-error');
  try {
    if (id === 'video-form') {
      const file = f.querySelector('[type=file]').files[0];
      if (!file) throw Error('Выберите видео');
      if (file.size > boot.video_max_mb * 1024 * 1024) throw Error(`Видео должно быть не больше ${boot.video_max_mb} МБ`);
      uploadProgress = 0; const btn = f.querySelector('button.primary'); btn.disabled = true; out.textContent = '';
      btn.insertAdjacentHTML('beforebegin', '<div class="progress" role="progressbar" aria-label="Загрузка видео"><i style="width:0%"></i></div><p class="small muted">Загружается… 0%</p>');
      try { videoSent = await uploadVideo(f) }
      finally { uploadProgress = null; btn.disabled = false; f.querySelectorAll('.progress, .progress + p').forEach(n => n.remove()) }
      videoMaterial = null; await refresh(); return toast('Видео отправлено тренеру');
    }
    const d = Object.fromEntries(new FormData(f));
    await api('video-review', { id: +d.id, feedback: d.feedback }); modal.close(); await refresh(); toast('Ответ отправлен участнице');
  } catch (err) { if (out) out.textContent = err.message; else toast(err.message) }
});
