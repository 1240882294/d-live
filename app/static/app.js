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
  const ac = $('androidClient');
  const se = $('scheduleEnabled');
  const ss = $('scheduleStart');
  const sp = $('scheduleStop');
  if (document.activeElement !== auto) auto.checked = s.auto_rotate;
  if (document.activeElement !== sec) sec.value = s.rotate_seconds;
  if (document.activeElement !== q) q.value = s.quality;
  if (document.activeElement !== ad) ad.checked = !!s.auto_discover;
  if (document.activeElement !== cat) cat.value = s.discover_category || 'game';
  if (document.activeElement !== ac) ac.checked = s.android_client !== false;
  if (document.activeElement !== se) se.checked = !!s.schedule_enabled;
  if (document.activeElement !== ss) ss.value = s.schedule_start || '08:00';
  if (document.activeElement !== sp) sp.value = s.schedule_stop || '23:00';
  cat.disabled = !s.auto_discover;
  $('btnShuffle').disabled = !s.auto_discover;
  ss.disabled = !s.schedule_enabled;
  sp.disabled = !s.schedule_enabled;

  // 计划任务状态徽标与下次切换提示
  const badge = $('schedBadge');
  const hint = $('schedHint');
  if (!s.schedule_enabled) {
    badge.textContent = '未启用';
    badge.className = 'tag';
    hint.textContent = '启用后，每天到点自动开始/停止后台拉流（时区跟随容器，默认北京时间）。支持跨天，如 22:00 → 02:00。';
  } else {
    const inWin = !!s.in_schedule_window;
    badge.textContent = inWin ? '播放时段内' : '已到关闭时段';
    badge.className = 'tag ' + (inWin ? 'tag-on' : 'tag-off');
    let text = `时段 ${s.schedule_start} – ${s.schedule_stop}，当前${inWin ? '允许播放' : '已停止拉流'}。`;
    if (s.schedule_next_change) {
      text += s.schedule_next_action === 'start'
        ? ` 下次开启 ${s.schedule_next_change}。`
        : ` 下次关闭 ${s.schedule_next_change}。`;
    }
    hint.textContent = text;
  }
}

function render(s) {
  const pill = $('statusPill');
  pill.textContent = s.running ? '后台播放中' : (s.message || '已停止');
  pill.className = 'status-pill ' + (s.running ? 'live' : 'off');

  applySettingsUI(s);

  const c = s.current;
  const failure = s.last_error || '';
  if (c) {
    $('npTitle').textContent = c.name || c.anchor_name || '未命名直播';
    $('npAnchor').textContent = c.anchor_name || '未知主播';
    $('npQuality').textContent = c.quality || '原始画质';
    $('npHost').textContent = c.stream_host || c.kind;
    $('npRoom').textContent = c.room_id || '—';
    $('npQualityTag').textContent = c.quality || '原始';
    const elapsed = c.elapsed || 0;
    $('npElapsed').textContent = fmt(elapsed);
    $('npRemaining').textContent = s.auto_rotate ? `轮播剩余 ${fmt(c.remaining || 0)}` : '轮播已关闭';
    const pct = s.auto_rotate
      ? Math.min(100, (elapsed / Math.max(1, s.rotate_seconds)) * 100)
      : (s.running ? 100 : 0);
    $('progressBar').style.width = pct + '%';
    // 失败原因优先展示 last_error，其次展示当前解析/流错误
    const err = failure || (c.error && c.error !== '播放中' && c.error !== '解析中' ? c.error : '');
    $('errorBox').hidden = !err;
    $('errorBox').textContent = err ? ('拉取失败原因：' + err) : '';
    $('playerOverlay').style.display = s.running ? 'none' : 'grid';
    $('playerOverlay').textContent = s.running ? '' : (err ? '拉取失败' : (s.message || '等待播放…'));
    attachStream(c.hls_url);
  } else {
    $('npTitle').textContent = '未选择直播';
    $('npAnchor').textContent = '—';
    $('npQuality').textContent = '—';
    $('npHost').textContent = '—';
    $('npRoom').textContent = '—';
    $('npQualityTag').textContent = '—';
    $('npElapsed').textContent = '00:00';
    $('npRemaining').textContent = '轮播剩余 —';
    $('progressBar').style.width = '0%';
    $('errorBox').hidden = !failure;
    $('errorBox').textContent = failure ? ('拉取失败原因：' + failure) : '';
    $('playerOverlay').style.display = 'grid';
    $('playerOverlay').textContent = failure ? '拉取失败' : (s.message || '播放列表为空');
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
$('androidClient').onchange = (e) => pushSettings({ android_client: e.target.checked });
$('scheduleEnabled').onchange = (e) => pushSettings({ schedule_enabled: e.target.checked });
$('scheduleStart').onchange = (e) => {
  if (e.target.value) pushSettings({ schedule_start: e.target.value });
};
$('scheduleStop').onchange = (e) => {
  if (e.target.value) pushSettings({ schedule_stop: e.target.value });
};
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

let lastLogSeq = 0;

function levelClass(level) {
  if (level === 'ERROR') return 'log-error';
  if (level === 'WARN') return 'log-warn';
  if (level === 'INFO') return 'log-info';
  return 'log-other';
}

function renderLogs(logs) {
  if (!logs || !logs.length) return;
  const box = $('logBox');
  const empty = box.querySelector('.log-empty');
  if (empty) empty.remove();
  for (const e of logs) {
    const line = document.createElement('div');
    line.className = 'log-line ' + levelClass(e.level);
    const src = e.source && e.source !== 'app' ? ` <span class="log-src">[${esc(e.source)}]</span>` : '';
    line.innerHTML = `<span class="log-time">${esc(e.time)}</span> <span class="log-level">${esc(e.level)}</span>${src} ${esc(e.message)}`;
    box.appendChild(line);
    lastLogSeq = Math.max(lastLogSeq, e.seq || 0);
  }
  // 只保留最近 200 行，避免 DOM 无限增长
  while (box.children.length > 200) box.removeChild(box.firstChild);
  box.scrollTop = box.scrollHeight;
}

async function pullLogs() {
  try {
    const r = await api(`/api/logs?after=${lastLogSeq}&limit=120`);
    renderLogs(r.logs || []);
  } catch (_) { /* 日志拉取失败静默处理 */ }
}

$('btnClearLog').onclick = async () => {
  try {
    await api('/api/logs/clear', { method: 'POST' });
    $('logBox').innerHTML = '<div class="log-empty">日志已清空</div>';
    lastLogSeq = 0;
  } catch (e) { toast(e.message); }
};

setInterval(refresh, 1500);
setInterval(pullLogs, 2000);
refresh();
pullLogs();
