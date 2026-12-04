import { data, request, uploadFile, refreshCsrf, setCsrf } from "./http";

const ws = (id: string) => `/workspaces/${id}`;

export const api = {
  /* auth */
  async login(username: string, password: string) {
    const result = await request<any>("/auth/login", { method: "POST", body: { username, password } });
    const payload = result.data || result;
    setCsrf(payload.csrf_token || "");
    return payload;
  },
  register(body: Record<string, unknown>) {
    return data("/auth/register", { method: "POST", body });
  },
  async registerAdmin(body: Record<string, unknown>) {
    const result = await request<any>("/auth/register-admin", { method: "POST", body });
    const payload = result.data || result;
    setCsrf(payload.csrf_token || "");
    return payload;
  },
  logout() {
    return request("/auth/logout", { method: "POST" });
  },
  me() {
    return data<any>("/auth/me");
  },
  changePassword(body: Record<string, unknown>) {
    return data("/auth/change-password", { method: "POST", body });
  },
  ensureCsrf: refreshCsrf,

  /* workspaces & members */
  workspaces() {
    return data<any>("/workspaces?limit=50");
  },
  members(workspaceId: string) {
    return data<any>(`${ws(workspaceId)}/members?limit=50`);
  },
  createUser(workspaceId: string, body: Record<string, unknown>) {
    return data(`${ws(workspaceId)}/members/create-user`, { method: "POST", body });
  },
  patchMember(workspaceId: string, userId: string, role: string) {
    return data(`${ws(workspaceId)}/members/${userId}`, { method: "PATCH", body: { role } });
  },
  setMemberAccess(workspaceId: string, userId: string, enabled: boolean) {
    return data(`${ws(workspaceId)}/members/${userId}/access`, { method: "PUT", body: { enabled } });
  },
  resetMemberPassword(workspaceId: string, userId: string, newPassword: string) {
    return data(`${ws(workspaceId)}/members/${userId}/reset-password`, {
      method: "POST",
      body: { new_password: newPassword },
    });
  },
  removeMember(workspaceId: string, userId: string) {
    return data(`${ws(workspaceId)}/members/${userId}`, { method: "DELETE" });
  },
  registrations(workspaceId: string) {
    return data<any>(`${ws(workspaceId)}/registrations`);
  },
  approveRegistration(workspaceId: string, userId: string) {
    return data(`${ws(workspaceId)}/registrations/${userId}/approve`, { method: "POST" });
  },
  rejectRegistration(workspaceId: string, userId: string, reason: string) {
    return data(`${ws(workspaceId)}/registrations/${userId}/reject`, {
      method: "POST",
      body: { reason },
    });
  },

  /* knowledge */
  kbs(workspaceId: string) {
    return request<any[]>(`${ws(workspaceId)}/knowledge-bases`);
  },
  ensurePersonalKb(workspaceId: string) {
    return request<any>(`${ws(workspaceId)}/knowledge-bases/personal`, { method: "POST" });
  },
  createKb(workspaceId: string, body: Record<string, unknown>) {
    return request(`${ws(workspaceId)}/knowledge-bases`, { method: "POST", body });
  },
  updateKb(workspaceId: string, kbId: string, body: Record<string, unknown>) {
    return request(`${ws(workspaceId)}/knowledge-bases/${kbId}`, { method: "PATCH", body });
  },
  deleteKb(workspaceId: string, kbId: string, confirm: boolean) {
    return request(`${ws(workspaceId)}/knowledge-bases/${kbId}?confirm=${confirm}`, {
      method: "DELETE",
    });
  },
  documents(workspaceId: string, kbId: string) {
    return request<any[]>(`${ws(workspaceId)}/knowledge-bases/${kbId}/documents`);
  },
  deleteDocument(workspaceId: string, kbId: string, documentId: string) {
    return request(`${ws(workspaceId)}/knowledge-bases/${kbId}/documents/${documentId}`, {
      method: "DELETE",
    });
  },
  versions(workspaceId: string, kbId: string, documentId: string) {
    return request<any[]>(
      `${ws(workspaceId)}/knowledge-bases/${kbId}/documents/${documentId}/versions`,
    );
  },

  /* ingestion */
  upload(workspaceId: string, kbId: string, file: File, documentId?: string) {
    const form = new FormData();
    form.append("file", file);
    if (documentId) form.append("document_id", documentId);
    return uploadFile<any>(`${ws(workspaceId)}/knowledge-bases/${kbId}/documents/upload`, form);
  },
  uploadPersonal(workspaceId: string, file: File) {
    const form = new FormData();
    form.append("file", file);
    return uploadFile<any>(`${ws(workspaceId)}/documents/upload`, form);
  },
  job(workspaceId: string, jobId: string) {
    return request<any>(`${ws(workspaceId)}/ingestion-jobs/${jobId}`);
  },

  /* retrieval */
  search(workspaceId: string, body: Record<string, unknown>) {
    return request<any>(`${ws(workspaceId)}/retrieval/search`, { method: "POST", body });
  },
  retrievalSettings(workspaceId: string) {
    return request<any>(`${ws(workspaceId)}/retrieval/settings`);
  },
  saveRetrievalSettings(workspaceId: string, body: Record<string, unknown>) {
    return request(`${ws(workspaceId)}/retrieval/settings`, { method: "PUT", body });
  },
  startIndexRebuild(workspaceId: string, body: Record<string, unknown>) {
    return request<any>(`${ws(workspaceId)}/retrieval/index-rebuilds`, { method: "POST", body });
  },
  indexRebuild(workspaceId: string, planId: string) {
    return request<any>(`${ws(workspaceId)}/retrieval/index-rebuilds/${planId}`);
  },
  generations(workspaceId: string, kbId: string) {
    return request<any[]>(`${ws(workspaceId)}/retrieval/knowledge-bases/${kbId}/generations`);
  },
  initG1(workspaceId: string, kbId: string) {
    return request(`${ws(workspaceId)}/retrieval/knowledge-bases/${kbId}/generations/init-g1`, {
      method: "POST",
    });
  },
  buildGeneration(workspaceId: string, kbId: string, fingerprint: Record<string, unknown>) {
    return request(`${ws(workspaceId)}/retrieval/knowledge-bases/${kbId}/generations/build`, {
      method: "POST",
      body: fingerprint,
    });
  },
  validateGeneration(workspaceId: string, generationId: string) {
    return request(`${ws(workspaceId)}/retrieval/generations/${generationId}/validate`, {
      method: "POST",
    });
  },
  activateGeneration(workspaceId: string, generationId: string) {
    return request(`${ws(workspaceId)}/retrieval/generations/${generationId}/activate`, {
      method: "POST",
    });
  },
  rollbackGeneration(workspaceId: string, generationId: string, reason: string) {
    return request(`${ws(workspaceId)}/retrieval/generations/${generationId}/rollback`, {
      method: "POST",
      body: { reason },
    });
  },
  startMigration(workspaceId: string, kbId: string, toConfigId: string) {
    return request(`${ws(workspaceId)}/retrieval/knowledge-bases/${kbId}/embedding-migrations`, {
      method: "POST",
      body: { to_config_id: toConfigId },
    });
  },
  migration(workspaceId: string, planId: string) {
    return request(`${ws(workspaceId)}/retrieval/embedding-migrations/${planId}`);
  },
  excerpt(workspaceId: string, ref: unknown, quoteHash?: string) {
    const query = quoteHash ? `?quote_hash=${encodeURIComponent(quoteHash)}` : "";
    return request(`${ws(workspaceId)}/retrieval/excerpts${query}`, { method: "POST", body: ref });
  },

  /* models */
  modelSlots(workspaceId: string) {
    return data(`${ws(workspaceId)}/model-configs`);
  },
  modelConfigs(workspaceId: string, type: string) {
    return data<any>(`${ws(workspaceId)}/model-configs/${type}/versions?limit=50`);
  },
  createModelConfig(workspaceId: string, type: string, body: Record<string, unknown>) {
    return data(`${ws(workspaceId)}/model-configs/${type}/versions`, { method: "POST", body });
  },
  probeModel(workspaceId: string, type: string, id: string) {
    return data(`${ws(workspaceId)}/model-configs/${type}/versions/${id}/probe`, { method: "POST" });
  },
  activateModel(workspaceId: string, type: string, id: string) {
    return data(`${ws(workspaceId)}/model-configs/${type}/versions/${id}/activation`, {
      method: "POST",
    });
  },
  deleteModelConfig(workspaceId: string, type: string, id: string) {
    return data(`${ws(workspaceId)}/model-configs/${type}/versions/${id}`, { method: "DELETE" });
  },
  switchChat(workspaceId: string, id: string) {
    return data(`${ws(workspaceId)}/model-configs/CHAT/switch/${id}`, { method: "POST" });
  },
  readiness(workspaceId: string) {
    return data(`${ws(workspaceId)}/model-configs/readiness`);
  },
  effectiveModels(workspaceId: string) {
    return data<any>(`${ws(workspaceId)}/model-configs/effective`);
  },
  switchEmbedding(workspaceId: string, configId: string, kbId: string, settings?: unknown) {
    return data(`${ws(workspaceId)}/model-configs/EMBEDDING/${configId}/switch`, {
      method: "POST",
      body: { kb_id: kbId, settings: settings ?? null },
    });
  },

  /* qa */
  conversations(workspaceId: string, limit = 30) {
    return request<any>(`${ws(workspaceId)}/qa/conversations?limit=${limit}`);
  },
  renameConversation(workspaceId: string, conversationId: string, title: string) {
    return request(`${ws(workspaceId)}/qa/conversations/${conversationId}`, {
      method: "PATCH",
      body: { title },
    });
  },
  deleteConversation(workspaceId: string, conversationId: string) {
    return request(`${ws(workspaceId)}/qa/conversations/${conversationId}`, { method: "DELETE" });
  },
  messages(workspaceId: string, conversationId: string, before?: string) {
    const query = before ? `?before=${encodeURIComponent(before)}` : "";
    return request<any>(`${ws(workspaceId)}/qa/conversations/${conversationId}/messages${query}`);
  },
  cancelRun(workspaceId: string, runId: string) {
    return request(`${ws(workspaceId)}/qa/runs/${runId}/cancel`, { method: "POST" });
  },

  /* runtime */
  auditEvents(workspaceId: string, params: Record<string, string | undefined>) {
    const query = Object.entries(params)
      .filter(([, value]) => value)
      .map(([key, value]) => `${key}=${encodeURIComponent(String(value))}`)
      .join("&");
    return data<any>(`${ws(workspaceId)}/audit-events?${query}`);
  },
  run(workspaceId: string, runId: string) {
    return data<any>(`${ws(workspaceId)}/runs/${runId}`);
  },

  health() {
    return request<any>("/health/live");
  },
};
