'use strict';

// ── Utilities ──────────────────────────────────────────────────────────────

function esc(str) {
  return String(str)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;')
    .replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function sanitizeTag(raw) {
  return raw.trim().replace(/[^a-zA-Z0-9_-]/g, '').toLowerCase();
}

// ── Sidebar tag list ───────────────────────────────────────────────────────

function renderSidebarTags(tags) {
  const list  = document.getElementById('sidebar-tags-list');
  const label = document.getElementById('sidebar-tags-label');
  if (!list) return;

  const real = tags.filter(t => t.name !== 'all');
  if (!real.length) return;

  label.style.display = '';
  list.innerHTML = [
    // "All" shortcut first
    `<a href="/?rank=tags&tags=all" class="sidebar-tag-row is-all">
       <span class="sidebar-tag-name">all tags</span>
     </a>`,
    ...real.map(t => `
      <a href="/?rank=tags&tags=${encodeURIComponent(t.name)}"
         class="sidebar-tag-row" id="sidebar-tag-${esc(t.name)}" data-tag="${esc(t.name)}">
        <span class="sidebar-tag-name">${esc(t.name)}</span>
        <span class="sidebar-tag-n">${t.n}</span>
        <button class="sidebar-tag-del" type="button"
                data-tag="${esc(t.name)}"
                onclick="deleteSidebarTag(event,'${esc(t.name)}')"
                title="Delete tag">×</button>
      </a>`)
  ].join('');
}

async function deleteSidebarTag(e, tag) {
  e.preventDefault();
  e.stopPropagation();
  if (!confirm(`Delete tag "${tag}"? This removes it from all papers.`)) return;
  const res = await fetch(`/del/${encodeURIComponent(tag)}`);
  const txt = await res.text();
  if (txt.startsWith('ok')) {
    document.getElementById(`sidebar-tag-${tag}`)?.remove();
    document.querySelectorAll(`.utag[data-tag="${tag}"]`).forEach(el => el.remove());
  } else {
    alert(txt);
  }
}

// ── SVM / classifier word panel ───────────────────────────────────────────

function renderWeightsPanel() {
  const el = document.getElementById('svm-section');
  if (!el || !WORDS.length) return;

  const pos = WORDS.filter(w => w.weight > 0);
  const neg = WORDS.filter(w => w.weight <= 0);
  const chips = (words, cls) => words.map(w =>
    `<span class="word-chip ${cls}" title="${w.weight.toFixed(4)}">${esc(w.word)}</span>`
  ).join('');

  el.innerHTML = `
    <div class="weights-header">
      <span class="weights-title">Classifier weights</span>
      <button class="toggle-btn" type="button" onclick="toggleWeights(this)">hide</button>
    </div>
    <p class="weights-desc">${esc(WORDS_DESC)}</p>
    <div class="weights-chips">${chips(pos,'pos')}${chips(neg,'neg')}</div>
  `;
  el.style.display = 'block';
}

function toggleWeights(btn) {
  const panel = document.getElementById('svm-section');
  if (!panel) return;
  const open = btn.textContent === 'hide';
  panel.style.display = open ? 'none' : 'block';
  btn.textContent = open ? 'show' : 'hide';
}

// ── Paper cards ───────────────────────────────────────────────────────────

function renderCard(p) {
  const arxivUrl  = `https://arxiv.org/abs/${esc(p.id)}`;
  const similarUrl = `/?rank=pid&pid=${esc(p.id)}`;
  const inspectUrl = `/inspect?pid=${esc(p.id)}`;

  const scoreBadge = p.weight !== 0
    ? `<span class="score-badge">${p.weight.toFixed(2)}</span>`
    : '';

  const utagsHtml = p.utags.map(t => `
    <span class="utag" data-pid="${esc(p.id)}" data-tag="${esc(t)}">
      <a href="/?rank=tags&tags=${encodeURIComponent(t)}">${esc(t)}</a>
      ${CURRENT_USER
        ? `<button class="utag-remove" data-pid="${esc(p.id)}" data-tag="${esc(t)}" aria-label="remove">×</button>`
        : ''}
    </span>`).join('');

  const addHtml = CURRENT_USER ? `
    <button class="tag-add-btn" data-pid="${esc(p.id)}" aria-label="add tag">+ tag</button>
    <input type="text" class="tag-add-input" data-pid="${esc(p.id)}"
           placeholder="tag name…" style="display:none" autocomplete="off">` : '';

  const thumb = p.thumb_url
    ? `<img class="paper-thumb" src="${esc(p.thumb_url)}" alt="" loading="lazy">`
    : '';

  return `
    <article class="paper-card" data-pid="${esc(p.id)}">
      <div class="paper-card-top">
        <h2 class="paper-title">
          <a href="${arxivUrl}" target="_blank" rel="noopener">${esc(p.title)}</a>
        </h2>
        ${scoreBadge}
      </div>
      <div class="paper-meta">
        <span class="paper-authors">${esc(p.authors)}</span>
        <span class="meta-dot">·</span>
        <span class="paper-date">${esc(p.time)}</span>
        <span class="meta-dot">·</span>
        <span>${esc(p.tags)}</span>
      </div>
      <p class="paper-abstract" title="Click to expand">${esc(p.summary)}</p>
      ${thumb}
      <div class="paper-footer">
        <div class="paper-utags" data-pid="${esc(p.id)}">${utagsHtml}${addHtml}</div>
        <div class="paper-actions">
          <a href="${similarUrl}" class="paper-action">similar</a>
          <a href="${inspectUrl}" class="paper-action">inspect</a>
          <button class="paper-action dl-btn" data-pid="${esc(p.id)}"
                  onclick="downloadMd(this)" title="Download LaTeX source as Markdown">↓ md</button>
        </div>
      </div>
    </article>`;
}

function renderPaperList(papers) {
  const el = document.getElementById('paper-list');
  el.innerHTML = papers.length
    ? papers.map(renderCard).join('')
    : '<div style="padding:32px;text-align:center;color:var(--text-3);font-size:13px;">No papers found.</div>';
}

// ── Abstract expand on click ───────────────────────────────────────────────

document.getElementById('paper-list').addEventListener('click', e => {
  if (e.target.matches('.paper-abstract')) {
    e.target.classList.toggle('expanded');
    return;
  }
  if (e.target.matches('.utag-remove')) { handleRemove(e.target); return; }
  if (e.target.matches('.tag-add-btn')) { handleAddOpen(e.target); return; }
});

document.getElementById('paper-list').addEventListener('keydown', e => {
  if (!e.target.matches('.tag-add-input')) return;
  if (e.key === 'Enter')  handleAddConfirm(e.target);
  if (e.key === 'Escape') closeAddInput(e.target);
});

document.getElementById('paper-list').addEventListener('blur', e => {
  if (e.target.matches('.tag-add-input'))
    setTimeout(() => closeAddInput(e.target), 150);
}, true);

// ── Tag add / remove ───────────────────────────────────────────────────────

async function handleRemove(btn) {
  const { pid, tag } = btn.dataset;
  const res = await fetch(`/sub/${encodeURIComponent(pid)}/${encodeURIComponent(tag)}`);
  const txt = await res.text();
  if (txt.startsWith('ok')) btn.closest('.utag').remove();
}

function handleAddOpen(btn) {
  const inp = btn.nextElementSibling;
  btn.style.display = 'none';
  inp.style.display = 'inline-block';
  inp.focus();
}

async function handleAddConfirm(inp) {
  const pid = inp.dataset.pid;
  const tag = sanitizeTag(inp.value);
  if (!tag) { closeAddInput(inp); return; }
  const res = await fetch(`/add/${encodeURIComponent(pid)}/${encodeURIComponent(tag)}`);
  const txt = await res.text();
  if (txt.startsWith('ok')) {
    const chip = document.createElement('span');
    chip.className = 'utag';
    chip.dataset.pid = pid;
    chip.dataset.tag = tag;
    chip.innerHTML = `
      <a href="/?rank=tags&tags=${encodeURIComponent(tag)}">${esc(tag)}</a>
      <button class="utag-remove" data-pid="${esc(pid)}" data-tag="${esc(tag)}" aria-label="remove">×</button>`;
    inp.closest('.paper-utags').insertBefore(chip, inp.previousElementSibling);
  }
  closeAddInput(inp);
}

function closeAddInput(inp) {
  inp.value = '';
  inp.style.display = 'none';
  const btn = inp.previousElementSibling;
  if (btn?.classList.contains('tag-add-btn')) btn.style.display = '';
}

// ── Paper download (LaTeX → Markdown) ─────────────────────────────────────

async function downloadMd(btn) {
  const pid = btn.dataset.pid;
  btn.textContent = '…';
  btn.disabled = true;
  btn.style.color = 'var(--text-3)';

  try {
    const res  = await fetch(`/download/${encodeURIComponent(pid)}`);
    const data = await res.json();
    if (data.status === 'ok') {
      btn.textContent = '✓ md';
      btn.style.color = 'var(--green)';
      btn.title = `Saved to ${data.path}`;
    } else {
      btn.textContent = '✗ md';
      btn.style.color = 'var(--red)';
      btn.title = data.msg;
      console.warn('download error:', data.msg);
    }
  } catch (err) {
    btn.textContent = '✗ md';
    btn.style.color = 'var(--red)';
    btn.title = String(err);
  }
  btn.disabled = false;
}

// ── Pagination ─────────────────────────────────────────────────────────────

function movePage(offset) {
  const params = new URLSearchParams(window.location.search);
  const cur = parseInt(params.get('page_number') || '1', 10);
  params.set('page_number', Math.max(1, cur + offset));
  window.location.href = '/?' + params.toString();
}

// ── Init ───────────────────────────────────────────────────────────────────

renderSidebarTags(TAGS);
renderWeightsPanel();
renderPaperList(PAPERS);
