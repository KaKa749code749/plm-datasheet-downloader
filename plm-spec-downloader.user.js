// ==UserScript==
// @name         PLM 规格书批量下载（无后台）
// @namespace    https://github.com/KaKa749code749/plm-datasheet-downloader
// @version      1.0.1
// @description  在已登录的华勤 PLM 页面中批量下载规格书，浏览器内打包成按物料号/备注分文件夹的 ZIP，无需后台服务器。
// @author       KaKa749code749
// @match        http://plm.huaqin.com/*
// @match        https://plm.huaqin.com/*
// @match        https://sso.huaqin.com/*
// @run-at       document-idle
// @grant        none
// ==/UserScript==

(function () {
  'use strict';

  const HELP_URL = 'https://kaka749code749.github.io/plm-datasheet-downloader/';
  const BASE_URL = 'http://plm.huaqin.com';
  const LIST_URL = BASE_URL + '/Windchill/netmarkets/jsp/ext/huaqin/downLoadCISFiles.jsp?number=';
  const CSS_ID = '__plm_spec_css__';
  const PANEL_ID = '__plm_spec_panel__';

  // 与原后端保持一致的排除规则：只保留规格书，跳过测试/可靠性/模板等非规格附件
  const SKIP_KEYWORDS = [
    '可靠性', 'reliability', '测试报告', '测试数据', '测试验证', '验证报告',
    'test report', 'test_report', 'verification', '熔断', 'fuse', '申请原因',
    '模板', 'template', '调试报告', '验料数据', '物料信息', '谐波数据',
    '开关数据', '单体测试', '单体验证', '三温数据', 'datasheet info',
    '封装图纸', 'BOM'
  ];

  const state = { running: false, stopped: false, stopController: null };

  function $(id) { return document.getElementById(id); }
  function sleep(ms) { return new Promise(r => setTimeout(r, ms)); }

  function injectCss() {
    if ($(CSS_ID)) return;
    const style = document.createElement('style');
    style.id = CSS_ID;
    style.textContent = `
      .plmspec-panel{position:fixed;top:18px;right:18px;width:392px;max-height:calc(100vh - 36px);display:flex;flex-direction:column;background:#111827;color:#e5e7eb;border:1px solid #374151;border-radius:12px;box-shadow:0 14px 40px rgba(0,0,0,.45);z-index:2147483647;font:13px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif}
      .plmspec-head{display:flex;align-items:center;justify-content:space-between;padding:10px 12px;background:#1f2937;border-bottom:1px solid #374151;border-radius:12px 12px 0 0;cursor:move;user-select:none;font-weight:600}
      .plmspec-head a{color:#93c5fd;text-decoration:none;margin-right:10px}
      .plmspec-head a:hover{text-decoration:underline}
      .plmspec-head button{background:transparent;border:0;color:#9ca3af;cursor:pointer;font-size:16px;line-height:1;padding:0 4px}
      .plmspec-head button:hover{color:#fff}
      .plmspec-body{padding:12px;overflow:auto}
      .plmspec-tip{color:#9ca3af;margin-bottom:8px}
      .plmspec-panel textarea{width:100%;height:132px;box-sizing:border-box;resize:vertical;background:#0b1220;color:#e5e7eb;border:1px solid #374151;border-radius:8px;padding:8px;font:12px/1.5 Consolas,Monaco,"Microsoft YaHei",monospace;outline:none}
      .plmspec-panel textarea:focus{border-color:#60a5fa}
      .plmspec-row{display:flex;flex-wrap:wrap;gap:12px;align-items:center;margin-top:10px}
      .plmspec-row label{display:inline-flex;align-items:center;gap:5px;cursor:pointer}
      .plmspec-row input[type=number]{width:56px;background:#0b1220;color:#e5e7eb;border:1px solid #374151;border-radius:6px;padding:2px 6px}
      .plmspec-stat{margin-left:auto;color:#fbbf24;font-size:12px}
      .plmspec-btns{display:flex;gap:8px;margin-top:12px}
      .plmspec-btns button{flex:1;border:1px solid #374151;background:#1f2937;color:#e5e7eb;border-radius:8px;padding:8px 10px;cursor:pointer;font-weight:600}
      .plmspec-btns button:hover:not(:disabled){background:#374151}
      .plmspec-btns button:disabled{opacity:.45;cursor:not-allowed}
      .plmspec-btns .primary{background:#2563eb;border-color:#2563eb}
      .plmspec-btns .primary:hover:not(:disabled){background:#1d4ed8}
      .plmspec-log{margin-top:10px;height:150px;overflow:auto;background:#0b1220;border:1px solid #374151;border-radius:8px;padding:8px;font:11px/1.55 Consolas,Monaco,"Microsoft YaHei",monospace;white-space:pre-wrap;word-break:break-all}
      .plmspec-login-tip{position:fixed;top:16px;right:16px;z-index:2147483647;max-width:360px;background:#111827;color:#e5e7eb;border:1px solid #374151;border-radius:10px;padding:12px 14px;box-shadow:0 10px 30px rgba(0,0,0,.4);font:13px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI","Microsoft YaHei",sans-serif}
      .plmspec-login-tip a{color:#93c5fd}
    `;
    document.documentElement.appendChild(style);
  }

  function showLoginTip() {
    injectCss();
    const box = document.createElement('div');
    box.className = 'plmspec-login-tip';
    box.innerHTML =
      '<strong>PLM 规格书下载助手</strong><br>' +
      '请先完成登录，登录后页面会自动跳转到 PLM，悬浮面板会出现在右上角。<br>' +
      '<a href="' + BASE_URL + '/Windchill/" target="_blank" rel="noreferrer">手动打开 PLM</a>';
    document.body.appendChild(box);
  }

  function renderPanel() {
    if ($(PANEL_ID)) return $(PANEL_ID);
    injectCss();
    const panel = document.createElement('div');
    panel.id = PANEL_ID;
    panel.className = 'plmspec-panel';
    panel.innerHTML =
      '<div class="plmspec-head" id="__plm_spec_head__">' +
      '<span>PLM 规格书批量下载</span>' +
      '<span><a href="' + HELP_URL + '" target="_blank" rel="noreferrer">说明</a>' +
      '<button id="__plm_spec_min__" title="收起/展开">—</button></span>' +
      '</div>' +
      '<div class="plmspec-body" id="__plm_spec_body__">' +
      '<div class="plmspec-tip">每行一个物料号；用 Tab 或逗号追加备注，备注会成为 ZIP 内的文件夹名。</div>' +
      '<textarea id="__plm_spec_codes__" spellcheck="false" placeholder="例如：\nB41ABC123\nB42XYZ789\t项目A\nC1234567\t射频"></textarea>' +
      '<div class="plmspec-row">' +
      '<label><input type="checkbox" id="__plm_spec_filter__" checked> 只下载规格书</label>' +
      '<label><input type="checkbox" id="__plm_spec_folder__" checked> 按物料号/备注分文件夹</label>' +
      '</div>' +
      '<div class="plmspec-row">' +
      '<label>并发 <input type="number" id="__plm_spec_conc__" value="4" min="1" max="12"></label>' +
      '<span class="plmspec-stat" id="__plm_spec_stat__">就绪</span>' +
      '</div>' +
      '<div class="plmspec-btns">' +
      '<button class="primary" id="__plm_spec_start__">开始下载并打包 ZIP</button>' +
      '<button id="__plm_spec_stop__" disabled>停止</button>' +
      '</div>' +
      '<div class="plmspec-log" id="__plm_spec_log__"></div>' +
      '</div>';
    document.body.appendChild(panel);
    return panel;
  }

  function log(msg) {
    const box = $('__plm_spec_log__');
    if (!box) return;
    const line = document.createElement('div');
    line.textContent = '[' + new Date().toLocaleTimeString() + '] ' + msg;
    box.appendChild(line);
    while (box.childNodes.length > 240) box.removeChild(box.firstChild);
    box.scrollTop = box.scrollHeight;
  }

  function stat(msg) {
    const el = $('__plm_spec_stat__');
    if (el) el.textContent = msg;
  }

  function safeName(s) {
    return String(s || '').replace(/[\\/*?:"<>|]/g, '_').replace(/\s+/g, ' ').trim().slice(0, 120) || 'unnamed';
  }

  function sanitizePdfName(text, code) {
    let s = safeName(text);
    if (!/\.(pdf|doc|docx|xls|xlsx|ppt|pptx)$/i.test(s)) s += '.pdf';
    return (code + '_' + s).slice(0, 180);
  }

  function parseInput(text) {
    const out = [];
    text.split(/\r?\n/).forEach(line => {
      line = line.trim();
      if (!line) return;
      const parts = line.split(/\t|\s{2,}|\s*[|｜,，]\s*/).map(s => s.trim()).filter(Boolean);
      const code = (parts[0] || '').toUpperCase();
      const remark = parts.slice(1).join(' ').trim();
      if (!code) return;
      if (/^物料号?$/i.test(code) && /备注/.test(remark)) return;
      out.push({ code: code, remark: remark });
    });
    return out;
  }

  function isSpecName(name) {
    const low = String(name || '').toLowerCase();
    return !SKIP_KEYWORDS.some(k => low.indexOf(k.toLowerCase()) !== -1);
  }

  function listUrl(code) {
    return LIST_URL + encodeURIComponent(code);
  }

  function extractLinksFromDoc(doc, baseUrl) {
    const text = doc.body ? (doc.body.innerText || doc.body.textContent || '') : '';
    if (/没有查询到|没有查询/.test(text)) return [];

    const anchors = Array.from(doc.querySelectorAll('a'));
    const toLink = a => ({
      text: (a.innerText || a.textContent || '').trim(),
      href: a.getAttribute('href') || ''
    });

    let links = anchors.map(toLink).filter(x =>
      x.text && x.href && /(servlet|download)/i.test(x.href)
    ).map(x => ({ text: x.text, href: new URL(x.href, baseUrl).href }));

    if (!links.length) {
      links = anchors.map(toLink).filter(x =>
        x.text.length > 3 && x.href && x.href !== '#' && !/javascript:/i.test(x.href)
      ).map(x => ({ text: x.text, href: new URL(x.href, baseUrl).href }));
    }

    const seen = Object.create(null);
    return links.filter(x => {
      if (seen[x.href]) return false;
      seen[x.href] = true;
      return true;
    });
  }

  async function collectLinksByIframe(code) {
    const url = listUrl(code);
    const iframe = document.createElement('iframe');
    iframe.style.cssText = 'position:fixed;left:-99999px;top:0;width:1200px;height:800px;border:0;';
    let settled = false;
    const loaded = new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        if (settled) return;
        settled = true;
        reject(new Error('附件列表加载超时'));
      }, 35000);
      iframe.onload = () => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        setTimeout(resolve, 1200);
      };
    });
    iframe.src = url;
    document.body.appendChild(iframe);

    try {
      await loaded;
      let doc;
      try {
        doc = iframe.contentDocument;
      } catch (e) {
        throw new Error('会话可能已失效，请先登录 PLM');
      }
      if (!doc || !doc.body) throw new Error('无法读取附件列表，请确认已登录 PLM');
      return extractLinksFromDoc(doc, url);
    } finally {
      iframe.remove();
    }
  }

  async function collectLinksByFetch(code) {
    const url = listUrl(code);
    const resp = await fetch(url, { credentials: 'same-origin' });
    if (!resp.ok) throw new Error('HTTP ' + resp.status);
    if (/sso|login|auth/i.test(resp.url)) throw new Error('会话可能已失效，请先登录 PLM');
    const doc = new DOMParser().parseFromString(await resp.text(), 'text/html');
    return extractLinksFromDoc(doc, url);
  }

  async function collectLinks(code) {
    try {
      return await collectLinksByIframe(code);
    } catch (e) {
      log('iframe 读取列表失败，改用 fetch：' + (e && e.message ? e.message : e));
      return await collectLinksByFetch(code);
    }
  }

  function looksLikePdf(u8) {
    if (!u8 || u8.length < 500) return false;
    let head = '';
    for (let i = 0; i < 5; i++) head += String.fromCharCode(u8[i]);
    if (head !== '%PDF-') return false;
    const start = Math.max(0, u8.length - 2048);
    let tail = '';
    for (let i = start; i < u8.length; i++) tail += String.fromCharCode(u8[i]);
    return tail.indexOf('%%EOF') !== -1;
  }

  async function fetchPdf(url) {
    const ctrl = new AbortController();
    const timer = setTimeout(() => ctrl.abort(), 60000);
    const onStop = () => ctrl.abort();
    if (state.stopController) state.stopController.signal.addEventListener('abort', onStop, { once: true });
    try {
      const resp = await fetch(url, { credentials: 'same-origin', signal: ctrl.signal });
      if (!resp.ok) throw new Error('HTTP ' + resp.status);
      const u8 = new Uint8Array(await resp.arrayBuffer());
      if (!looksLikePdf(u8)) throw new Error('不是完整 PDF');
      return u8;
    } finally {
      clearTimeout(timer);
      if (state.stopController) state.stopController.signal.removeEventListener('abort', onStop);
    }
  }

  const CRC_TABLE = (function () {
    const t = new Uint32Array(256);
    for (let n = 0; n < 256; n++) {
      let c = n;
      for (let k = 0; k < 8; k++) c = (c & 1) ? (0xEDB88320 ^ (c >>> 1)) : (c >>> 1);
      t[n] = c >>> 0;
    }
    return t;
  })();

  function crc32(buf) {
    let c = 0xFFFFFFFF;
    for (let i = 0; i < buf.length; i++) c = CRC_TABLE[(c ^ buf[i]) & 0xFF] ^ (c >>> 8);
    return (c ^ 0xFFFFFFFF) >>> 0;
  }

  function makeZip(files) {
    const enc = new TextEncoder();
    const chunks = [];
    const central = [];
    const now = new Date();
    const time = ((now.getHours() & 31) << 11) | ((now.getMinutes() & 63) << 5) | ((now.getSeconds() / 2) & 31);
    const date = (((now.getFullYear() - 1980) & 127) << 9) | ((now.getMonth() + 1) << 5) | now.getDate();
    let offset = 0;

    files.forEach(f => {
      const name = enc.encode(String(f.path).replace(/\\/g, '/'));
      const data = f.data;
      const crc = crc32(data);
      const size = data.length;

      const local = new Uint8Array(30 + name.length);
      const lv = new DataView(local.buffer);
      lv.setUint32(0, 0x04034b50, true);
      lv.setUint16(4, 20, true);
      lv.setUint16(6, 0x0800, true);
      lv.setUint16(8, 0, true);
      lv.setUint16(10, time, true);
      lv.setUint16(12, date, true);
      lv.setUint32(14, crc, true);
      lv.setUint32(18, size, true);
      lv.setUint32(22, size, true);
      lv.setUint16(26, name.length, true);
      lv.setUint16(28, 0, true);
      local.set(name, 30);
      chunks.push(local, data);

      const cd = new Uint8Array(46 + name.length);
      const cv = new DataView(cd.buffer);
      cv.setUint32(0, 0x02014b50, true);
      cv.setUint16(4, 20, true);
      cv.setUint16(6, 20, true);
      cv.setUint16(8, 0x0800, true);
      cv.setUint16(10, 0, true);
      cv.setUint16(12, time, true);
      cv.setUint16(14, date, true);
      cv.setUint32(16, crc, true);
      cv.setUint32(20, size, true);
      cv.setUint32(24, size, true);
      cv.setUint16(28, name.length, true);
      cv.setUint16(30, 0, true);
      cv.setUint16(32, 0, true);
      cv.setUint16(34, 0, true);
      cv.setUint16(36, 0, true);
      cv.setUint32(38, 0, true);
      cv.setUint32(42, offset, true);
      cd.set(name, 46);
      central.push(cd);

      offset += local.length + size;
    });

    const cdSize = central.reduce((sum, c) => sum + c.length, 0);
    const eocd = new Uint8Array(22);
    const ev = new DataView(eocd.buffer);
    ev.setUint32(0, 0x06054b50, true);
    ev.setUint16(4, 0, true);
    ev.setUint16(6, 0, true);
    ev.setUint16(8, files.length, true);
    ev.setUint16(10, files.length, true);
    ev.setUint32(12, cdSize, true);
    ev.setUint32(16, offset, true);
    ev.setUint16(20, 0, true);

    return new Blob(chunks.concat(central, [eocd]), { type: 'application/zip' });
  }

  function stamp() {
    const d = new Date();
    const p = n => String(n).padStart(2, '0');
    return '' + d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate()) + '_' + p(d.getHours()) + p(d.getMinutes()) + p(d.getSeconds());
  }

  function downloadBlob(blob, filename) {
    const a = document.createElement('a');
    const url = URL.createObjectURL(blob);
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  }

  async function runPool(items, limit, worker) {
    let idx = 0;
    const runners = [];
    for (let i = 0; i < Math.min(limit, items.length); i++) {
      runners.push((async () => {
        while (!state.stopped && idx < items.length) {
          const item = items[idx++];
          try {
            await worker(item);
          } catch (e) {
            log('任务异常：' + (e && e.message ? e.message : e));
          }
        }
      })());
    }
    await Promise.all(runners);
  }

  function setRunning(on) {
    state.running = on;
    $('__plm_spec_start__').disabled = on;
    $('__plm_spec_stop__').disabled = !on;
    if (on) stat('下载中…');
  }

  async function startTask() {
    if (state.running) return;
    const items = parseInput($('__plm_spec_codes__').value);
    if (!items.length) {
      log('请至少输入一个物料号');
      return;
    }

    const filterOn = $('__plm_spec_filter__').checked;
    const perFolder = $('__plm_spec_folder__').checked;
    const conc = Math.max(1, Math.min(12, parseInt($('__plm_spec_conc__').value, 10) || 4));

    state.stopped = false;
    state.stopController = new AbortController();
    setRunning(true);
    log('开始处理 ' + items.length + ' 个物料号，并发 ' + conc);

    const zipItems = [];
    const counter = { ok: 0, empty: 0, fail: 0, files: 0, skipped: 0 };

    try {
      await runPool(items, conc, async item => {
        if (state.stopped) return;
        log('[' + item.code + '] 读取附件列表…');
        let links;
        try {
          links = await collectLinks(item.code);
        } catch (e) {
          counter.fail++;
          log('[' + item.code + '] ' + (e && e.message ? e.message : e));
          return;
        }
        if (!links.length) {
          counter.empty++;
          log('[' + item.code + '] 无附件');
          return;
        }

        const specs = filterOn ? links.filter(l => isSpecName(l.text)) : links;
        counter.skipped += links.length - specs.length;
        if (!specs.length) {
          counter.empty++;
          log('[' + item.code + '] 均为非规格书，已跳过 ' + links.length + ' 个附件');
          return;
        }

        const folder = perFolder ? safeName(item.remark ? item.code + '_' + item.remark : item.code) : '';
        const used = Object.create(null);

        for (const link of specs) {
          if (state.stopped) break;
          try {
            const data = await fetchPdf(link.href);
            let fname = sanitizePdfName(link.text, item.code);
            while (used[fname]) {
              const dot = fname.lastIndexOf('.');
              const n = Object.keys(used).length + 1;
              fname = dot > 0 ? fname.slice(0, dot) + '_' + n + fname.slice(dot) : fname + '_' + n;
            }
            used[fname] = true;
            zipItems.push({ path: folder ? folder + '/' + fname : fname, data: data });
            counter.files++;
            log('[' + item.code + '] 已加入 ' + fname + '（' + Math.round(data.length / 1024) + ' KB）');
          } catch (e) {
            log('[' + item.code + '] 跳过“' + link.text + '”：' + (e && e.message ? e.message : e));
          }
        }
        counter.ok++;
      });

      if (state.stopped) {
        log('已停止，未生成 ZIP');
        stat('已停止');
        return;
      }
      if (!zipItems.length) {
        log('没有可下载的规格书，未生成 ZIP');
        stat('无文件');
        return;
      }

      stat('打包中…');
      log('正在打包 ' + zipItems.length + ' 个 PDF…');
      const blob = makeZip(zipItems);
      downloadBlob(blob, 'PLM规格书_' + stamp() + '.zip');
      log('完成：' + zipItems.length + ' 个 PDF；成功 ' + counter.ok + ' 个物料号，跳过 ' + counter.skipped + ' 个非规格书。');
      stat('完成 ' + zipItems.length + ' 个');
    } finally {
      setRunning(false);
      if (!state.stopped) stat('就绪');
    }
  }

  function bindDrag() {
    const head = $('__plm_spec_head__');
    const panel = $(PANEL_ID);
    let dragging = false, sx = 0, sy = 0, ox = 0, oy = 0;
    head.addEventListener('mousedown', e => {
      if (e.target.tagName === 'A' || e.target.tagName === 'BUTTON') return;
      dragging = true;
      const r = panel.getBoundingClientRect();
      sx = e.clientX; sy = e.clientY; ox = r.left; oy = r.top;
      panel.style.right = 'auto';
      panel.style.left = ox + 'px';
      panel.style.top = oy + 'px';
      e.preventDefault();
    });
    document.addEventListener('mousemove', e => {
      if (!dragging) return;
      panel.style.left = Math.max(0, ox + e.clientX - sx) + 'px';
      panel.style.top = Math.max(0, oy + e.clientY - sy) + 'px';
    });
    document.addEventListener('mouseup', () => { dragging = false; });
  }

  function init() {
    if (/sso\.huaqin\.com/i.test(location.hostname)) {
      showLoginTip();
      return;
    }
    renderPanel();

    const codes = $('__plm_spec_codes__');
    const filter = $('__plm_spec_filter__');
    const folder = $('__plm_spec_folder__');
    const conc = $('__plm_spec_conc__');

    try {
      codes.value = localStorage.getItem('plmspec_codes_v1') || '';
      const opts = JSON.parse(localStorage.getItem('plmspec_opts_v1') || '{}');
      if (typeof opts.filter === 'boolean') filter.checked = opts.filter;
      if (typeof opts.folder === 'boolean') folder.checked = opts.folder;
      if (opts.conc) conc.value = opts.conc;
    } catch (e) { /* ignore */ }

    const saveOpts = () => {
      try {
        localStorage.setItem('plmspec_codes_v1', codes.value);
        localStorage.setItem('plmspec_opts_v1', JSON.stringify({
          filter: filter.checked, folder: folder.checked, conc: conc.value
        }));
      } catch (e) { /* ignore */ }
    };

    codes.addEventListener('input', saveOpts);
    filter.addEventListener('change', saveOpts);
    folder.addEventListener('change', saveOpts);
    conc.addEventListener('change', saveOpts);

    $('__plm_spec_start__').addEventListener('click', startTask);
    $('__plm_spec_stop__').addEventListener('click', () => {
      state.stopped = true;
      if (state.stopController) state.stopController.abort();
      log('已请求停止，当前文件下载完后将中止');
    });
    $('__plm_spec_min__').addEventListener('click', () => {
      const body = $('__plm_spec_body__');
      body.style.display = body.style.display === 'none' ? '' : 'none';
    });

    bindDrag();
    log('就绪。请输入物料号，可加 Tab/逗号备注。');
  }

  function onReady(fn) {
    if (document.body) fn();
    else document.addEventListener('DOMContentLoaded', fn, { once: true });
  }

  onReady(init);
})();
