import { reactive } from "vue";
import { api } from "../api";
import { setCsrf } from "../api/http";

const WS_KEY = "pyknora.workspace";

type User = { user_id: string; username: string; display_name: string } | null;

export const auth = reactive({
  user: null as User,
  workspaces: [] as any[],
  workspaceId: "",
  role: "",
  ready: false,
  busy: false,
  get isAdmin() {
    return this.role === "WORKSPACE_ADMIN";
  },
  get workspace() {
    return this.workspaces.find((item) => item.workspace_id === this.workspaceId) || null;
  },
  get displayName() {
    return this.user?.display_name || this.user?.username || "";
  },
});

function applyWorkspace(workspaceId?: string) {
  const saved = workspaceId || localStorage.getItem(WS_KEY) || "";
  const target = auth.workspaces.find((item) => item.workspace_id === saved) || auth.workspaces[0];
  auth.workspaceId = target?.workspace_id || "";
  auth.role = target?.role || "";
  if (auth.workspaceId) localStorage.setItem(WS_KEY, auth.workspaceId);
}

export async function loadWorkspaces() {
  const page = await api.workspaces();
  auth.workspaces = page?.items || [];
  applyWorkspace();
}

export async function bootstrap() {
  try {
    const me = await api.me();
    auth.user = me;
    await loadWorkspaces();
    await api.ensureCsrf();
  } catch {
    auth.user = null;
    auth.workspaces = [];
    auth.workspaceId = "";
    auth.role = "";
  } finally {
    auth.ready = true;
  }
}

export async function login(username: string, password: string) {
  auth.busy = true;
  try {
    const payload = await api.login(username, password);
    auth.user = payload.user;
    await loadWorkspaces();
  } finally {
    auth.busy = false;
  }
}

export async function registerAdmin(body: Record<string, unknown>) {
  auth.busy = true;
  try {
    const payload = await api.registerAdmin(body);
    auth.user = payload.user;
    await loadWorkspaces();
  } finally {
    auth.busy = false;
  }
}

export async function logout() {
  try {
    await api.logout();
  } catch {
    /* ignore */
  }
  setCsrf("");
  auth.user = null;
  auth.workspaces = [];
  auth.workspaceId = "";
  auth.role = "";
}
