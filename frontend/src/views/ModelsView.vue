<script setup lang="ts">
import { onMounted, reactive, ref, watch } from "vue";
import Icon from "../components/Icon.vue";
import Modal from "../components/Modal.vue";
import { api } from "../api";
import { auth } from "../stores/auth";
import { toast } from "../stores/toast";

const types = [
  { value: "CHAT", label: "Chat 问答", hint: "生成回答，支持流式" },
  { value: "EMBEDDING", label: "Embedding 向量", hint: "入库向量化与检索" },
  { value: "RERANK", label: "Rerank 精排", hint: "可选，缺失时走纯 RRF" },
  { value: "VISION", label: "Vision 多模态", hint: "扫描件 OCR 后的最后一档" },
];
const activeType = ref("CHAT");
const configs = ref<any[]>([]);
const slots = ref<any>({ items: [] });
const effective = ref<any>({ items: [] });
const kbs = ref<any[]>([]);
const embeddingKbId = ref("");
const rebuildPlan = ref<any>(null);
const loading = ref(false);
const createOpen = ref(false);
const busyId = ref("");

const form = reactive({
  provider: "openai_compatible",
  endpoint: "",
  model_name: "",
  api_key: "",
  timeout_ms: 60000,
});

onMounted(async () => {
  await loadAll();
});

watch(activeType, loadConfigs);

async function loadAll() {
  await Promise.all([loadConfigs(), loadSlots(), loadEffective(), loadKbs()]);
}

async function loadEffective() {
  try {
    effective.value = await api.effectiveModels(auth.workspaceId);
  } catch {
    effective.value = { items: [] };
  }
}

async function loadKbs() {
  try {
    kbs.value = await api.kbs(auth.workspaceId);
    if (!embeddingKbId.value && kbs.value.length) embeddingKbId.value = kbs.value[0].kb_id;
  } catch {
    kbs.value = [];
  }
}

function effectiveSlot(type: string) {
  return (effective.value.items || []).find((item: any) => item.model_type === type);
}

function sourceLabel(source?: string) {
  if (source === "ENV") return "服务器环境变量";
  if (source === "DB") return "管理员手动配置";
  return "未配置";
}

function consistencyClass(value?: string) {
  if (value === "MATCH") return "ok";
  if (value === "MISMATCH") return "danger";
  return "muted";
}

async function loadSlots() {
  try {
    slots.value = await api.modelSlots(auth.workspaceId);
  } catch {
    /* ignore */
  }
}

async function loadConfigs() {
  loading.value = true;
  try {
    const page = await api.modelConfigs(auth.workspaceId, activeType.value);
    configs.value = page?.items || [];
  } catch (err: any) {
    toast.err(err?.message || "加载模型配置失败");
  } finally {
    loading.value = false;
  }
}

function activeSlot(type: string) {
  return (slots.value.items || []).find((item: any) => item.model_type === type);
}

function openCreate() {
  form.provider = "openai_compatible";
  form.endpoint = "";
  form.model_name = "";
  form.api_key = "";
  form.timeout_ms = 60000;
  createOpen.value = true;
}

async function createConfig() {
  if (!form.model_name.trim()) {
    toast.info("请填写模型名");
    return;
  }
  try {
    await api.createModelConfig(auth.workspaceId, activeType.value, {
      provider: form.provider.trim(),
      endpoint: form.endpoint.trim(),
      model_name: form.model_name.trim(),
      api_key: form.api_key || "env-placeholder",
      timeout_ms: Number(form.timeout_ms) || 60000,
    });
    toast.ok("配置已创建（草稿），请先探测再启用");
    createOpen.value = false;
    await loadConfigs();
  } catch (err: any) {
    toast.err(err?.message || "创建失败");
  }
}

async function probe(config: any) {
  busyId.value = config.model_config_id;
  try {
    const result = await api.probeModel(auth.workspaceId, activeType.value, config.model_config_id);
    if (result?.ok) toast.ok(`探测通过（${result.latency_ms} ms）`);
    else toast.err(`探测失败：${result?.failure?.message || "未知原因"}`);
    await loadConfigs();
  } catch (err: any) {
    toast.err(err?.message || "探测失败");
  } finally {
    busyId.value = "";
  }
}

async function activate(config: any) {
  busyId.value = config.model_config_id;
  try {
    if (activeType.value === "EMBEDDING") {
      // Embedding 不允许直接激活：走「重建并切换」，完成后新配置才生效。
      if (!embeddingKbId.value) {
        toast.info("请先选择要重建的知识库");
        return;
      }
      const plan = await api.switchEmbedding(
        auth.workspaceId,
        config.model_config_id,
        embeddingKbId.value,
      );
      rebuildPlan.value = plan;
      toast.ok("已发起重建；完成后自动切换 Embedding 配置");
    } else {
      await api.activateModel(auth.workspaceId, activeType.value, config.model_config_id);
      toast.ok("已启用该配置");
    }
    await loadAll();
  } catch (err: any) {
    toast.err(
      err?.code === "MODEL_MIGRATION_REQUIRED"
        ? "已有索引使用旧配置：请使用「重建并切换」"
        : err?.message || "启用失败",
    );
  } finally {
    busyId.value = "";
  }
}

async function switchChat(config: any) {
  busyId.value = config.model_config_id;
  try {
    await api.switchChat(auth.workspaceId, config.model_config_id);
    toast.ok("工作区 Chat 模型已切换");
    await loadAll();
  } catch (err: any) {
    toast.err(err?.message || "切换失败");
  } finally {
    busyId.value = "";
  }
}

async function remove(config: any) {
  if (!window.confirm(`删除配置 v${config.config_version}（${config.model_name}）？`)) return;
  try {
    await api.deleteModelConfig(auth.workspaceId, activeType.value, config.model_config_id);
    toast.ok("已删除");
    await loadConfigs();
  } catch (err: any) {
    toast.err(err?.message || "删除失败");
  }
}

function statusClass(status: string) {
  return status === "ACTIVE" ? "ok" : status === "DRAFT" ? "warn" : "muted";
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h2 class="page-title">模型配置</h2>
        <p class="page-sub">按用途分别配置；同一用途仅一个生效配置。OCR 使用本地 RapidOCR，无需在此配置。</p>
      </div>
      <button class="btn primary" @click="openCreate"><Icon name="plus" :size="14" /> 新建配置</button>
    </div>

    <div class="stat-row">
      <div v-for="type in types" :key="type.value" class="stat">
        <div class="row" style="justify-content: space-between">
          <span style="font-size: 12px; font-weight: 600">{{ type.label }}</span>
          <span class="badge" :class="activeSlot(type.value) ? 'ok' : 'muted'">
            {{ activeSlot(type.value) ? "已生效" : "未配置" }}
          </span>
        </div>
        <div class="faint" style="font-size: 11px; margin-top: 6px">
          {{ activeSlot(type.value)?.model_name || type.hint }}
        </div>
      </div>
    </div>

    <section class="card panel" style="margin-bottom: 16px">
      <div class="panel-title">
        <span>当前生效配置（实际使用）</span>
        <button class="btn sm ghost" @click="loadEffective"><Icon name="refresh" :size="13" /> 刷新</button>
      </div>
      <div class="grid" style="grid-template-columns: repeat(2, 1fr)">
        <div v-for="item in effective.items" :key="item.model_type" class="list-item">
          <div class="list-main">
            <div>
              <div class="list-title">
                {{ item.model_type }}
                <span class="badge" :class="item.ready ? 'ok' : 'danger'">
                  {{ item.ready ? "可用" : "未配置" }}
                </span>
                <span v-if="item.source" class="badge info">{{ sourceLabel(item.source) }}</span>
              </div>
              <div class="list-sub">
                {{ item.provider || "-" }} · {{ item.model_name || "-" }} · {{ item.endpoint || "-" }}
              </div>
              <div class="list-sub">
                版本 {{ item.config_version ?? "-" }} · 探测
                <span v-if="item.probe?.ok" style="color: var(--success)">通过</span>
                <span v-else-if="item.probe" style="color: var(--danger)">失败</span>
                <span v-else class="faint">未探测</span>
              </div>
              <div v-if="item.model_type === 'EMBEDDING'" class="list-sub">
                索引一致性：
                <span class="badge" :class="consistencyClass(item.index_consistency)">
                  {{ item.index_consistency || "UNKNOWN" }}
                </span>
                <span v-if="item.index_consistency === 'MISMATCH'" style="color: var(--danger)">
                  · 当前检索使用的 Embedding 与索引不一致，请重建
                </span>
              </div>
            </div>
          </div>
        </div>
      </div>
      <div v-if="activeType === 'EMBEDDING'" class="row" style="margin-top: 10px">
        <span class="hint">切换 Embedding 配置需选择要重建的知识库：</span>
        <select v-model="embeddingKbId" class="select" style="width: 240px">
          <option v-for="kb in kbs" :key="kb.kb_id" :value="kb.kb_id">{{ kb.name }}</option>
        </select>
      </div>
      <div v-if="rebuildPlan" class="list-item" style="margin-top: 10px">
        <div class="list-title">
          重建计划 {{ rebuildPlan.plan_id?.slice(0, 12) }}…
          <span class="badge" :class="rebuildPlan.status === 'READY' ? 'ok' : rebuildPlan.status === 'FAILED' ? 'danger' : 'warn'">
            {{ rebuildPlan.status }}
          </span>
        </div>
        <div v-if="rebuildPlan.error_reason" class="badge danger">{{ rebuildPlan.error_reason }}</div>
      </div>
    </section>

    <div class="toolbar">
      <button
        v-for="type in types"
        :key="type.value"
        class="chip"
        :class="{ on: activeType === type.value }"
        @click="activeType = type.value"
      >
        {{ type.label }}
      </button>
      <button class="btn sm ghost" @click="loadAll"><Icon name="refresh" :size="13" /> 刷新</button>
    </div>

    <section class="card panel">
      <div class="panel-title">
        <span>{{ activeType }} 配置版本</span>
        <span class="hint">{{ types.find((t) => t.value === activeType)?.hint }}</span>
      </div>
      <div v-if="loading" class="empty"><span class="spin"></span></div>
      <div v-else-if="!configs.length" class="empty">该用途还没有配置</div>
      <div v-for="config in configs" :key="config.model_config_id" class="list-item">
        <div class="list-main">
          <div>
            <div class="list-title">
              v{{ config.config_version }} · {{ config.model_name }}
              <span class="badge" :class="statusClass(config.status)">{{ config.status }}</span>
            </div>
            <div class="list-sub">
              {{ config.provider }} · {{ config.endpoint || "env" }} · 超时 {{ config.timeout_ms }} ms
            </div>
            <div class="list-sub">
              探测：
              <span v-if="config.last_probe?.ok" style="color: var(--success)">通过（{{ config.last_probe.latency_ms }} ms）</span>
              <span v-else-if="config.last_probe" style="color: var(--danger)">失败</span>
              <span v-else class="faint">未探测</span>
              <span v-if="config.last_probe?.embedding_dimension"> · 维度 {{ config.last_probe.embedding_dimension }}</span>
            </div>
          </div>
          <div class="actions">
            <button class="btn sm ghost" :disabled="busyId === config.model_config_id" @click="probe(config)">
              探测
            </button>
            <button
              v-if="config.status !== 'ACTIVE'"
              class="btn sm soft"
              :disabled="busyId === config.model_config_id"
              @click="activate(config)"
            >
              {{ activeType === "EMBEDDING" ? "重建并切换" : "启用" }}
            </button>
            <button
              v-if="activeType === 'CHAT' && config.status !== 'ACTIVE'"
              class="btn sm soft"
              :disabled="busyId === config.model_config_id"
              @click="switchChat(config)"
            >
              切换为工作区模型
            </button>
            <button v-if="config.status !== 'ACTIVE'" class="btn sm danger" @click="remove(config)">删除</button>
          </div>
        </div>
      </div>
    </section>

    <Modal v-model="createOpen" :title="`新建 ${activeType} 配置`">
      <div class="field">
        <label>服务商</label>
        <input v-model="form.provider" class="input" placeholder="openai_compatible / mock / deepseek" />
      </div>
      <div class="field">
        <label>服务地址</label>
        <input v-model="form.endpoint" class="input" placeholder="https://…/v1 或 mock://chat" />
      </div>
      <div class="field">
        <label>模型名</label>
        <input v-model="form.model_name" class="input" placeholder="例如 qwen-plus / text-embedding-v4" />
      </div>
      <div class="field">
        <label>API Key</label>
        <input v-model="form.api_key" class="input" type="password" placeholder="留空则使用 env-placeholder" />
      </div>
      <div class="field">
        <label>超时（毫秒）</label>
        <input v-model.number="form.timeout_ms" class="input" type="number" min="1000" />
      </div>
      <p class="hint">创建后为草稿；请先「探测」成功，再「启用」。</p>
      <template #footer>
        <button class="btn ghost" @click="createOpen = false">取消</button>
        <button class="btn primary" @click="createConfig">创建</button>
      </template>
    </Modal>
  </div>
</template>
