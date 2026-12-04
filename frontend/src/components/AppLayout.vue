<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import Icon from "./Icon.vue";
import { auth, logout } from "../stores/auth";
import { api } from "../api";
import { chatState, forgetConversation, refreshConversations } from "../stores/chat";

const route = useRoute();
const router = useRouter();
const mobileOpen = ref(false);
const online = ref(true);
const userMenu = ref(false);
const chatModel = ref("");

const buildTime = typeof __BUILD_TIME__ !== "undefined" ? __BUILD_TIME__ : "";

const navItems = computed(() => {
  const items = [
    { name: "chat", label: "可信问答", icon: "chat" },
    { name: "knowledge", label: "知识库与文档", icon: "doc" },
  ];
  if (auth.isAdmin) {
    items.push(
      { name: "members", label: "成员与审核", icon: "users" },
      { name: "models", label: "模型配置", icon: "settings" },
      { name: "retrieval", label: "检索与索引", icon: "search" },
      { name: "audit", label: "运行审计", icon: "audit" },
    );
  }
  items.push({ name: "profile", label: "个人中心", icon: "user" });
  return items;
});

function go(name: string) {
  mobileOpen.value = false;
  router.push({ name });
}

function newChat() {
  mobileOpen.value = false;
  router.push({ path: "/chat", query: { new: String(Date.now()) } });
}

function openConversation(id: string) {
  mobileOpen.value = false;
  router.push({ path: "/chat", query: { id } });
}

async function renameConversation(conversation: { id: string; title: string }) {
  const title = window.prompt("重命名会话", conversation.title);
  if (!title || !title.trim()) return;
  try {
    await api.renameConversation(auth.workspaceId, conversation.id, title.trim());
    conversation.title = title.trim();
  } catch (err: any) {
    window.alert(err?.message || "重命名失败");
  }
}

async function removeConversation(id: string) {
  if (!window.confirm("确定删除该会话？消息会保留用于审计，但不再出现在列表。")) return;
  try {
    await api.deleteConversation(auth.workspaceId, id);
    forgetConversation(id);
    if (route.query.id === id) router.push({ path: "/chat" });
  } catch (err: any) {
    window.alert(err?.message || "删除失败");
  }
}

async function ping() {
  try {
    await api.health();
    online.value = true;
  } catch {
    online.value = false;
  }
}

async function loadChatModel() {
  try {
    const readiness = await api.readiness(auth.workspaceId);
    const chat = (readiness?.slots || []).find((slot: any) => slot.model_type === "CHAT");
    chatModel.value = chat?.model_name || "";
  } catch {
    chatModel.value = "";
  }
}

let timer: number | undefined;

onMounted(() => {
  ping();
  loadChatModel();
  timer = window.setInterval(ping, 30000);
});

onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer);
});

watch(
  () => [auth.workspaceId, auth.user?.user_id],
  () => {
    if (auth.workspaceId && auth.user) {
      refreshConversations(auth.workspaceId);
      loadChatModel();
    }
  },
  { immediate: true },
);

watch(
  () => route.path,
  () => {
    mobileOpen.value = false;
    userMenu.value = false;
  },
);

async function signOut() {
  await logout();
  router.push("/login");
}
</script>

<template>
  <div class="app-shell">
    <aside class="sidebar" :class="{ open: mobileOpen }">
      <div class="brand">
        <img src="/logo-icon.png" alt="PyKnora" class="brand-logo" />
        <span>PyKnora</span>
      </div>

      <div class="workspace-chip">
        <span style="overflow: hidden; text-overflow: ellipsis; white-space: nowrap">
          {{ auth.workspace?.name || "未选择工作区" }}
        </span>
        <span class="badge" :class="auth.isAdmin ? 'info' : 'muted'">
          {{ auth.isAdmin ? "管理员" : "用户" }}
        </span>
      </div>

      <button class="new-chat" @click="newChat">
        <Icon name="plus" :size="14" /> 新建对话
      </button>

      <nav class="nav">
        <button
          v-for="item in navItems"
          :key="item.name"
          class="nav-item"
          :class="{ active: route.name === item.name }"
          @click="go(item.name)"
        >
          <Icon :name="item.icon" :size="16" />
          {{ item.label }}
        </button>

        <template v-if="chatState.items.length">
          <div class="nav-section">历史记录</div>
          <div
            v-for="conversation in chatState.items"
            :key="conversation.id"
            class="history-row"
            style="display: flex; align-items: center; gap: 2px"
          >
            <button
              class="history-item"
              :class="{ active: chatState.activeId === conversation.id }"
              :title="conversation.title"
              style="flex: 1; min-width: 0"
              @click="openConversation(conversation.id)"
            >
              <Icon name="chat" :size="13" />
              <span style="overflow: hidden; text-overflow: ellipsis">{{ conversation.title }}</span>
            </button>
            <button
              class="hist-op"
              title="重命名"
              style="border: 0; background: transparent; color: var(--muted); cursor: pointer"
              @click.stop="renameConversation(conversation)"
            >
              ✎
            </button>
            <button
              class="hist-op"
              title="删除"
              style="border: 0; background: transparent; color: var(--muted); cursor: pointer"
              @click.stop="removeConversation(conversation.id)"
            >
              ✕
            </button>
          </div>
        </template>
      </nav>

      <div class="sidebar-foot">
        <div class="avatar">{{ (auth.displayName || "U").slice(0, 1).toUpperCase() }}</div>
        <div style="min-width: 0; flex: 1">
          <div style="font-size: 12px; font-weight: 600; overflow: hidden; text-overflow: ellipsis">
            {{ auth.displayName }}
          </div>
          <div class="faint" style="font-size: 11px">
            {{ auth.isAdmin ? "工作区管理员" : "普通用户" }}
          </div>
        </div>
        <button class="btn icon ghost" title="退出登录" @click="signOut">
          <Icon name="arrow" :size="14" style="transform: rotate(180deg)" />
        </button>
      </div>
      <div v-if="buildTime" class="build-tag">构建 {{ buildTime }}</div>
    </aside>

    <div class="main">
      <header class="topbar">
        <button class="mobile-menu" aria-label="菜单" @click="mobileOpen = !mobileOpen">
          <Icon name="menu" :size="18" />
        </button>
        <div class="conn" :class="{ off: !online }">
          <span class="dot" :class="{ off: !online }"></span>
          {{ online ? `${chatModel || "PyKnora"} · 已连通` : "服务未连接" }}
        </div>
        <div style="position: relative">
          <button class="avatar" style="width: 32px; height: 32px" @click="userMenu = !userMenu">
            {{ (auth.displayName || "U").slice(0, 1).toUpperCase() }}
          </button>
          <div
            v-if="userMenu"
            class="card"
            style="position: absolute; right: 0; top: 40px; padding: 8px; z-index: 30; min-width: 150px"
          >
            <button class="btn ghost sm" style="width: 100%; justify-content: flex-start" @click="go('profile')">
              个人中心
            </button>
            <button class="btn ghost sm" style="width: 100%; justify-content: flex-start" @click="signOut">
              退出登录
            </button>
          </div>
        </div>
      </header>

      <main class="content">
        <router-view />
      </main>
    </div>
  </div>
</template>
