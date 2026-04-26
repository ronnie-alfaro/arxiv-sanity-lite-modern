'use strict';

// ---------------------------------------------------------------------------
// Utilities
// ---------------------------------------------------------------------------

function esc(str) {
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function sanitizeTag(raw) {
  // allow letters, numbers, hyphens, underscores only
  return raw.trim().replace(/[^a-zA-Z0-9_-]/g, '').toLowerCase();
}

// ---------------------------------------------------------------------------
// Tag shelf (user's saved tags at the top of the page)
// ---------------------------------------------------------------------------

function renderTagShelf(tags) {
  const el = document.getElementById('tag-shelf');
  if (!el) return;

  el.innerHTML = tags.map(t => {
    const url = `/?rank=tags&tags=${encodeURIComponent(t.name)}`;
    const isAll = t.name === 'all';
    return `
      <a href="${url}" class="tag-chip ${isAll ? 'tag-all' : ''}" data-tag="${esc(t.name)}">
        ${esc(t.name)}${!isAll ? ` <span class="tag-count">(${t.n})</span>` : ''}
        ${!isAll ? `<button class="tag-delete-btn" data-tag="${esc(t.name)}" title="Delete tag '${esc(t.name)}'" onclick="deleteTag(event, '${esc(t.name)}')">×</button>` : ''}
      </a>
    `;
  }).join('');

  // show inspect toggle if SVM words are available
  if (WORDS.length > 0) {
    const toggle = document.createElement('button');
    toggle.className = 'svm-toggle';
    toggle.textContent = 'inspect weights';
    toggle.onclick = () => {
      const section = document.getElementById('svm-section');
      if (!section) return;
      const visible = section.style.display !== 'none';
      section.style.display = visible ? 'none' : 'block';
      toggle.textContent = visible ? 'inspect weights' : 'hide weights';
    };
    el.appendChild(toggle);
  }
}

async function deleteTag(e, tag) {
  e.preventDefault();
  e.stopPropagation();
  if (!confirm(`Delete the tag "${tag}"? This removes it from all papers.`)) return;
  const res = await fetch(`/del/${encodeURIComponent(tag)}`);
  const txt = await res.text();
  if (txt.startsWith('ok')) {
    // remove chip from shelf
    const chip = document.querySelector(`#tag-shelf .tag-chip[data-tag="${tag}"]`);
    if (chip) chip.remove();
    // remove all user-tag badges for this tag from paper cards
    document.querySelectorAll(`.user-tag[data-tag="${tag}"]`).forEach(el => el.remove());
  } else {
    alert(txt);
  }
}

// ---------------------------------------------------------------------------
// SVM word weights panel
// ---------------------------------------------------------------------------

function renderWordPanel() {
  const el = document.getElementById('svm-section');
  if (!el || WORDS.length === 0) return;

  const positive = WORDS.filter(w => w.weight > 0);
  const negative = WORDS.filter(w => w.weight <= 0);

  const makeChips = (words, cls) => words.map(w =>
    `<span class="word-chip ${cls}" title="${w.weight.toFixed(4)}">${esc(w.word)}</span>`
  ).join('');

  el.innerHTML = `
    <p class="svm-desc">${esc(WORDS_DESC)}</p>
    <div class="svm-words">${makeChips(positive, 'positive')}${makeChips(negative, 'negative')}</div>
  `;
}

// ---------------------------------------------------------------------------
// Paper cards
// ---------------------------------------------------------------------------

function renderPaperCard(p) {
  const arxivUrl  = `https://arxiv.org/abs/${esc(p.id)}`;
  const similarUrl = `/?rank=pid&pid=${esc(p.id)}`;
  const inspectUrl = `/inspect?pid=${esc(p.id)}`;

  const showScore = p.weight !== 0;
  const scoreBadge = showScore
    ? `<span class="score-badge">${p.weight.toFixed(2)}</span>`
    : '';

  const userTagsHtml = p.utags.map(t => `
    <span class="user-tag" data-pid="${esc(p.id)}" data-tag="${esc(t)}">
      <a href="/?rank=tags&tags=${encodeURIComponent(t)}">${esc(t)}</a>
      ${CURRENT_USER ? `<button class="user-tag-remove" data-pid="${esc(p.id)}" data-tag="${esc(t)}" aria-label="remove">×</button>` : ''}
    </span>
  `).join('');

  const addTagHtml = CURRENT_USER ? `
    <button class="tag-add-btn" data-pid="${esc(p.id)}" aria-label="add tag">+ tag</button>
    <input type="text" class="tag-add-input" data-pid="${esc(p.id)}"
           placeholder="tag name…" style="display:none" autocomplete="off">
  ` : '';

  const thumb = p.thumb_url
    ? `<img class="paper-thumb" src="${esc(p.thumb_url)}" alt="" loading="lazy">`
    : '';

  return `
    <article class="paper-card" data-pid="${esc(p.id)}">
      <div class="paper-header">
        <h2 class="paper-title">
          <a href="${arxivUrl}" target="_blank" rel="noopener">${esc(p.title)}</a>
        </h2>
        ${scoreBadge}
      </div>
      <div class="paper-meta">
        <span class="paper-authors">${esc(p.authors)}</span>
        <span class="meta-sep">·</span>
        <span class="paper-date">${esc(p.time)}</span>
        <span class="meta-sep">·</span>
        <span class="paper-arxiv-tags">${esc(p.tags)}</span>
      </div>
      <p class="paper-abstract">${esc(p.summary)}</p>
      ${thumb}
      <div class="paper-footer">
        <div class="user-tags" data-pid="${esc(p.id)}">${userTagsHtml}${addTagHtml}</div>
        <div class="paper-actions">
          <a href="${similarUrl}" class="action-link">similar</a>
          <a href="${inspectUrl}" class="action-link">inspect</a>
        </div>
      </div>
    </article>
  `;
}

function renderPaperList(papers) {
  const el = document.getElementById('paper-list');
  el.innerHTML = papers.map(renderPaperCard).join('');
}

// ---------------------------------------------------------------------------
// Tag add / remove handlers (event delegation on #paper-list)
// ---------------------------------------------------------------------------

document.getElementById('paper-list').addEventListener('click', e => {
  // remove tag
  if (e.target.matches('.user-tag-remove')) {
    handleTagRemove(e.target);
    return;
  }
  // show tag-add input
  if (e.target.matches('.tag-add-btn')) {
    handleTagAddBtnClick(e.target);
    return;
  }
});

document.getElementById('paper-list').addEventListener('keydown', e => {
  if (!e.target.matches('.tag-add-input')) return;
  if (e.key === 'Enter')  handleTagAddConfirm(e.target);
  if (e.key === 'Escape') closeTagInput(e.target);
});

document.getElementById('paper-list').addEventListener('blur', e => {
  if (e.target.matches('.tag-add-input')) {
    // small delay so a click on the button still fires
    setTimeout(() => closeTagInput(e.target), 150);
  }
}, true);

async function handleTagRemove(btn) {
  const pid = btn.dataset.pid;
  const tag = btn.dataset.tag;
  const res = await fetch(`/sub/${encodeURIComponent(pid)}/${encodeURIComponent(tag)}`);
  const txt = await res.text();
  if (txt.startsWith('ok')) {
    btn.closest('.user-tag').remove();
  } else {
    console.warn(txt);
  }
}

function handleTagAddBtnClick(btn) {
  const input = btn.nextElementSibling;
  btn.style.display = 'none';
  input.style.display = 'inline-block';
  input.focus();
}

async function handleTagAddConfirm(input) {
  const pid = input.dataset.pid;
  const tag = sanitizeTag(input.value);
  if (!tag) { closeTagInput(input); return; }

  const res = await fetch(`/add/${encodeURIComponent(pid)}/${encodeURIComponent(tag)}`);
  const txt = await res.text();
  if (txt.startsWith('ok')) {
    // inject a new chip before the add button
    const btn = input.previousElementSibling;
    const chip = document.createElement('span');
    chip.className = 'user-tag';
    chip.dataset.pid = pid;
    chip.dataset.tag = tag;
    chip.innerHTML = `
      <a href="/?rank=tags&tags=${encodeURIComponent(tag)}">${esc(tag)}</a>
      <button class="user-tag-remove" data-pid="${esc(pid)}" data-tag="${esc(tag)}" aria-label="remove">×</button>
    `;
    input.closest('.user-tags').insertBefore(chip, btn);
    closeTagInput(input);
  } else {
    console.warn(txt);
    closeTagInput(input);
  }
}

function closeTagInput(input) {
  input.value = '';
  input.style.display = 'none';
  const btn = input.previousElementSibling;
  if (btn && btn.classList.contains('tag-add-btn')) btn.style.display = '';
}

// ---------------------------------------------------------------------------
// Pagination
// ---------------------------------------------------------------------------

function movePage(offset) {
  const params = new URLSearchParams(window.location.search);
  const current = parseInt(params.get('page_number') || '1', 10);
  params.set('page_number', Math.max(1, current + offset));
  window.location.href = '/?' + params.toString();
}

// ---------------------------------------------------------------------------
// Init
// ---------------------------------------------------------------------------

renderTagShelf(TAGS);
renderWordPanel();
renderPaperList(PAPERS);
