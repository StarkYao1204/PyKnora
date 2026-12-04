import { reactive } from "vue";

export type ConversationMeta = {
  id: string;
  title: string;
  kbIds: string[];
  updatedAt: number;
};

const PREFIX = "pyknora.chat.";
export const chatState = reactive({
  items: [] as ConversationMeta[],
  activeId: "",
  key: "",
});

function storageKey() {
  return chatState.key ? `${PREFIX}${chatState.key}` : "";
}

export function loadHistory(key: string) {
  chatState.key = key;
  chatState.activeId = "";
  try {
    const raw = localStorage.getItem(storageKey());
    chatState.items = raw ? JSON.parse(raw) : [];
  } catch {
    chatState.items = [];
  }
}

export function rememberConversation(meta: ConversationMeta) {
  const index = chatState.items.findIndex((item) => item.id === meta.id);
  if (index >= 0) chatState.items[index] = { ...chatState.items[index], ...meta };
  else chatState.items.unshift(meta);
  chatState.items.sort((a, b) => b.updatedAt - a.updatedAt);
  chatState.items = chatState.items.slice(0, 30);
  persist();
}

function persist() {
  if (!storageKey()) return;
  localStorage.setItem(storageKey(), JSON.stringify(chatState.items));
}
