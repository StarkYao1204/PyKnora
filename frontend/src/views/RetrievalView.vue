<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import Icon from "../components/Icon.vue";
import Modal from "../components/Modal.vue";
import { api } from "../api";
import { auth } from "../stores/auth";
import { toast } from "../stores/toast";

const kbs = ref<any[]>([]);
const selectedKbId = ref("");
const settings = reactive({ top_k: 10, min_score: 0, rrf_min_score: 0 });
const generations = ref<any[]>([]);
const embeddingConfigs = ref<any[]>([]);
const buildOpen = ref(false);
const buildForm = reactive({ configId: "", chunk_size: 800, chunk_overlap: 80, preprocessing: "v1" });
const report = ref<any>(null);
const rollbackOpen = ref(false);
const rollbackReason = ref("");
const rollbackTarget = ref("");
const busy = ref("");
const migration = ref<any>(null);
const migrationForm = reactive({ toConfigId: "" });
let migrationTimer: number | undefined;

const activeEmbedding = computed(() =>
  embeddingConfigs.value.find((item: any) => item.status === "ACTIVE"),
);

onMounted(async () => {
  await loadKbs();
  await Promise.all([loadSettings(), loadEmbeddingConfigs()]);
});

onBeforeUnmount(() => stopMigrationPolling());

async function loadKbs() {
  try {
    kbs.value = await api.kbs(auth.workspaceId);
    if (!selectedKbId.value && kbs.value.length) selectedKbId.value = kbs.value[0].kb_id;
    if (selectedKbId.value) await loadGenerations();
  } catch (err: any) {
    toast.err(err?.message || "加载知识库失败");
  }
}

async function selectKb(id: string) {
  selectedKbId.value = id;
  migration.value = null;
  stopMigrationPolling();
  await loadGenerations();
}

async function loadSettings() {
  try {
    Object.assign(settings, await api.retrievalSettings(auth.workspaceId));
  } catch (err: any) {
    toast.err(err?.message || "加载检索设置失败");
  }
}

async function saveSettings() {
  busy.value = "settings";
  try {
    Object.assign(
      settings,
      await api.saveRetrievalSettings(auth.workspaceId, {
        top_k: Number(settings.top_k),
        min_score: Number(settings.min_score),
        rrf_min_score: Number(settings.rrf_min_score),
      }),
    );
    toast.ok("检索参数已保存");
  } catch (err: any) {
    toast.err(err?.message || "保存失败");
  } finally {
    busy.value = "";
  }
}

async function loadGenerations() {
  if (!selectedKbId.value) return;
  try {
    generations.value = await api.generations(auth.workspaceId, selectedKbId.value);
  } catch (err: any) {
    toast.err(err?.message || "加载索引代次失败");
  }
}

async function loadEmbeddingConfigs() {
  try {
    const page = await api.modelConfigs(auth.workspaceId, "EMBEDDING");
    embeddingConfigs.value = page?.items || [];
  } catch {
    embeddingConfigs.value = [];
  }
}

async function initG1() {
  if (!selectedKbId.value) return;
  busy.value = "g1";
  try {
    await api.initG1(auth.workspaceId, selectedKbId.value);
    toast.ok("默认代次 G1 已就绪");
    await loadGenerations();
  } catch (err: any) {
    toast.err(err?.message || "初始化失败");
  } finally {
    busy.value = "";
  }
}

function openBuild() {
  buildForm.configId = activeEmbedding.value?.model_config_id || "";
  buildForm.chunk_size = 800;
  buildForm.chunk_overlap = 80;
  buildForm.preprocessing = "v1";
  buildOpen.value = true;
}

async function sha256(text: string) {
  const bytes = new TextEncoder().encode(text);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function buildGeneration() {
  if (!buildForm.configId) {
    toast.info("请选择目标 Embedding 配置");
    return;
  }
  busy.value = "build";
  try {
    const raw = `build:${selectedKbId.value}:${buildForm.configId}:${buildForm.chunk_size}:${buildForm.chunk_overlap}:${buildForm.preprocessing}:v1`;
    const fingerprint = {
      chunk_size: Number(buildForm.chunk_size),
      chunk_overlap: Number(buildForm.chunk_overlap),
      embedding_config_id: buildForm.configId,
      preprocessing_version: buildForm.preprocessing,
      fingerprint_sha256: await sha256(raw),
    };
    await api.buildGeneration(auth.workspaceId, selectedKbId.value, fingerprint);
    toast.ok("候选代次已创建（BUILDING）");
    buildOpen.value = false;
    await loadGenerations();
  } catch (err: any) {
    toast.err(err?.message || "构建失败");
  } finally {
    busy.value = "";
  }
}

async function validate(generation: any) {
  busy.value = generation.generation_id;
  try {
    report.value = await api.validateGeneration(auth.workspaceId, generation.generation_id);
    if (report.value.passed) toast.ok("校验通过，可激活");
    else toast.err("校验未通过，不能激活");
  } catch (err: any) {
    toast.err(err?.message || "校验失败");
  } finally {
    busy.value = "";
  }
}

async function activate(generation: any) {
  busy.value = generation.generation_id;
  try {
    await api.activateGeneration(auth.workspaceId, generation.generation_id);
    toast.ok("已激活；若配置不同，Embedding 配置已在同一事务切换");
    await loadGenerations();
    await loadEmbeddingConfigs();
  } catch (err: any) {
    toast.err(err?.message || "激活失败");
  } finally {
    busy.value = "";
  }
}

function openRollback(generation: any) {
  rollbackTarget.value = generation.generation_id;
  rollbackReason.value = "";
  rollbackOpen.value = true;
}

async function doRollback() {
  if (!rollbackReason.value.trim()) {
    toast.info("请填写回滚原因");
    return;
  }
  busy.value = rollbackTarget.value;
  try {
    await api.rollbackGeneration(auth.workspaceId, rollbackTarget.value, rollbackReason.value.trim());
    toast.ok("已回滚，配置随代次切回");
    rollbackOpen.value = false;
    await loadGenerations();
    await loadEmbeddingConfigs();
  } catch (err: any) {
    toast.err(err?.message || "回滚失败");
  } finally {
    busy.value = "";
  }
}

async function startMigration() {
  if (!migrationForm.toConfigId) {
    toast.info("请选择目标 Embedding 配置");
    return;
  }
  busy.value = "migration";
  try {
    migration.value = await api.startMigration(auth.workspaceId, selectedKbId.value, migrationForm.toConfigId);
    toast.ok("迁移已发起，G1 继续在线服务");
    pollMigration(migration.value.plan_id);
  } catch (err: any) {
    toast.err(err?.message || "发起迁移失败");
  } finally {
    busy.value = "";
  }
}

function pollMigration(planId: string) {
  stopMigrationPolling();
  const tick = async () => {
    try {
      migration.value = await api.migration(auth.workspaceId, planId);
      if (migration.value.status === "RUNNING") {
        migrationTimer = window.setTimeout(tick, 1500);
      }
    } catch {
      stopMigrationPolling();
    }
  };
  tick();
}

function stopMigrationPolling() {
  if (migrationTimer) {
    window.clearTimeout(migrationTimer);
    migrationTimer = undefined;
  }
}

function statusClass(status: string) {
  return status === "ACTIVE" || status === "READY" ? "ok" : status === "BUILDING" || status === "RUNNING" ? "warn" : status === "FAILED" ? "danger" : "muted";
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h2 class="page-title">检索与索引</h2>
        <p class="page-sub">调整检索参数；维护索引代次；换 Embedding 配置时按「规划 → 重建 → 校验 → 激活」执行。</p>
      </div>
      <select v-model="selectedKbId" class="select" style="width: 220px" @change="selectKb(selectedKbId)">
        <option v-for="kb in kbs" :key="kb.kb_id" :value="kb.kb_id">{{ kb.name }}</option>
      </select>
    </div>

    <div class="split">
      <section class="card panel">
        <div class="panel-title">检索参数（当前工作区）</div>
        <div class="grid" style="grid-template-columns: repeat(3, 1fr)">
          <div class="field">
            <label>Top K</label>
            <input v-model.number="settings.top_k" class="input" type="number" min="1" max="50" />
          </div>
          <div class="field">
            <label>精排阈值 min_score</label>
            <input v-model.number="settings.min_score" class="input" type="number" min="0" max="1" step="0.05" />
          </div>
          <div class="field">
            <label>RRF 阈值</label>
            <input v-model.number="settings.rrf_min_score" class="input" type="number" min="0" max="1" step="0.01" />
          </div>
        </div>
        <button class="btn primary sm" :disabled="busy === 'settings'" @click="saveSettings">保存参数</button>
        <p class="hint" style="margin-top: 10px">
          RRF 阈值仅在精排不可用 / 降级时生效；0 表示不过滤。
        </p>
      </section>

      <section class="card panel">
        <div class="panel-title">
          <span>索引代次</span>
          <div class="row">
            <button class="btn sm ghost" @click="loadGenerations"><Icon name="refresh" :size="13" /> 刷新</button>
            <button class="btn sm soft" :disabled="busy === 'g1'" @click="initG1">初始化 G1</button>
            <button class="btn sm primary" @click="openBuild">构建候选</button>
          </div>
        </div>
        <div v-if="!generations.length" class="empty">该库还没有索引代次（首次上传会自动建 G1）</div>
        <div v-for="generation in generations" :key="generation.generation_id" class="list-item">
          <div class="list-main">
            <div>
              <div class="list-title mono">{{ generation.generation_id.slice(0, 18) }}…</div>
              <span class="badge" :class="statusClass(generation.status)">{{ generation.status }}</span>
            </div>
            <div class="actions">
              <button
                v-if="generation.status === 'BUILDING'"
                class="btn sm ghost"
                :disabled="busy === generation.generation_id"
                @click="validate(generation)"
              >
                校验
              </button>
              <button
                v-if="generation.status === 'BUILDING'"
                class="btn sm soft"
                :disabled="busy === generation.generation_id"
                @click="activate(generation)"
              >
                激活
              </button>
              <button
                v-if="generation.status === 'RETIRED'"
                class="btn sm ghost"
                @click="openRollback(generation)"
              >
                回滚到此
              </button>
            </div>
          </div>
        </div>
        <div v-if="report" class="list-item" style="margin-top: 10px">
          <div class="list-title">最近一次校验</div>
          <div class="row" style="margin-top: 6px">
            <span class="badge" :class="report.count_ok ? 'ok' : 'danger'">数量</span>
            <span class="badge" :class="report.isolation_ok ? 'ok' : 'danger'">隔离</span>
            <span class="badge" :class="report.reference_integrity_ok ? 'ok' : 'danger'">引用完整</span>
            <span class="badge" :class="report.sample_search_ok ? 'ok' : 'danger'">样本检索</span>
            <span class="badge" :class="report.passed ? 'ok' : 'danger'">{{ report.passed ? "通过" : "未通过" }}</span>
          </div>
        </div>
      </section>
    </div>

    <section class="card panel" style="margin-top: 16px">
      <div class="panel-title">换 Embedding 配置（索引迁移）</div>
      <div class="row" style="margin-bottom: 12px">
        <select v-model="migrationForm.toConfigId" class="select" style="width: 320px">
          <option value="">选择目标 Embedding 配置</option>
          <option v-for="config in embeddingConfigs" :key="config.model_config_id" :value="config.model_config_id">
            v{{ config.config_version }} · {{ config.model_name }}（{{ config.status }}）
          </option>
        </select>
        <button class="btn primary sm" :disabled="busy === 'migration' || !selectedKbId" @click="startMigration">
          发起迁移
        </button>
        <span class="hint">同一目标再次发起即补跑；迁移期间新上传文档会由补跑补齐。</span>
      </div>
      <div v-if="migration" class="list-item">
        <div class="list-main">
          <div>
            <div class="list-title">
              计划 {{ migration.plan_id.slice(0, 12) }}…
              <span class="badge" :class="statusClass(migration.status)">{{ migration.status }}</span>
            </div>
            <div class="list-sub">
              进度 {{ migration.processed_documents }} / {{ migration.total_documents }} 文档 · 任务
              <span class="mono">{{ migration.job_id?.slice(0, 8) }}…</span>
              · 目标代次 <span class="mono">{{ migration.to_generation_id?.slice(0, 8) }}…</span>
            </div>
            <div v-if="migration.error_reason" class="badge danger" style="margin-top: 6px">
              {{ migration.error_reason }}
            </div>
          </div>
          <div class="actions">
            <button class="btn sm ghost" :disabled="migration.status === 'RUNNING'" @click="pollMigration(migration.plan_id)">
              刷新进度
            </button>
            <button
              v-if="migration.status !== 'RUNNING'"
              class="btn sm soft"
              @click="migrationForm.toConfigId = migration.to_config_id; startMigration()"
            >
              补跑
            </button>
          </div>
        </div>
        <div class="job-track" style="margin-top: 10px">
          <i
            :style="{
              width:
                migration.total_documents > 0
                  ? Math.round((migration.processed_documents / migration.total_documents) * 100) + '%'
                  : '12%',
              animation: migration.status === 'RUNNING' ? undefined : 'none',
              transform: 'none',
            }"
          ></i>
        </div>
      </div>
    </section>

    <Modal v-model="buildOpen" title="构建候选索引代次（G2）">
      <div class="field">
        <label>目标 Embedding 配置</label>
        <select v-model="buildForm.configId" class="select">
          <option value="">选择配置</option>
          <option v-for="config in embeddingConfigs" :key="config.model_config_id" :value="config.model_config_id">
            v{{ config.config_version }} · {{ config.model_name }}（{{ config.status }}）
          </option>
        </select>
      </div>
      <div class="grid" style="grid-template-columns: repeat(3, 1fr)">
        <div class="field">
          <label>切片大小</label>
          <input v-model.number="buildForm.chunk_size" class="input" type="number" />
        </div>
        <div class="field">
          <label>重叠</label>
          <input v-model.number="buildForm.chunk_overlap" class="input" type="number" />
        </div>
        <div class="field">
          <label>预处理版本</label>
          <input v-model="buildForm.preprocessing" class="input" />
        </div>
      </div>
      <p class="hint">构建只创建候选代次；批量重建请用下方「换 Embedding 配置」迁移。</p>
      <template #footer>
        <button class="btn ghost" @click="buildOpen = false">取消</button>
        <button class="btn primary" :disabled="busy === 'build'" @click="buildGeneration">创建候选</button>
      </template>
    </Modal>

    <Modal v-model="rollbackOpen" title="回滚到该代次">
      <div class="field">
        <label>回滚原因（必填）</label>
        <textarea v-model="rollbackReason" class="textarea" maxlength="500"></textarea>
      </div>
      <template #footer>
        <button class="btn ghost" @click="rollbackOpen = false">取消</button>
        <button class="btn danger" @click="doRollback">确认回滚</button>
      </template>
    </Modal>
  </div>
</template>
