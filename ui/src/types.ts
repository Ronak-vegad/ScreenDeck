export type Mode = "fullscreen" | "left-half" | "right-half" | "centered";

export interface Monitor {
  stable_key: string;
  device_name: string;
  description: string;
  x: number;
  y: number;
  width: number;
  height: number;
  scale_factor: number | null;
  is_primary: boolean;
  work_area: { left: number; top: number; right: number; bottom: number };
  role: string;
}

export interface AppEntry {
  id: string;
  name: string;
  kind: "executable" | "url" | "shell";
  target: string;
  icon: string | null;
  order: number;
  window_class: string | null;
  process_name: string | null;
}

export interface SceneItem {
  app_id: string;
  monitor: string;
  mode: Mode;
}

export interface Scene {
  id: string;
  name: string;
  items: SceneItem[];
}

export interface WindowEntry {
  id: string;
  hwnd: number;
  owner_pid: number;
  process_name: string | null;
  title: string;
  window_class: string;
  monitor_key: string | null;
  rect?: { left: number; top: number; right: number; bottom: number } | null;
}

export interface StateUpdate {
  type: "state";
  monitors: Monitor[];
  windows: WindowEntry[];
}