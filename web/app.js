/* daunrodo —— 前端逻辑（原生 JS，无依赖） */
(() => {
  'use strict';

  const $ = (sel, root = document) => root.querySelector(sel);
  const $$ = (sel, root = document) => [...root.querySelectorAll(sel)];

  const STATUS = {
    queued: '排队中',
    resolving: '解析中',
    downloading: '下载中',
    merging: '合并中',
    done: '已完成',
    error: '失败',
    canceled: '已取消',
  };

  const state = {
    items: [],
    music: [],
    xhs: [],
    tasks: [],
    status: null,
    timer: null,
    mode: 'video',
    source: 'video',
  };

  /* ---------------------------------------------------------- 工具 */
  const fmtBytes = (n) => {
    n = Number(n) || 0;
    if (n < 1024) return n + ' B';
    const units = ['KB', 'MB', 'GB', 'TB'];
    let i = -1;
    do { n /= 1024; i++; } while (n >= 1024 && i < units.length - 1);
    return n.toFixed(n >= 100 ? 0 : 1) + ' ' + units[i];
  };

  const fmtSpeed = (n) => (n > 0 ? fmtBytes(n) + '/s' : '');

  const fmtEta = (s) => {
    s = Math.max(0, Math.round(Number(s) || 0));
    if (!s) return '';
    if (s < 60) return s + ' 秒';
    const m = Math.floor(s / 60);
    if (m < 60) return m + ' 分 ' + (s % 60) + ' 秒';
    return Math.floor(m / 60) + ' 小时 ' + (m % 60) + ' 分';
  };

  const fmtDur = (sec) => {
    sec = Math.max(0, Math.round(Number(sec) || 0));
    const h = Math.floor(sec / 3600);
    const m = Math.floor((sec % 3600) / 60);
    const s = sec % 60;
    const pad = (x) => String(x).padStart(2, '0');
    return h ? `${h}:${pad(m)}:${pad(s)}` : `${m}:${pad(s)}`;
  };

  const esc = (s) => String(s == null ? '' : s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;').replace(/'/g, '&#39;');

  const coverSrc = (url) => (url ? '/api/cover?url=' + encodeURIComponent(url) : '');

  /* 本地偏好：统一加 daunrodo- 前缀，并兼容旧版 bili- 的键 */
  const store = {
    get(key, fallback) {
      try {
        const v = localStorage.getItem('daunrodo-' + key);
        if (v !== null) return v;
        const old = localStorage.getItem('bili-' + key);
        if (old !== null) {
          localStorage.setItem('daunrodo-' + key, old);
          return old;
        }
      } catch (e) {}
      return fallback;
    },
    set(key, value) {
      try { localStorage.setItem('daunrodo-' + key, String(value)); } catch (e) {}
    },
  };


  async function api(path, body) {
    const opts = { method: body ? 'POST' : 'GET', headers: {} };
    if (body) {
      opts.headers['Content-Type'] = 'application/json';
      opts.body = JSON.stringify(body);
    }
    const res = await fetch(path, opts);
    const data = await res.json().catch(() => ({}));
    if (!res.ok || data.ok === false) throw new Error(data.error || '请求失败');
    return data;
  }

  function toast(message, kind = '') {
    const el = document.createElement('div');
    el.className = 'toast ' + kind;
    el.textContent = message;
    $('#toasts').appendChild(el);
    setTimeout(() => {
      el.style.transition = 'opacity .22s ease, transform .22s ease';
      el.style.opacity = '0';
      el.style.transform = 'translateY(4px)';
      setTimeout(() => el.remove(), 240);
    }, 3000);
  }

  /* ---------------------------------------------------------- 主题 */
  const systemDark = () => !!(window.matchMedia
    && window.matchMedia('(prefers-color-scheme: dark)').matches);

  function themePref() {
    const p = store.get('theme', 'auto');
    return p === 'light' || p === 'dark' ? p : 'auto';
  }

  function syncThemeSeg() {
    const pref = themePref();
    $$('#themeSeg .seg-btn').forEach((b) => b.classList.toggle('on', b.dataset.theme === pref));
  }

  function applyTheme(pref, persist = true) {
    const wanted = pref === 'light' || pref === 'dark' ? pref : 'auto';
    const resolved = wanted === 'auto' ? (systemDark() ? 'dark' : 'light') : wanted;
    document.documentElement.dataset.theme = resolved;
    document.documentElement.dataset.themePref = wanted;
    if (persist) store.set('theme', wanted);
    syncThemeSeg();
  }

  function toggleTheme() {
    applyTheme(document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark');
  }

  if (window.matchMedia) {
    const mq = window.matchMedia('(prefers-color-scheme: dark)');
    const onChange = () => { if (themePref() === 'auto') applyTheme('auto'); };
    if (mq.addEventListener) mq.addEventListener('change', onChange);
    else if (mq.addListener) mq.addListener(onChange);
  }

  /* ---------------------------------------------------------- 链接 */
  function collectLinks(text) {
    const out = [];
    const seen = new Set();
    const push = (v) => {
      const k = v.toLowerCase();
      if (v && !seen.has(k)) { seen.add(k); out.push(v); }
    };
    for (const token of text.split(/[\s,，、;；]+/)) {
      if (!token) continue;
      if (/^https?:\/\//i.test(token)) {
        push(token.replace(/[)\]}>'"。，]+$/, ''));
      } else if (/^BV[0-9A-Za-z]{10}$/i.test(token)) {
        push(token);
      } else if (/^av\d+$/i.test(token)) {
        push(token);
      } else {
        const m = token.match(/bilibili\.com\/video\/(BV[0-9A-Za-z]{10})/i);
        if (m) push(m[0]);
      }
    }
    return out;
  }

  async function doParse() {
    if (state.source === 'music') { doMusicSearch(); return; }
    if (state.source === 'xhs') { doXhsParse(); return; }
    const text = $('#urlInput').value.trim();
    if (!text) { $('#urlInput').focus(); toast('先粘贴视频链接'); return; }
    const urls = collectLinks(text);
    if (!urls.length) { toast('没有识别到视频链接', 'err'); return; }

    const btn = $('#btnParse');
    btn.disabled = true;
    $('#parseSpinner').classList.remove('hidden');
    try {
      const data = await api('/api/parse', { urls });
      addItems(data.items || []);
      const bad = (data.items || []).filter((i) => !i.ok);
      if (bad.length) toast(bad[0].error || `${bad.length} 个链接解析失败`, 'err');
    } catch (err) {
      toast(err.message, 'err');
    } finally {
      btn.disabled = false;
      $('#parseSpinner').classList.add('hidden');
    }
  }

  /* ---------------------------------------------------------- 音乐 */
  async function doMusicSearch() {
    const text = $('#urlInput').value.trim();
    if (!text) { $('#urlInput').focus(); toast('输入歌名，或粘贴网易云链接'); return; }
    const btn = $('#btnParse');
    btn.disabled = true;
    $('#parseSpinner').classList.remove('hidden');
    try {
      const data = await api('/api/music/parse', { text });
      state.music = (data.songs || []).map((s) => ({ ...s, on: data.kind === 'song' }));
      renderMusic();
      if (!state.music.length) toast('没有搜到歌曲', 'err');
      else if (data.kind === 'search') toast(`找到 ${state.music.length} 首`, 'ok');
      else toast(`已载入 ${state.music.length} 首`, 'ok');
    } catch (err) {
      toast(err.message, 'err');
    } finally {
      btn.disabled = false;
      $('#parseSpinner').classList.add('hidden');
    }
  }

  function renderMusic() {
    const has = state.music.length > 0;
    $('#musicSection').classList.toggle('hidden', state.source !== 'music' || !has);
    $('#musicCount').textContent = state.music.length;
    const list = $('#musicResults');
    list.innerHTML = '';
    if (!has) return;
    state.music.forEach((s, i) => {
      const row = document.createElement('div');
      row.className = 'mresult' + (s.on ? ' is-on' : '');
      row.dataset.idx = i;
      row.innerHTML = `
        <span class="check"></span>
        <div class="mcover">${s.cover ? `<img loading="lazy" src="${coverSrc(s.cover)}" alt="">` : ''}</div>
        <div class="mbody">
          <div class="mname" title="${esc(s.name)}">${esc(s.name)}</div>
          <div class="mmeta">${esc(s.artists || '未知歌手')}${s.album ? ' · ' + esc(s.album) : ''}</div>
        </div>
        <span class="mdur">${fmtDur(s.duration)}</span>
        ${s.vip ? '<span class="qtag vip">VIP</span>' : '<span></span>'}`;
      list.appendChild(row);
    });
    updateMusicBtn();
  }

  function updateMusicBtn() {
    const n = state.music.filter((s) => s.on).length;
    const btn = $('#btnMusicDownload');
    btn.textContent = n ? `下载 (${n})` : '下载';
    btn.disabled = !n;
  }

  async function doMusicDownload() {
    const items = state.music
      .filter((s) => s.on)
      .map((s) => ({
        id: s.id, name: s.name, artists: s.artists,
        album: s.album, cover: s.cover, duration: s.duration,
      }));
    if (!items.length) { toast('先选中要下载的歌曲'); return; }
    const btn = $('#btnMusicDownload');
    btn.disabled = true;
    try {
      const data = await api('/api/music/tasks', { items, level: $('#musicLevelSel').value });
      toast(`已加入 ${data.created.length} 首歌`, 'ok');
      state.music.forEach((s) => { s.on = false; });
      renderMusic();
      poll();
    } catch (err) {
      toast(err.message, 'err');
      btn.disabled = false;
    }
  }

  const SOURCE_META = {
    video: {
      sub: '粘贴 B 站链接，选好画质，剩下的交给面板。',
      btn: '解析', rows: 2,
      hint: '支持 BV / av / b23.tv 短链 / 分 P 链接，Ctrl + Enter 直接解析',
      placeholder: '粘贴视频链接，支持一次多个（每行一个）',
    },
    music: {
      sub: '搜歌名或贴网易云链接，选音质后下载。',
      btn: '搜索', rows: 1,
      hint: '支持歌曲 / 歌单 / 专辑链接，或直接搜歌名、歌手',
      placeholder: '输入歌名 / 歌手，或粘贴网易云歌曲、歌单链接',
    },
    xhs: {
      sub: '贴小红书笔记链接，图片和视频一起打包下来。',
      btn: '解析', rows: 2,
      hint: '支持 explore / discovery 笔记链接和 xhslink 短链，可一次多个',
      placeholder: '粘贴小红书笔记链接（每行一个）',
    },
  };

  /* ---------------------------------------------------------- 小红书 */
  async function doXhsParse() {
    const text = $('#urlInput').value.trim();
    if (!text) { $('#urlInput').focus(); toast('先粘贴小红书笔记链接'); return; }
    const urls = text.split(/\s+/).filter((u) => /^https?:\/\//i.test(u));
    if (!urls.length) { toast('没找到链接（需要 http 开头的小红书笔记地址）', 'err'); return; }
    const btn = $('#btnParse');
    btn.disabled = true;
    $('#parseSpinner').classList.remove('hidden');
    try {
      const data = await api('/api/xhs/parse', { urls });
      state.xhs = (data.items || []).filter((i) => i.ok).map((i) => ({ ...i.note, on: true }));
      renderXhs();
      const bad = (data.items || []).filter((i) => !i.ok);
      if (bad.length) toast(bad[0].error || '有链接解析失败', 'err');
      else toast(`解析到 ${state.xhs.length} 条笔记`, 'ok');
    } catch (err) {
      toast(err.message, 'err');
    } finally {
      btn.disabled = false;
      $('#parseSpinner').classList.add('hidden');
    }
  }

  function renderXhs() {
    const has = state.xhs.length > 0;
    $('#xhsSection').classList.toggle('hidden', state.source !== 'xhs');
    $('#xhsResults').classList.toggle('hidden', !has);
    $('#xhsCount').textContent = state.xhs.length;
    const list = $('#xhsResults');
    list.innerHTML = '';
    if (!has) { updateXhsBtn(); return; }
    state.xhs.forEach((n, i) => {
      const imgs = n.images || [];
      const kind = n.video ? '视频' : `${imgs.length} 张图`;
      const row = document.createElement('div');
      row.className = 'mresult' + (n.on ? ' is-on' : '');
      row.dataset.idx = i;
      row.innerHTML = `
        <span class="check"></span>
        <div class="mcover">${n.cover ? `<img loading="lazy" src="${coverSrc(n.cover)}" alt="">` : ''}</div>
        <div class="mbody">
          <div class="mname" title="${esc(n.title)}">${esc(n.title)}</div>
          <div class="mmeta">${esc(n.author || '未知作者')} · ${kind}</div>
        </div>
        <span class="mdur"></span>
        <span class="qtag">${n.video ? '视频' : '图文'}</span>`;
      list.appendChild(row);
    });
    updateXhsBtn();
  }

  function updateXhsBtn() {
    const n = state.xhs.filter((x) => x.on).length;
    const btn = $('#btnXhsDownload');
    btn.textContent = n ? `下载 (${n})` : '下载';
    btn.disabled = !n;
  }

  async function doXhsDownload() {
    const items = state.xhs
      .filter((n) => n.on)
      .map((n) => ({
        title: n.title, author: n.author, cover: n.cover,
        images: n.images || [], video: n.video || '',
      }));
    if (!items.length) { toast('先选中要下载的笔记'); return; }
    const btn = $('#btnXhsDownload');
    btn.disabled = true;
    try {
      const data = await api('/api/xhs/tasks', { items });
      toast(`已加入 ${data.created.length} 个任务`, 'ok');
      state.xhs.forEach((n) => { n.on = false; });
      renderXhs();
      poll();
    } catch (err) {
      toast(err.message, 'err');
      btn.disabled = false;
    }
  }

  function switchSource(src) {    state.source = src;
    $$('#sourceTabs .tab').forEach((t) => t.classList.toggle('on', t.dataset.src === src));
    const meta = SOURCE_META[src] || SOURCE_META.video;
    $('#pageSub').textContent = meta.sub;
    $('#btnParseLabel').textContent = meta.btn;
    $('#composerHint').textContent = meta.hint;
    const input = $('#urlInput');
    input.rows = meta.rows;
    input.placeholder = meta.placeholder;
    input.style.height = '';
    try { store.set('source', src); } catch (e) {}
    updateSourceHints();
    renderResults();
    renderMusic();
    renderXhs();
    if (src === 'video') updateDownloadBtn();
    else if (src === 'music') updateMusicBtn();
    else updateXhsBtn();
  }

  function updateSourceHints() {
    const st = state.status || {};
    const m = st.music || {};
    $('#musicHint').textContent = m.available
      ? '搜索歌曲，或粘贴歌曲 / 歌单 / 专辑链接；VIP 歌曲建议在设置里填网易云 Cookie。'
      : (m.error || '音乐接口启动中，稍等一下再试…');
    const x = st.xhs || {};
    $('#xhsHint').textContent = x.logged_in
      ? '已登录小红书。粘贴笔记链接即可解析，图文会存成一个文件夹。'
      : (x.playwright === false
          ? '缺少 playwright 依赖，无法抓取小红书。'
          : '小红书网页端必须登录：先点「登录小红书」扫码，再粘贴笔记链接。');
    $('#btnXhsLogin').textContent = x.logged_in ? '重新登录' : '登录小红书';
  }

  function addItems(items) {
    for (const it of items) {
      if (!it.ok || !it.info) continue;
      const info = it.info;
      const pages = info.pages || [];
      const wanted = Math.min(Math.max(Number(it.page) || 1, 1), Math.max(pages.length, 1));
      const exists = state.items.find((x) => x.info.bvid === info.bvid);
      if (exists) { exists.on = true; continue; }
      state.items.push({ info, on: true, pagesSel: new Set([wanted]) });
    }
    renderResults();
  }

  /* ---------------------------------------------------------- 结果列表 */
  function renderResults() {
    const section = $('#resultsSection');
    if (!state.items.length || state.source !== 'video') { section.classList.add('hidden'); return; }
    section.classList.remove('hidden');
    $('#resultCount').textContent = state.items.length;

    const list = $('#results');
    list.innerHTML = '';
    state.items.forEach((item, idx) => {
      const info = item.info;
      const pages = info.pages || [];
      const multi = pages.length > 1;
      const row = document.createElement('div');
      row.className = 'result' + (item.on ? ' is-on' : '');
      row.dataset.idx = idx;
      row.innerHTML = `
        <span class="check"></span>
        <div class="thumb">
          ${info.cover ? `<img loading="lazy" src="${coverSrc(info.cover)}" alt="">` : ''}
          <span class="dur">${fmtDur(info.duration)}</span>
        </div>
        <div class="result-body">
          <div class="result-title" title="${esc(info.title)}">${esc(info.title)}</div>
          <div class="result-meta">
            <span class="owner">${esc(info.owner || '未知 UP 主')}</span>
            <span class="sep">·</span>
            <span>${pages.length} P</span>
          </div>
        </div>
        <div class="result-side">
          ${multi
            ? `<button class="mini-link" data-act="allpages">全选</button>` +
              pages.map((p) => `<span class="pchip ${item.pagesSel.has(p.index) ? 'on' : ''}"
                 data-page="${p.index}" title="P${p.index} ${esc(p.title)}">P${p.index}</span>`).join('')
            : ''}
        </div>`;
      list.appendChild(row);
    });
    updateDownloadBtn();
  }

  function toggleItem(idx) {
    const item = state.items[idx];
    if (!item) return;
    item.on = !item.on;
    const row = $(`.result[data-idx="${idx}"]`);
    if (row) row.classList.toggle('is-on', item.on);
    updateDownloadBtn();
  }

  function togglePage(idx, page) {
    const item = state.items[idx];
    if (!item) return;
    if (item.pagesSel.has(page)) item.pagesSel.delete(page);
    else item.pagesSel.add(page);
    const chip = $(`.result[data-idx="${idx}"] .pchip[data-page="${page}"]`);
    if (chip) chip.classList.toggle('on', item.pagesSel.has(page));
    updateDownloadBtn();
  }

  function updateDownloadBtn() {
    const n = state.items
      .filter((i) => i.on && i.pagesSel.size)
      .reduce((a, i) => a + i.pagesSel.size, 0);
    const btn = $('#btnDownload');
    btn.textContent = n ? `下载 (${n})` : '下载';
    btn.disabled = !n;
  }

  function updateHint() {
    const logged = !!(state.status && state.status.login && state.status.login.logged_in);
    const el = $('#qualityHint');
    if (state.mode === 'audio') {
      el.textContent = '音频下载：M4A 是 B 站原始 AAC 音轨（只换封装、不重新编码），MP3 由 FFmpeg 转码。';
    } else {
      el.textContent = logged
        ? '已登录：可选 1080P 及更高画质（取决于视频本身）。'
        : '游客最高 720P，导入 Cookie 后可下载 1080P 及更高画质。';
    }
  }

  function setMode(mode) {
    state.mode = mode;
    $$('#modeSeg .seg-btn').forEach((b) => b.classList.toggle('on', b.dataset.mode === mode));
    const audio = mode === 'audio';
    $('#qualityWrap').classList.toggle('hidden', audio);
    $('#codecWrap').classList.toggle('hidden', audio);
    $('#audioWrap').classList.toggle('hidden', !audio);
    try { store.set('mode', mode); } catch (e) {}
    updateHint();
  }

  async function doDownload() {
    const items = state.items
      .filter((i) => i.on && i.pagesSel.size)
      .map((i) => ({
        bvid: i.info.bvid,
        pages: [...i.pagesSel].sort((a, b) => a - b),
        quality: Number($('#qualitySel').value) || 0,
        codec: $('#codecSel').value,
        mode: state.mode,
        audio_format: $('#audioFormatSel').value,
      }));
    if (!items.length) { toast('先选中要下载的视频'); return; }

    const btn = $('#btnDownload');
    btn.disabled = true;
    try {
      const data = await api('/api/tasks', { items });
      toast(`已加入 ${data.created.length} 个下载任务`, 'ok');
      state.items.forEach((i) => { i.on = false; });
      renderResults();
      poll();
    } catch (err) {
      toast(err.message, 'err');
      btn.disabled = false;
    }
  }

  /* ---------------------------------------------------------- 任务列表 */
  function buildTask(t) {
    const el = document.createElement('div');
    el.className = 'task';
    el.dataset.id = t.id;
    el.innerHTML = `
      <div class="thumb"><img loading="lazy" alt=""></div>
      <div class="task-body">
        <div class="task-top">
          <span class="task-title"></span>
          <span class="task-pct"></span>
        </div>
        <div class="task-sub"></div>
        <div class="bar"><i></i></div>
      </div>
      <div class="task-actions"></div>`;
    return el;
  }

  function actionsFor(t, box) {
    const key = `${t.status}|${t.out_path || ''}`;
    if (box.dataset.key === key) return;
    box.dataset.key = key;
    box.innerHTML = '';
    const mk = (label, act) => {
      const b = document.createElement('button');
      b.className = 'btn text';
      b.textContent = label;
      b.dataset.act = act;
      box.appendChild(b);
    };
    if (['queued', 'resolving', 'downloading', 'merging'].includes(t.status)) {
      mk('取消', 'cancel');
    } else if (t.status === 'done') {
      mk('打开', 'reveal');
      mk('删除', 'delete');
    } else {
      mk('重试', 'retry');
      mk('删除', 'delete');
    }
  }

  function updateTask(el, t) {
    el.classList.toggle('is-done', t.status === 'done');
    const img = $('.task .thumb img', el);
    const thumb = $('.task .thumb', el);
    const kind = t.kind === 'music' || t.kind === 'xhs' ? t.kind : 'video';
    thumb.classList.remove('k-video', 'k-music', 'k-xhs');
    thumb.classList.add('k-' + kind);
    if (t.cover) {
      thumb.classList.remove('no-cover');
      if (!img.getAttribute('src')) img.src = coverSrc(t.cover);
      thumb.style.backgroundImage = `url('${coverSrc(t.cover)}')`;
      img.style.display = '';
    } else {
      thumb.classList.add('no-cover');
      thumb.style.backgroundImage = '';
      img.style.display = 'none';
    }

    const title = $('.task-title', el);
    if (title.textContent !== t.title) {
      title.textContent = t.title;
      title.title = t.title;
    }

    const multi = Number(t.pages_total) > 1;
    const isMusic = t.kind === 'music';
    const isXhs = t.kind === 'xhs';
    const pageTag = isMusic ? (t.artist || '')
      : isXhs ? (t.author || '')
      : (multi ? `P${t.page} ${t.part_title || ''}`.trim() : '');
    const pct = $('.task-pct', el);
    const sub = $('.task-sub', el);
    const bar = $('.bar', el);

    bar.className = 'bar' + (t.status === 'done' ? ' done' : t.status === 'error' ? ' error' : '');
    const width = t.status === 'done' ? 100 : Math.max(0, Math.min(100, Number(t.percent) || 0));
    $('i', bar).style.width = width + '%';

    const dot = `<span class="status ${t.status}"><i class="dot"></i>${STATUS[t.status] || t.status}</span>`;
    const left = [dot];

    if (pageTag) left.push(`<span class="sep">·</span><span>${esc(pageTag)}</span>`);
    if (isMusic) left.push(`<span class="sep">·</span><span class="qtag">音乐</span>`);
    if (isXhs) left.push(`<span class="sep">·</span><span class="qtag">小红书</span>`);
    if (t.mode === 'audio') left.push(`<span class="sep">·</span><span class="qtag">音频</span>`);
    if (t.quality_label) left.push(`<span class="sep">·</span><span class="qtag">${esc(t.quality_label)}</span>`);

    if (t.status === 'error') {
      left.push(`<span class="sep">·</span><span class="task-note" title="${esc(t.error || '')}">${esc(t.error || '下载失败')}</span>`);
    } else if (t.note && t.status !== 'canceled') {
      left.push(`<span class="sep">·</span><span class="task-note">${esc(t.note)}</span>`);
    }

    let right = '';
    if (t.status === 'downloading') {
      right = [fmtSpeed(t.speed), t.eta ? '剩 ' + fmtEta(t.eta) : '',
        t.total ? `${fmtBytes(t.downloaded)} / ${fmtBytes(t.total)}` : ''].filter(Boolean).join(' · ');
    } else if (t.status === 'done') {
      right = fmtBytes(t.size);
    } else if (t.status === 'merging') {
      right = '正在合并';
    } else if (t.status === 'queued') {
      right = '等待开始';
    }

    sub.innerHTML = left.join('') + '<span class="grow"></span>' +
      (right ? `<span class="task-num">${esc(right)}</span>` : '');

    pct.textContent = ['queued', 'error', 'canceled', 'done'].includes(t.status)
      ? ''
      : Math.round(width) + '%';

    actionsFor(t, $('.task-actions', el));
  }

  function renderTasks() {
    const list = $('#tasks');
    const existing = new Map([...list.children].map((el) => [el.dataset.id, el]));

    for (const t of state.tasks) {
      let el = existing.get(t.id);
      if (!el) el = buildTask(t);
      updateTask(el, t);
      list.appendChild(el);
      existing.delete(t.id);
    }
    existing.forEach((el) => el.remove());

    const has = state.tasks.length > 0;
    list.classList.toggle('hidden', !has);
    $('#tasksEmpty').classList.toggle('hidden', has);
    $('#taskCount').textContent = state.tasks.length;

    const running = state.tasks.filter((t) => ['downloading', 'resolving', 'merging'].includes(t.status)).length;
    const done = state.tasks.filter((t) => t.status === 'done').length;
    $('#footerInfo').textContent = has
      ? `${done} 个已完成${running ? ` · ${running} 个进行中` : ''}`
      : '';
  }

  /* ---------------------------------------------------------- 轮询 */
  async function poll() {
    try {
      const data = await api('/api/tasks');
      const before = new Map(state.tasks.map((t) => [t.id, t.status]));
      state.tasks = data.tasks || [];
      for (const t of state.tasks) {
        const prev = before.get(t.id);
        if (prev && prev !== 'done' && t.status === 'done') {
          toast(`下载完成：${t.out_name || t.title}`, 'ok');
        } else if (prev && prev !== 'error' && t.status === 'error') {
          toast(`任务失败：${t.error || t.title}`, 'err');
        }
      }
      renderTasks();
    } catch (err) {
      /* 面板关闭时静默 */
    }
  }

  /* ---------------------------------------------------------- 设置 */
  const settingsUi = { clearCookie: false, clearNetease: false };

  function renderXhsStatus() {
    const x = (state.status || {}).xhs || {};
    const tag = $('#xhsState');
    if (x.logged_in) {
      tag.textContent = '已登录';
      tag.className = 'tag ok';
    } else {
      tag.textContent = x.playwright === false ? '缺少依赖' : '未登录';
      tag.className = 'tag';
    }
    $('#btnXhsLoginSet').textContent = x.logged_in ? '重新扫码' : '登录 / 扫码';
    $('#btnXhsLogout').disabled = !x.logged_in;
  }

  function diskText(d) {
    if (!d) return '';
    if (d.error) return '磁盘信息不可用';
    if (!d.total) return '';
    return `剩余 ${fmtBytes(d.free)} / 共 ${fmtBytes(d.total)}`;
  }

  function updateDirHints(st) {
    st = st || state.status || {};
    const disk = diskText(st.disk);
    $('#dirHint').textContent = disk || '目录不存在时会自动创建';
    const mdisk = diskText(st.music_disk);
    $('#musicDirHint').textContent = st.music_dir
      ? (mdisk || st.music_dir)
      : '留空时与默认目录相同';
  }

  function renderEnv(st) {
    st = st || {};
    const d = st.daemon || {};
    const m = st.music || {};
    const rows = [];
    // FFmpeg 只显示版本号，完整路径放在 title 里，避免整行都是本机路径
    const m2 = /(\d+\.\d+(?:\.\d+)?)/.exec(st.ffmpeg_version || '');
    const ffVer = m2 ? m2[1] : '';
    const ff = st.ffmpeg
      ? ('已找到' + (ffVer ? ' · v' + esc(ffVer) : ''))
      : '未找到（大视频会退化成整段 MP4）';
    rows.push(`<div class="stat-row"><span class="k">FFmpeg</span>` +
      `<span class="v ${st.ffmpeg ? 'ok' : ''}" title="${esc(st.ffmpeg || '')}">${ff}</span></div>`);
    const music = m.available
      ? `运行中 · 127.0.0.1:${esc(String(m.port || ''))}`
      : esc(m.error || '未启动');
    rows.push(`<div class="stat-row"><span class="k">音乐接口</span>` +
      `<span class="v ${m.available ? 'ok' : ''}">${music}</span></div>`);
    rows.push(`<div class="stat-row"><span class="k">面板地址</span>` +
      `<span class="v mono">${esc(d.url || location.origin)}</span></div>`);
    rows.push(`<div class="stat-row"><span class="k">数据目录</span>` +
      `<span class="v mono">${esc(st.data_dir || '')}</span></div>`);
    rows.push(`<div class="stat-row"><span class="k">版本</span>` +
      `<span class="v">v${esc(st.version || '')} · Python ${esc(st.python || '')}</span></div>`);
    $('#envInfo').innerHTML = rows.join('');
  }

  function setConcurrencySeg(n) {
    n = Math.max(1, Math.min(6, Number(n) || 2));
    $$('#setConcurrencySeg .seg-btn').forEach((b) => {
      b.classList.toggle('on', Number(b.dataset.n) === n);
    });
  }

  function markDirty() { $('#settingsDirty').classList.remove('hidden'); }
  function markClean() { $('#settingsDirty').classList.add('hidden'); }

  function applyStatus(st) {
    state.status = st;
    if ($('#appVersion').textContent !== 'v' + st.version) {
      $('#appVersion').textContent = 'v' + st.version;
    }
    const chip = $('#loginChip');
    const text = $('#loginText');
    if (st.login && st.login.logged_in) {
      chip.classList.add('on');
      text.textContent = st.login.uname + (st.login.vip ? ' · 大会员' : '');
    } else {
      chip.classList.remove('on');
      text.textContent = '游客模式';
    }
    if (st.music_level && $('#musicLevelSel').value !== st.music_level) {
      $('#musicLevelSel').value = st.music_level;
    }
    updateHint();
    renderXhsStatus();
    switchSource(state.source);
  }

  function openSettings() {
    const st = state.status || {};
    settingsUi.clearCookie = false;
    settingsUi.clearNetease = false;

    $('#setDir').value = st.download_dir || '';
    $('#setMusicDir').value = st.music_dir || '';
    setConcurrencySeg(st.concurrency);
    $('#setQuality').value = String(st.quality == null ? 0 : st.quality);
    $('#setCodec').value = st.codec || 'avc';
    $('#setKeepTemp').checked = !!st.keep_temp;
    $('#setMusicLevel').value = st.music_level || 'exhigh';

    $('#setCookie').value = '';
    $('#setCookie').placeholder = st.cookie_set
      ? `已保存 Cookie（${st.cookie_len || 0} 字符），如需更换请整段粘贴新的`
      : '粘贴登录后的 Cookie 整段（包含 SESSDATA=…）';
    const tag = $('#cookieState');
    if (st.login && st.login.logged_in) {
      tag.textContent = '已登录';
      tag.className = 'tag ok';
    } else {
      tag.textContent = st.cookie_set ? '已设置' : '未设置';
      tag.className = 'tag' + (st.cookie_set ? ' ok' : '');
    }

    $('#setNeteaseCookie').value = '';
    $('#setNeteaseCookie').placeholder = st.netease_cookie_set
      ? '已保存网易云 Cookie，如需更换请整段粘贴新的'
      : '可选：粘贴 music.163.com 的 Cookie，用于会员 / 无损音质';
    const ntag = $('#neteaseCookieState');
    ntag.textContent = st.netease_cookie_set ? '已设置' : '未设置';
    ntag.className = 'tag' + (st.netease_cookie_set ? ' ok' : '');

    updateDirHints(st);
    renderEnv(st);
    renderXhsStatus();
    syncThemeSeg();
    markClean();
    $('#btnSaveSettings').disabled = false;
    $('#settingsModal').classList.remove('hidden');
  }

  const closeSettings = () => $('#settingsModal').classList.add('hidden');

  async function saveSettings() {
    const seg = $('#setConcurrencySeg .seg-btn.on');
    const body = {
      download_dir: $('#setDir').value.trim(),
      music_dir: $('#setMusicDir').value.trim(),
      music_level: $('#setMusicLevel').value,
      concurrency: Number(seg ? seg.dataset.n : 2),
      quality: Number($('#setQuality').value),
      codec: $('#setCodec').value,
      keep_temp: $('#setKeepTemp').checked,
    };
    const typedCookie = $('#setCookie').value.trim();
    if (settingsUi.clearCookie) {
      body.cookie = '';
      body.clear_cookie = true;
    } else if (typedCookie) {
      body.cookie = typedCookie;
    }
    const ncookie = $('#setNeteaseCookie').value.trim();
    if (settingsUi.clearNetease) {
      body.netease_cookie = '';
      body.clear_netease_cookie = true;
    } else if (ncookie) {
      body.netease_cookie = ncookie;
    }
    const btn = $('#btnSaveSettings');
    btn.disabled = true;
    try {
      applyStatus(await api('/api/settings', body));
      markClean();
      closeSettings();
      toast('设置已保存', 'ok');
    } catch (err) {
      toast(err.message, 'err');
    } finally {
      btn.disabled = false;
    }
  }

  async function resetSettings() {
    const ok = confirm('恢复默认设置？\n\n目录、并发数、画质、编码、音质都会回到初始值，两个账号的 Cookie 会保留。');
    if (!ok) return;
    const btn = $('#btnResetSettings');
    btn.disabled = true;
    try {
      applyStatus(await api('/api/settings/reset', { keep_accounts: true }));
      openSettings();
      toast('已恢复默认设置', 'ok');
    } catch (err) {
      toast(err.message, 'err');
    } finally {
      btn.disabled = false;
    }
  }

  async function openPath(path) {
    try {
      await api('/api/open-folder', { path: path || '' });
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  async function startXhsLogin() {
    try {
      const res = await api('/api/xhs/login', {});
      if (res.started === false) {
        toast('登录窗口已经开着，先扫码或把它关掉', 'err');
        return;
      }
      toast('已打开登录窗口，请用小红书 App 扫码', 'ok');
      watchXhsLogin();
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  function watchXhsLogin() {
    for (let i = 0; i < 10; i++) {
      setTimeout(async () => {
        try {
          const st = await api('/api/xhs/status');
          state.status = { ...(state.status || {}), xhs: st.xhs };
          updateSourceHints();
          renderXhsStatus();
          if (st.xhs.logged_in) toast('小红书登录成功', 'ok');
        } catch (e) {}
      }, 3000 * (i + 1));
    }
  }

  async function xhsLogout() {
    const ok = confirm('退出小红书登录？下次解析需要重新扫码。');
    if (!ok) return;
    try {
      const data = await api('/api/xhs/logout', {});
      state.status = { ...(state.status || {}), xhs: data.xhs };
      updateSourceHints();
      renderXhsStatus();
      toast('已退出小红书登录', 'ok');
    } catch (err) {
      toast(err.message, 'err');
    }
  }

  async function testCookie() {
    const btn = $('#btnTestCookie');
    btn.disabled = true;
    btn.textContent = '测试中…';
    try {
      const data = await api('/api/cookie', { cookie: $('#setCookie').value.trim() });
      const tag = $('#cookieState');
      if (data.login && data.login.logged_in) {
        tag.textContent = '有效';
        tag.className = 'tag ok';
        toast(`登录成功：${data.login.uname}${data.login.vip ? '（大会员）' : ''}`, 'ok');
      } else {
        tag.textContent = '无效';
        tag.className = 'tag';
        toast('Cookie 无效或已过期', 'err');
      }
    } catch (err) {
      toast(err.message, 'err');
    } finally {
      btn.disabled = false;
      btn.textContent = '测试登录状态';
    }
  }

  async function pickDir(inputSel, btn) {
    btn.disabled = true;
    try {
      const data = await api('/api/pick-folder', {});
      if (data.path) {
        $(inputSel).value = data.path;
        markDirty();
      }
    } catch (err) {
      toast(err.message, 'err');
    } finally {
      btn.disabled = false;
    }
  }

  /* ---------------------------------------------------------- 事件 */
  function bind() {
    $('#btnTheme').addEventListener('click', toggleTheme);

    $('#sourceTabs').addEventListener('click', (e) => {
      const tab = e.target.closest('.tab');
      if (tab) switchSource(tab.dataset.src);
    });

    $('#btnMusicDownload').addEventListener('click', doMusicDownload);
    $('#btnMusicAll').addEventListener('click', () => {
      const all = state.music.every((s) => s.on);
      state.music.forEach((s) => { s.on = !all; });
      renderMusic();
    });
    $('#musicLevelSel').addEventListener('change', async () => {
      const level = $('#musicLevelSel').value;
      store.set('music-level', level);
      try {
        const st = await api('/api/settings', { music_level: level });
        state.status = { ...(state.status || {}), music_level: st.music_level };
        if ($('#setMusicLevel')) $('#setMusicLevel').value = st.music_level || level;
      } catch (e) {}
    });
    $('#btnPickMusicDir').addEventListener('click', () => pickDir('#setMusicDir', $('#btnPickMusicDir')));

    $('#modeSeg').addEventListener('click', (e) => {
      const btn = e.target.closest('.seg-btn');
      if (btn) setMode(btn.dataset.mode);
    });
    $('#audioFormatSel').addEventListener('change', () => {
      store.set('audio-format', $('#audioFormatSel').value);
    });

    const input = $('#urlInput');
    const autogrow = () => {
      input.style.height = 'auto';
      input.style.height = Math.min(input.scrollHeight, 220) + 'px';
    };
    input.addEventListener('input', autogrow);
    input.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') doParse();
    });
    input.addEventListener('paste', () => setTimeout(() => { autogrow(); doParse(); }, 60));

    $('#btnParse').addEventListener('click', doParse);

    $('#btnPaste').addEventListener('click', async () => {
      try {
        const text = await navigator.clipboard.readText();
        if (!text) { toast('剪贴板是空的'); return; }
        input.value = text.trim();
        autogrow();
        doParse();
      } catch (e) {
        toast('浏览器不允许读取剪贴板，请手动粘贴', 'err');
        input.focus();
      }
    });

    $('#results').addEventListener('click', (e) => {
      const row = e.target.closest('.result');
      if (!row) return;
      const idx = Number(row.dataset.idx);
      const chip = e.target.closest('.pchip');
      if (chip) { togglePage(idx, Number(chip.dataset.page)); return; }
      const act = e.target.closest('[data-act]');
      if (act && act.dataset.act === 'allpages') {
        const item = state.items[idx];
        const pages = item.info.pages || [];
        const all = pages.every((p) => item.pagesSel.has(p.index));
        item.pagesSel = new Set(all ? [] : pages.map((p) => p.index));
        renderResults();
        return;
      }
      toggleItem(idx);
    });

    $('#btnSelectAll').addEventListener('click', () => {
      const all = state.items.every((i) => i.on);
      state.items.forEach((i) => { i.on = !all; });
      renderResults();
    });

    $('#btnDownload').addEventListener('click', doDownload);

    $('#tasks').addEventListener('click', async (e) => {
      const btn = e.target.closest('[data-act]');
      if (!btn) return;
      const row = btn.closest('.task');
      const id = row && row.dataset.id;
      if (!id) return;
      const act = btn.dataset.act;
      btn.disabled = true;
      try {
        if (act === 'reveal') {
          await api(`/api/tasks/${id}/reveal`, {});
        } else {
          await api(`/api/tasks/${id}/${act}`, {});
          poll();
        }
      } catch (err) {
        toast(err.message, 'err');
      } finally {
        btn.disabled = false;
      }
    });

    $('#btnClearDone').addEventListener('click', async () => {
      try {
        const data = await api('/api/tasks/clear-finished', {});
        if (data.removed) toast(`已清理 ${data.removed} 个任务`);
        poll();
      } catch (err) {
        toast(err.message, 'err');
      }
    });

    $('#btnSettings').addEventListener('click', openSettings);
    $('#btnCloseSettings').addEventListener('click', closeSettings);
    $('#btnCancelSettings').addEventListener('click', closeSettings);
    $('#btnSaveSettings').addEventListener('click', saveSettings);
    $('#btnResetSettings').addEventListener('click', resetSettings);
    $('#btnTestCookie').addEventListener('click', testCookie);
    $('#btnClearCookie').addEventListener('click', () => {
      settingsUi.clearCookie = true;
      $('#setCookie').value = '';
      $('#setCookie').placeholder = '保存后将清除已存的 Cookie';
      const tag = $('#cookieState');
      tag.textContent = '待清除';
      tag.className = 'tag';
      markDirty();
    });
    $('#btnClearNeteaseCookie').addEventListener('click', () => {
      settingsUi.clearNetease = true;
      $('#setNeteaseCookie').value = '';
      $('#setNeteaseCookie').placeholder = '保存后将清除已存的网易云 Cookie';
      const tag = $('#neteaseCookieState');
      tag.textContent = '待清除';
      tag.className = 'tag';
      markDirty();
    });
    $('#btnPickDir').addEventListener('click', () => pickDir('#setDir', $('#btnPickDir')));
    $('#btnOpenSaveDir').addEventListener('click', () => openPath($('#setDir').value.trim()));
    $('#btnOpenMusicDir').addEventListener('click', () => {
      openPath($('#setMusicDir').value.trim() || $('#setDir').value.trim());
    });
    $('#btnOpenData').addEventListener('click', () => {
      openPath((state.status && state.status.data_dir) || '');
    });
    $('#btnXhsLoginSet').addEventListener('click', startXhsLogin);
    $('#btnXhsLogout').addEventListener('click', xhsLogout);
    $('#setConcurrencySeg').addEventListener('click', (e) => {
      const b = e.target.closest('.seg-btn');
      if (!b) return;
      setConcurrencySeg(Number(b.dataset.n));
      markDirty();
    });
    $('#themeSeg').addEventListener('click', (e) => {
      const b = e.target.closest('.seg-btn');
      if (b) applyTheme(b.dataset.theme);
    });
    $('#settingsModal').addEventListener('input', (e) => {
      if (!e.target.closest('#themeSeg')) markDirty();
    });
    $('#settingsModal').addEventListener('change', (e) => {
      if (!e.target.closest('#themeSeg')) markDirty();
    });

    $('#musicResults').addEventListener('click', (e) => {
      const row = e.target.closest('.mresult');
      if (!row) return;
      const i = Number(row.dataset.idx);
      const song = state.music[i];
      if (!song) return;
      song.on = !song.on;
      row.classList.toggle('is-on', song.on);
      updateMusicBtn();
    });

    $('#btnXhsLogin').addEventListener('click', startXhsLogin);
    $('#btnXhsDownload').addEventListener('click', doXhsDownload);
    $('#btnXhsAll').addEventListener('click', () => {
      const all = state.xhs.every((n) => n.on);
      state.xhs.forEach((n) => { n.on = !all; });
      renderXhs();
    });
    $('#xhsResults').addEventListener('click', (e) => {
      const row = e.target.closest('.mresult');
      if (!row) return;
      const i = Number(row.dataset.idx);
      const note = state.xhs[i];
      if (!note) return;
      note.on = !note.on;
      row.classList.toggle('is-on', note.on);
      updateXhsBtn();
    });
    $('#btnOpenDir').addEventListener('click', async () => {
      try { await api('/api/open-folder', {}); } catch (err) { toast(err.message, 'err'); }
    });

    $('#settingsModal').addEventListener('click', (e) => {
      if (e.target.id === 'settingsModal') closeSettings();
    });

    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') closeSettings();
    });
  }

  /* ---------------------------------------------------------- 启动 */
  async function init() {
    bind();
    updateDownloadBtn();
    applyTheme(themePref(), false);

    const savedMode = store.get('mode', '');
    if (savedMode === 'audio' || savedMode === 'video') state.mode = savedMode;
    const savedFmt = store.get('audio-format', '');
    if (savedFmt) $('#audioFormatSel').value = savedFmt;
    if (state.mode === 'audio') setMode('audio');

    try {
      applyStatus(await api('/api/status'));
    } catch (err) {
      toast('无法连接面板服务，请确认后台窗口还在运行', 'err');
    }
    await poll();

    const params = new URLSearchParams(location.search);
    if (params.get('theme') === 'dark' || params.get('theme') === 'light') {
      applyTheme(params.get('theme'), false);
    }
    try {
      const savedSource = params.get('source') || store.get('source', '');
      if (savedSource && SOURCE_META[savedSource]) switchSource(savedSource);
    } catch (e) {}
    if (params.get('mode') === 'audio') setMode('audio');
    if (params.get('mode') === 'video') setMode('video');

    if (params.get('q')) {
      $('#urlInput').value = params.get('q');
      if (state.source === 'music') switchSource('music');
      doParse();
    }
    if (params.get('url')) {
      $('#urlInput').value = params.get('url');
      doParse();
    }
    if (params.get('settings')) openSettings();

    state.timer = setInterval(poll, 900);
  }

  init();
})();
