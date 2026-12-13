/* Cutroom UI. Plain JS, no build step. Talks only to the existing /api endpoints. */
'use strict';

// ------------------------------------------------------------------ icons
const I = {
  logo: '<svg viewBox="0 0 24 24" fill="#fff"><path d="M8 5.5v13l10.5-6.5z"/></svg>',
  plus: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M12 5v14M5 12h14"/></svg>',
  send: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 19V5M5 12l7-7 7 7"/></svg>',
  mic: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/></svg>',
  stop: '<svg viewBox="0 0 24 24" fill="currentColor"><rect x="7" y="7" width="10" height="10" rx="2"/></svg>',
  menu: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 7h16M4 12h16M4 17h16"/></svg>',
  x: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M6 6l12 12M18 6L6 18"/></svg>',
  link: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/></svg>',
  download: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 4v11M7 10l5 5 5-5M5 20h14"/></svg>',
  palette: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M12 3a9 9 0 1 0 0 18c1.1 0 1.7-.9 1.4-1.9-.3-1 .4-2.1 1.5-2.1H17a4 4 0 0 0 4-4c0-5.5-4-10-9-10z"/><circle cx="7.5" cy="11" r="1"/><circle cx="10.5" cy="7" r="1"/><circle cx="15" cy="7.5" r="1"/></svg>',
  sliders: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0"/><circle cx="16" cy="6" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="18" cy="18" r="2"/></svg>',
  film: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 9h4M17 15h4"/></svg>',
  image: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="9" cy="10" r="2"/><path d="M21 16l-5-5-9 9"/></svg>',
  music: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 18V5l11-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/></svg>',
  star: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"><path d="M12 3l2.8 5.7 6.2.9-4.5 4.4 1 6.2L12 17.3 6.5 20.2l1-6.2L3 9.6l6.2-.9z"/></svg>',
  play: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M8 5.5v13l10.5-6.5z"/></svg>',
  copy: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="9" y="9" width="12" height="12" rx="2"/><path d="M5 15V5a2 2 0 0 1 2-2h10"/></svg>',
  hash: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M5 9h14M5 15h14M10 3L8 21M16 3l-2 18"/></svg>',
  lock: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><rect x="4" y="11" width="16" height="10" rx="2"/><path d="M8 11V7a4 4 0 0 1 8 0v4"/></svg>',
  text: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"><path d="M4 6h16M4 12h16M4 18h10"/></svg>',
  undo: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M9 14L4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 0 12h-3"/></svg>',
};
const icon = n => I[n] || '';
function paintIcons(root = document) { root.querySelectorAll('[data-icon]').forEach(el => { el.innerHTML = icon(el.dataset.icon); el.style.display = el.style.display || 'grid'; }); }

// ------------------------------------------------------------------ helpers
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const isMobile = () => matchMedia('(max-width: 900px)').matches;
const fmtSize = b => b > 1e9 ? (b / 1e9).toFixed(1) + ' GB' : b > 1e6 ? (b / 1e6).toFixed(0) + ' MB' : Math.max(1, Math.round(b / 1e3)) + ' KB';
const fmtDur = s => s == null ? '' : s >= 60 ? `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, '0')}` : `${s.toFixed(1)}s`;
const ago = iso => {
  if (!iso) return ''; const d = (Date.now() - new Date(iso)) / 1000;
  if (d < 60) return 'just now'; if (d < 3600) return Math.floor(d / 60) + ' min ago';
  if (d < 86400) return Math.floor(d / 3600) + ' h ago'; return Math.floor(d / 86400) + ' d ago';
};
const GRADS = ['#ff7a3a,#ff2e7e', '#7c5cff,#3ab6ff', '#00c389,#00a3c4', '#ffb020,#ff5b3a', '#e94bff,#7c5cff', '#3ab6ff,#00c389'];
const gradFor = id => { let h = 0; for (const c of String(id)) h = (h * 31 + c.charCodeAt(0)) >>> 0; return `linear-gradient(135deg,${GRADS[h % GRADS.length]})`; };
const initials = t => (String(t || '?').trim().split(/\s+/).slice(0, 2).map(w => w[0]).join('') || '?').toUpperCase();

function toast(text, bad = false) {
  const t = document.createElement('div'); t.className = 'toast' + (bad ? ' bad' : ''); t.textContent = text;
  $('#toasts').appendChild(t); setTimeout(() => t.remove(), 3200);
}
async function copy(text) {
  try { await navigator.clipboard.writeText(text); toast('Copied'); }
  catch (e) { const ta = document.createElement('textarea'); ta.value = text; document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove(); toast('Copied'); }
}

let LOCKED = false;
async function api(url, opts = {}) {
  const r = await fetch(url, opts);
  const j = await r.json().catch(() => ({}));
  if (r.status === 401) { showLock(); throw new Error('locked'); }
  if (!r.ok) throw new Error(j.detail || r.statusText || 'Something went wrong');
  return j;
}
const post = (url, body) => api(url, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body || {})});
const put = (url, body) => api(url, {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body || {})});

// upload with real progress (fetch can't report it)
function uploadForm(url, fd, onProgress) {
  return new Promise((resolve, reject) => {
    const x = new XMLHttpRequest(); x.open('POST', url);
    x.upload.onprogress = e => e.lengthComputable && onProgress && onProgress(e.loaded / e.total);
    x.onload = () => {
      let j = {}; try { j = JSON.parse(x.responseText); } catch (e) {}
      if (x.status === 401) { showLock(); return reject(new Error('locked')); }
      x.status < 300 ? resolve(j) : reject(new Error(j.detail || 'Upload failed'));
    };
    x.onerror = () => reject(new Error('Upload failed. Check your connection.'));
    x.send(fd);
  });
}

// ------------------------------------------------------------------ modals + menus
function modal(html, {wide = false} = {}) {
  closeMenu();
  const bg = document.createElement('div'); bg.className = 'modal-bg';
  bg.innerHTML = `<div class="modal" style="${wide ? 'width:min(560px,100%)' : ''}">${html}</div>`;
  const close = () => bg.remove();
  bg.addEventListener('mousedown', e => { if (e.target === bg) close(); });
  bg.querySelectorAll('[data-close]').forEach(b => b.onclick = close);
  document.body.appendChild(bg); paintIcons(bg);
  return {el: bg, close};
}
const modalHead = title => `<div class="modal-h"><h3>${esc(title)}</h3><button class="icon-btn" data-close>${icon('x')}</button></div>`;

let MENU = null;
function openMenu(anchor, html, {above = false, align = 'left'} = {}) {
  closeMenu();
  const m = document.createElement('div'); m.className = 'menu'; m.innerHTML = html;
  document.body.appendChild(m);
  const r = anchor.getBoundingClientRect(), mw = m.offsetWidth, mh = m.offsetHeight;
  let left = align === 'right' ? r.right - mw : r.left;
  left = Math.max(8, Math.min(left, innerWidth - mw - 8));
  let top = above ? r.top - mh - 8 : r.bottom + 8;
  if (top + mh > innerHeight - 8) top = r.top - mh - 8;
  m.style.left = left + 'px'; m.style.top = Math.max(8, top) + 'px';
  MENU = {el: m, anchor};
  return m;
}
function closeMenu() { if (MENU) { MENU.el.remove(); MENU = null; } }
document.addEventListener('mousedown', e => { if (MENU && !MENU.el.contains(e.target) && !MENU.anchor.contains(e.target)) closeMenu(); });
document.addEventListener('keydown', e => { if (e.key === 'Escape') { closeMenu(); const m = $$('.modal-bg').pop(); if (m) m.remove(); } });

function showLock() {
  if (LOCKED) return; LOCKED = true;
  const m = modal(`<div class="lock-art">${icon('lock')}</div>
    <div class="modal-b" style="text-align:center"><h3 style="margin:8px 0 6px">Enter your access key</h3>
    <p>This Cutroom is private. Paste the key once and this browser remembers it.</p>
    <form id="lockForm"><input class="inp" id="lockKey" type="password" placeholder="Access key" autocomplete="current-password" style="margin-bottom:12px">
    <button class="btn accent" style="width:100%;justify-content:center">Unlock</button></form></div>`);
  m.el.querySelector('#lockKey').focus();
  m.el.querySelector('#lockForm').onsubmit = e => {
    e.preventDefault(); const k = m.el.querySelector('#lockKey').value.trim(); if (!k) return;
    const secure = location.protocol === 'https:' ? '; Secure' : '';
    document.cookie = `cutroom_key=${encodeURIComponent(k)}; path=/; max-age=31536000; SameSite=Lax${secure}`;
    location.reload();
  };
}

// ------------------------------------------------------------------ capsule input (plus, text, mic, send)
const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
function makeCapsule(el, {placeholder, onPlus, onSend, onFiles}) {
  el.innerHTML = `<div class="attach-list hidden"></div><div class="upload-bar hidden"><i></i></div>
    <div class="rec-hint hidden"><i></i><span>Listening… tap the mic again to stop</span></div>
    <div class="row">
      <button class="cap-btn plus" type="button" title="Add">${icon('plus')}</button>
      <textarea rows="1" placeholder="${esc(placeholder)}"></textarea>
      <button class="cap-btn mic" type="button" title="Speak">${icon('mic')}</button>
      <button class="cap-btn send" type="button" title="Send" disabled>${icon('send')}</button>
    </div>`;
  const ta = el.querySelector('textarea'), send = el.querySelector('.send'), mic = el.querySelector('.mic');
  const list = el.querySelector('.attach-list'), bar = el.querySelector('.upload-bar');
  const cap = {el, ta, files: [], busy: false};
  const grow = () => { ta.style.height = 'auto'; ta.style.height = Math.min(ta.scrollHeight, 200) + 'px'; };
  cap.sync = () => { send.disabled = cap.busy || (!ta.value.trim() && !cap.files.length); grow(); };
  cap.set = v => { ta.value = v; cap.sync(); ta.focus(); };
  cap.addFiles = fs => { cap.files.push(...fs); cap.renderFiles(); cap.sync(); };
  cap.clearFiles = () => { cap.files.forEach(f => f._url && URL.revokeObjectURL(f._url)); cap.files = []; cap.renderFiles(); cap.sync(); };
  cap.renderFiles = () => {
    list.classList.toggle('hidden', !cap.files.length);
    list.innerHTML = cap.files.map((f, i) => {
      if (!f._url && /^(image|video)\//.test(f.type)) f._url = URL.createObjectURL(f);
      const prev = f.type.startsWith('image/') ? `<img src="${f._url}">` : f.type.startsWith('video/') ? `<video src="${f._url}#t=0.5" muted preload="metadata"></video>` : icon('film');
      return `<div class="attach"><div class="ic">${prev}</div><div class="nm"><b>${esc(f.name)}</b><small>${fmtSize(f.size)}</small></div><button class="x" data-i="${i}" title="Remove">${icon('x')}</button></div>`;
    }).join('');
    list.querySelectorAll('.x').forEach(b => b.onclick = () => { const f = cap.files.splice(+b.dataset.i, 1)[0]; f && f._url && URL.revokeObjectURL(f._url); cap.renderFiles(); cap.sync(); });
  };
  cap.progress = p => { bar.classList.toggle('hidden', p == null); bar.firstChild.style.width = Math.round((p || 0) * 100) + '%'; };
  cap.setBusy = b => { cap.busy = b; cap.sync(); };
  const submit = () => { if (send.disabled) return; stopRec(); onSend(ta.value.trim(), cap); };
  ta.addEventListener('input', cap.sync);
  ta.addEventListener('keydown', e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing && !isMobile()) { e.preventDefault(); submit(); } });
  send.onclick = submit;
  el.querySelector('.plus').onclick = e => onPlus(e.currentTarget, cap);
  ta.addEventListener('paste', e => { const fs = [...(e.clipboardData?.files || [])]; if (fs.length && onFiles) { e.preventDefault(); onFiles(fs, cap); } });

  // voice: the browser's own speech recognition (free, nothing leaves except to the browser's engine)
  let rec = null, base = '';
  const stopRec = () => { if (rec) { try { rec.stop(); } catch (e) {} } };
  mic.onclick = () => {
    if (rec) return stopRec();
    if (!SR) return toast('Voice typing needs Chrome, Edge or Safari. You can still type.', true);
    rec = new SR(); rec.lang = navigator.language || 'en-US'; rec.interimResults = true; rec.continuous = true;
    base = ta.value ? ta.value.replace(/\s*$/, ' ') : '';
    rec.onresult = e => { let s = ''; for (const r of e.results) s += r[0].transcript; ta.value = base + s.trim(); cap.sync(); };
    rec.onerror = e => { if (e.error === 'not-allowed') toast('Allow the microphone to talk to Cutroom.', true); };
    rec.onend = () => { rec = null; mic.classList.remove('on'); mic.innerHTML = icon('mic'); el.querySelector('.rec-hint').classList.add('hidden'); ta.focus(); };
    try { rec.start(); } catch (e) { rec = null; return toast('Could not start the microphone.', true); }
    mic.classList.add('on'); mic.innerHTML = icon('stop'); el.querySelector('.rec-hint').classList.remove('hidden');
  };
  return cap;
}

// ------------------------------------------------------------------ app state
let META = {}, PROJECTS = [], PID = null, DATA = null, CUR = null, TRANSCRIPT = null, TRANSCRIPT_FOR = null;
let SHOWN = null;              // {vid, kind: 'hd'|'draft', url}
let FOLLOW = true;             // follow the newest version automatically
let PINNED = null;             // a version picked by hand while FOLLOW is off
let THINKING = false, OPTIMISTIC = [], pollT = null, lastVerCount = 0, lastMsgCount = 0;
const HOME_SUGGEST = ['Make it a 30 second TikTok', 'Cut the pauses and add captions', 'Turn this into 3 shorts', 'Cinematic look with chill music'];
const CHAT_SUGGEST = ['give me 3 versions', 'make 3 shorts', 'make it 30 seconds', 'karaoke captions', 'bold captions', 'start with the best line',
  'cinematic look', 'blur my background', 'add emojis', 'add a progress bar', 'add sound effects', 'clean up the audio',
  'zoom transitions', 'fast paced', 'freeze here', 'chill music', 'make it square', 'undo'];

// ------------------------------------------------------------------ routing
function route() {
  const m = location.hash.match(/^#\/p\/([\w-]+)/);
  document.body.classList.remove('nav-open');
  if (m) openProject(m[1]); else showHome();
}
addEventListener('hashchange', route);
const go = pid => { location.hash = pid ? `#/p/${pid}` : '#/'; };

// ------------------------------------------------------------------ sidebar + home
async function loadMeta() {
  try {
    META = await api('/api/meta');
    $('#engine').innerHTML = `<i class="dot"></i><span>${META.brain === 'claude' ? 'Claude editor' : 'Free local editor'} · ${META.store === 'supabase' ? 'cloud storage' : 'local storage'}</span>`;
  } catch (e) { if (e.message !== 'locked') $('#engine').innerHTML = `<i class="dot" style="background:var(--bad)"></i><span>Offline</span>`; }
}
function statusText(p) {
  return {uploading: 'Uploading', processing: 'Preparing', ready: p.duration ? `${fmtDur(p.duration)} raw` : 'Ready', error: 'Needs attention'}[p.status] || p.status;
}
async function loadProjects() {
  try { PROJECTS = await api('/api/projects'); } catch (e) { return; }
  $('#projectList').innerHTML = PROJECTS.length ? PROJECTS.map(p => `<button class="proj ${p.id === PID ? 'on' : ''}" data-id="${p.id}">
      <span class="thumb" style="background:${gradFor(p.id)}">${esc(initials(p.title))}</span>
      <span class="t"><b>${esc(p.title)}</b><small>${esc(statusText(p))} · ${ago(p.created_at)}</small></span></button>`).join('')
    : '<div class="side-empty">Your videos will show up here.</div>';
  $$('#projectList .proj').forEach(b => b.onclick = () => go(b.dataset.id));
  const recent = PROJECTS.slice(0, 6);
  $('#recent').innerHTML = recent.length ? `<h2><span>Recent videos</span></h2><div class="grid">${recent.map(p => `<button class="card" data-id="${p.id}">
      <div class="cv" style="background:${gradFor(p.id)}">${esc(initials(p.title))}</div>
      <div class="cb"><b>${esc(p.title)}</b><small>${esc(statusText(p))} · ${ago(p.created_at)}</small></div></button>`).join('')}</div>` : '';
  $$('#recent .card').forEach(b => b.onclick = () => go(b.dataset.id));
}
function showHome() {
  PID = null; DATA = null; clearTimeout(pollT);
  $('#home').classList.remove('hidden'); $('#studio').classList.add('hidden');
  document.title = 'Cutroom'; loadProjects();
  setTimeout(() => HOMECAP.ta.focus(), 50);
}

const HOMECAP = makeCapsule($('#homeCap'), {
  placeholder: 'Add your clips with + and tell me what to make…',
  onPlus: () => $('#pickVideos').click(),
  onFiles: (fs) => attachToHome(fs),
  onSend: startProject,
});
function attachToHome(fs) {
  const ok = fs.filter(f => /^(video|image)\//.test(f.type) || /\.(mp4|mov|m4v|webm|mkv|avi|jpe?g|png|heic)$/i.test(f.name));
  if (!ok.length) return toast('Add video clips or photos', true);
  HOMECAP.addFiles(ok);
}
$('#pickVideos').onchange = e => { attachToHome([...e.target.files]); e.target.value = ''; if (PID) go(null); };
$('#homeChips').innerHTML = HOME_SUGGEST.map(s => `<button class="chip">${esc(s)}</button>`).join('');
$$('#homeChips .chip').forEach(b => b.onclick = () => HOMECAP.set(b.textContent));

async function startProject(text, cap) {
  const isUrl = /^https?:\/\/\S+$/i.test(text);
  if (!cap.files.length && !isUrl) { toast('Add a clip first. Tap + or drop a video here.'); $('#pickVideos').click(); return; }
  cap.setBusy(true);
  try {
    let p;
    if (cap.files.length) {
      const fd = new FormData(); cap.files.forEach(f => fd.append('files', f));
      cap.progress(0);
      p = await uploadForm('/api/projects', fd, pr => cap.progress(pr));
      if (text) localStorage.setItem('cutroom_pending_' + p.id, text);
    } else {
      toast('Downloading the video…');
      p = await post('/api/projects/from_url', {url: text});
    }
    cap.clearFiles(); cap.set(''); cap.progress(null);
    go(p.id);
  } catch (e) { cap.progress(null); if (e.message !== 'locked') toast(e.message, true); }
  cap.setBusy(false);
}

// ------------------------------------------------------------------ studio
const CHATCAP = makeCapsule($('#chatCap'), {
  placeholder: 'Ask for any edit…',
  onPlus: (btn) => {
    const m = openMenu(btn, `
      <div class="hd">Add to this video</div>
      <button class="mi" data-a="logo">${icon('star')}<span>Logo<small>Placed in a corner</small></span></button>
      <button class="mi" data-a="music">${icon('music')}<span>Music<small>Your own track, ducked under the voice</small></span></button>
      <button class="mi" data-a="image">${icon('image')}<span>Image at this moment<small>Pops in where the video is paused</small></span></button>
      <div class="sep"></div>
      <button class="mi" data-a="new">${icon('film')}<span>Start a new video<small>Upload other clips</small></span></button>`, {above: true});
    m.querySelectorAll('.mi').forEach(b => b.onclick = () => {
      closeMenu(); const a = b.dataset.a;
      if (a === 'new') { go(null); setTimeout(() => $('#pickVideos').click(), 80); }
      else $('#pick' + a[0].toUpperCase() + a.slice(1)).click();
    });
  },
  onFiles: (fs) => {
    const f = fs[0]; if (!f) return;
    if (f.type.startsWith('image/')) uploadAsset('image', f);
    else if (f.type.startsWith('audio/')) uploadAsset('music', f);
    else { go(null); setTimeout(() => attachToHome(fs), 80); }
  },
  onSend: (text) => sendChat(text),
});
['Logo', 'Music', 'Image'].forEach(k => { const el = $('#pick' + k); el.onchange = e => { const f = e.target.files[0]; e.target.value = ''; if (f) uploadAsset(k.toLowerCase(), f); }; });
$('#chips').innerHTML = CHAT_SUGGEST.map(s => `<button class="chip">${esc(s)}</button>`).join('');
$$('#chips .chip').forEach(b => b.onclick = () => sendChat(b.textContent));

async function openProject(pid) {
  const fresh = pid !== PID;
  PID = pid;
  $('#home').classList.add('hidden'); $('#studio').classList.remove('hidden');
  if (fresh) {
    DATA = null; CUR = null; SHOWN = null; FOLLOW = true; PINNED = null; TRANSCRIPT = null; TRANSCRIPT_FOR = null; OPTIMISTIC = []; THINKING = false;
    lastVerCount = 0; lastMsgCount = 0;
    $('#log').innerHTML = ''; $('#stage').innerHTML = ''; $('#versions').innerHTML = ''; $('#timeline').innerHTML = ''; $('#transcript').innerHTML = '';
    $('#edl').value = ''; $('#hook').value = ''; $('#pTitle').textContent = '';
    setView('chat');
  }
  $$('#projectList .proj').forEach(b => b.classList.toggle('on', b.dataset.id === pid));
  await refresh();
}

async function refresh() {
  clearTimeout(pollT);
  if (!PID) return;
  const pid = PID;
  try { DATA = await api(`/api/projects/${pid}`); }
  catch (e) {
    if (e.message === 'locked') return;
    if (/not found/i.test(e.message)) { toast('That video no longer exists', true); return go(null); }
    pollT = setTimeout(refresh, 5000); return;
  }
  if (pid !== PID) return;
  const p = DATA.project, vs = DATA.versions;
  CUR = vs.find(v => v.id === p.current_version_id) || vs[vs.length - 1] || null;
  document.title = `${p.title} · Cutroom`;
  $('#pTitle').textContent = p.title;
  if (!$('#hook').value) $('#hook').value = p.webhook_url || '';
  // a new version arrived: follow it (and tell phone users where it is)
  if (vs.length > lastVerCount && lastVerCount) { FOLLOW = true; if (isMobile() && !document.body.classList.contains('view-video')) $('#segDot').classList.remove('hidden'); }
  lastVerCount = vs.length;
  // a prompt typed on the home screen waits until the footage is ready
  const pending = localStorage.getItem('cutroom_pending_' + pid);
  if (pending && p.status === 'ready' && CUR && !THINKING) { localStorage.removeItem('cutroom_pending_' + pid); sendChat(pending); }
  renderStatus(); renderLog(); renderStage(); renderVersions(); renderExportMenu();
  if (CUR && TRANSCRIPT_FOR !== CUR.id && p.status === 'ready') loadTranscript();
  const busy = p.status !== 'ready' && p.status !== 'error' || vs.some(v => ['queued', 'rendering', 'draft'].includes(v.status))
    || vs.some(v => Object.values(v.exports || {}).some(x => ['queued', 'working'].includes(x.status))) || THINKING;
  pollT = setTimeout(refresh, busy ? 1800 : 6000);
}

function renderStatus() {
  const p = DATA.project, el = $('#pStatus'); let cls = 'ok', t = 'Ready';
  if (p.status === 'error') { cls = 'bad'; t = 'Error'; }
  else if (p.status !== 'ready') { cls = 'busy'; t = 'Preparing footage'; }
  else if (CUR && ['queued', 'rendering'].includes(CUR.status)) { cls = 'busy'; t = 'Rendering'; }
  else if (CUR && CUR.status === 'draft') { cls = 'busy'; t = 'Preview · HD coming'; }
  else if (CUR && CUR.status === 'error') { cls = 'bad'; t = 'Render failed'; }
  else if (CUR) { t = `v${CUR.number}${CUR.duration ? ' · ' + fmtDur(CUR.duration) : ''}`; }
  el.className = 'pill ' + cls; el.lastChild.textContent = t;
  const xt = exportTarget();
  $('#shareBtn').disabled = !(xt && xt.status === 'done'); $('#exportBtn').disabled = !CUR;
}

// ---- chat log
function brainLabel(b) {
  if (!b || b === 'system') return '';
  const m = b.match(/^(.*?)\s*\(\$([\d.]+)\)$/);
  const name = (m ? m[1] : b).startsWith('claude') ? 'Claude' : (m ? m[1] : b) === 'local' ? 'Free editor' : (m ? m[1] : b);
  return m ? `${name} · $${(+m[2]).toFixed(4)}` : name;
}
function versionCard(v) {
  const thumb = v.poster_url || v.draft_poster_url;
  const st = versionState(v);
  const playing = SHOWN && SHOWN.vid === v.id;
  return `<button class="vcard ${playing ? 'cur' : ''}" data-play="${v.id}">
    <span class="vt" style="${thumb ? `background-image:url('${thumb}')` : 'background:var(--surface-3)'}">${st.busy && !thumb ? '<span class="sp" style="width:16px;height:16px;border-radius:50%;border:2px solid rgba(255,255,255,.2);border-top-color:#fff;animation:spin .9s linear infinite"></span>' : icon('play')}</span>
    <span class="vx"><b>Version ${v.number}${v.label ? ' · ' + esc(v.label) : ''}</b><small>${esc(st.text)}</small></span></button>`;
}
function versionState(v) {
  return {
    queued: {text: 'Starting…', busy: true}, rendering: {text: 'Making a quick preview…', busy: true},
    draft: {text: 'Preview ready · HD on its way', busy: true}, superseded: {text: 'Quick preview', busy: false},
    done: {text: `HD${v.duration ? ' · ' + fmtDur(v.duration) : ''}`, busy: false}, error: {text: 'Render failed', busy: false},
  }[v.status] || {text: v.status, busy: false};
}
function renderLog() {
  const log = $('#log'), p = DATA.project;
  const atBottom = log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  const vById = Object.fromEntries(DATA.versions.map(v => [v.id, v]));
  let html = '';
  const msgs = DATA.messages.concat(OPTIMISTIC);
  if (p.status !== 'ready') html += processCard(p);
  else if (!msgs.length) {
    const f0 = DATA.versions[0];
    html += `<div class="welcome"><b>${f0 && ['done', 'draft', 'superseded'].includes(f0.status) ? 'Your first cut is ready' : 'Making your first cut'}</b>Tell me what to change. Try one of the ideas below, or just say it in your own words.</div>`;
  }
  // the first auto-edit has no message: show it as a card at the top
  const first = DATA.versions[0];
  if (first && first.created_by !== 'chat' && !msgs.some(m => m.version_id === first.id)) {
    html += `<div class="msg assistant"><span class="av">${icon('logo')}</span><div class="body"><div class="bubble">Here's the first cut: pauses and filler words gone, captions, zooms and music added.</div>${versionCard(first)}</div></div>`;
  }
  html += msgs.map(m => {
    if (m.role === 'user') return `<div class="msg user"><div class="body" style="max-width:100%"><div class="bubble">${esc(m.content)}</div></div></div>`;
    const v = m.version_id && vById[m.version_id];
    const extra = DATA.versions.filter(x => m.version_id && x.created_by === 'variation' && x.id !== m.version_id && Math.abs(new Date(x.created_at) - new Date(m.created_at)) < 15000);
    const cards = [...extra, v].filter(Boolean).sort((a, b) => a.number - b.number).map(versionCard).join('');
    const summary = v && v.summary && v.created_by === 'chat' ? `<div class="meta">${esc(v.summary.split('\n')[0])}</div>` : '';
    const lbl = brainLabel(m.brain);
    return `<div class="msg assistant ${m.error ? 'err' : ''}"><span class="av">${icon('logo')}</span><div class="body"><div class="bubble">${esc(m.content)}</div>${cards}${summary}${lbl ? `<div class="meta">${esc(lbl)}</div>` : ''}</div></div>`;
  }).join('');
  if (THINKING) html += `<div class="msg assistant"><span class="av">${icon('logo')}</span><div class="body"><div class="typing"><i></i><i></i><i></i></div></div></div>`;
  if (log.__html !== html) {
    log.innerHTML = html; log.__html = html;
    log.querySelectorAll('[data-play]').forEach(b => b.onclick = () => { playVersion(b.dataset.play); if (isMobile()) setView('video'); });
    log.querySelectorAll('[data-retry]').forEach(b => b.onclick = retryProject);
    if (atBottom || msgs.length !== lastMsgCount) log.scrollTop = log.scrollHeight;
    lastMsgCount = msgs.length;
  }
}
function processCard(p) {
  if (p.status === 'error') return `<div class="process-card"><h3>Something went wrong preparing this video</h3><p>${esc(p.error || 'Unknown error')}</p><button class="btn accent" data-retry>Try again</button></div>`;
  const pr = p.progress || 0;
  const steps = [['Upload', pr >= 0 || p.status !== 'uploading'], ['Reading your footage', pr >= 0.3], ['Transcribing and finding faces', pr >= 0.99], ['Making the first cut', false]];
  const nowIdx = steps.findIndex(s => !s[1]);
  return `<div class="process-card"><h3>Getting your video ready</h3><p>This takes about a minute for a short clip. You can type your edit now and it runs as soon as the footage is ready.</p>
    <div class="steps">${steps.map((s, i) => `<div class="step ${s[1] ? 'done' : i === nowIdx ? 'now' : ''}"><span class="sd"></span>${s[0]}</div>`).join('')}</div></div>`;
}
async function retryProject() { try { await post(`/api/projects/${PID}/retry`); refresh(); } catch (e) { toast(e.message, true); } }

async function sendChat(text) {
  text = (text || '').trim(); if (!text || !PID || !DATA) return;
  const p = DATA.project;
  if (p.status !== 'ready') {
    localStorage.setItem('cutroom_pending_' + PID, text); CHATCAP.set('');
    toast("Got it. I'll run that as soon as the footage is ready."); return;
  }
  if (THINKING) return toast('One moment, still working on the last edit');
  CHATCAP.set(''); if (isMobile()) CHATCAP.ta.blur();
  OPTIMISTIC = [{role: 'user', content: text}]; THINKING = true; renderLog();
  const v = $('#stage video');
  const at = v && v.src && !isNaN(v.currentTime) && SHOWN && SHOWN.vid === (CUR && CUR.id) ? v.currentTime : null;
  try {
    await post(`/api/projects/${PID}/chat`, {message: text, at});
    OPTIMISTIC = []; FOLLOW = true;
  } catch (e) {
    if (e.message === 'locked') { THINKING = false; OPTIMISTIC = []; return; }
    OPTIMISTIC = [{role: 'user', content: text}, {role: 'assistant', content: "I couldn't do that: " + e.message, error: true}];
  }
  THINKING = false; await refresh();
}

// ---- stage
function bestFor(v) {
  if (!v) return null;
  if (v.status === 'done' && v.video_url) return {vid: v.id, kind: 'hd', url: v.video_url, poster: v.poster_url};
  if (v.draft_video_url) return {vid: v.id, kind: 'draft', url: v.draft_video_url, poster: v.draft_poster_url};
  return null;
}
function renderStage() {
  const stage = $('#stage'), p = DATA.project, vs = DATA.versions;
  let want = null;
  if (FOLLOW) {
    want = bestFor(CUR);
    // nothing for the newest version yet: keep what's on screen, or the last finished one
    if (!want) want = SHOWN || (vs.slice().reverse().map(bestFor).find(Boolean) || null);
  } else {
    want = bestFor(vs.find(v => v.id === PINNED)) || SHOWN;
  }
  let video = stage.querySelector('video');
  if (!want) {
    const msg = p.status === 'error' ? 'This video couldn\'t be prepared.' : p.status !== 'ready' ? 'Preparing your footage…' : 'Making the first cut…';
    stage.innerHTML = `<div class="empty-stage"><div>${p.status === 'error' ? '' : '<div class="ring" style="border-color:rgba(255,255,255,.1);border-top-color:#fff"></div>'}${msg}</div></div>`;
    SHOWN = null;
  } else if (!video || !SHOWN || SHOWN.url !== want.url) {
    const same = SHOWN && SHOWN.vid === want.vid && video;
    const t = video ? video.currentTime : 0, playing = video && !video.paused && !video.ended;
    if (!video) { stage.innerHTML = '<video controls playsinline preload="metadata"></video><div class="badge"><i></i><span></span></div><div class="overlay hidden"></div>'; video = stage.querySelector('video'); video.addEventListener('timeupdate', movePlayhead); }
    video.poster = want.poster || ''; video.src = want.url; SHOWN = want;
    // HD replacing the quick preview of the same version: keep the place, keep playing
    if (same) video.addEventListener('loadedmetadata', () => { video.currentTime = Math.min(t, video.duration || t); if (playing) video.play().catch(() => {}); }, {once: true});
  }
  if (SHOWN) {
    const sv = vs.find(v => v.id === SHOWN.vid);
    const badge = stage.querySelector('.badge');
    badge.className = 'badge' + (SHOWN.kind === 'hd' ? ' hd' : '');
    badge.lastChild.textContent = `v${sv ? sv.number : '?'} · ${SHOWN.kind === 'hd' ? 'HD' : sv && sv.status === 'draft' ? 'Preview · HD coming' : 'Preview'}`;
    const ov = stage.querySelector('.overlay');
    const newer = CUR && FOLLOW && CUR.id !== SHOWN.vid && ['queued', 'rendering'].includes(CUR.status);
    ov.classList.toggle('hidden', !newer);
    if (newer) ov.innerHTML = `<div><div class="ring"></div>Making version ${CUR.number}…</div>`;
  }
  // info + progress
  const sv = SHOWN && vs.find(v => v.id === SHOWN.vid);
  $('#stageInfo').innerHTML = sv ? `<b>Version ${sv.number}${sv.label ? ' · ' + esc(sv.label) : ''}</b> · ${esc((sv.summary || '').split('\n')[0] || versionState(sv).text)}` : '';
  const prog = $('#progress');
  let pr = null;
  if (p.status !== 'ready' && p.status !== 'error') pr = p.progress || 0.02;
  else if (CUR && ['queued', 'rendering', 'draft'].includes(CUR.status)) pr = CUR.status === 'draft' ? 0.5 + (CUR.progress || 0) / 2 : (CUR.progress || 0.02) / 2;
  prog.classList.toggle('hidden', pr == null); prog.firstChild.style.width = Math.round((pr || 0) * 100) + '%';
  $('#edlBtn').disabled = !CUR;
  if (CUR && !$('#edl').__for) { $('#edl').value = JSON.stringify(CUR.edl, null, 1); $('#edl').__for = CUR.id; }
  if (CUR && $('#edl').__for !== CUR.id && document.activeElement !== $('#edl')) { $('#edl').value = JSON.stringify(CUR.edl, null, 1); $('#edl').__for = CUR.id; }
}
function playVersion(id) {
  const v = DATA.versions.find(x => x.id === id); if (!v) return;
  const b = bestFor(v);
  if (!b) return toast(`Version ${v.number} is still rendering`);
  FOLLOW = !!(CUR && v.id === CUR.id); PINNED = FOLLOW ? null : v.id;
  renderStage(); renderVersions(); renderLog();
  const video = $('#stage video'); if (video) video.play().catch(() => {});
}

function renderVersions() {
  const vs = DATA.versions;
  if (!vs.length) { $('#versions').innerHTML = ''; return; }
  const html = vs.slice().reverse().map(v => {
    const thumb = v.poster_url || v.draft_poster_url, st = versionState(v);
    const cur = CUR && v.id === CUR.id, playing = SHOWN && SHOWN.vid === v.id;
    return `<div class="ver ${cur ? 'cur' : ''} ${playing ? 'playing' : ''}" data-id="${v.id}" role="button" tabindex="0" title="${esc(v.summary || '')}">
      <div class="vth" style="${thumb ? `background-image:url('${thumb}')` : ''}">${st.busy && !thumb ? '<span class="sp"></span>' : ''}</div>
      <div class="vb"><b>v${v.number}${v.label ? ' · ' + esc(v.label) : ''}</b><small>${cur ? 'Current · ' : ''}${esc(st.text)}</small></div>
      ${cur ? '' : '<button class="use" data-use="' + v.id + '">Use this</button>'}</div>`;
  }).join('');
  if ($('#versions').__html === html) return;
  $('#versions').innerHTML = html; $('#versions').__html = html;
  $$('#versions .ver').forEach(el => el.onclick = e => { if (e.target.closest('[data-use]')) return; playVersion(el.dataset.id); });
  $$('#versions [data-use]').forEach(b => b.onclick = async () => {
    try { await post(`/api/projects/${PID}/versions/${b.dataset.use}/restore`); FOLLOW = true; toast('Restored'); refresh(); } catch (e) { toast(e.message, true); }
  });
}

// ---- timeline + transcript
async function loadTranscript() {
  const vid = CUR && CUR.id; if (!vid) return;
  TRANSCRIPT_FOR = vid;
  try {
    const t = await api(`/api/projects/${PID}/transcript?version_id=${encodeURIComponent(vid)}`);
    if (TRANSCRIPT_FOR !== vid) return;
    TRANSCRIPT = t;
    $('#transcript').innerHTML = t.sentences.map(s => `<span class="${s.dropped ? 'drop' : ''}">` +
      s.words.map(w => `<span class="w ${w.kept ? '' : 'cut'}" data-id="${w.id}" data-kept="${w.kept ? 1 : 0}" title="${w.kept ? 'Click to cut' : 'Click to bring back'}">${esc(w.text)}</span>`).join(' ') + '</span>').join(' ')
      || '<span class="tool-note">No speech found in this video.</span>';
    $$('#transcript .w').forEach(el => el.onclick = () => toggleWord(+el.dataset.id, el.dataset.kept === '1'));
    renderTimeline();
  } catch (e) { if (e.message !== 'locked' && !/processed/i.test(e.message)) TRANSCRIPT_FOR = null; }
}
function renderTimeline() {
  const tl = $('#timeline'); if (!TRANSCRIPT) { tl.innerHTML = ''; return; }
  const plan = TRANSCRIPT.plan, D = plan.duration || 1;
  const col = {normal: ['#ff7a3a', '#ff4d6d'], freeze: ['#3ab6ff', '#3ab6ff'], reverse: ['#b67cff', '#b67cff']};
  tl.innerHTML = plan.segments.map((s, i) => `<span style="left:${s.out_start / D * 100}%;width:calc(${(s.out_end - s.out_start) / D * 100}% - 1px);background:${(col[s.kind] || col.normal)[i % 2]};opacity:${i % 2 ? .75 : .95}" title="${s.kind} ${s.out_start.toFixed(1)}–${s.out_end.toFixed(1)}s"></span>`).join('') + '<em id="ph"></em>';
}
function movePlayhead() {
  const ph = $('#ph'), v = $('#stage video');
  if (ph && TRANSCRIPT && v && v.duration) ph.style.left = Math.min(100, v.currentTime / (TRANSCRIPT.plan.duration || v.duration) * 100) + '%';
}
$('#timeline').onclick = e => {
  const v = $('#stage video'); if (!v || !TRANSCRIPT) return;
  const r = e.currentTarget.getBoundingClientRect(); v.currentTime = (e.clientX - r.left) / r.width * (TRANSCRIPT.plan.duration || v.duration);
};
async function toggleWord(id, kept) {
  try {
    await post(`/api/projects/${PID}/versions`, {ops: [{op: kept ? 'remove_words' : 'restore_words', from_word: id, to_word: id}], note: kept ? 'Cut a word in the transcript' : 'Brought a word back'});
    FOLLOW = true; toast(kept ? 'Word cut. Making a new version…' : 'Word back. Making a new version…'); refresh();
  } catch (e) { toast(e.message, true); }
}

// ---- tools drawer
$('#toolsBtn').onclick = () => { const t = $('#tools'); t.classList.toggle('hidden'); if (!t.classList.contains('hidden')) t.scrollIntoView({behavior: 'smooth', block: 'nearest'}); };
$('#toolsClose').onclick = () => $('#tools').classList.add('hidden');
$$('.tab').forEach(t => t.onclick = () => {
  $$('.tab').forEach(x => x.classList.toggle('on', x === t));
  $$('.tab-body').forEach(b => b.classList.toggle('hidden', b.dataset.body !== t.dataset.tab));
});
$('#edlBtn').onclick = async () => {
  let edl; try { edl = JSON.parse($('#edl').value); } catch (e) { return toast('That JSON has a mistake: ' + e.message, true); }
  try { await post(`/api/projects/${PID}/versions`, {edl, note: 'Edited the recipe by hand'}); $('#edl').__for = null; FOLLOW = true; toast('Rendering your recipe'); refresh(); }
  catch (e) { toast(e.message, true); }
};
$('#hookBtn').onclick = async () => {
  try { await api(`/api/projects/${PID}/webhook`, {method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({url: $('#hook').value.trim() || null})}); toast('Webhook saved'); }
  catch (e) { toast(e.message, true); }
};

// ---- assets
async function uploadAsset(kind, file) {
  if (!PID || !DATA) return;
  if (DATA.project.status !== 'ready') return toast('Wait until the footage is ready', true);
  toast(`Uploading ${kind}…`);
  const fd = new FormData(); fd.append('file', file);
  try {
    const a = await api(`/api/projects/${PID}/assets/${kind}`, {method: 'POST', body: fd});
    if (kind === 'image') {
      if (!CUR) return;
      const v = $('#stage video'), t = v ? v.currentTime || 0 : 0;
      const seg = TRANSCRIPT && TRANSCRIPT.plan.segments.find(s => s.out_start <= t && t <= s.out_end);
      const src = seg ? seg.src_start + (t - seg.out_start) * (seg.speed || 1) : t;
      const edl = JSON.parse(JSON.stringify(CUR.edl));
      edl.overlays = (edl.overlays || []).concat([{asset: a.id, at: src, duration: 3, position: 'upper', size: 0.55}]);
      await post(`/api/projects/${PID}/versions`, {edl, note: 'Added an image pop-in'}); FOLLOW = true; toast('Image added. Making a new version…'); refresh();
    } else sendChat(kind === 'logo' ? 'add my logo' : 'use my music');
  } catch (e) { if (e.message !== 'locked') toast(e.message, true); }
}

// ---- export + share
function exportTarget() {
  if (!DATA) return null;
  const vs = DATA.versions, shown = SHOWN && vs.find(v => v.id === SHOWN.vid);
  if (shown && shown.status === 'done') return shown;
  if (CUR && CUR.status === 'done') return CUR;
  return vs.slice().reverse().find(v => v.status === 'done') || CUR;
}
const EXPORTS = [['platform', 'youtube', 'YouTube 16:9'], ['platform', 'square', 'Square 1:1'], ['platform', 'tiktok', 'Vertical 9:16'],
  ['thumbnail', null, 'Thumbnail'], ['gif', null, 'GIF'], ['audio', null, 'Audio (MP3)'], ['otio', null, 'Timeline for Premiere / Resolve']];
function exportMenuHtml() {
  const v = exportTarget();
  if (!v) return '<div class="hd">Nothing to export yet</div>';
  if (v.status !== 'done') return `<div class="hd">Export</div><div class="mi" style="cursor:default">${icon('film')}<span>Version ${v.number} is still rendering<small>Exports open up when the HD version is done.</small></span></div>`;
  const ex = v.exports || {};
  const row = ([kind, platform, label]) => {
    const key = platform ? `${kind}:${platform}` : kind, e = ex[key];
    if (e && e.status === 'done') return `<a class="mi" href="${e.url}" download>${icon('download')}<span>${label}</span><span class="r ok">Download</span></a>`;
    if (e && ['queued', 'working'].includes(e.status)) return `<div class="mi" style="cursor:default">${icon('film')}<span>${label}</span><span class="r">Making…</span></div>`;
    if (e && e.status === 'error') return `<button class="mi" data-k="${kind}" data-p="${platform || ''}" title="${esc(e.error)}">${icon('film')}<span>${label}</span><span class="r" style="color:var(--bad)">Retry</span></button>`;
    return `<button class="mi" data-k="${kind}" data-p="${platform || ''}">${icon('film')}<span>${label}</span><span class="r">Make</span></button>`;
  };
  return `<div class="hd">Version ${v.number}</div>
    <a class="mi" href="${v.video_url}" download>${icon('download')}<span>Download MP4<small>${fmtDur(v.duration)} · HD</small></span></a>
    ${v.srt_url ? `<a class="mi" href="${v.srt_url}" download>${icon('text')}<span>Captions (SRT)</span></a>` : ''}
    ${v.vtt_url ? `<a class="mi" href="${v.vtt_url}" download>${icon('text')}<span>Captions (VTT)</span></a>` : ''}
    <button class="mi" data-meta>${icon('hash')}<span>Title, description &amp; hashtags</span></button>
    <div class="sep"></div><div class="hd">Other formats</div>${EXPORTS.map(row).join('')}`;
}
function bindExportMenu(m) {
  m.querySelectorAll('[data-k]').forEach(b => b.onclick = async () => {
    try { await post(`/api/projects/${PID}/versions/${exportTarget().id}/export`, {kind: b.dataset.k, platform: b.dataset.p || null}); refresh(); }
    catch (e) { toast(e.message, true); }
  });
  const mb = m.querySelector('[data-meta]'); if (mb) mb.onclick = showMetadata;
}
function renderExportMenu() {
  if (!MENU || MENU.anchor !== $('#exportBtn')) return;
  MENU.el.innerHTML = exportMenuHtml(); bindExportMenu(MENU.el);
}
$('#exportBtn').onclick = e => {
  if (MENU && MENU.anchor === e.currentTarget) return closeMenu();
  const m = openMenu(e.currentTarget, exportMenuHtml(), {align: 'right'}); m.style.minWidth = '280px'; bindExportMenu(m);
};
$('#shareBtn').onclick = async () => {
  const V = exportTarget();
  if (!V || V.status !== 'done') return toast('Sharing opens up when the HD version is done');
  try {
    const r = V.share_url ? {share_url: V.share_url} : await post(`/api/projects/${PID}/versions/${V.id}/share`);
    const url = location.origin + r.share_url;
    const m = modal(`${modalHead('Share this video')}<div class="modal-b"><p>Anyone with this link can watch and download version ${V.number}. Nobody can edit it.</p>
      <div class="copybox"><input class="inp" readonly value="${esc(url)}"><button class="btn accent" data-copy>${icon('copy')}Copy</button></div>
      <div style="margin-top:12px"><a class="btn small" href="${esc(url)}" target="_blank" rel="noopener">Open the page</a></div></div>`);
    m.el.querySelector('[data-copy]').onclick = () => copy(url);
    m.el.querySelector('input').onfocus = e => e.target.select();
    refresh();
  } catch (e) { toast(e.message, true); }
};
async function showMetadata() {
  closeMenu();
  const m = modal(`${modalHead('Title, description & hashtags')}<div class="modal-b"><div class="welcome" style="padding:20px"><div class="ring"></div>Writing them…</div></div>`, {wide: true});
  try {
    const d = await api(`/api/projects/${PID}/versions/${exportTarget().id}/metadata`);
    const blocks = [['Title', d.title], ['Description', d.description], ['Hashtags', (d.hashtags || []).join(' ')]];
    m.el.querySelector('.modal-b').innerHTML = blocks.map(([k, v], i) => `<div class="meta-block"><small>${k}</small>${esc(v)}<button class="btn small" data-i="${i}">${icon('copy')}</button></div>`).join('');
    m.el.querySelectorAll('[data-i]').forEach(b => b.onclick = () => copy(blocks[+b.dataset.i][1]));
  } catch (e) { m.el.querySelector('.modal-b').innerHTML = `<p>${esc(e.message)}</p>`; }
}

// ---- brand kit + saved styles
$('#brandBtn').onclick = async () => {
  document.body.classList.remove('nav-open');
  let b = {}, styles = [];
  try { [b, styles] = await Promise.all([api('/api/brand'), api('/api/styles').catch(() => [])]); } catch (e) { if (e.message === 'locked') return; }
  const opt = (list, val) => ['', ...list].map(o => `<option value="${o}" ${o === (val || '') ? 'selected' : ''}>${o ? o.replace('_', ' & ') : 'Default'}</option>`).join('');
  const music = (META.music || []).map(t => t.id).filter(x => x !== 'custom');
  const m = modal(`${modalHead('Brand kit')}<div class="modal-b">
    <p>Your look, applied with one message: say "use my brand kit" on any video.</p>
    <div class="field"><label>Caption style</label><select class="inp" id="b_caption_style">${opt(META.caption_styles || ['pop', 'karaoke', 'bold', 'boxed', 'minimal'], b.caption_style)}</select></div>
    <div class="field"><label>Highlight colour</label><div class="inline"><input type="color" id="b_highlight_color" value="${esc(b.highlight_color || '#ffe600')}" style="width:44px;height:36px;border:0;background:none;padding:0"><span class="tool-note" style="margin:0">Used for the active caption word</span></div></div>
    <div class="field"><label>Music</label><select class="inp" id="b_music_track">${opt(music.length ? music : ['upbeat', 'chill', 'cinematic'], b.music_track)}</select></div>
    <div class="field"><label>Colour look</label><select class="inp" id="b_look">${opt(['cinematic', 'warm', 'cool', 'vintage', 'vibrant', 'moody', 'teal_orange', 'pastel', 'bw'], b.look)}</select></div>
    <div class="field"><label>End card text</label><input class="inp" id="b_cta_text" placeholder="Follow for more" value="${esc(b.cta_text || '')}"></div>
    <label class="switch"><input type="checkbox" id="b_apply_to_new" ${b.apply_to_new ? 'checked' : ''}>Use it on every new video automatically</label>
    <div class="side-label" style="padding:18px 0 6px">Saved styles</div>
    <div>${styles.length ? styles.map(s => `<button class="chip" data-style="${esc(s.name)}" style="margin:0 6px 6px 0">${esc(s.name)}</button>`).join('') : '<p class="tool-note">None yet. In any video, say "save this style as Clean" to keep its look.</p>'}</div>
    </div><div class="modal-f"><button class="btn" data-close>Cancel</button><button class="btn accent" id="saveBrand">Save brand kit</button></div>`);
  m.el.querySelectorAll('[data-style]').forEach(c => c.onclick = () => {
    m.close();
    if (PID) CHATCAP.set(`use style ${c.dataset.style}`); else toast('Open a video, then say "use style ' + c.dataset.style + '"');
  });
  m.el.querySelector('#saveBrand').onclick = async () => {
    const out = {};
    ['caption_style', 'highlight_color', 'music_track', 'look', 'cta_text'].forEach(k => { const v = m.el.querySelector('#b_' + k).value; if (v) out[k] = v; });
    out.apply_to_new = m.el.querySelector('#b_apply_to_new').checked;
    try { await put('/api/brand', out); m.close(); toast('Brand kit saved'); } catch (e) { toast(e.message, true); }
  };
};

// ---- layout: sidebar drawer, mobile chat/video switch, drag and drop
$$('[data-nav]').forEach(b => b.onclick = () => document.body.classList.toggle('nav-open'));
$('#scrim').onclick = () => document.body.classList.remove('nav-open');
$('#newBtn').onclick = () => { go(null); document.body.classList.remove('nav-open'); };
function setView(v) {
  document.body.classList.toggle('view-video', v === 'video');
  $$('#seg button').forEach(b => b.classList.toggle('on', b.dataset.view === v));
  if (v === 'video') $('#segDot').classList.add('hidden');
}
$$('#seg button').forEach(b => b.onclick = () => setView(b.dataset.view));

let dragDepth = 0, cover = null;
addEventListener('dragenter', e => {
  if (![...(e.dataTransfer?.types || [])].includes('Files')) return;
  e.preventDefault(); dragDepth++;
  if (!cover) { cover = document.createElement('div'); cover.className = 'drop-cover'; cover.innerHTML = `<div>Drop to add${PID ? '' : ' your clips'}<small>${PID ? 'Videos start a new project. Images pop in, audio becomes the music.' : 'Videos and photos, as many as you like'}</small></div>`; document.body.appendChild(cover); }
});
addEventListener('dragover', e => e.preventDefault());
addEventListener('dragleave', () => { if (--dragDepth <= 0 && cover) { cover.remove(); cover = null; dragDepth = 0; } });
addEventListener('drop', e => {
  e.preventDefault(); dragDepth = 0; if (cover) { cover.remove(); cover = null; }
  const fs = [...(e.dataTransfer?.files || [])]; if (!fs.length) return;
  if (PID) { const f = fs[0]; if (f.type.startsWith('image/')) return uploadAsset('image', f); if (f.type.startsWith('audio/')) return uploadAsset('music', f); go(null); }
  setTimeout(() => attachToHome(fs), 60);
});

// keep the project list fresh (statuses change while you work)
setInterval(() => { if (!document.hidden) loadProjects(); }, 15000);

paintIcons();
loadMeta().then(() => { loadProjects(); route(); });
