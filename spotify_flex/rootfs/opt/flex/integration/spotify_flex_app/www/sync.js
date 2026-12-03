/*
 * Spotify Flex Flow – Abgleich von Liedtext und Wiedergabe über die Uhr-Anker der App.
 * B3.3: Die Karte rät die Position nicht mehr aus dem Zeitpunkt der Zustands-Updates, sondern rechnet sie
 * aus dem Anker (heard_ms zur Server-Uhrzeit wall_ms), den die Integration per WebSocket-Abo liefert.
 * heard_ms enthält bereits den einzigen Feinregler (sync_offset_ms der App) – hier kommt nichts dazu.
 */

const PING = "spotify_flex_app/ping";
const SUBSCRIBE = "spotify_flex_app/subscribe";
const KEEP_SAMPLES = 5;   // jüngste Proben: begrenzt das Weglaufen der lokalen Uhr gegen die Server-Uhr

/** Lokale Uhr in ms: monoton (performance.now), auf Wanduhr-Basis (timeOrigin) – nie Date.now() für Abstände. */
export const localNow = () => performance.timeOrigin + performance.now();

/** Uhrabweichung Server − lokal aus der Probe mit der kürzesten Laufzeit (t1 − t0). */
export function estimateSkew(samples) {
  let best = null;
  for (const s of samples || []) if (!best || s.t1 - s.t0 < best.t1 - best.t0) best = s;
  return best ? best.server_ms - (best.t0 + best.t1) / 2 : 0;
}

/** Gehörte Position (ms) zur lokalen Zeit nowLocalMs; null ohne heard_ms. */
export function positionAt(anchor, nowLocalMs, skewMs) {
  if (!anchor || anchor.heard_ms === null || anchor.heard_ms === undefined) return null;
  return anchor.heard_ms + (anchor.playing ? nowLocalMs + skewMs - anchor.wall_ms : 0);
}

export class AnchorSync {
  /**
   * @param hass   HA-Objekt mit connection (sendMessagePromise, subscribeMessage)
   * @param opts   nur für Tests: now, setInterval, clearInterval, pingCount, pingEveryMs
   */
  constructor(hass, opts = {}) {
    this.hass = hass;
    this._now = opts.now || localNow;
    this._setInterval = opts.setInterval || ((fn, ms) => setInterval(fn, ms));
    this._clearInterval = opts.clearInterval || ((id) => clearInterval(id));
    this._pingCount = opts.pingCount ?? 5;
    this._pingEvery = opts.pingEveryMs ?? 60000;
    this._listeners = new Set();
    this._running = false;
    this._gen = 0;            // erhöht bei jedem start/stop: späte Antworten alter Läufe verwerfen
                              // (refresh() behält den Lauf; dort trennt das Abo-Token alte von neuen Antworten)
    this._reset();
  }

  _reset() {
    this.anchor = null;
    this.skew = null;
    this.available = null;    // null = unbekannt, true = Abo läuft, false = nicht verfügbar (Rückfall)
    this._samples = [];
  }

  get _conn() { return this.hass?.connection; }

  start() {
    if (this._running) return;
    const conn = this._conn;
    if (!conn?.subscribeMessage || !conn?.sendMessagePromise) { this.available = false; return; }
    this._running = true;
    const gen = ++this._gen;
    this._subscribe(gen);
    (async () => {
      for (let i = 0; i < this._pingCount && this._gen === gen; i++) await this._ping(gen);
      if (this._gen === gen) this._timer = this._setInterval(() => this._tick(gen), this._pingEvery);
    })();
  }

  stop() {
    this._running = false;
    this._gen++;
    if (this._timer !== undefined) { this._clearInterval(this._timer); this._timer = undefined; }
    this._unsubscribe();
    this._reset();
  }

  /** Neu abonnieren (z. B. nach Neuladen der Integration kommen am alten Abo keine Anker mehr).
   *  Der alte Anker wird verworfen: nach einem Neustart der App beginnt seq wieder bei 1, und der
   *  frische Anker desselben Titels darf nicht als „älter“ verworfen werden. */
  refresh() {
    if (!this._running) return;
    this._unsubscribe();
    this.anchor = null;
    this._subscribe(this._gen);
  }

  /** 60-s-Takt: Uhr nachmessen; ist das Abo fehlgeschlagen (z. B. not_loaded beim Start der
   *  Integration), es hier erneut versuchen – nicht, solange noch ein Versuch läuft. */
  _tick(gen) {
    if (this._gen !== gen) return;
    if (this.available === false && !this._sub) this._subscribe(gen);
    this._ping(gen);
  }

  /** Gehörte Position in ms oder null (kein Anker, kein passender Titel, Uhrabweichung noch unbekannt). */
  position(nowLocalMs = this._now(), trackUri = undefined) {
    const a = this.anchor;
    if (!a || this.skew === null) return null;
    if (trackUri !== undefined && a.track_uri !== trackUri) return null;
    return positionAt(a, nowLocalMs, this.skew);
  }

  /** Rückruf bei jedem übernommenen Anker; gibt eine Abmeldefunktion zurück. */
  onAnchor(cb) {
    this._listeners.add(cb);
    return () => this._listeners.delete(cb);
  }

  async _ping(gen) {
    try {
      const t0 = this._now();
      const res = await this._conn.sendMessagePromise({ type: PING });
      const t1 = this._now();
      if (this._gen !== gen || !Number.isFinite(res?.server_ms)) return;
      this._samples = [...this._samples, { t0, t1, server_ms: res.server_ms }].slice(-KEEP_SAMPLES);
      this.skew = estimateSkew(this._samples);
    } catch (err) {   // ältere Integration ohne ping: Position bleibt null → Rückfall auf den Zustand
      console.debug("spotify-flex: ping fehlgeschlagen", err);
    }
  }

  _subscribe(gen) {
    const token = {};
    this._sub = token;
    let p;
    try { p = Promise.resolve(this._conn.subscribeMessage((ev) => { if (this._sub === token) this._onEvent(ev); }, { type: SUBSCRIBE })); }
    catch (err) { p = Promise.reject(err); }
    p.then((unsub) => {
      if (this._sub === token && this._gen === gen) { token.unsub = unsub; this.available = true; }
      else if (typeof unsub === "function") unsub();     // inzwischen gestoppt/erneuert: gleich wieder abmelden
    }, (err) => {
      console.debug("spotify-flex: Anker-Abo fehlgeschlagen", err);
      if (this._sub === token) { this._sub = null; this.available = false; }
    });
  }

  _unsubscribe() {
    const token = this._sub;
    this._sub = null;
    if (token?.unsub) { try { token.unsub(); } catch (_) { /* Verbindung schon weg */ } }
  }

  _onEvent(ev) {
    if (!ev || !("anchor" in ev)) return;              // z. B. dynamics-Ereignisse
    const a = ev.anchor;
    if (!a) { this.anchor = null; return; }
    const cur = this.anchor;
    if (cur && a.track_uri === cur.track_uri && !(a.seq > cur.seq)) return;   // alter oder doppelter Anker
    this.anchor = a;
    for (const cb of this._listeners) { try { cb(a); } catch (_) { /* Zuhörer-Fehler nicht weitergeben */ } }
  }
}
