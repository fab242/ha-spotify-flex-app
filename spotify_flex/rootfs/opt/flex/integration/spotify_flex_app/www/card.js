/*
 * Spotify Flex Flow – Player-Kachel im Aufbau von HOMEii Flow, für die Spotify-Flex-App.
 * Helles Neumorph ohne Logo/Farbverlauf, Liedtext synchron zum AirPlay-Ton, Mediathek,
 * Suche, Warteschlange, Lieblingssongs, Sleep-Timer, Equalizer und Lautsprecher/Gruppen.
 *
 * B3.2: Hülle, Zustand und Rendern der Bereiche sowie die gemeinsamen Hilfen; die übrigen Methoden
 * liegen in player.js, lyrics.js, speakers.js und library.js und werden in spotify-flex-flow-card.js
 * an die Klasse gehängt.
 *
 * B3.3: Position aus dem Uhr-Anker der App (sync.js, WebSocket-Abo der Integration); ein Feinregler
 * (sync_offset_ms der App). lyrics_offset und karaoke_delay_ms wirken nicht mehr und werden ignoriert.
 */
import { AnchorSync } from "./sync.js";

const CARD_VERSION = "3.1.0";
const DOMAIN = "spotify_flex_app";

const P = {
  play: "M8 5.14v14l11-7-11-7z",
  pause: "M14 19h4V5h-4M6 19h4V5H6v14z",
  next: "M16 18h2V6h-2M6 18l8.5-6L6 6v12z",
  prev: "M6 18V6h2v12H6m3.5-6L18 6v12l-8.5-6z",
  shuffle: "M14.83 13.41l-1.41 1.41 3.13 3.13L14.5 20H20v-5.5l-2.04 2.04-3.13-3.13M14.5 4l2.04 2.04L4 18.59 5.41 20 17.96 7.46 20 9.5V4M10.59 9.17L5.41 4 4 5.41l5.17 5.17 1.42-1.41z",
  repeat: "M17 17H7v-3l-4 4 4 4v-3h12v-6h-2M7 7h10v3l4-4-4-4v3H5v6h2V7z",
  repeatOne: "M13 15V9h-1l-2 1v1h1.5v4M17 17H7v-3l-4 4 4 4v-3h12v-6h-2M7 7h10v3l4-4-4-4v3H5v6h2V7z",
  heart: "M12 21.35l-1.45-1.32C5.4 15.36 2 12.27 2 8.5 2 5.41 4.42 3 7.5 3c1.74 0 3.41.81 4.5 2.08C13.09 3.81 14.76 3 16.5 3 19.58 3 22 5.41 22 8.5c0 3.77-3.4 6.86-8.55 11.53L12 21.35z",
  heartO: "M12.1 18.55l-.1.1-.11-.1C7.14 14.24 4 11.39 4 8.5 4 6.5 5.5 5 7.5 5c1.54 0 3.04 1 3.57 2.36h1.86C13.46 6 14.96 5 16.5 5c2 0 3.5 1.5 3.5 3.5 0 2.89-3.14 5.74-7.9 10.05M16.5 3c-1.74 0-3.41.81-4.5 2.08C10.91 3.81 9.24 3 7.5 3 4.42 3 2 5.41 2 8.5c0 3.77 3.4 6.86 8.55 11.53L12 21.35l1.45-1.32C18.6 15.36 22 12.27 22 8.5 22 5.41 19.58 3 16.5 3z",
  queue: "M3 10h11v2H3v-2m0-4h11v2H3V6m0 8h7v2H3v-2m13-1v8l6-4-6-4z",
  timer: "M12 20a7 7 0 0 1-7-7 7 7 0 0 1 7-7 7 7 0 0 1 7 7 7 7 0 0 1-7 7m7.03-12.62 1.42-1.42c-.45-.51-.9-.97-1.41-1.41L17.62 6c-1.55-1.26-3.5-2-5.62-2a9 9 0 0 0-9 9 9 9 0 0 0 9 9c5 0 9-4.03 9-9 0-2.12-.74-4.07-1.97-5.62M11 14h2V8h-2m4-7H9v2h6V1z",
  history: "M13.5 8H12v5l4.28 2.54.72-1.21-3.5-2.08V8M13 3a9 9 0 0 0-9 9H1l3.96 4.03L9 12H6a7 7 0 0 1 7-7 7 7 0 0 1 7 7 7 7 0 0 1-7 7c-1.93 0-3.68-.79-4.94-2.06l-1.42 1.42A8.896 8.896 0 0 0 13 21a9 9 0 0 0 9-9 9 9 0 0 0-9-9",
  speaker: "M12 12a3 3 0 0 0-3 3 3 3 0 0 0 3 3 3 3 0 0 0 3-3 3 3 0 0 0-3-3m0 8a5 5 0 0 1-5-5 5 5 0 0 1 5-5 5 5 0 0 1 5 5 5 5 0 0 1-5 5m0-16a2 2 0 0 1 2 2 2 2 0 0 1-2 2 2 2 0 0 1-2-2c0-1.11.9-2 2-2m5-2H7c-1.11 0-2 .89-2 2v16a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V4a2 2 0 0 0-2-2z",
  vol: "M14 3.23v2.06c2.89.86 5 3.54 5 6.71s-2.11 5.84-5 6.7v2.07c4-.91 7-4.49 7-8.77 0-4.28-3-7.86-7-8.77M16.5 12c0-1.77-1-3.29-2.5-4.03V16c1.5-.71 2.5-2.24 2.5-4M3 9v6h4l5 5V4L7 9H3z",
  volOff: "M12 4 9.91 6.09 12 8.18M4.27 3 3 4.27 7.73 9H3v6h4l5 5v-6.73l4.25 4.26c-.67.51-1.42.93-2.25 1.17v2.07c1.38-.32 2.63-.95 3.68-1.81L19.73 21 21 19.73l-9-9M19 12c0 .94-.2 1.82-.54 2.64l1.51 1.51A8.916 8.916 0 0 0 21 12c0-4.28-3-7.86-7-8.77v2.06c2.89.86 5 3.54 5 6.71m-2.5 0c0-1.77-1-3.29-2.5-4.03v2.21l2.45 2.45c.05-.2.05-.42.05-.63z",
  plus: "M19 13h-6v6h-2v-6H5v-2h6V5h2v6h6v2z",
  minus: "M19 13H5v-2h14v2z",
  close: "M19 6.41 17.59 5 12 10.59 6.41 5 5 6.41 10.59 12 5 17.59 6.41 19 12 13.41 17.59 19 19 17.59 13.41 12z",
  back: "M20 11v2H8l5.5 5.5-1.42 1.42L4.16 12l7.92-7.92L13.5 5.5 8 11h12z",
  search: "M9.5 3A6.5 6.5 0 0 1 16 9.5c0 1.61-.59 3.09-1.56 4.23l.27.27h.79l5 5-1.5 1.5-5-5v-.79l-.27-.27A6.516 6.516 0 0 1 9.5 16 6.5 6.5 0 0 1 3 9.5 6.5 6.5 0 0 1 9.5 3m0 2C7 5 5 7 5 9.5S7 14 9.5 14 14 12 14 9.5 12 5 9.5 5z",
  dots: "M12 16a2 2 0 0 1 2 2 2 2 0 0 1-2 2 2 2 0 0 1-2-2 2 2 0 0 1 2-2m0-6a2 2 0 0 1 2 2 2 2 0 0 1-2 2 2 2 0 0 1-2-2 2 2 0 0 1 2-2m0-6a2 2 0 0 1 2 2 2 2 0 0 1-2 2 2 2 0 0 1-2-2 2 2 0 0 1 2-2z",
  grid: "M3 11h8V3H3m0 18h8v-8H3m10 8h8v-8h-8m0-10v8h8V3",
  list: "M3 4h18v2H3V4m0 7h18v2H3v-2m0 7h18v2H3v-2z",
  note: "M12 3v10.55c-.59-.34-1.27-.55-2-.55-2.21 0-4 1.79-4 4s1.79 4 4 4 4-1.79 4-4V7h4V3h-6z",
  album: "M12 11a1 1 0 0 0-1 1 1 1 0 0 0 1 1 1 1 0 0 0 1-1 1 1 0 0 0-1-1m0 5.5c-2.5 0-4.5-2-4.5-4.5S9.5 7.5 12 7.5s4.5 2 4.5 4.5-2 4.5-4.5 4.5M12 2A10 10 0 0 0 2 12a10 10 0 0 0 10 10 10 10 0 0 0 10-10A10 10 0 0 0 12 2z",
  artist: "M11 14c1 0 2.05.16 3.2.44-.81.87-1.2 1.89-1.2 3.06 0 .89.25 1.73.78 2.5H3v-2c0-.89.5-1.73 1.44-2.5.96-.78 2.23-1.39 3.81-1.85S10.81 14 11 14m0-2c-1.08 0-2-.39-2.8-1.17C7.41 10.05 7 9.11 7 8c0-1.08.41-2 1.2-2.8C9 4.41 9.92 4 11 4c1.11 0 2.05.41 2.83 1.2.78.8 1.17 1.72 1.17 2.8 0 1.11-.39 2.05-1.17 2.83-.78.78-1.72 1.17-2.83 1.17m7.5 2H22v2h-2v5.5a2.5 2.5 0 0 1-2.5 2.5 2.5 2.5 0 0 1-2.5-2.5 2.5 2.5 0 0 1 2.5-2.5c.36 0 .69.07 1 .21V14z",
  podcast: "M17 18.25V21.5H7v-3.25c0-1.25 2.25-2.25 5-2.25s5 1 5 2.25M12 5.5a6.5 6.5 0 0 1 6.5 6.5c0 1.25-.35 2.42-.96 3.41L16 14.5c.32-.75.5-1.6.5-2.5a4.5 4.5 0 0 0-4.5-4.5A4.5 4.5 0 0 0 7.5 12c0 .9.18 1.75.5 2.5l-1.54.91A6.5 6.5 0 0 1 5.5 12 6.5 6.5 0 0 1 12 5.5m0 3.5a3 3 0 0 1 3 3 3 3 0 0 1-3 3 3 3 0 0 1-3-3 3 3 0 0 1 3-3m0-7A10 10 0 0 1 22 12c0 2.25-.75 4.33-2 6l-1.5-1c.94-1.42 1.5-3.15 1.5-5a8 8 0 0 0-8-8 8 8 0 0 0-8 8c0 1.85.56 3.58 1.5 5L4 18c-1.25-1.67-2-3.75-2-6A10 10 0 0 1 12 2z",
  playlist: "M15 6H3v2h12V6m0 4H3v2h12v-2M3 16h8v-2H3v2M17 6v8.18c-.31-.11-.65-.18-1-.18a3 3 0 0 0-3 3 3 3 0 0 0 3 3 3 3 0 0 0 3-3V8h3V6h-5z",
  power: "M16.56 5.44l-1.45 1.45A5.969 5.969 0 0 1 18 12a6 6 0 0 1-6 6 6 6 0 0 1-6-6c0-2.17 1.16-4.06 2.88-5.12L7.44 5.44A7.961 7.961 0 0 0 4 12a8 8 0 0 0 8 8 8 8 0 0 0 8-8c0-2.72-1.36-5.12-3.44-6.56M13 3h-2v10h2",
  queueAdd: "M3 16h7v-2H3m11 0v-4h-2v4H8v2h4v4h2v-4h4v-2m-4-8H3v2h11m0-6H3v2h11V4z",
};
// eigene Strich-Icons aus Fabs HOMEii-Anpassung (Liedtext / Musik auswählen)
const STROKE = {
  lyrics: '<path d="M6 3h9l3 3v15H6zM15 3v4h3M9 11h6M9 15h6M9 19h4"/>',
  lyricsAdd: '<path d="M13 21H6V3h9l3 3v6M15 3v4h3M9 11h6M9 15h3M18 15v6M15 18h6"/>',
  lyricsEdit: '<path d="M11 21H6V3h9l3 3v4M15 3v4h3M9 11h6M9 15h3M13 21v-2.5l5.5-5.5 2.5 2.5-5.5 5.5z"/>',
  browse: '<path d="M3 5h13M3 10h13M3 15h9M20 7v10a2.5 2.5 0 1 1-2-2.45V9l4-1"/>',
  eq: '<path d="M6 3v5M6 12v9M12 3v11M12 18v3M18 3v2M18 9v12"/><circle cx="6" cy="10" r="2"/><circle cx="12" cy="16" r="2"/><circle cx="18" cy="7" r="2"/>',
};
const svg = (name) => STROKE[name]
  ? `<svg viewBox="0 0 24 24" aria-hidden="true" class="st">${STROKE[name]}</svg>`
  : `<svg viewBox="0 0 24 24" aria-hidden="true"><path d="${P[name] || P.note}"/></svg>`;
const esc = (v) => String(v ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
const fmt = (s) => {
  if (!Number.isFinite(s) || s < 0) return "0:00";
  s = Math.floor(s);
  const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = String(s % 60).padStart(2, "0");
  return h ? `${h}:${String(m).padStart(2, "0")}:${sec}` : `${m}:${sec}`;
};
const lsGet = (k, d) => { try { const v = localStorage.getItem(k); return v === null ? d : JSON.parse(v); } catch (_) { return d; } };
const rgbHsl = ([r, g, b]) => {
  r /= 255; g /= 255; b /= 255;
  const mx = Math.max(r, g, b), mn = Math.min(r, g, b), l = (mx + mn) / 2;
  if (mx === mn) return [0, 0, Math.round(l * 100)];
  const d = mx - mn, s2 = l > 0.5 ? d / (2 - mx - mn) : d / (mx + mn);
  const h = mx === r ? (g - b) / d + (g < b ? 6 : 0) : mx === g ? (b - r) / d + 2 : (r - g) / d + 4;
  return [Math.round(h * 60), Math.round(s2 * 100), Math.round(l * 100)];
};

/* Mittlere Farbe eines Covers (wie HOMEii: alle Pixel, kräftige/mittelhelle etwas stärker gewichtet) */
function coverAverage(img) {
  const n = 40, c = document.createElement("canvas");
  c.width = n; c.height = n;
  const ctx = c.getContext("2d", { willReadFrequently: true });
  ctx.drawImage(img, 0, 0, n, n);
  const d = ctx.getImageData(0, 0, n, n).data;   // wirft bei CORS-gesperrten Bildern
  let r = 0, g = 0, b = 0, w = 0, lo = 255, hi = 0, vx = 0, vy = 0, vw = 0, vs = 0;
  for (let i = 0; i < d.length; i += 4) {
    const y = 0.2126 * d[i] + 0.7152 * d[i + 1] + 0.0722 * d[i + 2];
    if (y < lo) lo = y; if (y > hi) hi = y;
    const R = d[i] / 255, G = d[i + 1] / 255, B = d[i + 2] / 255;
    const mx = Math.max(R, G, B), mn = Math.min(R, G, B), l = (mx + mn) / 2;
    const sat = mx === mn ? 0 : (mx - mn) / (1 - Math.abs(2 * l - 1));
    const wt = 0.35 + sat * 0.9 + (1 - Math.abs(l - 0.52)) * 0.55;
    if (sat > 0.25 && l > 0.12 && l < 0.9) {   // kräftige Farbe -> Farbton für die Akzentfarbe
      const ch = mx - mn;
      let hh = mx === R ? ((G - B) / ch) % 6 : mx === G ? (B - R) / ch + 2 : (R - G) / ch + 4;
      hh = (hh * 60 + 360) % 360;
      const vwt = sat * sat * (1 - Math.abs(l - 0.5));
      vx += Math.cos(hh * Math.PI / 180) * vwt; vy += Math.sin(hh * Math.PI / 180) * vwt; vw += vwt; vs += sat * vwt;
    }
    r += d[i] * wt; g += d[i + 1] * wt; b += d[i + 2] * wt; w += wt;
  }
  if (hi - lo < 12) return "blank";   // einfarbiger Platzhalter (z. B. schwarzes Leerbild) = kein Cover
  if (!w) return null;
  const avg = [r / w, g / w, b / w];
  avg.vivid = vw > d.length / 4 * 0.004 ? [Math.round((Math.atan2(vy, vx) * 180 / Math.PI + 360) % 360), vs / vw] : null;
  return avg;
}

try {  // Farbwechsel weich überblenden
  for (const name of ["--sf-bg", "--sf-hi", "--sf-lo", "--sf-lo2"]) CSS.registerProperty({ name, syntax: "<color>", inherits: true, initialValue: "#ffffff" });
} catch (_) { /* schon registriert oder nicht unterstützt */ }

const lsSet = (k, v) => { try { localStorage.setItem(k, JSON.stringify(v)); } catch (_) { /* privat */ } };

const BUTTONS = [
  { id: "speakers", label: "Lautsprecher / Gruppen" }, { id: "like", label: "Lieblingssong" }, { id: "queue", label: "Warteschlange" },
  { id: "timer", label: "Sleep-Timer" }, { id: "eq", label: "Equalizer" }, { id: "history", label: "Zuletzt gehört" },
];
const DEFAULTS = {
  entity: "media_player.spotify_flex_player",
  height: 600,
  width: 100,                  // % der verfügbaren Breite
  zoom: 1,                     // Verkleinern/Vergrößern der ganzen Karte (0.3 … 1.5); ersetzt card_mod `:host { zoom }`
  align: "center",             // left | center | right
  background: "cover",         // cover = weichgezeichnetes Cover, split = Cover oben + helle Bedienleiste, plain = weiß
  cover_intensity: "strong",   // subtle | normal | strong
  accent: "cover",             // cover = Farbe aus dem Cover, default = grün
  depth: "inset",              // inset | raised | flat
  lyrics: true,                // Liedtext beim ersten Öffnen anzeigen
  karaoke_ball: true,          // springender Punkt über dem gesungenen Wort
  cover_flow: true,            // vorheriges/nächstes Cover neben dem aktuellen
  buttons: ["speakers", "like", "queue", "timer", "eq", "history"],
};

const TABS = [
  { id: "search", label: "Suche", icon: "search" },
  { id: "playlists", label: "Playlists", icon: "playlist", node: "playlists" },
  { id: "liked", label: "Lieblingssongs", icon: "heart", node: "liked" },
  { id: "albums", label: "Alben", icon: "album", node: "albums" },
  { id: "artists", label: "Künstler", icon: "artist", node: "artists" },
  { id: "recent", label: "Zuletzt gehört", icon: "history", node: "recent" },
  { id: "shows", label: "Podcasts", icon: "podcast", node: "shows" },
];
// Tabs mit eigener Suche (öffentliche Playlists, Podcasts) – gleiche Funktionen für beide
const FIND = {
  playlists: { types: ["playlist"], ph: "Öffentliche Playlists suchen …", found: "Öffentliche Playlists", mine: "Meine Playlists",
    none: "Keine Playlist gefunden.", follow: "Zu meinen Playlists", followed: (t) => `„${t}“ ist jetzt in deinen Playlists`,
    hint: "Spotify-eigene Playlists wie „This Is …“ oder Mixe gibt Spotify hier nicht heraus. In der Spotify-App über „Teilen → Link kopieren“ den Link holen und hier einfügen – dann lässt sie sich abspielen." },
  shows: { types: ["show"], ph: "Podcasts suchen oder Spotify-Link einfügen …", found: "Gefundene Podcasts", mine: "Meine Podcasts",
    none: "Kein Podcast gefunden.", follow: "Abonnieren", followed: (t) => `„${t}“ abonniert`, unfollow: "Abo beenden",
    unfollowed: (t) => `Abo von „${t}“ beendet` },
};

const NODE = "flex:node:";

class SpotifyFlexFlowCard extends HTMLElement {
  static getStubConfig() { return { entity: "media_player.spotify_flex_player" }; }
  static getConfigElement() { return document.createElement("spotify-flex-flow-card-editor"); }

  setConfig(config) {
    this._config = { ...DEFAULTS, ...config };
    const btns = Array.isArray(this._config.buttons) ? this._config.buttons : DEFAULTS.buttons;
    this._config.buttons = btns.filter((b) => BUTTONS.some((x) => x.id === b));
    this._applyLook();
    if (!/^media_player\./.test(this._config.entity)) throw new Error("entity muss ein media_player sein");
    this._ls = `sfflow:${this._config.entity}:`;
    this._s = {
      sheet: null, eq: null, eqDrag: null, lyricsOn: lsGet(this._ls + "lyrics", this._config.lyrics !== false),
      lib: { tab: "playlists", stack: [], view: lsGet(this._ls + "view", "grid"), query: "", find: {}, saved: new Set() },
      liked: null, likedUri: null, lyrics: null, lyricsKey: null, prevArt: null, lastArt: null,
      nextArt: null, queueKey: null, busy: new Set(),
    };
    if (this.shadowRoot) this._build();
  }

  set hass(hass) {
    const first = !this._hass;
    this._hass = hass;
    if (!this.shadowRoot) { this.attachShadow({ mode: "open" }); this._build(); }
    if (first) {
      this._observe();
      // Equalizer-Status für den Button (grün = an); ältere Integration ohne Dienst: still ignorieren
      if (hass.services?.[DOMAIN]?.equalizer) this._resp("equalizer").then((r) => { if (!this._s.eq) this._s.eq = r; this._eqMark(); }).catch(() => {});
    }
    this._startSync();
    this._update();
  }

  /* Uhr-Anker abonnieren: einmal je eingehängter Karte – hass-Updates erzeugen kein zweites Abo */
  _startSync() {
    if (!this.isConnected || !this._hass) return;
    if (!this._sync) {
      this._sync = new AnchorSync(this._hass);
      this._sync.onAnchor(() => this._frame());
    }
    this._sync.hass = this._hass;
    this._sync.start();
  }

  /* Neuladen der Integration: am alten Abo kommen keine Anker mehr. Spielt ein Titel länger ohne
     passenden Anker, neu abonnieren (höchstens alle 30 s und höchstens 2-mal je Titel – passt der Anker
     nie, z. B. anderes URI-Format oder Episode, ruht es bis zum nächsten Titelwechsel). */
  _syncWatch() {
    const sync = this._sync, uri = this._attrs.media_content_id || null;
    if (uri !== this._syncUri) { this._syncUri = uri; this._syncRefreshes = 0; this._syncMiss = null; }
    if (!sync?.available || this._st?.state !== "playing" || !uri
      || sync.anchor?.track_uri === uri) { this._syncMiss = null; return; }
    if (this._syncRefreshes >= 2) return;
    const now = performance.now();
    if (this._syncMiss == null) this._syncMiss = now;
    if (now - this._syncMiss > 8000 && !(now - (this._syncRefreshed ?? -Infinity) < 30000)) {
      this._syncRefreshed = now; this._syncMiss = null; this._syncRefreshes += 1;
      sync.refresh();
    }
  }

  getCardSize() { return Math.ceil((this._config?.height || 600) / 50); }
  getGridOptions() { return { columns: "full", rows: Math.ceil((this._config?.height || 600) / 56), min_rows: 8 }; }

  connectedCallback() {
    if (!this._tick) this._tick = setInterval(() => this._frame(), 250);
    if (this._s?.lyrics?.lines?.length) this._ballLoop();
    this._observe();
    this._startSync();
  }

  disconnectedCallback() {
    clearInterval(this._tick); this._tick = null;
    this._sync?.stop();
    if (this._raf) { cancelAnimationFrame(this._raf); this._raf = null; }
    this._ro?.disconnect(); this._ro = null;
    if (this._onWin) { window.removeEventListener("resize", this._onWin); this._onWin = null; }
  }

  _observe() {
    if (this._ro || !this.shadowRoot) return;
    this._ro = new ResizeObserver(() => this._layout());
    this._ro.observe(this);
    if (!this._onWin) { this._onWin = () => this._layout(); window.addEventListener("resize", this._onWin, { passive: true }); }
  }

  /* ------------------------------------------------------------ helpers */
  get _st() { return this._hass?.states?.[this._config.entity]; }
  get _attrs() { return this._st?.attributes || {}; }
  _$(sel) { return this.shadowRoot.querySelector(sel); }

  async _svc(domain, service, data = {}) {
    try {
      await this._hass.callService(domain, service, data);
    } catch (err) {
      this._toast(err?.message || String(err), true);
      throw err;
    }
  }

  async _resp(service, data = {}) {
    const r = await this._hass.callWS({ type: "call_service", domain: DOMAIN, service, service_data: data, return_response: true });
    return r?.response || {};
  }

  async _once(key, fn) {
    if (this._s.busy.has(key)) return;
    this._s.busy.add(key);
    try { await fn(); } catch (err) { if (err && !err._shown) this._toast(err.message || String(err), true); }
    finally { this._s.busy.delete(key); }
  }

  _player(service, data = {}) { return this._svc("media_player", service, { entity_id: this._config.entity, ...data }); }

  _toast(text, err = false) {
    const t = this._$(".toast");
    if (!t) return;
    t.textContent = text;
    t.classList.toggle("err", !!err);
    t.classList.add("show");
    clearTimeout(this._toastT);
    this._toastT = setTimeout(() => t.classList.remove("show"), err ? 5200 : 2600);
  }

  /* ------------------------------------------------------------- build */
  _build() {
    const h = Number(this._config.height) || 600;
    const btn = (id, label, icon, title) => (this._config.buttons.includes(id)
      ? `<button class="nb sm" data-a="${id}" aria-label="${label}"${title ? ` title="${title}"` : ""}>${svg(icon)}</button>` : "");
    this.shadowRoot.innerHTML = `<style>${CSS}</style>
      <ha-card class="sf" style="--h:${h}px">
        <div class="surface loading"><div class="bgfx" aria-hidden="true"><i></i><i></i></div>
          <aside class="lyrics-panel" aria-label="Liedtext">
            <div class="lyrics-copy"></div>
            <div class="lyrics-bar"></div>
          </aside>
          <header class="top">
            <span class="timer-badge" hidden>${svg("timer")}<span></span></span>
          </header>
          <section class="hero">
            <div class="flow">
              <button class="side prev" data-a="prev" aria-label="Vorheriger Titel"><img alt=""></button>
              <div class="art"><img alt="" hidden><span class="ph">${svg("note")}</span></div>
              <button class="side next" data-a="next" aria-label="Nächster Titel"><img alt=""></button>
            </div>
            <div class="caption">
              <div class="copy"><div class="title">&nbsp;</div><div class="sub">&nbsp;</div></div>
              <div class="actions">
                <button class="nb sm lyr-add" data-a="lyr-add" aria-label="Liedtext hinzufügen" title="Kein Liedtext gefunden – Liedtext hinzufügen" hidden>${svg("lyricsAdd")}</button>
                ${btn("speakers", "Lautsprecher oder Gruppe wählen", "speaker", "Lautsprecher / Gruppe")}
                ${btn("like", "Lieblingssong", "heartO")}
                ${btn("queue", "Warteschlange", "queue")}
                ${btn("timer", "Sleep-Timer", "timer")}
                ${btn("eq", "Equalizer", "eq", "Equalizer")}
                ${btn("history", "Zuletzt gehört", "history")}
              </div>
            </div>
          </section>
          <div class="dock" aria-hidden="true"></div>
          <div class="progress">
            <span class="t cur">0:00</span>
            <div class="groove" role="slider" aria-label="Position" tabindex="0"><div class="fill"></div><div class="knob"></div></div>
            <span class="t dur">0:00</span>
          </div>
          <div class="transport">
            <button class="nb" data-a="lyrics" aria-label="Liedtext ein- oder ausblenden" title="Liedtext">${svg("lyrics")}</button>
            <button class="nb" data-a="shuffle" aria-label="Zufallswiedergabe" title="Zufallswiedergabe">${svg("shuffle")}</button>
            <button class="nb" data-a="prev" aria-label="Zurück">${svg("prev")}</button>
            <button class="nb main" data-a="playpause" aria-label="Wiedergabe">${svg("play")}</button>
            <button class="nb" data-a="next" aria-label="Weiter">${svg("next")}</button>
            <button class="nb" data-a="repeat" aria-label="Wiederholen" title="Wiederholen">${svg("repeat")}</button>
            <button class="nb" data-a="browse" aria-label="Bibliothek: Playlists, Alben, Podcasts und Suche" title="Bibliothek">${svg("browse")}</button>
          </div>
          <div class="volume">
            <button class="nb sm" data-a="mute" aria-label="Stumm">${svg("vol")}</button>
            <button class="nb xs" data-a="voldown" aria-label="Leiser">${svg("minus")}</button>
            <input type="range" min="0" max="100" step="1" value="0" aria-label="Lautstärke">
            <button class="nb xs" data-a="volup" aria-label="Lauter">${svg("plus")}</button>
            <span class="pct">0%</span>
          </div>
          <div class="sheet-wrap" hidden><div class="sheet" role="dialog" aria-modal="true"></div></div>
          <div class="toast" role="status"></div>
        </div>
      </ha-card>`;
    const root = this.shadowRoot;
    root.addEventListener("click", (ev) => this._click(ev));
    root.addEventListener("input", (ev) => this._input(ev));
    root.addEventListener("change", (ev) => this._change(ev));
    root.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && this._s.sheet) this._closeSheet();
      if (ev.key === "Enter" && ev.target.matches?.(".search-in")) this._runSearch(ev.target.value);
      if (ev.key === "Enter" && ev.target.matches?.(".pl-search-in")) this._runPlaylistSearch(ev.target.value);
    });
    const groove = this._$(".groove");
    groove.addEventListener("pointerdown", (ev) => this._seekStart(ev));
    this._layout();
  }

  _layout() {
    const surface = this._$(".surface");
    if (!surface) return;
    const w = this.clientWidth || surface.clientWidth || 0;
    const vh = window.innerHeight || 800;
    // Stufen nach der tatsächlichen Breite der Karte (nicht des Bildschirms):
    // wide ≥ 900 px: Liedtext links daneben · Standard: eine Spalte · narrow < 560 px: Handy · tiny < 380 px: kleines Handy
    surface.classList.toggle("wide", w >= 900);
    surface.classList.toggle("narrow", w > 0 && w < 560);
    surface.classList.toggle("tiny", w > 0 && w < 380);
    // zu wenig Platz für Liedtexte (kleines Handy oder sehr niedriges Fenster): Knopf ausblenden
    const noLyrics = (w > 0 && w < 380) || vh < 560;
    surface.classList.toggle("no-lyrics", noLyrics);
    if (noLyrics && this._s?.sheet === "lyrics") this._closeSheet?.();
    if (this._hass && this._s) this._syncLyrics?.();
    if (this._s?.sheet === "library") this._fitTabs();
  }

  /* ------------------------------------------------------------ update */
  _update() {
    if (!this.shadowRoot || !this._hass) return;
    const st = this._st;
    const surface = this._$(".surface");
    if (!st) {
      surface.classList.remove("loading");
      surface.classList.add("ready", "unavailable");
      this._$(".title").textContent = `${this._config.entity} gibt es nicht`;
      this._$(".sub").textContent = "Integration „Spotify Flex Player“ einrichten oder entity in der Karte anpassen.";
      return;
    }
    surface.classList.remove("loading");
    surface.classList.toggle("unavailable", st.state === "unavailable");
    const a = st.attributes;
    const playing = st.state === "playing";
    const hasMedia = !!a.media_title;

    // header
    const speakers = (a.speakers || []);
    const spk = this._$('.actions [data-a="speakers"]');
    if (spk) {
      spk.classList.toggle("warn", !speakers.length);
      spk.title = speakers.length ? `Lautsprecher: ${a.source || speakers.join(", ")}` : "Kein Lautsprecher aktiv";
    }
    const tb = this._$(".timer-badge");
    if (a.sleep_timer_ends) { tb.hidden = false; this._timerEnds = new Date(a.sleep_timer_ends).getTime(); }
    else { tb.hidden = true; this._timerEnds = null; }
    this._$(".top").classList.toggle("empty", !a.sleep_timer_ends);

    // cover + caption
    const art = a.entity_picture ? (a.entity_picture.startsWith("http") ? a.entity_picture : this._hass.hassUrl?.(a.entity_picture) || a.entity_picture) : null;
    const img = this._$(".art img");
    if (art !== this._s.lastArt) {
      if (this._s.lastArt) this._s.prevArt = this._s.lastArt;
      this._s.lastArt = art;
      this._tint(art ? (a.access_token ? this._hass.hassUrl?.(`/api/media_player_proxy/${this._config.entity}?token=${a.access_token}&cache=${encodeURIComponent(art.slice(-24))}`) : null) : null, art);
      if (art) { img.src = art; img.hidden = false; } else { img.removeAttribute("src"); img.hidden = true; }
    }
    this._$(".art .ph").hidden = !!art;
    this._$(".title").textContent = hasMedia ? a.media_title : (st.state === "unavailable" ? "Spotify Flex nicht erreichbar" : "Bereit");
    this._$(".sub").textContent = hasMedia ? [a.media_artist, a.media_album_name].filter(Boolean).join(" · ")
      : "Über das Noten-Symbol Musik auswählen";

    // transport
    const pp = this._$('[data-a="playpause"]');
    pp.innerHTML = svg(playing ? "pause" : "play");
    pp.setAttribute("aria-label", playing ? "Pause" : "Wiedergabe");
    this._$('[data-a="shuffle"]').classList.toggle("on", !!a.shuffle);
    const rep = this._$('[data-a="repeat"]');
    rep.classList.toggle("on", a.repeat && a.repeat !== "off");
    rep.innerHTML = svg(a.repeat === "one" ? "repeatOne" : "repeat");
    this._$('[data-a="lyrics"]').classList.toggle("on", this._s.lyricsOn && surface.classList.contains("wide"));

    // volume
    const vol = Math.round((a.volume_level ?? 0) * 100);
    const range = this._$(".volume input");
    if (!this._volDrag && this.shadowRoot.activeElement !== range) range.value = vol;
    range.style.setProperty("--p", `${range.value}%`);
    this._$(".pct").textContent = `${range.value}%`;
    this._$('[data-a="mute"]').innerHTML = svg(vol === 0 ? "volOff" : "vol");

    // side covers (cover flow) and liked state on track change
    const uri = a.media_content_id || null;
    if (uri !== this._s.trackUri) {
      this._s.trackUri = uri;
      this._s.liked = null;
      this._paintLike();
      if (uri && /^spotify:(track|episode):/.test(uri)) this._loadLike(uri);
      this._loadNext();
    }
    this._paintFlow();
    this._syncLyrics();
    this._frame();

    // lift the veil only once real data is known (no flash of an empty player)
    surface.classList.add("ready");
    if (this._s.sheet === "speakers") this._renderSpeakers();
    if (this._s.sheet === "queue" && this._s.queueKey !== uri) this._openQueue(true);
  }

  /* --------------------------------------------- per-frame (progress, lyrics) */
  _frame() {
    if (!this._st || !this.shadowRoot) return;
    const a = this._attrs;
    const dur = Number(a.media_duration || 0);
    const pos = this._seeking != null ? this._seeking : this._heardMs() / 1000;
    const pct = dur ? Math.max(0, Math.min(100, (pos / dur) * 100)) : 0;
    const g = this._$(".groove");
    g.style.setProperty("--p", `${pct}%`);
    g.setAttribute("aria-valuenow", String(Math.round(pos)));
    this._$(".t.cur").textContent = fmt(pos);
    this._$(".t.dur").textContent = dur ? fmt(dur) : "0:00";
    if (this._timerEnds) {
      const left = Math.max(0, (this._timerEnds - Date.now()) / 1000);
      this._$(".timer-badge span").textContent = fmt(left);
    }
    this._lyricTick();
    this._syncWatch();
    this._sync?.check();     // kein Anker seit ~15 s (App/Integration/HA neu gestartet): neu abonnieren
  }

  /* ------------------------------------- Hintergrund: weichgezeichnetes Cover (wie HOMEii) */
  _tint(proxyUrl, directUrl) {
    const token = (this._tintToken = (this._tintToken || 0) + 1);
    if (this._config.background === "plain") { directUrl = null; proxyUrl = null; }
    const white = () => {                   // kein Cover: Hintergrund bleibt weiß
      ["--sf-bg", "--sf-hi", "--sf-lo", "--sf-lo2", "--acc", "--acc-light", "--sheet-tint"].forEach((v) => this.style.removeProperty(v));
      this.classList.remove("on-dark");
      this._setArt(null);
    };
    if (!directUrl) return white();
    // Farbe/Helligkeit messen (für Schleier und Neumorph-Schatten); Bild selbst braucht dafür kein CORS
    const done = (avg) => {
      if (token !== this._tintToken) return;
      if (avg === "blank") white(); else this._applyArt(directUrl, avg);
    };
    const tryLoad = (urls) => {
      const url = urls.shift();
      if (!url) return done(null);
      const im = new Image();
      if (!url.startsWith("/") && !url.startsWith(location.origin)) im.crossOrigin = "anonymous";
      im.onload = () => { try { done(coverAverage(im)); } catch (_) { tryLoad(urls); } };
      im.onerror = () => tryLoad(urls);
      im.src = url;
    };
    tryLoad([proxyUrl, directUrl].filter(Boolean));
  }

  _applyArt(url, avg) {
    const rgb = avg || [200, 205, 212];
    const lum = (0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]) / 255;
    // Kontrast sichern: mittlere Helligkeit (weder hell noch dunkel) ist unlesbar. Helle Cover werden
    // leicht aufgehellt (dunkle Schrift), dunkle leicht abgedunkelt (helle Schrift) - Farben bleiben kräftig.
    // Stärke: dezent = zart aufgehellt (immer helle Schrift-Variante), normal, kräftig
    const inten = this._config.cover_intensity;
    const dark = inten !== "subtle" && lum < 0.42;
    const target = inten === "subtle" ? 0.8 : inten === "normal" ? 0.72 : 0.66;
    const veil = dark ? Math.max(0, Math.min(0.5, 1 - (inten === "normal" ? 0.26 : 0.3) / Math.max(lum, 0.01)))
      : Math.max(0, Math.min(inten === "subtle" ? 0.8 : 0.6, (target - lum) / (1 - lum)));
    const mix = rgb.map((v) => Math.round(dark ? v * (1 - veil) : v + (255 - v) * veil));
    this.classList.toggle("on-dark", dark);
    // Akzentfarbe (aktive Knöpfe, Fortschritt, Lautstärke, Punkt): kräftigster Cover-Farbton,
    // so hell bzw. dunkel, dass sie sich vom Hintergrund abhebt
    const avgHsl = rgbHsl(rgb);
    const viv = rgb.vivid || (avgHsl[1] >= 6 ? [avgHsl[0], 0.5] : null);   // blasse Cover: Farbton des Mittelwerts
    const accLight = viv ? `hsl(${viv[0]} 85% 30%)` : "#1d2a39";            // für helle Flächen (auch Fenster)
    const st = this.style;
    if (this._config.accent === "cover") {
      st.setProperty("--acc", dark ? (viv ? `hsl(${viv[0]} 100% 80%)` : "#ffffff") : accLight);
      st.setProperty("--acc-light", accLight);
    } else {                                       // feste Akzentfarbe (grün), auf dunklem Grund heller
      st.setProperty("--acc", dark ? "#5fe39a" : "#1e9e55");
      st.removeProperty("--acc-light");
    }
    const [h, S, L] = rgbHsl(mix);
    st.setProperty("--sheet-tint", `hsl(${h} ${S}% ${L}%)`);
    st.setProperty("--sf-bg", `hsl(${h} ${S}% ${L}%)`);
    st.setProperty("--sf-hi", `hsl(${h} ${S}% ${Math.min(97, L + (dark ? 7 : 9))}%)`);
    st.setProperty("--sf-lo", `hsl(${h} ${Math.round(S * 0.8)}% ${Math.max(2, L - (dark ? 9 : 13))}%)`);
    st.setProperty("--sf-lo2", `hsl(${h} ${Math.round(S * 0.75)}% ${Math.max(0, L - (dark ? 13 : 19))}%)`);
    this._setArt(url, veil, dark);
  }

  /* zwei Ebenen: das neue Cover wird weich über das alte geblendet */
  _setArt(url, veil = 0.5, dark = false) {
    const layers = this.shadowRoot?.querySelectorAll(".bgfx i");
    if (!layers || layers.length < 2) return;
    this._bgLayer = this._bgLayer ? 0 : 1;
    const on = layers[this._bgLayer], off = layers[1 - this._bgLayer];
    if (url) {
      on.style.backgroundImage = `url(${JSON.stringify(url)})`;
      on.style.setProperty("--veil", String(veil));
      on.style.setProperty("--veil-rgb", dark ? "0,0,0" : "255,255,255");
    }
    on.classList.toggle("on", !!url);
    off.classList.remove("on");
    this.classList.toggle("has-art", !!url);
  }

  /* Aussehen aus der Konfiguration: Breite/Ausrichtung, Tiefe, Stärke des Cover-Hintergrunds */
  _applyLook() {
    const c = this._config;
    const w = Math.max(30, Math.min(100, Number(c.width) || 100));
    this.style.setProperty("--card-w", `${w}%`);
    this.style.setProperty("--card-ml", c.align === "left" ? "0" : "auto");
    this.style.setProperty("--card-mr", c.align === "right" ? "0" : "auto");
    // Zoom direkt am Host: übersteht jeden Neuaufbau des Shadow-DOM (card_mod-Stile gingen dabei zeitweise
    // verloren → große, einspaltige Ansicht, Punkt beim Umbau neben der Zeile). Breite und Punkt rechnen in
    // Layout-Pixeln (clientWidth bzw. Verhältnis in _placeBall), der Zoom wirkt also überall richtig.
    const z = Number(c.zoom);
    this.style.zoom = Number.isFinite(z) && z > 0 && z !== 1 ? String(Math.max(0.3, Math.min(1.5, z))) : "";
    this.style.setProperty("--art-sat", { subtle: "1.2", normal: "1.8", strong: "2.6" }[c.cover_intensity] || "2.6");
    ["inset", "raised", "flat"].forEach((d) => this.classList.toggle(`depth-${d}`, (c.depth || "inset") === d));
    this.classList.toggle("bg-split", c.background === "split");
  }

  /* ------------------------------------------------------------- input */
  _click(ev) {
    const btn = ev.target.closest("[data-a]");
    if (!btn || btn.disabled) {
      if (ev.target.classList?.contains("sheet-wrap")) this._closeSheet();
      return;
    }
    const a = btn.dataset.a;
    const attrs = this._attrs;
    switch (a) {
      case "playpause": return this._once("pp", () => this._player(this._st?.state === "playing" ? "media_pause" : "media_play"));
      case "prev": return this._once("prev", () => this._player("media_previous_track"));
      case "next": return this._once("next", () => this._player("media_next_track"));
      case "shuffle": return this._once("sh", () => this._player("shuffle_set", { shuffle: !attrs.shuffle }));
      case "repeat": {
        const nx = { off: "all", all: "one", one: "off" }[attrs.repeat || "off"] || "off";
        return this._once("rp", () => this._player("repeat_set", { repeat: nx }));
      }
      case "volup": case "voldown": {
        const v = Math.max(0, Math.min(1, (attrs.volume_level || 0) + (a === "volup" ? 0.05 : -0.05)));
        return this._once("vol", () => this._player("volume_set", { volume_level: Math.round(v * 100) / 100 }));
      }
      case "mute": {
        const v = attrs.volume_level || 0;
        if (v > 0) { this._s.unmute = v; return this._once("vol", () => this._player("volume_set", { volume_level: 0 })); }
        return this._once("vol", () => this._player("volume_set", { volume_level: this._s.unmute || 0.3 }));
      }
      case "lyrics":
        if (!this._$(".surface").classList.contains("wide")) return this._openLyrics();
        this._s.lyricsOn = !this._s.lyricsOn; lsSet(this._ls + "lyrics", this._s.lyricsOn);
        this._$('[data-a="lyrics"]').classList.toggle("on", this._s.lyricsOn);
        this._syncLyrics(); this._paintLyrics();
        return;
      case "browse": return this._openLibrary();
      case "history": this._s.lib.tab = "recent"; this._s.lib.stack = []; return this._openLibrary(true);
      case "like": return this._once("like", async () => {
        const r = await this._resp("like", { action: "toggle", uri: this._s.trackUri });
        this._s.liked = !!r.liked; this._paintLike();
        this._toast(r.liked ? "Zu Lieblingssongs hinzugefügt" : "Aus Lieblingssongs entfernt");
      });
      case "queue": return this._openQueue();
      case "timer": return this._openTimer();
      case "speakers": return this._openSpeakers();
      case "eq": return this._openEq();
      case "eq-toggle": return this._eqChange({ enabled: !this._s.eq.enabled }, true);
      case "eq-preset": {
        const p = this._s.eq.presets.find((x) => x.id === btn.dataset.id);
        Object.assign(this._s.eq, { preset: p.id, gains: p.gains.slice(), enabled: true });
        this._renderEq();
        return this._eqSend({ preset: p.id }, true);
      }
      case "close": return this._closeSheet();
      // library sheet
      case "tab": this._s.lib.tab = btn.dataset.tab; this._s.lib.stack = []; return this._renderLibrary();
      case "lib-back": this._s.lib.stack.pop(); return this._renderLibrary();
      case "view": this._s.lib.view = this._s.lib.view === "grid" ? "list" : "grid"; lsSet(this._ls + "view", this._s.lib.view); return this._renderLibrary(true);
      case "open": this._s.lib.stack.push({ id: btn.dataset.id, title: btn.dataset.title }); return this._renderLibrary();
      case "more": return this._renderLibrary(false, btn.dataset.id);
      case "play": return this._playItem(btn.dataset.id, btn.dataset.title);
      case "play-all": return this._playItem(btn.dataset.id, btn.dataset.title, btn.dataset.shuffle === "1");
      case "play-pending": return this._once("pend", async () => {
        const r = await this._resp("lyrics_play_pending", { context_uri: btn.dataset.ctx });
        if (!r.started) { this._toast("Alle Titel haben schon exakten Liedtext ✓"); btn.hidden = true; return; }
        this._toast(r.pending > r.count ? `Spielt ${r.count} von ${r.pending} Titeln ohne exakten Liedtext (Rest beim nächsten Mal)`
          : `Spielt ${r.count} Titel ohne exakten Liedtext`);
        if (!(this._attrs.speakers || []).length) this._toast("Kein Lautsprecher aktiv – oben links Lautsprecher wählen.", true);
      });
      case "lyr-add": case "lyr-edit": return this._openLyricsEditor();
      case "lyr-cancel": return this._closeSheet();
      case "lyr-save": return this._once("lyr", () => this._saveLyrics(btn.closest(".ledit")?.querySelector(".ltext")?.value || ""));
      case "lyr-delete": return this._once("lyr", () => this._saveLyrics(""));
      case "item-menu": return this._itemMenu(btn);
      case "enqueue": return this._once("enq", async () => {
        await this._svc(DOMAIN, "add_to_queue", { uri: btn.dataset.uri });
        this._closeMenu(); this._toast("Zur Warteschlange hinzugefügt");
      });
      case "do-search": return this._runSearch(this._$(".search-in")?.value || "");
      case "pl-search": return this._runPlaylistSearch(this._$(".pl-search-in")?.value || "");
      case "pl-clear": { const f = this._find(); f.results = null; f.q = ""; return this._renderLibrary(); }
      case "pl-follow": return this._once("plf", async () => {
        const show = btn.dataset.kind === "show";
        const r = await this._resp("like", { action: "save", uri: btn.dataset.uri });
        if (!r.liked) throw new Error(show ? "Spotify hat das Abo nicht gespeichert." : "Spotify hat die Playlist nicht gespeichert.");
        this._s.lib.saved.add(btn.dataset.uri);
        this._closeMenu();
        this._toast(FIND[show ? "shows" : "playlists"].followed(btn.dataset.title));
        this._renderLibrary();
      });
      case "pl-unfollow": return this._once("plu", async () => {
        const r = await this._resp("like", { action: "remove", uri: btn.dataset.uri });
        if (r.liked) throw new Error("Spotify hat das Abo nicht beendet.");
        this._s.lib.saved.delete(btn.dataset.uri);
        this._closeMenu();
        this._toast(FIND.shows.unfollowed(btn.dataset.title));
        this._renderLibrary();
      });
      case "ep-save": return this._once("eps", async () => {
        const r = await this._resp("like", { action: "save", uri: btn.dataset.uri });
        if (!r.liked) throw new Error("Spotify hat die Folge nicht gespeichert.");
        this._closeMenu();
        this._toast(`„${btn.dataset.title}“ unter „Gespeicherte Folgen“ gemerkt`);
      });
      // speakers sheet
      case "spk": return this._once("spk" + btn.dataset.id, async () => {
        const st = this._hass.states[btn.dataset.id];
        await this._svc("media_player", st?.state === "off" ? "turn_on" : "turn_off", { entity_id: btn.dataset.id });
      });
      case "only": return this._once("only", () => this._player("select_source", { source: btn.dataset.name }));
      case "group": return this._once("grp", async () => {
        const g = this._groupEntity();
        if (g) await this._svc("select", "select_option", { entity_id: g.entity_id, option: btn.dataset.opt });
      });
      // timer sheet
      case "sleep": return this._once("sleep", async () => {
        const min = Number(btn.dataset.min);
        await this._resp("sleep_timer", { minutes: min });
        this._toast(min ? `Wiedergabe stoppt in ${min} Minuten` : "Sleep-Timer aus");
        this._closeSheet();
      });
      default: return undefined;
    }
  }

  _input(ev) {
    const t = ev.target;
    if (t.matches(".volume input")) {
      this._volDrag = true;
      t.style.setProperty("--p", `${t.value}%`);
      this._$(".pct").textContent = `${t.value}%`;
    } else if (t.matches(".spk-vol")) {
      t.style.setProperty("--p", `${t.value}%`);
      const pct = t.closest(".spk-card")?.querySelector(".spk-pct");
      if (pct) pct.textContent = `${t.value}%`;
    }
  }

  _change(ev) {
    const t = ev.target;
    if (t.matches(".volume input")) {
      this._volDrag = false;
      this._once("vol", () => this._player("volume_set", { volume_level: Number(t.value) / 100 }));
    } else if (t.matches(".spk-vol")) {
      this._once("sv" + t.dataset.id, () => this._svc("media_player", "volume_set", { entity_id: t.dataset.id, volume_level: Number(t.value) / 100 }));
    }
  }

  /* ------------------------------------------------------------ sheets */
  _sheet(name, html, cls = "") {
    this._s.sheet = name;
    const wrap = this._$(".sheet-wrap");
    const sheet = this._$(".sheet");
    sheet.className = `sheet ${cls}`;
    sheet.innerHTML = html;
    wrap.hidden = false;
    requestAnimationFrame(() => wrap.classList.add("open"));
  }

  _closeSheet() {
    this._s.sheet = null;
    const wrap = this._$(".sheet-wrap");
    wrap.classList.remove("open");
    wrap.hidden = true;
    this._$(".sheet").innerHTML = "";
  }

  _head(title, icon, extra = "") {
    return `<div class="sh-head"><span class="sh-title">${svg(icon)}<span>${esc(title)}</span></span>${extra}<button class="nb sm" data-a="close" aria-label="Schließen">${svg("close")}</button></div>`;
  }
}

const CSS = `
:host { --ink-strong:#172b40; --ink-dim:#7b8a9c; --sf-ctl:color-mix(in srgb,var(--sf-bg) 45%,transparent); --sf-bg:#f4f8fc; --ink:#283443; --ink2:#445265; --muted:#697789; --sf-hi:#ffffff; --sf-lo:#d4dce4; --sf-lo2:#c3ccd6; --acc:#1e9e55;
  transition:--sf-bg .9s ease,--sf-hi .9s ease,--sf-lo .9s ease,--sf-lo2 .9s ease;
  --raise:-4px -4px 9px var(--sf-hi),4px 4px 9px var(--sf-lo); --raise-l:-6px -6px 14px var(--sf-hi),7px 8px 16px var(--sf-lo2);
  --inset:inset 4px 4px 8px var(--sf-lo),inset -4px -4px 8px var(--sf-hi); display:block; }
* { box-sizing:border-box; }
button { font:inherit; color:inherit; border:0; background:none; cursor:pointer; -webkit-tap-highlight-color:transparent; }
svg { width:22px; height:22px; fill:currentColor; flex:none; }
svg.st { fill:none; stroke:currentColor; stroke-width:1.8; stroke-linecap:round; stroke-linejoin:round; }
/* vertiefte Kachel (wie die übrigen Dashboard-Kacheln): feine helle Kante außen, Mulde innen */
ha-card.sf { display:block; background:var(--sf-bg); border:0; border-radius:28px; overflow:hidden; color:var(--ink);
  box-shadow:3px 3px 6px rgba(255,255,255,.75), -2px -2px 6px rgba(160,171,182,.28);
  width:var(--card-w,100%); margin-left:var(--card-ml,auto); margin-right:var(--card-mr,auto); }
/* Tiefe: erhaben (klassisch) oder flach statt vertieft */
:host(.depth-raised) ha-card.sf { box-shadow:-6px -6px 12px #ffffff, 7px 8px 16px #cdd6df; }
:host(.depth-raised) .surface::after, :host(.depth-flat) .surface::after { display:none; }
:host(.depth-flat) ha-card.sf { box-shadow:none; }
.surface { border-radius:28px; }
.surface::after { content:""; position:absolute; inset:0; z-index:-1; border-radius:inherit; pointer-events:none;
  box-shadow:inset 9px 9px 18px color-mix(in srgb,var(--sf-lo2) 85%,transparent), inset -9px -9px 18px color-mix(in srgb,var(--sf-hi) 90%,transparent); }
/* auf farbigem Cover-Hintergrund: kräftigere, neutrale Mulde mit scharfer Innenkante, damit sie sichtbar bleibt */
:host(.has-art) .surface::after { box-shadow:inset 3px 3px 4px rgba(0,0,0,.42), inset -3px -3px 4px rgba(255,255,255,.45),
  inset 16px 16px 28px rgba(0,0,0,.42), inset -14px -14px 26px rgba(255,255,255,.32); }
:host(.has-art.on-dark) .surface::after { box-shadow:inset 3px 3px 4px rgba(0,0,0,.6), inset -3px -3px 4px rgba(255,255,255,.28),
  inset 18px 18px 30px rgba(0,0,0,.55), inset -14px -14px 26px rgba(255,255,255,.18); }
.surface { position:relative; display:grid; grid-template-columns:minmax(0,1fr); grid-template-rows:auto 1fr auto auto auto; gap:10px; padding:12px 16px 14px;
  min-height:420px; height:var(--h); background:transparent; isolation:isolate; }
/* breit: eingestellte Höhe, aber nie höher als das Fenster (Laptop) */
.surface.wide { height:min(var(--h), max(420px, calc(100dvh - 110px))); }
/* eine Spalte (Tablet, Handy): Höhe ergibt sich aus dem Inhalt */
.surface:not(.wide) { height:auto; min-height:0; }
/* Cover-Farbverlauf: bündig über die ganze Kachel, zwei Ebenen zum Überblenden */
.surface > .bgfx { position:absolute; inset:0; z-index:-1; pointer-events:none; grid-area:auto !important; visibility:visible !important; border-radius:inherit; overflow:hidden; }
.bgfx i { position:absolute; inset:-60px; opacity:0; transition:opacity 1.1s ease; background:center/cover no-repeat;
  filter:blur(40px) saturate(var(--art-sat,2.6)) brightness(1.05); transform:scale(1.15); }
/* dunkler, kräftiger Hintergrund: helle Schrift */
:host(.on-dark) { --ink:#f3f6f9; --ink2:#e3e8ee; --muted:#c9d1da; --ink-strong:#ffffff; --ink-dim:rgba(255,255,255,.62); }
:host(.on-dark) .lyric-line { opacity:.55; } :host(.on-dark) .lyric-line.current { opacity:1; }
.bgfx i::after { content:""; position:absolute; inset:0; background:rgba(var(--veil-rgb,255,255,255),var(--veil,.5)); }
/* Fenster, Menüs, Meldungen: immer helle, gut lesbare Fläche (leicht in Cover-Farbe getönt) */
/* Einstellungsfenster: immer Standard-Weiß im Neumorph-Stil, unabhängig vom Cover (Schatten hier neu festgelegt,
   weil die am :host berechneten Schatten sonst die Cover-Tönung mitbringen) */
.sheet, .menu, .toast { --sf-bg:#f4f8fc; --sf-hi:#ffffff; --sf-lo:#d0d7df; --sf-lo2:#bfc8d2;
  --raise:-4px -4px 9px #ffffff,4px 4px 9px #d0d7df; --raise-l:-6px -6px 14px #ffffff,7px 8px 16px #bfc8d2;
  --inset:inset 4px 4px 8px #d0d7df,inset -4px -4px 8px #ffffff;
  --sf-ctl:#f4f8fc; --ink:#283443; --ink2:#445265; --muted:#5f6d7e; --ink-strong:#172b40; --ink-dim:#7b8a9c; --acc:var(--acc-light,#1e9e55); color:var(--ink); }
.bgfx i.on { opacity:1; }
/* Hintergrund „split“: Cover-Verlauf oben, Bedienung unten auf einer festen hellen Neumorph-Leiste.
   Alle Knöpfe (auch die über dem Cover) bleiben neutral hell und färben sich nicht mit. */
.dock { display:none; }
:host(.bg-split) .surface > .top { grid-row:1; grid-column:1 / -1; }
:host(.bg-split) .surface > .hero { grid-row:2; grid-column:1 / -1; }
:host(.bg-split) .surface > .dock { display:block; grid-row:3 / 6; grid-column:1 / -1; margin:-12px -8px -6px; border-radius:24px;
  background:var(--sf-bg); pointer-events:none;
  box-shadow:-5px -5px 12px rgba(255,255,255,.35), 6px 8px 20px rgba(0,0,0,.22), inset 1px 1px 0 #ffffff; }
:host(.bg-split) .surface.narrow > .dock { margin:-10px -4px -6px; border-radius:22px; }
:host(.bg-split) .surface.tiny > .dock { margin:-8px -2px -6px; border-radius:20px; }
:host(.bg-split) .surface > .hero { margin-bottom:12px; }
/* Titel und Künstler auf dem Cover-Verlauf: kräftigere Farbe und weicher Lichthof, damit sie auf jedem Cover lesbar bleiben */
:host(.has-art) .sub { color:var(--ink2); font-weight:600; }
:host(.has-art) .copy { text-shadow:0 0 6px rgba(255,255,255,.85), 0 0 14px rgba(255,255,255,.6); }
:host(.has-art.on-dark) .copy { text-shadow:0 0 6px rgba(0,0,0,.7), 0 0 14px rgba(0,0,0,.5); }
:host(.bg-split) .surface > .progress { grid-row:3; grid-column:1 / -1; }
:host(.bg-split) .surface > .transport { grid-row:4; grid-column:1 / -1; }
:host(.bg-split) .surface > .volume { grid-row:5; grid-column:1 / -1; }
:host(.bg-split) :is(.dock, .progress, .transport, .volume, .actions) {
  --sf-bg:#eef2f6; --sf-ctl:#eef2f6; --sf-hi:#ffffff; --sf-lo:#cfd7df; --sf-lo2:#bcc6d0;
  --raise:-4px -4px 9px #ffffff,4px 4px 9px #cfd7df; --raise-l:-6px -6px 14px #ffffff,7px 8px 16px #bcc6d0;
  --inset:inset 4px 4px 8px #cfd7df,inset -4px -4px 8px #ffffff;
  --ink:#283443; --ink2:#445265; --muted:#5f6d7e; --ink-strong:#172b40; --ink-dim:#7b8a9c; --acc:var(--acc-light,#1e9e55); }
:host(.bg-split) :is(.progress, .transport, .volume) { color:var(--ink); }
/* über dem Cover: Knöpfe ohne hellen Außenschatten, damit sie auf dunklem Grund nicht milchig wirken */
:host(.bg-split) .lyrics-bar .nb { background:#eef2f6; color:#283443; box-shadow:-3px -3px 7px #ffffff,3px 3px 7px #cfd7df; }
:host(.bg-split.on-dark) :is(.actions, .lyrics-bar) .nb { box-shadow:0 3px 10px rgba(0,0,0,.35); }
:host(.bg-split.on-dark) .actions .nb.on { box-shadow:var(--inset), 0 3px 10px rgba(0,0,0,.35); }
.surface.loading > :not(.toast), .surface:not(.ready) > :not(.toast) { visibility:hidden; }
.top { display:flex; align-items:center; gap:10px; min-height:40px; z-index:2; }
.top.empty { min-height:0; height:0; overflow:hidden; }
.nb.warn { color:#c2410c; }
.timer-badge { margin-left:auto; display:inline-flex; align-items:center; gap:6px; padding:6px 12px; border-radius:999px;
  box-shadow:var(--inset); font-size:.82rem; font-variant-numeric:tabular-nums; color:var(--ink2); }
.timer-badge svg { width:16px; height:16px; color:var(--acc); }
.timer-badge[hidden] { display:none; }
.hero { min-height:0; display:flex; flex-direction:column; align-items:center; justify-content:center; gap:12px; }
.flow { position:relative; display:flex; align-items:center; justify-content:center; gap:18px; width:100%; min-height:0; flex:1 1 auto; }
.art { position:relative; height:min(100%,340px); aspect-ratio:1; max-width:100%; flex:none; border-radius:22px; overflow:hidden;
  background:var(--sf-ctl); box-shadow:var(--inset); display:grid; place-items:center; min-height:120px; }
.art img { width:100%; height:100%; object-fit:cover; display:block; border-radius:22px; }
.art img[hidden] { display:none; }
.art .ph svg { width:56px; height:56px; color:#b9c3cf; }
.art .ph[hidden] { display:none; }
.side { height:min(62%,210px); aspect-ratio:1; border-radius:18px; overflow:hidden; opacity:0; pointer-events:none;
  transition:opacity .3s; padding:0; flex:0 1 auto; min-width:0; }
.side img { width:100%; height:100%; object-fit:cover; display:block; filter:saturate(.85); }
.side.has { opacity:.42; pointer-events:auto; }
.side.has:hover { opacity:.65; }
.surface:not(.wide) .side { display:none; }
.caption { display:flex; flex-wrap:wrap; align-items:center; justify-content:center; gap:10px 20px; width:min(100%,880px); min-width:0; padding-bottom:4px; }
.copy { flex:1 1 240px; min-width:0; max-width:490px; }
.title { font-size:1.45rem; font-weight:750; letter-spacing:-.01em; color:var(--ink-strong); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.sub { margin-top:2px; font-size:.95rem; font-weight:500; color:var(--muted); white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }
.actions { display:flex; flex-wrap:wrap; justify-content:center; gap:10px; flex:0 1 auto; }
.nb { display:inline-flex; align-items:center; justify-content:center; width:48px; height:48px; border-radius:50%;
  background:var(--sf-ctl); box-shadow:var(--raise); color:var(--ink); transition:box-shadow .15s,color .15s; }
.nb:active, .nb.on { box-shadow:var(--inset); }
.nb.on { color:var(--acc); }
.nb:disabled { opacity:.45; cursor:default; }
.nb.sm { width:40px; height:40px; } .nb.sm svg { width:20px; height:20px; }
.nb.xs { width:32px; height:32px; } .nb.xs svg { width:18px; height:18px; }
.nb.main { width:76px; height:76px; box-shadow:var(--raise-l); color:var(--ink-strong); }
.nb.main svg { width:34px; height:34px; }
.nb.main:active { box-shadow:var(--inset); }
.progress { display:grid; grid-template-columns:auto 1fr auto; align-items:center; gap:12px; width:min(100%,860px); justify-self:center; }
.t { font-size:.78rem; font-variant-numeric:tabular-nums; color:var(--muted); min-width:38px; text-align:center; }
.groove { position:relative; height:10px; border-radius:999px; box-shadow:var(--inset); cursor:pointer; touch-action:none; }
.groove .fill { position:absolute; inset:2px auto 2px 2px; width:calc(var(--p,0%) - 4px); min-width:0; border-radius:999px; background:var(--acc); opacity:.85; }
.groove .knob { position:absolute; top:50%; left:var(--p,0%); width:18px; height:18px; margin:-9px 0 0 -9px; border-radius:50%;
  background:var(--sf-bg); box-shadow:-2px -2px 5px var(--sf-hi),2px 3px 6px var(--sf-lo2); }
.transport { display:flex; align-items:center; justify-content:center; gap:14px; flex-wrap:nowrap; padding:4px 0 2px; }
.volume { display:flex; align-items:center; justify-content:center; gap:10px; width:min(100%,560px); justify-self:center; }
.volume input { flex:1; }
.pct { min-width:44px; font-size:.82rem; color:var(--muted); font-variant-numeric:tabular-nums; text-align:right; }
input[type=range] { -webkit-appearance:none; appearance:none; height:10px; border-radius:999px; background:var(--sf-ctl); box-shadow:var(--inset);
  background-image:linear-gradient(var(--acc),var(--acc)); background-size:var(--p,0%) 100%; background-repeat:no-repeat; outline:none; }
input[type=range]::-webkit-slider-thumb { -webkit-appearance:none; width:20px; height:20px; border-radius:50%; background:var(--sf-bg);
  box-shadow:-2px -2px 5px var(--sf-hi),2px 3px 6px var(--sf-lo2); cursor:pointer; }
input[type=range]::-moz-range-thumb { width:20px; height:20px; border:0; border-radius:50%; background:var(--sf-bg); box-shadow:-2px -2px 5px var(--sf-hi),2px 3px 6px var(--sf-lo2); }
/* breit: Liedtext links (31 %), Cover + Beschriftung rechts – wie in Fabs HOMEii-Anpassung */
.lyrics-panel { display:none; }
.surface.wide.lyrics-on { grid-template-columns:minmax(260px,31%) minmax(0,1fr); column-gap:18px; }
.surface.wide.lyrics-on > :not(.lyrics-panel):not(.sheet-wrap):not(.toast) { grid-column:2; }
.surface.wide.lyrics-on .lyrics-panel { display:flex; grid-column:1; grid-row:1 / -1; min-height:0; flex-direction:column; }
.lyrics-copy { overflow-y:auto; scrollbar-width:none; height:100%; min-height:0; padding:24px 8px 24px 4px; line-height:1.6;
  font-size:clamp(15px,1.15vw,19px); color:var(--ink);
  -webkit-mask-image:linear-gradient(to bottom,transparent,#000 12%,#000 88%,transparent); mask-image:linear-gradient(to bottom,transparent,#000 12%,#000 88%,transparent); }
.lyrics-copy::-webkit-scrollbar { display:none; }
.lyrics-copy { position:relative; }
.lyric-line { padding:9px 2px 7px; opacity:.4; font-weight:650; transform-origin:0 50%;
  transition:opacity .6s ease,color .6s ease,transform .6s cubic-bezier(.22,.8,.3,1); }
.lyric-line .w { transition:color .35s ease; }
.lyric-line.current .w { color:var(--ink-dim); }
.lyric-line.current .w.sung { color:var(--ink-strong); }
.ball { position:absolute; left:0; top:0; z-index:2; width:10px; height:10px; border-radius:50%; background:var(--acc);
  box-shadow:0 2px 5px color-mix(in srgb,var(--acc) 40%,transparent); opacity:0; transition:opacity .2s; pointer-events:none; will-change:transform; }
.ball.on { opacity:1; }
.lyrics-bar { display:flex; justify-content:center; align-items:center; flex-wrap:wrap; padding:6px 0 2px; }
.lyric-line.past { opacity:.55; }
.lyric-line.current { opacity:1; color:var(--ink-strong); transform:scale(1.035); }
.lyrics-copy .plain { white-space:pre-line; opacity:.8; }
.lyrics-copy .pline { padding:9px 2px 7px; font-weight:650; opacity:.85; }
.lyrics-copy .pgap { height:14px; }
.lyrics-copy.big .pline { padding:12px 2px 8px; }
.ledit-row { text-align:center; margin:14px 0 4px; }
.lyr-add[hidden] { display:none !important; }
.ledit { display:flex; flex-direction:column; gap:10px; }
.lhint { color:var(--muted); font-size:.8rem; margin:0; line-height:1.4; }
.ltext { flex:1; min-height:160px; width:100%; box-sizing:border-box; resize:vertical; border:0; border-radius:14px; padding:12px;
  font:inherit; font-size:.9rem; line-height:1.5; color:inherit; background:var(--bg, transparent); box-shadow:var(--inset); }
.lbtns { display:flex; flex-wrap:wrap; gap:8px; justify-content:center; }
.lmsg { color:var(--muted); font-size:.9rem; text-align:center; padding:18px 8px; margin:0; }
.lmsg.err { color:#b42318; }
/* schmal */
.surface:not(.wide) .caption { flex-direction:column; gap:12px; text-align:center; padding-bottom:8px; }
.surface:not(.wide) .copy { max-width:100%; width:100%; flex:none; }
.surface.narrow { padding:12px 12px 14px; }
.surface:not(.wide) .art { height:auto; width:min(100%,360px,46dvh); }
.surface:not(.wide) .flow { flex:none; }
.surface.narrow .art { width:min(100%,320px,44dvh); }
.surface.narrow .transport { gap:8px; }
.surface.narrow .transport .nb:not(.main) { width:40px; height:40px; }
.surface.narrow .nb.main { width:64px; height:64px; }
.surface.narrow .title { font-size:1.2rem; }
.surface.narrow .actions { gap:8px; }
/* sehr schmal (kleines Handy): kleinere Knöpfe, ± bei der Lautstärke ausblenden */
.surface.tiny { padding:10px 8px 12px; gap:8px; }
.surface.tiny .actions { gap:6px; }
.surface.tiny .actions .nb { width:36px; height:36px; }
.surface.tiny .transport { gap:4px; }
.surface.tiny .transport .nb:not(.main) { width:36px; height:36px; }
.surface.tiny .transport .nb:not(.main) svg { width:20px; height:20px; }
.surface.tiny .nb.main { width:56px; height:56px; }
.surface.tiny .nb.main svg { width:28px; height:28px; }
.surface.tiny .volume { gap:6px; }
.surface.tiny .volume .nb.xs { display:none; }
.surface.tiny .pct { min-width:34px; }
.surface.tiny .progress { gap:8px; }
.surface.tiny .t { min-width:30px; }
/* kein Platz für Liedtexte: Knopf weg */
.surface.no-lyrics [data-a="lyrics"] { display:none; }
/* sheets */
.sheet-wrap { position:absolute; inset:0; z-index:20; display:flex; align-items:center; justify-content:center; padding:14px;
  background:rgba(244,248,252,.72); backdrop-filter:blur(3px); opacity:0; transition:opacity .18s; }
.sheet-wrap.open { opacity:1; }
.sheet-wrap[hidden] { display:none; }
.sheet { width:min(100%,760px); max-height:100%; overflow:auto; background:var(--sf-bg); border-radius:22px; padding:14px 16px 16px;
  box-shadow:-8px -8px 18px var(--sf-hi),10px 12px 24px var(--sf-lo2); scrollbar-width:thin; }
.sheet.tall { height:100%; display:flex; flex-direction:column; overflow:hidden; }
.sheet.small { width:min(100%,460px); }
.sh-head { display:flex; align-items:center; gap:10px; margin-bottom:10px; }
.sh-title { flex:1; display:inline-flex; align-items:center; justify-content:center; gap:8px; font-weight:700; min-width:0; }
.sh-title span { overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.sh-title svg { color:var(--acc); width:20px; height:20px; }
.sh-sub { text-align:center; color:var(--muted); font-size:.85rem; margin:-4px 0 6px; }
.lyrics-copy.big { flex:1; text-align:center; font-size:clamp(17px,4.4vw,22px); }
.lyrics-copy.big .lyric-line { padding:12px 2px 8px; }
.hint { color:var(--muted); font-size:.82rem; margin:12px 4px 0; }
.hint.center { text-align:center; }
/* equalizer */
.nb.on { color:var(--acc); }
.eq-wrap { touch-action:none; user-select:none; -webkit-user-select:none; margin:4px 0 2px; }
.eq-svg { display:block; width:100%; height:auto; overflow:visible; cursor:ns-resize; }
.eq-grid { stroke:var(--sf-lo); stroke-width:1; } .eq-grid.zero { stroke:var(--muted); stroke-opacity:.5; stroke-dasharray:4 4; }
.eq-lbl, .eq-hz { fill:var(--muted); font-size:11px; } .eq-hz, .eq-val { text-anchor:middle; }
.eq-val { fill:var(--ink); font-size:12px; font-weight:700; }
.eq-area { fill:url(#sf-eq-fill); }
.eq-curve { fill:none; stroke:var(--acc); stroke-width:3; stroke-linecap:round; }
.eq-knob { fill:var(--acc); stroke:var(--sf-bg); stroke-width:3; filter:drop-shadow(1px 2px 2px rgba(0,0,0,.18)); }
.eq-dot:focus { outline:none; } .eq-dot:focus-visible .eq-knob { stroke:var(--ink); }
.eq-svg.off .eq-curve { stroke:var(--muted); stroke-opacity:.5; } .eq-svg.off .eq-knob { fill:var(--muted); fill-opacity:.6; }
.eq-svg.off .eq-area { opacity:.25; }
.eq-name { text-align:center; font-weight:700; margin:4px 0 10px; color:var(--ink2); }
.eq-presets { justify-content:center; }
.eq-presets .gchip { padding:8px 14px; font-size:.82rem; }
.pills { display:flex; flex-wrap:wrap; gap:10px; justify-content:center; margin-top:12px; }
.pill { display:inline-flex; align-items:center; gap:6px; padding:10px 16px; border-radius:999px; box-shadow:var(--raise); font-weight:600; font-size:.9rem; }
.pill:active { box-shadow:var(--inset); }
.pill.off { color:#b42318; } .pill svg { width:18px; height:18px; }
.play-row { display:flex; flex-wrap:wrap; gap:10px; margin:2px 0 10px; }
.play-all { color:var(--acc); }
.gchips { display:flex; flex-wrap:wrap; gap:10px; margin:2px 0 14px; justify-content:center; }
.gchip { display:inline-flex; align-items:center; gap:8px; padding:9px 16px; border-radius:999px; box-shadow:var(--raise); font-weight:600; font-size:.88rem; }
.gchip svg { width:18px; height:18px; }
.gchip.on { box-shadow:var(--inset); color:var(--acc); }
.spk-grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(250px,1fr)); gap:12px; }
.spk-card { border-radius:18px; box-shadow:var(--raise); padding:10px 12px; }
.spk-card.na { opacity:.55; }
.spk-main { width:100%; display:flex; align-items:center; gap:10px; text-align:left; }
.spk-ic { width:40px; height:40px; border-radius:12px; box-shadow:var(--inset); display:grid; place-items:center; color:var(--muted); flex:none; }
.spk-card.on .spk-ic { color:var(--acc); }
.spk-txt { flex:1; min-width:0; display:flex; flex-direction:column; }
.spk-name { font-weight:650; line-height:1.25; overflow-wrap:anywhere; }
.spk-state { font-size:.78rem; color:var(--muted); }
.switch { width:46px; height:26px; border-radius:999px; box-shadow:var(--inset); position:relative; flex:none; }
.switch::after { content:""; position:absolute; top:4px; left:4px; width:18px; height:18px; border-radius:50%; background:var(--sf-bg);
  box-shadow:-2px -2px 4px var(--sf-hi),2px 2px 4px var(--sf-lo2); transition:transform .18s; }
.switch.on::after { transform:translateX(20px); background:var(--acc); }
.spk-btns { display:flex; justify-content:flex-end; margin-top:8px; }
.pill.xs { padding:6px 12px; font-size:.78rem; }
.pill.on { box-shadow:var(--inset); color:var(--acc); }
.pill:disabled { opacity:.45; }
.spk-volrow { display:flex; align-items:center; gap:8px; margin-top:10px; color:var(--muted); }
.spk-volrow svg { width:18px; height:18px; }
.spk-volrow input { flex:1; }
.spk-pct { min-width:38px; text-align:right; font-size:.78rem; font-variant-numeric:tabular-nums; }
.lib { display:flex; flex-direction:column; height:100%; min-height:0; }
.lib-body { flex:1; min-height:0; overflow-y:auto; padding:4px 4px 10px; scrollbar-width:thin; }
.tabs { display:flex; gap:6px; padding:8px; margin-top:8px; border-radius:18px; box-shadow:var(--inset); overflow:hidden; }
/* zu wenig Platz: erst nur der aktive Reiter mit Text, dann nur Symbole – alle Reiter bleiben sichtbar */
.tabs.fit-active .tab:not(.on) span, .tabs.fit-icons .tab span { display:none; }
.tabs.fit-active .tab:not(.on), .tabs.fit-icons .tab { flex:1 1 0; min-width:0; padding:9px 6px; }
.tabs.fit-icons { gap:2px; padding:6px; }
.tab { flex:1 0 auto; display:inline-flex; align-items:center; justify-content:center; gap:6px; padding:9px 12px; border-radius:14px;
  font-size:.82rem; font-weight:600; color:var(--muted); white-space:nowrap; }
.tab svg { width:18px; height:18px; }
.tab.on { background:var(--sf-ctl); box-shadow:var(--raise); color:var(--acc); }
.sheet:not(.wide-tabs) .tab span { display:inline; }

.search { display:flex; gap:10px; margin:0 0 10px; }
.saved-badge { display:inline-flex; color:var(--acc); padding:0 6px; }
.saved-badge svg { width:18px; height:18px; }
.lsrc { font-size:.74rem; color:var(--muted); margin-right:6px; white-space:nowrap; }
.lsrc.exact { color:var(--acc); font-weight:600; }
.cov { margin:2px 4px 8px; font-size:.8rem; color:var(--muted); }
.ep-bar { display:block; height:4px; margin-top:6px; border-radius:999px; box-shadow:var(--inset); overflow:hidden; max-width:220px; }
.ep-bar i { display:block; height:100%; border-radius:999px; background:var(--acc); }
.ep-bar.done i { opacity:.45; }
.item.played .item-t { opacity:.6; }
.lib-body.grid .saved-badge { position:absolute; top:14px; left:14px; background:color-mix(in srgb,var(--sf-bg) 92%,transparent); border-radius:50%; padding:4px; }
.pl-search-in, .search-in { flex:1; min-width:0; padding:11px 16px; border:0; border-radius:999px; background:var(--sf-bg); box-shadow:var(--inset); font:inherit; color:var(--ink); outline:none; }
.grp { margin:14px 4px 6px; font-size:.78rem; text-transform:uppercase; letter-spacing:.06em; color:var(--muted); }
.item { position:relative; display:flex; align-items:center; gap:8px; border-radius:16px; }
.item-main { flex:1; min-width:0; display:flex; align-items:center; gap:12px; padding:7px 8px; border-radius:14px; text-align:left; }
.item-main:active { box-shadow:var(--inset); }
.item.current { box-shadow:var(--inset); }
.thumb { width:48px; height:48px; flex:none; border-radius:12px; overflow:hidden; box-shadow:var(--raise); display:grid; place-items:center; color:var(--muted); }
.thumb.round { border-radius:50%; }
.thumb img { width:100%; height:100%; object-fit:cover; display:block; }
.item-txt { min-width:0; display:flex; flex-direction:column; }
.item-t { font-weight:600; font-size:.92rem; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.item-s { font-size:.78rem; color:var(--muted); overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }
.lib-body.grid { display:grid; grid-template-columns:repeat(auto-fill,minmax(132px,1fr)); gap:14px; align-content:start; }
.lib-body.grid .grp, .lib-body.grid .lmsg, .lib-body.grid .more-btn, .lib-body.grid .play-row, .lib-body.grid .cov { grid-column:1 / -1; }
.lib-body.grid .item { flex-direction:column; padding:10px; box-shadow:var(--raise); border-radius:18px; }
.lib-body.grid .item-main { flex-direction:column; text-align:center; padding:0; width:100%; }
.lib-body.grid .thumb { width:100%; height:auto; aspect-ratio:1; border-radius:14px; }
.lib-body.grid .thumb svg { width:40%; height:40%; }
.lib-body.grid .thumb.round { border-radius:50%; }
.lib-body.grid .item-txt { width:100%; }
.lib-body.grid .item-t { white-space:normal; display:-webkit-box; -webkit-line-clamp:2; -webkit-box-orient:vertical; }
.lib-body.grid .dots { position:absolute; top:14px; right:14px; background:color-mix(in srgb,var(--sf-bg) 92%,transparent); }
.more-btn { display:block; margin:12px auto 4px; padding:10px 22px; border-radius:999px; box-shadow:var(--raise); font-weight:600; font-size:.88rem; }
.menu { position:absolute; right:6px; top:calc(100% - 6px); z-index:5; min-width:200px; padding:6px; border-radius:16px; background:var(--sf-bg);
  box-shadow:-6px -6px 14px var(--sf-hi),8px 10px 20px var(--sf-lo2); display:flex; flex-direction:column; }
.menu button { display:flex; align-items:center; gap:10px; padding:10px 12px; border-radius:12px; font-size:.9rem; text-align:left; }
.menu button:active { box-shadow:var(--inset); }
.menu svg { width:18px; height:18px; color:var(--acc); }
.toast { position:absolute; left:50%; bottom:16px; z-index:30; transform:translate(-50%,20px); max-width:calc(100% - 32px);
  padding:10px 18px; border-radius:999px; background:var(--sf-bg); box-shadow:-5px -5px 12px var(--sf-hi),6px 8px 16px var(--sf-lo2);
  font-size:.86rem; font-weight:600; opacity:0; pointer-events:none; transition:opacity .2s,transform .2s; text-align:center; }
.toast.show { opacity:1; transform:translate(-50%,0); }
.toast.err { color:#b42318; }
.surface.unavailable .transport, .surface.unavailable .volume { opacity:.5; pointer-events:none; }
`;

/* B3.2: Methoden der Teilmodule an die Kartenklasse hängen – mit denselben Eigenschaften wie
   Klassenmethoden (nicht aufzählbar, überschreibbar). */
export function addMethods(target, ...parts) {
  for (const part of parts) {
    for (const name of Object.getOwnPropertyNames(part.prototype)) {
      if (name !== "constructor") Object.defineProperty(target.prototype, name, Object.getOwnPropertyDescriptor(part.prototype, name));
    }
  }
}

export { CARD_VERSION, DOMAIN, P, STROKE, svg, esc, fmt, lsGet, rgbHsl, coverAverage, lsSet, BUTTONS, DEFAULTS, TABS, FIND, NODE, CSS, SpotifyFlexFlowCard };
