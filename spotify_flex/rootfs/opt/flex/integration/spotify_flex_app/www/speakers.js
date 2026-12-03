/*
 * Spotify Flex Flow – Lautsprecher, Gruppen und Equalizer.
 * B3.2: aus spotify-flex-flow-card.js 2.8.8 (fab242/spotify-flex-flow-card, 5eb8929) unverändert herausgelöst.
 */
import { DOMAIN, svg, esc } from "./card.js";

/* Methoden von SpotifyFlexFlowCard; spotify-flex-flow-card.js hängt sie per addMethods an. */
export class SpeakersMethods {

  _speakers() {
    const hass = this._hass;
    const listed = this._attrs.speaker_entities;
    if (Array.isArray(listed) && listed.length) {
      return listed.map((id) => hass.states[id]).filter(Boolean)
        .sort((a, b) => this._speakerName(a).localeCompare(this._speakerName(b), "de"));
    }
    const ents = hass?.entities || {};
    return Object.keys(hass?.states || {})
      .filter((id) => id.startsWith("media_player.") && id !== this._config.entity
        && (ents[id]?.platform === DOMAIN || (!ents[id] && /_spotify_flex$/.test(id))))
      .map((id) => hass.states[id])
      .sort((a, b) => String(a.attributes.friendly_name).localeCompare(String(b.attributes.friendly_name), "de"));
  }

  _groupEntity() {
    const hass = this._hass;
    if (this._config.group_entity) return hass.states[this._config.group_entity];
    if (this._attrs.group_entity && hass.states[this._attrs.group_entity]) return hass.states[this._attrs.group_entity];
    const ents = hass?.entities || {};
    const id = Object.keys(hass?.states || {}).find((e) => e.startsWith("select.")
      && (ents[e]?.platform === DOMAIN || (!ents[e] && /^select\.spotify_flex_(lautsprecher_gruppe|speaker_group)$/.test(e))));
    return id ? hass.states[id] : null;
  }

  _speakerName(st) {
    return String(st.attributes.friendly_name || st.entity_id).replace(/\s*Spotify Flex$/i, "");
  }

  /* speakers */
  _openSpeakers() { this._sheet("speakers", ""); this._renderSpeakers(); }

  _renderSpeakers() {
    const g = this._groupEntity();
    const opts = (g?.attributes?.options || []).filter((o) => o);
    const chips = opts.map((o) => `<button class="gchip ${g.state === o ? "on" : ""}" data-a="group" data-opt="${esc(o)}">${o === "Aus" ? svg("power") : svg("speaker")}<span>${esc(o)}</span></button>`).join("");
    const cards = this._speakers().map((st) => {
      const on = st.state !== "off" && st.state !== "unavailable";
      const v = Math.round((st.attributes.volume_level ?? 0) * 100);
      return `<div class="spk-card ${on ? "on" : ""} ${st.state === "unavailable" ? "na" : ""}">
        <button class="spk-main" data-a="spk" data-id="${esc(st.entity_id)}" ${st.state === "unavailable" ? "disabled" : ""}>
          <span class="spk-ic">${svg("speaker")}</span>
          <span class="spk-txt"><span class="spk-name">${esc(this._speakerName(st))}</span>
          <span class="spk-state">${st.state === "unavailable" ? "nicht erreichbar" : on ? (st.state === "playing" ? "spielt" : "aktiv") : "aus"}</span></span>
          <span class="switch ${on ? "on" : ""}" aria-hidden="true"></span>
        </button>
        <div class="spk-btns"><button class="pill xs ${this._attrs.source === this._speakerName(st) ? "on" : ""}" data-a="only" data-name="${esc(this._speakerName(st))}" ${st.state === "unavailable" ? "disabled" : ""}>Nur hier</button></div>
        ${on ? `<div class="spk-volrow">${svg("vol")}<input class="spk-vol" type="range" min="0" max="100" value="${v}" style="--p:${v}%" data-id="${esc(st.entity_id)}" aria-label="Lautstärke ${esc(this._speakerName(st))}"><span class="spk-pct">${v}%</span></div>` : ""}
      </div>`;
    }).join("");
    const html = `${this._head("Lautsprecher & Gruppen", "speaker")}
      ${chips ? `<h4 class="grp">Gruppen</h4><div class="gchips">${chips}</div>` : ""}
      <h4 class="grp">Lautsprecher</h4>
      <div class="spk-grid">${cards || `<p class="lmsg">Keine Spotify-Flex-Lautsprecher gefunden.</p>`}</div>
      <p class="hint">„Nur hier“ spielt nur auf dieser Box, der Schalter nimmt eine Box dazu oder heraus. Gruppen legst du in der Spotify-Flex-App an (mehrere Boxen einschalten → „+ Auswahl als Gruppe“).</p>`;
    const sheet = this._$(".sheet");
    if (this._s.sheet !== "speakers") return;
    if (sheet.contains(this.shadowRoot.activeElement) && this.shadowRoot.activeElement?.matches?.(".spk-vol")) return;
    sheet.innerHTML = html;
  }

  /* equalizer */
  async _openEq() {
    this._sheet("eq", `${this._head("Equalizer", "eq")}<p class="lmsg">Wird geladen …</p>`);
    try {
      this._s.eq = await this._resp("equalizer");
      this._eqMark();
      if (this._s.sheet === "eq") this._renderEq();
    } catch (err) {
      const msg = /not found|nicht gefunden|Unknown service|unknown/i.test(err?.message || "")
        ? "Für den Equalizer Home Assistant einmal neu starten (neue Version der Integration)."
        : (err?.message || String(err));
      if (this._s.sheet === "eq") this._$(".sheet .lmsg").textContent = msg;
    }
  }

  _eqMark() {
    this._$('.actions [data-a="eq"]')?.classList.toggle("on", !!this._s.eq?.enabled);
  }

  _renderEq() {
    const e = this._s.eq;
    if (!e || this._s.sheet !== "eq") return;
    const name = !e.enabled ? "Aus" : e.preset === "custom" ? "Eigene Einstellung" : (e.presets.find((p) => p.id === e.preset) || {}).name || "";
    this._$(".sheet").innerHTML = `${this._head("Equalizer", "eq", `<button class="switch ${e.enabled ? "on" : ""}" data-a="eq-toggle" role="switch" aria-checked="${!!e.enabled}" aria-label="Equalizer an oder aus"></button>`)}
      <div class="eq-wrap"></div>
      <div class="eq-name">${esc(name)}</div>
      <div class="gchips eq-presets">${e.presets.map((p) => `<button class="gchip ${e.enabled && e.preset === p.id ? "on" : ""}" data-a="eq-preset" data-id="${esc(p.id)}">${esc(p.name)}</button>`).join("")}</div>
      <p class="hint center">Punkte ziehen oder Voreinstellung wählen – wirkt sofort auf allen Lautsprechern.</p>`;
    this._drawEq();
    const wrap = this._$(".eq-wrap");
    wrap.addEventListener("pointerdown", (ev) => this._eqDown(ev));
    wrap.addEventListener("keydown", (ev) => this._eqKey(ev));
    this._eqMark();
  }

  _eqGeo() {
    const wrap = this._$(".eq-wrap");
    const w = Math.max(260, Math.round(wrap?.clientWidth || 600));
    return { w, h: 200, l: 30, r: 22, t: 24, b: 40 };
  }

  _drawEq() {
    const e = this._s.eq, wrap = this._$(".eq-wrap");
    if (!e || !wrap) return;
    const G = this._eqGeo(), n = e.bands.length, max = e.max;
    const X = (i) => G.l + (i * (G.w - G.l - G.r)) / (n - 1);
    const Y = (g) => G.t + ((max - g) * (G.h - G.t - G.b)) / (2 * max);
    const pts = e.gains.map((g, i) => [X(i), Y(g)]);
    let d = `M${pts[0][0]},${pts[0][1]}`;
    for (let i = 0; i < n - 1; i++) {
      const p0 = pts[i - 1] || pts[i], p1 = pts[i], p2 = pts[i + 1], p3 = pts[i + 2] || p2;
      d += ` C${p1[0] + (p2[0] - p0[0]) / 6},${p1[1] + (p2[1] - p0[1]) / 6} ${p2[0] - (p3[0] - p1[0]) / 6},${p2[1] - (p3[1] - p1[1]) / 6} ${p2[0]},${p2[1]}`;
    }
    const base = G.h - G.b;
    const hz = (f) => (f >= 1000 ? `${String(f / 1000).replace(".", ",")}k` : `${f}`);
    const db = (g) => `${g > 0 ? "+" : ""}${String(g).replace(".", ",")} dB`;
    const drag = this._s.eqDrag;
    wrap.innerHTML = `<svg class="eq-svg ${e.enabled ? "" : "off"}" viewBox="0 0 ${G.w} ${G.h}" width="${G.w}" height="${G.h}">
      <defs><linearGradient id="sf-eq-fill" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="var(--acc)" stop-opacity=".28"/><stop offset="1" stop-color="var(--acc)" stop-opacity="0"/></linearGradient></defs>
      ${[max, 0, -max].map((g) => `<line class="eq-grid ${g === 0 ? "zero" : ""}" x1="${G.l}" x2="${G.w - G.r}" y1="${Y(g)}" y2="${Y(g)}"/><text class="eq-lbl" x="2" y="${Y(g) + 4}">${g > 0 ? "+" : g < 0 ? "−" : ""}${Math.abs(g)}</text>`).join("")}
      <path class="eq-area" d="${d} L${pts[n - 1][0]},${base} L${pts[0][0]},${base} Z"/>
      <path class="eq-curve" d="${d}"/>
      ${pts.map(([x, y], i) => `<g class="eq-dot ${drag === i ? "active" : ""}" data-band="${i}" tabindex="0" role="slider" aria-label="${hz(e.bands[i])} Hz" aria-valuemin="${-max}" aria-valuemax="${max}" aria-valuenow="${e.gains[i]}" aria-valuetext="${db(e.gains[i])}">
        <circle class="eq-knob" cx="${x}" cy="${y}" r="${drag === i ? 11 : 8}"/>
        ${drag === i ? `<text class="eq-val" x="${x}" y="${Math.max(13, y - 15)}">${db(e.gains[i])}</text>` : ""}
        <text class="eq-hz" x="${x}" y="${G.h - 14}">${hz(e.bands[i])}</text></g>`).join("")}
    </svg>`;
    this._eqX = X; this._eqG = G;
  }

  _eqPoint(ev) {
    const svgEl = this._$(".eq-svg"), r = svgEl.getBoundingClientRect(), G = this._eqG, e = this._s.eq;
    const x = ((ev.clientX - r.left) / r.width) * G.w, y = ((ev.clientY - r.top) / r.height) * G.h;
    let band = 0;
    for (let i = 1; i < e.bands.length; i++) if (Math.abs(this._eqX(i) - x) < Math.abs(this._eqX(band) - x)) band = i;
    const g = e.max - ((y - G.t) * 2 * e.max) / (G.h - G.t - G.b);
    return { band, gain: Math.round(Math.max(-e.max, Math.min(e.max, g)) * 2) / 2 };
  }

  _eqSet(band, gain) {
    const e = this._s.eq;
    if (e.gains[band] === gain && e.enabled) return;
    e.gains = e.gains.map((g, i) => (i === band ? gain : g));
    const ch = { gains: e.gains };
    if (!e.enabled) { e.enabled = true; ch.enabled = true; }
    this._eqSend(ch);
  }

  _eqDown(ev) {
    if (!ev.target.closest(".eq-svg") || !this._s.eq) return;
    ev.preventDefault();
    const wrap = this._$(".eq-wrap");
    wrap.setPointerCapture?.(ev.pointerId);
    const p = this._eqPoint(ev);
    this._s.eqDrag = p.band;
    this._eqSet(p.band, p.gain); this._drawEq();
    const move = (e2) => { const q = this._eqPoint(e2); this._eqSet(this._s.eqDrag, q.gain); this._drawEq(); };
    const up = () => {
      wrap.removeEventListener("pointermove", move); wrap.removeEventListener("pointerup", up); wrap.removeEventListener("pointercancel", up);
      this._s.eqDrag = null;
      this._eqSend({}, true);
    };
    wrap.addEventListener("pointermove", move); wrap.addEventListener("pointerup", up); wrap.addEventListener("pointercancel", up);
  }

  _eqKey(ev) {
    const dot = ev.target.closest?.(".eq-dot");
    if (!dot) return;
    const step = { ArrowUp: 0.5, ArrowRight: 0.5, ArrowDown: -0.5, ArrowLeft: -0.5, PageUp: 3, PageDown: -3 }[ev.key];
    if (step === undefined && ev.key !== "Home") return;
    ev.preventDefault();
    const band = Number(dot.dataset.band), max = this._s.eq.max;
    this._eqSet(band, ev.key === "Home" ? 0 : Math.max(-max, Math.min(max, this._s.eq.gains[band] + step)));
    this._drawEq();
    this._$(`.eq-dot[data-band="${band}"]`)?.focus({ preventScroll: true });
  }

  _eqChange(changes, now) {
    Object.assign(this._s.eq, changes);
    this._renderEq();
    return this._eqSend(changes, now);
  }

  _eqSend(changes, now = false) {
    this._eqPending = { ...(this._eqPending || {}), ...changes };
    clearTimeout(this._eqTimer);
    const go = async () => {
      const body = this._eqPending; this._eqPending = null;
      if (!body || !Object.keys(body).length) { if (this._s.eqDrag === null) this._renderEq(); return; }
      try {
        const r = await this._resp("equalizer", body);
        if (this._s.eqDrag === null) { this._s.eq = r; this._renderEq(); } else this._s.eq.preset = r.preset;
        this._eqMark();
      } catch (err) { this._toast(err?.message || String(err), true); }
    };
    if (now) return go();
    this._eqTimer = setTimeout(go, 150);
    return undefined;
  }
}
