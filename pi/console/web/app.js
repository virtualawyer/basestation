/* BaseStation Command Center UI. Vanilla JS, no build step. Talks to /api/ on the Pi. */
(() => {
  "use strict";
  const $ = (s, el = document) => el.querySelector(s);
  const h = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const icon = (n, cls = "") => `<svg class="${cls}"><use href="#i-${n}"/></svg>`;
  const state = { overview: null, section: "wifi", theme: localStorage.getItem("theme") || "" };

  // ---- theme ---------------------------------------------------------------
  function applyTheme() {
    if (state.theme) document.documentElement.setAttribute("data-theme", state.theme);
    else document.documentElement.removeAttribute("data-theme");
  }
  function toggleTheme() {
    const dark = matchMedia("(prefers-color-scheme: dark)").matches;
    const cur = state.theme || (dark ? "dark" : "light");
    state.theme = cur === "dark" ? "light" : "dark";
    try { localStorage.setItem("theme", state.theme); } catch (e) {}
    applyTheme();
  }

  // ---- api -----------------------------------------------------------------
  async function api(path, body) {
    const opt = body ? { method: "POST", headers: { "Content-Type": "application/json", "X-Console": "1" }, body: JSON.stringify(body) } : {};
    const r = await fetch(path, opt);
    if (r.status === 401) { showLogin(); throw new Error("login required"); }
    const d = await r.json().catch(() => ({ error: "bad response" }));
    if (!r.ok && !d.error) d.error = r.statusText;
    return d;
  }
  async function job(id, onLine) {
    let seen = 0;
    for (;;) {
      const j = await api(`/api/job/${id}`);
      if (j.error) throw new Error(j.error);
      for (; seen < j.lines.length; seen++) onLine(j.lines[seen]);
      if (j.done) return j;
      await new Promise((r) => setTimeout(r, 900));
    }
  }

  // ---- ui bits -------------------------------------------------------------
  let toastT;
  function toast(msg, amber) {
    const t = $("#toast"); t.textContent = msg; t.className = "toast" + (amber ? " amber" : "");
    clearTimeout(toastT); toastT = setTimeout(() => t.classList.add("hidden"), 3500);
  }
  function modal(html) { $("#modal-card").innerHTML = html; $("#modal").classList.remove("hidden"); return $("#modal-card"); }
  function closeModal() { $("#modal").classList.add("hidden"); }
  function confirmBox(title, text, okLabel, danger) {
    return new Promise((res) => {
      const m = modal(`<h3>${h(title)}</h3><p class="note">${h(text)}</p><div class="actions"><button class="btn" id="m-no">Cancel</button><button class="btn ${danger ? "danger" : "primary"}" id="m-ok">${h(okLabel)}</button></div>`);
      $("#m-no", m).onclick = () => { closeModal(); res(false); };
      $("#m-ok", m).onclick = () => { closeModal(); res(true); };
    });
  }
  const pill = (st, text) => `<span class="pill ${st}">${h(text)}</span>`;
  const bars = (sig) => { const n = sig >= 75 ? 4 : sig >= 50 ? 3 : sig >= 25 ? 2 : 1; return `<span class="bars">${[1, 2, 3, 4].map((i) => `<i class="${i <= n ? "on" : ""}" style="height:${4 + i * 3}px"></i>`).join("")}</span>`; };
  function hostBase() { return location.protocol + "//" + location.hostname; }
  function linkUrl(u) {
    if (u.startsWith("http")) return u.replace("{host}", location.hostname);
    if (u.startsWith(":")) return hostBase() + u;
    return u;
  }

  // ---- views ---------------------------------------------------------------
  function route() {
    const hash = location.hash || "#home";
    const [view, section] = hash.slice(1).split("/");
    $("#view-home").classList.toggle("hidden", view !== "home");
    $("#view-settings").classList.toggle("hidden", view !== "settings");
    $("#crumbs").innerHTML = view === "settings" ? `<a href="#home">Home</a> › <b>Settings</b> › ${h(SECTIONS[section]?.label || "")}` : `<b>Home</b>`;
    if (view === "settings") { state.section = SECTIONS[section] ? section : "wifi"; renderSidenav(); renderSection(); }
    else renderHome();
  }

  const TILES = [
    { key: "map", name: "Map", sub: "Offline map", icon: "map", desc: "Vector map with terrain, served from this node", link: "/maps/", st: () => ({ s: "on", t: "ready" }) },
    { key: "mesh", name: "Mesh", sub: "Powered by Mesher", icon: "mesh", desc: "Messages, peers, beacons on the map", link: ":8777/", st: (o) => o.tiles.mesh },
    { key: "messages", name: "Messages", sub: "LXMF through this node", icon: "messages", desc: "Read what arrived, send to any peer from here", go: "messages", st: (o) => o.tiles.messages },
    { key: "safety", name: "Roll call", sub: "Check-in + SOS", icon: "badge", desc: "Who is OK, who needs help, roll calls, SOS and geofence alerts by mesh and SMS", go: "safety", st: (o) => o.tiles.safety },
    { key: "ratspeak", name: "Ratspeak", sub: "Chat with this node", icon: "phone", desc: "Scan the card in Ratspeak, then message the node (!help, !ping, !status)", go: "radio", st: (o) => ({ s: o.ratspeak_card ? "on" : "off", t: o.ratspeak_card ? "card ready" : "Mesher off" }) },
    { key: "radio", name: "Radio", sub: "RNode + BaseStation", icon: "radio", desc: "LoRa link status and beacon settings", go: "radio", st: (o) => o.tiles.radio },
    { key: "traffic", name: "Traffic", sub: "LoRa traffic graph", icon: "traffic", desc: "Network traffic graph: what the radio sends and receives, channel load, nodes heard", go: "traffic", st: (o) => o.tiles.traffic },
    { key: "weather", name: "Weather", sub: "Forecast, 3× a day", icon: "weather", desc: "Forecast, IMN bulletin, satellite and radar layer, downloaded when the uplink is up", go: "weather", st: (o) => o.tiles.weather },
    { key: "network", name: "Network", sub: "PACE tiers", icon: "network", desc: "Wi-Fi, HaLow, LoRa and beacon: what is up, and every door into this node", go: "network", st: (o) => o.tiles.network },
    { key: "manuals", name: "Manuals", sub: "SOPs + client kit", icon: "wiki", desc: "Emergency procedures and the device setup guides, on the SD card, no login", link: "/manuals/", st: () => ({ s: "on", t: "on SD card" }) },
    { key: "wiki", name: "Wiki", sub: "Powered by Kiwix", icon: "wiki", desc: "Offline Wikipedia and reference archives", link: ":8080/", st: () => null },
    { key: "books", name: "Books", sub: "Powered by Kavita", icon: "books", desc: "Library with reading progress", link: ":5000/", st: () => null },
    { key: "files", name: "Files", sub: "Samba share", icon: "files", desc: "smb://basestation.local/Media, read-only", link: "smb://{host}/Media", st: () => null },
    { key: "wifi", name: "Wi-Fi", sub: "Networks", icon: "wifi", desc: "Join or forget wireless networks", go: "wifi", st: (o) => o.tiles.wifi },
    { key: "bluetooth", name: "Bluetooth", sub: "Keyboard, phone", icon: "bluetooth", desc: "Pair and connect devices", go: "bluetooth", st: (o) => o.tiles.bluetooth },
    { key: "gps", name: "GPS", sub: "Position and time", icon: "gps", desc: "Fix, satellites, clock source", go: "gps", st: (o) => o.tiles.gps },
    { key: "storage", name: "Storage", sub: "Media drive", icon: "storage", desc: "Card usage and the removable drive", go: "storage", st: (o) => o.tiles.storage },
    { key: "services", name: "Services", sub: "Daemons and containers", icon: "services", desc: "Start, stop, read logs", go: "services", st: (o) => o.tiles.services },
    { key: "system", name: "System", sub: "Power, console", icon: "system", desc: "Reboot, shut down, Cockpit", go: "system", st: () => null },
  ];

  // Address a phone can use: the Pi's LAN IP (no mDNS needed), wired first.
  function phoneHost() {
    const devs = state.overview?.net?.devices || [];
    const eth = devs.find((d) => d.type === "ethernet" && d.ip), wl = devs.find((d) => d.type === "wifi" && d.ip);
    return (eth || wl || {}).ip || location.hostname;
  }
  function phoneUrl(link) {
    const host = phoneHost();
    if (link.startsWith("smb")) return `smb://${host}/Media`;
    if (link.startsWith("http")) return link.replace("{host}", host);
    if (link.startsWith(":")) return `http://${host}${link}`;
    return `http://${host}${link}`;
  }
  function qrFor(t) {
    if (t.key === "mesh" && state.overview?.lxmf) return `lxma://${state.overview.lxmf}`;
    if (t.key === "ratspeak") return state.overview?.ratspeak_card || "";
    return t.link ? phoneUrl(t.link) : "";
  }
  function showQr(t) {
    const text = qrFor(t);
    if (!text) return;
    const m = modal(`<h3>${h(t.name)}</h3><div style="text-align:center"><img alt="QR" src="/api/qr.svg?text=${encodeURIComponent(text)}" style="width:min(320px,80vw);height:auto;background:#fff;padding:12px;border-radius:14px;border:1px solid var(--line)"></div>
      <p class="mono" style="word-break:break-all;text-align:center;font-size:15px">${h(text)}</p>
      <p class="note" style="text-align:center">${t.key === "mesh" ? "Scan in Sideband (Conversations, +)." : t.key === "ratspeak" ? "Ratspeak: Contacts, scan. Then open a chat with the node; it answers !help." : "Scan with the phone's camera on this network."}</p>
      <div class="actions"><button class="btn" id="m-no">Close</button></div>`);
    $("#m-no", m).onclick = closeModal;
  }
  function showQrText(text, label, note) {
    if (!text) return;
    const m = modal(`<h3>${h(label)}</h3><div style="text-align:center"><img alt="QR" src="/api/qr.svg?text=${encodeURIComponent(text)}" style="width:min(320px,80vw);height:auto;background:#fff;padding:12px;border-radius:14px;border:1px solid var(--line)"></div>
      <p class="mono" style="word-break:break-all;text-align:center;font-size:15px">${h(text)}</p>
      <p class="note" style="text-align:center">${h(note || "Scan with the phone's camera on this network.")}</p>
      <div class="actions"><button class="btn" id="m-no">Close</button></div>`);
    $("#m-no", m).onclick = closeModal;
  }
  function renderHome() {
    const o = state.overview;
    const el = $("#tiles");
    el.innerHTML = TILES.map((t) => {
      const st = o ? t.st(o) : null;
      const badge = st ? `<span class="badge-st ${st.state || st.s || ""}">${h(st.detail || st.t || "")}</span>` : "";
      const cls = t.link ? "tile link" : "tile";
      const href = t.link ? linkUrl(t.link) : (t.key === "ratspeak" ? "#qr-ratspeak" : `#settings/${t.go}`);
      const target = t.link && !t.link.startsWith("smb") ? ` target="_blank" rel="noopener"` : "";
      const q = o ? qrFor(t) : "";
      const qr = q ? `<button class="tileqr" data-qr="${h(t.key)}" title="Show as QR"><img alt="" src="/api/qr.svg?text=${encodeURIComponent(q)}"></button>` : "";
      return `<a class="${cls}" href="${h(href)}"${target}>${badge}${icon(t.icon)}<span class="name">${h(t.name)}</span><span class="sub">${h(t.sub)}</span><span class="desc">${h(t.desc)}</span>${qr}</a>`;
    }).join("");
    el.querySelectorAll("[data-qr]").forEach((b) => b.onclick = (e) => { e.preventDefault(); e.stopPropagation(); showQr(TILES.find((t) => t.key === b.dataset.qr)); });
    const rs = el.querySelector('a[href="#qr-ratspeak"]'); if (rs) rs.onclick = (e) => { e.preventDefault(); showQr(TILES.find((t) => t.key === "ratspeak")); };
    if (!o) return;
    const H = o.host;
    $("#home-sub").textContent = `${H.hostname} · up ${H.uptime} · ${o.net.devices.filter((d) => d.ip).map((d) => `${d.device} ${d.ip}`).join(", ") || "no network"}`;
    const mem = H.mem_total_mb ? Math.round(100 - H.mem_avail_mb / H.mem_total_mb * 100) : null;
    $("#strip").innerHTML = [
      ["CPU temp", H.temp_c != null ? `${H.temp_c} °C` : "–"],
      ["Memory", mem != null ? `${mem}% used` : "–"],
      ["SD card", H.disk.used_pct != null ? `${H.disk.used_pct}% of ${Math.round(H.disk.size_mb / 1024)} GB` : "–"],
      ["Clock", H.time_synced ? "synced" : "not synced"],
      ["Ethernet", o.tiles.ethernet.detail],
      ["Console", "v" + H.console_version],
    ].map(([k, v]) => `<div class="stat"><div class="k">${h(k)}</div><div class="v">${h(v)}</div></div>`).join("");
  }

  // ---- settings sections ---------------------------------------------------
  const SECTIONS = {
    network: { label: "Network", icon: "network", render: renderNetwork },
    weather: { label: "Weather", icon: "weather", render: renderWeather },
    messages: { label: "Messages", icon: "messages", render: renderMessages },
    safety: { label: "Roll call", icon: "badge", render: renderSafety },
    uplink: { label: "Uplink", icon: "refresh", render: renderUplink },
    wifi: { label: "Wi-Fi", icon: "wifi", render: renderWifi },
    bluetooth: { label: "Bluetooth", icon: "bluetooth", render: renderBluetooth },
    radio: { label: "Radio", icon: "radio", render: renderRadio },
    traffic: { label: "Traffic", icon: "traffic", render: renderTraffic },
    gps: { label: "GPS", icon: "gps", render: renderGps },
    storage: { label: "Storage", icon: "storage", render: renderStorage },
    services: { label: "Services", icon: "services", render: renderServices },
    system: { label: "System", icon: "system", render: renderSystem },
  };
  function renderSidenav() {
    $("#sidenav").innerHTML = Object.entries(SECTIONS).map(([k, s]) => `<a class="sideitem ${k === state.section ? "active" : ""}" href="#settings/${k}">${icon(s.icon)} ${h(s.label)}</a>`).join("");
  }
  async function renderSection() {
    const p = $("#panel");
    const s = SECTIONS[state.section];
    p.innerHTML = `<h2>${h(s.label)}</h2><p class="lead">Loading…</p>`;
    try { await s.render(p); } catch (e) { p.innerHTML += `<div class="card"><span class="pill bad">${h(e.message)}</span></div>`; }
  }

  const ago = (t) => { if (!t) return "–"; const s = Math.max(0, Math.round(Date.now() / 1000 - t)); return s < 90 ? `${s} s` : s < 5400 ? `${Math.round(s / 60)} min` : s < 172800 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86400)} d`; };
  // ---- roll call, SOS, geofences (Mesher's safety extension) -----------------
  const STATE_PILL = { sos: "bad", need: "warn", waiting: "warn", unknown: "", ok: "on" };
  async function renderSafety(p) {
    const d = await api("/api/safety");
    if (d.error) { p.innerHTML = `<h2>Roll call</h2><p class="lead">${pill("bad", d.error)}</p><div class="card"><p class="note">Install on the Pi: <span class="mono">sudo bash safety/install.sh</span> (from a copy of rnode-nomad/pi).</p></div>`; return; }
    const S = d.settings || {}, rc = d.rollcall, zones = (d.zones || []).map((z) => ({ ...z }));
    const pos = (r) => r.lat != null ? ` · <a href="/maps/#${(+r.lat).toFixed(5)},${(+r.lon).toFixed(5)}" target="_blank" rel="noopener">${(+r.lat).toFixed(5)}, ${(+r.lon).toFixed(5)}</a>` : "";
    const roster = (d.roster || []).map((r) => `<div class="row"><div class="l"><b>${h(r.name)} ${pill(STATE_PILL[r.state] || "", r.state.toUpperCase())}</b>
        <small>${r.note ? h(r.note) + " · " : ""}${r.at ? `${ago(r.at)} ago` : "no check-in yet"}${pos(r)}</small></div>
        <div class="r"><button class="btn small" data-msg="${h(r.peer)}">Message</button></div></div>`).join("");
    const notices = (d.notices || []).slice(0, 15).map((n) => `<div class="row"><div class="l"><b>${pill(n.kind === "sos" ? "bad" : n.kind === "test" ? "" : "warn", n.kind)} ${h(n.title)}</b>
        <small>${h(n.text)} · ${ago(n.at)} ago · mesh ${n.mesh}, SMS ${n.sms}${n.pickup ? `, stored for pickup ${n.pickup}` : ""}</small></div></div>`).join("");
    const peers = d.peers || [];
    const notify = S.notify_peers || [];
    const kinds = ["sos", "need", "missing", "geofence", "rollcall", "update"];
    p.innerHTML = `<h2>Roll call</h2><p class="lead">Check-ins from the mesh: <b>!ok</b>, <b>!need &lt;what&gt;</b>, <b>!sos &lt;what&gt;</b>. Anyone who checks in joins the roster; a roll call asks every member and reports who stayed silent.</p>
      <div class="card"><h3>${icon("badge")} Roster <span style="flex:1"></span><button class="btn small" id="sf-refresh">${icon("refresh")} Refresh</button></h3>
        <p>${rc ? `${pill("warn", "roll call open")} until ${new Date(rc.deadline * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })} <button class="btn small" id="sf-stop">End now</button>`
               : `<label class="field" style="display:inline-flex;gap:8px;align-items:center;margin:0"><span>Minutes</span><input type="number" id="sf-min" min="5" max="1440" value="${S.rollcall_minutes || 60}" style="width:90px"></label> <button class="btn primary" id="sf-start">${icon("mesh")} Start a roll call</button>`}</p>
        ${roster || `<p class="note">Nobody on the roster yet. People join by sending <b>!ok</b> to the node, or <b>!join rollcall</b>.</p>`}</div>
      <div class="card"><h3>${icon("messages")} Who gets the alerts</h3>
        <p class="note">SOS, help requests, missing people after a roll call and geofence alerts go to these peers over the mesh${d.sms_ready ? ", and by SMS to the numbers below" : ` (SMS: ${pill("off", "voip.ms bridge off")})`}; phones with ntfy/apprise get them when the internet is up.</p>
        <div class="checks">${peers.map((x) => `<label class="check"><input type="checkbox" class="sf-peer" value="${h(x.hash)}" ${notify.includes(x.hash) ? "checked" : ""}> ${h(x.name)}</label>`).join("") || `<span class="note">No peers known yet.</span>`}</div>
        ${notify.length ? "" : `<p class="note">None ticked: the roster group's admins get them (${(d.notify_to || []).map((x) => h(x.name)).join(", ") || "none yet"}).</p>`}
        <label class="field"><span>SMS to (voip.ms contact names or +1 numbers, comma separated)</span><input type="text" id="sf-sms" value="${h((S.sms_contacts || []).join(", "))}" autocapitalize="none"></label>
        <div class="checks"><span class="note">By SMS:</span>${kinds.map((k) => `<label class="check"><input type="checkbox" class="sf-kind" value="${k}" ${(S.sms_kinds || []).includes(k) ? "checked" : ""}> ${k}</label>`).join("")}</div>
        <p><button class="btn primary" id="sf-save">${icon("check")} Save</button> <button class="btn" id="sf-test">Send a test alert</button></p></div>
      <div class="card"><h3>${icon("map")} Geofences</h3><p class="note">A circle around a place. Beacons, Sideband peers and TAK users that leave (or enter) it raise an alert. Edge jitter is ignored (10% margin).</p>
        <div id="sf-zones"></div>
        <div class="grid2">
          <label class="field"><span>Name</span><input type="text" id="z-name" placeholder="Camp"></label>
          <label class="field"><span>Radius (m)</span><input type="number" id="z-r" value="500" min="10"></label>
          <label class="field"><span>Latitude</span><input type="text" id="z-lat" inputmode="decimal"></label>
          <label class="field"><span>Longitude</span><input type="text" id="z-lon" inputmode="decimal"></label>
          <label class="field"><span>Watch</span><select id="z-watch"><option value="*">everyone</option><option value="beacons">beacons</option><option value="peers">Sideband peers</option>${(d.roster || []).map((r) => `<option value="${h(r.peer)}">${h(r.name)}</option>`).join("")}<option value="beacon:0001">Node001</option><option value="beacon:0002">Node002</option></select></label>
          <label class="field"><span>Alert on</span><select id="z-alert"><option value="exit">leaving</option><option value="enter">entering</option><option value="both">both</option></select></label>
        </div>
        <p><button class="btn" id="z-here">${icon("gps")} Use this node's position</button> <button class="btn primary" id="z-add">Add geofence</button></p></div>
      <div class="card"><h3>${icon("badge")} Recent alerts</h3>${notices || `<p class="note">None yet.</p>`}</div>`;
    const drawZones = () => {
      $("#sf-zones", p).innerHTML = zones.map((z, i) => `<div class="row"><div class="l"><b>${h(z.name)} ${pill(z.enabled === false ? "off" : "on", `${z.alert} · ${Math.round(z.radius_m)} m`)}</b>
          <small><a href="/maps/#${z.lat},${z.lon}" target="_blank" rel="noopener">${(+z.lat).toFixed(5)}, ${(+z.lon).toFixed(5)}</a> · watches ${h((z.watch || []).join(", "))}${(z.subjects || []).length ? " · " + z.subjects.map((s) => `${h(s.name)} ${s.inside ? "inside" : "outside"}`).join(", ") : ""}</small></div>
          <div class="r"><button class="btn small danger" data-zdel="${i}">Remove</button></div></div>`).join("") || `<p class="note">No geofences.</p>`;
      p.querySelectorAll("[data-zdel]").forEach((b) => b.onclick = async () => { zones.splice(+b.dataset.zdel, 1); await save("Geofence removed"); });
    };
    const settings = () => ({
      notify_peers: [...p.querySelectorAll(".sf-peer:checked")].map((c) => c.value),
      sms_contacts: $("#sf-sms", p).value.split(",").map((x) => x.trim()).filter(Boolean),
      sms_kinds: [...p.querySelectorAll(".sf-kind:checked")].map((c) => c.value),
      zones: zones.map(({ subjects, ...z }) => z),
    });
    const save = async (msg) => {
      const r = await api("/api/safety/settings", { settings: settings() });
      if (!r.ok) return toast(r.error || "not saved", true);
      toast(msg || "Saved"); renderSafety(p); refreshOverview();
    };
    drawZones();
    $("#sf-refresh", p).onclick = () => renderSafety(p);
    $("#sf-save", p).onclick = () => save();
    $("#sf-test", p).onclick = async () => { const r = await api("/api/safety/test", {}); toast(r.ok ? `Test sent: mesh ${r.mesh}, SMS ${r.sms}` : (r.error || "failed"), !r.ok); renderSafety(p); };
    if (rc) $("#sf-stop", p).onclick = async () => { if (!(await confirmBox("End the roll call", "Report who has not answered now?", "End it"))) return; const r = await api("/api/safety/rollcall", { stop: true }); toast(r.ok ? `${(r.missing || []).length} not heard from` : r.error, !r.ok); renderSafety(p); };
    else $("#sf-start", p).onclick = async () => {
      const m = +$("#sf-min", p).value || 60;
      if (!(await confirmBox("Start a roll call", `Every roster member gets a message asking them to check in within ${m} minutes.`, "Send it"))) return;
      const r = await api("/api/safety/rollcall", { minutes: m });
      toast(r.ok ? `Sent to ${r.sent} of ${r.members}` : r.error, !r.ok); renderSafety(p); refreshOverview();
    };
    p.querySelectorAll("[data-msg]").forEach((b) => b.onclick = () => { state.prefillTo = b.dataset.msg; location.hash = "#settings/messages"; });
    $("#z-here", p).onclick = async () => {
      const g = await api("/api/gps");
      const f = g.lat != null ? g : g.last_fix || {};
      if (f.lat == null) return toast("This node has no GPS position yet", true);
      $("#z-lat", p).value = (+f.lat).toFixed(5); $("#z-lon", p).value = (+f.lon).toFixed(5);
    };
    $("#z-add", p).onclick = async () => {
      const lat = parseFloat($("#z-lat", p).value), lon = parseFloat($("#z-lon", p).value), r = parseFloat($("#z-r", p).value);
      if (!isFinite(lat) || !isFinite(lon) || !isFinite(r)) return toast("Latitude, longitude and radius are numbers", true);
      zones.push({ name: $("#z-name", p).value.trim() || "Zone", lat, lon, radius_m: r, watch: [$("#z-watch", p).value], alert: $("#z-alert", p).value, enabled: true });
      await save("Geofence added");
    };
  }

  // ---- uplink window, TAK, NomadNet pages, Meshtastic bridge -----------------
  async function renderUplink(p) {
    const d = await api("/api/uplink");
    const U = d.uplink || {}, T = U.tasks || {}, up = U.uplink || {};
    const every = { system: "daily", kiwix: "weekly", maps: "monthly" };
    const label = { system: "System updates (downloaded, not installed)", kiwix: "Wiki archives (ZIM)", maps: "Offline basemap" };
    const result = (k, r) => !r ? "" : k === "system" ? `${(r.os_packages || []).length} OS updates ready${Object.entries(r.pip || {}).map(([n, v]) => ` · ${n} ${v.latest} out (have ${v.installed})`).join("")}`
      : k === "kiwix" ? `${r.checked} checked${(r.updated || []).length ? ` · updated ${r.updated.join(", ")}` : ""}` : `build ${r.build}${r.changed ? " (new)" : ""}`;
    const tasks = Object.keys(every).map((k) => { const t = T[k] || {}; return `<div class="row"><div class="l"><b>${h(label[k])} ${t.error ? pill("bad", "failed") : t.ok_at ? pill("on", "ok") : pill("", "not yet")}</b>
        <small>${every[k]} · ${t.ok_at ? `last done ${ago(t.ok_at)} ago` : "never done"}${t.error ? ` · ${h(t.error)}` : ""}${t.result ? ` · ${h(result(k, t.result))}` : ""}</small></div></div>`; }).join("");
    const tak = d.tak || {}, pages = d.pages || {}, br = d.bridge || {};
    p.innerHTML = `<h2>Uplink</h2><p class="lead">Whenever the internet answers (Starlink or house Wi-Fi), the node fetches what needs it: quakes and disasters (Mesher's feeds, group <b>alerts</b>), updates, wiki archives and the map.</p>
      <div class="card"><h3>${icon("network")} Internet window</h3><div class="kv">
        <span class="k">Now</span><span>${up.checked ? (up.up ? pill("on", "internet up") : pill("off", "no internet")) : pill("", "not checked yet")} ${up.checked ? `checked ${ago(up.checked)} ago` : ""}</span>
        <span class="k">Last seen up</span><span>${up.last_up ? `${ago(up.last_up)} ago` : "never"}</span></div>
        ${tasks}<p><button class="btn primary" id="up-run">${icon("refresh")} Run a pass now</button></p></div>
      <div class="card"><h3>${icon("gps")} TAK (ATAK, iTAK)</h3>${tak.error ? `<p class="note">${pill("off", "not installed")} sudo bash tak/install.sh</p>` : `<div class="kv">
        <span class="k">Mesh SA</span><span>${tak.multicast ? `on, ${h(tak.group)}` : "off"}</span>
        <span class="k">TCP server</span><span class="mono">${h(phoneHost())}:${tak.tcp_port} · ${tak.tcp_clients} connected</span>
        <span class="k">Sent</span><span>${tak.sent} position reports</span></div>
        ${(tak.contacts || []).map((c) => `<div class="row"><div class="l"><b>${h(c.callsign)}</b><small><a href="/maps/#${c.lat},${c.lon}" target="_blank" rel="noopener">${(+c.lat).toFixed(5)}, ${(+c.lon).toFixed(5)}</a> · ${ago(c.received)} ago</small></div></div>`).join("") || `<p class="note">No TAK users heard in the last hour. In ATAK: Settings › Network › Manage Server Connections › add ${h(phoneHost())}:${tak.tcp_port}, TCP.</p>`}`}</div>
      <div class="card"><h3>${icon("wiki")} Pages over LoRa (NomadNet)</h3>${pages.error ? `<p class="note">${pill("off", "not installed")} sudo bash pages/install.sh</p>` : `<div class="kv">
        <span class="k">Node address</span><span class="mono">${h(pages.address)}</span><span class="k">Served</span><span>${pages.served} pages since start</span></div>
        <p class="note">Open it in NomadNet or MeshChat (by the announce, or paste the address): weather, roll call board, alerts, node status and commands, readable over LoRa with no IP network.</p>`}</div>
      <div class="card"><h3>${icon("radio")} Meshtastic / MeshCore bridge</h3><div class="kv">
        <span class="k">Software</span><span>${br.installed ? pill("on", "installed") : pill("off", "not installed")}</span>
        <span class="k">Radio</span><span>${br.radio ? pill("on", "/dev/meshradio0") : pill("off", "none attached")}</span>
        <span class="k">mesh-api</span><span>${h(br.container)}</span></div>
        <p class="note">Attach a Heltec V4 with Meshtastic (or MeshCore) firmware, then on the Pi: <span class="mono">sudo basestation-meshbridge candidates</span> and <span class="mono">sudo basestation-meshbridge on --serial &lt;serial&gt;</span>. Mesh users then talk to Meshtastic channel 0 through the group <b>mesh</b>.</p></div>`;
    $("#up-run", p).onclick = async () => { const r = await api("/api/uplink/run", {}); toast(r.ok ? "Started; it only fetches if the internet answers" : r.error, !r.ok); setTimeout(() => renderUplink(p), 4000); };
  }

  async function renderMessages(p) {
    const d = await api("/api/messages?limit=80");
    const peers = d.peers || [];
    const stPill = (m) => pill(m.state === "delivered" ? "on" : /fail|reject|cancel/.test(m.state || "") ? "bad" : m.state === "sent" || m.state === "received" ? "" : "warn", m.state || "–");
    const rows = (d.messages || []).map((m) => `<div class="row msg ${m.direction}"><div class="l"><b>${m.direction === "in" ? "⇦" : "⇨"} ${h(m.peer_name)} ${stPill(m)}${m.method ? ` <small class="note">${h(m.method)}</small>` : ""}</b>
        <span class="body">${m.title ? `<i>${h(m.title)}</i> ` : ""}${h(m.content || "")}</span>
        <small class="mono">${new Date((m.created || 0) * 1000).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" })} · ${ago(m.created)} ago${m.rssi != null ? ` · ${m.rssi} dBm` : ""}${m.hops != null ? ` · ${m.hops} hop${m.hops === 1 ? "" : "s"}` : ""}${m.error ? ` · ${h(m.error)}` : ""}</small></div>
        <div class="r">${m.direction === "in" ? `<button class="btn small" data-reply="${h(m.peer)}" data-name="${h(m.peer_name)}">Reply</button>` : ""}</div></div>`).join("");
    p.innerHTML = `<h2>Messages</h2><p class="lead">Everything Mesher received or sent as this node, newest first. ${d.error ? `<span class="pill bad">${h(d.error)}</span>` : `${d.today_in} in and ${d.today_out} out in the last 24 h.`}</p>
      <div class="card"><h3>${icon("messages")} Send from this node</h3>
        <label class="field"><span>To (peer, or paste an LXMF address)</span><input type="text" id="mx-to" list="mx-peers" autocapitalize="none" autocomplete="off" placeholder="name or 32-hex address"><datalist id="mx-peers">${peers.map((x) => `<option value="${h(x.hash)}">${h(x.name)}${x.last_seen ? ` · seen ${ago(x.last_seen)} ago` : ""}</option>`).join("")}</datalist></label>
        <label class="field"><span>Message (text only; on LoRa keep it short)</span><textarea id="mx-text" rows="3" style="width:100%;min-height:80px;padding:10px 12px;font:inherit;border:1px solid var(--line);border-radius:10px;background:var(--bg);color:var(--ink)"></textarea></label>
        <div style="display:flex;gap:10px;align-items:center;flex-wrap:wrap"><button class="btn primary" id="mx-send" ${d.error ? "disabled" : ""}>${icon("mesh")} Send</button><span class="note" id="mx-count">0 bytes</span></div></div>
      <div class="card"><h3>${icon("messages")} Recent <span style="flex:1"></span><button class="btn small" id="mx-refresh">${icon("refresh")} Refresh</button></h3>${rows || `<p class="note">${d.error ? "Mesher is not reachable." : "Nothing yet. Peers that message this node appear here; !help gets an answer."}</p>`}</div>`;
    const to = $("#mx-to", p), text = $("#mx-text", p), count = $("#mx-count", p);
    if (state.prefillTo) { to.value = state.prefillTo; state.prefillTo = null; setTimeout(() => text.focus(), 0); }
    const names = Object.fromEntries(peers.map((x) => [x.name.toLowerCase(), x.hash]));
    text.oninput = () => { const n = new TextEncoder().encode(text.value).length; count.textContent = `${n} bytes${n > 500 ? " · long for LoRa" : ""}`; };
    p.querySelectorAll("[data-reply]").forEach((b) => b.onclick = () => { to.value = b.dataset.reply; text.focus(); toast(`Replying to ${b.dataset.name}`); });
    $("#mx-refresh", p).onclick = () => renderMessages(p);
    $("#mx-send", p).onclick = async () => {
      const dest = names[to.value.trim().toLowerCase()] || to.value.trim();
      $("#mx-send", p).disabled = true;
      const r = await api("/api/messages/send", { to: dest, content: text.value });
      $("#mx-send", p).disabled = false;
      if (!r.ok) return toast(r.error, true);
      toast("Handed to Mesher"); text.value = ""; count.textContent = "0 bytes"; renderMessages(p); refreshOverview();
    };
  }

  // ---- traffic: who the radio hears, through which relay, and how busy the channel is ----
  const TR = { window: 86400, loraOnly: true, sel: null, lastEv: 0, timer: null, data: null, iface: null, unit: "rate" };
  const KIND_LABEL = { announce: "Announce", msg_in: "Message in", msg_out: "Message out", beacon: "Beacon" };
  const recency = (t) => { if (!t) return "old"; const s = Date.now() / 1000 - t; return s <= 900 ? "fresh" : s <= 7200 ? "recent" : "old"; };
  const sig = (n) => [n.rssi != null ? `${Math.round(n.rssi)} dBm` : "", n.snr != null ? `${n.snr} dB SNR` : ""].filter(Boolean).join(" · ");
  const nodeName = (n) => n.kind === "relay" ? `relay ${n.hash.slice(0, 6)}` : (n.name || n.hash.slice(0, 8));
  const traffic = (n) => (n.announces || 0) + (n.msgs_in || 0) + (n.msgs_out || 0) + (n.beacons || 0);

  function trLayout(d, width) {
    const all = d.nodes || [];
    const byHash = Object.fromEntries(all.map((n) => [n.hash, n]));
    let shown = all.filter((n) => n.kind !== "relay" && (!TR.loraOnly || n.lora));
    const relays = new Set(shown.filter((n) => n.via).map((n) => n.via));
    shown = shown.concat([...relays].map((r) => byHash[r]).filter(Boolean));
    const top = shown.filter((n) => n.kind === "relay" || !n.via).sort((a, b) => (a.kind === "relay") - (b.kind === "relay") || traffic(b) - traffic(a) || nodeName(a).localeCompare(nodeName(b)));
    // Drawn at roughly its on-screen size, so labels stay readable on a phone.
    const W = Math.round(Math.max(340, Math.min(800, width || 800))), H = W < 560 ? Math.round(W * 1.2) : 560;
    const cx = W / 2, cy = H / 2, outer = Math.min(W, H) / 2 - 30, R = [0, outer * 0.6, outer * 0.82, outer];
    const pos = { self: { x: cx, y: cy } };
    const ringOf = (n) => Math.min(3, Math.max(1, n.hops || 1));
    const step = (Math.PI * 2) / Math.max(1, top.length);
    top.forEach((n, i) => {
      const a = -Math.PI / 2 + step / 2 + i * step, r = R[ringOf(n)];   // half a step off the top: ring labels live there
      pos[n.hash] = { x: cx + r * Math.cos(a), y: cy + r * Math.sin(a), a };
    });
    const kids = {};
    shown.filter((n) => n.via && n.kind !== "relay").forEach((n) => (kids[n.via] = kids[n.via] || []).push(n));
    Object.entries(kids).forEach(([v, list]) => {
      const base = pos[v] ? pos[v].a : 0, spread = Math.min(0.7, step * 0.8);
      list.forEach((n, i) => {
        const a = base + (list.length === 1 ? 0 : (i / (list.length - 1) - 0.5) * spread);
        const r = Math.min(R[3] + 10, R[ringOf(n)] + (ringOf(n) <= ringOf(byHash[v] || { hops: 1 }) ? 60 : 0));
        pos[n.hash] = { x: cx + r * Math.cos(a), y: cy + r * Math.sin(a), a };
      });
    });
    const visible = new Set(shown.map((n) => n.hash));
    const links = (d.links || []).filter((l) => (l.from === "self" || visible.has(l.from)) && visible.has(l.to));
    return { W, H, cx, cy, R, pos, nodes: shown, links, byHash };
  }

  function trSvg(d, L) {
    const self = d.node || {};
    const rings = [1, 2, 3].map((k) => `<circle class="tr-ring" cx="${L.cx}" cy="${L.cy}" r="${L.R[k]}"/><text class="tr-ringlbl" x="${L.cx}" y="${L.cy - L.R[k] - 5}">${k === 3 ? "3+ hops" : k + (k === 1 ? " hop" : " hops")}</text>`).join("");
    const edges = L.links.map((l) => {
      const a = L.pos[l.from], b = L.pos[l.to];
      if (!a || !b) return "";
      const count = (l.announces || 0) + (l.messages || 0) + (l.beacons || 0);
      const w = (1.5 + Math.min(6, Math.log2(1 + count))).toFixed(1);
      return `<line class="tr-edge ${l.lora ? "lora" : "lan"} ${recency(l.last)}" data-edge="${h(l.from)}>${h(l.to)}" x1="${a.x.toFixed(1)}" y1="${a.y.toFixed(1)}" x2="${b.x.toFixed(1)}" y2="${b.y.toFixed(1)}" stroke-width="${w}"><title>${count} packets · ${fmtBytes(l.bytes)} · last ${ago(l.last)} ago</title></line>`;
    }).join("");
    const shape = (n, p) => {
      const cls = `tr-node ${n.kind} ${recency(n.last_heard)}${TR.sel === n.hash ? " sel" : ""}`;
      if (n.kind === "relay") return `<circle class="${cls}" cx="${p.x}" cy="${p.y}" r="9"/>`;
      if (n.kind === "propagation_node") return `<rect class="${cls}" x="${p.x - 13}" y="${p.y - 13}" width="26" height="26" rx="4"/>`;
      if (n.kind === "beacon") return `<rect class="${cls}" x="${p.x - 12}" y="${p.y - 12}" width="24" height="24" rx="3" transform="rotate(45 ${p.x} ${p.y})"/>`;
      return `<circle class="${cls}" cx="${p.x}" cy="${p.y}" r="14"/>`;
    };
    const nodes = L.nodes.map((n) => {
      const p = L.pos[n.hash];
      if (!p) return "";
      const label = nodeName(n), sub = [n.hops != null ? `${n.hops} hop${n.hops === 1 ? "" : "s"}` : "", n.rssi != null ? `${Math.round(n.rssi)} dBm` : ""].filter(Boolean).join(" · ");
      const below = p.y >= L.cy - 4;
      const ty = below ? p.y + 30 : p.y - 34;
      return `<g class="tr-hit" data-node="${h(n.hash)}" tabindex="0" role="button" aria-label="${h(label)}">${shape(n, p)}
        <text class="tr-lbl" x="${p.x}" y="${ty}">${h(label.length > 16 ? label.slice(0, 15) + "…" : label)}</text>${sub ? `<text class="tr-sub" x="${p.x}" y="${ty + 15}">${h(sub)}</text>` : ""}</g>`;
    }).join("");
    const empty = L.nodes.length ? "" : `<text class="tr-empty" x="${L.cx}" y="${L.cy + 70}">${TR.loraOnly ? "Nothing heard over LoRa in this window" : "No nodes heard in this window"}</text>`;
    return `<svg class="tr-map" viewBox="0 0 ${L.W} ${L.H}" role="img" aria-label="Mesh traffic map">${rings}<g>${edges}</g><g id="tr-pulses"></g>
      <g class="tr-self"><path d="M${L.cx} ${L.cy - 22}l19 11v22l-19 11-19-11v-22z"/><text class="tr-lbl self" x="${L.cx}" y="${L.cy + 42}">${h(self.display_name || "this node")}</text></g>${nodes}${empty}</svg>`;
  }

  function trPulses(d, L) {
    const g = document.getElementById("tr-pulses");
    if (!g || matchMedia("(prefers-reduced-motion: reduce)").matches) return;
    const fresh = (d.events || []).filter((e) => e.ts > TR.lastEv).slice(0, 12);
    if (d.events && d.events.length) TR.lastEv = Math.max(TR.lastEv, ...d.events.map((e) => e.ts));
    fresh.forEach((e, i) => {
      const n = L.byHash[e.peer];
      if (!n || !L.pos[e.peer]) return;
      const via = n.via && L.pos[n.via] ? [L.pos[n.via]] : [];
      let pts = [L.pos.self, ...via, L.pos[e.peer]];
      if (e.kind !== "msg_out") pts = pts.reverse();
      const path = "M" + pts.map((p) => `${p.x.toFixed(1)} ${p.y.toFixed(1)}`).join(" L");
      const dot = document.createElementNS("http://www.w3.org/2000/svg", "circle");
      dot.setAttribute("r", "6"); dot.setAttribute("class", `tr-pulse ${e.kind}`);
      const anim = document.createElementNS("http://www.w3.org/2000/svg", "animateMotion");
      anim.setAttribute("dur", "1.4s"); anim.setAttribute("begin", `${i * 0.25}s`); anim.setAttribute("fill", "freeze"); anim.setAttribute("path", path);
      dot.appendChild(anim); g.appendChild(dot);
      setTimeout(() => dot.remove(), 1600 + i * 250);
    });
  }

  // ---- traffic graph: the radio's traffic over time, like a router's bandwidth graph ----
  const fmtRate = (bps) => bps == null ? "–" : bps >= 1e6 ? `${(bps / 1e6).toFixed(2)} Mbps` : bps >= 1e3 ? `${(bps / 1e3).toFixed(bps >= 1e4 ? 0 : 1)} kbps` : `${bps >= 10 ? Math.round(bps) : bps.toFixed(1)} bps`;
  const ifaceName = (s) => { const m = /\[([^\/\]]+)/.exec(s || ""); return m ? m[1] : (s || "–"); };
  function niceMax(v) {
    if (!(v > 0)) return 1;
    const e = Math.pow(10, Math.floor(Math.log10(v))), m = v / e;
    return (m <= 1 ? 1 : m <= 2 ? 2 : m <= 2.5 ? 2.5 : m <= 5 ? 5 : 10) * e;
  }
  function timeTicks(start, end, maxTicks = 7) {
    const steps = [300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200, 86400, 172800];
    const step = steps.find((s) => (end - start) / s <= maxTicks) || 172800;
    const tz = new Date().getTimezoneOffset() * 60;            // ticks fall on round local times
    const ticks = [];
    for (let t = Math.ceil((start - tz) / step) * step + tz; t <= end; t += step) ticks.push(t);
    const opts = step >= 86400 ? { weekday: "short", day: "numeric" } : step >= 3600 ? { hour: "numeric" } : { hour: "2-digit", minute: "2-digit" };
    return { ticks, fmt: (t) => new Date(t * 1000).toLocaleString([], opts) };
  }
  // o = { id, width, height, start, end, bucket, n, yMin, yMax, yFmt, series: [{ cls, label, area, values: [v|null per slot] }] }
  function tsGraph(o) {
    const W = Math.round(o.width), H = o.height || 230, pl = 64, pr = 14, pt = 14, pb = 28, iw = W - pl - pr, ih = H - pt - pb;
    const yMin = o.yMin || 0, span = (o.yMax - yMin) || 1;
    const x = (i) => pl + ((i + 0.5) / o.n) * iw;
    const xt = (t) => pl + ((t - o.start) / (o.end - o.start)) * iw;
    const y = (v) => pt + ih - ((v - yMin) / span) * ih;
    // 4 gridlines unless that gives ragged labels (5 % / 4 = 1.25 %); then 5.
    const roundStep = (st) => { const m = st / Math.pow(10, Math.floor(Math.log10(Math.abs(st) || 1))); return [1, 2, 2.5, 5, 10].some((r) => Math.abs(m - r) < 1e-9); };
    const divs = o.yMin != null && o.yMin !== 0 ? 4 : roundStep(span / 4) ? 4 : 5;
    const grid = Array.from({ length: divs + 1 }, (_, k) => k).map((k) => {
      const v = yMin + (span * k) / divs, yy = y(v).toFixed(1);
      return `<line class="tg-grid" x1="${pl}" x2="${W - pr}" y1="${yy}" y2="${yy}"/><text class="tg-ylbl" x="${pl - 8}" y="${(+yy + 4).toFixed(1)}">${h(o.yFmt(v))}</text>`;
    }).join("");
    const T = timeTicks(o.start, o.end, Math.max(3, Math.min(7, Math.floor(iw / 80))));   // labels need ~80 px each
    const ticks = T.ticks.map((t) => { const xx = xt(t).toFixed(1); return `<line class="tg-grid v" x1="${xx}" x2="${xx}" y1="${pt}" y2="${pt + ih}"/><text class="tg-xlbl" x="${xx}" y="${H - 8}">${h(T.fmt(t))}</text>`; }).join("");
    const paths = o.series.map((s) => {
      // one path per run of samples; a gap (no samples, e.g. Mesher was down) breaks the line
      const runs = []; let run = [];
      s.values.forEach((v, i) => { if (v == null) { if (run.length) runs.push(run); run = []; } else run.push([x(i), y(Math.max(yMin, Math.min(o.yMax, v)))]); });
      if (run.length) runs.push(run);
      return runs.map((r) => {
        const line = "M" + r.map((p) => `${p[0].toFixed(1)} ${p[1].toFixed(1)}`).join(" L");
        const area = s.area ? `<path class="tg-area ${s.cls}" d="${line} L${r[r.length - 1][0].toFixed(1)} ${y(yMin).toFixed(1)} L${r[0][0].toFixed(1)} ${y(yMin).toFixed(1)} Z"/>` : "";
        const dot = r.length === 1 ? `<circle class="tg-dot ${s.cls}" cx="${r[0][0].toFixed(1)}" cy="${r[0][1].toFixed(1)}" r="3"/>` : "";
        return `${area}<path class="tg-line ${s.cls}" d="${line}"/>${dot}`;
      }).join("");
    }).join("");
    const empty = o.series.every((s) => s.values.every((v) => v == null))
      ? `<text class="tg-empty" x="${pl + iw / 2}" y="${pt + ih / 2}">No samples in this window yet</text>` : "";
    return `<div class="tg-wrap" id="${o.id}"><svg class="tg" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="${h(o.label || "graph")}">
      ${grid}${ticks}<line class="tg-axis" x1="${pl}" x2="${W - pr}" y1="${pt + ih}" y2="${pt + ih}"/>${paths}${empty}
      <line class="tg-cross hidden" x1="0" x2="0" y1="${pt}" y2="${pt + ih}"/>
      <rect class="tg-hit" x="${pl}" y="${pt}" width="${iw}" height="${ih}"/></svg><div class="tg-tip hidden"></div></div>`;
  }
  // Crosshair + readout on hover or touch; tip(i) returns the readout HTML for slot i (or "" when it has no data).
  function bindGraph(root, o, tip) {
    const wrap = $("#" + o.id, root);
    if (!wrap) return;
    const svg = $("svg", wrap), hit = $(".tg-hit", wrap), cross = $(".tg-cross", wrap), box = $(".tg-tip", wrap);
    const W = Math.round(o.width), pl = 64, pr = 14, iw = W - pl - pr;
    const show = (ev) => {
      const r = svg.getBoundingClientRect(), sx = (ev.clientX - r.left) * (W / r.width);
      const i = Math.max(0, Math.min(o.n - 1, Math.floor(((sx - pl) / iw) * o.n)));
      const html = tip(i);
      if (!html) { cross.classList.add("hidden"); box.classList.add("hidden"); return; }
      const cx = pl + ((i + 0.5) / o.n) * iw;
      cross.setAttribute("x1", cx); cross.setAttribute("x2", cx); cross.classList.remove("hidden");
      box.innerHTML = html; box.classList.remove("hidden");
      const px = (cx / W) * r.width, bw = box.offsetWidth;
      box.style.left = `${Math.max(4, Math.min(r.width - bw - 4, px + 12 > r.width - bw ? px - bw - 12 : px + 12))}px`;
    };
    const hide = () => { cross.classList.add("hidden"); box.classList.add("hidden"); };
    hit.addEventListener("pointermove", show); hit.addEventListener("pointerdown", show); hit.addEventListener("pointerleave", hide);
  }
  function slotsOf(d, iface) {
    const bucket = d.bucket || 900, start = (d.generated || Date.now() / 1000) - (d.window || TR.window), n = Math.max(1, Math.round((d.window || TR.window) / bucket));
    const slots = new Array(n).fill(null);
    const s = (d.series || []).find((x) => x.interface === iface);
    (s ? s.series : []).forEach((p) => { const i = Math.round((p.t - start) / bucket); if (i >= 0 && i < n) slots[i] = p; });
    return { slots, start, end: start + n * bucket, bucket, n };
  }
  function trafficGraphs(d, width) {
    const ifs = (d.series || []).map((s) => ({ name: s.interface, lora: s.lora }));
    if (!ifs.length) return { html: `<p class="note">No interface samples yet: Mesher records one every minute.</p>`, bind: () => {} };
    if (!ifs.some((i) => i.name === TR.iface)) TR.iface = (ifs.find((i) => i.lora) || ifs[0]).name;
    const S = slotsOf(d, TR.iface), lora = ifs.find((i) => i.name === TR.iface).lora;
    const rate = TR.unit === "rate";
    const val = (p, k) => p == null || p[k] == null ? null : rate ? (p[k] * 8) / S.bucket : p[k];
    const vin = S.slots.map((p) => val(p, rate ? "rx_bytes" : "rx_packets")), vout = S.slots.map((p) => val(p, rate ? "tx_bytes" : "tx_packets"));
    const peak = Math.max(0, ...vin.filter((v) => v != null), ...vout.filter((v) => v != null));
    const fmtV = rate ? fmtRate : (v) => `${v >= 10 ? Math.round(v) : +v.toFixed(1)} pkt`;
    const last = [...S.slots].reverse().find((p) => p);
    const tot = (k) => S.slots.reduce((a, p) => a + ((p && p[k]) || 0), 0);
    const tg = { id: "tg-traffic", label: "Traffic in and out", width, height: 250, start: S.start, end: S.end, bucket: S.bucket, n: S.n,
                 yMax: niceMax(peak * 1.15 || (rate ? 100 : 1)), yFmt: rate ? fmtRate : (v) => `${+v.toFixed(1)}`,
                 series: [{ cls: "in", area: true, values: vin }, { cls: "out", area: true, values: vout }] };
    const loads = S.slots.map((p) => p && p.channel_load), airs = S.slots.map((p) => p && p.airtime), noise = S.slots.map((p) => p && p.noise_floor);
    const chPeak = Math.max(0, ...loads.filter((v) => v != null), ...airs.filter((v) => v != null));
    const ch = { id: "tg-channel", label: "Channel load and airtime", width, height: 170, start: S.start, end: S.end, bucket: S.bucket, n: S.n,
                 yMax: Math.min(100, niceMax(Math.max(5, chPeak * 1.2))), yFmt: (v) => `${+v.toFixed(1)}%`,
                 series: [{ cls: "load", values: loads }, { cls: "air", values: airs }] };
    const nv = noise.filter((v) => v != null);
    const nz = { id: "tg-noise", label: "Noise floor", width, height: 130, start: S.start, end: S.end, bucket: S.bucket, n: S.n,
                 yMin: nv.length ? Math.floor(Math.min(...nv) - 2) : -120, yMax: nv.length ? Math.ceil(Math.max(...nv) + 2) : -100, yFmt: (v) => `${Math.round(v)} dBm`,
                 series: [{ cls: "noise", values: noise }] };
    const when = (i) => new Date((S.start + i * S.bucket) * 1000).toLocaleString([], { weekday: TR.window > 86400 ? "short" : undefined, hour: "2-digit", minute: "2-digit" });
    const stats = [
      ["In now", last ? fmtV(val(last, rate ? "rx_bytes" : "rx_packets")) : "–"], ["Out now", last ? fmtV(val(last, rate ? "tx_bytes" : "tx_packets")) : "–"],
      ["Peak", fmtV(peak)], ["Received", fmtBytes(tot("rx_bytes"))], ["Sent", fmtBytes(tot("tx_bytes"))],
      ["Packets", [`${Math.round(tot("rx_packets")).toLocaleString()} in`, `${Math.round(tot("tx_packets")).toLocaleString()} out`]],
    ].map(([k, v]) => `<div class="stat"><div class="k">${h(k)}</div><div class="v">${Array.isArray(v) ? v.map((x) => `<span>${h(x)}</span>`).join("") : h(String(v))}</div></div>`).join("");
    const chips = ifs.map((i) => `<button class="btn small ${i.name === TR.iface ? "primary" : ""}" data-iface="${h(i.name)}">${h(i.lora ? "LoRa · " : "")}${h(ifaceName(i.name))}</button>`).join("");
    const html = `<div class="tg-tools">${chips}<span style="flex:1"></span>
        <button class="btn small ${rate ? "primary" : ""}" data-unit="rate">Rate</button><button class="btn small ${rate ? "" : "primary"}" data-unit="packets">Packets</button></div>
      <div class="strip tg-stats">${stats}</div>
      ${tsGraph(tg)}<div class="tr-legend"><span><i class="k rx"></i>in (received)</span><span><i class="k tx"></i>out (sent)</span><span class="note">${h(ifaceName(TR.iface))} · ${Math.round(S.bucket / 60)} min per point</span></div>
      <h4 class="tg-sub">Channel${lora ? "" : " (radio figures come from RNode interfaces only)"}</h4>
      ${tsGraph(ch)}<div class="tr-legend"><span><i class="k load"></i>channel load</span><span><i class="k air"></i>airtime used by this node</span></div>
      ${lora ? `${tsGraph(nz)}<div class="tr-legend"><span><i class="k noise"></i>noise floor</span></div>` : ""}`;
    const bind = (root) => {
      bindGraph(root, tg, (i) => { const p = S.slots[i]; return p ? `<b>${h(when(i))}</b><br><i class="k rx"></i> in ${h(fmtV(vin[i]))}<br><i class="k tx"></i> out ${h(fmtV(vout[i]))}<br><small>${p.rx_packets || 0} / ${p.tx_packets || 0} packets · ${h(fmtBytes(p.rx_bytes))} / ${h(fmtBytes(p.tx_bytes))}</small>` : ""; });
      bindGraph(root, ch, (i) => { const p = S.slots[i]; return p && (p.channel_load != null || p.airtime != null) ? `<b>${h(when(i))}</b><br>load ${p.channel_load ?? "–"}% · airtime ${p.airtime ?? "–"}%` : ""; });
      if (lora) bindGraph(root, nz, (i) => { const p = S.slots[i]; return p && p.noise_floor != null ? `<b>${h(when(i))}</b><br>noise floor ${p.noise_floor} dBm` : ""; });
      root.querySelectorAll("[data-iface]").forEach((b) => b.onclick = () => { TR.iface = b.dataset.iface; renderTraffic(root); });
      root.querySelectorAll("[data-unit]").forEach((b) => b.onclick = () => { TR.unit = b.dataset.unit; renderTraffic(root); });
    };
    return { html, bind };
  }

  function trDetail(d, L) {
    const n = TR.sel && L.byHash[TR.sel];
    if (!n) return `<p class="note">Tap a node on the map for its link details.</p>`;
    const via = n.via ? L.byHash[n.via] : null;
    const kv = [
      ["Kind", { peer: "Peer (LXMF)", propagation_node: "Propagation node", beacon: "BaseStation beacon", relay: "Relay (transport node)" }[n.kind] || n.kind],
      ["Address", n.kind === "beacon" ? n.hash.slice(7).toUpperCase() : n.hash],
      ["Hops", n.hops ?? "–"], ["Reached", via ? `through ${nodeName(via)}` : (n.kind === "relay" ? "–" : "directly")],
      ["Interface", n.interface || "–"], ["Last heard", n.last_heard ? `${ago(n.last_heard)} ago` : "–"],
      ["Signal", sig(n) || "not reported on this link"],
      ["Announces", n.announces || 0], ["Messages", `${n.msgs_in || 0} in · ${n.msgs_out || 0} out`], ["Beacons", n.beacons || 0],
      ["Data", `${fmtBytes(n.bytes_in)} in · ${fmtBytes(n.bytes_out)} out`],
    ];
    const pos = n.position;
    return `<div class="kv">${kv.map(([k, v]) => `<span class="k">${h(k)}</span><span class="${k === "Address" || k === "Interface" ? "mono" : ""}">${h(String(v))}</span>`).join("")}</div>
      <div class="actions" style="justify-content:flex-start;margin-top:12px">
        ${n.kind === "peer" ? `<button class="btn primary small" id="tr-msg">${icon("messages")} Message</button>` : ""}
        ${pos ? `<a class="btn small" href="/maps/#${pos.lat.toFixed(5)},${pos.lon.toFixed(5)}" target="_blank" rel="noopener">${icon("map")} On the map</a>` : ""}</div>`;
  }

  async function renderTraffic(p) {
    clearInterval(TR.timer);
    const d = await api(`/api/traffic?window=${TR.window}`);
    TR.data = d;
    const width = Math.max(300, p.clientWidth - 64);
    const win = [[3600, "1 h"], [21600, "6 h"], [86400, "24 h"], [604800, "7 d"]].map(([w, t]) => `<button class="btn small ${TR.window === w ? "primary" : ""}" data-win="${w}">${t}</button>`).join("");
    const G = d.error ? null : trafficGraphs(d, width);
    const L = d.error ? null : trLayout(d, width);
    const heard = (d.nodes || []).filter((n) => n.kind !== "relay" && (!TR.loraOnly || n.lora));
    const evs = (d.events || []).filter((e) => !TR.loraOnly || e.lora).slice(0, 20).map((e) => {
      const n = L && L.byHash[e.peer];
      return `<div class="row"><div class="l"><b>${h(KIND_LABEL[e.kind] || e.kind)} · ${h(n ? nodeName(n) : e.peer.slice(0, 10))}</b><small class="mono">${ago(e.ts)} ago${e.hops != null ? ` · ${e.hops} hop${e.hops === 1 ? "" : "s"}` : ""}${e.rssi != null ? ` · ${Math.round(e.rssi)} dBm` : ""}${e.snr != null ? ` · ${e.snr} dB` : ""}${e.bytes ? ` · ${fmtBytes(e.bytes)}` : ""}</small></div><div class="r">${pill(e.lora ? "on" : "", e.lora ? "LoRa" : "LAN")}</div></div>`;
    }).join("");
    p.innerHTML = `<h2>Traffic</h2><p class="lead">What the radio sends and receives over time, and how busy the channel is. ${d.error ? `<span class="pill bad">${h(d.error)}</span>` : "Live: updates every 15 s."}</p>
      <div class="card" id="tr-root"><h3>${icon("traffic")} Network traffic <span style="flex:1"></span>${win}</h3>
        ${G ? G.html : `<p class="note">Mesher is not reachable, so there is no traffic to show.</p>`}</div>
      <div class="card"><h3>${icon("mesh")} Nodes heard <span style="flex:1"></span><label class="tr-toggle"><input type="checkbox" id="tr-lora" ${TR.loraOnly ? "checked" : ""}> LoRa only</label></h3>
        ${L ? `<p class="note">${heard.length} heard in this window · this node in the centre, rings by hop count, relayed nodes behind their relay. <span class="tr-key"><i class="k fresh"></i>15 min <i class="k recent"></i>2 h <i class="k old"></i>older · line width = traffic</span></p>${trSvg(d, L)}<div id="tr-detail">${trDetail(d, L)}</div>` : ""}</div>
      <div class="card"><h3>${icon("radio")} Recent radio events</h3>${evs || `<p class="note">${TR.loraOnly ? "No LoRa events yet in this window." : "No events yet."}</p>`}</div>`;
    p.querySelectorAll("[data-win]").forEach((b) => b.onclick = () => { TR.window = +b.dataset.win; renderTraffic(p); });
    $("#tr-lora", p).onchange = (e) => { TR.loraOnly = e.target.checked; renderTraffic(p); };
    if (G) G.bind(p);
    if (!L) return;
    const bindDetail = () => {
      const m = $("#tr-msg", p);
      if (m) m.onclick = () => { state.prefillTo = TR.sel; location.hash = "#settings/messages"; };
    };
    p.querySelectorAll("[data-node]").forEach((g) => {
      const pick = () => {
        TR.sel = TR.sel === g.dataset.node ? null : g.dataset.node;
        p.querySelectorAll(".tr-node.sel").forEach((x) => x.classList.remove("sel"));
        if (TR.sel) g.querySelector(".tr-node").classList.add("sel");
        $("#tr-detail", p).innerHTML = trDetail(d, L); bindDetail();
      };
      g.onclick = pick; g.onkeydown = (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(); } };
    });
    bindDetail();
    if (!TR.lastEv) TR.lastEv = Math.max(0, ...(d.events || []).map((e) => e.ts));
    else trPulses(d, L);
    TR.timer = setInterval(() => {
      if (!document.body.contains($("#tr-root", p)) || state.section !== "traffic" || document.hidden) return clearInterval(TR.timer);
      if (p.querySelector(".tg-tip:not(.hidden)")) return;   // do not yank the graph from under a finger
      renderTraffic(p).catch(() => {});
    }, 15000);
  }

  async function renderWeather(p) {
    const d = await api("/api/weather");
    if (d.error) throw new Error(d.error);
    const S = d.summary || {}, P = S.products || {}, F = d.forecast;
    // Failed layers have no entry in tiles.layers; the job lists every configured name in tiles.names.
    const layerName = (k) => ((S.tiles || {}).names || {})[k] || k.charAt(0).toUpperCase() + k.slice(1);
    const provider = (src) => /GIBS/i.test(src || "") ? "NASA GIBS" : /RainViewer/i.test(src || "") ? "RainViewer" : (src || "");
    const age = d.has_data ? (d.age_minutes >= 60 ? `${Math.floor(d.age_minutes / 60)} h ${d.age_minutes % 60} min` : `${d.age_minutes} min`) : "";
    const prod = (k, label) => `<span class="k">${h(label)}</span><span>${P[k] === true ? pill("on", "ok") : P[k] === null ? pill("", "out of season") : P[k] === false ? pill("bad", (S.errors || {})[k] || "failed") : pill("", "–")}</span>`;
    const dirs = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
    const compass = (deg) => deg == null ? "" : dirs[Math.floor(((deg + 22.5) % 360) / 45)];
    const days = F && F.days ? F.days.map((x) => `<tr><td>${h(x.date.slice(5))}</td><td>${x.rain_pct}% · ${Math.round(x.rain_mm)} mm</td><td>${Math.round(x.tmin)}–${Math.round(x.tmax)} °C</td><td>${Math.round(x.wind_kmh)} km/h ${compass(x.wind_dir)}</td><td>${x.uv ?? "–"}</td><td>${h(x.sunrise)}–${h(x.sunset)}</td></tr>`).join("") : "";
    const cur = F && F.current && F.current.temperature_2m != null ? `${F.current.temperature_2m} °C, humidity ${F.current.relative_humidity_2m}%, wind ${F.current.wind_speed_10m} km/h ${compass(F.current.wind_direction_10m)}` : "";
    p.innerHTML = `<h2>Weather</h2><p class="lead">Downloaded three times a day (${h((d.slots || []).join(", "))} local time) when the uplink answers, kept on the SD card, pushed to LoRa as a 200-byte digest.</p>
      <div class="grid2">
      <div class="card"><h3>${icon("weather")} Last download</h3><div class="kv">
        <span class="k">Status</span><span>${d.has_data ? pill(d.stale ? "warn" : "on", d.stale ? `stale, ${age} old` : `${age} old`) : pill("bad", "no download yet")}</span>
        <span class="k">Run</span><span class="mono">${h(S.stamp || "–")} ${S.position ? `<small class="note">${h(S.position.label || (S.position.kind === "gps" ? "GPS position" : "fixed position"))} ${S.position.lat.toFixed(3)}, ${S.position.lon.toFixed(3)}${S.refreshed === "moved" ? " · forecast refreshed after a move" : ""}</small>` : ""}</span>
        <span class="k">Timer</span><span>${pill(d.timer === "active" ? "on" : "bad", d.timer)} <small class="note">next ${h(d.next_run || "–")}</small></span>
        ${prod("forecast", "Forecast (Open-Meteo)")}${prod("imn", "IMN bulletin")}${prod("nhc", "NHC tropical outlook")}${prod("goes", "GOES satellite still")}${prod("tiles", "Map layers")}
      </div>
      ${S.tiles && S.tiles.layers ? `<ul class="layers">${Object.entries(S.tiles.layers).map(([k, l]) => `<li><b>${h(l.name || layerName(k))}</b><small class="note" title="${h(l.source || "")}">${l.frames && l.frames.length > 1 ? `${l.frames.length} frames · ` : ""}${l.tiles} tiles to zoom ${l.maxzoom}${l.missing ? ` · ${l.missing} missing` : ""} · ${h(provider(l.source))}</small></li>`).join("")}${Object.entries((S.tiles.errors) || {}).map(([k, e]) => `<li><b>${h(layerName(k))}</b>${pill("bad", e)}</li>`).join("")}</ul>` : ""}<p style="margin-top:12px"><button class="btn primary" id="wx-run">${icon("refresh")} Download now</button> <a class="btn" href="/maps/" target="_blank" rel="noopener">${icon("map")} Map with Weather layer</a></p>
        <div class="log hidden" id="wx-log" style="margin-top:12px"></div></div>
      <div class="card"><h3>${icon("mesh")} Digest sent to LoRa</h3>${d.digest ? `<p class="mono" style="font-size:15px">${h(d.digest)}</p><p class="note">${new TextEncoder().encode(d.digest).length} bytes · posted to the Mesher group <b>weather</b> when the forecast changes; any node can send <b>!weather</b> for it, or <b>!weather on</b> to subscribe (${(d.state || {}).posted ? "last run posted" : "last run not posted"}).</p>` : `<p class="note">No digest yet.</p>`}
        ${d.goes ? `<h3 style="margin-top:14px">${icon("gps")} GOES-East, Central America</h3><a href="/weather/latest/goes.jpg" target="_blank"><img alt="GOES-East GeoColor" src="/weather/latest/goes.jpg?${h(S.stamp || "")}" style="width:100%;height:auto;border-radius:10px;border:1px solid var(--line)"></a>` : ""}</div>
      </div>
      ${F ? `<div class="card"><h3>${icon("weather")} Forecast, 3 days</h3>${cur ? `<p>Now: ${h(cur)}</p>` : ""}<div style="overflow:auto"><table class="tbl"><thead><tr><th>Day</th><th>Rain</th><th>Temp</th><th>Wind</th><th>UV</th><th>Sun</th></tr></thead><tbody>${days}</tbody></table></div><p class="note">Open-Meteo for ${F.lat}, ${F.lon}. Full text: <a href="/weather/latest/report.txt" target="_blank">report.txt</a></p></div>` : ""}
      ${d.imn ? `<div class="card"><h3>${icon("wiki")} IMN regional report <small class="note">(in Spanish, as published)</small></h3><pre class="pre">${h(d.imn.slice(0, 4000))}</pre></div>` : ""}
      ${d.nhc ? `<div class="card"><h3>${icon("radio")} NHC tropical outlook</h3><pre class="pre">${h(d.nhc.slice(0, 5000))}</pre></div>` : ""}`;
    $("#wx-run", p).onclick = async () => {
      const log = $("#wx-log", p); log.classList.remove("hidden"); log.textContent = ""; $("#wx-run", p).disabled = true;
      const r = await api("/api/weather/run", {});
      if (!r.ok) { $("#wx-run", p).disabled = false; return toast(r.error, true); }
      try { await job(r.job, (l) => { log.textContent += l + "\n"; log.scrollTop = log.scrollHeight; }); toast("Weather updated"); } catch (e) { toast(e.message, true); }
      renderWeather(p); refreshOverview();
    };
  }

  async function renderNetwork(p) {
    const d = await api("/api/network");
    if (d.error) throw new Error(d.error);
    const T = d.tiers, L = d.link;
    // Unix times (e.g. "since") as a local date with its age; booleans as yes/no.
    const propValue = (v) => {
      if (typeof v === "boolean") return v ? "yes" : "no";
      if (typeof v === "number" && v > 1e9 && v < 4e9) {
        const s = Math.max(0, Date.now() / 1000 - v);
        const age = s < 5400 ? `${Math.round(s / 60)} min` : s < 172800 ? `${Math.round(s / 3600)} h` : `${Math.round(s / 86400)} days`;
        return `${new Date(v * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })} (${age} ago)`;
      }
      return String(v);
    };
    const st = (s) => (s === "off" ? "" : s);
    const tier = (k) => `<div class="tier ${T[k].state}"><div class="tl">${k}</div><div class="tb"><b>${h(T[k].label)}</b><small>${h(T[k].via)}</small>${pill(st(T[k].state), T[k].detail)}</div></div>`;
    const qrBtn = (text, label, note) => text ? `<button class="btn small" data-qrtext="${h(text)}" data-qrlabel="${h(label)}" data-qrnote="${h(note || "")}">QR</button>` : "";
    const lora = d.lora, lan = d.lan, tcp = d.tcp, prop = d.propagation;
    const propKv = prop ? Object.entries(prop).filter(([k, v]) => typeof v !== "object" && v !== null).slice(0, 5)
      .map(([k, v]) => `<span class="k">${h(k.replace(/_/g, " "))}</span><span class="mono">${h(propValue(v))}</span>`).join("") : "";
    p.innerHTML = `<h2>Network</h2><p class="lead">PACE: Primary Wi-Fi, Alternate HaLow, Contingency LoRa, Emergency beacon. All four stay live; what changes per tier is what you can afford to send.</p>
      <div class="tiers">${["P", "A", "C", "E"].map(tier).join("")}</div>
      <div class="grid2">
      <div class="card"><h3>${icon("wifi")} Uplink</h3><div class="kv">
        <span class="k">Link</span><span>${L.connected ? pill("on", `${L.connection || L.device} (${L.type})`) : pill("bad", L.wifi_enabled ? "not connected" : "Wi-Fi radio off")}</span>
        ${L.ssid ? `<span class="k">Network</span><span>${h(L.ssid)} ${bars(L.signal)} <small class="note">${h(L.band)} · ${L.signal}%</small></span>` : ""}
        <span class="k">Address</span><span class="mono">${h(L.ip || "–")}</span>
        <span class="k">Gateway</span><span class="mono">${h(L.gateway || "–")} ${L.gateway ? pill(L.gateway_ok ? "on" : "bad", L.gateway_ok ? "answers" : "no answer") : ""}</span>
      </div><p class="note" style="margin-top:10px">BaseStation900 is the access point for Wi-Fi and HaLow; this node is a client on its network. When it goes dark there is no Wi-Fi: users fall to LoRa, and the console is reachable only by an ethernet cable into the node.</p></div>
      <div class="card"><h3>${icon("mesh")} Mesh entry points</h3><div class="kv">
        <span class="k">LAN discovery</span><span>${lan ? pill(lan.status === "up" ? "on" : "warn", lan.status) : pill("", "–")} <small class="note">${lan?.peers ?? 0} peers</small></span>
        <span class="k">TCP entry</span><span class="mono">${h(d.mesh_entry)} ${tcp ? pill(tcp.status === "up" ? "on" : "warn", `${tcp.clients ?? 0} clients`) : ""} ${qrBtn(d.mesh_entry, "Reticulum TCP entry", "Sideband: add a TCP Client interface with this host and port.")}</span>
        <span class="k">LoRa</span><span>${lora ? pill(lora.status === "up" ? "on" : "warn", lora.status) + ` <small class="note">${lora.bitrate ? (lora.bitrate / 1000).toFixed(2) + " kbps · " : ""}noise ${lora.noise_floor ?? "–"} dBm · airtime ${lora.airtime_short ?? "–"}%</small>` : pill("bad", "no RNode")}</span>
        <span class="k">LXMF address</span><span class="mono">${h(d.lxmf || "–")} ${qrBtn(d.lxmf ? "lxma://" + d.lxmf : "", "Sideband", "Scan in Sideband (Conversations, +).")} ${qrBtn(d.ratspeak_card, "Ratspeak", "Ratspeak: Contacts, scan.")}</span>
        <span class="k">Propagation node</span><span>${prop ? pill("on", "hosted") : pill("", "off")}</span>${propKv}
      </div><p class="note" style="margin-top:10px">Sideband users: select this node as propagation node and enable "try propagation if direct delivery fails". Messages composed out of range then sync the moment the radio hears the node again.</p></div>
      </div>
      <div class="card"><h3>${icon("grid")} Doors into ${h(d.host)}</h3>${d.endpoints.map((e) => `<div class="row"><div class="l"><b>${h(e.label)} ${pill(e.up ? "on" : "bad", e.up ? "up" : "down")}</b><small class="mono">${h(e.url || "port " + e.port)}</small></div>
        <div class="r">${e.url && /^https?:/.test(e.url) ? `<a class="btn small" href="${h(e.url)}" target="_blank" rel="noopener">Open</a>` : ""}${qrBtn(e.url, e.label)}</div></div>`).join("")}
        <p class="note">Probed on this node; "up" means something is listening. All of them are open to the trusted LAN, including HaLow clients of BaseStation900.</p></div>
      <div class="card"><h3>${icon("phone")} Set up a device</h3><p>Step-by-step pages for Sideband (Android, laptop), Ratspeak and the HaLow kit, plus the yes/no flowcharts. No login needed, so a new person can read them from their phone first.</p>
        <p><a class="btn primary" href="/manuals/clients/" target="_blank" rel="noopener">${icon("wiki")} Client kit</a> <a class="btn" href="/manuals/clients/flowcharts.html" target="_blank" rel="noopener">Flowcharts</a></p></div>`;
    p.querySelectorAll("[data-qrtext]").forEach((b) => b.onclick = () => showQrText(b.dataset.qrtext, b.dataset.qrlabel, b.dataset.qrnote));
  }

  async function renderWifi(p, rescan = true) {
    const d = await api(`/api/wifi?rescan=${rescan ? 1 : 0}`);
    const nets = d.networks || [];
    p.innerHTML = `<h2>Wi-Fi</h2><p class="lead">Ethernet stays the main link when plugged in; Wi-Fi is for the vehicle and the field.</p>
      <div class="card"><h3>${icon("wifi")} Networks <span style="flex:1"></span><button class="btn small" id="wf-scan">${icon("refresh")} Scan</button></h3>
      ${nets.length ? nets.map((n) => `<div class="row"><div class="l"><b>${h(n.ssid)} ${n.in_use ? pill("on", "connected") : n.saved ? pill("", "saved") : ""}</b><small>${h(n.band)} · ${h(n.security)}</small></div>
        <div class="r">${bars(n.signal)}${n.in_use ? "" : `<button class="btn small primary" data-join="${h(n.ssid)}" data-sec="${h(n.security)}">Join</button>`}${n.saved ? `<button class="btn small" data-forget="${h(n.ssid)}">Forget</button>` : ""}</div></div>`).join("")
        : `<p class="note">No networks seen. ${h(d.error || "")}</p>`}</div>
      <div class="card"><h3>${icon("lock")} Join a hidden network</h3>
        <label class="field"><span>Network name</span><input type="text" id="wf-ssid" autocapitalize="none"></label>
        <label class="field"><span>Password</span><input type="password" id="wf-pw"></label>
        <button class="btn primary" id="wf-join-hidden">Join</button></div>`;
    $("#wf-scan", p).onclick = () => renderWifi(p, true);
    p.querySelectorAll("[data-join]").forEach((b) => b.onclick = () => joinWifi(p, b.dataset.join, b.dataset.sec !== "open"));
    p.querySelectorAll("[data-forget]").forEach((b) => b.onclick = async () => {
      if (!(await confirmBox("Forget network", `Remove the saved network "${b.dataset.forget}"?`, "Forget", true))) return;
      const r = await api("/api/wifi/forget", { name: b.dataset.forget }); toast(r.ok ? "Forgotten" : r.error, !r.ok); renderWifi(p, false);
    });
    $("#wf-join-hidden", p).onclick = () => doJoin(p, $("#wf-ssid", p).value.trim(), $("#wf-pw", p).value);
  }
  function joinWifi(p, ssid, secured) {
    if (!secured) return doJoin(p, ssid, "");
    const m = modal(`<h3>Join ${h(ssid)}</h3><label class="field"><span>Password</span><input type="password" id="m-pw" autofocus></label><div class="actions"><button class="btn" id="m-no">Cancel</button><button class="btn primary" id="m-ok">Join</button></div>`);
    $("#m-no", m).onclick = closeModal;
    $("#m-ok", m).onclick = () => { const pw = $("#m-pw", m).value; closeModal(); doJoin(p, ssid, pw); };
    $("#m-pw", m).onkeydown = (e) => { if (e.key === "Enter") $("#m-ok", m).click(); };
  }
  async function doJoin(p, ssid, pw) {
    if (!ssid) return toast("Network name is empty", true);
    toast(`Joining ${ssid}…`);
    const r = await api("/api/wifi/connect", { ssid, password: pw });
    toast(r.ok ? `Connected to ${ssid}` : `Could not join: ${r.error}`, !r.ok);
    renderWifi(p, false);
    refreshOverview();
  }

  async function renderBluetooth(p, scanned) {
    const d = await api("/api/bluetooth");
    p.innerHTML = `<h2>Bluetooth</h2><p class="lead">Pair a keyboard, a phone or a headset with this node.</p>
      <div class="card"><div class="row"><div class="l"><b>Bluetooth radio</b><small>${d.present ? "adapter present" : "no adapter"}</small></div><div class="r"><button class="switch ${d.powered ? "on" : ""}" id="bt-power" aria-label="Bluetooth power"></button></div></div></div>
      <div class="card"><h3>${icon("check")} Paired devices</h3>${d.paired.length ? d.paired.map((x) => `<div class="row"><div class="l"><b>${icon(x.icon)} ${h(x.name)} ${x.connected ? pill("on", "connected") : pill("", "not connected")}</b><small class="mono">${h(x.mac)}</small></div>
        <div class="r">${x.connected ? `<button class="btn small" data-bt="disconnect" data-mac="${x.mac}">Disconnect</button>` : `<button class="btn small primary" data-bt="connect" data-mac="${x.mac}">Connect</button>`}<button class="btn small danger" data-bt="remove" data-mac="${x.mac}">Remove</button></div></div>`).join("") : `<p class="note">Nothing paired yet.</p>`}</div>
      <div class="card"><h3>${icon("bluetooth")} Nearby <span style="flex:1"></span><button class="btn small primary" id="bt-scan" ${d.powered ? "" : "disabled"}>${icon("refresh")} Scan 12 s</button></h3>
        <p class="note">Put the device in pairing mode first (keyboards: hold the Bluetooth key until the light blinks fast), then scan.</p><div id="bt-found">${scanned ? "" : ""}</div></div>`;
    $("#bt-power", p).onclick = async (e) => { const on = !e.currentTarget.classList.contains("on"); const r = await api("/api/bluetooth/power", { on }); toast(r.ok ? (on ? "Bluetooth on" : "Bluetooth off") : r.error, !r.ok); renderBluetooth(p); };
    p.querySelectorAll("[data-bt]").forEach((b) => b.onclick = async () => {
      if (b.dataset.bt === "remove" && !(await confirmBox("Remove device", "Unpair this device?", "Remove", true))) return;
      const r = await api("/api/bluetooth/action", { action: b.dataset.bt, mac: b.dataset.mac }); toast(r.ok ? "Done" : r.error, !r.ok); renderBluetooth(p);
    });
    $("#bt-scan", p).onclick = async () => {
      const box = $("#bt-found", p); box.innerHTML = `<p class="note">Scanning…</p>`; $("#bt-scan", p).disabled = true;
      const s = await api("/api/bluetooth/scan");
      $("#bt-scan", p).disabled = false;
      const devs = (s.devices || []).filter((x) => !x.paired);
      box.innerHTML = devs.length ? devs.map((x) => `<div class="row"><div class="l"><b>${icon(x.icon)} ${h(x.name)}</b><small class="mono">${h(x.mac)}</small></div><div class="r"><button class="btn small primary" data-pair="${x.mac}" data-name="${h(x.name)}">Pair</button></div></div>`).join("") : `<p class="note">Nothing new found. Is the device in pairing mode and close by?</p>`;
      box.querySelectorAll("[data-pair]").forEach((b) => b.onclick = () => pairDevice(p, b.dataset.pair, b.dataset.name));
    };
  }
  async function pairDevice(p, mac, name) {
    const m = modal(`<h3>Pairing ${h(name)}</h3><div id="pk" class="passkey">······</div><p class="note" id="pk-note">Waiting for the device…</p>
      <div id="pk-in" class="hidden" style="display:flex;gap:8px;margin:8px 0"><input type="text" inputmode="numeric" pattern="[0-9]*" id="pk-pin" placeholder="PIN shown on the device" maxlength="6" autocomplete="off"><button class="btn primary" id="pk-send">Send</button></div>
      <div class="log" id="pk-log"></div><div class="actions"><button class="btn" id="m-no">Close</button></div>`);
    $("#m-no", m).onclick = () => { closeModal(); renderBluetooth(p); };
    const r = await api("/api/bluetooth/pair", { mac });
    if (!r.ok) { $("#pk-note", m).textContent = r.error; return; }
    const sendPin = async () => {
      const pin = $("#pk-pin", m).value.trim();
      if (!/^[0-9]{4,6}$/.test(pin)) return toast("Enter the 4 to 6 digit PIN", true);
      const x = await api(`/api/job/${r.job}/input`, { value: pin });
      if (!x.ok) toast(x.error, true); else { $("#pk-in", m).classList.add("hidden"); $("#pk-note", m).textContent = "PIN sent, pairing…"; }
    };
    $("#pk-send", m).onclick = sendPin;
    $("#pk-pin", m).onkeydown = (e) => { if (e.key === "Enter") sendPin(); };
    try {
      await job(r.job, (line) => {
        const mk = line.match(/^PASSKEY (\d{6})/);
        if (mk) { $("#pk", m).textContent = mk[1]; $("#pk-note", m).textContent = "Type this passkey on the keyboard and press Enter."; }
        else if (line === "NEED_PIN") { $("#pk", m).textContent = "PIN?"; $("#pk-note", m).textContent = "The device is showing a PIN on its screen. Type it here."; $("#pk-in", m).classList.remove("hidden"); $("#pk-pin", m).focus(); }
        else if (line === "paired") $("#pk-note", m).textContent = "Paired. Connecting…";
        else if (line === "connected") { $("#pk-note", m).textContent = "Connected."; $("#pk", m).textContent = "✓"; }
        else if (line.startsWith("bonded and released")) { $("#pk-note", m).textContent = "Bonded. Reticulum will connect to this RNode itself once its ble:// interface is enabled (Radio page)."; $("#pk", m).textContent = "✓"; }
        $("#pk-log", m).textContent += line + "\n";
      });
    } catch (e) { $("#pk-note", m).textContent = e.message; }
  }

  async function renderRadio(p) {
    const d = await api("/api/radio");
    const ifs = d.interfaces || [];
    const rn = ifs.find((i) => i.type === "RNodeInterface");
    p.innerHTML = `<h2>Radio</h2><p class="lead">The LoRa RNode and the BaseStation beacon settings stored on the board.</p>
      <div class="grid2">
      <div class="card"><h3>${icon("radio")} RNode</h3><div class="kv">
        <span class="k">USB device</span><span>${d.present ? pill("on", d.device) : pill("bad", "not plugged in")}</span>
        <span class="k">rnsd</span><span>${pill(d.rnsd === "active" ? "on" : "bad", d.rnsd)}</span>
        <span class="k">Mesher</span><span>${pill(d.mesher === "active" ? "on" : "bad", d.mesher)}</span>
        <span class="k">Beacon logger</span><span>${pill(d.receiver === "active" ? "on" : "bad", d.receiver)}</span>
        ${rn ? `<span class="k">LoRa link</span><span>${pill(rn.status === "up" ? "on" : "warn", rn.status)}</span>
        <span class="k">Noise floor</span><span class="mono">${rn.noise_floor != null ? rn.noise_floor + " dBm" : "–"}</span>
        <span class="k">Airtime / load</span><span class="mono">${rn.airtime_short != null ? rn.airtime_short + "% / " + rn.channel_load_short + "%" : "–"}</span>
        <span class="k">Traffic</span><span class="mono">${fmtBytes(rn.rx_bytes)} in · ${fmtBytes(rn.tx_bytes)} out</span>` : ""}
        ${d.mesher_status ? `<span class="k">LXMF address</span><span class="mono">${h(d.mesher_status.lxmf_address)}</span>
        <span class="k">Peers / beacons</span><span class="mono">${d.mesher_status.counts.peers} / ${d.mesher_status.counts.beacons}</span>` : ""}
      </div></div>
      <div class="card"><h3>${icon("mesh")} Interfaces</h3>${ifs.length ? ifs.map((i) => `<div class="row"><div class="l"><b>${h(i.name)}</b><small>${h(i.type)}</small></div><div class="r">${pill(i.status === "up" ? "on" : "warn", i.status)}</div></div>`).join("") : `<p class="note">Mesher not reachable.</p>`}</div>
      </div>
      ${d.mesher_status ? `<div class="card"><h3>${icon("mesh")} Join this node from a phone</h3>
        <div class="grid2" style="align-items:start">
          <div style="text-align:center"><img alt="Sideband QR" src="/api/qr.svg?text=lxma://${h(d.mesher_status.lxmf_address)}" style="width:min(240px,80vw);height:auto;background:#fff;padding:10px;border-radius:12px;border:1px solid var(--line)"><p class="note"><b>Sideband</b> · lxma:// link</p></div>
          <div style="text-align:center">${d.ratspeak_card ? `<img alt="Ratspeak contact card QR" src="/api/qr.svg?text=${encodeURIComponent(d.ratspeak_card)}" style="width:min(240px,80vw);height:auto;background:#fff;padding:10px;border-radius:12px;border:1px solid var(--line)"><p class="note"><b>Ratspeak</b> · contact card (name, address, identity, key)</p>` : `<img alt="plain address QR" src="/api/qr.svg?text=${h(d.mesher_status.lxmf_address)}" style="width:min(240px,80vw);height:auto;background:#fff;padding:10px;border-radius:12px;border:1px solid var(--line)"><p class="note"><b>Other clients</b> · plain address (Ratspeak card unavailable)</p>`}</div>
        </div>
        <p><b>${h(d.mesher_status.display_name)}</b> <span class="mono" style="word-break:break-all;font-size:15px">${h(d.mesher_status.lxmf_address)}</span> <button class="btn small" id="rd-copy">Copy</button></p>
        <p class="note">Sideband: Conversations, +, scan the left code. Ratspeak: Contacts, scan the right code (its own card format; it carries the public key, so messages work before any announce). MeshChat and Nomad Network: paste the plain address. The phone needs a path to this node: the LoRa radio, or the same LAN with the client's auto-discovery interface on.</p></div>` : ""}
      <div class="card"><h3>${icon("settings")} BaseStation board settings</h3>
        <p class="note amber">Writing settings stops the radio for about half a minute: rnsd is halted, the board is reconfigured over USB, then everything restarts.</p>
        <div class="grid2">
          <label class="field"><span>Beacon transmit</span><select id="rd-beacon"><option value="">leave as is</option><option value="1">on</option><option value="0">off</option></select></label>
          <label class="field"><span>GPS on the board</span><select id="rd-gps"><option value="">leave as is</option><option value="1">on</option><option value="0">off</option></select></label>
          <label class="field"><span>Beacon interval (s, 10-3600)</span><input type="number" id="rd-interval" min="10" max="3600" placeholder="leave as is"></label>
          <label class="field"><span>Node id (auto, decimal or 0xhex)</span><input type="text" id="rd-node" placeholder="leave as is"></label>
          <label class="field"><span>Mode</span><select id="rd-tnc"><option value="">leave as is</option><option value="0">host mode (rnsd owns the radio)</option><option value="1">TNC mode (standalone beaconing)</option></select></label>
        </div>
        <div class="r" style="display:flex;gap:10px;flex-wrap:wrap"><button class="btn primary" id="rd-apply" ${d.present ? "" : "disabled"}>Apply to board</button><button class="btn" id="rd-read" ${d.present ? "" : "disabled"}>Read board config</button></div>
        <div class="log hidden" id="rd-log" style="margin-top:12px"></div></div>
      <div class="card"><h3>${icon("gps")} Last beacons</h3>${(d.beacons || []).length ? d.beacons.map((b) => `<div class="row"><div class="l"><b>node ${h(b.node_id ?? b.node ?? "?")}</b><small class="mono">${h(JSON.stringify(b).slice(0, 140))}</small></div></div>`).join("") : `<p class="note">No beacons recorded yet.</p>`}</div>`;
    const runJob = async (settings) => {
      const log = $("#rd-log", p); log.classList.remove("hidden"); log.textContent = "";
      const r = await api("/api/radio/settings", { settings });
      if (!r.ok) return toast(r.error, true);
      try { await job(r.job, (l) => { log.textContent += l + "\n"; log.scrollTop = log.scrollHeight; }); toast("Done"); } catch (e) { toast(e.message, true); }
      refreshOverview();
    };
    const cp = $("#rd-copy", p); if (cp) cp.onclick = () => { navigator.clipboard?.writeText(d.mesher_status.lxmf_address).then(() => toast("Address copied"), () => toast("Copy blocked by the browser; select the text", true)); };
    $("#rd-read", p).onclick = () => runJob({});
    $("#rd-apply", p).onclick = async () => {
      const s = {};
      const b = $("#rd-beacon", p).value, g = $("#rd-gps", p).value, iv = $("#rd-interval", p).value, n = $("#rd-node", p).value.trim(), t = $("#rd-tnc", p).value;
      if (b) s.beacon = b === "1"; if (g) s.gps = g === "1"; if (iv) s.interval = Number(iv); if (n) s.node_id = n; if (t) s.tnc = t === "1";
      if (!Object.keys(s).length) return toast("Nothing selected", true);
      if (!(await confirmBox("Apply to board", "The radio goes offline for about 30 seconds while the board is reconfigured.", "Apply"))) return;
      runJob(s);
    };
  }
  const fmtBytes = (n) => n == null ? "–" : n > 1e6 ? (n / 1e6).toFixed(1) + " MB" : n > 1e3 ? (n / 1e3).toFixed(1) + " kB" : n + " B";

  async function renderGps(p) {
    const d = await api("/api/gps");
    const fix = d.mode === 3 ? "3D fix" : d.mode === 2 ? "2D fix" : "no fix";
    p.innerHTML = `<h2>GPS</h2><p class="lead">USB receiver on gpsd; chrony uses it as a clock source when nothing better is around.</p>
      <div class="grid2"><div class="card"><h3>${icon("gps")} Position</h3><div class="kv">
        <span class="k">Fix</span><span>${pill(d.mode >= 2 ? "on" : "warn", fix)}</span>
        <span class="k">Satellites</span><span class="mono">${d.sats_used ?? 0} used / ${d.sats_seen ?? 0} seen</span>
        <span class="k">Latitude</span><span class="mono">${d.lat != null ? d.lat.toFixed(6) : "–"}</span>
        <span class="k">Longitude</span><span class="mono">${d.lon != null ? d.lon.toFixed(6) : "–"}</span>
        <span class="k">Altitude</span><span class="mono">${d.alt != null ? Math.round(d.alt) + " m" : "–"}</span>
        <span class="k">GPS time</span><span class="mono">${h(d.time || "–")}</span>
        <span class="k">gpsd</span><span>${pill(d.gpsd === "active" ? "on" : "bad", d.gpsd)}</span></div>
        ${d.lat != null ? `<p style="margin-top:12px"><a class="btn" href="/maps/#${d.lat},${d.lon}" target="_blank">Show on map</a></p>` : `<p class="note" style="margin-top:12px">No fix yet. The receiver needs a clear view of the sky; the first fix can take a few minutes.</p>`}</div>
      <div class="card"><h3>${icon("system")} Clock sources</h3><div class="kv">${(d.time_sources || []).map((s) => `<span class="k">${h(s.name)}</span><span>${pill(s.state === "*" ? "on" : s.state === "?" ? "warn" : "", s.state === "*" ? "selected" : s.state === "+" ? "candidate" : s.state === "?" ? "unreachable" : s.state === "x" ? "false ticker" : "listed")} <small class="note">stratum ${h(s.stratum)}</small></span>`).join("") || "<span class=note>chrony not running</span>"}</div>
        <p class="note" style="margin-top:10px">chrony: ${h(d.chrony)}. GPS is marked "noselect" until its offset is measured; it shows as unreachable while there is no fix.</p></div></div>`;
  }

  async function renderStorage(p) {
    const d = await api("/api/storage");
    const H = state.overview?.host?.disk || {};
    p.innerHTML = `<h2>Storage</h2><p class="lead">The SD card holds the system; media belongs on the removable drive.</p>
      <div class="card"><h3>${icon("storage")} SD card</h3>${H.used_pct != null ? `<div class="bar"><div class="${H.used_pct > 85 ? "warn" : ""}" style="width:${H.used_pct}%"></div></div><p class="note">${H.used_pct}% used · ${Math.round(H.avail_mb / 1024)} GB free of ${Math.round(H.size_mb / 1024)} GB</p>` : ""}</div>
      <div class="card"><h3>${icon("files")} Media at <code>${h(d.media_root)}</code> ${d.on_sd ? pill("warn", "on the SD card") : pill("on", "on " + d.mounted.source)}</h3>
        <div class="kv">${Object.entries(d.usage).map(([k, v]) => `<span class="k">${h(k)}</span><span class="mono">${h(v)}</span>`).join("")}</div>
        ${d.mounted ? `<p class="note" style="margin-top:10px">${h(d.mounted.fstype)} · ${h(d.mounted.size)} · ${h(d.mounted.avail)} free</p>` : ""}</div>
      <div class="card"><h3>${icon("check")} Lifeboat on the SD card <code>${h(d.local_root || "/srv/local")}</code></h3>
        <div class="kv">${Object.entries(d.local_usage || {}).map(([k, v]) => `<span class="k">${h(k)}</span><span class="mono">${h(v)}</span>`).join("")}</div>
        <p class="note" style="margin-top:10px">Always on the card, never locked: the base map, essential books (Kavita "Essential") and the emergency manuals (${(d.manuals || []).length} file${(d.manuals || []).length === 1 ? "" : "s"}, <a href="/manuals/" target="_blank">open</a>). Copy documents in over the Files share or scp to <code>${h(d.local_root || "/srv/local")}/manuals</code>.</p></div>
      <div class="card"><h3>${icon("storage")} USB drives</h3>${d.usb_disks.length ? d.usb_disks.map((x) => `<div class="row"><div class="l"><b>${h(x.model || x.name)}</b><small class="mono">${h(x.name)} · ${h(x.size)}</small>${x.partitions.map((pt) => `<small class="mono">${h(pt.name)} ${h(pt.fstype || "unformatted")} ${h(pt.size)} ${pt.mountpoint ? "mounted at " + h(pt.mountpoint) : ""}</small>`).join("")}</div>
        <div class="r">${x.partitions.filter((pt) => pt.fstype === "ext4" && !pt.mountpoint).map((pt) => `<button class="btn small primary" data-adopt="${h(pt.name)}">Use as media drive</button>`).join("") || `<span class="note">${x.partitions.some((pt) => pt.fstype === "ext4") ? "" : "needs an ext4 partition"}</span>`}</div></div>`).join("") : `<p class="note">No USB drive attached. Plug in the ext4 media drive with its own power supply.</p>`}
        <p class="note">"Use as media drive" re-runs the MeshPi installer with that partition: it mounts it at ${h(d.media_root)} permanently and recreates the folders. Copy anything already on the SD card to the drive first (the Files share or scp).</p>
        <div class="log hidden" id="st-log" style="margin-top:12px"></div></div>`;
    p.querySelectorAll("[data-adopt]").forEach((b) => b.onclick = async () => {
      if (!(await confirmBox("Use as media drive", `Mount ${b.dataset.adopt} at ${d.media_root} and point every service at it. Services restart. Continue?`, "Use it"))) return;
      const log = $("#st-log", p); log.classList.remove("hidden"); log.textContent = "";
      const r = await api("/api/storage/adopt", { device: b.dataset.adopt });
      if (!r.ok) return toast(r.error, true);
      try { await job(r.job, (l) => { log.textContent += l + "\n"; log.scrollTop = log.scrollHeight; }); toast("Media drive in use"); } catch (e) { toast(e.message, true); }
      refreshOverview();
    });
  }

  async function renderServices(p) {
    const d = await api("/api/services");
    const btns = (kind, name, running) => `<div class="r">${running ? `<button class="btn small" data-svc="${kind}|${name}|restart">Restart</button><button class="btn small danger" data-svc="${kind}|${name}|stop">Stop</button>` : `<button class="btn small primary" data-svc="${kind}|${name}|start">Start</button>`}<button class="btn small" data-log="${name}">Log</button></div>`;
    p.innerHTML = `<h2>Services</h2><p class="lead">What runs on this node. Stopping rnsd also stops Mesher and the beacon logger.</p>
      <div class="card"><h3>${icon("services")} System services</h3>${d.units.map((u) => `<div class="row"><div class="l"><b>${h(u.unit)} ${pill(u.active === "active" ? "on" : u.active === "activating" ? "warn" : "bad", u.active)}</b><small>${h(u.description)}</small></div>${btns("unit", u.unit, u.active === "active")}</div>`).join("")}</div>
      <div class="card"><h3>${icon("grid")} Containers</h3>${d.containers.map((c) => `<div class="row"><div class="l"><b>${h(c.name)} ${pill(c.state === "running" ? "on" : "bad", c.state)}</b><small>${h(c.status)}</small></div>${btns("container", c.name, c.state === "running")}</div>`).join("") || `<p class="note">Docker not reachable.</p>`}</div>
      <div class="log hidden" id="svc-log"></div>`;
    p.querySelectorAll("[data-svc]").forEach((b) => b.onclick = async () => {
      const [kind, name, action] = b.dataset.svc.split("|");
      if (action === "stop" && !(await confirmBox("Stop " + name, "Stop this service now?", "Stop", true))) return;
      b.disabled = true; const r = await api("/api/service", { kind, name, action }); toast(r.ok ? `${name}: ${action}` : r.error, !r.ok); renderServices(p); refreshOverview();
    });
    p.querySelectorAll("[data-log]").forEach((b) => b.onclick = async () => {
      const r = await api(`/api/log?name=${encodeURIComponent(b.dataset.log)}&lines=80`); const log = $("#svc-log", p); log.classList.remove("hidden"); log.textContent = (r.lines || [r.error]).join("\n"); log.scrollIntoView({ behavior: "smooth" });
    });
  }

  async function renderSystem(p) {
    const o = state.overview || (await api("/api/overview"));
    const H = o.host;
    p.innerHTML = `<h2>System</h2><p class="lead">This node, its clock, and power.</p>
      <div class="grid2"><div class="card"><h3>${icon("system")} ${h(H.hostname)}</h3><div class="kv">
        <span class="k">Uptime</span><span>${h(H.uptime)}</span><span class="k">Local time</span><span class="mono">${h(H.time)} ${h(H.timezone)}</span>
        <span class="k">Clock</span><span>${pill(H.time_synced ? "on" : "warn", H.time_synced ? "synced" : "not synced")}</span>
        <span class="k">CPU temp</span><span class="mono">${H.temp_c ?? "–"} °C</span>
        <span class="k">Memory</span><span class="mono">${H.mem_avail_mb} MB free of ${H.mem_total_mb} MB</span>
        <span class="k">Addresses</span><span class="mono">${o.net.devices.filter((d) => d.ip).map((d) => `${d.device} ${d.ip}`).join("<br>") || "–"}</span>
        <span class="k">Console</span><span>v${h(H.console_version)}</span></div></div>
      <div class="card"><h3>${icon("terminal")} More control</h3>
        <p><a class="btn" href="https://${location.hostname}:9090/" target="_blank">${icon("terminal")} Cockpit (OS console)</a></p>
        <p><a class="btn" href="${hostBase()}:8765/" target="_blank">${icon("grid")} Launcher (container panel)</a></p>
        <p><a class="btn" href="${hostBase()}:8777/" target="_blank">${icon("mesh")} Mesher (mesh)</a></p>
        <p><button class="btn" id="sys-theme">${icon("system")} Switch day / night theme</button></p></div></div>
      <div class="card"><h3>${icon("lock")} Change the Command Center password</h3>
        <div class="grid2">
          <label class="field"><span>Current password</span><input type="password" id="pw-cur" autocomplete="current-password"></label>
          <label class="field"><span>New password (8+ characters)</span><input type="password" id="pw-new" autocomplete="new-password"></label>
          <label class="field"><span>New password again</span><input type="password" id="pw-new2" autocomplete="new-password"></label>
        </div>
        <p><button class="btn primary" id="pw-change">${icon("lock")} Change password</button></p>
        <p class="note">One shared password for every tablet and phone. Changing it signs everyone out, this screen included. Keep the keys file on the Mac in step with it.</p></div>
      <div class="card"><h3>${icon("system")} Power</h3><div class="r" style="display:flex;gap:10px;flex-wrap:wrap"><button class="btn" id="sys-reboot">Reboot</button><button class="btn danger" id="sys-off">Shut down</button></div>
        <p class="note">Shut down before pulling the power when you can; the card is more likely to survive it.</p></div>`;
    $("#sys-theme", p).onclick = toggleTheme;
    $("#pw-change", p).onclick = async () => {
      const cur = $("#pw-cur", p).value, nw = $("#pw-new", p).value, nw2 = $("#pw-new2", p).value;
      if (nw.length < 8) return toast("New password must be at least 8 characters", true);
      if (nw !== nw2) return toast("The two new passwords differ", true);
      if (!(await confirmBox("Change password", "Everyone signed in now, including this screen, will have to sign in again with the new password.", "Change"))) return;
      const r = await api("/api/password", { current: cur, new: nw });
      if (!r.ok) return toast(r.error, true);
      toast("Password changed. Sign in again.");
      setTimeout(showLogin, 800);
    };
    $("#sys-reboot", p).onclick = async () => { if (await confirmBox("Reboot", "Reboot the node now? Everything comes back by itself in about a minute.", "Reboot")) { await api("/api/system/power", { action: "reboot" }); toast("Rebooting…", true); } };
    $("#sys-off", p).onclick = async () => { if (await confirmBox("Shut down", "Power off the node? You will need to unplug and replug it to start again.", "Shut down", true)) { await api("/api/system/power", { action: "poweroff" }); toast("Shutting down…", true); } };
  }

  // ---- session -------------------------------------------------------------
  function showLogin() { $("#app").classList.add("hidden"); $("#login").classList.remove("hidden"); $("#pw").focus(); }
  async function refreshOverview() {
    try { state.overview = await api("/api/overview"); } catch (e) { return; }
    if (!location.hash.startsWith("#settings")) renderHome();
  }
  async function start() {
    applyTheme();
    const s = await fetch("/api/session").then((r) => r.json()).catch(() => ({ authed: false }));
    if (!s.authed) return showLogin();
    $("#login").classList.add("hidden"); $("#app").classList.remove("hidden");
    route();
    await refreshOverview();
  }
  $("#login-form").onsubmit = async (e) => {
    e.preventDefault();
    const r = await api("/api/login", { password: $("#pw").value });
    if (r.ok) { $("#pw").value = ""; $("#login-err").textContent = ""; start(); } else $("#login-err").textContent = r.error || "wrong password";
  };
  $("#btn-logout").onclick = async () => { await api("/api/logout", {}); showLogin(); };
  $("#btn-refresh").onclick = () => { refreshOverview(); if (location.hash.startsWith("#settings")) renderSection(); };
  $("#modal").onclick = (e) => { if (e.target === e.currentTarget) closeModal(); };
  window.addEventListener("hashchange", route);
  setInterval(() => { $("#clock").textContent = new Date().toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); }, 1000);
  setInterval(() => { if (!$("#app").classList.contains("hidden") && !location.hash.startsWith("#settings")) refreshOverview(); }, 30000);
  start();
})();
