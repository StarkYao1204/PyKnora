<script setup lang="ts">
import { computed, onMounted, reactive, ref } from "vue";
import Icon from "../components/Icon.vue";
import Modal from "../components/Modal.vue";
import { api } from "../api";
import { auth } from "../stores/auth";
import { toast } from "../stores/toast";

const tab = ref<"members" | "pending">("pending");
const members = ref<any[]>([]);
const pending = ref<any[]>([]);
const loading = ref(false);
const createOpen = ref(false);
const resetOpen = ref(false);
const resetTarget = ref<any>(null);
const resetPassword = ref("");

const createForm = reactive({
  username: "",
  password: "",
  display_name: "",
  role: "USER",
});

const activeCount = computed(() => members.value.filter((m) => m.enabled).length);

onMounted(loadAll);

async function loadAll() {
  loading.value = true;
  try {
    const [page, registrations] = await Promise.all([
      api.members(auth.workspaceId),
      api.registrations(auth.workspaceId),
    ]);
    members.value = page?.items || [];
    pending.value = registrations || [];
  } catch (err: any) {
    toast.err(err?.message || "加载成员失败");
  } finally {
    loading.value = false;
  }
}

function openCreate() {
  createForm.username = "";
  createForm.password = "";
  createForm.display_name = "";
  createForm.role = "USER";
  createOpen.value = true;
}

async function createUser() {
  if (!createForm.username.trim() || !createForm.password) {
    toast.info("请填写用户名与口令");
    return;
  }
  try {
    await api.createUser(auth.workspaceId, {
      username: createForm.username.trim(),
      password: createForm.password,
      display_name: createForm.display_name.trim() || undefined,
      role: createForm.role,
    });
    toast.ok("账号已创建，可直接登录");
    createOpen.value = false;
    await loadAll();
  } catch (err: any) {
    toast.err(err?.message || "创建失败");
  }
}

async function approve(item: any) {
  try {
    await api.approveRegistration(auth.workspaceId, item.user_id);
    toast.ok(`已通过 ${item.username}`);
    await loadAll();
  } catch (err: any) {
    toast.err(err?.message || "审核失败");
  }
}

async function reject(item: any) {
  const reason = window.prompt(`拒绝 ${item.username} 的原因：`, "资料不完整");
  if (!reason?.trim()) return;
  try {
    await api.rejectRegistration(auth.workspaceId, item.user_id, reason.trim());
    toast.ok("已拒绝");
    await loadAll();
  } catch (err: any) {
    toast.err(err?.message || "操作失败");
  }
}

async function toggleAccess(member: any) {
  try {
    await api.setMemberAccess(auth.workspaceId, member.user.user_id, !member.enabled);
    toast.ok(member.enabled ? "已停用" : "已启用");
    await loadAll();
  } catch (err: any) {
    toast.err(err?.message || "操作失败");
  }
}

async function changeRole(member: any, role: string) {
  try {
    await api.patchMember(auth.workspaceId, member.user.user_id, role);
    toast.ok("角色已更新");
    await loadAll();
  } catch (err: any) {
    toast.err(err?.message || "操作失败");
  }
}

function openReset(member: any) {
  resetTarget.value = member;
  resetPassword.value = "";
  resetOpen.value = true;
}

async function doReset() {
  if (!resetTarget.value || !resetPassword.value) {
    toast.info("请填写新口令");
    return;
  }
  try {
    await api.resetMemberPassword(auth.workspaceId, resetTarget.value.user.user_id, resetPassword.value);
    toast.ok("口令已重置");
    resetOpen.value = false;
  } catch (err: any) {
    toast.err(err?.message || "重置失败");
  }
}

async function removeMember(member: any) {
  if (!window.confirm(`移除成员 ${member.user.username}？移除后立即失去访问权限。`)) return;
  try {
    await api.removeMember(auth.workspaceId, member.user.user_id);
    toast.ok("已移除");
    await loadAll();
  } catch (err: any) {
    toast.err(err?.message || "移除失败");
  }
}

function formatTime(value: string) {
  return value ? new Date(value).toLocaleString() : "-";
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h2 class="page-title">成员与审核</h2>
        <p class="page-sub">自助注册需要审核；管理员可直接建号、停用、重置口令。一个账号只属一个工作区。</p>
      </div>
      <button class="btn primary" @click="openCreate"><Icon name="plus" :size="14" /> 新建用户</button>
    </div>

    <div class="stat-row">
      <div class="stat"><b>{{ members.length }}</b><span>工作区成员</span></div>
      <div class="stat"><b>{{ activeCount }}</b><span>启用中</span></div>
      <div class="stat"><b>{{ pending.length }}</b><span>待审核</span></div>
    </div>

    <div class="toolbar">
      <button class="chip" :class="{ on: tab === 'pending' }" @click="tab = 'pending'">
        待审核 {{ pending.length ? `(${pending.length})` : "" }}
      </button>
      <button class="chip" :class="{ on: tab === 'members' }" @click="tab = 'members'">成员</button>
      <button class="btn sm ghost" @click="loadAll"><Icon name="refresh" :size="13" /> 刷新</button>
    </div>

    <section v-if="tab === 'pending'" class="card panel">
      <div v-if="loading" class="empty"><span class="spin"></span></div>
      <div v-else-if="!pending.length" class="empty">没有待审核的注册</div>
      <div v-for="item in pending" :key="item.user_id" class="list-item">
        <div class="list-main">
          <div>
            <div class="list-title">{{ item.display_name || item.username }}</div>
            <div class="list-sub">
              {{ item.username }} · 注册于 {{ formatTime(item.created_at) }}
            </div>
          </div>
          <div class="actions">
            <button class="btn sm soft" @click="approve(item)"><Icon name="check" :size="13" /> 通过</button>
            <button class="btn sm danger" @click="reject(item)">拒绝</button>
          </div>
        </div>
      </div>
    </section>

    <section v-else class="card panel">
      <div v-if="loading" class="empty"><span class="spin"></span></div>
      <div v-else class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th>成员</th>
              <th>角色</th>
              <th>状态</th>
              <th>加入时间</th>
              <th style="text-align: right">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="member in members" :key="member.user.user_id">
              <td>
                <div style="font-weight: 600">{{ member.user.display_name || member.user.username }}</div>
                <div class="faint">{{ member.user.username }}</div>
              </td>
              <td>
                <select
                  class="select"
                  style="width: 150px; padding: 5px 8px"
                  :value="member.role"
                  @change="changeRole(member, ($event.target as HTMLSelectElement).value)"
                >
                  <option value="USER">普通用户</option>
                  <option value="WORKSPACE_ADMIN">管理员</option>
                </select>
              </td>
              <td>
                <span class="badge" :class="member.enabled ? 'ok' : 'danger'">
                  {{ member.enabled ? "启用" : "停用" }}
                </span>
              </td>
              <td class="muted">{{ formatTime(member.created_at) }}</td>
              <td>
                <div class="actions" style="justify-content: flex-end">
                  <button class="btn sm ghost" @click="openReset(member)">重置口令</button>
                  <button class="btn sm ghost" @click="toggleAccess(member)">
                    {{ member.enabled ? "停用" : "启用" }}
                  </button>
                  <button class="btn sm danger" @click="removeMember(member)">移除</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>

    <Modal v-model="createOpen" title="新建工作区用户">
      <div class="field">
        <label>用户名</label>
        <input v-model="createForm.username" class="input" />
      </div>
      <div class="field">
        <label>口令（15–64 位）</label>
        <input v-model="createForm.password" class="input" type="password" />
      </div>
      <div class="field">
        <label>显示名（可选）</label>
        <input v-model="createForm.display_name" class="input" />
      </div>
      <div class="field">
        <label>角色</label>
        <select v-model="createForm.role" class="select">
          <option value="USER">普通用户</option>
          <option value="WORKSPACE_ADMIN">管理员</option>
        </select>
      </div>
      <template #footer>
        <button class="btn ghost" @click="createOpen = false">取消</button>
        <button class="btn primary" @click="createUser">创建</button>
      </template>
    </Modal>

    <Modal v-model="resetOpen" :title="`重置口令 · ${resetTarget?.user?.username || ''}`">
      <div class="field">
        <label>新口令（15–64 位）</label>
        <input v-model="resetPassword" class="input" type="password" />
      </div>
      <template #footer>
        <button class="btn ghost" @click="resetOpen = false">取消</button>
        <button class="btn primary" @click="doReset">确认重置</button>
      </template>
    </Modal>
  </div>
</template>
