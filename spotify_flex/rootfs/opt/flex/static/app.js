/* Spotify Flex – Einstellungsseite (nur Konfiguration, keine Wiedergabe).
   Läuft im Home-Assistant-Ingress; alle Adressen sind relativ. */
"use strict";

const $ = (sel, root = document) => root.querySelector(sel);
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const ICON = {
  pin: "M12 17a2 2 0 0 0 2-2 2 2 0 0 0-2-2 2 2 0 0 0-2 2 2 2 0 0 0 2 2m6-9a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V10a2 2 0 0 1 2-2h1V6a5 5 0 0 1 5-5 5 5 0 0 1 5 5v2h1m-6-5a3 3 0 0 0-3 3v2h6V6a3 3 0 0 0-3-3z",
  edit: "M20.71 7.04c.39-.39.39-1.04 0-1.41l-2.34-2.34c-.37-.39-1.02-.39-1.41 0l-1.84 1.83 3.75 3.75M3 17.25V21h3.75L17.81 9.93l-3.75-3.75L3 17.25z",
  del: "M19 4h-3.5l-1-1h-5l-1 1H5v2h14M6 19a2 2 0 0 0 2 2h8a2 2 0 0 0 2-2V7H6v12z",
  speaker: "M12 12a3 3 0 0 0-3 3 3 3 0 0 0 3 3 3 3 0 0 0 3-3 3 3 0 0 0-3-3m0 8a5 5 0 0 1-5-5 5 5 0 0 1 5-5 5 5 0 0 1 5 5 5 5 0 0 1-5 5m0-16a2 2 0 0 1 2 2 2 2 0 0 1-2 2 2 2 0 0 1-2-2c0-1.11.9-2 2-2m5-2H7c-1.11 0-2 .89-2 2v16a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2z",
};
const svg = (n) => `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${ICON[n]}"/></svg>`;

const S = { tab: "accounts", state: null, speakers: [], groups: [], editGroup: null, busy: new Set(), openSpk: null, app: null, eq: null, eqDrag: null, analysis: null, reset: { targets: null, preview: null, kind: "", pl: "" } };

/* ------------------------------------------------------------ HA-Design übernehmen */
const THEME_VARS = [
  "--primary-color", "--accent-color", "--primary-text-color", "--secondary-text-color", "--disabled-text-color",
  "--text-primary-color", "--primary-background-color", "--secondary-background-color", "--card-background-color",
  "--ha-card-background", "--divider-color", "--error-color", "--success-color", "--warning-color",
  "--ha-card-border-radius", "--ha-card-box-shadow", "--ha-card-border-color", "--ha-card-border-width",
  "--ha-font-family-body", "--paper-font-body1_-_font-family", "--input-fill-color",
];

function luminance(color) {
  const m = String(color).match(/\d+(\.\d+)?/g);
  if (!m || m.length < 3) return null;
  const [r, g, b] = m.slice(0, 3).map(Number);
  return (0.2126 * r + 0.7152 * g + 0.0722 * b) / 255;
}

function syncTheme() {
  const root = document.documentElement;
  try {
    const parent = window.parent && window.parent !== window ? window.parent.document : null;
    if (!parent) return;
    const cs = getComputedStyle(parent.documentElement);
    const body = getComputedStyle(parent.body);
    let found = 0;
    for (const v of THEME_VARS) {
      const val = (cs.getPropertyValue(v) || body.getPropertyValue(v)).trim();
      if (val) { root.style.setProperty(v, val); found++; } else root.style.removeProperty(v);
    }
    if (!found) return;
    root.classList.add("ha-theme");
    const lum = luminance(getComputedStyle(root).getPropertyValue("--primary-background-color") || body.backgroundColor);
    root.classList.toggle("dark", lum !== null && lum < 0.45);
    root.style.colorScheme = lum !== null && lum < 0.45 ? "dark" : "light";
  } catch (_) { /* nicht im HA-Fenster oder kein Zugriff: Standardfarben */ }
}

function watchTheme() {
  syncTheme();
  try {
    const p = window.parent.document;
    const mo = new MutationObserver(syncTheme);
    mo.observe(p.documentElement, { attributes: true, attributeFilter: ["style", "class"] });
    mo.observe(p.head, { childList: true, subtree: true, characterData: true });
  } catch (_) { /* ignore */ }
  setInterval(syncTheme, 15000);
  matchMedia("(prefers-color-scheme: dark)").addEventListener?.("change", syncTheme);
}

/* ------------------------------------------------------------ Helfer */
async function api(path, { method = "GET", body } = {}) {
  const ctrl = new AbortController();
  const timer = setTimeout(() => ctrl.abort(), 30000);
  try {
    const res = await fetch(path, {
      method, signal: ctrl.signal, credentials: "same-origin",
      headers: body !== undefined ? { "Content-Type": "application/json" } : undefined,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
    let data = null;
    try { data = await res.json(); } catch (_) { /* leer */ }
    if (!res.ok) throw new Error((data && data.error) || `Fehler ${res.status}`);
    return data;
  } catch (err) {
    if (err.name === "AbortError") throw new Error("Zeitüberschreitung – bitte erneut versuchen.");
    throw err;
  } finally { clearTimeout(timer); }
}

async function once(key, fn) {
  if (S.busy.has(key)) return undefined;
  S.busy.add(key);
  try { return await fn(); } catch (err) { toast(err.message, true); return undefined; } finally { S.busy.delete(key); }
}

let toastTimer;
function toast(text, err = false) {
  const el = $("#toast");
  el.textContent = text;
  el.className = "toast" + (err ? " err" : "");
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, err ? 7000 : 3000);
}

const typing = () => {
  const a = document.activeElement;
  return a && (a.matches?.("input, select, textarea") || a.closest?.(".editor"));
};

/* ------------------------------------------------------------ Daten */
async function loadState() {
  try { S.state = await api("api/state"); } catch (_) { S.state = null; }
  renderHeader();
}

async function loadSpeakers() {
  try {
    const r = await api("api/config/speakers");
    S.speakers = r.speakers || [];
    S.groups = r.groups || [];
  } catch (err) { S.speakerError = err.message; }
}

async function loadEq() {
  if (S.eqDrag !== null) return;
  try { S.eq = await api("api/config/eq"); } catch (_) { /* ältere App oder offline */ }
}

async function loadApp() {
  try { S.app = await api("api/config/app"); } catch (_) { /* ältere App oder offline */ }
}

async function loadResetTargets() {
  if (S.tab !== "system" || S.reset.preview) return;   // während einer offenen Nachfrage nichts verändern
  try { S.reset.targets = await api("api/lyrics/reset/targets"); } catch (_) { S.reset.targets = null; }
}

async function loadAnalysis() {
  if (S.tab !== "analysis") return;   // nur abrufen, solange der Reiter sichtbar ist
  try { S.analysis = await api("api/analysis"); } catch (_) { S.analysis = { unreachable: true }; }
}

async function refresh(force = false) {
  await Promise.all([loadState(), loadSpeakers(), loadApp(), loadEq(), loadResetTargets(), loadAnalysis()]);
  if (force || (!typing() && S.eqDrag === null)) render();
}

/* ------------------------------------------------------------ Kopf */
function renderHeader() {
  const st = S.state;
  $("#version").textContent = st ? `Einstellungen · Version ${st.version}` : "Einstellungen · App startet …";
  const chip = (ok, yes, no) => `<span class="chip ${ok ? "ok" : "bad"}">${ok ? yes : no}</span>`;
  $("#chips").innerHTML = st
    ? chip(st.receiver.logged_in, "Empfänger gekoppelt", "Empfänger: Kopplung nötig")
      + chip(st.web.connected, "Bibliothek verbunden", "Bibliothek: Anmeldung nötig")
      + chip(st.integration === "current" || st.integration === "updated" || st.integration === "installed", "HA-Integration", "HA-Integration fehlt")
    : `<span class="chip">verbinde …</span>`;
}

/* ------------------------------------------------------------ Ansicht */
function render() {
  document.querySelectorAll("#tabs button").forEach((b) => b.setAttribute("aria-selected", String(b.dataset.tab === S.tab)));
  const view = $("#view");
  if (!S.state) { view.innerHTML = `<section class="card"><h2>Spotify Flex startet …</h2><p class="desc">Die Dienste der App starten gerade. Diese Seite aktualisiert sich selbst.</p></section>`; return; }
  if (!["accounts", "speakers", "eq", "analysis", "system"].includes(S.tab)) S.tab = "speakers"; // früherer Reiter „Gruppen“
  view.innerHTML = { accounts: viewAccounts, speakers: () => viewSpeakers() + viewGroups(), eq: viewEq, analysis: viewAnalysis, system: viewSystem }[S.tab]();
  if (S.tab === "eq" && S.eq) eqRedraw();  // jetzt mit der echten Breite zeichnen
}

function receiverName(st) { return (st.player && st.player.device_name) || "Home Flex"; }

function pairingHint(st) {
  return `<p class="desc">In der Spotify-App ‚${esc(receiverName(st))}‘ auswählen, um zu koppeln.</p>`;
}

function viewAccounts() {
  const st = S.state;
  const name = receiverName(st);
  const rec = st.receiver.logged_in
    ? `<p class="desc">Gekoppelt. In der Spotify-App heißt der Empfänger „${esc(name)}“.</p>`
    : st.receiver.running
      ? pairingHint(st)
      : `<p class="desc err">Der Empfänger läuft nicht. Bitte das Protokoll der App prüfen.</p>`;
  let web;
  if (st.web.connected) {
    web = `<p class="desc">Bibliothek, Playlists und Suche sind verbunden.</p><div class="btn-row"><button class="btn danger" data-act="web-logout">Trennen</button></div>`;
  } else if (!st.web.configured) {
    web = `<p class="desc">Trage unter <b>Einstellungen → Apps → Spotify Flex → Konfiguration</b> die <b>Client-ID</b> deiner Spotify-Entwickler-App ein und starte die App neu. Ein Client-Secret ist nicht nötig.</p>`;
  } else {
    web = `<p class="desc">1. Im <a href="https://developer.spotify.com/dashboard" target="_blank" rel="noopener">Spotify-Entwickler-Dashboard</a> bei deiner App unter <i>Redirect URIs</i> diese Adresse eintragen: <code>${esc(st.web.redirect_uri)}</code></p>
      <p class="desc">2. Anmelden. Danach landest du auf einer Seite, die nicht lädt – das ist richtig.</p>
      <div class="btn-row"><button class="btn primary" data-act="web-login">Mit Spotify anmelden</button></div>
      <p class="desc" style="margin-top:12px">3. Die komplette Adresse dieser Seite hier einfügen:</p>
      <input class="field" id="web-paste" placeholder="http://127.0.0.1:8765/callback?code=…">
      <div class="btn-row"><button class="btn primary" data-act="web-finish">Übernehmen</button></div>`;
  }
  return `<section class="card"><h2>Spotify-Empfänger <span class="state ${st.receiver.logged_in ? "ok-text" : "err"}">${st.receiver.logged_in ? "gekoppelt" : "nicht gekoppelt"}</span></h2>${rec}</section>
    <section class="card"><h2>Spotify-Bibliothek <span class="state ${st.web.connected ? "ok-text" : "err"}">${st.web.connected ? "verbunden" : "nicht verbunden"}</span></h2>${web}</section>`;
}

function volField(s, key, label) {
  const v = s[key];
  const on = v !== null && v !== undefined;
  return `<div class="lbl"><span>${label}</span>
    <div class="vol">
      <button class="switch" role="switch" aria-checked="${on}" data-act="vol-toggle" data-key="${key}" aria-label="${label} festlegen"></button>
      ${on ? `<input type="range" min="0" max="100" value="${v}" data-key="${key}" aria-label="${label}"><span class="v">${v} %</span>` : `<span class="v" style="text-align:left;color:var(--secondary-text-color)">aus</span>`}
    </div></div>`;
}

function viewSpeakers() {
  if (!S.speakers.length) return `<section class="card"><h2>Lautsprecher</h2><p class="desc">${esc(S.speakerError || "Noch keine AirPlay-Lautsprecher gefunden. Sie müssen im selben Netz und eingeschaltet sein – die Suche läuft automatisch.")}</p></section>`;
  const rows = S.speakers.map((s) => `
    <div class="spk ${s.hidden ? "hidden" : ""}" data-id="${esc(s.id)}">
      <div class="spk-head">
        <span class="icon-btn" aria-hidden="true">${svg("speaker")}</span>
        <div class="grow"><div class="name">${esc(s.name)}</div>
          <div class="meta">${esc(s.type || "AirPlay")}${s.alias ? ` · Gerätename „${esc(s.device_name)}“` : ""}${s.hidden ? " · ausgeblendet" : ""}${s.needs_pin ? " · Kopplung nötig" : ""}</div></div>
        ${s.needs_pin ? `<button class="btn" data-act="pair">${svg("pin")} Koppeln</button>` : ""}
        <button class="icon-btn" data-act="spk-open" aria-label="${esc(s.name)} bearbeiten" aria-expanded="${S.openSpk === s.id}">${svg("edit")}</button>
      </div>
      ${S.openSpk === s.id ? `<div class="spk-form">
        <label class="lbl"><span>Anzeigename</span><input class="field" data-key="alias" value="${esc(s.alias || "")}" placeholder="${esc(s.device_name)}" maxlength="60"></label>
        ${volField(s, "start_volume", "Lautstärke beim Einschalten")}
        ${volField(s, "max_volume", "Maximale Lautstärke")}
        <label class="lbl inline"><button class="switch" role="switch" aria-checked="${!!s.hidden}" data-act="hide"></button><span>Ausblenden (nicht im Player und nicht in Home Assistant)</span></label>
      </div>` : ""}
    </div>`).join("");
  return `<section class="card"><h2>Lautsprecher</h2>
    <p class="desc">Namen, Start- und Höchstlautstärke festlegen oder Lautsprecher ausblenden. Änderungen werden sofort gespeichert.</p>${rows}</section>`;
}

function viewGroups() {
  const name = (id) => (S.speakers.find((s) => s.id === id) || {}).name;
  const editor = (g) => `<div class="editor" data-gid="${esc(g ? g.id : "")}">
      <label class="lbl"><span>Name der Gruppe</span><input class="field" id="g-name" value="${esc(g ? g.name : "")}" placeholder="z. B. Erdgeschoss" maxlength="60"></label>
      <div class="checks">${S.speakers.map((s) => `<label><input type="checkbox" value="${esc(s.id)}" ${g && g.speakers.includes(s.id) ? "checked" : ""}>${esc(s.name)}</label>`).join("")}</div>
      <div class="btn-row"><button class="btn primary" data-act="g-save">Speichern</button><button class="btn" data-act="g-cancel">Abbrechen</button></div>
    </div>`;
  const rows = S.groups.map((g) => `
    <div class="grp" data-gid="${esc(g.id)}">
      <div class="grow">
        <div class="name">${esc(g.name)}</div>
        <div class="members">${g.speakers.map((id) => name(id) ? `<span class="member">${esc(name(id))}</span>` : `<span class="member missing">nicht gefunden</span>`).join("")}</div>
        ${S.editGroup === g.id ? editor(g) : ""}
      </div>
      <button class="icon-btn" data-act="g-edit" aria-label="${esc(g.name)} bearbeiten">${svg("edit")}</button>
      <button class="icon-btn" data-act="g-del" aria-label="${esc(g.name)} löschen">${svg("del")}</button>
    </div>`).join("");
  return `<section class="card"><h2>Lautsprecher-Gruppen</h2>
    <p class="desc">Eine Gruppe schaltet genau ihre Lautsprecher ein und alle anderen aus. Im Player und in Home Assistant erscheinen Gruppen als Quelle und in der Gruppenauswahl.</p>
    ${rows || `<p class="hint">Noch keine Gruppen angelegt.</p>`}
    ${S.editGroup === "new" ? editor(null) : `<div class="btn-row"><button class="btn primary" data-act="g-new" ${S.speakers.length ? "" : "disabled"}>Neue Gruppe</button></div>`}
  </section>`;
}

/* ------------------------------------------------------------ Equalizer */
const EQ = { w: 600, h: 230, left: 34, right: 26, top: 26, bottom: 46 };
const eqX = (i, n) => EQ.left + (i * (EQ.w - EQ.left - EQ.right)) / (n - 1);
const eqY = (g, max) => EQ.top + ((max - g) * (EQ.h - EQ.top - EQ.bottom)) / (2 * max);
const fmtHz = (f) => (f >= 1000 ? `${String(f / 1000).replace(".", ",")} kHz` : `${f} Hz`);
const fmtDb = (g) => `${g > 0 ? "+" : ""}${String(g).replace(".", ",")} dB`;

function eqPath(pts) {  /* Catmull-Rom -> Bézier: weiche Kurve wie in der Spotify-App */
  let d = `M${pts[0][0]},${pts[0][1]}`;
  for (let i = 0; i < pts.length - 1; i++) {
    const p0 = pts[i - 1] || pts[i], p1 = pts[i], p2 = pts[i + 1], p3 = pts[i + 2] || p2;
    const c1 = [p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6];
    const c2 = [p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6];
    d += ` C${c1[0].toFixed(1)},${c1[1].toFixed(1)} ${c2[0].toFixed(1)},${c2[1].toFixed(1)} ${p2[0]},${p2[1].toFixed(1)}`;
  }
  return d;
}

function eqSvg() {
  /* 1:1 in Pixeln zeichnen (keine verzerrten Punkte/Schrift) */
  const wrap = $("#eq-wrap"), view = $("#view");
  EQ.w = Math.max(300, Math.round(wrap ? wrap.clientWidth : (view ? view.clientWidth - 34 : 600)));
  const e = S.eq, n = e.bands.length, max = e.max;
  const pts = e.gains.map((g, i) => [eqX(i, n), eqY(g, max)]);
  const curve = eqPath(pts);
  const base = EQ.h - EQ.bottom;
  const grid = [max, max / 2, 0, -max / 2, -max].map((g) => `<line class="eq-grid${g === 0 ? " zero" : ""}" x1="${EQ.left}" x2="${EQ.w - EQ.right}" y1="${eqY(g, max)}" y2="${eqY(g, max)}"/>`).join("");
  const labels = `<text class="eq-db" x="4" y="${eqY(max, max) + 4}">+${max}</text><text class="eq-db" x="4" y="${eqY(0, max) + 4}">0</text><text class="eq-db" x="4" y="${eqY(-max, max) + 4}">−${max}</text>`;
  const dots = pts.map(([x, y], i) => `
    <g class="eq-dot${S.eqDrag === i ? " active" : ""}" data-band="${i}" tabindex="0" role="slider" aria-label="${fmtHz(e.bands[i])}" aria-valuemin="${-max}" aria-valuemax="${max}" aria-valuenow="${e.gains[i]}" aria-valuetext="${fmtDb(e.gains[i])}">
      <line class="eq-stem" x1="${x}" x2="${x}" y1="${EQ.top}" y2="${base}"/>
      <circle class="eq-hit" cx="${x}" cy="${y}" r="22"/>
      <circle class="eq-knob" cx="${x}" cy="${y}" r="9"/>
      ${S.eqDrag === i ? `<text class="eq-val" x="${x}" y="${Math.max(14, y - 16)}">${esc(fmtDb(e.gains[i]))}</text>` : ""}
      <text class="eq-hz" x="${x}" y="${EQ.h - 16}">${esc(fmtHz(e.bands[i]))}</text>
    </g>`).join("");
  return `<svg class="eq-svg${e.enabled ? "" : " off"}" id="eq-svg" viewBox="0 0 ${EQ.w} ${EQ.h}" width="${EQ.w}" height="${EQ.h}">
      <defs><linearGradient id="eq-fill" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="var(--primary-color)" stop-opacity=".35"/><stop offset="1" stop-color="var(--primary-color)" stop-opacity="0"/></linearGradient></defs>
      ${grid}${labels}
      <path class="eq-area" d="${curve} L${pts[n - 1][0]},${base} L${pts[0][0]},${base} Z"/>
      <path class="eq-curve" d="${curve}"/>
      ${dots}
    </svg>`;
}

function viewEq() {
  const e = S.eq;
  if (!e) return `<section class="card"><h2>Equalizer</h2><p class="desc">Wird geladen …</p></section>`;
  const presetName = e.preset === "custom" ? "Eigene Einstellung" : (e.presets.find((p) => p.id === e.preset) || {}).name;
  return `<section class="card eq-card">
      <div class="card-head"><h2>Equalizer</h2>
        <button class="switch" role="switch" aria-checked="${!!e.enabled}" data-act="eq-toggle" aria-label="Equalizer an oder aus"></button></div>
      <p class="desc">Ziehe die Punkte nach oben oder unten oder wähle eine Voreinstellung. Änderungen hörst du sofort – ohne Unterbrechung, auf allen Lautsprechern.</p>
      <div class="eq-wrap" id="eq-wrap">${eqSvg()}</div>
      <p class="eq-current">${e.enabled ? esc(presetName || "") : "Aus"}</p>
      <div class="eq-presets" role="group" aria-label="Voreinstellungen">
        ${e.presets.map((p) => `<button class="pchip" data-act="eq-preset" data-id="${esc(p.id)}" aria-pressed="${e.enabled && e.preset === p.id}">${esc(p.name)}</button>`).join("")}
      </div>
    </section>`;
}

let eqTimer = null, eqPending = null;
function eqSend(changes, now = false) {
  eqPending = { ...(eqPending || {}), ...changes };
  clearTimeout(eqTimer);
  const go = async () => {
    const body = eqPending; eqPending = null;
    try {
      const r = await api("api/config/eq", { method: "PUT", body });
      if (S.eqDrag === null) { S.eq = r; if (S.tab === "eq") render(); }
      else S.eq.preset = r.preset;
    } catch (err) { toast(err.message, true); }
  };
  if (now) go(); else eqTimer = setTimeout(go, 120);
}

function eqRedraw() { const w = $("#eq-wrap"); if (w) w.innerHTML = eqSvg(); }
window.addEventListener("resize", () => { if (S.tab === "eq" && S.eq && S.eqDrag === null) eqRedraw(); });

function eqGainAt(ev) {
  const svgEl = $("#eq-svg"), r = svgEl.getBoundingClientRect(), max = S.eq.max;
  const y = ((ev.clientY - r.top) / r.height) * EQ.h;
  const g = max - ((y - EQ.top) * 2 * max) / (EQ.h - EQ.top - EQ.bottom);
  return Math.round(Math.max(-max, Math.min(max, g)) * 2) / 2;
}

function eqBandAt(ev) {
  const r = $("#eq-svg").getBoundingClientRect(), n = S.eq.bands.length;
  const x = ((ev.clientX - r.left) / r.width) * EQ.w;
  let best = 0;
  for (let i = 1; i < n; i++) if (Math.abs(eqX(i, n) - x) < Math.abs(eqX(best, n) - x)) best = i;
  return best;
}

function eqSet(band, gain) {
  if (S.eq.gains[band] === gain && S.eq.enabled) return;
  S.eq.gains = S.eq.gains.map((g, i) => (i === band ? gain : g));
  const changes = { gains: S.eq.gains };
  if (!S.eq.enabled) { S.eq.enabled = true; changes.enabled = true; }
  eqSend(changes);
}

document.addEventListener("pointerdown", (ev) => {
  const svgEl = ev.target.closest("#eq-svg");
  if (!svgEl || !S.eq) return;
  ev.preventDefault();
  svgEl.setPointerCapture(ev.pointerId);
  S.eqDrag = eqBandAt(ev);
  eqSet(S.eqDrag, eqGainAt(ev));
  eqRedraw();
});
document.addEventListener("pointermove", (ev) => {
  if (S.eqDrag === null || !$("#eq-svg")) return;
  eqSet(S.eqDrag, eqGainAt(ev));
  eqRedraw();
});
const eqEnd = () => {
  if (S.eqDrag === null) return;
  const band = S.eqDrag;
  S.eqDrag = null;
  if (eqPending) eqSend({}, true);
  render();
  $(`.eq-dot[data-band="${band}"]`)?.focus({ preventScroll: true });
};
document.addEventListener("pointerup", eqEnd);
document.addEventListener("pointercancel", eqEnd);
document.addEventListener("keydown", (ev) => {
  const dot = ev.target.closest?.(".eq-dot");
  if (!dot || !S.eq) return;
  const step = { ArrowUp: 0.5, ArrowRight: 0.5, ArrowDown: -0.5, ArrowLeft: -0.5, PageUp: 3, PageDown: -3 }[ev.key];
  if (step === undefined && ev.key !== "Home") return;
  ev.preventDefault();
  const band = Number(dot.dataset.band), max = S.eq.max;
  const gain = ev.key === "Home" ? 0 : Math.max(-max, Math.min(max, S.eq.gains[band] + step));
  eqSet(band, gain);
  eqRedraw();
  $(`.eq-dot[data-band="${band}"]`)?.focus({ preventScroll: true });
});

const SOLOIST_PROBLEMS = {
  nokey: "Soloist-API-Schlüssel fehlt – bitte in der App-Konfiguration eintragen",
  download: "Soloist konnte nicht geladen werden – Download wird erneut versucht",
  expired: "Soloist-Version abgelaufen – neue Version wird geladen",
  crashing: "Soloist startet nicht – Schlüssel und Log prüfen",
};

function viewSoloist() {
  const st = S.state, so = st.soloist;
  const paired = st.receiver.paired !== undefined ? st.receiver.paired : st.receiver.logged_in;
  const days = so && so.days_left;
  const daysText = days === null || days === undefined ? "unbekannt" : days < 0 ? "abgelaufen" : `${days} ${days === 1 ? "Tag" : "Tage"}`;
  const problem = so && so.problem ? `<p class="desc err">${esc(SOLOIST_PROBLEMS[so.problem] || so.problem)}</p>` : "";
  const ready = so && so.update_ready ? `<p class="desc">Ein Update ist geladen und wird nach der Wiedergabe eingespielt.</p>` : "";
  return `<section class="card"><h2>Soloist <span class="state ${paired ? "ok-text" : "err"}">${paired ? "gekoppelt" : "nicht gekoppelt"}</span></h2>
      ${so ? `<dl class="kv"><dt>Version</dt><dd>${esc(so.version || "unbekannt")}</dd>
        <dt>Gültig noch</dt><dd>${esc(daysText)}</dd>
        <dt>Kopplung</dt><dd>${paired ? "mit Spotify gekoppelt" : "nicht gekoppelt"}</dd></dl>` : `<p class="desc">Soloist-Status noch nicht verfügbar.</p>`}
      ${problem}${ready}${paired ? "" : pairingHint(st)}
      <div class="btn-row"><button class="btn" data-act="soloist-check">Jetzt prüfen</button></div>
    </section>`;
}

function viewReceiver() {
  const a = S.app && S.app.settings;
  if (!a) return `<section class="card"><h2>Spotify-Empfänger</h2><p class="desc">Einstellungen werden geladen …</p></section>`;
  const [lo, hi] = S.app.offset_range || [-2000, 2000];
  return `<section class="card" id="receiver-cfg"><h2>Spotify-Empfänger</h2>
      <p class="desc">Gerätename des Empfängers in der Spotify-App. Beim Speichern eines neuen Namens startet nur der Empfänger kurz neu – eine laufende Wiedergabe setzt dabei ein paar Sekunden aus.</p>
      <div class="opt-form">
        <label class="lbl"><span>Gerätename</span><input class="field" data-opt="device_name" value="${esc(a.device_name)}" maxlength="60" required></label>
        <label class="lbl"><span>Versatz Ton und Anzeige (ms)<br><small class="hint">Feinregler, wenn Liedtext und Ton auseinanderliegen; wirkt sofort</small></span><input class="field" type="number" step="10" min="${lo}" max="${hi}" data-opt="sync_offset_ms" value="${esc(a.sync_offset_ms)}"></label>
      </div>
      <p class="hint">Client-ID und Soloist-Schlüssel: <b>Einstellungen → Apps → Spotify Flex → Konfiguration</b>.</p>
    </section>`;
}

async function saveApp(values) {
  const r = await api("api/config/app", { method: "PUT", body: values });
  S.app = { ...(S.app || {}), settings: r.settings };
  render();
  toast(r.restarted ? "Gespeichert – Empfänger startet neu." : "Gespeichert.");
  if (r.restarted) setTimeout(() => refresh(false), 6000);
}

function viewAnalysis() {
  const a = S.analysis;
  if (!a) return `<section class="card"><h2>Analyse</h2><p class="desc">Der Zustand der Liedtext-Analyse wird geladen …</p></section>`;
  if (a.unreachable) return `<section class="card"><h2>Analyse</h2><p class="desc err">Analyse nicht erreichbar. Die Seite versucht es automatisch erneut.</p></section>`;
  const ms = (v, signed = false) => (v === null || v === undefined ? "–" : `${signed && v > 0 ? "+" : ""}${esc(v)} ms`);
  const WHY = { no_result: "noch kein Analyseergebnis", no_source: "Quelltext nicht im Zwischenspeicher", untimed: "Quelle ohne Zeitstempel", no_match: "keine Zeile mit gleichem Text und Wortzeiten" };
  const dev = (d) => (d.src_dev_median_ms == null
    ? `<td title="${esc(WHY[d.src_dev_why] || "nicht verfügbar")}">–</td>`
    : `<td title="${esc(d.src_matched)} Zeilen verglichen, größte Abweichung ${esc(d.src_dev_max_abs_ms)} ms">${ms(d.src_dev_median_ms, true)} (max. ${esc(d.src_dev_max_abs_ms)} ms)</td>`);
  const when = (t) => (t ? new Date(t * 1000).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "–");
  if (!a.enabled) {
    return `<section class="card"><h2>Analyse</h2><p class="desc">Die Liedtext-Analyse ist in den App-Optionen ausgeschaltet.</p>
      <dl class="kv"><dt>Abzweig-Nachrichten</dt><dd>${esc(a.tap_messages)}</dd></dl></section>`;
  }
  const state = a.running ? `Analysiert gerade Titel ${esc(a.running)}` : "Bereit, kein Auftrag";
  const errors = (a.last_errors || []).length
    ? `<dl class="kv">${a.last_errors.map((e) => `<dt>${esc(when(e.at))}</dt><dd>${esc(e.track_id)}: ${esc(e.reason)}</dd>`).join("")}</dl>`
    : `<p class="hint">Keine Fehler.</p>`;
  const m = a.memory || {};
  const mb = (v) => (v === null || v === undefined ? "–" : `${esc(v)} MB`);
  const memory = `Prozess ${mb(m.rss_mb)} · anonym ${mb(m.anon_mb)} · Dateicache ${mb(m.file_mb)} (aktiv ${mb(m.active_file_mb)}, inaktiv ${mb(m.inactive_file_mb)})`;
  const rows = (a.diag || []).map((d) => `<tr><td>${esc(d.track_id)}</td><td>${ms(d.latency_ms)}</td><td>${ms(d.label_vs_spotify_ms, true)}</td>
      <td>${ms(d.label_vs_heard_ms, true)}</td>${dev(d)}<td>${ms(d.ahead_ms)}</td><td>${ms(d.tap_age_ms)}</td><td>${esc(d.samples ?? "–")}</td><td>${esc(when(d.at))}</td></tr>`).join("");
  return `<section class="card"><h2>Analyse</h2>
      <dl class="kv"><dt>Zustand</dt><dd>${state}</dd>
        <dt>Wartend</dt><dd>${a.waiting ? esc(a.waiting) : "–"}</dd>
        <dt>Fertig</dt><dd>${esc(a.done)}</dd><dt>Verworfen</dt><dd>${esc(a.dropped)}</dd><dt>Fehlgeschlagen</dt><dd>${esc(a.failed)}</dd>
        <dt title="Prozess: Hauptprozess der App (VmRSS). Anonym und Dateicache: ganzer Container (cgroup); der Dateicache kann jederzeit freigegeben werden.">Arbeitsspeicher</dt><dd>${memory}</dd>
        <dt>Freier Speicher (Minimum)</dt><dd>${a.min_mem_available_mb == null ? "–" : `${esc(a.min_mem_available_mb)} MB`}</dd>
        <dt>Abzweig-Nachrichten</dt><dd>${esc(a.tap_messages)}</dd></dl></section>
    <section class="card"><h2>Letzte Fehler</h2>${errors}</section>
    <section class="card"><h2>Zeitzuordnung je Titel</h2>
      <p class="desc">Die letzten 20 Titel. <b>Latenz</b>: gemessene Verzögerung Spotify-Position bis hörbar. <b>Aufnahme zu Spotify</b> und <b>zu hörbar</b>: wie weit die Zeit des aufgenommenen Audios von der Spotify-Position bzw. der hörbaren Position (Spotify minus Latenz) abweicht – das prüft die Zuordnung der App. <b>Analyse zu Quellzeiten</b>: Median der Differenz zwischen dem ersten Wort jeder analysierten Zeile und dem Zeitstempel derselben Zeile im Quelltext – das prüft die Analyse. <b>Vorlauf</b> und <b>Aufnahmealter</b>: Vorsprung und Alter des abgezweigten Audios.</p>
      ${rows ? `<div class="tbl-wrap"><table class="tbl"><thead><tr><th>Titel</th><th>Latenz</th><th>Aufnahme zu Spotify</th><th>Aufnahme zu hörbar</th><th>Analyse zu Quellzeiten</th><th>Vorlauf</th><th>Aufnahmealter</th><th>Messwerte</th><th>Zeit</th></tr></thead><tbody>${rows}</tbody></table></div>`
        : `<p class="hint">Noch keine Zuordnung gemessen. Sie entsteht, sobald ein Titel aufgenommen wird.</p>`}</section>`;
}

function viewSystem() {
  const st = S.state;
  const integ = { installed: "installiert – Home Assistant einmal neu starten", updated: "aktualisiert – Home Assistant einmal neu starten", current: "installiert und aktuell", disabled: "in den App-Optionen ausgeschaltet", unavailable: "konnte nicht installiert werden (kein Zugriff auf den HA-Ordner)", error: "Fehler – siehe Protokoll" }[st.integration] || "unbekannt";
  const lat = st.player && st.player.track && st.player.track.latency_ms;
  const net = st.network;
  let netHtml = `<p class="hint">Noch kein Bericht.</p>`;
  if (net) {
    const when = new Date(net.checked_at * 1000).toLocaleString("de-DE", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
    netHtml = (net.unreachable || []).length
      ? `<p class="desc">Geprüft am ${esc(when)}: ${net.unreachable.length} Spotify-Server aus deinem Netz nicht erreichbar – werden automatisch umgeleitet.</p>
         <dl class="kv">${net.unreachable.map((u) => `<dt>${esc(u.host)}</dt><dd>${esc(u.ips.join(", "))} → ${esc(net.overrides[u.host] || "keine Ausweich-Adresse")}</dd>`).join("")}</dl>`
      : `<p class="desc ok-text">Geprüft am ${esc(when)}: alle ${esc(net.checked)} Spotify-Server erreichbar.</p>`;
  }
  return `<section class="card"><h2>Home Assistant</h2>
      <dl class="kv"><dt>Integration</dt><dd>Spotify Flex Player – ${esc(integ)}</dd>
        <dt>Audio-Verzögerung</dt><dd>${lat ? `${(lat / 1000).toFixed(2).replace(".", ",")} s (gemessen, für den Liedtext)` : "wird beim Abspielen gemessen"}</dd></dl>
      <div class="btn-row"><button class="btn" data-act="token">API-Token anzeigen</button></div>
      <p class="hint" id="token-out" hidden></p>
    </section>
    ${viewSoloist()}
    ${viewReceiver()}
    ${viewReset()}
    <section class="card"><h2>Netzwerk</h2>${netHtml}</section>`;
}

function viewReset() {
  const r = S.reset, tg = r.targets;
  if (!tg) return "";
  const hint = "Gelöscht werden Wortzeiten, Takt und Dynamik. Das Lied wird nicht aufbewahrt: Die Titel müssen danach neu gehört werden, erst dann entsteht die neue Analyse.";
  if (r.preview) {
    const p = r.preview, what = r.kind === "current" ? `den Titel „${p.label}“` : `die Playlist „${p.label}“ (${p.count} Titel)`;
    return `<section class="card"><h2>Liedtext-Analyse</h2>
      <p class="desc"><b>Wirklich zurücksetzen?</b> Die Analyse für ${esc(what)} wird gelöscht. ${esc(hint)}</p>
      <div class="btn-row"><button class="btn danger" data-act="rs-yes">Ja, zurücksetzen</button>
        <button class="btn" data-act="rs-no">Abbrechen</button></div>
      <p class="hint">Die Bestätigung gilt ${esc(p.ttl_s)} Sekunden.</p></section>`;
  }
  const opts = (tg.playlists || []).map((o) => `<option value="${esc(o.id)}"${o.id === r.pl ? " selected" : ""}>${esc(o.name)} (${esc(o.tracks)})</option>`).join("");
  return `<section class="card"><h2>Liedtext-Analyse</h2>
    <p class="desc">Eine schlechte Auswertung verwerfen und von vorn beginnen lassen. ${esc(hint)}</p>
    <div class="btn-row"><button class="btn" data-act="rs-cur"${tg.current ? "" : " disabled"}>Aktuellen Titel zurücksetzen</button></div>
    ${tg.current ? `<p class="hint">Läuft gerade: ${esc(tg.current.name)}</p>` : `<p class="hint">Gerade läuft kein Titel.</p>`}
    <div class="btn-row"><select data-act-select="rs-pl-pick" aria-label="Playlist">${opts || `<option value="">keine Playlist bekannt</option>`}</select>
      <button class="btn" data-act="rs-pl"${opts ? "" : " disabled"}>Playlist zurücksetzen</button></div>
  </section>`;
}

/* ------------------------------------------------------------ Aktionen */
async function saveSpeaker(id, values) {
  const r = await api(`api/config/speakers/${encodeURIComponent(id)}`, { method: "PUT", body: values });
  S.speakers = r.all || S.speakers;
  S.groups = r.groups || S.groups;
}

document.addEventListener("click", async (ev) => {
  const tab = ev.target.closest("#tabs button");
  if (tab) { S.tab = tab.dataset.tab; S.editGroup = null; try { localStorage.setItem("sf-tab", S.tab); } catch (_) { /* privat */ } render(); if (S.tab === "analysis") loadAnalysis().then(render); return; }
  const el = ev.target.closest("[data-act]");
  if (!el) return;
  const act = el.dataset.act;
  const spk = el.closest(".spk");
  const sid = spk && spk.dataset.id;
  const s = sid && S.speakers.find((x) => x.id === sid);
  switch (act) {
    case "web-login": return once("login", async () => { const r = await api("api/web/authorize", { method: "POST" }); window.open(r.url, "_blank", "noopener"); });
    case "web-finish": return once("finish", async () => {
      const r = await api("api/web/finish", { method: "POST", body: { url: $("#web-paste").value } });
      toast(`Bibliothek verbunden${r.name ? ` (${r.name})` : ""}.`); await refresh(true);
    });
    case "web-logout": if (!confirm("Bibliothek wirklich trennen?")) return undefined;
      return once("wlo", async () => { await api("api/web/logout", { method: "POST" }); await refresh(true); });
    case "spk-open": S.openSpk = S.openSpk === sid ? null : sid; return render();
    case "hide": return once("hide" + sid, async () => { await saveSpeaker(sid, { hidden: !s.hidden }); render(); toast(s.hidden ? "Lautsprecher wird wieder angezeigt." : "Lautsprecher ausgeblendet."); });
    case "vol-toggle": {
      const key = el.dataset.key;
      const on = s[key] !== null && s[key] !== undefined;
      return once("vt" + sid, async () => { await saveSpeaker(sid, { [key]: on ? null : (key === "max_volume" ? 80 : 40) }); render(); });
    }
    case "pair": return once("pair" + sid, async () => {
      const first = await api(`api/config/speakers/${encodeURIComponent(sid)}/pair`, { method: "POST", body: {} });
      if (first && first.paired) { toast("Bereits gekoppelt."); await refresh(true); return; }
      const pin = prompt(`${s.name} zeigt jetzt eine PIN an (z. B. auf dem Fernseher). Bitte eingeben:`);
      if (!pin) return;
      await api(`api/config/speakers/${encodeURIComponent(sid)}/pair`, { method: "POST", body: { pin } });
      toast(`${s.name} ist gekoppelt.`); await refresh(true);
    });
    case "g-new": S.editGroup = "new"; render(); $("#g-name")?.focus(); return undefined;
    case "g-edit": { const gid = el.closest(".grp").dataset.gid; S.editGroup = S.editGroup === gid ? null : gid; render(); return undefined; }
    case "g-cancel": S.editGroup = null; return render();
    case "g-save": return once("gsave", async () => {
      const box = el.closest(".editor");
      const name = $("#g-name", box).value.trim();
      const speakers = [...box.querySelectorAll("input[type=checkbox]:checked")].map((c) => c.value);
      const gid = box.dataset.gid;
      const r = gid
        ? await api(`api/groups/${encodeURIComponent(gid)}`, { method: "PUT", body: { name, speakers } })
        : await api("api/groups", { method: "POST", body: { name, speakers } });
      S.groups = r.groups || S.groups; S.editGroup = null; render();
      toast(`Gruppe „${name}“ gespeichert.`);
    });
    case "g-del": {
      const g = S.groups.find((x) => x.id === el.closest(".grp").dataset.gid);
      if (!g || !confirm(`Gruppe „${g.name}“ löschen?`)) return undefined;
      return once("gdel", async () => { const r = await api(`api/groups/${encodeURIComponent(g.id)}`, { method: "DELETE" }); S.groups = r.groups || []; render(); });
    }
    case "eq-toggle": S.eq.enabled = !S.eq.enabled; render(); return eqSend({ enabled: S.eq.enabled }, true);
    case "eq-preset": {
      const p = S.eq.presets.find((x) => x.id === el.dataset.id);
      Object.assign(S.eq, { preset: p.id, gains: p.gains.slice(), enabled: true });
      render();
      return eqSend({ preset: p.id }, true);
    }
    case "soloist-check": return once("soloist", async () => {
      S.state.soloist = await api("api/soloist/check", { method: "POST" });
      render();
      const err = S.state.soloist.error;
      if (err) toast(`Prüfung fehlgeschlagen: ${err}`, true);
      else toast(S.state.soloist.problem ? "Prüfung beendet – siehe Hinweis." : "Soloist ist geprüft.");
    });
    case "rs-cur": return once("rs", async () => {
      S.reset.preview = await api("api/lyrics/reset", { method: "POST", body: { kind: "current" } });
      S.reset.kind = "current"; render();
    });
    case "rs-pl": return once("rs", async () => {
      const id = ($("[data-act-select='rs-pl-pick']") || {}).value || S.reset.pl;
      if (!id) { toast("Bitte eine Playlist wählen.", true); return; }
      S.reset.pl = id;
      S.reset.preview = await api("api/lyrics/reset", { method: "POST", body: { kind: "playlist", target: id } });
      S.reset.kind = "playlist"; render();
    });
    case "rs-no": S.reset.preview = null; render(); return refresh(true);
    case "rs-yes": return once("rs", async () => {
      const p = S.reset.preview;
      S.reset.preview = null;
      try {
        const r = await api("api/lyrics/reset", { method: "POST", body: { token: p.token } });
        toast(`Zurückgesetzt: ${r.deleted} gelöscht, ${r.missing} ohne gespeicherte Analyse. Titel jetzt neu hören.`);
      } finally { render(); }
    });
    case "token": return once("tok", async () => {
      const t = await api("api/ha/token");
      const out = $("#token-out");
      out.hidden = false;
      out.innerHTML = `Für die manuelle Einrichtung: Host <code>127.0.0.1</code>, Port <code>${esc(t.port)}</code>, Token <code>${esc(t.token)}</code>`;
    });
    default: return undefined;
  }
});

document.addEventListener("input", (ev) => {
  const t = ev.target;
  if (t.matches(".spk input[type=range]")) t.nextElementSibling.textContent = `${t.value} %`;
});

document.addEventListener("change", (ev) => {
  const t = ev.target;
  if (t.dataset.actSelect === "rs-pl-pick") { S.reset.pl = t.value; return; }
  if (t.dataset.opt) {
    const key = t.dataset.opt;
    const value = key === "sync_offset_ms" ? Number(t.value) : t.value.trim();
    if (key === "sync_offset_ms" && (t.value === "" || !Number.isInteger(value))) { toast("Der Versatz muss eine ganze Zahl sein.", true); t.value = S.app.settings.sync_offset_ms; return; }
    if (key === "device_name" && !value) { toast("Der Gerätename darf nicht leer sein.", true); t.value = S.app.settings.device_name; return; }
    once("opt", () => saveApp({ [key]: value }));
    return;
  }
  const spk = t.closest(".spk");
  if (!spk || !t.dataset.key) return;
  const key = t.dataset.key;
  const value = key === "alias" ? t.value : Number(t.value);
  once("save" + spk.dataset.id + key, async () => {
    await saveSpeaker(spk.dataset.id, { [key]: value });
    if (key === "alias") { render(); toast("Name gespeichert."); }
  });
});

/* ------------------------------------------------------------ Start */
try { const saved = localStorage.getItem("sf-tab"); if (saved) S.tab = saved; } catch (_) { /* privat */ }
watchTheme();
render();
refresh(true);
setInterval(() => refresh(false), 15000);
