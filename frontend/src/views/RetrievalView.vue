<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from "vue";
import Icon from "../components/Icon.vue";
import Modal from "../components/Modal.vue";
import { api } from "../api";
import { auth } from "../stores/auth";
import { toast } from "../stores/toast";

const kbs = ref<any[]>([]);
const selectedKbId = ref("");
const settings = reactive({
  query: {
    top_k: 10,
    candidate_pool: 30,
    rrf_k: 60,
    vector_weight: 1,
    keyword_weight: 1,
    min_score: 0,
    rrf_min_score: 0,
    rerank_enabled: true,
    rerank_top_n: 20,
    rerank_relative_floor: 0,
    default_mode: "hybrid",
    query_rewrite_enabled: false,
  },
  index: {
    chunk_size: 400,
    chunk_overlap: 0,
    max_chars: 800,
    preprocessing_version: "v1",
    embedding_config_id: null as string | null,
  },
  rebuild_required: false,
  updated_at: null as string | null,
});
const rebuild = ref<any>(null);
let rebuildTimer: number | undefined;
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

onBeforeUnmount(() => {
  stopMigrationPolling();
  if (rebuildTimer) window.clearTimeout(rebuildTimer);
});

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
    const value = await api.retrievalSettings(auth.workspaceId);
    settings.query = { ...settings.query, ...(value.query || {}) };
    settings.index = { ...settings.index, ...(value.index || {}) };
    settings.rebuild_required = !!value.rebuild_required;
    settings.updated_at = value.updated_at || null;
  } catch (err: any) {
    toast.err(err?.message || "加载检索设置失败");
  }
}

async function saveSettings() {
  busy.value = "settings";
  try {
    const value = await api.saveRetrievalSettings(auth.workspaceId, {
      query: { ...settings.query },
      index: { ...settings.index },
    });
    settings.query = { ...settings.query, ...(value.query || {}) };
    settings.index = { ...settings.index, ...(value.index || {}) };
    settings.rebuild_required = !!value.rebuild_required;
    settings.updated_at = value.updated_at || null;
    toast.ok(
      settings.rebuild_required
        ? "查询期参数已生效；索引期参数需要发起重建后才会生效"
        : "检索参数已保存，查询期参数立即生效",
    );
  } catch (err: any) {
    toast.err(err?.message || "保存失败");
  } finally {
    busy.value = "";
  }
}

async function startRebuild() {
  if (!selectedKbId.value) {
    toast.info("请选择要重建的知识库");
    return;
  }
  busy.value = "rebuild";
  try {
    rebuild.value = await api.startIndexRebuild(auth.workspaceId, {
      kb_id: selectedKbId.value,
      settings: { ...settings.index },
    });
    toast.ok("重建已发起；旧索引继续服务，完成后自动切换");
    pollRebuild(rebuild.value.plan_id);
  } catch (err: any) {
    toast.err(err?.message || "发起重建失败");
  } finally {
    busy.value = "";
  }
}

function pollRebuild(planId: string) {
  if (rebuildTimer) window.clearTimeout(rebuildTimer);
  const tick = async () => {
    try {
      rebuild.value = await api.indexRebuild(auth.workspaceId, planId);
      if (rebuild.value.status === "RUNNING") {
        rebuildTimer = window.setTimeout(tick, 1500);
      } else {
        await loadGenerations();
        await loadSettings();
        if (rebuild.value.status === "READY") toast.ok("重建完成并已自动切换生效代次");
      }
    } catch {
      /* 轮询失败下次再试 */
    }
  };
  tick();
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
      } else {
        // 结束后刷新代次列表：候选代次会出现在「索引代次」里，带着校验 / 激活入口。
        await loadGenerations();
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
  return status === "ACTIVE" ? "ok" : status === "BUILDING" || status === "RUNNING" ? "warn" : status === "FAILED" ? "danger" : "muted";
}

// 索引重建（切片参数）完成后自动切换代次，READY 就是成功；换 Embedding 的迁移到 READY 只是重建完成，要激活才生效。
function rebuildStatusClass(status: string) {
  return status === "READY" ? "ok" : statusClass(status);
}

function migrationStatusClass(status: string) {
  return status === "READY" ? "warn" : statusClass(status);
}

function migrationStatusLabel(status: string) {
  return status === "READY" ? "READY · 待激活" : status;
}

function generationLabel(status: string) {
  return status === "BUILDING" ? "构建中" : status === "ACTIVE" ? "生效中" : status === "RETIRED" ? "已退役" : status === "FAILED" ? "失败" : status;
}

const migrationCandidateActive = computed(() =>
  generations.value.some(
    (generation: any) => generation.generation_id === migration.value?.to_generation_id && generation.status === "ACTIVE",
  ),
);

const canActivateMigration = computed(
  () => migration.value?.status === "READY" && !migrationCandidateActive.value,
);

function okText(ok: boolean) {
  return ok ? "通过" : "未通过";
}

async function activateCandidate(generationId: string) {
  busy.value = "activate";
  try {
    // 激活接口内部会先做四项校验，未通过会拒绝并返回原因。
    await api.activateGeneration(auth.workspaceId, generationId);
    toast.ok("校验通过并已激活，新的 Embedding 配置已生效");
    await Promise.all([loadGenerations(), loadEmbeddingConfigs(), loadSettings()]);
  } catch (err: any) {
    toast.err(err?.message || "激活失败，请先查看校验结果");
  } finally {
    busy.value = "";
  }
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
        <div class="panel-title">查询期参数（保存即生效）</div>
        <div class="grid" style="grid-template-columns: repeat(3, 1fr)">
          <div class="field">
            <label>Top K</label>
            <input v-model.number="settings.query.top_k" class="input" type="number" min="1" max="50" />
          </div>
          <div class="field">
            <label>候选池</label>
            <input v-model.number="settings.query.candidate_pool" class="input" type="number" min="10" max="100" />
          </div>
          <div class="field">
            <label>RRF k</label>
            <input v-model.number="settings.query.rrf_k" class="input" type="number" min="1" max="100" />
          </div>
          <div class="field">
            <label>向量权重</label>
            <input v-model.number="settings.query.vector_weight" class="input" type="number" min="0" max="10" step="0.1" />
          </div>
          <div class="field">
            <label>关键词权重</label>
            <input v-model.number="settings.query.keyword_weight" class="input" type="number" min="0" max="10" step="0.1" />
          </div>
          <div class="field">
            <label>精排阈值 min_score</label>
            <input v-model.number="settings.query.min_score" class="input" type="number" min="0" max="1" step="0.05" />
          </div>
          <div class="field">
            <label>RRF 阈值</label>
            <input v-model.number="settings.query.rrf_min_score" class="input" type="number" min="0" max="1" step="0.01" />
          </div>
          <div class="field">
            <label>精排候选数</label>
            <input v-model.number="settings.query.rerank_top_n" class="input" type="number" min="1" max="50" />
          </div>
          <div class="field">
            <label>精排相对下限</label>
            <input
              v-model.number="settings.query.rerank_relative_floor"
              class="input"
              type="number"
              min="0"
              max="1"
              step="0.05"
            />
          </div>
          <div class="field">
            <label>默认模式</label>
            <select v-model="settings.query.default_mode" class="select">
              <option value="hybrid">hybrid</option>
              <option value="vector">vector</option>
            </select>
          </div>
          <div class="field">
            <label>精排</label>
            <select v-model="settings.query.rerank_enabled" class="select">
              <option :value="true">开启</option>
              <option :value="false">关闭</option>
            </select>
          </div>
          <div class="field">
            <label>查询改写</label>
            <select v-model="settings.query.query_rewrite_enabled" class="select">
              <option :value="false">关闭</option>
              <option :value="true">开启（失败自动回退）</option>
            </select>
          </div>
        </div>
        <button class="btn primary sm" :disabled="busy === 'settings'" @click="saveSettings">
          保存查询期参数
        </button>
        <p class="hint" style="margin-top: 10px">
          RRF 阈值仅在精排不可用 / 降级时生效；0 表示不过滤。两个权重不能同时为 0。
        </p>
      </section>

      <section class="card panel">
        <div class="panel-title">索引期参数（需重建后生效）</div>
        <div class="grid" style="grid-template-columns: repeat(3, 1fr)">
          <div class="field">
            <label>切片大小（行）</label>
            <input v-model.number="settings.index.chunk_size" class="input" type="number" min="1" max="2000" />
          </div>
          <div class="field">
            <label>重叠（行）</label>
            <input v-model.number="settings.index.chunk_overlap" class="input" type="number" min="0" max="1000" />
          </div>
          <div class="field">
            <label>字符预算 max_chars</label>
            <input v-model.number="settings.index.max_chars" class="input" type="number" min="100" max="20000" />
          </div>
          <div class="field">
            <label>预处理版本</label>
            <input v-model="settings.index.preprocessing_version" class="input" maxlength="32" />
          </div>
        </div>
        <div class="row" style="margin-top: 8px">
          <button class="btn soft sm" :disabled="busy === 'settings'" @click="saveSettings">
            保存索引参数
          </button>
          <button
            class="btn primary sm"
            :disabled="busy === 'rebuild' || !selectedKbId"
            @click="startRebuild"
          >
            发起重建
          </button>
          <span v-if="settings.rebuild_required" class="badge warn">参数已变更，需重建</span>
          <span v-else class="badge ok">与当前索引一致</span>
        </div>
        <div v-if="rebuild" class="list-item" style="margin-top: 10px">
          <div class="list-title">
            重建 {{ rebuild.plan_id.slice(0, 12) }}…
            <span class="badge" :class="rebuildStatusClass(rebuild.status)">{{ rebuild.status }}</span>
          </div>
          <div class="list-sub">
            进度 {{ rebuild.processed_documents }} / {{ rebuild.total_documents }} 文档
          </div>
          <div v-if="rebuild.error_reason" class="badge danger" style="margin-top: 6px">
            {{ rebuild.error_reason }}
          </div>
          <div class="job-track" style="margin-top: 8px">
            <i
              :style="{
                width: Math.round((rebuild.progress || 0) * 100) + '%',
                animation: rebuild.status === 'RUNNING' ? undefined : 'none',
                transform: 'none',
              }"
            ></i>
          </div>
        </div>
      </section>
    </div>

    <section class="card panel" style="margin-top: 16px">
      <div class="panel-title">
        <span>索引代次</span>
        <span class="hint">构建中的候选代次先校验、再激活；已退役的代次可以回滚</span>
      </div>
      <div v-if="!generations.length" class="empty">
        这个知识库还没有索引代次
        <button class="btn sm soft" :disabled="busy === 'g1'" @click="initG1">初始化默认代次</button>
      </div>
      <div v-else class="table-wrap">
        <table class="table">
          <thead>
            <tr>
              <th>代次</th>
              <th>状态</th>
              <th style="width: 220px; text-align: right">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="generation in generations" :key="generation.generation_id">
              <td class="mono">{{ generation.generation_id.slice(0, 8) }}</td>
              <td>
                <span class="badge" :class="statusClass(generation.status)">{{ generationLabel(generation.status) }}</span>
              </td>
              <td>
                <div class="ops" style="justify-content: flex-end">
                  <template v-if="generation.status === 'BUILDING'">
                    <button class="link" :disabled="busy === generation.generation_id" @click="validate(generation)">校验</button>
                    <i></i>
                    <button class="link" :disabled="busy === generation.generation_id" @click="activate(generation)">激活</button>
                  </template>
                  <button v-else-if="generation.status === 'RETIRED'" class="link" @click="openRollback(generation)">
                    回滚到此代次
                  </button>
                  <span v-else class="faint">—</span>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
      <div v-if="report" class="list-item">
        <div class="list-title">
          最近一次校验
          <span class="badge" :class="report.passed ? 'ok' : 'danger'">{{ report.passed ? "通过" : "未通过" }}</span>
        </div>
        <div class="list-sub">
          数量 {{ okText(report.count_ok) }} · 租户隔离 {{ okText(report.isolation_ok) }} · 引用完整性
          {{ okText(report.reference_integrity_ok) }} · 样本检索 {{ okText(report.sample_search_ok) }}
        </div>
      </div>
    </section>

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
        <span class="hint">
          迁移完成后需要「校验并激活」才会生效；迁移期间新上传的文档由补跑补齐。
          注意：Embedding 配置是整个工作区共用的，切换后其他知识库也要逐个迁移。
        </span>
      </div>
      <div v-if="migration" class="list-item">
        <div class="list-main">
          <div>
            <div class="list-title">
              计划 {{ migration.plan_id.slice(0, 12) }}…
              <span class="badge" :class="migrationStatusClass(migration.status)">{{ migrationStatusLabel(migration.status) }}</span>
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
            <button
              v-if="canActivateMigration"
              class="btn sm primary"
              :disabled="busy === 'activate'"
              @click="activateCandidate(migration.to_generation_id)"
            >
              校验并激活
            </button>
            <button class="btn sm ghost" :disabled="migration.status === 'RUNNING'" @click="pollMigration(migration.plan_id)">
              刷新进度
            </button>
            <button
              v-if="migration.status !== 'RUNNING' && !migrationCandidateActive"
              class="btn sm soft"
              :disabled="busy === 'activate'"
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
