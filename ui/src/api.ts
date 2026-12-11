import type { AppEntry, Monitor, Scene, WindowEntry } from "./types";

const TOKEN_KEY = "screendeck-device-token";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY);
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  const token = getToken();
  const headers = new Headers(init.headers);
  headers.set("Content-Type", "application/json");
  if (token) headers.set("Authorization", `Bearer ${token}`);
  const response = await fetch(path, { ...init, headers });
  if (!response.ok) {
    const body = (await response.json().catch(() => ({}))) as { detail?: string };
    if (response.status === 401) clearToken();
    throw new Error(body.detail || `Request failed (${response.status})`);
  }
  return (await response.json()) as T;
}

export const api = {
  monitors: () => request<Monitor[]>("/api/monitors"),
  apps: () => request<AppEntry[]>("/api/apps"),
  scenes: () => request<Scene[]>("/api/scenes"),
  windows: () => request<WindowEntry[]>("/api/windows"),
  updateApp: (id: string, patch: { name?: string; icon?: string | null; order?: number }) =>
    request<AppEntry>(`/api/apps/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(patch) }),
  launch: (app_id: string, monitor: string, mode = "fullscreen") =>
    request<{ success: boolean; message: string }>("/api/launch", {
      method: "POST",
      body: JSON.stringify({ app_id, monitor, mode }),
    }),
  moveWindow: (id: string, monitor: string) =>
    request<{ success: boolean; message: string }>(`/api/windows/${encodeURIComponent(id)}/move`, {
      method: "POST",
      body: JSON.stringify({ monitor }),
    }),
  closeWindow: (id: string) =>
    request<{ success: boolean; message: string }>(`/api/windows/${encodeURIComponent(id)}/close`, { method: "POST" }),
  minimizeWindow: (id: string) =>
    request<{ success: boolean; message: string }>(`/api/windows/${encodeURIComponent(id)}/minimize`, { method: "POST" }),
  maximizeWindow: (id: string) =>
    request<{ success: boolean; message: string }>(`/api/windows/${encodeURIComponent(id)}/maximize`, { method: "POST" }),
  swapMonitors: (first_monitor: string, second_monitor: string) =>
    request<{ success: boolean; message: string }>("/api/windows/swap-monitors", {
      method: "POST",
      body: JSON.stringify({ first_monitor, second_monitor }),
    }),
  runScene: (id: string) =>
    request<{
      scene_id: string;
      needs_remap?: boolean;
      missing_monitors?: string[];
      results: Array<{ success: boolean; error?: string; message?: string }>;
    }>(`/api/scenes/${encodeURIComponent(id)}/run`, { method: "POST" }),
  remapScene: (id: string, mapping: Record<string, string>) =>
    request<Scene>(`/api/scenes/${encodeURIComponent(id)}/remap`, {
      method: "POST",
      body: JSON.stringify({ mapping }),
    }),
  saveScene: (scene: Omit<Scene, "id"> & { id?: string }) => {
    const method = scene.id ? "PUT" : "POST";
    const path = scene.id ? `/api/scenes/${encodeURIComponent(scene.id)}` : "/api/scenes";
    return request<Scene>(path, { method, body: JSON.stringify({ ...scene, id: scene.id ?? crypto.randomUUID().replaceAll("-", "") }) });
  },
  deleteScene: (id: string) =>
    request<{ success: boolean; message: string }>(`/api/scenes/${encodeURIComponent(id)}`, { method: "DELETE" }),
  pair: (code: string, device_name?: string) =>
    request<{ device_id: string; token: string }>("/api/pair", {
      method: "POST",
      body: JSON.stringify({ code, ...(device_name ? { device_name } : {}) }),
    }),
};

export function websocketUrl(): string {
  const protocol = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${protocol}//${window.location.host}/ws`;
}

export { request };