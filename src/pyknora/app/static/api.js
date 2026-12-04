// ================================================================
//  PyKnora 前端 —— API 客户端 & 全局基础设施
//  提供：fetch 拦截器（自动 CSRF）、REST API 封装、SSE 流式、全局 state、工具函数
//  依赖：window.__PK_CONFIG__ 必须在本文件前注入（见 index.html 顶部）
// ================================================================
(function () {
  'use strict';

  const API = '/api/v1';
  const CSRF_COOKIE = window.__PK_CONFIG__.CSRF_COOKIE;
  const CSRF_HEADER = window.__PK_CONFIG__.CSRF_HEADER;

  // ---------------------------------------------------------------- readCookie
  function readCookie(name) {
    const m = document.cookie.match('(^|; )' + name + '=([^;]*)');
    return m ? decodeURIComponent(m[2]) : '';
  }

  // ---------------------------------------------------------------- fetch 拦截
  // 全局重写 fetch：写请求自动从 cookie 读取 CSRF token 并写入 header
  const origFetch = window.fetch.bind(window);
  window.fetch = function (input, init) {
    init = init || {};
    const headers = new Headers(init.headers || {});
    const method = (init.method || (typeof input === 'object' && input.method) || 'GET').toUpperCase();
    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method) && !headers.has(CSRF_HEADER)) {
      const token = readCookie(CSRF_COOKIE);
      if (token) headers.set(CSRF_HEADER, token);
    }
    init.headers = headers;
    init.credentials = init.credentials || 'same-origin';
    return origFetch(input, init);
  };

  // ---------------------------------------------------------------- parseSSE
  function parseSSE(raw) {
    if (!raw.trim()) return null;
    const lines = raw.split('\n');
    let event = 'message';
    const dataLines = [];
    for (const line of lines) {
      if (line.startsWith('event:')) event = line.slice(6).trim();
      else if (line.startsWith('data:')) dataLines.push(line.slice(5));
    }
    let data = null;
    try { data = JSON.parse(dataLines.join('')); } catch { data = dataLines.join(''); }
    return { event, data };
  }

  // ---------------------------------------------------------------- window.api
  window.api = {
    /** 通用 REST 调用 */
    async request(method, path, body) {
      const opts = { method, headers: {} };
      if (body !== undefined && body !== null && !(body instanceof FormData)) {
        opts.headers['Content-Type'] = 'application/json';
        opts.body = JSON.stringify(body);
      } else if (body instanceof FormData) {
        opts.body = body;
      }
      const res = await fetch(API + path, opts);
      const text = await res.text();
      let data = null;
      try { data = text ? JSON.parse(text) : null; } catch { data = text; }
      if (!res.ok) {
        const msg = (data && (data.error || data.detail)) || `HTTP ${res.status}`;
        throw new Error(typeof msg === 'string' ? msg : JSON.stringify(msg));
      }
      return (data && 'data' in data) ? data.data : data;
    },
    get: (p) => window.api.request('GET', p),
    post: (p, b) => window.api.request('POST', p, b),
    put: (p, b) => window.api.request('PUT', p, b),
    patch: (p, b) => window.api.request('PATCH', p, b),
    del: (p) => window.api.request('DELETE', p),

    /**
     * POST + body 的 SSE 流式（EventSource 不支持 POST）
     * 用 fetch + ReadableStream 手动解析 event/data 帧
     */
    stream(path, body, onEvent, onDone, onError) {
      fetch(API + path, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
        credentials: 'same-origin',
      }).then(async (res) => {
        if (!res.ok) {
          onError && onError(new Error('HTTP ' + res.status));
          return;
        }
        const reader = res.body.getReader();
        const decoder = new TextDecoder();
        let buf = '';
        while (true) {
          const { done, value } = await reader.read();
          if (done) break;
          buf += decoder.decode(value, { stream: true });
          const parts = buf.split('\n\n');
          buf = parts.pop(); // 保留未完整的帧
          for (const part of parts) {
            const event = parseSSE(part);
            if (event) onEvent(event);
          }
        }
        if (buf.trim()) {
          const event = parseSSE(buf);
          if (event) onEvent(event);
        }
        onDone && onDone();
      }).catch((err) => onError && onError(err));
    },
  };

  // ---------------------------------------------------------------- window.state
  window.state = {
    user: null,             // 当前登录用户
    workspace: null,        // { workspace_id, name, ... }
    knowledgeBases: [],     // 当前工作区下的知识库列表
    currentKb: null,        // 正在浏览的知识库详情（kbId）
    csrfReady: false,       // 是否已拉过一次 CSRF cookie
  };

  // ---------------------------------------------------------------- window.Utils
  window.Utils = {
    uuid() {
      return ([1e7] + -1e3 + -4e3 + -8e3 + -1e11).replace(/[018]/g, (c) =>
        (c ^ crypto.getRandomValues(new Uint8Array(1))[0] & 15 >> c / 4).toString(16)
      );
    },

    fmtDate(d) {
      if (!d) return '';
      const dt = typeof d === 'string' ? new Date(d) : d;
      return dt.toLocaleString('zh-CN', { month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit' });
    },

    showToast(msg, type = 'info') {
      const colors = { info: 'bg-slate-800', success: 'bg-emerald-600', error: 'bg-rose-600', warn: 'bg-amber-500' };
      const el = document.createElement('div');
      el.className = `fixed top-4 right-4 z-50 text-white px-4 py-2 rounded-lg shadow-lg text-sm fade-in ${colors[type] || colors.info}`;
      el.textContent = msg;
      document.body.appendChild(el);
      setTimeout(() => {
        el.style.opacity = '0';
        el.style.transition = 'opacity 0.3s';
        setTimeout(() => el.remove(), 300);
      }, 2800);
    },

    async tryCsrf() {
      try {
        const r = await fetch(API + '/auth/csrf', { credentials: 'same-origin' });
        const j = await r.json();
        state.csrfReady = true;
        return j.data?.csrf_token;
      } catch {
        return null;
      }
    },
  };

  // 暴露 readCookie 给调试
  window.__readCookie = readCookie;
})();
