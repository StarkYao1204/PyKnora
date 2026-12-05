<script setup lang="ts">
import { nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import Icon from "../components/Icon.vue";
import UploadModal from "../components/UploadModal.vue";
import { api } from "../api";
import { streamSse } from "../api/http";
import { auth } from "../stores/auth";
import { chatState, loadHistory, rememberConversation } from "../stores/chat";
import { toast } from "../stores/toast";

type Citation = {
  ref: any;
  locator: any;
  title: string;
  rank: number;
  quote_hash: string;
};

type Message = {
  role: "user" | "assistant";
  content: string;
  citations?: Citation[];
  status?: string;
  answerKind?: string;
  refusalCode?: string;
  runId?: string;
  streaming?: boolean;
  stopped?: boolean;
  stage?: string;
  citationsOpen?: boolean;
};

const route = useRoute();
const router = useRouter();

const kbs = ref<any[]>([]);
const selectedKbIds = ref<string[]>([]);
const messages = ref<Message[]>([]);
const conversationId = ref("");
const query = ref("");
const streaming = ref(false);
const uploadOpen = ref(false);
const scrollBox = ref<HTMLElement | null>(null);
const stick = ref(true);
const activeCitation = ref<Citation | null>(null);
const excerpt = ref<any>(null);
const excerptLoading = ref(false);
const sourceOpen = ref(false);

let controller: AbortController | null = null;
let raf = 0;
let buffer = "";

const suggestions = [
  { icon: "doc", title: "多文档证据对比", text: "针对同一问题，比较多份文档中的依据与差异。" },
  { icon: "shield", title: "引用溯源核验", text: "打开引用原文，核对定位与内容哈希是否一致。" },
  { icon: "search", title: "知识库状态概览", text: "查看当前知识库、文档与入库任务的状态。" },
];

onMounted(async () => {  if (!chatState.key) loadHistory(`${auth.user?.user_id}:${auth.workspaceId}`);
  await loadKbs();
  handleRoute();
});

onBeforeUnmount(() => {
  cancelRaf();
  controller?.abort();
});

watch(
  () => route.query,
  () => handleRoute(),
);

async function loadKbs() {
  try {
    if (!auth.isAdmin) {
      // 普通用户不需要选择知识库：自动使用自己的个人知识库（首次调用自动创建）。
      const personal = await api.ensurePersonalKb(auth.workspaceId);
      kbs.value = [
        {
          kb_id: personal.kb_id,
          name: personal.name,
          owner_user_id: auth.user?.user_id,
          owner_display_name: auth.displayName,
        },
      ];
      selectedKbIds.value = [personal.kb_id];
      return;
    }
    kbs.value = await api.kbs(auth.workspaceId);
    if (!selectedKbIds.value.length && kbs.value.length) {
      selectedKbIds.value = [kbs.value[0].kb_id];
    }
  } catch (err: any) {
    toast.err(err?.message || "加载知识库失败");
  }
}

function handleRoute() {
  const id = route.query.id as string | undefined;
  if (id) {
    loadConversation(id);
    return;
  }
  if (route.query.new) {
    resetConversation();
    router.replace({ path: "/chat" });
  }
}

function resetConversation() {
  controller?.abort();
  streaming.value = false;
  cancelRaf();
  messages.value = [];
  conversationId.value = "";
  query.value = "";
  activeCitation.value = null;
  sourceOpen.value = false;
  chatState.activeId = "";
}

function toggleKb(id: string) {
  const set = new Set(selectedKbIds.value);
  if (set.has(id)) set.delete(id);
  else set.add(id);
  selectedKbIds.value = [...set];
}

async function loadConversation(id: string) {
  if (conversationId.value === id && messages.value.length) {
    chatState.activeId = id;
    return;
  }
  try {
    const page = await api.messages(auth.workspaceId, id);
    const rows = page?.items || [];
    conversationId.value = id;
    chatState.activeId = id;
    messages.value = rows.map((row: any) => ({
      role: row.role === "USER" ? "user" : "assistant",
      content: row.content || "",
      citations: row.citations || [],
      status: row.status,
      answerKind: row.answer_kind,
      refusalCode: row.refusal_code,
      citationsOpen: false,
    }));
    const meta = chatState.items.find((item) => item.id === id);
    if (meta?.kbIds?.length) selectedKbIds.value = meta.kbIds;
    scrollToBottom(true);
  } catch (err: any) {
    toast.err(err?.message || "加载会话失败");
  }
}

function send() {
  const text = query.value.trim();
  if (!text) return;
  // 上一条回答还在流式输出：不再发起第二条。否则两条回答共用缓冲区，内容会互相混入。
  if (streaming.value) {
    toast.info("上一条回答还在生成，请等它结束或先点「停止生成」");
    return;
  }
  if (!selectedKbIds.value.length) {
    toast.info(
      auth.isAdmin
        ? "请先在输入框下方选择要检索的知识库"
        : "个人知识库尚未就绪，请刷新页面或先在知识库页上传文档",
    );
    return;
  }
  const userMessage: Message = { role: "user", content: text };
  const assistant: Message = {
    role: "assistant",
    content: "",
    citations: [],
    streaming: true,
  };
  messages.value.push(userMessage, assistant);
  // 必须拿 push 后的响应式代理再修改；直接改原始 assistant 对象不会触发视图更新，
  // 表现就是“答案在结束时整段出现”而不是逐字流式。
  const current = messages.value[messages.value.length - 1];
  query.value = "";
  streaming.value = true;
  stick.value = true;
  scrollToBottom(true);

  controller = new AbortController();
  buffer = "";
  const body: Record<string, unknown> = {
    query: text,
    kb_ids: selectedKbIds.value,
    mode: "hybrid",
    stream: true,
  };
  if (conversationId.value) body.conversation_id = conversationId.value;

  streamSse(
    `/workspaces/${auth.workspaceId}/qa/ask`,
    body,
    {
      onMeta: (meta) => {
        conversationId.value = meta.conversation_id;
        current.runId = meta.run_id;
        chatState.activeId = meta.conversation_id;
        rememberConversation({
          id: meta.conversation_id,
          title: text.slice(0, 28) + (text.length > 28 ? "…" : ""),
          kbIds: selectedKbIds.value,
          updatedAt: Date.now(),
        });
      },
      onStage: (stage) => {
        current.stage = stage?.message || stage?.stage || "";
        if (stick.value) scrollToBottom();
      },
      onDelta: (delta) => {
        buffer += delta;
        if (!raf) {
          raf = window.requestAnimationFrame(() => {
            current.content += buffer;
            buffer = "";
            raf = 0;
            if (stick.value) scrollToBottom();
          });
        }
      },
      onCitations: (items) => {
        current.citations = items;
        // 引用抽屉默认收起，不挤占正文；用户点击引用编号或“查看引用”再展开。
      },
      onDone: (done) => {
        flush(current);
        current.content = done.answer || current.content;
        current.status = done.status;
        current.answerKind = done.answer_kind;
        current.refusalCode = done.refusal_code;
        current.stage = "";
        current.streaming = false;
        streaming.value = false;
        controller = null;
        if (conversationId.value) {
          rememberConversation({
            id: conversationId.value,
            title: (messages.value.find((item) => item.role === "user")?.content || "新对话").slice(0, 28),
            kbIds: selectedKbIds.value,
            updatedAt: Date.now(),
          });
        }
        scrollToBottom();
      },
      onError: (payload) => {
        flush(current);
        current.streaming = false;
        current.status = "FAILED";
        current.content += `\n\n[生成失败] ${payload?.error?.message || "模型暂不可用"}`;
        streaming.value = false;
        controller = null;
        toast.err(payload?.error?.message || "生成失败");
      },
    },
    controller.signal,
  ).catch((err: any) => {
    flush(current);
    if (err?.name === "AbortError") return;
    current.streaming = false;
    streaming.value = false;
    controller = null;
    current.content += `\n\n[请求失败] ${err?.message || err}`;
    toast.err(err?.message || String(err));
  });
}

function flush(target?: Message) {
  if (raf) {
    window.cancelAnimationFrame(raf);
    raf = 0;
  }
  if (buffer) {
    const current = target ?? messages.value[messages.value.length - 1];
    if (current && current.role === "assistant") current.content += buffer;
    buffer = "";
  }
}

function cancelRaf() {
  if (raf) {
    window.cancelAnimationFrame(raf);
    raf = 0;
  }
}

async function stop() {
  if (!streaming.value) return;
  const current = messages.value[messages.value.length - 1];
  if (current?.runId) {
    try {
      await api.cancelRun(auth.workspaceId, current.runId);
    } catch {
      /* ignore */
    }
  }
  controller?.abort();
  controller = null;
  flush();
  if (current) {
    current.streaming = false;
    current.stopped = true;
    current.status = current.status || "CANCELLED";
  }
  streaming.value = false;
}

function scrollToBottom(force = false) {
  nextTick(() => {
    const box = scrollBox.value;
    if (!box) return;
    if (force || stick.value) box.scrollTop = box.scrollHeight;
  });
}

function onScroll() {
  const box = scrollBox.value;
  if (!box) return;
  stick.value = box.scrollHeight - box.scrollTop - box.clientHeight < 80;
}

function useSuggestion(text: string) {
  query.value = text;
}

function escapeHtml(value: string) {
  return value
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderAnswer(value: string) {
  return escapeHtml(value)
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\[(\d{1,2})\]/g, '<span class="cite" data-cite="$1">[$1]</span>')
    .replace(/\n/g, "<br>");
}

function onAnswerClick(event: MouseEvent) {
  const target = event.target as HTMLElement;
  const cite = target.closest("[data-cite]") as HTMLElement | null;
  if (!cite) return;
  const rank = Number(cite.dataset.cite);
  const box = target.closest("[data-message-index]") as HTMLElement | null;
  const index = Number(box?.dataset.messageIndex ?? -1);
  const message = messages.value[index];
  const citation = message?.citations?.find((c) => c.rank === rank);
  if (citation) openCitation(citation);
}

function toggleCitations(message: Message) {
  message.citationsOpen = !message.citationsOpen;
}

function refusalText(code?: string) {
  if (code === "NO_EVIDENCE") return "未检索到可用证据：请检查知识库是否已入库，或补充相关文档。";
  if (code === "INSUFFICIENT_EVIDENCE")
    return "检索到的内容相关度不足：请补充文档，或把问题描述得更具体。";
  if (code === "NO_CITATION") return "模型回答未标注任何可核验的引用，已按拒答处理。";
  if (code === "CITATIONS_INVALID") return "模型标注的引用均未通过服务端核验，已按拒答处理。";
  return "";
}

function openCitation(citation: Citation) {
  activeCitation.value = citation;
  sourceOpen.value = true;
  loadExcerpt(citation);
}

async function loadExcerpt(citation: Citation) {
  excerptLoading.value = true;
  excerpt.value = null;
  try {
    excerpt.value = await api.excerpt(auth.workspaceId, citation.ref, citation.quote_hash);
  } catch (err: any) {
    excerpt.value = { error: err?.message || "引用已失效或无权访问" };
  } finally {
    excerptLoading.value = false;
  }
}

function locatorText(locator: any) {
  if (!locator) return "原文";
  if (locator.kind === "PDF_PAGE") return `PDF 第 ${locator.page_no} 页`;
  if (locator.kind === "TEXT_LINES") return `第 ${locator.line_start}–${locator.line_end} 行`;
  if (locator.kind === "SECTION") return (locator.section_path || []).join(" / ") || "章节";
  return locator.kind || "原文";
}

function onUploaded() {
  loadKbs();
}
</script>

<template>
  <div class="chat-wrap">
    <div class="chat-main">
      <div ref="scrollBox" class="chat-scroll" @scroll="onScroll">
        <div v-if="!messages.length" class="welcome">
          <h1>你好，欢迎使用 PyKnora</h1>
          <p>基于授权知识库的可信检索增强问答，每条结论均可溯源核验。</p>
          <div class="suggestions">
            <button
              v-for="item in suggestions"
              :key="item.title"
              class="suggestion"
              @click="useSuggestion(item.text)"
            >
              <b><Icon :name="item.icon" :size="15" />{{ item.title }}</b>
              <span>{{ item.text }}</span>
            </button>
          </div>
        </div>

        <div v-else class="messages">
          <template v-for="(message, index) in messages" :key="index">
            <div v-if="message.role === 'user'" class="msg-user">{{ message.content }}</div>
            <div v-else class="msg-ai">
              <div class="ai-avatar">
                <img src="/logo-icon.png" alt="PyKnora" class="ai-avatar-logo" />
              </div>
              <div class="ai-body">
                <div v-if="message.streaming && message.stage" class="verify-line">
                  <span class="spin"></span> {{ message.stage }}
                </div>
                <div v-if="message.citations?.length" class="verify-line">
                  <Icon name="check" :size="12" />
                  已核验 {{ message.citations.length }} 处授权证据
                  <span v-if="message.answerKind" style="opacity: 0.75">· {{ message.answerKind }}</span>
                </div>
                <div
                  class="answer-text"
                  :data-message-index="index"
                  :class="{ 'stream-cursor': message.streaming }"
                  v-html="renderAnswer(message.content || (message.streaming ? '' : '（无内容）'))"
                  @click="onAnswerClick"
                ></div>
                <div
                  v-if="['REFUSAL', 'NONE'].includes(message.answerKind || '') && message.refusalCode"
                  class="badge warn"
                  style="margin-top: 8px; display: block; line-height: 1.6"
                >
                  {{ refusalText(message.refusalCode) }}
                </div>
                <div v-if="message.stopped" class="hint" style="margin-top: 8px">已停止生成</div>
                <button
                  v-if="message.citations?.length"
                  class="btn ghost sm"
                  style="margin-top: 8px"
                  @click="toggleCitations(message)"
                >
                  <Icon name="doc" :size="12" />
                  {{ message.citationsOpen ? "收起引用" : `查看引用 (${message.citations.length})` }}
                </button>
                <div v-if="message.citationsOpen && message.citations?.length" class="cite-cards">
                  <button
                    v-for="citation in message.citations"
                    :key="citation.rank"
                    class="cite-card"
                    @click="openCitation(citation)"
                  >
                    <b>[{{ citation.rank }}]</b>
                    <span style="overflow: hidden; text-overflow: ellipsis; white-space: nowrap">
                      {{ citation.title }}
                    </span>
                    <span class="faint">{{ locatorText(citation.locator) }}</span>
                  </button>
                </div>
                <div v-if="message.streaming" class="stream-actions">
                  <button class="btn ghost sm" @click="stop">
                    <Icon name="stop" :size="12" /> 停止生成
                  </button>
                </div>
              </div>
            </div>
          </template>
        </div>
      </div>

      <div class="composer-shell">
        <div class="composer">
          <textarea
            v-model="query"
            rows="1"
            placeholder="向 PyKnora 提问，仅在已选授权知识库内检索…"
            @keydown.enter.exact.prevent="send"
          ></textarea>
          <div class="composer-bar">
            <button class="btn ghost sm" type="button" @click="uploadOpen = true">
              <Icon name="upload" :size="13" /> 上传文档
            </button>
            <div class="composer-kbs">
              <template v-if="auth.isAdmin">
                <button
                  v-for="kb in kbs"
                  :key="kb.kb_id"
                  class="chip"
                  :class="{ on: selectedKbIds.includes(kb.kb_id) }"
                  type="button"
                  :title="kb.owner_display_name ? `归属：${kb.owner_display_name}` : kb.name"
                  @click="toggleKb(kb.kb_id)"
                >
                  <span class="chip-dot"></span>
                  {{ kb.name }}
                </button>
                <span v-if="!kbs.length" class="hint">工作区还没有用户知识库</span>
              </template>
              <template v-else>
                <span
                  class="chip on"
                  :title="kbs[0]?.name || '个人知识库'"
                  style="cursor: default"
                >
                  <span class="chip-dot"></span>
                  我的知识库{{ kbs[0]?.name ? ` · ${kbs[0].name}` : "" }}
                </span>
              </template>
            </div>
            <button class="send" :disabled="streaming || !query.trim()" aria-label="发送" @click="send">
              <Icon :name="streaming ? 'stop' : 'send'" :size="16" />
            </button>
          </div>
        </div>
        <p class="hint" style="text-align: center; margin: 8px 0 0">
          回答仅基于所选知识库中的授权证据；引用可点击核验原文。
        </p>
      </div>
    </div>

    <aside v-if="sourceOpen" class="source-panel">
      <div class="source-head">
        <div>
          <div style="font-size: 13px; font-weight: 650">原文溯源预览</div>
          <div class="badge ok" style="margin-top: 4px">
            <Icon name="check" :size="11" /> 实时二次鉴权通过
          </div>
        </div>
        <button class="btn icon ghost" @click="sourceOpen = false">✕</button>
      </div>
      <div class="source-body">
        <div v-if="excerptLoading" class="row"><span class="spin"></span> 正在读取原文…</div>
        <div v-else-if="excerpt?.error" class="badge danger">{{ excerpt.error }}</div>
        <template v-else-if="excerpt">
          <div class="source-doc">
            {{ excerpt.title || activeCitation?.title }} ·
            {{ locatorText(excerpt.locator || activeCitation?.locator) }}
          </div>
          <div style="font-weight: 650; font-size: 15px">
            引用 [{{ activeCitation?.rank }}] 原文摘录
          </div>
          <div class="source-quote">{{ excerpt.text || "（原文为空）" }}</div>
          <p class="hint" style="margin-top: 12px">
            引用编号 [{{ activeCitation?.rank }}] · 哈希
            <span class="mono">{{ (excerpt.quote_hash || activeCitation?.quote_hash || "").slice(0, 12) }}…</span>
          </p>
        </template>
      </div>
    </aside>

    <UploadModal v-model="uploadOpen" :kbs="kbs" @done="onUploaded" />
  </div>
</template>
