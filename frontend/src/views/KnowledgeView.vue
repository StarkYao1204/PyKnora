<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import Icon from "../components/Icon.vue";
import Modal from "../components/Modal.vue";
import UploadModal from "../components/UploadModal.vue";
import { api } from "../api";
import { auth } from "../stores/auth";
import { toast } from "../stores/toast";

type DocRow = {
  document_id: string;
  kb_id: string;
  title: string;
  owner_user_id: string | null;
  created_at: string;
  versionNo: number | null;
  versionStatus: string;
  updatedAt: string;
  status: "ok" | "pending" | "failed";
  statusText: string;
};

const kbs = ref<any[]>([]);
const selectedKbId = ref("");
const documents = ref<DocRow[]>([]);
const loading = ref(false);
const uploadOpen = ref(false);
const editOpen = ref(false);
const editMode = ref<"create" | "edit">("edit");
const editForm = ref({ name: "", description: "", owner_user_id: "" });
const ownerNames = ref<Record<string, string>>({});
const memberList = ref<Array<{ user_id: string; name: string }>>([]);
const versionsOpen = ref(false);
const versions = ref<any[]>([]);
const versionsTitle = ref("");
const readiness = ref<any>(null);
const filter = ref<"all" | "ok" | "pending" | "failed">("all");
const checked = ref<Set<string>>(new Set());
const batchBusy = ref(false);
let versionTimer: number | undefined;

function stopVersionPolling() {
  if (versionTimer) {
    window.clearInterval(versionTimer);
    versionTimer = undefined;
  }
}

onBeforeUnmount(stopVersionPolling);

const searchOpen = ref(false);
const searchQuery = ref("");
const searchMode = ref("hybrid");
const searchHits = ref<any[]>([]);
const searching = ref(false);

const selectedKb = computed(() => kbs.value.find((kb) => kb.kb_id === selectedKbId.value) || null);

const filteredDocs = computed(() =>
  filter.value === "all" ? documents.value : documents.value.filter((doc) => doc.status === filter.value),
);

const counts = computed(() => ({
  all: documents.value.length,
  ok: documents.value.filter((doc) => doc.status === "ok").length,
  pending: documents.value.filter((doc) => doc.status === "pending").length,
  failed: documents.value.filter((doc) => doc.status === "failed").length,
}));

const canBatch = computed(() => auth.isAdmin && checked.value.size > 0 && !batchBusy.value);

const availableOwners = computed(() => {
  const owned = new Set(kbs.value.map((kb) => kb.owner_user_id).filter(Boolean));
  return memberList.value.filter((member) => !owned.has(member.user_id));
});

onMounted(async () => {
  await loadKbs();
  loadReadiness();
});

async function loadReadiness() {
  if (!auth.isAdmin) return;
  try {
    readiness.value = await api.readiness(auth.workspaceId);
  } catch {
    readiness.value = null;
  }
}

async function loadKbs() {
  try {
    if (!auth.isAdmin) {
      // 个人知识库：首次进入时自动创建，列表只会有自己这一个库。
      try {
        await api.ensurePersonalKb(auth.workspaceId);
      } catch {
        /* 由后续列表错误统一提示 */
      }
    }
    kbs.value = await api.kbs(auth.workspaceId);
    if (auth.isAdmin) await loadOwnerNames();
    if (!selectedKbId.value && kbs.value.length) selectedKbId.value = kbs.value[0].kb_id;
    if (selectedKbId.value) await loadDocuments();
  } catch (err: any) {
    toast.err(err?.message || "加载知识库失败");
  }
}

async function loadOwnerNames() {
  try {
    const page = await api.members(auth.workspaceId);
    const map: Record<string, string> = {};
    const list: Array<{ user_id: string; name: string }> = [];
    for (const item of page?.items || []) {
      const id = item.user?.user_id;
      const name = item.user?.display_name || item.user?.username || "";
      if (!id) continue;
      map[id] = name;
      list.push({ user_id: id, name });
    }
    ownerNames.value = map;
    memberList.value = list;
  } catch {
    ownerNames.value = {};
    memberList.value = [];
  }
}

async function selectKb(id: string) {
  selectedKbId.value = id;
  searchHits.value = [];
  checked.value = new Set();
  await loadDocuments();
}

function deriveStatus(versionStatus: string, hasVersion: boolean): Pick<DocRow, "status" | "statusText"> {
  if (!hasVersion) return { status: "pending", statusText: "待入库" };
  if (versionStatus === "READY") return { status: "ok", statusText: "已完成 · 已入库" };
  if (versionStatus === "FAILED") return { status: "failed", statusText: "解析失败" };
  return { status: "pending", statusText: "解析中" };
}

async function loadDocuments() {
  if (!selectedKbId.value) {
    documents.value = [];
    return;
  }
  loading.value = true;
  try {
    const rows: any[] = await api.documents(auth.workspaceId, selectedKbId.value);
    // 并行取每个文档的版本，得到版本号 / 状态 / 更新时间（演示规模下代价可接受）。
    const versionLists = await Promise.all(
      rows.map((doc) =>
        api
          .versions(auth.workspaceId, doc.kb_id, doc.document_id)
          .catch(() => [] as any[]),
      ),
    );
    documents.value = rows.map((doc, index) => {
      const vs: any[] = versionLists[index] || [];
      // 版本按版本号升序返回；状态与版本号以当前生效版本为准。
      const active = vs.find((item) => item.is_active) || vs[vs.length - 1] || null;
      const state = deriveStatus(active?.status || "", !!active);
      return {
        document_id: doc.document_id,
        kb_id: doc.kb_id,
        title: doc.title,
        owner_user_id: doc.owner_user_id,
        created_at: doc.created_at,
        versionNo: active?.version_no ?? null,
        versionStatus: active?.status || "",
        updatedAt: active?.created_at || doc.created_at,
        ...state,
      };
    });
  } catch (err: any) {
    toast.err(err?.message || "加载文档失败");
  } finally {
    loading.value = false;
  }
}

function openEdit() {
  if (!selectedKb.value) return;
  editMode.value = "edit";
  editForm.value = {
    name: selectedKb.value.name,
    description: selectedKb.value.description || "",
    owner_user_id: selectedKb.value.owner_user_id || "",
  };
  editOpen.value = true;
}

function openCreate() {
  if (!auth.isAdmin) return;
  editMode.value = "create";
  editForm.value = {
    name: "",
    description: "",
    owner_user_id: availableOwners.value[0]?.user_id || "",
  };
  editOpen.value = true;
}

async function saveKb() {
  if (!editForm.value.name.trim()) {
    toast.info("请填写知识库名称");
    return;
  }
  try {
    if (editMode.value === "edit" && selectedKb.value) {
      await api.updateKb(auth.workspaceId, selectedKb.value.kb_id, {
        name: editForm.value.name.trim(),
        description: editForm.value.description.trim() || null,
      });
      toast.ok("知识库已更新");
    } else {
      if (!editForm.value.owner_user_id) {
        toast.info("请选择知识库归属成员；每位成员只能有一个个人知识库");
        return;
      }
      const created = await api.createKb(auth.workspaceId, {
        name: editForm.value.name.trim(),
        description: editForm.value.description.trim() || null,
        owner_user_id: editForm.value.owner_user_id,
      });
      toast.ok("知识库已创建");
      await loadKbs();
      if (created?.kb_id) selectedKbId.value = created.kb_id;
    }
    editOpen.value = false;
    await loadKbs();
  } catch (err: any) {
    toast.err(err?.message || "保存失败");
  }
}

async function pollNewVersion(jobId: string) {
  stopVersionPolling();
  const started = Date.now();
  const tick = async () => {
    try {
      const job = await api.job(auth.workspaceId, jobId);
      if (["SUCCEEDED", "FAILED", "CANCELLED"].includes(job.status)) {
        stopVersionPolling();
        if (job.status === "SUCCEEDED") {
          if (job.failure_reason) toast.info(job.failure_reason);
          toast.ok("新版本已入库并生效");
        } else {
          toast.err(
            job.failure_reason ||
              `新版本入库${job.status === "FAILED" ? "失败" : "已取消"}，旧版本继续生效`,
          );
        }
        await loadDocuments();
      } else if (Date.now() - started > 180000) {
        stopVersionPolling();
        toast.info("新版本仍在入库，请稍后刷新查看");
      }
    } catch {
      stopVersionPolling();
    }
  };
  versionTimer = window.setInterval(tick, 1500);
  await tick();
}

async function uploadNewVersion(doc: DocRow) {
  const input = document.createElement("input");
  input.type = "file";
  input.accept = ".txt,.md,.markdown,.pdf,.docx,.html,.htm,.png,.jpg,.jpeg,.bmp,.tif,.tiff,.webp";
  input.onchange = async () => {
    const file = input.files?.[0];
    if (!file) return;
    try {
      const result = await api.upload(auth.workspaceId, doc.kb_id, file, doc.document_id);
      if (result?.job_status === "SKIPPED") {
        toast.ok(result.note || "内容与已有版本一致，未生成新版本");
      } else if (result?.note) {
        toast.info(result.note);
      } else {
        toast.ok(`新版本 v${result?.version_no ?? "?"} 已受理，正在后台入库`);
        if (result?.job_id) void pollNewVersion(result.job_id);
      }
      await loadDocuments();
    } catch (err: any) {
      toast.err(err?.message || "上传新版本失败");
    }
  };
  input.click();
}

async function deleteKb() {
  if (!selectedKb.value) return;
  if (!window.confirm(`确定删除知识库「${selectedKb.value.name}」？库内文档会一并软删除。`)) return;
  try {
    await api.deleteKb(auth.workspaceId, selectedKb.value.kb_id, true);
    toast.ok("知识库已删除，存储将在后台清理");
    selectedKbId.value = "";
    await loadKbs();
  } catch (err: any) {
    toast.err(err?.message || "删除失败");
  }
}

async function deleteDocument(doc: DocRow) {
  if (!window.confirm(`确定删除文档「${doc.title}」？`)) return;
  try {
    await api.deleteDocument(auth.workspaceId, doc.kb_id, doc.document_id);
    toast.ok("文档已删除，检索已立即不可见");
    await loadDocuments();
  } catch (err: any) {
    toast.err(err?.message || "删除失败");
  }
}

function toggleCheck(id: string) {
  const next = new Set(checked.value);
  if (next.has(id)) next.delete(id);
  else next.add(id);
  checked.value = next;
}

function toggleCheckAll() {
  if (checked.value.size === filteredDocs.value.length) checked.value = new Set();
  else checked.value = new Set(filteredDocs.value.map((doc) => doc.document_id));
}

async function batchDelete() {
  if (!checked.value.size) return;
  if (!window.confirm(`确定删除选中的 ${checked.value.size} 篇文档？`)) return;
  batchBusy.value = true;
  try {
    for (const id of checked.value) {
      const doc = documents.value.find((item) => item.document_id === id);
      if (!doc) continue;
      await api.deleteDocument(auth.workspaceId, doc.kb_id, doc.document_id);
    }
    toast.ok(`已删除 ${checked.value.size} 篇文档`);
    checked.value = new Set();
    await loadDocuments();
  } catch (err: any) {
    toast.err(err?.message || "批量删除失败");
  } finally {
    batchBusy.value = false;
  }
}

async function showVersions(doc: DocRow) {
  versionsTitle.value = doc.title;
  versionsOpen.value = true;
  versions.value = [];
  try {
    versions.value = await api.versions(auth.workspaceId, doc.kb_id, doc.document_id);
  } catch (err: any) {
    toast.err(err?.message || "加载版本失败");
  }
}

async function search() {
  if (!selectedKbId.value || !searchQuery.value.trim()) return;
  searching.value = true;
  try {
    const result = await api.search(auth.workspaceId, {
      query: searchQuery.value.trim(),
      kb_ids: [selectedKbId.value],
      mode: searchMode.value,
      top_k: 8,
    });
    searchHits.value = result.items || [];
    if (!searchHits.value.length) toast.info("没有命中证据（可能被阈值过滤）");
  } catch (err: any) {
    toast.err(err?.message || "检索失败");
  } finally {
    searching.value = false;
  }
}

function onUploaded() {
  loadDocuments();
}

function formatExt(title: string): { label: string; cls: string } {
  const ext = (title.split(".").pop() || "").toLowerCase();
  if (ext === "md" || ext === "markdown" || ext === "txt") return { label: ext.toUpperCase(), cls: "fmt-md" };
  if (ext === "pdf") return { label: "PDF", cls: "fmt-pdf" };
  if (ext === "docx" || ext === "doc") return { label: "DOCX", cls: "fmt-docx" };
  return { label: ext ? ext.slice(0, 4).toUpperCase() : "FILE", cls: "fmt-other" };
}

function relativeTime(value: string) {
  if (!value) return "-";
  const diff = Date.now() - new Date(value).getTime();
  const minutes = Math.floor(diff / 60000);
  if (minutes < 1) return "刚刚";
  if (minutes < 60) return `${minutes} 分钟前`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours} 小时前`;
  const days = Math.floor(hours / 24);
  if (days < 7) return `${days} 天前`;
  return new Date(value).toLocaleDateString();
}

function formatTime(value: string) {
  if (!value) return "-";
  return new Date(value).toLocaleString();
}

function slotLabel(type: string) {
  if (type === "CHAT") return "聊天模型";
  if (type === "EMBEDDING") return "Embedding 向量模型";
  if (type === "RERANK") return "Rerank 重排模型";
  return type;
}
</script>

<template>
  <div class="page">
    <div class="page-head">
      <div>
        <h2 class="page-title">知识库管理{{ selectedKb ? ` · ${selectedKb.name}` : "" }}</h2>
        <p class="page-sub">
          普通用户只看到并检索自己的个人知识库；管理员可管理本工作区全部用户知识库。
        </p>
      </div>
      <div class="row">
        <button v-if="auth.isAdmin" class="btn ghost" @click="openCreate">
          <Icon name="plus" :size="14" /> 新建知识库
        </button>
        <button class="btn primary" :disabled="!selectedKb" @click="uploadOpen = true">
          <Icon name="upload" :size="14" /> 上传本地文件（PDF/DOCX/MD）
        </button>
      </div>
    </div>

    <div v-if="auth.isAdmin && readiness?.slots?.length" class="model-cards">
      <div v-for="slot in readiness.slots" :key="slot.model_type" class="model-card" :class="{ down: !slot.ready }">
        <span class="mc-icon"><Icon :name="slot.ready ? 'check' : 'close'" :size="14" /></span>
        <span>
          <b>{{ slotLabel(slot.model_type) }}</b>
          · {{ slot.ready ? `已启用：${slot.model_name || slot.provider}` : "未配置" }}
        </span>
      </div>
    </div>

    <div class="kb-grid" style="margin-bottom: 18px">
      <div
        v-for="kb in kbs"
        :key="kb.kb_id"
        class="kb-card"
        :class="{ active: selectedKbId === kb.kb_id }"
        @click="selectKb(kb.kb_id)"
      >
        <div class="kb-name">
          <span style="overflow: hidden; text-overflow: ellipsis">{{ kb.name }}</span>
          <Icon name="book" :size="15" />
        </div>
        <div class="kb-desc">{{ kb.description || "暂无描述" }}</div>
        <div class="kb-desc" v-if="auth.isAdmin">
          归属：{{ ownerNames[kb.owner_user_id] || (kb.owner_user_id || "-").slice(0, 8) }}
        </div>
        <div class="kb-meta">
          <span>{{ formatTime(kb.created_at) }}</span>
          <span class="mono">{{ kb.kb_id.slice(0, 8) }}</span>
        </div>
      </div>
      <div v-if="!kbs.length" class="empty card" style="grid-column: 1 / -1">
        暂无知识库{{ auth.isAdmin ? "，点击右上角「新建知识库」开始" : "，请联系管理员创建" }}
      </div>
    </div>

    <template v-if="selectedKb">
      <div class="doc-filters">
        <button class="filter-pill" :class="{ active: filter === 'all' }" @click="filter = 'all'">
          全部 ({{ counts.all }})
        </button>
        <button class="filter-pill" :class="{ active: filter === 'ok' }" @click="filter = 'ok'">
          已完成 ({{ counts.ok }})
        </button>
        <button class="filter-pill" :class="{ active: filter === 'pending' }" @click="filter = 'pending'">
          解析中/待入库 ({{ counts.pending }})
        </button>
        <button class="filter-pill" :class="{ active: filter === 'failed' }" @click="filter = 'failed'">
          解析失败 ({{ counts.failed }})
        </button>
        <span class="spacer"></span>
        <button class="btn ghost sm" @click="loadDocuments"><Icon name="refresh" :size="13" /> 刷新</button>
        <button v-if="auth.isAdmin" class="btn ghost sm" @click="openEdit">编辑库</button>
        <button v-if="auth.isAdmin" class="btn danger sm" :disabled="!canBatch" @click="batchDelete">
          <span v-if="batchBusy" class="spin"></span>
          批量删除{{ checked.size ? ` (${checked.size})` : "" }}
        </button>
        <button v-if="auth.isAdmin" class="btn danger sm" @click="deleteKb">删除库</button>
      </div>

      <section class="card" style="margin-bottom: 16px">
        <div v-if="loading" class="empty"><span class="spin"></span></div>
        <div v-else-if="!filteredDocs.length" class="empty">
          {{ documents.length ? "该状态下没有文档" : "该库还没有文档，点击右上角「上传本地文件」开始" }}
        </div>
        <div v-else class="table-wrap">
          <table class="table">
            <thead>
              <tr>
                <th v-if="auth.isAdmin" style="width: 34px">
                  <input
                    type="checkbox"
                    class="checkbox"
                    :checked="checked.size === filteredDocs.length && filteredDocs.length > 0"
                    @change="toggleCheckAll"
                  />
                </th>
                <th>文件名</th>
                <th style="width: 70px">格式</th>
                <th style="width: 64px">版本</th>
                <th>状态</th>
                <th style="width: 110px">更新时间</th>
                <th style="width: 150px; text-align: right">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="doc in filteredDocs" :key="doc.document_id">
                <td v-if="auth.isAdmin">
                  <input
                    type="checkbox"
                    class="checkbox"
                    :checked="checked.has(doc.document_id)"
                    @change="toggleCheck(doc.document_id)"
                  />
                </td>
                <td>
                  <div style="font-weight: 600">{{ doc.title }}</div>
                  <div class="faint" style="font-size: 11px; margin-top: 2px">
                    <span v-if="doc.owner_user_id === auth.user?.user_id">本人上传</span>
                    <span v-else>
                      {{ ownerNames[doc.owner_user_id || ""] || (doc.owner_user_id || "-").slice(0, 8) }}
                    </span>
                  </div>
                </td>
                <td><span class="fmt" :class="formatExt(doc.title).cls">{{ formatExt(doc.title).label }}</span></td>
                <td class="muted">{{ doc.versionNo ? `v${doc.versionNo}` : "-" }}</td>
                <td>
                  <span class="doc-status" :class="doc.status">{{ doc.statusText }}</span>
                </td>
                <td class="muted">{{ relativeTime(doc.updatedAt) }}</td>
                <td>
                  <div class="ops" style="justify-content: flex-end">
                    <button class="link" @click="showVersions(doc)">版本</button>
                    <i></i>
                    <button
                      v-if="auth.isAdmin || doc.owner_user_id === auth.user?.user_id"
                      class="link"
                      @click="uploadNewVersion(doc)"
                    >
                      上传新版本
                    </button>
                    <i></i>
                    <button
                      class="link danger"
                      :disabled="!auth.isAdmin && doc.owner_user_id !== auth.user?.user_id"
                      @click="deleteDocument(doc)"
                    >
                      删除
                    </button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>
      </section>

      <section class="card panel">
        <div class="panel-title">
          <span>检索调试</span>
          <button class="btn ghost sm" @click="searchOpen = !searchOpen">
            {{ searchOpen ? "收起" : "展开" }}
          </button>
        </div>
        <template v-if="searchOpen">
          <div class="field">
            <label>查询</label>
            <input
              v-model="searchQuery"
              class="input"
              placeholder="输入关键词或问题，验证入库是否可检索"
              @keydown.enter="search"
            />
          </div>
          <div class="row" style="margin-bottom: 12px">
            <select v-model="searchMode" class="select" style="width: 120px">
              <option value="hybrid">hybrid</option>
              <option value="vector">vector</option>
            </select>
            <button class="btn accent sm" :disabled="searching" @click="search">
              <span v-if="searching" class="spin"></span> 检索
            </button>
          </div>
          <div v-if="searchHits.length">
            <div v-for="hit in searchHits" :key="hit.ref.chunk_id" class="search-hit">
              <div class="row" style="justify-content: space-between">
                <b style="font-size: 12px">{{ hit.title }}</b>
                <span class="score">{{ Number(hit.score).toFixed(3) }}</span>
              </div>
              <p>{{ hit.text }}</p>
              <div class="faint" style="font-size: 11px; margin-top: 4px">
                #{{ hit.rank }} · {{ hit.locator?.kind }}
                <span v-if="hit.locator?.page_no">· 第 {{ hit.locator.page_no }} 页</span>
                <span v-else-if="hit.locator?.line_start">· 第 {{ hit.locator.line_start }} 行</span>
              </div>
            </div>
          </div>
          <div v-else class="empty" style="padding: 24px 10px">输入查询验证检索效果</div>
        </template>
      </section>
    </template>

    <UploadModal v-model="uploadOpen" :kbs="kbs" :default-kb-id="selectedKbId" @done="onUploaded" />

    <Modal v-model="editOpen" :title="editMode === 'create' ? '新建知识库' : '编辑知识库'">
      <div v-if="editMode === 'create'" class="field">
        <label>归属成员</label>
        <select v-model="editForm.owner_user_id" class="select">
          <option value="">选择成员</option>
          <option v-for="member in availableOwners" :key="member.user_id" :value="member.user_id">
            {{ member.name }}
          </option>
        </select>
        <p class="hint" style="margin-top: 6px">
          每位成员只能有一个个人知识库；已有知识库的成员不会出现在这里。
        </p>
        <p v-if="!availableOwners.length" class="badge warn" style="margin-top: 6px">
          所有成员都已有个人知识库；可直接编辑现有库。
        </p>
      </div>
      <div class="field">
        <label>名称</label>
        <input v-model="editForm.name" class="input" maxlength="200" placeholder="例如：制度与合规库" />
      </div>
      <div class="field">
        <label>描述（可选）</label>
        <textarea v-model="editForm.description" class="textarea" maxlength="2000"></textarea>
      </div>
      <template #footer>
        <button class="btn ghost" @click="editOpen = false">取消</button>
        <button class="btn primary" @click="saveKb">保存</button>
      </template>
    </Modal>

    <Modal v-model="versionsOpen" :title="`版本 · ${versionsTitle}`">
      <div v-if="!versions.length" class="empty">暂无版本</div>
      <div v-for="version in versions" :key="version.version_id" class="list-item">
        <div class="list-main">
          <span class="list-title">v{{ version.version_no }}</span>
          <span v-if="version.is_active" class="badge ok">生效中</span>
          <span class="badge" :class="version.status === 'READY' ? 'ok' : version.status === 'FAILED' ? 'danger' : 'warn'">
            {{ version.status }}
          </span>
        </div>
        <div class="list-sub mono">sha256 {{ version.content_sha256.slice(0, 20) }}…</div>
        <div class="list-sub">{{ formatTime(version.created_at) }}</div>
      </div>
    </Modal>
  </div>
</template>
