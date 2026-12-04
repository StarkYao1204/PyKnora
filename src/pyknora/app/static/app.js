// ================================================================
//  PyKnora 前端 —— 路由 & 页面渲染
//  依赖：window.api, window.state, window.Utils（api.js 注入）
// ================================================================
(function () {
  'use strict';

  const app = document.getElementById('app');

  // ---------------------------------------------------------------- 路由
  const routes = {
    login: renderLogin,
    workspaces: renderWorkspaces,
    kb: renderKnowledgeBase,
    qa: renderQA,
    models: renderModels,
    members: renderMembers,
    audit: renderAudit,
  };

  function navigate(hash, replace = false) {
    const url = '#' + hash;
    if (replace) history.replaceState(null, '', url);
    else location.hash = url;
  }

  function currentRoute() {
    const h = (location.hash || '#login').replace(/^#/, '');
    const [name, ...rest] = h.split('/');
    return { name, params: rest };
  }

  async function router() {
    const { name, params } = currentRoute();
    app.innerHTML = '';

    if (name !== 'login') {
      try {
        if (!state.csrfReady) await Utils.tryCsrf();
        state.user = await api.get('/auth/me');
      } catch (e) {
        navigate('login', true);
        return;
      }
    }

    const handler = routes[name] || renderLogin;
    await handler(params);
  }

  // ---------------------------------------------------------------- 启动
  window.addEventListener('hashchange', router);
  (async () => {
    await Utils.tryCsrf();
    router();
  })();

  // ================================================================
  //  工具（HTML 安全 & 简易 markdown）
  // ================================================================
  function escapeHtml(s) {
    if (s === null || s === undefined) return '';
    return String(s).replace(/[&<>"']/g, (c) => ({
      '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
    }[c]));
  }

  function markdownish(text) {
    if (!text) return '';
    return escapeHtml(text)
      .replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
      .replace(/\n/g, '<br>')
      .replace(/\[(\d+)\]/g, '<span class="inline-block bg-indigo-100 text-indigo-700 text-xs px-1.5 rounded mx-0.5">$1</span>');
  }

  // ================================================================
  //  登录页
  // ================================================================
  async function renderLogin() {
    app.innerHTML = `
      <div class="min-h-screen flex items-center justify-center bg-gradient-to-br from-indigo-500 via-purple-500 to-pink-500 p-4">
        <div class="bg-white rounded-2xl shadow-2xl w-full max-w-md p-8 fade-in">
          <div class="text-center mb-8">
            <div class="inline-flex items-center justify-center w-16 h-16 bg-gradient-to-br from-indigo-500 to-purple-600 rounded-2xl mb-4">
              <svg class="w-8 h-8 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253"/></svg>
            </div>
            <h1 class="text-2xl font-bold text-slate-800">PyKnora</h1>
            <p class="text-slate-500 text-sm mt-1">企业可信知识问答平台</p>
          </div>

          <form id="login-form" class="space-y-4">
            <div>
              <label class="block text-sm font-medium text-slate-700 mb-1">用户名</label>
              <input id="username" type="text" autocomplete="username"
                class="w-full px-3 py-2 border border-slate-300 rounded-lg focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 outline-none transition" />
            </div>
            <div>
              <label class="block text-sm font-medium text-slate-700 mb-1">密码</label>
              <input id="password" type="password" autocomplete="current-password"
                class="w-full px-3 py-2 border border-slate-300 rounded-lg focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 outline-none transition" />
            </div>
            <button type="submit" id="login-btn"
              class="w-full bg-gradient-to-r from-indigo-500 to-purple-600 text-white py-2.5 rounded-lg font-medium hover:opacity-90 transition disabled:opacity-50 disabled:cursor-not-allowed">
              登录
            </button>
          </form>
          <p id="login-error" class="text-rose-600 text-sm mt-3 hidden"></p>
        </div>
      </div>
    `;

    const form = document.getElementById('login-form');
    const errEl = document.getElementById('login-error');
    const btn = document.getElementById('login-btn');

    form.addEventListener('submit', async (e) => {
      e.preventDefault();
      errEl.classList.add('hidden');
      btn.disabled = true; btn.textContent = '登录中...';
      try {
        await api.post('/auth/login', {
          username: document.getElementById('username').value,
          password: document.getElementById('password').value,
        });
        Utils.showToast('登录成功', 'success');
        navigate('workspaces');
      } catch (err) {
        errEl.textContent = err.message || '登录失败';
        errEl.classList.remove('hidden');
      } finally {
        btn.disabled = false; btn.textContent = '登录';
      }
    });
  }

  // ================================================================
  //  主布局（带侧边栏）
  // ================================================================
  function layout(activePage, contentHtml) {
    return `
      <div class="flex min-h-screen">
        <aside class="w-64 bg-white border-r border-slate-200 flex flex-col">
          <div class="p-5 border-b border-slate-100">
            <div class="flex items-center gap-2">
              <div class="w-9 h-9 bg-gradient-to-br from-indigo-500 to-purple-600 rounded-lg flex items-center justify-center">
                <svg class="w-5 h-5 text-white" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253"/></svg>
              </div>
              <div>
                <div class="font-bold text-slate-800">PyKnora</div>
                <div class="text-xs text-slate-400">知识问答平台</div>
              </div>
            </div>
          </div>

          <div id="workspace-selector" class="px-5 py-3 border-b border-slate-100"></div>

          <nav class="flex-1 p-3 space-y-1 overflow-y-auto">
            <a href="#workspaces" class="flex items-center gap-2 px-3 py-2 rounded-lg text-sm transition ${activePage === 'workspaces' ? 'bg-indigo-50 text-indigo-700 font-medium' : 'text-slate-600 hover:bg-slate-50'}">
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M19 11H5m14 0a2 2 0 012 2v6a2 2 0 01-2 2H5a2 2 0 01-2-2v-6a2 2 0 012-2m14 0V9a2 2 0 00-2-2M5 11V9a2 2 0 012-2m0 0V5a2 2 0 012-2h6a2 2 0 012 2v2M7 7h10"/></svg>
              知识库管理
            </a>
            ${state.workspace ? `
            <a href="#qa" class="flex items-center gap-2 px-3 py-2 rounded-lg text-sm transition ${activePage === 'qa' ? 'bg-indigo-50 text-indigo-700 font-medium' : 'text-slate-600 hover:bg-slate-50'}">
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M8 12h.01M12 12h.01M16 12h.01M21 12c0 4.418-4.03 8-9 8a9.863 9.863 0 01-4.255-.949L3 20l1.395-3.72C3.512 15.042 3 13.574 3 12c0-4.418 4.03-8 9-8s9 3.582 9 8z"/></svg>
              智能问答
            </a>
            <a href="#models" class="flex items-center gap-2 px-3 py-2 rounded-lg text-sm transition ${activePage === 'models' ? 'bg-indigo-50 text-indigo-700 font-medium' : 'text-slate-600 hover:bg-slate-50'}">
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9.75 17L9 20l-1 1h8l-1-1-.75-3M3 13h18M5 17h14a2 2 0 002-2V5a2 2 0 00-2-2H5a2 2 0 00-2 2v10a2 2 0 002 2z"/></svg>
              模型配置
            </a>
            <a href="#members" class="flex items-center gap-2 px-3 py-2 rounded-lg text-sm transition ${activePage === 'members' ? 'bg-indigo-50 text-indigo-700 font-medium' : 'text-slate-600 hover:bg-slate-50'}">
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M17 20h5v-2a3 3 0 00-5.356-1.857M17 20H7m10 0v-2c0-.656-.126-1.283-.356-1.857M7 20H2v-2a3 3 0 015.356-1.857M7 20v-2c0-.656.126-1.283.356-1.857m0 0a5.002 5.002 0 019.288 0M15 7a3 3 0 11-6 0 3 3 0 016 0zm6 3a2 2 0 11-4 0 2 2 0 014 0zM7 10a2 2 0 11-4 0 2 2 0 014 0z"/></svg>
              成员管理
            </a>
            <a href="#audit" class="flex items-center gap-2 px-3 py-2 rounded-lg text-sm transition ${activePage === 'audit' ? 'bg-indigo-50 text-indigo-700 font-medium' : 'text-slate-600 hover:bg-slate-50'}">
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"/></svg>
              审计日志
            </a>
            ` : ''}
          </nav>

          <div class="p-3 border-t border-slate-100">
            <div class="flex items-center gap-3 px-2 py-2 rounded-lg hover:bg-slate-50 cursor-pointer" id="user-menu">
              <div class="w-8 h-8 bg-gradient-to-br from-slate-500 to-slate-700 rounded-full flex items-center justify-center text-white text-xs font-bold" id="user-avatar">?</div>
              <div class="flex-1 min-w-0">
                <div class="text-sm font-medium text-slate-700 truncate" id="user-name">...</div>
                <div class="text-xs text-slate-400 truncate" id="user-role">...</div>
              </div>
              <button id="logout-btn" title="退出登录" class="text-slate-400 hover:text-rose-500">
                <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M17 16l4-4m0 0l-4-4m4 4H7m6 4v1a3 3 0 01-3 3H6a3 3 0 01-3-3V7a3 3 0 013-3h4a3 3 0 013 3v1"/></svg>
              </button>
            </div>
          </div>
        </aside>

        <main class="flex-1 overflow-auto">${contentHtml}</main>
      </div>
    `;
  }

  // ---------------------------------------------------------------- layout 辅助
  async function loadUserHeader() {
    const me = state.user;
    if (!me) return;
    const avatar = document.getElementById('user-avatar');
    const name = document.getElementById('user-name');
    const role = document.getElementById('user-role');
    if (avatar) avatar.textContent = (me.username || me.name || '?').charAt(0).toUpperCase();
    if (name) name.textContent = me.username || me.name || 'User';
    if (role) role.textContent = me.role || '';

    document.getElementById('logout-btn')?.addEventListener('click', async () => {
      try { await api.post('/auth/logout'); } catch {}
      state.user = null; state.workspace = null;
      Utils.showToast('已退出登录', 'success');
      navigate('login');
    });
  }

  async function loadWorkspaceSelector() {
    const sel = document.getElementById('workspace-selector');
    if (!sel) return;
    try {
      const ws = await api.get('/workspaces');
      const list = ws.items || (Array.isArray(ws) ? ws : []);
      state._workspaceList = list;
      if (list.length === 0) {
        sel.innerHTML = `<div class="text-xs text-slate-400">暂无工作区</div>`;
        return;
      }
      const currentId = state.workspace?.workspace_id;
      sel.innerHTML = `
        <div class="text-xs text-slate-400 mb-1">当前工作区</div>
        <select id="ws-select" class="w-full text-sm border border-slate-200 rounded-lg px-2 py-1.5 bg-white focus:ring-2 focus:ring-indigo-500 outline-none cursor-pointer">
          ${list.map((w) => `<option value="${w.workspace_id}" ${w.workspace_id === currentId ? 'selected' : ''}>${w.name}</option>`).join('')}
        </select>
      `;
      sel.querySelector('#ws-select').addEventListener('change', (e) => {
        const ws = list.find((w) => w.workspace_id === e.target.value);
        state.workspace = ws;
        state.knowledgeBases = [];
        router();
      });
      if (!state.workspace && list.length > 0) state.workspace = list[0];
    } catch (e) {
      sel.innerHTML = `<div class="text-xs text-rose-400">加载失败</div>`;
    }
  }

  // ================================================================
  //  知识库管理页
  // ================================================================
  async function renderWorkspaces() {
    app.innerHTML = layout('workspaces', `
      <div class="p-8">
        <div class="flex items-center justify-between mb-6">
          <div>
            <h2 class="text-2xl font-bold text-slate-800">知识库管理</h2>
            <p class="text-sm text-slate-500 mt-1">创建和管理你的知识库，上传文档构建智能问答</p>
          </div>
          <button id="create-kb-btn" class="bg-indigo-600 hover:bg-indigo-700 text-white px-4 py-2 rounded-lg text-sm font-medium transition flex items-center gap-1">
            <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 4v16m8-8H4"/></svg>
            新建知识库
          </button>
        </div>
        <div id="kb-list" class="grid gap-4 md:grid-cols-2 lg:grid-cols-3"></div>
      </div>
    `);
    await loadUserHeader();
    await loadWorkspaceSelector();
    await loadKnowledgeBases();
    document.getElementById('create-kb-btn').addEventListener('click', openCreateKbModal);
  }

  async function loadKnowledgeBases() {
    const listEl = document.getElementById('kb-list');
    if (!state.workspace || !listEl) return;
    listEl.innerHTML = `<div class="spinner"></div>`;
    try {
      const kbs = await api.get(`/workspaces/${state.workspace.workspace_id}/knowledge-bases`);
      state.knowledgeBases = kbs || [];
      if (!kbs || kbs.length === 0) {
        listEl.innerHTML = `
          <div class="col-span-full text-center py-16 text-slate-400">
            <svg class="w-16 h-16 mx-auto mb-3 text-slate-300" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 6.253v13m0-13C10.832 5.477 9.246 5 7.5 5S4.168 5.477 3 6.253v13C4.168 18.477 5.754 18 7.5 18s3.332.477 4.5 1.253m0-13C13.168 5.477 14.754 5 16.5 5c1.747 0 3.332.477 4.5 1.253v13C19.832 18.477 18.247 18 16.5 18c-1.746 0-3.332.477-4.5 1.253"/></svg>
            <p>还没有知识库，点击右上角按钮创建一个</p>
          </div>`;
        return;
      }
      listEl.innerHTML = kbs.map((kb) => `
        <div class="bg-white border border-slate-200 rounded-xl p-5 hover:shadow-md transition cursor-pointer fade-in" data-kb="${kb.kb_id}">
          <div class="flex items-start justify-between mb-3">
            <div class="w-10 h-10 bg-indigo-50 rounded-lg flex items-center justify-center">
              <svg class="w-5 h-5 text-indigo-600" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 6h16M4 10h16M4 14h16M4 18h16"/></svg>
            </div>
            <span class="badge bg-indigo-100 text-indigo-700">知识库</span>
          </div>
          <h3 class="font-semibold text-slate-800 mb-1">${escapeHtml(kb.name)}</h3>
          <p class="text-sm text-slate-500 line-clamp-2">${escapeHtml(kb.description || '暂无描述')}</p>
          <div class="text-xs text-slate-400 mt-3">创建于 ${Utils.fmtDate(kb.created_at)}</div>
        </div>
      `).join('');
      listEl.querySelectorAll('[data-kb]').forEach((card) => {
        card.addEventListener('click', () => navigate('kb/' + card.dataset.kb));
      });
    } catch (e) {
      listEl.innerHTML = `<div class="col-span-full text-center text-rose-500">加载失败：${escapeHtml(e.message)}</div>`;
    }
  }

  function openCreateKbModal() {
    const modal = document.createElement('div');
    modal.className = 'fixed inset-0 bg-black/40 z-50 flex items-center justify-center p-4';
    modal.innerHTML = `
      <div class="bg-white rounded-xl shadow-2xl w-full max-w-md fade-in">
        <div class="p-5 border-b border-slate-100">
          <h3 class="font-semibold text-slate-800">新建知识库</h3>
        </div>
        <form id="create-kb-form" class="p-5 space-y-4">
          <div>
            <label class="block text-sm font-medium text-slate-700 mb-1">名称 *</label>
            <input id="kb-name" type="text" required maxlength="200"
              class="w-full px-3 py-2 border border-slate-300 rounded-lg focus:ring-2 focus:ring-indigo-500 outline-none" />
          </div>
          <div>
            <label class="block text-sm font-medium text-slate-700 mb-1">描述</label>
            <textarea id="kb-desc" rows="3" maxlength="2000"
              class="w-full px-3 py-2 border border-slate-300 rounded-lg focus:ring-2 focus:ring-indigo-500 outline-none resize-none"></textarea>
          </div>
          <div class="flex justify-end gap-2 pt-2">
            <button type="button" class="px-4 py-2 text-sm border border-slate-300 rounded-lg hover:bg-slate-50" id="cancel">取消</button>
            <button type="submit" class="px-4 py-2 text-sm bg-indigo-600 text-white rounded-lg hover:bg-indigo-700">创建</button>
          </div>
        </form>
      </div>
    `;
    document.body.appendChild(modal);
    modal.querySelector('#cancel').onclick = () => modal.remove();
    modal.addEventListener('click', (e) => { if (e.target === modal) modal.remove(); });
    modal.querySelector('#create-kb-form').addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        await api.post(`/workspaces/${state.workspace.workspace_id}/knowledge-bases`, {
          name: document.getElementById('kb-name').value.trim(),
          description: document.getElementById('kb-desc').value.trim() || null,
        });
        modal.remove();
        Utils.showToast('知识库创建成功', 'success');
        await loadKnowledgeBases();
      } catch (err) {
        Utils.showToast(err.message, 'error');
      }
    });
  }

  // ================================================================
  //  知识库详情页（文档列表 + 上传）
  // ================================================================
  async function renderKnowledgeBase(params) {
    const kbId = params[0];
    app.innerHTML = layout('kb', `
      <div class="p-8">
        <div class="flex items-center gap-2 text-sm text-slate-500 mb-4">
          <a href="#workspaces" class="hover:text-indigo-600">知识库管理</a>
          <span>/</span>
          <span id="kb-crumb">加载中...</span>
        </div>

        <div class="bg-white border border-slate-200 rounded-xl p-6 mb-6">
          <div id="kb-header" class="flex items-start justify-between"></div>
        </div>

        <div class="grid lg:grid-cols-2 gap-6">
          <div class="bg-white border border-slate-200 rounded-xl p-6">
            <h3 class="font-semibold text-slate-800 mb-4 flex items-center gap-2">
              <svg class="w-5 h-5 text-indigo-500" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M4 16v1a3 3 0 003 3h10a3 3 0 003-3v-1m-4-8l-4-4m0 0L8 8m4-4v12"/></svg>
              上传文档
            </h3>
            <div id="drop-zone" class="drop-zone border-2 border-dashed border-slate-300 rounded-lg p-8 text-center hover:border-indigo-400 transition cursor-pointer">
              <svg class="w-10 h-10 mx-auto mb-3 text-slate-400" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M7 16a4 4 0 01-.88-7.903A5 5 0 1115.9 6L16 6a5 5 0 011 9.9M15 13l-3-3m0 0l-3 3m3-3v12"/></svg>
              <p class="text-sm text-slate-600">点击选择文件，或拖拽到这里</p>
              <p class="text-xs text-slate-400 mt-1">支持 .txt / .md / .pdf / .docx / .html，单文件 ≤ 30MB</p>
              <input type="file" id="file-input" class="hidden" accept=".txt,.md,.pdf,.docx,.html,.htm" multiple />
            </div>
            <div id="upload-status" class="mt-4 space-y-2"></div>
          </div>

          <div class="bg-white border border-slate-200 rounded-xl p-6">
            <h3 class="font-semibold text-slate-800 mb-4 flex items-center gap-2">
              <svg class="w-5 h-5 text-indigo-500" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"/></svg>
              文档列表 <span class="text-slate-400 font-normal text-sm" id="doc-count"></span>
            </h3>
            <div id="doc-list" class="space-y-2"></div>
          </div>
        </div>
      </div>
    `);
    await loadUserHeader();
    await loadWorkspaceSelector();

    let kb;
    try {
      kb = await api.get(`/workspaces/${state.workspace.workspace_id}/knowledge-bases/${kbId}`);
      state.currentKb = kb;
      document.getElementById('kb-crumb').textContent = kb.name;
      document.getElementById('kb-header').innerHTML = `
        <div>
          <h2 class="text-xl font-bold text-slate-800">${escapeHtml(kb.name)}</h2>
          <p class="text-sm text-slate-500 mt-1">${escapeHtml(kb.description || '暂无描述')}</p>
        </div>
        <div class="flex items-center gap-2">
          <button onclick="location.hash='#workspaces'" class="text-sm text-slate-500 hover:text-slate-700 px-3 py-1.5 border border-slate-200 rounded-lg">返回列表</button>
          <button onclick="location.hash='#qa'" class="text-sm bg-indigo-600 text-white px-4 py-1.5 rounded-lg hover:bg-indigo-700">开始问答 →</button>
        </div>
      `;
    } catch (e) {
      Utils.showToast('知识库不存在或无权限', 'error');
      navigate('workspaces', true);
      return;
    }

    const dropZone = document.getElementById('drop-zone');
    const fileInput = document.getElementById('file-input');
    dropZone.addEventListener('click', () => fileInput.click());
    dropZone.addEventListener('dragover', (e) => { e.preventDefault(); dropZone.classList.add('drag-over'); });
    dropZone.addEventListener('dragleave', () => dropZone.classList.remove('drag-over'));
    dropZone.addEventListener('drop', (e) => {
      e.preventDefault(); dropZone.classList.remove('drag-over');
      handleFiles(e.dataTransfer.files);
    });
    fileInput.addEventListener('change', () => handleFiles(fileInput.files));

    await loadDocuments(kbId);
  }

  async function loadDocuments(kbId) {
    const listEl = document.getElementById('doc-list');
    const countEl = document.getElementById('doc-count');
    if (!listEl) return;
    try {
      const docs = await api.get(`/workspaces/${state.workspace.workspace_id}/knowledge-bases/${kbId}/documents`);
      countEl.textContent = docs.length ? `(${docs.length})` : '';
      if (!docs.length) {
        listEl.innerHTML = `<div class="text-center text-slate-400 py-8 text-sm">暂无文档，上传开始吧</div>`;
        return;
      }
      listEl.innerHTML = docs.map((d) => `
        <div class="flex items-center gap-3 p-3 border border-slate-100 rounded-lg hover:bg-slate-50 fade-in group">
          <div class="w-9 h-9 bg-indigo-50 rounded flex items-center justify-center flex-shrink-0">
            <svg class="w-4 h-4 text-indigo-500" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M9 12h6m-6 4h6m2 5H7a2 2 0 01-2-2V5a2 2 0 012-2h5.586a1 1 0 01.707.293l5.414 5.414a1 1 0 01.293.707V19a2 2 0 01-2 2z"/></svg>
          </div>
          <div class="flex-1 min-w-0">
            <div class="font-medium text-sm text-slate-800 truncate">${escapeHtml(d.title)}</div>
            <div class="text-xs text-slate-400">${escapeHtml(d.source_type || '')} · ${Utils.fmtDate(d.created_at)}</div>
          </div>
          <span class="badge ${d.active_version_id ? 'bg-emerald-100 text-emerald-700' : 'bg-slate-100 text-slate-600'}">${d.active_version_id ? '已发布' : '待处理'}</span>
          <button class="doc-del-btn opacity-0 group-hover:opacity-100 text-xs text-rose-500 hover:text-rose-700 px-2 py-1" data-id="${d.document_id}" data-title="${escapeHtml(d.title)}">删除</button>
        </div>
      `).join('');
      listEl.querySelectorAll('.doc-del-btn').forEach((btn) => {
        btn.onclick = async () => {
          const id = btn.dataset.id; const title = btn.dataset.title;
          if (!confirm(`确认删除文档「${title}」？此操作不可撤销。`)) return;
          btn.disabled = true; btn.textContent = '删除中...';
          try {
            await api.del(`/workspaces/${state.workspace.workspace_id}/knowledge-bases/${kbId}/documents/${id}`);
            Utils.showToast('已删除', 'success');
            loadDocuments(kbId);
          } catch (e) {
            Utils.showToast('删除失败：' + e.message, 'error');
            btn.disabled = false; btn.textContent = '删除';
          }
        };
      });
    } catch (e) {
      listEl.innerHTML = `<div class="text-rose-500 text-sm">加载失败：${escapeHtml(e.message)}</div>`;
    }
  }

  async function handleFiles(files) {
    const kbId = state.currentKb?.kb_id;
    if (!kbId) return;
    const statusEl = document.getElementById('upload-status');
    for (const file of files) {
      const rowId = 'upload-' + Math.random().toString(36).slice(2, 8);
      statusEl.insertAdjacentHTML('beforeend', `
        <div id="${rowId}" class="flex items-center gap-3 p-2 bg-slate-50 rounded-lg fade-in">
          <div class="flex-1 min-w-0">
            <div class="text-sm font-medium text-slate-700 truncate">${escapeHtml(file.name)}</div>
            <div class="text-xs text-slate-500 status-text">准备上传...</div>
          </div>
          <div class="spinner" id="${rowId}-spinner"></div>
        </div>
      `);
      const spinner = document.getElementById(rowId + '-spinner');
      const statusText = document.querySelector('#' + rowId + ' .status-text');
      try {
        const formData = new FormData();
        formData.append('file', file);
        const res = await fetch(
          `/api/v1/workspaces/${state.workspace.workspace_id}/knowledge-bases/${kbId}/documents/upload`,
          { method: 'POST', body: formData, credentials: 'same-origin' }
        );
        const data = await res.json();
        if (!res.ok) {
          throw new Error((data && data.error) || `HTTP ${res.status}`);
        }
        const result = (data && 'data' in data) ? data.data : data;
        spinner.remove();
        if (result.verdict === 'UNCHANGED') {
          statusText.textContent = '内容未变化，跳过';
          statusText.className = 'text-xs text-emerald-600';
        } else {
          statusText.textContent = `已受理 (${result.job_id?.slice(0, 8)}...)，入库任务运行中...`;
          statusText.className = 'text-xs text-blue-600';
          if (result.job_id) pollJob(result.job_id, rowId);
          else loadDocuments(kbId);
        }
      } catch (err) {
        spinner.remove();
        statusText.textContent = '上传失败：' + (err.message || err);
        statusText.className = 'text-xs text-rose-600';
      }
    }
  }

  async function pollJob(jobId, rowId) {
    const spinner = document.getElementById(rowId + '-spinner');
    const row = document.getElementById(rowId);
    const statusEl = row?.querySelector('.status-text');
    const kbId = state.currentKb?.kb_id;
    for (let i = 0; i < 60; i++) {
      await new Promise((r) => setTimeout(r, 2000));
      try {
        const job = await api.get(`/workspaces/${state.workspace.workspace_id}/ingestion-jobs/${jobId}`);
        const map = {
          QUEUED: ['排队中', 'text-amber-600'],
          PARSING: ['解析中', 'text-blue-600'],
          EMBEDDING: ['向量化中', 'text-blue-600'],
          INDEXING: ['索引中', 'text-blue-600'],
          PUBLISHING: ['发布中', 'text-blue-600'],
          READY: ['入库完成 ✓', 'text-emerald-600'],
          FAILED: ['入库失败', 'text-rose-600'],
          DONE: ['入库完成 ✓', 'text-emerald-600'],
        };
        const [label, cls] = map[job.status] || [job.status, 'text-slate-600'];
        if (statusEl) { statusEl.textContent = label; statusEl.className = 'text-xs ' + cls; }
        if (['READY', 'DONE', 'FAILED'].includes(job.status)) { spinner?.remove(); break; }
      } catch { /* 忽略轮询错误 */ }
    }
    if (kbId) loadDocuments(kbId);
  }

  // ================================================================
  //  问答页（SSE 流式 + 引用）
  // ================================================================
  async function renderQA() {
    if (!state.workspace) { navigate('workspaces', true); return; }
    app.innerHTML = layout('qa', `
      <div class="flex flex-col h-screen">
        <div class="border-b border-slate-200 bg-white px-8 py-4">
          <div class="flex items-center justify-between gap-4">
            <div class="flex items-center gap-2 flex-1">
              <span class="text-sm text-slate-600 font-medium">知识库：</span>
              <div id="kb-picker" class="flex flex-wrap gap-2"></div>
            </div>
            <button id="clear-btn" class="text-sm text-slate-500 hover:text-slate-700 px-3 py-1.5 border border-slate-200 rounded-lg">
              清空对话
            </button>
          </div>
        </div>

        <div id="chat-area" class="flex-1 overflow-y-auto px-8 py-6 space-y-4"></div>

        <div class="border-t border-slate-200 bg-white px-8 py-4">
          <div class="max-w-3xl mx-auto flex items-end gap-3">
            <textarea id="qa-input" rows="2" placeholder="在这里提问... (Ctrl+Enter 发送)"
              class="flex-1 px-4 py-2.5 border border-slate-300 rounded-xl focus:ring-2 focus:ring-indigo-500 focus:border-indigo-500 outline-none resize-none text-sm"></textarea>
            <button id="qa-send" class="bg-indigo-600 hover:bg-indigo-700 text-white px-5 py-2.5 rounded-xl text-sm font-medium transition flex items-center gap-1 disabled:opacity-50">
              <svg class="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24"><path stroke-linecap="round" stroke-linejoin="round" stroke-width="2" d="M12 19l9 2-9-18-9 18 9-2zm0 0v-8"/></svg>
              发送
            </button>
          </div>
        </div>
      </div>
    `);
    await loadUserHeader();
    await loadWorkspaceSelector();

    const picker = document.getElementById('kb-picker');
    if (state.knowledgeBases.length === 0) {
      try {
        state.knowledgeBases = await api.get(`/workspaces/${state.workspace.workspace_id}/knowledge-bases`);
      } catch { /* 忽略 */ }
    }
    const selectedKbs = new Set(state.knowledgeBases.map((k) => k.kb_id));
    picker.innerHTML = state.knowledgeBases.length
      ? state.knowledgeBases.map((kb) => `
          <label class="inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs cursor-pointer transition ${selectedKbs.has(kb.kb_id) ? 'bg-indigo-100 text-indigo-700' : 'bg-slate-100 text-slate-500 hover:bg-slate-200'}">
            <input type="checkbox" class="sr-only" data-kb="${kb.kb_id}" ${selectedKbs.has(kb.kb_id) ? 'checked' : ''} />
            ${escapeHtml(kb.name)}
          </label>
        `).join('')
      : `<span class="text-sm text-rose-500">没有可用知识库，请先去「知识库管理」创建</span>`;

    picker.querySelectorAll('label').forEach((lbl) => {
      lbl.addEventListener('click', (e) => {
        e.preventDefault();
        const cb = lbl.querySelector('input');
        cb.checked = !cb.checked;
        if (cb.checked) {
          lbl.className = 'inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs cursor-pointer transition bg-indigo-100 text-indigo-700';
          selectedKbs.add(cb.dataset.kb);
        } else {
          lbl.className = 'inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-xs cursor-pointer transition bg-slate-100 text-slate-500 hover:bg-slate-200';
          selectedKbs.delete(cb.dataset.kb);
        }
      });
    });

    const input = document.getElementById('qa-input');
    const sendBtn = document.getElementById('qa-send');
    input.addEventListener('keydown', (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') sendQuestion(selectedKbs);
    });
    sendBtn.addEventListener('click', () => sendQuestion(selectedKbs));
    document.getElementById('clear-btn').addEventListener('click', () => {
      document.getElementById('chat-area').innerHTML = '';
      window._qaConversationId = null;
    });
  }

  async function sendQuestion(selectedKbs) {
    const input = document.getElementById('qa-input');
    const sendBtn = document.getElementById('qa-send');
    const chatArea = document.getElementById('chat-area');
    const q = input.value.trim();
    const kbIds = Array.from(selectedKbs);
    if (!q) return;
    if (kbIds.length === 0) { Utils.showToast('请至少选择一个知识库', 'warn'); return; }

    chatArea.insertAdjacentHTML('beforeend', `
      <div class="flex justify-end fade-in">
        <div class="msg-user px-4 py-2.5 max-w-[75%] text-sm whitespace-pre-wrap">${escapeHtml(q)}</div>
      </div>
    `);
    input.value = '';
    sendBtn.disabled = true;

    const msgId = 'ai-' + Math.random().toString(36).slice(2, 8);
    chatArea.insertAdjacentHTML('beforeend', `
      <div class="flex fade-in" id="${msgId}">
        <div class="msg-assistant px-4 py-3 max-w-[80%] text-sm">
          <div class="spinner"></div>
        </div>
      </div>
    `);
    const aiEl = document.querySelector('#' + msgId + ' .msg-assistant');

    try {
      const body = { query: q, kb_ids: kbIds };
      if (window._qaConversationId) body.conversation_id = window._qaConversationId;

      let buffer = '';
      let citations = [];

      await new Promise((resolve, reject) => {
        api.stream(
          `/workspaces/${state.workspace.workspace_id}/qa/ask/stream`,
          body,
          (ev) => {
            if (aiEl.querySelector('.spinner')) aiEl.innerHTML = '';

            switch (ev.event) {
              case 'meta':
                buffer = '';
                if (ev.data?.conversation_id) window._qaConversationId = ev.data.conversation_id;
                break;

              case 'citations':
                if (ev.data?.items) {
                  citations = ev.data.items.map((it) => ({
                    title: it.title || it.document_title || it.ref?.document_id || '来源',
                    text: it.text || it.snippet || '',
                  }));
                }
                break;

              case 'delta':
                buffer += ev.data?.text || '';
                aiEl.innerHTML = `<div class="typing-cursor">${markdownish(buffer)}</div>`;
                chatArea.scrollTop = chatArea.scrollHeight;
                break;

              case 'done':
                aiEl.classList.remove('msg-assistant', 'msg-refusal');
                // 后端用终态 data.status 区分 COMPLETED / ABSTAINED / FAILED
                const status = ev.data?.status || 'COMPLETED';
                if (status === 'ABSTAINED' || !buffer) {
                  aiEl.classList.add('msg-refusal');
                } else {
                  aiEl.classList.add('msg-assistant');
                }
                aiEl.innerHTML = markdownish(buffer || ev.data?.answer || '');
                if (citations.length) {
                  const citeHtml = `
                    <div class="mt-3 pt-3 border-t border-slate-200">
                      <div class="text-xs font-semibold text-slate-500 mb-2">📎 引用来源</div>
                      ${citations.map((c, i) => `
                        <div class="citation-card bg-slate-50 px-3 py-2 mb-2 rounded text-xs">
                          <div class="font-medium text-slate-700">[${i + 1}] ${escapeHtml(c.title)}</div>
                          ${c.text ? `<div class="text-slate-500 mt-1 line-clamp-2">${escapeHtml(c.text)}</div>` : ''}
                        </div>
                      `).join('')}
                    </div>`;
                  aiEl.insertAdjacentHTML('beforeend', citeHtml);
                }
                resolve();
                break;

              case 'error':
                const errMsg = ev.data?.error?.message || '生成失败';
                aiEl.innerHTML = `<div class="text-rose-500">❌ ${escapeHtml(errMsg)}</div>`;
                reject(new Error(errMsg));
                break;
            }
          },
          resolve,
          reject
        );
      });
    } catch (err) {
      if (aiEl && !aiEl.innerHTML.includes('rose-500')) {
        aiEl.innerHTML = `<div class="text-rose-500">❌ ${escapeHtml(err.message || '请求失败')}</div>`;
      }
    } finally {
      sendBtn.disabled = false;
      input.focus();
    }
  }

  // ================================================================
  //  模型配置（就绪检查 + 版本列表 + 发布/回滚/探测）
  // ================================================================
  async function renderModels() {
    if (!state.workspace) { navigate('workspaces', true); return; }
    const wsId = state.workspace.workspace_id;
    app.innerHTML = layout('models', `
      <div class="max-w-4xl mx-auto px-8 py-6">
        <h2 class="text-xl font-bold text-slate-800 mb-1">模型配置</h2>
        <p class="text-sm text-slate-500 mb-6">CHAT / EMBEDDING / RERANK 三类模型的就绪状态与版本管理</p>
        <div id="models-body" class="space-y-4"><div class="text-slate-400">加载中…</div></div>
      </div>
    `);
    const body = document.getElementById('models-body');
    try {
      const data = await api.get(`/workspaces/${wsId}/model-configs/readiness`);
      const slots = data.slots || [];
      const typeLabel = { CHAT: '对话模型', EMBEDDING: '嵌入模型', RERANK: '精排模型' };
      const slotCards = slots.map((s) => {
        const readyCls = s.ready ? 'bg-emerald-50 border-emerald-200' : 'bg-amber-50 border-amber-200';
        const statusBadge = s.ready
          ? `<span class="badge bg-emerald-100 text-emerald-700">就绪</span>`
          : `<span class="badge bg-amber-100 text-amber-700">未就绪</span>`;
        const sourceBadge = s.source === 'env'
          ? `<span class="badge bg-sky-100 text-sky-700">环境变量</span>`
          : s.source === 'db'
          ? `<span class="badge bg-violet-100 text-violet-700">数据库</span>`
          : `<span class="badge bg-slate-100 text-slate-500">未配置</span>`;
        return `
          <div class="border ${readyCls} rounded-xl p-5">
            <div class="flex items-center justify-between mb-3">
              <div>
                <div class="flex items-center gap-2 mb-1">
                  <h3 class="font-semibold text-slate-800">${typeLabel[s.model_type]}</h3>
                  ${statusBadge}${sourceBadge}
                </div>
                <div class="text-xs text-slate-500 font-mono">${escapeHtml(s.provider || '—')} · ${escapeHtml(s.model_name || '—')}</div>
              </div>
            </div>
            ${s.ready ? '' : `<div class="text-xs text-amber-700">该槽位当前无生效配置；可以通过环境变量 ${s.model_type}_PROVIDER / ${s.model_type}_MODEL 或数据库管理界面设置</div>`}
          </div>
        `;
      }).join('');
      body.innerHTML = slotCards;
    } catch (e) {
      body.innerHTML = `<div class="text-rose-500 text-sm">加载失败：${escapeHtml(e.message)}</div>`;
    }
  }

  // ================================================================
  //  成员管理（列表 + 邀请 + 角色切换）
  // ================================================================
  async function renderMembers() {
    if (!state.workspace) { navigate('workspaces', true); return; }
    const wsId = state.workspace.workspace_id;
    app.innerHTML = layout('members', `
      <div class="max-w-4xl mx-auto px-8 py-6">
        <div class="flex items-center justify-between mb-4">
          <div>
            <h2 class="text-xl font-bold text-slate-800">成员管理</h2>
            <p class="text-sm text-slate-500">当前工作区的成员与角色</p>
          </div>
        </div>
        <div id="members-body" class="space-y-2"><div class="text-slate-400">加载中…</div></div>
      </div>
    `);
    const body = document.getElementById('members-body');
    try {
      const data = await api.get(`/workspaces/${wsId}/members`);
      const items = data.items || [];
      if (!items.length) {
        body.innerHTML = `<div class="text-slate-400 text-sm text-center py-10">暂无成员</div>`;
        return;
      }
      const roleBadge = (role) => {
        const map = { WORKSPACE_OWNER: 'bg-amber-100 text-amber-700', WORKSPACE_ADMIN: 'bg-indigo-100 text-indigo-700', WORKSPACE_MEMBER: 'bg-slate-100 text-slate-700' };
        const label = { WORKSPACE_OWNER: '所有者', WORKSPACE_ADMIN: '管理员', WORKSPACE_MEMBER: '成员' };
        return `<span class="badge ${map[role] || 'bg-slate-100 text-slate-700'}">${label[role] || role}</span>`;
      };
      body.innerHTML = items.map((m) => `
        <div class="flex items-center gap-3 p-3 border border-slate-100 rounded-lg hover:bg-slate-50">
          <div class="w-9 h-9 bg-gradient-to-br from-slate-500 to-slate-700 rounded-full flex items-center justify-center text-white text-sm font-bold">${escapeHtml((m.username || m.user_id || '?').slice(0,1).toUpperCase())}</div>
          <div class="flex-1 min-w-0">
            <div class="text-sm font-medium text-slate-800 truncate">${escapeHtml(m.username || m.user_id)}</div>
            ${m.email ? `<div class="text-xs text-slate-400 truncate">${escapeHtml(m.email)}</div>` : ''}
          </div>
          ${roleBadge(m.role)}
          <div class="text-xs text-slate-400">加入于 ${Utils.fmtDate(m.joined_at)}</div>
        </div>
      `).join('');
    } catch (e) {
      body.innerHTML = `<div class="text-rose-500 text-sm">加载失败：${escapeHtml(e.message)}</div>`;
    }
  }

  // ================================================================
  //  审计日志
  // ================================================================
  async function renderAudit() {
    if (!state.workspace) { navigate('workspaces', true); return; }
    const wsId = state.workspace.workspace_id;
    app.innerHTML = layout('audit', `
      <div class="max-w-5xl mx-auto px-8 py-6">
        <h2 class="text-xl font-bold text-slate-800 mb-1">审计日志</h2>
        <p class="text-sm text-slate-500 mb-6">工作区内关键操作记录</p>
        <div id="audit-body" class="space-y-2"><div class="text-slate-400">加载中…</div></div>
      </div>
    `);
    const body = document.getElementById('audit-body');
    try {
      const data = await api.get(`/workspaces/${wsId}/audit-events`);
      const items = data.items || [];
      if (!items.length) {
        body.innerHTML = `<div class="text-slate-400 text-sm text-center py-10">暂无审计记录</div>`;
        return;
      }
      body.innerHTML = items.map((e) => `
        <div class="flex items-start gap-3 p-3 border border-slate-100 rounded-lg">
          <div class="flex-1 min-w-0">
            <div class="text-sm text-slate-800">
              <span class="font-semibold">${escapeHtml(e.action || e.event_type || '—')}</span>
              <span class="text-slate-400"> · </span>
              <span class="text-slate-500">${escapeHtml(e.target_type || '')}${e.target_id ? ` / ${escapeHtml(e.target_id)}` : ''}</span>
            </div>
            <div class="text-xs text-slate-400 mt-1">
              ${escapeHtml(e.actor_id || '—')} · ${Utils.fmtDate(e.created_at || e.occurred_at)}
            </div>
          </div>
        </div>
      `).join('');
    } catch (e) {
      body.innerHTML = `<div class="text-rose-500 text-sm">加载失败：${escapeHtml(e.message)}</div>`;
    }
  }
})();
