/*
 * Spotify Flex Flow – Liedtext und springender Punkt.
 * B3.2: aus spotify-flex-flow-card.js 2.8.8 (fab242/spotify-flex-flow-card, 5eb8929) unverändert herausgelöst.
 */
import { CARD_VERSION, DOMAIN, svg, esc, lsSet } from "./card.js";


const TS = /\[(\d+):(\d+(?:[.,]\d+)?)\]/g;
const WTS = /<(\d+):(\d+(?:[.,]\d+)?)>/g;
const toMs = (m, sec) => (Number(m) * 60 + Number(String(sec).replace(",", "."))) * 1000;
// grobe Silbenzahl (dt./engl.): Vokalgruppen zählen
const syllables = (w) => Math.max(1, (String(w).toLowerCase().match(/[aeiouyäöü]+/g) || []).length);

/* LRC → Zeilen mit Wort-Zeitpunkten. Erweitertes LRC (<mm:ss.xx> je Wort) wird genutzt,
   sonst werden die Wörter nach Silben über die gesungene Dauer der Zeile verteilt. */
export function parseLrc(raw) {
  const lines = [];
  String(raw || "").split(/\r?\n/).forEach((line) => {
    const stamps = [...line.matchAll(TS)];
    if (!stamps.length) return;
    const body = line.replace(TS, "");
    const marks = [...body.matchAll(WTS)];
    let words = null;
    if (marks.length) {
      words = [];
      const parts = body.split(WTS);
      // parts: [vorher, m, s, text, m, s, text, ...]
      for (let i = 1; i + 2 < parts.length + 1; i += 3) {
        const text = (parts[i + 2] || "").trim();
        if (text) text.split(/\s+/).forEach((w, k) => words.push({ w, t: toMs(parts[i], parts[i + 1]) + k * 120 }));
      }
    }
    const text = body.replace(WTS, "").replace(/\s+/g, " ").trim();
    stamps.forEach((m) => lines.push({ t: toMs(m[1], m[2]), text, words: words ? words.map((x) => ({ ...x })) : null }));
  });
  return finishLines(lines.filter((l) => l.text).sort((a, b) => a.t - b.t));
}

/* Satzzeichen ohne Buchstaben (z. B. „–“) hängen am vorigen (am Zeilenanfang: am folgenden) Wort,
   damit der Punkt dort nicht hüpft und die Wortzahl zur Liedtext-Analyse passt */
function lineTokens(text) {
  const tokens = [];
  let lead = "";
  String(text || "").split(/\s+/).filter(Boolean).forEach((w) => {
    if (/[\p{L}\p{N}]/u.test(w)) { tokens.push(lead ? `${lead} ${w}` : w); lead = ""; }
    else if (tokens.length) tokens[tokens.length - 1] += ` ${w}`;
    else lead = lead ? `${lead} ${w}` : w;
  });
  if (lead) tokens.push(lead);                              // Zeile nur aus Zeichen (z. B. „♪“)
  return tokens;
}

/* Zeilen ohne Wortzeiten: Wörter nach Silben über die gesungene Dauer verteilen */
function finishLines(out) {
  out.forEach((l, i) => {
    const next = out[i + 1] ? out[i + 1].t : l.t + 6000;
    const tokens = lineTokens(l.text);
    if (l.exact) return;                                   // genau analysiert: Zeiten stehen schon
    if (l.words && l.words.length === tokens.length) { l.end = Math.min(next, l.words[l.words.length - 1].t + 900); return; }
    const syl = tokens.map(syllables);
    const total = syl.reduce((a, b) => a + b, 0);
    // gesungene Dauer: ca. 0,27 s je Silbe, höchstens bis kurz vor die nächste Zeile
    const sung = Math.max(600, Math.min((next - l.t) * 0.92, total * 270 + 250));
    let acc = 0;
    l.words = tokens.map((w, k) => { const t = l.t + (acc / total) * sung; acc += syl[k]; return { w, t }; });
    l.end = l.t + sung;
  });
  return out;
}

/* Zeilenzeiten streng steigend halten: ältere App-Versionen mischen exakte und unverschobene Zeiten */
function keepLineOrder(out) {
  let prev = null;
  out.forEach((l, i) => {
    let lower = prev ? prev.t + 1 : 0;
    if (!l.exact) {
      const upcoming = out.slice(i + 1).find((x) => x.exact && x.t >= lower);
      const upper = upcoming ? upcoming.t - 1 : Infinity;
      if (prev?.exact) lower = Math.max(lower, Math.min(prev.end, upper));
      l.t = Math.min(l.t, upper);
    }
    l.t = Math.max(l.t, lower);
    if (l.exact) l.end = Math.max(l.end, l.t);
    prev = l;
  });
}

/* Zeilen aus der App: genaue Wortzeiten (Liedtext-Analyse) übernehmen, wo vorhanden */
const LINE_LEAD = 250;   // ms: Zeile wird kurz vor dem ersten gesungenen Wort aktiv
export function appLines(raw) {
  // Die App liefert die Zeilen in Textreihenfolge – nie nach Zeit umsortieren
  const out = (raw || []).filter((l) => l && l.text).map((l) => ({ t: Number(l.t) || 0, text: String(l.text), words: null, ex: l.words }));
  out.forEach((l) => {
    const tokens = lineTokens(l.text);
    const ex = Array.isArray(l.ex) ? l.ex : null;
    if (ex && ex.length === tokens.length && ex.every((w) => Number.isFinite(w.s) && Number.isFinite(w.e))) {
      l.words = tokens.map((w, k) => ({ w, t: ex[k].s, e: ex[k].e }));
      l.t = Math.max(0, ex[0].s - LINE_LEAD);
      l.end = ex[ex.length - 1].e;
      l.exact = true;
    }
    delete l.ex;
  });
  keepLineOrder(out);
  return finishLines(out);
}

/* Methoden von SpotifyFlexFlowCard; spotify-flex-flow-card.js hängt sie per addMethods an. */
export class LyricsMethods {

  /** Liedtext mit analysierten Wortzeiten? Dann keine Feinkorrektur – die Zeiten stammen aus der Aufnahme selbst. */
  _exactLyrics() {
    const L = this._s?.lyrics;
    return !!L && (L.analysis === "done" || !!(L.lines || []).some((l) => l.exact));
  }

  _offset() {
    if (this._exactLyrics()) return 0;
    if (this._s.offset !== null && this._s.offset !== undefined) return Number(this._s.offset);
    return Number(this._config.lyrics_offset) || 0;
  }

  /* ------------------------------------------------------------ lyrics */
  _syncLyrics() {
    const a = this._attrs;
    const surf = this._$(".surface");
    const panelOn = this._s.lyricsOn && !!a.media_title && !surf.classList.contains("no-lyrics");
    this._$(".surface").classList.toggle("lyrics-on", panelOn);
    const bar = this._$(".lyrics-bar");
    if (bar && !bar.firstChild) bar.innerHTML = this._offsetCtl();
    if (!a.media_title) { this._s.lyrics = null; this._s.lyricsKey = null; this._paintLyrics(); return; }
    const key = `${a.media_title}|${a.media_artist || ""}|${Math.round(a.media_duration || 0)}`;
    if (key === this._s.lyricsKey) return;
    this._s.lyricsKey = key;
    this._s.lyrics = { loading: true, lines: [], text: "" };
    this._paintLyrics();
    if (/:episode:/.test(a.media_content_id || "")) { this._s.lyrics = { lines: [], text: "" }; this._paintLyrics(); return; }
    const load = (attempt) => this._fetchLyrics(a).then((res) => {
      if (this._s.lyricsKey !== key) return;
      res.searching = !res.lines.length && !res.text && attempt < 2;
      this._s.lyrics = res; this._paintLyrics();
      // lrclib sucht unbekannte Titel beim ersten Abruf erst extern und meldet dann oft
      // „nicht gefunden“ – beim zweiten Abruf liegt der Text vor. Darum nachfragen.
      const wait = [6000, 20000][attempt];
      if (!res.lines.length && !res.text && wait) setTimeout(() => { if (this._s.lyricsKey === key) load(attempt + 1); }, wait);
      if ((res.lines.length || res.custom) && ["running", "pending"].includes(res.analysis)) this._pollExact(key, 0);
    });
    load(0);
  }

  /* Analyse läuft: genaue Wortzeiten kommen nach und nach – alle 20 s nachladen (max. 15 min) */
  _pollExact(key, n) {
    clearTimeout(this._exactT);
    if (n > 45) return;
    this._exactT = setTimeout(async () => {
      if (this._s.lyricsKey !== key) return;
      const res = await this._fetchLyrics(this._attrs).catch(() => null);
      if (!res || this._s.lyricsKey !== key || !(res.lines.length || res.custom)) return;
      const before = (this._s.lyrics?.lines || []).filter((l) => l.exact).length;
      const now = res.lines.filter((l) => l.exact).length;
      if (now !== before || res.analysis !== this._s.lyrics?.analysis || res.lines.length !== (this._s.lyrics?.lines || []).length) {
        this._s.lyrics = res; this._paintLyrics();
      }
      if (["running", "pending"].includes(res.analysis)) this._pollExact(key, n + 1);
    }, 20000);
  }

  async _fetchLyrics(a) {
    // über die App: gleicher Liedtext wie in der Analyse, dazu genaue Wortzeiten
    if (this._hass.services?.[DOMAIN]?.lyrics) {
      try {
        const data = { title: a.media_title };
        if (/^spotify:[a-z]+:[A-Za-z0-9]+$/.test(a.media_content_id || "")) data.uri = a.media_content_id;
        if (a.media_artist) data.artist = a.media_artist;
        if (a.media_album_name) data.album = a.media_album_name;
        if (a.media_duration) data.duration_ms = Math.round(a.media_duration * 1000);
        const r = await this._resp("lyrics", data);
        if (r && (r.lines?.length || r.text || r.source === null)) {
          const lines = appLines(r.lines);
          return { lines, text: lines.length ? "" : String(r.text || "").trim(), analysis: r.analysis || "off",
            aligned: r.aligned || 0, total: r.total || 0, exact: !!r.exact, custom: !!r.custom, app: true };
        }
      } catch (_) { /* App nicht erreichbar: direkt bei lrclib */ }
    }
    const artist = String(a.media_artist || "").split(",")[0].trim();
    const params = new URLSearchParams({ track_name: a.media_title, artist_name: artist });
    if (a.media_album_name) params.set("album_name", a.media_album_name);
    if (a.media_duration) params.set("duration", String(Math.round(a.media_duration)));
    const get = async (url) => {
      const ctl = new AbortController();
      const t = setTimeout(() => ctl.abort(), 15000); // hängende Abrufe nicht ewig warten lassen
      try {
        const r = await fetch(url, { signal: ctl.signal, headers: { "Lrclib-Client": `spotify-flex-flow ${CARD_VERSION}` } });
        if (!r.ok) return null;
        return await r.json();
      } catch (_) { return null; } finally { clearTimeout(t); }
    };
    let hit = await get(`https://lrclib.net/api/get?${params}`);
    if (!hit || (!hit.syncedLyrics && !hit.plainLyrics)) {
      const list = await get(`https://lrclib.net/api/search?${new URLSearchParams({ track_name: a.media_title, artist_name: artist })}`);
      if (Array.isArray(list) && list.length) {
        const dur = Number(a.media_duration || 0);
        hit = list.filter((x) => x.syncedLyrics).sort((x, y) => Math.abs((x.duration || 0) - dur) - Math.abs((y.duration || 0) - dur))[0] || list[0];
      }
    }
    const lines = parseLrc(hit?.syncedLyrics);
    return { lines, text: lines.length ? "" : String(hit?.plainLyrics || "").trim() };
  }

  /* eigener Liedtext: nur über die App und nur für Spotify-Titel */
  _canEditLyrics() {
    return !!(this._hass?.services?.[DOMAIN]?.set_lyrics && /^spotify:track:[A-Za-z0-9]+$/.test(this._attrs?.media_content_id || ""));
  }

  _openLyricsEditor() {
    const L = this._s.lyrics;
    const title = L?.custom ? "Eigenen Liedtext bearbeiten" : "Liedtext hinzufügen";
    this._sheet("lyrics-edit", `${this._head(title, L?.custom ? "lyricsEdit" : "lyricsAdd")}
      <p class="hint">${esc(this._attrs?.media_title || "")}${this._attrs?.media_artist ? " · " + esc(this._attrs.media_artist) : ""}</p>
      ${this._lyricsEditor(L)}`);
    setTimeout(() => this._$(".sheet .ltext")?.focus(), 50);
  }

  _lyricsEditor(L) {
    const draft = L?.custom ? (L.text || (L.lines || []).map((l) => l.text).join("\n")) : "";
    return `<div class="ledit">
      <p class="lhint">Liedtext einfügen – eine Zeile pro Liedzeile. Zeitstempel sind nicht nötig: Die Analyse legt den Text
        beim nächsten vollständigen Abspielen an den Gesang an.</p>
      <textarea class="ltext" rows="12" spellcheck="false" placeholder="Erste Zeile&#10;Zweite Zeile&#10;…">${esc(draft)}</textarea>
      <div class="lbtns"><button class="pill xs play-all" data-a="lyr-save">Speichern</button>
        <button class="pill xs" data-a="lyr-cancel">Abbrechen</button>
        ${L?.custom ? `<button class="pill xs off" data-a="lyr-delete">Eigenen Text löschen</button>` : ""}</div></div>`;
  }

  async _saveLyrics(text) {
    const uri = this._attrs?.media_content_id;
    const r = await this._resp("set_lyrics", { uri, text });
    if (this._s.sheet === "lyrics-edit") this._closeSheet();
    const changed = this._s.lyrics?.custom;
    this._toast(r.custom ? `Liedtext ${changed ? "geändert" : "gespeichert"} (${r.lines} Zeilen)${r.timed ? ""
      : " – wird beim nächsten vollständigen Abspielen " + (changed ? "neu " : "") + "an den Gesang angelegt"}` : "Eigener Liedtext gelöscht");
    this._s.lyricsKey = null; this._syncLyrics();
  }

  _lyricsTargets() {
    return [this._$(".lyrics-panel .lyrics-copy"), this._s.sheet === "lyrics" ? this._$(".sheet .lyrics-copy") : null].filter(Boolean);
  }

  _paintLyrics() {
    const L = this._s.lyrics;
    for (const box of this._lyricsTargets()) {
      box.dataset.cur = "";
      if (box.dataset.key !== (this._s.lyricsKey || "")) box.scrollTop = 0;
      box.dataset.key = this._s.lyricsKey || "";
      if (!L) { box.innerHTML = `<p class="lmsg">Kein Titel aktiv.</p>`; continue; }
      if (L.loading || L.searching) { box.innerHTML = `<p class="lmsg">Liedtext wird ${L.searching ? "gesucht" : "geladen"} …</p>`; continue; }
      if (L.lines.length) {
        box.innerHTML = `<span class="ball" aria-hidden="true"></span>` + L.lines.map((l, i) =>
          `<div class="lyric-line" data-i="${i}">${l.words.map((w, k) => `<span class="w" data-k="${k}">${esc(w.w)}</span>`).join(" ")}</div>`).join("");
      } else if (L.text) box.innerHTML = String(L.text).split(/\r?\n/).map((t) => t.trim()
        ? `<div class="pline">${esc(t)}</div>` : `<div class="pgap"></div>`).join("");
      else box.innerHTML = `<p class="lmsg">Für diesen Titel ist kein Liedtext verfügbar.</p>`;
      if (L.custom && this._canEditLyrics()) box.insertAdjacentHTML("beforeend",
        `<p class="ledit-row"><button class="pill xs" data-a="lyr-edit">Eigenen Liedtext bearbeiten</button></p>`);
    }
    // Knopf neben dem Titel: nur wenn es zu diesem Lied keinen Liedtext gibt
    const add = this._$(".lyr-add");
    if (add) {
      const none = L && !L.loading && !L.searching && !L.lines?.length && !L.text;
      add.hidden = !((none || L?.custom) && this._canEditLyrics());
      const mode = L?.custom ? "edit" : "add";
      if (add.dataset.mode !== mode) {
        add.dataset.mode = mode;
        add.innerHTML = svg(L?.custom ? "lyricsEdit" : "lyricsAdd");
        add.title = L?.custom ? "Eigenen Liedtext bearbeiten" : "Kein Liedtext gefunden – Liedtext hinzufügen";
        add.setAttribute("aria-label", L?.custom ? "Liedtext bearbeiten" : "Liedtext hinzufügen");
      }
    }
    const src = L?.lines?.length ? ({
      done: "✓ exakt", running: `Analyse ${L.aligned || 0}/${L.total || 0}`, pending: "Analyse startet beim Abspielen",
      unsure: `Analyse: nur ${L.aligned || 0}/${L.total || 0} Zeilen sicher`,
      unreachable: "Analyse nicht erreichbar" }[L.analysis] || "")
      : L?.custom && L?.text ? "Eigener Text – wird nach dem ersten ganzen Durchlauf angelegt" : "";
    // Feinkorrektur nur bei zeitcodiertem Liedtext ohne exakte Analyse anbieten.
    this.shadowRoot.querySelectorAll(".offset").forEach((el) => { el.hidden = !L?.lines?.length || this._exactLyrics(); });
    this.shadowRoot.querySelectorAll(".lsrc").forEach((el) => {
      el.textContent = src; el.classList.toggle("exact", L?.analysis === "done");
      el.title = L?.analysis === "done" ? "Zeilen und Punkt folgen dem analysierten Gesang" : "";
    });
    this._lyricTick(true);
    this._ballLoop();
  }

  _heardMs() {
    // gehörte Position = Spotify-Position minus Puffer bis zum Lautsprecher
    return (this._position() - this._offset()) * 1000;
  }

  _lyricTick(force = false) {
    const L = this._s.lyrics;
    if (!L?.lines?.length) return;
    const ms = this._heardMs();
    let cur = -1;
    for (let i = 0; i < L.lines.length; i++) { if (L.lines[i].t <= ms) cur = i; else break; }
    for (const box of this._lyricsTargets()) {
      if (!force && box.dataset.cur === String(cur)) continue;
      box.dataset.cur = String(cur);
      box.querySelectorAll(".lyric-line").forEach((row, i) => {
        row.classList.toggle("current", i === cur);
        row.classList.toggle("past", i < cur);
      });
      const row = box.querySelector(`.lyric-line[data-i="${cur}"]`);
      if (row && box.clientHeight) this._glide(box, row.offsetTop - box.clientHeight / 2 + row.clientHeight / 2, force);
      else if (cur < 0) this._glide(box, 0, force);
    }
  }

  /* weiches Weiterrollen zur neuen Zeile (ease-in-out, ~0,7 s) */
  _glide(box, top, instant = false) {
    top = Math.max(0, Math.min(top, box.scrollHeight - box.clientHeight));
    if (box._glide) cancelAnimationFrame(box._glide);
    box._glide = null;
    if (instant || Math.abs(top - box.scrollTop) < 1) { box.scrollTop = top; return; }
    const from = box.scrollTop, dist = top - from, t0 = performance.now();
    const dur = Math.min(900, 520 + Math.abs(dist) * 1.2);
    const ease = (t) => (t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2);
    const step = (now) => {
      const t = Math.min(1, (now - t0) / dur);
      box.scrollTop = from + dist * ease(t);
      box._glide = t < 1 ? requestAnimationFrame(step) : null;
    };
    box._glide = requestAnimationFrame(step);
  }

  /* springender Punkt (wie das Mitsing-Bällchen): landet auf jedem Wort, wenn es gesungen wird */
  _ballLoop() {
    if (this._raf) return;
    const step = () => {
      this._raf = null;
      if (!this.isConnected || !this._s.lyrics?.lines?.length) return;
      const boxes = this._lyricsTargets().filter((b) => b.clientHeight);
      if (!boxes.length) { this._raf = requestAnimationFrame(step); return; }
      const L = this._s.lyrics;
      const ms = this._heardMs();
      const playing = this._st?.state === "playing";
      let li = -1;
      for (let i = 0; i < L.lines.length; i++) { if (L.lines[i].t <= ms) li = i; else break; }
      this._lyricTick();
      for (const box of boxes) this._placeBall(box, L, li, ms, playing);
      this._raf = requestAnimationFrame(step);
    };
    this._raf = requestAnimationFrame(step);
  }

  _placeBall(box, L, li, ms, playing) {
    const ball = box.querySelector(".ball");
    if (!ball) return;

    // ── Wort-Hervorhebung (immer auf echter Musikzeit) ──────────────────────
    const hlRow = li >= 0 ? box.querySelector(`.lyric-line[data-i="${li}"]`) : null;
    if (this._config.karaoke_ball === false) {
      box._ballMotion = null; ball.classList.remove("on");
      const words = L.lines[li]?.words || []; let k = -1;
      for (let i = 0; i < words.length; i++) { if (words[i].t <= ms) k = i; else break; }
      hlRow?.querySelectorAll(".w").forEach((s, i) => s.classList.toggle("sung", i <= k));
      return;
    }

    // ── Delay nur für Ball-Wort-Position (nicht für Zeilenerkennung) ────────
    const delay = Number(this._config.karaoke_delay_ms ?? 150);
    // Der Punkt bleibt während des ganzen Titels sichtbar: im Vorspiel wartet er auf dem ersten Wort,
    // in Gesangspausen und nach der letzten Zeile auf dem zuletzt gesungenen
    const intro = li < 0;
    const line  = L.lines[intro ? 0 : li];
    const row   = intro ? box.querySelector('.lyric-line[data-i="0"]') : hlRow;
    if (!line || !row) { box._ballMotion = null; ball.classList.remove("on"); return; }
    const nextLine = intro ? null : L.lines[li + 1];
    const bridging = nextLine && (nextLine.t - (line.end ?? 0)) < 2500;
    const idle = playing && (intro || (ms > (line.end ?? 0) && !bridging));   // wartet hüpfend

    const br  = box.getBoundingClientRect();
    const pos = (sp) => { const r = sp.getBoundingClientRect(); return { x: r.left - br.left + box.scrollLeft + r.width / 2, y: r.top - br.top + box.scrollTop }; };
    const spans = row.querySelectorAll(".w");
    const words = line.words || [];

    // Wort-Index mit Delay
    const dms = ms - delay;
    let k = 0;
    for (let i = 0; i < words.length; i++) { if (words[i].t <= dms) k = i; else break; }

    // Wort-Hervorhebung auf echter Zeit
    { let ck = intro ? -1 : 0; for (let i = 0; !intro && i < words.length; i++) { if (words[i].t <= ms) ck = i; else break; }
      spans.forEach((s, i) => s.classList.toggle("sung", i <= ck)); }

    const a = spans[k] ? pos(spans[k]) : null;
    if (!a) { box._ballMotion = null; ball.classList.remove("on"); return; }

    // Ziel-Position: nächstes Wort oder Überflug zur nächsten Zeile
    let startT = words[k]?.t ?? dms;
    let nextT  = words[k + 1] ? words[k + 1].t : (line.end ?? startT + 500);
    let b = !intro && spans[k + 1] ? pos(spans[k + 1]) : null;

    if (!b && nextLine?.words?.length && (nextLine.t - (line.end ?? 0)) < 2500) {
      const first = box.querySelector(`.lyric-line[data-i="${li + 1}"] .w`);
      if (first) {
        const flight = Math.min(650, nextLine.t - (words[k]?.t ?? 0));
        const leave  = Math.max((words[k]?.t ?? 0) + 300, nextLine.t - flight);
        if (dms >= leave) { b = pos(first); nextT = nextLine.t; startT = leave; }
      }
    }

    // ── Basis-Position (ohne lift) ───────────────────────────────────────────
    let p = (dms - startT) / Math.max(100, nextT - startT);
    p = Math.max(0, Math.min(1, p));
    let baseX = a.x, baseY = a.y;
    if (b) { baseX = a.x + (b.x - a.x) * p; baseY = a.y + (b.y - a.y) * p; }

    // ── Lift (Sprungbogen) – separat, NICHT durch Smoothing geschliffen ──────
    let lift = 0;
    if (b) {
      const hop = b.y !== a.y
        ? Math.min(28, 14 + Math.abs(b.y - a.y) * 0.3)   // Zeilensprung: hoher Bogen
        : Math.min(14, 6 + Math.abs(b.x - a.x) * 0.1);   // Wort-zu-Wort: kleiner Bogen
      lift = hop * 4 * p * (1 - p);
    } else if (idle) {
      // Idle-Bounce: glatter Sinusbogen, 700 ms Periode, kontinuierlicher Hüpfer
      const phase = (ms % 700) / 700;        // 0→1 pro Periode
      lift = 18 * Math.sin(phase * Math.PI); // sauberer Halbbogen 0→18→0
    } else if (!intro) {
      lift = 5 * 4 * p * (1 - p) * (p < 0.5 ? 1 : 0.3);   // kleiner Abklingbogen am letzten Wort
    }

    // ── Smoothing nur für baseX/baseY, lift direkt addieren ─────────────────
    this._moveBall(box, ball, baseX - 5, baseY - 13, lift, ms, playing);
    ball.classList.add("on");
  }

  /* Glätten der Basis-XY-Position; lift wird danach direkt addiert → kein Zittern */
  _moveBall(box, ball, targetX, targetY, lift, ms, playing) {
    const now    = performance.now();
    const scroll = box.scrollTop;
    // Glätten in sichtbaren Koordinaten: Zielpunkt ist Inhaltskoordinate (inkl. scrollTop),
    // daher hier abziehen und beim Setzen wieder addieren – sonst doppelter Scrollversatz.
    targetY -= scroll;
    const prev   = box._ballMotion;
    const dt     = prev ? Math.max(0, now - prev.time) : 0;
    const expected = playing && prev?.playing ? dt : 0;
    const snap = !prev || prev.ball !== ball || prev.track !== this._s.trackUri
      || dt > 300 || Math.abs(ms - prev.ms - expected) > 1500;
    let x = targetX, y = targetY;
    if (!snap) {
      const blend = 1 - Math.exp(-Math.min(dt, 50) / 40);
      x = prev.x + (targetX - prev.x) * blend;
      y = prev.y + (targetY - prev.y) * blend;
      if (Math.abs(x - targetX) < 0.3) x = targetX;
      if (Math.abs(y - targetY) < 0.3) y = targetY;
    }
    box._ballMotion = { ball, track: this._s.trackUri, x, y, ms, time: now, playing };
    // lift direkt auf geglättete Position – kein Smoothing-Artefakt
    ball.style.transform = `translate(${x}px, ${y - lift + scroll}px)`;
  }

  _setOffset(delta, absolute = null) {
    const v = absolute !== null ? absolute : this._offset() + delta;
    this._s.offset = Math.max(-3, Math.min(3, Math.round(v * 100) / 100));
    lsSet(this._ls + "fine", this._s.offset);
    this.shadowRoot.querySelectorAll(".offset-val").forEach((el) => { el.textContent = `${this._s.offset.toFixed(1).replace(".", ",")} s`; });
    this._lyricTick(true);
  }

  /* lyrics (narrow screens) */
  _openLyrics() {
    const a = this._attrs;
    this._sheet("lyrics", `${this._head(a.media_title || "Liedtext", "lyrics")}
      <div class="sh-sub">${esc([a.media_artist, a.media_album_name].filter(Boolean).join(" · "))}</div>
      <div class="sh-sub">${this._offsetCtl()}</div>
      <div class="lyrics-copy big"></div>`, "tall");
    this._paintLyrics();
  }

  _offsetCtl() {
    return `<span class="lsrc" aria-live="polite"></span><span class="offset" title="Feinkorrektur – die Audio-Verzögerung wird automatisch gemessen">
      <button class="nb xs" data-a="off-minus" aria-label="Liedtext früher">${svg("minus")}</button>
      <span class="offset-val">${this._offset().toFixed(1).replace(".", ",")} s</span>
      <button class="nb xs" data-a="off-plus" aria-label="Liedtext später">${svg("plus")}</button></span>`;
  }
}
