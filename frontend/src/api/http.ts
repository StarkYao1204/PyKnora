const BASE = "/api/v1";

let csrfToken = "";

export class ApiError extends Error {
  status: number;
  code: string;
  details: unknown;
  constructor(status: number, code: string, message: string, details: unknown = null) {
    super(message);
    this.status = status;
    this.code = code;
    this.details = details;
  }
}

export function setCsrf(token: string) {
  csrfToken = token || "";
}

export function envelope<T>(payload: any): T {
  if (payload && typeof payload === "object" && "data" in payload && "request_id" in payload) {
    return payload.data as T;
  }
  return payload as T;
}

function errorFrom(status: number, payload: any): ApiError {
  const err = payload?.error;
  return new ApiError(
    status,
    err?.code || `HTTP_${status}`,
    err?.message || `请求失败（HTTP ${status}）`,
    err?.details ?? null,
  );
}

type Options = {
  method?: string;
  body?: unknown;
  headers?: Record<string, string>;
  retryCsrf?: boolean;
};

export async function requestRaw(path: string, options: Options = {}): Promise<Response> {
  const method = (options.method || "GET").toUpperCase();
  const headers: Record<string, string> = { ...(options.headers || {}) };
  if (options.body !== undefined) headers["Content-Type"] = "application/json";
  if (csrfToken && method !== "GET" && method !== "HEAD") {
    headers["X-CSRF-Token"] = csrfToken;
  }
  const response = await fetch(`${BASE}${path}`, {
    method,
    credentials: "include",
    headers,
    body: options.body !== undefined ? JSON.stringify(options.body) : undefined,
  });
  if (!response.ok) {
    let payload: any = null;
    try {
      payload = await response.json();
    } catch {
      /* ignore */
    }
    const error = errorFrom(response.status, payload);
    if (
      error.code === "CSRF_INVALID" &&
      options.retryCsrf !== false &&
      method !== "GET" &&
      method !== "HEAD"
    ) {
      await refreshCsrf();
      return requestRaw(path, { ...options, retryCsrf: false });
    }
    throw error;
  }
  return response;
}

export async function request<T = any>(path: string, options: Options = {}): Promise<T> {
  const response = await requestRaw(path, options);
  if (response.status === 204) return undefined as T;
  const text = await response.text();
  if (!text) return undefined as T;
  return JSON.parse(text) as T;
}

export async function data<T = any>(path: string, options: Options = {}): Promise<T> {
  return envelope<T>(await request(path, options));
}

export async function refreshCsrf(): Promise<string> {
  const response = await request("/auth/csrf");
  const token = response?.data?.csrf_token || response?.csrf_token || "";
  setCsrf(token);
  return token;
}

export async function uploadFile<T = any>(path: string, form: FormData): Promise<T> {
  const headers: Record<string, string> = {};
  if (csrfToken) headers["X-CSRF-Token"] = csrfToken;
  const response = await fetch(`${BASE}${path}`, {
    method: "POST",
    credentials: "include",
    headers,
    body: form,
  });
  if (!response.ok) {
    let payload: any = null;
    try {
      payload = await response.json();
    } catch {
      /* ignore */
    }
    const error = errorFrom(response.status, payload);
    if (error.code === "CSRF_INVALID") {
      await refreshCsrf();
      headers["X-CSRF-Token"] = csrfToken;
      const retry = await fetch(`${BASE}${path}`, {
        method: "POST",
        credentials: "include",
        headers,
        body: form,
      });
      if (retry.ok) return (await retry.json()) as T;
      throw errorFrom(retry.status, await retry.json().catch(() => null));
    }
    throw error;
  }
  return (await response.json()) as T;
}

export type SseHandlers = {
  onMeta?: (data: any) => void;
  onStage?: (data: any) => void;
  onDelta?: (text: string) => void;
  onCitations?: (items: any[]) => void;
  onDone?: (data: any) => void;
  onError?: (data: any) => void;
};

export async function streamSse(
  path: string,
  body: unknown,
  handlers: SseHandlers,
  signal?: AbortSignal,
): Promise<void> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (csrfToken) headers["X-CSRF-Token"] = csrfToken;
  const response = await fetch(`${BASE}${path}`, {
    method: "POST",
    credentials: "include",
    headers,
    body: JSON.stringify(body),
    signal,
  });
  if (!response.ok) {
    let payload: any = null;
    try {
      payload = await response.json();
    } catch {
      /* ignore */
    }
    throw errorFrom(response.status, payload);
  }
  if (!response.body) throw new Error("当前浏览器不支持流式响应");
  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let index = buffer.indexOf("\n\n");
    while (index >= 0) {
      const frame = buffer.slice(0, index);
      buffer = buffer.slice(index + 2);
      handleFrame(frame, handlers);
      index = buffer.indexOf("\n\n");
    }
  }
  if (buffer.trim()) handleFrame(buffer, handlers);
}

function handleFrame(frame: string, handlers: SseHandlers) {
  let event = "message";
  let dataText = "";
  for (const line of frame.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim();
    else if (line.startsWith("data:")) dataText += line.slice(5).trim();
  }
  if (!dataText) return;
  let data: any = null;
  try {
    data = JSON.parse(dataText);
  } catch {
    return;
  }
  if (event === "meta") handlers.onMeta?.(data);
  else if (event === "stage") handlers.onStage?.(data);
  else if (event === "delta") handlers.onDelta?.(String(data.text || ""));
  else if (event === "citations") handlers.onCitations?.(data.items || []);
  else if (event === "done") handlers.onDone?.(data);
  else if (event === "error") handlers.onError?.(data);
}
