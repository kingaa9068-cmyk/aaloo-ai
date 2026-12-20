'use strict';
const $ = s => document.querySelector(s);
const log = $('#log'), box = $('#msg'), chip = $('#chip');
// Only these apps can be opened (https links open the installed app on phones).
const APPS = {
  whatsapp: 'https://wa.me/', youtube: 'https://www.youtube.com/', instagram: 'https://www.instagram.com/',
  maps: 'https://maps.google.com/', gmail: 'mailto:', telegram: 'https://t.me/',
  spotify: 'https://open.spotify.com/', facebook: 'https://www.facebook.com/'
};
const HINTS = { chat: 'Message Aaloo AI', math: 'Type a maths problem or attach a photo', image: 'Describe the image to create' };
let mode = 'chat', history = [], pendingImg = null, speak = false, busy = false;

function showLogin() { $('#login').classList.add('show'); $('#code').focus(); }

async function api(path, body) {
  const ctl = new AbortController(), timer = setTimeout(() => ctl.abort(), 140000);
  try {
    const r = await fetch(path, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body || {}), signal: ctl.signal
    });
    const d = await r.json().catch(() => ({}));
    if (r.status === 401 && path !== '/api/login') showLogin();
    if (!r.ok) throw new Error(d.error || 'Something went wrong. Please try again.');
    return d;
  } catch (e) {
    if (e.name === 'AbortError') throw new Error('That took too long. Please try again.');
    if (e instanceof TypeError) throw new Error('Could not reach the server. Check your internet connection.');
    throw e;
  } finally { clearTimeout(timer); }
}

function addMsg(cls, text) {
  const hero = $('#hero'); if (hero) hero.remove();
  const el = document.createElement('div');
  el.className = 'm ' + cls; el.textContent = text;
  log.appendChild(el); log.scrollTop = log.scrollHeight;
  return el;
}

// Rolling potato chip shown while the AI is working.
function loader(label) {
  const el = addMsg('ai typing', '');
  el.innerHTML = '<span class="roll"><svg class="chipsvg"><use href="#chip"/></svg><i></i></span> ';
  el.append(label);
  return el;
}

const stripActions = t => t.replace(/\[\[ACTION:\{.*?\}\]\]/gs, '').trim();
const isIOS = /iPhone|iPad|iPod/.test(navigator.userAgent);

function actionLink(a) {
  const num = String(a.to || '').replace(/[\s-]/g, '');
  const ok = /^\+?\d{6,15}$/.test(num);
  const app = String(a.app || '').toLowerCase();
  let href, label, web = false;
  if (a.type === 'call' && ok) { href = 'tel:' + num; label = 'Call ' + num; }
  else if (a.type === 'sms' && ok) {
    href = 'sms:' + num + (isIOS ? '&' : '?') + 'body=' + encodeURIComponent(String(a.body || '').slice(0, 500));
    label = 'Send SMS to ' + num;
  }
  else if (a.type === 'open' && APPS[app]) { href = APPS[app]; label = 'Open ' + app; web = href.startsWith('https'); }
  else return null;
  const el = document.createElement('a');
  el.className = 'act'; el.href = href; el.textContent = label;
  if (web) { el.target = '_blank'; el.rel = 'noopener noreferrer'; }
  return el;
}

function addAI(reply) {
  const acts = [];
  reply.replace(/\[\[ACTION:(\{.*?\})\]\]/gs, (_, j) => { try { acts.push(JSON.parse(j)); } catch (e) { } return ''; });
  const el = addMsg('ai', stripActions(reply) || 'Tap the button to continue.');
  acts.slice(0, 3).forEach(a => { const l = a && actionLink(a); if (l) el.appendChild(l); });
  log.scrollTop = log.scrollHeight;
}

function addImage(d) {
  const el = addMsg('ai', '');
  const src = `data:${d.mime};base64,${d.image}`;
  const img = document.createElement('img'); img.src = src; img.alt = 'Generated image';
  const dl = document.createElement('a');
  dl.className = 'act'; dl.href = src; dl.download = 'aaloo-ai-image'; dl.textContent = 'Save image';
  el.append(img, dl); log.scrollTop = log.scrollHeight;
}

async function say(reply) {
  const text = stripActions(reply); if (!text) return;
  try {
    const d = await api('/api/tts', { text, lang: $('#lang').value });
    await new Audio(`data:${d.mime};base64,${d.audio}`).play();
  } catch (e) { addMsg('err', e.message); }
}

async function send() {
  const text = box.value.trim();
  if (busy || (!text && !pendingImg) || (mode === 'image' && !text)) return;
  busy = true; document.body.classList.add('thinking');
  const img = pendingImg; clearImg();
  box.value = ''; autosize();
  const shown = text || 'Please look at this photo and help me with it.';
  const u = addMsg('user', shown);
  if (img) { const t = document.createElement('img'); t.src = img; t.alt = 'Your photo'; u.appendChild(t); }
  const wait = loader(mode === 'image' ? 'Creating your image…' : 'Thinking…');
  try {
    if (mode === 'image') {
      const d = await api('/api/image', { prompt: text });
      wait.remove(); addImage(d);
    } else {
      history.push({ role: 'user', content: shown });
      try {
        const d = await api('/api/chat', { messages: history.slice(-20), mode, image: img });
        history.push({ role: 'assistant', content: d.reply });
        wait.remove(); addAI(d.reply);
        if (speak) say(d.reply);
      } catch (e) { history.pop(); throw e; }
    }
  } catch (e) { wait.remove(); addMsg('err', e.message); }
  finally { busy = false; document.body.classList.remove('thinking'); }
}

async function shrink(file) {
  const bmp = await createImageBitmap(file);
  const s = Math.min(1, 1280 / Math.max(bmp.width, bmp.height));
  const c = document.createElement('canvas');
  c.width = Math.round(bmp.width * s); c.height = Math.round(bmp.height * s);
  c.getContext('2d').drawImage(bmp, 0, 0, c.width, c.height);
  return c.toDataURL('image/jpeg', 0.85);
}

function clearImg() { pendingImg = null; chip.hidden = true; chip.textContent = ''; $('#file').value = ''; }

$('#file').onchange = async e => {
  const f = e.target.files[0]; if (!f) return;
  if (!f.type.startsWith('image/')) { addMsg('err', 'Please choose an image file.'); return; }
  try {
    pendingImg = await shrink(f);
    chip.textContent = 'Photo attached ';
    const x = document.createElement('button'); x.type = 'button'; x.textContent = 'Remove'; x.onclick = clearImg;
    chip.appendChild(x); chip.hidden = false;
    if (mode === 'image') setMode('chat');
  } catch (err) { addMsg('err', 'Could not read that photo. Try another one.'); }
};
$('#attach').onclick = () => $('#file').click();

function setMode(m) {
  mode = m;
  document.querySelectorAll('nav button').forEach(b => b.setAttribute('aria-selected', b.dataset.mode === m));
  box.placeholder = HINTS[m];
  if (m === 'image') clearImg();
}
document.querySelectorAll('nav button').forEach(b => b.onclick = () => setMode(b.dataset.mode));

$('#voice').onclick = e => { speak = !speak; e.currentTarget.setAttribute('aria-pressed', speak); };

const SR = window.SpeechRecognition || window.webkitSpeechRecognition;
if (!SR) { $('#mic').hidden = true; }
else {
  const rec = new SR();
  rec.onresult = e => { box.value = e.results[0][0].transcript; autosize(); };
  rec.onend = () => $('#mic').classList.remove('on');
  rec.onerror = () => $('#mic').classList.remove('on');
  $('#mic').onclick = () => {
    try { rec.lang = $('#lang').value; rec.start(); $('#mic').classList.add('on'); } catch (e) { rec.stop(); }
  };
}

function autosize() { box.style.height = 'auto'; box.style.height = Math.min(box.scrollHeight, 140) + 'px'; }
box.oninput = autosize;
box.onkeydown = e => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } };
$('#f').onsubmit = e => { e.preventDefault(); send(); };

$('#lf').onsubmit = async e => {
  e.preventDefault();
  try {
    await api('/api/login', { code: $('#code').value });
    $('#code').value = ''; $('#le').textContent = ''; $('#login').classList.remove('show');
  } catch (err) { $('#le').textContent = err.message; }
};

document.querySelectorAll('.sug').forEach(b => b.onclick = () => {
  if (b.dataset.act === 'photo') { setMode('chat'); $('#file').click(); return; }
  setMode(b.dataset.mode); box.value = b.dataset.text; autosize(); box.focus();
});

fetch('/api/status').then(r => r.json()).then(s => { if (!s.authed) showLogin(); }).catch(showLogin);
