import { reactive } from "vue";
import { api } from "../api";

export type ConversationMeta = {
  id: string;
  title: string;
  kbIds: string[];
  updatedAt: number;
};

export const chatState = reactive({
  items: [] as ConversationMeta[],
  activeId: "",
  key: "",
});

/** 从服务端加载会话列表（最近更新时间倒序）；不再依赖 localStorage。 */
export async function refreshConversations(workspaceId: string) {
  chatState.key = workspaceId;
  try {
    const page = await api.conversations(workspaceId);
    const items = (page?.items || []).map((row: any) => ({
      id: row.conversation_id,
      title: row.title || "新会话",
      kbIds: row.kb_ids || [],
      updatedAt: new Date(row.updated_at).getTime(),
    }));
    chatState.items = items;
  } catch {
    chatState.items = [];
  }
}

export function rememberConversation(meta: ConversationMeta) {
  const index = chatState.items.findIndex((item) => item.id === meta.id);
  if (index >= 0) chatState.items[index] = { ...chatState.items[index], ...meta };
  else chatState.items.unshift(meta);
  chatState.items.sort((a, b) => b.updatedAt - a.updatedAt);
  chatState.items = chatState.items.slice(0, 50);
}

export function forgetConversation(id: string) {
  chatState.items = chatState.items.filter((item) => item.id !== id);
  if (chatState.activeId === id) chatState.activeId = "";
}

// 兼容旧调用：不再读写 localStorage，只清理当前激活会话。
export function loadHistory(key: string) {
  chatState.key = key;
  chatState.activeId = "";
}
