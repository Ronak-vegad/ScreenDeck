import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  AlertTriangle,
  AppWindow,
  ArrowLeftRight,
  Check,
  ChevronDown,
  CircleHelp,
  Code2,
  FileText,
  FolderOpen,
  Gamepad2,
  Globe2,
  Laptop,
  LayoutGrid,
  Maximize2,
  Minus,
  Monitor as MonitorIcon,
  MonitorPlay,
  MoreHorizontal,
  MoveRight,
  Pencil,
  Plus,
  Power,
  RefreshCw,
  Settings,
  Settings2,
  Smartphone,
  Sparkles,
  Terminal,
  Trash2,
  X,
} from "lucide-react";
import { api, clearToken, getToken, setToken, websocketUrl } from "./api";
import type { AppEntry, Mode, Monitor, Scene, StateUpdate, WindowEntry } from "./types";

type Tab = "home" | "scenes" | "live" | "settings";
type Toast = { id: number; text: string; kind: "ok" | "error" };
interface BeforeInstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

const MODES: Array<{ value: Mode; label: string }> = [
  { value: "fullscreen", label: "Fullscreen" },
  { value: "left-half", label: "Left Half" },
  { value: "right-half", label: "Right Half" },
  { value: "centered", label: "Centered" },
];

const ICON_PRESETS = [
  { key: "", label: "Auto" },
  { key: "code", label: "Code" },
  { key: "terminal", label: "Terminal" },
  { key: "folder", label: "Folder" },
  { key: "globe", label: "Web" },
  { key: "app", label: "Window" },
];

function isImageUrl(icon: string | null): boolean {
  return Boolean(icon && /^(https?:\/\/|data:|\/)/i.test(icon));
}

function iconFor(app: AppEntry) {
  if (isImageUrl(app.icon)) return <img src={app.icon!} alt="" />;
  const key = (app.icon || "").toLowerCase();
  const name = `${app.id} ${app.name} ${app.target}`.toLowerCase();
  if (key === "code" || name.includes("cursor") || name.includes("antigravity") || name.includes("vscode")) return <Code2 />;
  if (key === "terminal" || name.includes("terminal") || name.includes("powershell")) return <Terminal />;
  if (key === "folder" || name.includes("folder") || name.includes("drive") || name.includes("explorer")) return <FolderOpen />;
  if (key === "globe" || name.includes("chrome") || app.kind === "url") return <Globe2 />;
  if (name.includes("valorant") || name.includes("riot")) return <Gamepad2 />;
  if (name.includes("vantage") || name.includes("lenovo")) return <Laptop />;
  if (name.includes("settings") || name.includes("ms-settings")) return <Settings />;
  if (name.includes("notepad")) return <FileText />;
  if (key === "app") return <AppWindow />;
  return <AppWindow />;
}

function toneFor(app: AppEntry): string {
  const key = (app.icon || "").toLowerCase();
  const name = `${app.id} ${app.name} ${app.target}`.toLowerCase();
  if (name.includes("valorant") || name.includes("riot")) return "tone-game";
  if (key === "folder" || name.includes("folder") || name.includes("drive")) return "tone-folder";
  if (key === "globe" || name.includes("chrome") || app.kind === "url") return "tone-web";
  if (key === "code" || key === "terminal" || name.includes("cursor") || name.includes("antigravity")) return "tone-code";
  if (name.includes("vantage") || name.includes("settings")) return "tone-system";
  return "tone-default";
}

function App() {
  const initialParams = useMemo(() => new URLSearchParams(window.location.search), []);
  const [tab, setTab] = useState<Tab>("home");
  const [monitors, setMonitors] = useState<Monitor[]>([]);
  const [apps, setApps] = useState<AppEntry[]>([]);
  const [scenes, setScenes] = useState<Scene[]>([]);
  const [windows, setWindows] = useState<WindowEntry[]>([]);
  const [connected, setConnected] = useState(false);
  const [loading, setLoading] = useState(true);
  const [selectedApp, setSelectedApp] = useState<string | null>(null);
  const [launchMode, setLaunchMode] = useState<Mode>("fullscreen");
  const [launching, setLaunching] = useState<string | null>(null);
  const [toasts, setToasts] = useState<Toast[]>([]);
  const [pairCode, setPairCode] = useState(() => initialParams.get("pair_code") ?? "");
  const [pairDeviceName, setPairDeviceName] = useState(() => initialParams.get("device_name") ?? "");
  const [pairing, setPairing] = useState(false);
  const [sceneEditor, setSceneEditor] = useState<Scene | null>(null);
  const [sceneEditorOpen, setSceneEditorOpen] = useState(false);
  const [sceneName, setSceneName] = useState("");
  const [sceneItems, setSceneItems] = useState<Scene["items"]>([]);
  const [remapState, setRemapState] = useState<{ scene: Scene; missing: string[]; mapping: Record<string, string> } | null>(null);
  const [reorder, setReorder] = useState(false);
  const [tileEditor, setTileEditor] = useState<AppEntry | null>(null);
  const [tileName, setTileName] = useState("");
  const [tileIcon, setTileIcon] = useState("");
  const [swapFirst, setSwapFirst] = useState("");
  const [swapSecond, setSwapSecond] = useState("");
  const [installPrompt, setInstallPrompt] = useState<BeforeInstallPromptEvent | null>(null);
  const [isStandalone, setIsStandalone] = useState(() =>
    window.matchMedia("(display-mode: standalone)").matches
  );
  const socketRef = useRef<WebSocket | null>(null);

  useEffect(() => {
    const media = window.matchMedia("(display-mode: standalone)");
    const onChange = () => setIsStandalone(media.matches);
    const onBeforeInstall = (event: Event) => {
      event.preventDefault();
      setInstallPrompt(event as BeforeInstallPromptEvent);
    };
    media.addEventListener("change", onChange);
    window.addEventListener("beforeinstallprompt", onBeforeInstall);
    return () => {
      media.removeEventListener("change", onChange);
      window.removeEventListener("beforeinstallprompt", onBeforeInstall);
    };
  }, []);

  useEffect(() => {
    if (getToken() && window.location.search.includes("pair_code=")) {
      window.history.replaceState({}, "", window.location.pathname);
    }
  }, []);

  const toast = useCallback((text: string, kind: Toast["kind"] = "ok") => {
    const id = Date.now() + Math.random();
    setToasts((items) => [...items, { id, text, kind }]);
    window.setTimeout(() => setToasts((items) => items.filter((item) => item.id !== id)), 3200);
  }, []);

  const refresh = useCallback(async () => {
    if (!getToken()) return;
    try {
      const [monitorList, appList, sceneList, windowList] = await Promise.all([
        api.monitors(), api.apps(), api.scenes(), api.windows(),
      ]);
      setMonitors(monitorList);
      setApps(appList);
      setScenes(sceneList);
      setWindows(windowList);
    } catch (error) {
      toast(error instanceof Error ? error.message : "Could not connect to ScreenDeck", "error");
    } finally {
      setLoading(false);
    }
  }, [toast]);

  useEffect(() => {
    if (!getToken()) {
      setLoading(false);
      return;
    }
    void refresh();
  }, [refresh]);

  useEffect(() => {
    if (!getToken()) return;
    let timer: number | undefined;
    let disposed = false;
    const connect = () => {
      if (disposed || document.visibilityState === "hidden") {
        timer = window.setTimeout(connect, 2000);
        return;
      }
      const socket = new WebSocket(websocketUrl());
      socketRef.current = socket;
      socket.onopen = () => socket.send(JSON.stringify({ token: getToken() }));
      socket.onmessage = (event) => {
        try {
          const state = JSON.parse(event.data) as StateUpdate | { type: string };
          if (state.type === "state") {
            const update = state as StateUpdate;
            setMonitors(update.monitors);
            setWindows(update.windows);
            setConnected(true);
          } else if (state.type === "authenticated") {
            setConnected(true);
          }
        } catch {
          // Ignore malformed state and allow the next poll to restore the view.
        }
      };
      socket.onclose = () => {
        setConnected(false);
        if (!disposed) timer = window.setTimeout(connect, 1500);
      };
      socket.onerror = () => socket.close();
    };
    connect();
    return () => {
      disposed = true;
      if (timer) window.clearTimeout(timer);
      socketRef.current?.close();
    };
  }, [getToken()]);

  useEffect(() => {
    if (monitors.length >= 2 && (!swapFirst || !swapSecond)) {
      setSwapFirst((prev) => prev || monitors[0].stable_key);
      setSwapSecond((prev) => prev || monitors[1].stable_key);
    }
  }, [monitors, swapFirst, swapSecond]);

  const appById = useMemo(() => new Map(apps.map((item) => [item.id, item])), [apps]);
  const orderedApps = useMemo(() => [...apps].sort((a, b) => a.order - b.order), [apps]);
  const validMonitorKeys = useMemo(() => {
    const keys = new Set<string>();
    for (const m of monitors) {
      keys.add(m.stable_key);
      if (m.role) keys.add(m.role);
    }
    return keys;
  }, [monitors]);

  const launch = async (monitor: Monitor) => {
    if (!selectedApp || launching) return;
    const appId = selectedApp;
    setLaunching(appId);
    setSelectedApp(null);
    try {
      const result = await api.launch(appId, monitor.stable_key, launchMode);
      result.success ? toast(result.message || "Window placed") : toast(result.message, "error");
      void refresh();
    } catch (error) {
      toast(error instanceof Error ? error.message : "Launch failed", "error");
    } finally {
      setLaunching(null);
    }
  };

  const openRemap = (scene: Scene, missing: string[]) => {
    const fallback = monitors[0]?.stable_key ?? "";
    const mapping = Object.fromEntries(missing.map((key, idx) => [key, monitors[idx]?.stable_key ?? fallback]));
    setRemapState({ scene, missing, mapping });
  };

  const runScene = async (scene: Scene) => {
    setLaunching(`scene:${scene.id}`);
    try {
      const result = await api.runScene(scene.id);
      if (result.needs_remap && result.missing_monitors?.length) {
        openRemap(scene, result.missing_monitors);
        toast("Monitor setup changed — remap displays to run this scene", "error");
        return;
      }
      const failed = result.results.filter((item) => !item.success);
      toast(failed.length ? `${failed.length} scene item(s) failed` : `${scene.name} is ready`, failed.length ? "error" : "ok");
    } catch (error) {
      toast(error instanceof Error ? error.message : "Scene failed", "error");
    } finally {
      setLaunching(null);
    }
  };

  const confirmRemap = async (andRun: boolean) => {
    if (!remapState) return;
    try {
      const updated = await api.remapScene(remapState.scene.id, remapState.mapping);
      setScenes((items) => items.map((s) => (s.id === updated.id ? updated : s)));
      setRemapState(null);
      toast("Scene displays remapped");
      if (andRun) await runScene(updated);
    } catch (error) {
      toast(error instanceof Error ? error.message : "Could not remap scene", "error");
    }
  };

  const beginScene = (scene?: Scene) => {
    setSceneEditor(scene ?? null);
    setSceneName(scene?.name ?? "");
    setSceneItems(scene?.items ?? []);
    setSceneEditorOpen(true);
  };

  const saveScene = async () => {
    if (!sceneName.trim() || !sceneItems.length) {
      toast("Add a name and at least one app placement", "error");
      return;
    }
    try {
      const saved = await api.saveScene({ ...(sceneEditor ? { id: sceneEditor.id } : {}), name: sceneName.trim(), items: sceneItems });
      setScenes((items) => [...items.filter((scene) => scene.id !== saved.id), saved]);
      setSceneEditor(null);
      setSceneEditorOpen(false);
      toast("Scene saved");
    } catch (error) {
      toast(error instanceof Error ? error.message : "Could not save scene", "error");
    }
  };

  const removeScene = async (id: string) => {
    try {
      await api.deleteScene(id);
      setScenes((items) => items.filter((scene) => scene.id !== id));
      setSceneEditor(null);
      setSceneEditorOpen(false);
      toast("Scene deleted");
    } catch (error) {
      toast(error instanceof Error ? error.message : "Could not delete scene", "error");
    }
  };

  const pairDevice = async (event: React.FormEvent) => {
    event.preventDefault();
    setPairing(true);
    try {
      const result = await api.pair(pairCode.trim(), pairDeviceName.trim() || undefined);
      setToken(result.token);
      setPairCode("");
      if (window.location.search) {
        window.history.replaceState({}, "", window.location.pathname);
      }
      toast("Device paired");
      await refresh();
      window.location.reload();
    } catch (error) {
      toast(error instanceof Error ? error.message : "Pairing failed", "error");
    } finally {
      setPairing(false);
    }
  };

  const updateOrder = async (id: string, delta: number) => {
    const sorted = [...orderedApps];
    const index = sorted.findIndex((app) => app.id === id);
    const next = index + delta;
    if (next < 0 || next >= sorted.length) return;
    [sorted[index], sorted[next]] = [sorted[next], sorted[index]];
    const updates = sorted.map((app, order) => api.updateApp(app.id, { order }));
    try {
      const updated = await Promise.all(updates);
      setApps(updated);
    } catch (error) {
      toast(error instanceof Error ? error.message : "Could not reorder tiles", "error");
    }
  };

  const openTileEditor = (app: AppEntry) => {
    setTileEditor(app);
    setTileName(app.name);
    setTileIcon(app.icon ?? "");
  };

  const saveTileEdit = async () => {
    if (!tileEditor || !tileName.trim()) {
      toast("App name cannot be empty", "error");
      return;
    }
    try {
      const updated = await api.updateApp(tileEditor.id, { name: tileName.trim(), icon: tileIcon.trim() || null });
      setApps((items) => items.map((app) => (app.id === updated.id ? updated : app)));
      setTileEditor(null);
      toast("Tile updated");
    } catch (error) {
      toast(error instanceof Error ? error.message : "Could not update tile", "error");
    }
  };

  const moveWindow = async (windowItem: WindowEntry, monitorKey: string) => {
    try {
      await api.moveWindow(windowItem.id, monitorKey);
      toast("Window moved");
      void refresh();
    } catch (error) {
      toast(error instanceof Error ? error.message : "Move failed", "error");
    }
  };

  const windowControl = async (action: "close" | "minimize" | "maximize", windowItem: WindowEntry) => {
    try {
      if (action === "close") await api.closeWindow(windowItem.id);
      else if (action === "minimize") await api.minimizeWindow(windowItem.id);
      else await api.maximizeWindow(windowItem.id);
      toast(action === "close" ? "Close requested" : action === "minimize" ? "Window minimized" : "Window maximized");
      void refresh();
    } catch (error) {
      toast(error instanceof Error ? error.message : `Window ${action} failed`, "error");
    }
  };

  const swapMonitors = async () => {
    if (!swapFirst || !swapSecond || swapFirst === swapSecond) {
      toast("Choose two different displays to swap", "error");
      return;
    }
    try {
      const res = await api.swapMonitors(swapFirst, swapSecond);
      toast(res.message || "Displays swapped");
      void refresh();
    } catch (error) {
      toast(error instanceof Error ? error.message : "Swap failed", "error");
    }
  };

  const dismiss = () => setSelectedApp(null);

  if (!getToken()) {
    return (
      <main className="pair-page">
        <div className="brand-mark"><MonitorPlay size={25} /><span>ScreenDeck</span></div>
        <section className="pair-card">
          <div className="pair-icon"><MonitorIcon size={26} /></div>
          <h1>Pair this device</h1>
          <p>On your PC, create and approve a pairing code in the ScreenDeck local admin page (<code>/admin</code>), then enter it here.</p>
          <form onSubmit={pairDevice}>
            <label htmlFor="pair-code">Single-use pairing code</label>
            <input id="pair-code" autoComplete="one-time-code" value={pairCode} onChange={(event) => setPairCode(event.target.value)} placeholder="Paste code from PC" />
            <label htmlFor="pair-device">Device name (optional)</label>
            <input id="pair-device" value={pairDeviceName} onChange={(event) => setPairDeviceName(event.target.value)} placeholder="Matches PC entry if set" />
            <button className="primary-button" disabled={pairing || pairCode.trim().length < 16}>{pairing ? "Pairing…" : "Pair device"}</button>
          </form>
          <small>The PC must approve this device. Pairing codes expire after 60 seconds.</small>
        </section>
      </main>
    );
  }

  return (
    <div className="app-shell">
      <header className="topbar">
        <div className="brand-mark"><span className="brand-glyph"><MonitorPlay size={20} /></span><span>ScreenDeck</span></div>
        <div className="connection">
          {installPrompt && !isStandalone && (
            <button
              className="install-pill"
              onClick={async () => {
                await installPrompt.prompt();
                const choice = await installPrompt.userChoice;
                if (choice.outcome === "accepted") setInstallPrompt(null);
              }}
            >
              <Smartphone size={14} />Install
            </button>
          )}
          <span className={`status-dot ${connected ? "online" : "offline"}`} />
          <span>{connected ? "Connected" : "Reconnecting"}</span>
          <button aria-label="Refresh" className="icon-button refresh" onClick={() => void refresh()}><RefreshCw size={17} /></button>
        </div>
      </header>
      <main className="main-content">
        <div className="welcome-row"><div><div className="eyebrow">YOUR WORKSPACE</div><h1>{tab === "home" ? "Good to see you" : tab === "scenes" ? "Your scenes" : tab === "live" ? "Live workspace" : "Settings"}</h1><p>{tab === "home" ? "Choose an app, then choose where it belongs." : tab === "scenes" ? "Launch a whole workspace with one tap." : tab === "live" ? "See what’s open across your displays." : "Make ScreenDeck feel like yours."}</p></div><button className="help-button" aria-label="Help" onClick={() => toast("Tap an app tile, pick a placement mode, then tap a display.")}><CircleHelp size={19} /></button></div>

        {tab === "home" && <div className="home-workspace">
          <div className="home-apps">
            <section className="section-heading"><div><h2>Apps</h2><span>{apps.length} shortcuts</span></div><button className={`text-button ${reorder ? "active" : ""}`} onClick={() => setReorder(!reorder)}><Settings2 size={15} />{reorder ? "Done" : "Edit"}</button></section>
            {loading && <div className="skeleton-grid"><i /><i /><i /><i /></div>}
            {!loading && apps.length === 0 && <div className="empty-state"><AppWindow size={25} /><b>No approved apps yet</b><span>Add app targets from the PC’s local admin page (<code>/admin</code>).</span></div>}
            <div className="app-grid">
              {orderedApps.map((item, index) => <div key={item.id} className={`app-tile-wrap ${reorder ? "editing" : ""}`}>
                <button className={`app-tile ${toneFor(item)} ${selectedApp === item.id ? "chosen" : ""} ${launching === item.id ? "is-launching" : ""}`} onClick={() => reorder ? void updateOrder(item.id, index === 0 ? 1 : -1) : setSelectedApp(selectedApp === item.id ? null : item.id)}>
                  <span className="tile-icon">{launching === item.id ? <span className="spinner" /> : iconFor(item)}</span>
                  <span className="tile-name">{item.name}</span>
                  {reorder && <span className="tile-order">{index + 1}</span>}
                  {selectedApp === item.id && <span className="tile-check"><Check size={14} /></span>}
                  {item.kind === "url" && <span className="tile-kind">WEB</span>}
                </button>
                {reorder && <button className="tile-edit-pill" aria-label={`Rename ${item.name}`} onClick={() => openTileEditor(item)}><Pencil size={13} />Edit</button>}
              </div>)}
            </div>
          </div>
          <div className="home-displays">
            <section className="section-heading monitor-heading"><div><h2>Displays</h2><span>{monitors.length} connected</span></div><span className="tap-hint">{selectedApp ? "Choose a display" : "Tap an app to begin"}</span></section>
            <div className="mode-pills" role="group" aria-label="Placement mode">
              {MODES.map((m) => <button key={m.value} className={`mode-pill ${launchMode === m.value ? "active" : ""}`} onClick={() => setLaunchMode(m.value)}>{m.label}</button>)}
            </div>
            <MonitorMap monitors={monitors} selected={Boolean(selectedApp)} windows={windows} onSelect={(monitor) => void launch(monitor)} />
          </div>
          {selectedApp && <div className="selection-bar"><span><span className="selection-pulse" />Select a display for <b>{appById.get(selectedApp)?.name}</b> ({launchMode})</span><button onClick={dismiss} aria-label="Cancel"><X size={18} /></button></div>}
        </div>}

        {tab === "scenes" && <section className="scene-list">
          <button className="new-scene-card" onClick={() => beginScene()}><span className="new-scene-icon"><Plus /></span><span><b>Create a scene</b><small>Save an app layout across your displays</small></span><MoveRight size={18} /></button>
          {scenes.map((scene) => {
            const missing = Array.from(new Set(scene.items.map((item) => item.monitor).filter((m) => !validMonitorKeys.has(m))));
            return <article className="scene-card" key={scene.id}>
              <button className="scene-run" onClick={() => void runScene(scene)} disabled={Boolean(launching)}>
                <span className="scene-play">{missing.length ? <AlertTriangle size={18} /> : <Sparkles size={19} />}</span>
                <span className="scene-copy">
                  <b>{scene.name}</b>
                  <small>{scene.items.length} apps · {new Set(scene.items.map((item) => item.monitor)).size} displays{missing.length ? ` · ${missing.length} disconnected` : ""}</small>
                </span>
                <span className="run-label">{launching === `scene:${scene.id}` ? "Opening…" : missing.length ? "Remap" : "Run"}</span>
              </button>
              <button className="scene-edit" aria-label={`Edit ${scene.name}`} onClick={() => beginScene(scene)}><MoreHorizontal size={19} /></button>
            </article>;
          })}
          {!scenes.length && <div className="empty-state"><Sparkles size={25} /><b>No scenes yet</b><span>Save your favorite multi-display layouts.</span></div>}
        </section>}

        {tab === "live" && <section className="live-list">
          {monitors.length >= 2 && <div className="swap-bar">
            <select aria-label="First display to swap" value={swapFirst} onChange={(e) => setSwapFirst(e.target.value)}>
              {monitors.map((m) => <option key={m.stable_key} value={m.stable_key}>{m.role || m.description}</option>)}
            </select>
            <ArrowLeftRight size={15} />
            <select aria-label="Second display to swap" value={swapSecond} onChange={(e) => setSwapSecond(e.target.value)}>
              {monitors.map((m) => <option key={m.stable_key} value={m.stable_key}>{m.role || m.description}</option>)}
            </select>
            <button className="small-save" onClick={() => void swapMonitors()}>Swap</button>
          </div>}
          {!monitors.length && <div className="empty-state"><MonitorIcon size={25} /><b>No displays found</b><span>Reconnect to the ScreenDeck PC.</span></div>}
          {monitors.map((monitor) => {
            const items = windows.filter((windowItem) => windowItem.monitor_key === monitor.stable_key);
            return <div className="live-monitor" key={monitor.stable_key}><div className="live-monitor-head"><span className="mini-monitor"><MonitorIcon size={16} /></span><div><b>{monitor.role || monitor.description}</b><small>{items.length} open window{items.length === 1 ? "" : "s"}</small></div><ChevronDown size={16} /></div>
              {items.length ? items.map((windowItem) => <article className="window-row" key={windowItem.id}><span className="window-app-icon">{windowItem.process_name?.toLowerCase().includes("code") ? <Code2 size={17} /> : <AppWindow size={17} />}</span><span className="window-copy"><b>{windowItem.title || windowItem.process_name || "Untitled window"}</b><small>{windowItem.process_name || windowItem.window_class}</small></span><select aria-label={`Move ${windowItem.title}`} value="" onChange={(event) => event.target.value && void moveWindow(windowItem, event.target.value)}><option value="">Move…</option>{monitors.filter((other) => other.stable_key !== monitor.stable_key).map((other) => <option key={other.stable_key} value={other.stable_key}>{other.role || other.description}</option>)}</select><button className="icon-button" aria-label={`Minimize ${windowItem.title}`} onClick={() => void windowControl("minimize", windowItem)}><Minus size={15} /></button><button className="icon-button" aria-label={`Maximize ${windowItem.title}`} onClick={() => void windowControl("maximize", windowItem)}><Maximize2 size={14} /></button><button className="icon-button danger-hover" aria-label={`Close ${windowItem.title}`} onClick={() => void windowControl("close", windowItem)}><X size={16} /></button></article>) : <div className="no-windows">Nothing visible on this display</div>}
            </div>;
          })}
        </section>}

        {tab === "settings" && <section className="settings-list">
          <div className="settings-card"><div className="settings-icon"><MonitorIcon size={18} /></div><div className="settings-copy"><b>Displays</b><small>{monitors.length} connected</small></div></div>
          {monitors.map((monitor) => <form className="role-row" key={monitor.stable_key} onSubmit={async (event) => { event.preventDefault(); const data = new FormData(event.currentTarget); const role = String(data.get("role") ?? "").trim(); try { const res = await fetch(`/api/monitors/${encodeURIComponent(monitor.stable_key)}/role`, { method: "PUT", headers: { "Content-Type": "application/json", Authorization: `Bearer ${getToken()}` }, body: JSON.stringify({ role }) }); if (!res.ok) throw new Error(); await refresh(); toast("Display label saved"); } catch { toast("Could not rename display", "error"); } }}><label>{monitor.description}<span>{monitor.width} × {monitor.height} · {monitor.scale_factor ? `${Math.round(monitor.scale_factor * 100)}%` : "scale unavailable"}</span></label><input name="role" defaultValue={monitor.role} placeholder="e.g. Center" aria-label={`Role for ${monitor.description}`} /><button className="small-save">Save</button></form>)}
          {!isStandalone && (
            <div className="settings-card">
              <div className="settings-icon"><Smartphone size={20} /></div>
              <div className="settings-copy">
                <b>Full-screen Home Screen app</b>
                <small>Open without the browser bar and without scanning the QR again</small>
              </div>
              {installPrompt ? (
                <button
                  className="small-save"
                  onClick={async () => {
                    await installPrompt.prompt();
                    const choice = await installPrompt.userChoice;
                    if (choice.outcome === "accepted") setInstallPrompt(null);
                  }}
                >
                  Install
                </button>
              ) : (
                <button className="secondary-button" onClick={() => toast("In Chrome: tap ⋮ menu → Add to Home screen → Install")}>How to</button>
              )}
            </div>
          )}
          <div className="settings-card"><div className="settings-icon"><Power size={18} /></div><div className="settings-copy"><b>Device pairing</b><small>This browser is paired to your PC</small></div><button className="secondary-button" onClick={() => { clearToken(); setConnected(false); setLoading(false); toast("Device unpaired"); window.location.reload(); }}>Unpair</button></div>
          <div className="settings-note"><CircleHelp size={17} /><span>App targets and shell commands can only be created or changed from the PC.</span></div>
        </section>}
      </main>

      <nav className="bottom-nav" aria-label="Main navigation">
        <NavButton active={tab === "home"} onClick={() => setTab("home")} icon={<LayoutGrid size={22} />} label="Home" />
        <NavButton active={tab === "scenes"} onClick={() => setTab("scenes")} icon={<Sparkles size={22} />} label="Scenes" />
        <NavButton active={tab === "live"} onClick={() => setTab("live")} icon={<MonitorPlay size={22} />} label="Live" />
        <NavButton active={tab === "settings"} onClick={() => setTab("settings")} icon={<Settings2 size={22} />} label="Settings" />
      </nav>

      {sceneEditorOpen && <div className="modal-backdrop" onClick={() => setSceneEditorOpen(false)}><section className="scene-modal" onClick={(event) => event.stopPropagation()}><div className="modal-head"><div><span className="eyebrow">WORKSPACE PRESET</span><h2>{sceneEditor ? "Edit scene" : "New scene"}</h2></div><button className="icon-button" onClick={() => setSceneEditorOpen(false)} aria-label="Close"><X /></button></div><label className="field-label">Scene name<input value={sceneName} onChange={(event) => setSceneName(event.target.value)} placeholder="e.g. Coding Mode" /></label><div className="scene-items-head"><b>App placements</b><button className="text-button" onClick={() => setSceneItems((items) => [...items, { app_id: apps[0]?.id ?? "", monitor: monitors[0]?.stable_key ?? "", mode: "fullscreen" }])}><Plus size={15} />Add app</button></div>{sceneItems.map((item, index) => <div className="scene-item-editor scene-item-3col" key={`${index}-${item.app_id}`}><select value={item.app_id} onChange={(event) => setSceneItems((items) => items.map((row, i) => i === index ? { ...row, app_id: event.target.value } : row))}>{apps.map((app) => <option key={app.id} value={app.id}>{app.name}</option>)}</select><select value={item.monitor} onChange={(event) => setSceneItems((items) => items.map((row, i) => i === index ? { ...row, monitor: event.target.value } : row))}>{monitors.map((monitor) => <option key={monitor.stable_key} value={monitor.stable_key}>{monitor.role || monitor.description}</option>)}</select><select value={item.mode} onChange={(event) => setSceneItems((items) => items.map((row, i) => i === index ? { ...row, mode: event.target.value as Mode } : row))}>{MODES.map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}</select><button className="icon-button" onClick={() => setSceneItems((items) => items.filter((_, i) => i !== index))} aria-label="Remove app"><X size={16} /></button></div>)}<div className="modal-actions">{sceneEditor && <button className="secondary-button danger-text" onClick={() => void removeScene(sceneEditor.id)}><Trash2 size={13} /> Delete</button>}<button className="secondary-button" onClick={() => setSceneEditorOpen(false)}>Cancel</button><button className="primary-button" onClick={() => void saveScene()}>Save scene</button></div></section></div>}

      {remapState && <div className="modal-backdrop" onClick={() => setRemapState(null)}><section className="scene-modal" onClick={(event) => event.stopPropagation()}><div className="modal-head"><div><span className="eyebrow">DISPLAY CHANGE DETECTED</span><h2>Remap {remapState.scene.name}</h2></div><button className="icon-button" onClick={() => setRemapState(null)} aria-label="Close"><X /></button></div><p className="modal-sub">One or more saved displays are disconnected. Choose replacement displays before running:</p>{remapState.missing.map((missingKey) => <div className="remap-row" key={missingKey}><span className="remap-missing">{missingKey}</span><MoveRight size={14} /><select value={remapState.mapping[missingKey] ?? ""} onChange={(e) => setRemapState((prev) => prev ? { ...prev, mapping: { ...prev.mapping, [missingKey]: e.target.value } } : null)}>{monitors.map((m) => <option key={m.stable_key} value={m.stable_key}>{m.role || m.description}</option>)}</select></div>)}<div className="modal-actions"><button className="secondary-button" onClick={() => setRemapState(null)}>Cancel</button><button className="secondary-button" onClick={() => void confirmRemap(false)}>Save Only</button><button className="primary-button" onClick={() => void confirmRemap(true)}>Save &amp; Run</button></div></section></div>}

      {tileEditor && <div className="modal-backdrop" onClick={() => setTileEditor(null)}><section className="scene-modal" onClick={(event) => event.stopPropagation()}><div className="modal-head"><div><span className="eyebrow">TILE CUSTOMIZATION</span><h2>Edit {tileEditor.name}</h2></div><button className="icon-button" onClick={() => setTileEditor(null)} aria-label="Close"><X /></button></div><label className="field-label">Display Name<input value={tileName} onChange={(e) => setTileName(e.target.value)} /></label><label className="field-label" style={{ marginTop: 12 }}>Icon Preset or Image URL<select value={ICON_PRESETS.some((p) => p.key === tileIcon) ? tileIcon : "custom"} onChange={(e) => e.target.value !== "custom" && setTileIcon(e.target.value)}>{ICON_PRESETS.map((p) => <option key={p.key} value={p.key}>{p.label}</option>)}<option value="custom">Custom URL</option></select></label><input className="tile-icon-input" value={tileIcon} onChange={(e) => setTileIcon(e.target.value)} placeholder="Preset name or https://... icon URL" /><div className="modal-actions"><button className="secondary-button" onClick={() => setTileEditor(null)}>Cancel</button><button className="primary-button" onClick={() => void saveTileEdit()}>Save tile</button></div></section></div>}

      <div className="toast-stack" aria-live="polite">{toasts.map((item) => <div className={`toast ${item.kind}`} key={item.id}><span>{item.kind === "ok" ? <Check size={16} /> : <CircleHelp size={16} />}</span>{item.text}</div>)}</div>
    </div>
  );
}

function NavButton({ active, onClick, icon, label }: { active: boolean; onClick: () => void; icon: React.ReactNode; label: string }) {
  return <button className={`nav-button ${active ? "active" : ""}`} onClick={onClick}>{icon}<span>{label}</span></button>;
}

function MonitorMap({ monitors, selected, windows, onSelect }: { monitors: Monitor[]; selected: boolean; windows: WindowEntry[]; onSelect: (monitor: Monitor) => void }) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [boxWidth, setBoxWidth] = useState(340);

  useEffect(() => {
    const el = containerRef.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const update = () => {
      const next = Math.max(220, el.clientWidth - 24);
      setBoxWidth(next);
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [monitors.length]);

  if (!monitors.length) return <div className="map-empty"><MonitorIcon size={24} /><span>Waiting for display information…</span></div>;
  const minX = Math.min(...monitors.map((m) => m.x));
  const minY = Math.min(...monitors.map((m) => m.y));
  const maxX = Math.max(...monitors.map((m) => m.x + m.width));
  const maxY = Math.max(...monitors.map((m) => m.y + m.height));
  const width = maxX - minX;
  const height = maxY - minY;
  const ratio = Math.min(1, boxWidth / Math.max(width, 1), 220 / Math.max(height, 1));
  return <div ref={containerRef} className={`monitor-map ${selected ? "selecting" : ""}`}><div className="monitor-layout" style={{ width: `${width * ratio}px`, height: `${height * ratio}px` }}>{monitors.map((monitor) => {
    const left = (monitor.x - minX) * ratio;
    const top = (monitor.y - minY) * ratio;
    const w = Math.max(72, monitor.width * ratio);
    const h = Math.max(56, monitor.height * ratio);
    const count = windows.filter((item) => item.monitor_key === monitor.stable_key).length;
    return <button key={monitor.stable_key} className={`monitor-card ${selected ? "target" : ""} ${monitor.is_primary ? "primary-monitor" : ""}`} style={{ left, top, width: w, height: h }} onClick={() => selected && onSelect(monitor)} disabled={!selected} title={`${monitor.description} · ${monitor.width}×${monitor.height}`}><span className="monitor-screen"><span className="screen-glow" /><MonitorIcon size={Math.max(20, Math.min(34, w * 0.16))} /></span><span className="monitor-label">{monitor.role || monitor.description.replace(/^\\\.\\/, "")}</span><span className="monitor-caption">{monitor.width}×{monitor.height}{count ? ` · ${count} open` : ""}</span></button>;
  })}</div></div>;
}

export default App;
