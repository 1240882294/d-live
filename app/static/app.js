const $ = (id) => document.getElementById(id);
const video = $('video');

let hls = null;
let currentSrc = '';
let lastItemsJson = '';
let toastTimer = null;

function esc(text) {
  return String(text ?? '').replace(/[&<>"']/g, (c) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
  }[c]));
}

function toast(msg) {
  const el = $('toast');
  el.textContent = msg;
  el.classList.add('show');
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => el.classList.remove('show'), 2600);
}

function fmt(sec) {
  sec = Math.max(0, Math.floor(sec || 0));
  const m = String(Math.floor(sec / 60)).padStart(2, '0');
  const s = String(sec % 60).padStart(2, '0');
  return `${m}:${s}`;
}

function attachStream(url) {
  if (!url || url === currentSrc) return;
  currentSrc = url;
  if (hls) { hls.destroy(); hls = null; }
  video.pause();
  video.removeAttribute('src');
  video.load();

  if (url.includes('.m3u8')) {
    if (window.Hls && Hls.isSupported()) {
      hls = new Hls({ lowLatencyMode: true, backBufferLength: 30, maxBufferLength: 20 });
      hls.loadSource(url);
      hls.attachMedia(video);
      hls.on(Hls.Events.MANIFEST_PARSED, () => video.play().catch(() => {}));
      hls.on(Hls.Events.ERROR, (_evt, data) => {
        if (data.fatal) {
          toast('播放中断，3 秒后尝试重连');
          setTimeout(() => { currentSrc = ''; attachStream(url); }, 3000);
        }
      });
    } else if (video.canPlayType('application/vnd.apple.mpegurl')) {
      video.src = url;
      video.play().catch(() => {});
    } else {
      $('playerOverlay').textContent = '当前浏览器不支持 HLS 播放';
    }
  } else {
    video.src = url;
    video.play().catch(() => {});
  }
}

function renderPlaylist(items, activeId) {
  const json = JSON.stringify(items);
  if (json === lastItemsJson) return;
  lastItemsJson = json;
  const ul = $('playlist');
  $('itemCount').textContent = items.length;
  if (!items.length) {
    ul.innerHTML = '<li class="empty">播放列表为空。可粘贴链接添加，或开启上方「自动发现直播」由系统随机拉取。</li>';
    return;
  }
  ul.innerHTML = items.map((it) => {
    const active = it.id === activeId;
    const badge = it.kind === 'page' ? '直播链接' : it.kind.toUpperCase();
    return `<li class="${active ? 'active' : ''}">
      <div class="pl-info">
        <div class="pl-name">${esc(it.name || it.input)}</div>
        <div class="pl-url">${esc(it.input)}</div>
      </div>
      <span class="badge">${badge}</span>
      <button class="icon-btn" title="立即播放" data-act="play" data-id="${esc(it.id)}">▶</button>
      <button class="icon-btn" title="删除" data-act="del" data-id="${esc(it.id)}">✕</button>
    </li>`;
  }).join('');

  ul.querySelectorAll('button[data-act]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const id = btn.dataset.id;
      try {
        if (btn.dataset.act === 'play') {
          await api(`/api/items/${encodeURIComponent(id)}/play`, { method: 'POST' });
          toast('已切换');
        } else {
          await api(`/api/items/${encodeURIComponent(id)}`, { method: 'DELETE' });
          toast('已删除');
        }
        refresh();
      } catch (e) { toast(e.message); }
    });
  });
}

async function api(path, options = {}) {
  const opts = { headers: { 'Content-Type': 'application/json' }, ...options };
  const res = await fetch(path, opts);
  if (!res.ok) {
    let detail = res.statusText;
    try { detail = (await res.json()).detail || detail; } catch (_) {}
    throw new Error(detail);
  }
  return res.json();
}

function applySettingsUI(s) {
  const auto = $('autoRotate');
  const sec = $('rotateSeconds');
  const q = $('quality');
  const ad = $('autoDiscover');
  const cat = $('discoverCategory');
  if (document.activeElement !== auto) auto.checked = s.auto_rotate;
  if (document.activeElement !== sec) sec.value = s.rotate_seconds;
  if (document.activeElement !== q) q.value = s.quality;
  if (document.activeElement !== ad) ad.checked = !!s.auto_discover;
  if (document.activeElement !== cat) cat.value = s.discover_category || 'game';
  cat.disabled = !s.auto_discover;
  $('btnShuffle').disabled = !s.auto_discover;
}

function render(s) {
  const pill = $('statusPill');
  pill.textContent = s.running ? '后台播放中' : (s.message || '已停止');
  pill.className = 'status-pill ' + (s.running ? 'live' : 'off');

  applySettingsUI(s);

  const c = s.current;
  if (c) {
    $('npTitle').textContent = c.name || c.anchor_name || '未命名直播';
    $('npAnchor').textContent = c.anchor_name || '未知主播';
    $('npQuality').textContent = c.quality || '原始画质';
    $('npHost').textContent = c.stream_host || c.kind;
    const elapsed = c.elapsed || 0;
    $('npElapsed').textContent = fmt(elapsed);
    $('npRemaining').textContent = s.auto_rotate ? `轮播剩余 ${fmt(c.remaining || 0)}` : '轮播已关闭';
    const pct = s.auto_rotate
      ? Math.min(100, (elapsed / Math.max(1, s.rotate_seconds)) * 100)
      : (s.running ? 100 : 0);
    $('progressBar').style.width = pct + '%';
    const err = c.error && c.error !== '播放中' ? c.error : '';
    $('errorBox').hidden = !err;
    $('errorBox').textContent = err;
    $('playerOverlay').style.display = s.running ? 'none' : 'grid';
    $('playerOverlay').textContent = s.running ? '' : (err || s.message || '等待播放…');
    attachStream(c.hls_url);
  } else {
    $('npTitle').textContent = '未选择直播';
    $('npAnchor').textContent = '—';
    $('npQuality').textContent = '—';
    $('npHost').textContent = '—';
    $('npElapsed').textContent = '00:00';
    $('npRemaining').textContent = '轮播剩余 —';
    $('progressBar').style.width = '0%';
    $('errorBox').hidden = true;
    $('playerOverlay').style.display = 'grid';
    $('playerOverlay').textContent = s.message || '播放列表为空';
    if (hls) { hls.destroy(); hls = null; }
    currentSrc = '';
    video.removeAttribute('src');
    video.load();
  }
  renderPlaylist(s.items || [], c && c.id);
}

async function refresh() {
  try {
    const s = await api('/api/status');
    render(s);
  } catch (e) {
    $('statusPill').textContent = '连接失败';
    $('statusPill').className = 'status-pill off';
  }
}

async function pushSettings(patch) {
  try {
    await api('/api/settings', { method: 'PUT', body: JSON.stringify(patch) });
    refresh();
  } catch (e) { toast(e.message); }
}

$('btnPrev').onclick = async () => { await api('/api/control/previous', { method: 'POST' }); toast('上一条'); refresh(); };
$('btnNext').onclick = async () => {
  if ($('autoDiscover').checked) {
    await api('/api/control/shuffle', { method: 'POST' });
    toast('正在随机更换直播…');
  } else {
    await api('/api/control/next', { method: 'POST' });
    toast('下一条');
  }
  refresh();
};
$('btnPlay').onclick = async () => { await api('/api/control/play', { method: 'POST' }); toast('继续播放'); refresh(); };
$('btnPause').onclick = async () => { await api('/api/control/pause', { method: 'POST' }); toast('后台已停止'); refresh(); };
$('btnMute').onclick = () => {
  video.muted = !video.muted;
  $('btnMute').textContent = video.muted ? '取消静音' : '静音';
};

$('autoRotate').onchange = (e) => pushSettings({ auto_rotate: e.target.checked });
$('rotateSeconds').onchange = (e) => pushSettings({ rotate_seconds: Number(e.target.value) });
$('quality').onchange = (e) => pushSettings({ quality: e.target.value });
$('autoDiscover').onchange = (e) => pushSettings({ auto_discover: e.target.checked });
$('discoverCategory').onchange = (e) => pushSettings({ discover_category: e.target.value });
$('btnShuffle').onclick = async () => {
  try {
    await api('/api/control/shuffle', { method: 'POST' });
    toast('正在随机更换直播…');
    refresh();
  } catch (e) { toast(e.message); }
};

$('addForm').onsubmit = async (e) => {
  e.preventDefault();
  const input = $('inputUrl').value.trim();
  const name = $('inputName').value.trim();
  if (!input) return;
  try {
    await api('/api/items', { method: 'POST', body: JSON.stringify({ input, name }) });
    $('inputUrl').value = '';
    $('inputName').value = '';
    toast('已加入播放列表');
    refresh();
  } catch (err) { toast(err.message); }
};

setInterval(refresh, 1500);
refresh();
