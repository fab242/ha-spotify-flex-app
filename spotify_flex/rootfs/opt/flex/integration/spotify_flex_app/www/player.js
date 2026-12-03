/*
 * Spotify Flex Flow – Player: Position, Cover-Flow, Lieblingssong, Spulen, Sleep-Timer, Warteschlange.
 * B3.2: aus spotify-flex-flow-card.js 2.8.8 (fab242/spotify-flex-flow-card, 5eb8929) unverändert herausgelöst.
 */
import { svg, esc } from "./card.js";

/* Methoden von SpotifyFlexFlowCard; spotify-flex-flow-card.js hängt sie per addMethods an. */
export class PlayerMethods {

  /* Uhrabweichung Browser ↔ Home Assistant: aus live beobachteten Positions-Updates
     (Zustellung dauert nur Millisekunden) – sonst wäre der Liedtext je nach Gerät versetzt. */
  _trackSkew() {
    const upd = this._attrs.media_position_updated_at;
    if (!upd || upd === this._s.lastUpd) return;
    const first = this._s.lastUpd === undefined;
    this._s.lastUpd = upd;
    if (first) return; // Wert beim Laden kann alt sein
    if (!(Number(this._attrs.media_position) > 0)) return; // Startzeit in der Zukunft (Titelwechsel)
    const sample = Date.now() - new Date(upd).getTime();
    if (!Number.isFinite(sample)) return;
    const arr = (this._s.skews = [...(this._s.skews || []), sample].slice(-12));
    this._s.skew = Math.min(...arr);
  }

  _position() {
    const a = this._attrs;
    let pos = Number(a.media_position || 0);
    if (this._st?.state === "playing" && a.media_position_updated_at) {
      const el = (Date.now() - (this._s.skew || 0) - new Date(a.media_position_updated_at).getTime()) / 1000;
      if (el > 0 && Number.isFinite(el)) pos += el;
    }
    const dur = Number(a.media_duration || 0);
    return dur ? Math.min(pos, dur) : pos;
  }

  _paintFlow() {
    const on = this._config.cover_flow !== false;
    const prev = this._$(".side.prev"), next = this._$(".side.next");
    const set = (btn, src) => {
      const im = btn.querySelector("img");
      if (on && src) { if (im.getAttribute("src") !== src) im.src = src; btn.classList.add("has"); }
      else { im.removeAttribute("src"); btn.classList.remove("has"); }
    };
    set(prev, this._s.prevArt && this._s.prevArt !== this._s.lastArt ? this._s.prevArt : null);
    set(next, this._s.nextArt);
  }

  async _loadNext() {
    if (this._config.cover_flow === false || !this._st || !this._attrs.media_title) { this._s.nextArt = null; return; }
    const key = this._s.trackUri;
    try {
      const q = await this._resp("queue");
      if (key !== this._s.trackUri) return;
      this._s.nextArt = q.items?.[0]?.image || null;
      this._s.queueCache = q;
    } catch (_) { this._s.nextArt = null; }
    this._paintFlow();
  }

  _paintLike() {
    const b = this._$('[data-a="like"]');
    if (!b) return;
    b.innerHTML = svg(this._s.liked ? "heart" : "heartO");
    b.classList.toggle("on", !!this._s.liked);
    b.disabled = !this._s.trackUri;
  }

  async _loadLike(uri) {
    try {
      const r = await this._resp("like", { action: "status", uri });
      if (uri === this._s.trackUri) { this._s.liked = !!r.liked; this._paintLike(); }
    } catch (_) { /* Bibliothek nicht verbunden */ }
  }

  _seekStart(ev) {
    const dur = Number(this._attrs.media_duration || 0);
    if (!dur) return;
    const g = ev.currentTarget;
    const at = (e) => { const r = g.getBoundingClientRect(); return Math.max(0, Math.min(1, (e.clientX - r.left) / r.width)) * dur; };
    g.setPointerCapture?.(ev.pointerId);
    this._seeking = at(ev); this._frame();
    const move = (e) => { this._seeking = at(e); this._frame(); };
    const up = (e) => {
      g.removeEventListener("pointermove", move); g.removeEventListener("pointerup", up); g.removeEventListener("pointercancel", up);
      const target = at(e); this._seeking = null;
      for (const box of this._lyricsTargets()) box._ballMotion = null;
      this._once("seek", () => this._player("media_seek", { seek_position: Math.round(target) }));
    };
    g.addEventListener("pointermove", move); g.addEventListener("pointerup", up); g.addEventListener("pointercancel", up);
  }

  /* timer */
  _openTimer() {
    const ends = this._timerEnds;
    const items = [15, 30, 45, 60, 90, 120].map((m) => `<button class="pill" data-a="sleep" data-min="${m}">${m} min</button>`).join("");
    this._sheet("timer", `${this._head("Sleep-Timer", "timer")}
      <p class="hint center">${ends ? `Läuft – Wiedergabe stoppt um ${new Date(ends).toLocaleTimeString("de-DE", { hour: "2-digit", minute: "2-digit" })} Uhr.` : "Wiedergabe nach einer Zeit automatisch pausieren."}</p>
      <div class="pills">${items}</div>
      ${ends ? `<div class="pills"><button class="pill off" data-a="sleep" data-min="0">${svg("power")} Timer aus</button></div>` : ""}`, "small");
  }

  /* queue */
  async _openQueue(refresh = false) {
    if (!refresh) this._sheet("queue", `${this._head("Warteschlange", "queue")}<div class="list"><p class="lmsg">Wird geladen …</p></div>`);
    this._s.queueKey = this._s.trackUri;
    try {
      const q = await this._resp("queue");
      if (this._s.sheet !== "queue") return;
      const rows = [];
      if (q.current) rows.push(this._row(q.current, "current"));
      (q.items || []).forEach((it) => rows.push(this._row(it)));
      this._$(".sheet .list").innerHTML = rows.join("") || `<p class="lmsg">Die Warteschlange ist leer.</p>`;
    } catch (err) {
      const l = this._$(".sheet .list");
      if (l) l.innerHTML = `<p class="lmsg err">${esc(err.message || err)}</p>`;
    }
  }
}
