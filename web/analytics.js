'use strict';
/* Lesson video player with view tracking, admin upload, and view analytics for admin/trainer.
   Watching is not completion: the «Выполнила» mark stays the member's own action. */
let viewStats = null, openedStat = null, tracker = null;
const mmss = s => { s = Math.max(0, Math.round(s)); const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), x = String(s % 60).padStart(2, '0'); return h ? `${h}:${String(m).padStart(2, '0')}:${x}` : `${m}:${x}` };

/* ---------- Player + tracker ---------- */
function startTracker(video, mid, track) {
  stopTracker();
  if (!track) return;
  const t = { mid, session: (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2)).slice(0, 64), ivs: [], last: null, pauses: 0, seeks: 0, rateChanges: 0, video };
  const send = (ended = false, keepalive = false) => {
    if (!t.ivs.length && !t.pauses && !t.seeks && !t.rateChanges && !ended) return;
    const body = JSON.stringify({ material_id: mid, session: t.session, intervals: t.ivs, position: video.currentTime || 0, pauses: t.pauses, seeks: t.seeks, rate_changes: t.rateChanges, rate: video.playbackRate || 1, ended });
    t.ivs = []; t.pauses = t.seeks = t.rateChanges = 0;
    fetch('/api/watch', { method: 'POST', keepalive, headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ' + token }, body }).catch(() => {});
  };
  t.on = {
    timeupdate: () => { if (video.paused || video.seeking) return; const now = video.currentTime; if (t.last !== null && now > t.last && now - t.last <= 2.5 * (video.playbackRate || 1)) { const p = t.ivs.at(-1); if (p && Math.abs(p[1] - t.last) < .01) p[1] = now; else t.ivs.push([t.last, now]) } t.last = now },
    play: () => { t.last = video.currentTime },
    pause: () => { if (!video.ended) t.pauses++; t.last = null; send() },
    seeking: () => { t.seeks++; t.last = null },
    seeked: () => { t.last = video.paused ? null : video.currentTime },
    ratechange: () => { t.rateChanges++ },
    ended: () => { t.last = null; send(true) },
  };
  for (const [ev, fn] of Object.entries(t.on)) video.addEventListener(ev, fn);
  t.timer = setInterval(() => send(), 15000);
  t.flush = keep => send(false, keep);
  tracker = t;
}
function stopTracker() {
  if (!tracker) return;
  tracker.flush(true); clearInterval(tracker.timer);
  for (const [ev, fn] of Object.entries(tracker.on)) tracker.video.removeEventListener(ev, fn);
  tracker = null;
}
async function mountPlayer(m) {
  const box = modal.querySelector('.material-preview'); if (!box) return;
  const link = await api(`materials/${m.id}/video-link`);
  box.outerHTML = `<div class="lesson-player"><video class="report-video" controls playsinline preload="metadata" controlslist="nodownload" disablepictureinpicture src="${esc(link.url)}"></video>
    <p class="small muted">${link.resume_at ? `Продолжаем с ${mmss(link.resume_at)}. ` : ''}${m.watch ? `Просмотрено ${m.watch.percent}%. ` : ''}Просмотр не отмечает занятие выполненным — это делаете вы.</p></div>`;
  modal.querySelectorAll('p.small').forEach(p => { if (p.textContent.trim() === 'Видео или аудио пока не прикреплено.') p.remove() });  // a video is attached now
  const v = modal.querySelector('.lesson-player video');
  v.addEventListener('contextmenu', e => e.preventDefault());
  if (link.resume_at) v.addEventListener('loadedmetadata', () => { v.currentTime = link.resume_at }, { once: true });
  // The link lives 15 minutes. A long lesson or a seek after that gets a fresh link and continues from the same second;
  // if access has ended in the meantime, the server refuses and the member sees why.
  let renewing = false;
  v.addEventListener('error', async () => {
    if (renewing || !modal.open) return;
    renewing = true;
    const at = v.currentTime, wasPlaying = !v.paused || v.ended === false;
    try {
      const fresh = await api(`materials/${m.id}/video-link`);
      v.src = fresh.url;
      v.addEventListener('loadedmetadata', () => { v.currentTime = at; if (wasPlaying) v.play().catch(() => {}) }, { once: true });
    } catch (err) {
      v.insertAdjacentHTML('afterend', `<p class="form-error" role="alert">${esc(err.message || 'Видео недоступно')}</p>`);
    } finally { setTimeout(() => { renewing = false }, 5000) }
  });
  startTracker(v, m.id, link.track);
}
modal.addEventListener('close', () => stopTracker());
addEventListener('pagehide', () => stopTracker());

/* ---------- Admin: video for a lesson ---------- */
const baseMaterialForm = materialForm;
materialForm = function (m = {}) {
  baseMaterialForm(m);
  if (!m.id) { modal.querySelector('#material-form').insertAdjacentHTML('afterend', '<p class="small muted" style="margin-top:12px">Видео можно прикрепить после сохранения занятия.</p>'); return }
  modal.querySelector('#material-form').insertAdjacentHTML('afterend', `<form id="lesson-video-form" class="lesson-video-admin"><input type="hidden" name="material_id" value="${m.id}"><h3>Видео занятия</h3>
    <p class="small muted">${m.has_video ? `Загружено: ${mmss(m.video_duration)} · ${(m.video_size / 1048576).toFixed(1).replace('.', ',')} МБ. Новый файл заменит текущий.` : 'Видео хранится на сервере проекта и открывается участницам по временной ссылке, без кнопки скачивания. Так собирается аналитика просмотра. Внешняя ссылка выше аналитику не даёт.'}</p>
    <label>Файл MP4, MOV или WebM<input name="file" type="file" accept="video/mp4,video/quicktime,video/webm" required></label>
    <button class="secondary full">${m.has_video ? 'Заменить видео' : 'Загрузить видео'}</button>${m.has_video ? `<button type="button" class="text-btn danger full" data-lesson-video-delete="${m.id}">Убрать видео</button>` : ''}${errorBlock}</form>`);
};
function fileDuration(file) {
  return new Promise((ok, bad) => { const v = document.createElement('video'), u = URL.createObjectURL(file); v.preload = 'metadata';
    v.onloadedmetadata = () => { URL.revokeObjectURL(u); isFinite(v.duration) ? ok(v.duration) : bad(Error('Не удалось определить длительность видео')) };
    v.onerror = () => { URL.revokeObjectURL(u); bad(Error('Браузер не может прочитать это видео')) }; v.src = u });
}

/* ---------- Analytics view ---------- */
function analyticsBlock() {
  if (!['admin', 'trainer'].includes(state.user.role) || !staff) return '';
  if (!viewStats) return '<div class="section-head"><h2>Аналитика просмотра</h2></div><p class="empty">Загрузка…</p>';
  const list = viewStats.materials;
  return `<div class="section-head"><h2>Аналитика просмотра</h2><span class="tag">${state.user.role === 'trainer' ? 'ваши участницы' : 'все участницы'}: ${viewStats.members_total}</span></div>
    <p class="small muted">Считается только для видео, загруженных в приложение. «Просмотрено» — доля уникально просмотренного времени (повторы не увеличивают процент). Просмотр ≠ выполнение: отметку «Выполнила» участница ставит сама.</p>
    ${list.map(a => `<article class="card view-card"><div class="row"><strong>День ${a.day} · ${esc(a.title)}</strong><span class="small muted">${mmss(a.duration)}${a.has_file ? '' : ' · видео убрано'}</span></div>
      <div class="view-stats"><div><b>${a.viewers}</b><small>смотрели</small></div><div><b>${a.avg_percent}%</b><small>в среднем</small></div><div><b>${a.completed}</b><small>досмотрели</small></div>
      <div><b>${String(a.avg_pauses).replace('.', ',')}</b><small>пауз в среднем</small></div><div><b>${a.rewatched}</b><small>возвращались</small></div><div><b>${a.faster}</b><small>ускоряли</small></div></div>
      ${a.viewers ? `<div class="retention" role="img" aria-label="Удержание: от ${a.retention[0]}% в начале до ${a.retention.at(-1)}% в конце">${a.retention.map((p, i) => `<i style="height:${Math.max(3, p)}%" title="${mmss(i * a.duration / 20)}: ${p}%"></i>`).join('')}</div>
        <div class="retention-axis"><span>0:00</span><span>где смотрят и где уходят</span><span>${mmss(a.duration)}</span></div>
        <button class="text-btn" data-view-open="${a.id}">${openedStat === a.id ? 'Скрыть участниц' : 'По участницам →'}</button>
        ${openedStat === a.id ? `<div class="table-wrap"><table><thead><tr><th>Участница</th><th>Просмотрено</th><th>Детали</th></tr></thead><tbody>${a.members.map(m => `<tr><td><strong>${esc(m.name)}</strong><small>${date(m.last_viewed)}</small></td>
          <td>${m.percent}%${m.completed ? ' · досмотрела' : ''}<small>${m.marked_done ? 'отметила «Выполнила»' : 'без отметки'}</small></td><td><small>сессий ${m.sessions} · пауз ${m.pauses} · перемоток ${m.seeks} · до ×${String(m.max_rate).replace('.', ',')}</small></td></tr>`).join('')}</tbody></table></div>` : ''}`
      : '<p class="small muted">Пока никто не смотрел.</p>'}</article>`).join('') || '<div class="card empty">Видео в приложении ещё не загружены. Прикрепите видео к занятию в разделе «Материалы программы».</div>'}`;
}

const baseAdminA = adminView, baseRefreshA = refresh;
adminView = function () { return baseAdminA() + analyticsBlock() };
refresh = async function () { await baseRefreshA(); if (page === 'staff' && ['admin', 'trainer'].includes(state?.user.role)) { viewStats = await api('analytics'); render() } };

document.addEventListener('click', async e => {
  const b = e.target.closest('button'); if (!b || b.disabled) return;
  try {
    if (b.dataset.material) { const m = state.materials.find(v => v.id === +b.dataset.material); if (m && !m.locked && m.has_video) await mountPlayer(m); return }
    if (b.dataset.viewOpen) { openedStat = openedStat === +b.dataset.viewOpen ? null : +b.dataset.viewOpen; return render() }
    if (b.dataset.lessonVideoDelete) { await api('lesson-video-delete', { material_id: +b.dataset.lessonVideoDelete }); modal.close(); await refresh(); return toast('Видео убрано. Собранная аналитика сохранена.') }
  } catch (err) { toast(err.message) }
});
document.addEventListener('submit', async e => {
  const f = e.target; if (f.getAttribute('id') !== 'lesson-video-form') return;
  e.preventDefault(); const btn = f.querySelector('button.secondary'), out = f.querySelector('.form-error'); out.textContent = '';
  const file = f.querySelector('[type=file]').files[0];
  try {
    if (!file) throw Error('Выберите видео');
    const duration = await fileDuration(file); btn.disabled = true;
    btn.insertAdjacentHTML('beforebegin', '<div class="progress" role="progressbar" aria-label="Загрузка видео"><i style="width:0%"></i></div><p class="small muted">Загружается… 0%</p>');
    const fd = new FormData(); fd.append('material_id', f.querySelector('[name=material_id]').value); fd.append('duration', String(duration)); fd.append('file', file);
    await new Promise((ok, bad) => { const x = new XMLHttpRequest(); x.open('POST', '/api/lesson-video'); x.setRequestHeader('Authorization', 'Bearer ' + token);
      x.upload.onprogress = ev => { if (ev.lengthComputable) { const p = Math.round(ev.loaded / ev.total * 100), bar = f.querySelector('.progress i'); if (bar) { bar.style.width = p + '%'; bar.parentElement.nextElementSibling.textContent = `Загружается… ${p}%` } } };
      x.onload = () => { let d = {}; try { d = JSON.parse(x.responseText) } catch { } x.status === 200 ? ok() : bad(Error(d.error || 'Не удалось загрузить видео')) };
      x.onerror = () => bad(Error('Связь прервалась. Попробуйте ещё раз.')); x.send(fd) });
    modal.close(); await refresh(); toast('Видео занятия загружено');
  } catch (err) { out.textContent = err.message } finally { btn.disabled = false; f.querySelectorAll('.progress, .progress + p').forEach(n => n.remove()) }
});
