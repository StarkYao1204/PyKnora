<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from "vue";
import Modal from "./Modal.vue";
import Icon from "./Icon.vue";
import { api } from "../api";
import { ApiError } from "../api/http";
import { toast } from "../stores/toast";
import { auth } from "../stores/auth";

const props = defineProps<{
  modelValue: boolean;
  kbs: any[];
  defaultKbId?: string;
}>();
const emit = defineEmits<{
  (e: "update:modelValue", value: boolean): void;
  (e: "done", payload: any): void;
}>();

const SUPPORTED = [
  "txt",
  "md",
  "markdown",
  "pdf",
  "docx",
  "html",
  "htm",
  "png",
  "jpg",
  "jpeg",
  "bmp",
  "tif",
  "tiff",
  "webp",
];

const ACCEPT = SUPPORTED.map((ext) => `.${ext}`).join(",");

const selectedKb = ref("");
const file = ref<File | null>(null);
const busy = ref(false);
const status = ref("");
const dragging = ref(false);
let timer: number | undefined;

const fileExt = computed(() => {
  const name = file.value?.name || "";
  return (name.split(".").pop() || "").toLowerCase();
});

const supported = computed(() => !file.value || SUPPORTED.includes(fileExt.value));

const canSubmit = computed(() => !!selectedKb.value && !!file.value && supported.value && !busy.value);

watch(
  () => props.modelValue,
  (open) => {
    if (!open) return;
    selectedKb.value = props.defaultKbId || props.kbs[0]?.kb_id || "";
    file.value = null;
    status.value = "";
    busy.value = false;
    dragging.value = false;
  },
);

function close() {
  if (busy.value) return;
  emit("update:modelValue", false);
}

function chooseFile(event: Event) {
  const input = event.target as HTMLInputElement;
  file.value = input.files?.[0] || null;
  status.value = "";
  // 允许重新选择同名文件时仍然触发 change。
  input.value = "";
}

function onDrop(event: DragEvent) {
  dragging.value = false;
  file.value = event.dataTransfer?.files?.[0] || null;
  status.value = "";
}

function stopPolling() {
  if (timer) {
    window.clearInterval(timer);
    timer = undefined;
  }
}

onBeforeUnmount(stopPolling);

async function submit() {
  if (!file.value || !selectedKb.value) return;
  if (!supported.value) {
    toast.err("不支持 .doc 文件，请另存为 .docx 后再上传");
    return;
  }
  busy.value = true;
  status.value = "正在上传…";
  try {
    const body = await api.upload(auth.workspaceId, selectedKb.value, file.value);
    if (body.job_status === "SKIPPED") {
      // 服务端可能附带说明（例如「内容与历史版本一致，但当前生效的是别的版本」），原样告诉用户。
      status.value = body.note || "内容未变化，已跳过入库";
      toast.ok(body.note || "内容未变化，无需重复入库");
      emit("done", body);
      busy.value = false;
      return;
    }
    status.value = body.note || "已受理，等待后台入库…";
    poll(body.job_id);
  } catch (err) {
    busy.value = false;
    status.value = "";
    toast.err(err instanceof ApiError ? err.message : String(err));
  }
}

function poll(jobId: string) {
  stopPolling();
  const started = Date.now();
  const tick = async () => {
    try {
      const job = await api.job(auth.workspaceId, jobId);
      status.value = `后台处理中：${job.stage || job.status}`;
      if (["SUCCEEDED", "FAILED", "CANCELLED"].includes(job.status)) {
        stopPolling();
        busy.value = false;
        if (job.status === "SUCCEEDED") {
          // 成功时 failure_reason 字段承载的是提示（例如「PDF 有若干页没有可提取的文字」）。
          if (job.failure_reason) toast.info(job.failure_reason);
          toast.ok("入库完成，已可检索");
          status.value = job.failure_reason ? `入库完成；${job.failure_reason}` : "入库完成";
          emit("done", job);
          emit("update:modelValue", false);
        } else {
          status.value = `入库${job.status === "FAILED" ? "失败" : "已取消"}：${job.failure_reason || ""}`;
          toast.err(job.failure_reason || `入库${job.status}`);
        }
      } else if (Date.now() - started > 180000) {
        stopPolling();
        busy.value = false;
        status.value = "轮询超时，请稍后到「知识库与文档」查看任务状态";
      }
    } catch (err) {
      stopPolling();
      busy.value = false;
      toast.err(err instanceof ApiError ? err.message : String(err));
    }
  };
  tick();
  timer = window.setInterval(tick, 1200);
}
</script>

<template>
  <Modal :model-value="modelValue" title="上传本地文件" @update:model-value="emit('update:modelValue', $event)">
    <div class="field">
      <label>目标知识库</label>
      <select v-model="selectedKb" class="select">
        <option v-for="kb in kbs" :key="kb.kb_id" :value="kb.kb_id">{{ kb.name }}</option>
      </select>
    </div>

    <label
      class="upload-drop"
      :class="{ dragging }"
      @dragover.prevent="dragging = true"
      @dragleave.prevent="dragging = false"
      @drop.prevent="onDrop"
    >
      <input type="file" :accept="ACCEPT" style="display: none" @change="chooseFile" />
      <template v-if="!file">
        <div class="up-icon"><Icon name="upload" :size="18" /></div>
        <div class="upload-title">点击选择，或拖拽文件到此处</div>
        <div class="hint">支持 TXT / MD / PDF / DOCX / HTML 与常见图片</div>
      </template>
      <template v-else>
        <div class="up-icon"><Icon name="doc" :size="18" /></div>
        <div class="upload-file">
          <b>{{ file.name }}</b>
          <span class="faint">{{ Math.ceil(file.size / 1024) }} KB</span>
        </div>
        <div class="hint" style="margin-top: 6px">点击此处可重新选择文件</div>
      </template>
    </label>

    <div v-if="file && !supported" class="upload-error">
      不支持 .doc 文件，请用 Word 另存为 .docx 后重新选择。
    </div>

    <div v-if="status" class="job-card">
      <span v-if="busy" class="spin"></span>
      <Icon v-else name="check" :size="14" />
      <span style="flex: 1">{{ status }}</span>
    </div>

    <template #footer>
      <button class="btn ghost" :disabled="busy" @click="close">取消</button>
      <button class="btn primary" :disabled="!canSubmit" @click="submit">
        <span v-if="busy" class="spin"></span>
        {{ busy ? "正在上传…" : "开始上传" }}
      </button>
    </template>
  </Modal>
</template>
