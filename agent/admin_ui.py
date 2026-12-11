"""Loopback-only HTML console for PC-side app registration, pairing QR, and device revocation."""

from __future__ import annotations

ADMIN_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>ScreenDeck Local Admin</title>
  <style>
    :root {
      color-scheme: dark;
      --bg: #0d1016;
      --panel: #161b24;
      --border: #262f3f;
      --text: #eef2f8;
      --muted: #93a0b8;
      --accent: #4c8dff;
      --danger: #e05260;
      --ok: #2ecc71;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif;
      background: var(--bg); color: var(--text); padding: 24px; max-width: 980px; margin-inline: auto;
    }
    h1 { margin: 0 0 4px; font-size: 1.5rem; }
    .sub { color: var(--muted); margin: 0 0 24px; font-size: 0.92rem; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 18px; }
    .card {
      background: var(--panel); border: 1px solid var(--border); border-radius: 12px; padding: 18px;
    }
    h2 { margin: 0 0 12px; font-size: 1.08rem; }
    label { display: block; font-size: 0.84rem; color: var(--muted); margin: 10px 0 4px; }
    input, select {
      width: 100%; padding: 8px 10px; border-radius: 8px; border: 1px solid var(--border);
      background: #0f131b; color: var(--text); font-size: 0.92rem;
    }
    button {
      margin-top: 12px; padding: 8px 14px; border-radius: 8px; border: 0;
      background: var(--accent); color: #fff; font-weight: 600; cursor: pointer;
    }
    button.danger { background: var(--danger); }
    button.secondary { background: #293244; }
    .row {
      display: flex; align-items: center; justify-content: space-between; gap: 10px;
      padding: 10px 0; border-bottom: 1px solid var(--border);
    }
    .row:last-child { border-bottom: 0; }
    .mono { font-family: ui-monospace, Consolas, monospace; font-size: 0.82rem; color: var(--muted); word-break: break-all; }
    .qr-box { margin-top: 14px; text-align: center; background: #fff; padding: 12px; border-radius: 10px; display: inline-block; }
    .qr-box img { width: 180px; height: 180px; display: block; }
    #status { margin-bottom: 16px; min-height: 22px; font-size: 0.9rem; color: var(--ok); }
    #status.err { color: var(--danger); }
  </style>
</head>
<body>
  <h1>ScreenDeck — Local PC Admin</h1>
  <p class="sub">Loopback only (127.0.0.1). Register approved apps, issue/approve QR pairing codes, and revoke paired phones.</p>
  <div id="status"></div>

  <div class="grid">
    <section class="card">
      <h2>1. Pair a Phone</h2>
      <form id="pair-form">
        <label>Tailscale HTTPS Base URL
          <input name="base_url" placeholder="https://my-pc.tailnet.ts.net:8765" required />
        </label>
        <label>Device Name
          <input name="device_name" placeholder="iPhone / Pixel" value="My Phone" required />
        </label>
        <button type="submit">Generate Pairing QR</button>
      </form>
      <div id="qr-output"></div>
      <h3 style="margin-top:18px;font-size:0.95rem;">Pending Approvals</h3>
      <div id="pending-list"></div>
    </section>

    <section class="card">
      <h2>2. Register Approved App</h2>
      <form id="app-form">
        <label>App ID (slug)
          <input name="id" placeholder="vscode" required pattern="[a-zA-Z0-9_-]+" />
        </label>
        <label>Display Name
          <input name="name" placeholder="VS Code" required />
        </label>
        <label>Kind
          <select name="kind">
            <option value="executable">Executable</option>
            <option value="url">URL</option>
            <option value="shell">Shell Command (requires env opt-in)</option>
          </select>
        </label>
        <label>Target (full path, URL, or shell command)
          <input name="target" placeholder="C:\\Users\\...\\Code.exe or https://..." required />
        </label>
        <label>Window Class (optional, e.g. Chrome_WidgetWin_1)
          <input name="window_class" placeholder="Chrome_WidgetWin_1" />
        </label>
        <label>Process Name (optional, e.g. Code.exe)
          <input name="process_name" placeholder="Code.exe" />
        </label>
        <label>Browser Path (optional, for URL kind)
          <input name="browser_path" placeholder="C:\\Program Files\\Google\\Chrome\\Application\\chrome.exe" />
        </label>
        <label>Browser Profile (optional, e.g. Default or Profile 1)
          <input name="browser_profile" placeholder="Profile 1" />
        </label>
        <label style="display:flex;align-items:center;gap:8px;margin-top:12px;">
          <input type="checkbox" name="reuse_existing" checked style="width:auto;" /> Reuse existing matching window
        </label>
        <button type="submit">Add Approved App</button>
      </form>
    </section>
  </div>

  <div class="grid" style="margin-top:18px;">
    <section class="card">
      <h2>Approved Apps</h2>
      <div id="apps-list"></div>
    </section>
    <section class="card">
      <h2>Paired Devices</h2>
      <div id="devices-list"></div>
    </section>
  </div>

  <script>
    const statusEl = document.getElementById("status");
    function setStatus(msg, isErr = false) {
      statusEl.textContent = msg;
      statusEl.className = isErr ? "err" : "";
    }
    async function api(path, opts = {}) {
      const res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opts });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || `HTTP ${res.status}`);
      return data;
    }
    async function loadAll() {
      const [apps, devices, pending] = await Promise.all([
        api("/api/admin/apps"),
        api("/api/admin/devices"),
        api("/api/admin/pairing-pending"),
      ]);
      const appsEl = document.getElementById("apps-list");
      appsEl.innerHTML = apps.length ? "" : '<div class="mono">No approved apps yet.</div>';
      for (const app of apps) {
        const div = document.createElement("div");
        div.className = "row";
        div.innerHTML = `<div><b>${app.name}</b> <span class="mono">(${app.id} · ${app.kind})</span><div class="mono">${app.target}</div></div>`;
        const btn = document.createElement("button");
        btn.className = "danger";
        btn.textContent = "Delete";
        btn.onclick = async () => {
          try { await api(`/api/admin/apps/${encodeURIComponent(app.id)}`, { method: "DELETE" }); setStatus("App deleted."); loadAll(); }
          catch (e) { setStatus(e.message, true); }
        };
        div.appendChild(btn);
        appsEl.appendChild(div);
      }

      const devEl = document.getElementById("devices-list");
      devEl.innerHTML = devices.length ? "" : '<div class="mono">No paired devices.</div>';
      for (const d of devices) {
        const div = document.createElement("div");
        div.className = "row";
        div.innerHTML = `<div><b>${d.name}</b><div class="mono">${d.id}</div></div>`;
        const btn = document.createElement("button");
        btn.className = "danger";
        btn.textContent = "Revoke";
        btn.onclick = async () => {
          try { await api(`/api/admin/devices/${encodeURIComponent(d.id)}/revoke`, { method: "POST" }); setStatus("Device revoked."); loadAll(); }
          catch (e) { setStatus(e.message, true); }
        };
        div.appendChild(btn);
        devEl.appendChild(div);
      }

      const pendEl = document.getElementById("pending-list");
      pendEl.innerHTML = pending.length ? "" : '<div class="mono">No active pairing requests.</div>';
      for (const p of pending) {
        const div = document.createElement("div");
        div.className = "row";
        div.innerHTML = `<div><b>${p.device_name}</b><div class="mono">${p.approved ? "Approved (awaiting scan)" : "Awaiting PC approval"}</div></div>`;
        if (!p.approved) {
          const approveBtn = document.createElement("button");
          approveBtn.textContent = "Approve";
          approveBtn.onclick = async () => {
            try {
              await api("/api/devices/approve", { method: "POST", body: JSON.stringify({ pairing_id: p.id, approve: true }) });
              setStatus(`Approved ${p.device_name}.`);
              loadAll();
            } catch (e) { setStatus(e.message, true); }
          };
          div.appendChild(approveBtn);
        }
        pendEl.appendChild(div);
      }
    }

    document.getElementById("pair-form").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      try {
        const res = await api("/api/admin/pairing-code", {
          method: "POST",
          body: JSON.stringify({ base_url: fd.get("base_url"), device_name: fd.get("device_name") }),
        });
        const qrOut = document.getElementById("qr-output");
        qrOut.innerHTML = `
          ${res.qr_data_url ? `<div class="qr-box"><img src="${res.qr_data_url}" alt="Pairing QR" /></div>` : ""}
          <div class="mono" style="margin-top:8px;">Code: <b>${res.pairing_code}</b></div>
          <div class="mono">URL: ${res.qr_url}</div>
        `;
        setStatus("Pairing code generated (valid 60s). Approve below before scanning.");
        loadAll();
      } catch (e) { setStatus(e.message, true); }
    };

    document.getElementById("app-form").onsubmit = async (ev) => {
      ev.preventDefault();
      const fd = new FormData(ev.target);
      const payload = {
        id: fd.get("id"),
        name: fd.get("name"),
        kind: fd.get("kind"),
        target: fd.get("target"),
        window_class: fd.get("window_class") || null,
        process_name: fd.get("process_name") || null,
        browser_path: fd.get("browser_path") || null,
        browser_profile: fd.get("browser_profile") || null,
        reuse_existing: Boolean(fd.get("reuse_existing")),
      };
      try {
        await api("/api/admin/apps", { method: "POST", body: JSON.stringify(payload) });
        ev.target.reset();
        setStatus("Approved app added.");
        loadAll();
      } catch (e) { setStatus(e.message, true); }
    };

    loadAll().catch((e) => setStatus(e.message, true));
  </script>
</body>
</html>
"""
