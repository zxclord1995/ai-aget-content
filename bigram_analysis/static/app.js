const $  = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => [...r.querySelectorAll(s)];
const escapeHtml = s => String(s).replace(/[&<>]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;' }[c]));

// ---------- история: удаление ----------
$$('.del').forEach(btn => btn.addEventListener('click', async () => {
  const proj = btn.dataset.project;
  if (!confirm(`Удалить «${proj}»? Папка со всеми файлами будет стёрта без возможности отмены.`)) return;
  const r = await fetch(`/api/p/${encodeURIComponent(proj)}/delete`, { method: 'POST' });
  if (r.ok) btn.closest('tr').remove();
  else alert('Не удалось удалить');
}));

// ---------- форма нового анализа ----------
const form = $('#analyze-form');
if (form) {
  $$('.drop').forEach(setupDrop);
  form.addEventListener('submit', onSubmit);
}

const EXTS = ['.html', '.htm', '.mhtml', '.mht'];
const okExt = n => EXTS.some(e => n.toLowerCase().endsWith(e));

function setupDrop(drop) {
  const input = drop.querySelector('input[type=file]');
  const list  = drop.querySelector('.files');
  const multi = drop.dataset.multi === '1';
  const dt    = new DataTransfer();   // накопитель файлов (input.files read-only напрямую)

  function render() {
    list.innerHTML = [...dt.files].map((f, i) =>
      `<li><span>${escapeHtml(f.name)}</span><button type="button" data-i="${i}">×</button></li>`).join('');
    list.querySelectorAll('button').forEach(b => b.addEventListener('click', e => {
      e.stopPropagation();
      const keep = [...dt.files].filter((_, i) => i !== +b.dataset.i);
      dt.items.clear(); keep.forEach(f => dt.items.add(f));
      input.files = dt.files; render();
    }));
    drop.classList.toggle('has', dt.files.length > 0);
  }

  function add(files) {
    for (const f of files) {
      if (!okExt(f.name)) continue;
      if (!multi) dt.items.clear();
      if ([...dt.files].some(x => x.name === f.name && x.size === f.size)) continue;
      dt.items.add(f);
      if (!multi) break;
    }
    input.files = dt.files;
    render();
  }

  drop.addEventListener('click', () => input.click());
  input.addEventListener('change', () => add(input.files));
  ['dragenter', 'dragover'].forEach(ev => drop.addEventListener(ev, e => {
    e.preventDefault(); drop.classList.add('over');
  }));
  ['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, e => {
    e.preventDefault(); drop.classList.remove('over');
  }));
  drop.addEventListener('drop', e => add(e.dataTransfer.files));
}

async function onSubmit(e) {
  e.preventDefault();
  const btn = $('#run-btn'), err = $('#form-err');
  err.textContent = '';
  const fd = new FormData(form);

  if (!fd.get('our') || !fd.get('our').name) { err.textContent = 'Загрузите нашу страницу'; return; }
  if (fd.getAll('competitor').filter(f => f.name).length === 0) { err.textContent = 'Загрузите конкурентов'; return; }

  btn.disabled = true; btn.textContent = 'Запуск…';
  $('#result-box').hidden = true;

  let r;
  try { r = await fetch('/api/analyze', { method: 'POST', body: fd }); }
  catch (_) { return resetBtn('Сеть недоступна'); }

  let j;
  try { j = await r.json(); } catch (_) { return resetBtn('Сервер вернул не-JSON (возможно, файл слишком большой)'); }
  if (!r.ok) return resetBtn(j.error || 'Ошибка запуска');

  showProgress();
  poll(j.job_id);

  function resetBtn(msg) {
    err.textContent = msg; btn.disabled = false; btn.textContent = 'Запустить';
  }
}

const STAGE = {
  queued: 'В очереди', extract: 'Извлечение и токенизация',
  aggregate: 'Агрегация', render: 'Сборка отчётов', done: 'Готово',
};
const stageLabel = s => STAGE[s] || s || '…';

function showProgress() { $('#progress-box').hidden = false; setBar(0, 'queued', ''); }

function setBar(pct, stage, detail) {
  $('#bar-fill').style.width = (pct || 0) + '%';
  $('#prog-pct').textContent = (pct || 0) + '%';
  $('#prog-stage').textContent = stageLabel(stage);
  $('#prog-detail').textContent = detail || '';
}

function poll(id) {
  const t = setInterval(async () => {
    let s;
    try { s = await (await fetch('/api/progress/' + id)).json(); }
    catch (_) { return; }  // временный сбой — следующий тик
    setBar(s.pct, s.stage, s.detail);
    if (s.status === 'done')  { clearInterval(t); showResult(s); }
    if (s.status === 'error') { clearInterval(t); showError(s); }
  }, 700);
}

function showResult(s) {
  $('#progress-box').hidden = true;
  $('#result-box').hidden = false;
  const res = s.result || {}, proj = s.project;
  $('#res-topic').textContent = res.topic || s.topic || proj;

  const parts = [];
  if (res.n_comp != null)      parts.push(`${res.n_comp} конкурентов`);
  if (res.gap_count != null)   parts.push(`точек роста: ${res.gap_count}`);
  if (res.coverage_pct != null) parts.push(`покрытие ${res.coverage_pct}%`);
  if (res.density_pct != null)  parts.push(`объём ${res.density_pct}%`);
  $('#res-stats').textContent = parts.join(' · ');

  $('#res-dash').href = `/p/${encodeURIComponent(proj)}/dashboard`;
  $('#res-xlsx').href = `/p/${encodeURIComponent(proj)}/xlsx`;
  const dump = $('#res-dump');
  if (res.dump) { dump.hidden = false; dump.href = `/p/${encodeURIComponent(proj)}/dump.zip`; }
  else dump.hidden = true;

  $('#res-pages').innerHTML = (res.pages || []).map(p => {
    const color = p.method === 'bs4_fallback' ? '#f85149'
                : p.method === 'custom_selector' ? '#3fb950' : 'var(--soft)';
    const link = p.dump_file
      ? `<a href="/p/${encodeURIComponent(proj)}/dump/${encodeURIComponent(p.dump_file)}" target="_blank">текст</a>`
      : '';
    const chars = (p.chars || 0).toLocaleString('ru-RU').replace(/,/g, ' ');
    return `<tr>
      <td>${p.type === 'our' ? '🟢 ' : ''}${escapeHtml(p.label)}</td>
      <td class="mono" style="color:${color}">${p.method || '—'}</td>
      <td class="right mono">${chars}</td>
      <td>${link}</td>
    </tr>`;
  }).join('');

  const btn = $('#run-btn'); btn.disabled = false; btn.textContent = 'Запустить ещё';
}

function showError(s) {
  $('#progress-box').hidden = true;
  $('#form-err').innerHTML = `<b>Ошибка:</b> ${escapeHtml(s.error || 'неизвестно')}`;
  const btn = $('#run-btn'); btn.disabled = false; btn.textContent = 'Запустить';
  console.error(s.tb || s.error);
}
