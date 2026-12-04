<script setup lang="ts">
import { onMounted, ref } from "vue";
import Icon from "../components/Icon.vue";
import { api } from "../api";
import { auth } from "../stores/auth";
import { toast } from "../stores/toast";

const events = ref<any[]>([]);
const cursor = ref<string | null>(null);
const loading = ref(false);
const action = ref("");
const runId = ref("");
const fromAt = ref("");
const toAt = ref("");
const runInfo = ref<any>(null);

onMounted(() => load(true));

async function load(reset = false) {
  loading.value = true;
  if (reset) {
    events.value = [];
    cursor.value = null;
  }
  try {
    const page = await api.auditEvents(auth.workspaceId, {
      action: action.value.trim() || undefined,
      run_id: runId.value.trim() || undefined,
      from_at: fromAt.value ? new Date(fromAt.value).toISOString() : undefined,
      to_at: toAt.value ? new Date(toAt.value).toISOString() : undefined,
      limit: "20",
      cursor: cursor.value || undefined,
    });
    events.value = [...events.value, ...(page.items || [])];
    cursor.value = page.next_cursor || null;
  } catch (err: any) {
    toast.err(err?.message || "加载审计事件失败");
  } finally {
    loading.value = false;
  }
}

async function lookupRun() {
  if (!runId.value.trim()) return;
  try {
    runInfo.value = await api.run(auth.workspaceId, runId.value.trim());
  } catch (err: any) {
    runInfo.value = null;
    toast.err(err?.message || "运行记录不存在");
  }
}

function outcomeClass(outcome: string) {
  return outcome === "SUCCESS" ? "ok" : outcome === "DENIED" ? "danger" : "warn";
}

function formatTime(value: string) {
  return value ? new Date(value).toLocaleString() : "-";
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h2 class="page-title">运行审计</h2>
        <p class="page-sub">登录成败、越权、建改删库、成员变更、模型配置、代次与迁移均可追溯。</p>
      </div>
    </div>

    <div class="toolbar">
      <input v-model="action" class="input" placeholder="动作，如 LOGIN_SUCCEEDED" />
      <input v-model="runId" class="input" placeholder="run_id（可选）" />
      <input v-model="fromAt" class="input" type="datetime-local" title="起始时间" />
      <input v-model="toAt" class="input" type="datetime-local" title="结束时间" />
      <button class="btn primary sm" @click="load(true)"><Icon name="search" :size="13" /> 查询</button>
      <button class="btn ghost sm" @click="lookupRun">查运行</button>
    </div>

    <div v-if="runInfo" class="card panel" style="margin-bottom: 16px">
      <div class="panel-title">运行记录</div>
      <div class="row">
        <span class="badge" :class="runInfo.status === 'COMPLETED' ? 'ok' : runInfo.status === 'FAILED' ? 'danger' : 'warn'">
          {{ runInfo.status }}
        </span>
        <span class="mono">{{ runInfo.run_id }}</span>
        <span class="muted">{{ runInfo.kind }}</span>
        <span class="muted">{{ formatTime(runInfo.started_at) }} → {{ formatTime(runInfo.finished_at) }}</span>
      </div>
      <div v-if="runInfo.failure" class="badge danger" style="margin-top: 8px">
        {{ runInfo.failure.code }}：{{ runInfo.failure.message }}
      </div>
    </div>

    <section class="card panel">
      <div v-if="!events.length && !loading" class="empty">暂无审计事件</div>
      <div v-else class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th>时间</th>
              <th>动作</th>
              <th>结果</th>
              <th>对象</th>
              <th>操作者</th>
              <th>原因</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="event in events" :key="event.audit_id">
              <td class="muted">{{ formatTime(event.created_at) }}</td>
              <td style="font-weight: 600">{{ event.action }}</td>
              <td><span class="badge" :class="outcomeClass(event.outcome)">{{ event.outcome }}</span></td>
              <td>
                <div>{{ event.target_type }}</div>
                <div class="faint mono">{{ (event.target_id || "").slice(0, 8) }}</div>
              </td>
              <td class="faint mono">{{ (event.actor_id || "").slice(0, 8) }}</td>
              <td class="muted">{{ event.reason_code || "-" }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="row" style="justify-content: center; margin-top: 14px">
        <button v-if="cursor" class="btn ghost sm" :disabled="loading" @click="load(false)">
          <span v-if="loading" class="spin"></span> 加载更多
        </button>
        <span v-else-if="events.length" class="hint">已加载全部</span>
      </div>
    </section>
  </div>
</template>
