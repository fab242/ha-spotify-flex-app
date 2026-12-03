/*
 * Spotify Flex Flow – Bibliothek und Suche.
 * B3.2: aus spotify-flex-flow-card.js 2.8.8 (fab242/spotify-flex-flow-card, 5eb8929) unverändert herausgelöst.
 */
import { DOMAIN, svg, esc, TABS, FIND, NODE } from "./card.js";

/* Spotify-Link oder -URI (z. B. aus „Teilen → Link kopieren“) → URI.
   Damit lassen sich auch Spotify-eigene Playlists („This Is …“, Mixe) abspielen,
   die Spotify seit Ende 2024 über die Web-API weder in der Suche noch beim Öffnen herausgibt. */
export function spotifyLink(text) {
  const t = String(text || "").trim();
  let m = t.match(/open\.spotify\.com\/(?:intl-[a-z-]+\/)?(playlist|album|track|artist|show|episode)\/([A-Za-z0-9]{10,40})/);
  if (!m) m = t.match(/^spotify:(playlist|album|track|artist|show|episode):([A-Za-z0-9]{10,40})$/);
  return m ? { type: m[1], uri: `spotify:${m[1]}:${m[2]}` } : null;
}

/* Methoden von SpotifyFlexFlowCard; spotify-flex-flow-card.js hängt sie per addMethods an. */
export class LibraryMethods {

  /** Reiterleiste an die Breite anpassen: Text → nur aktiver Reiter mit Text → nur Symbole. */
  _fitTabs() {
    const nav = this._$(".sheet .tabs");
    if (!nav) return;
    nav.classList.remove("fit-active", "fit-icons");
    const over = () => nav.scrollWidth > nav.clientWidth + 1;
    if (over()) nav.classList.add("fit-active");
    if (over()) { nav.classList.remove("fit-active"); nav.classList.add("fit-icons"); }
  }

  /* library */
  _openLibrary(keep = false) {
    if (!keep && !this._s.lib.tab) this._s.lib.tab = "playlists";
    this._sheet("library", `<div class="lib">
        <div class="lib-head"></div>
        <div class="lib-body"></div>
        <nav class="tabs">${TABS.map((t) => `<button class="tab" data-a="tab" data-tab="${t.id}" aria-label="${t.label}" title="${t.label}">${svg(t.icon)}<span>${t.label}</span></button>`).join("")}</nav>
      </div>`, "tall");
    this._renderLibrary();
  }

  async _renderLibrary(onlyView = false, moreId = null) {
    const lib = this._s.lib;
    const tab = TABS.find((t) => t.id === lib.tab) || TABS[1];
    const sheet = this._$(".sheet");
    if (this._s.sheet !== "library") return;
    sheet.querySelectorAll(".tab").forEach((b) => b.classList.toggle("on", b.dataset.tab === tab.id));
    this._fitTabs();
    const top = lib.stack[lib.stack.length - 1];
    const title = top ? top.title : tab.label;
    // Folgenlisten immer als Liste: Datum, Länge und Fortschritt brauchen Platz
    const epList = !!top && /^flex:node:(show:|episodes@)/.test(top.id);
    sheet.querySelector(".lib-head").innerHTML = `<div class="sh-head">
        ${top ? `<button class="nb sm" data-a="lib-back" aria-label="Zurück">${svg("back")}</button>` : ""}
        <span class="sh-title">${svg(top ? (/:(show|episodes)[:@]/.test(top.id) ? "podcast" : "playlist") : tab.icon)}<span>${esc(title)}</span></span>
        ${epList ? "" : `<button class="nb sm" data-a="view" aria-label="Ansicht wechseln">${svg(lib.view === "grid" ? "list" : "grid")}</button>`}
        <button class="nb sm" data-a="close" aria-label="Schließen">${svg("close")}</button></div>
      ${FIND[tab.id] && !top ? `<div class="search"><input class="pl-search-in search-in-pl" type="search" placeholder="${esc(FIND[tab.id].ph)}" value="${esc(this._find().q || "")}" aria-label="${esc(FIND[tab.id].ph)}"><button class="nb sm" data-a="pl-search" aria-label="Suchen">${svg("search")}</button>${this._find().results ? `<button class="nb sm" data-a="pl-clear" aria-label="Suche schließen">${svg("close")}</button>` : ""}</div>` : ""}
      ${tab.id === "search" && !top ? `<div class="search"><input class="search-in" type="search" placeholder="Titel, Künstler, Alben, Playlists …" value="${esc(lib.query)}" aria-label="Suchbegriff"><button class="nb sm" data-a="do-search" aria-label="Suchen">${svg("search")}</button></div>` : ""}`;
    const body = sheet.querySelector(".lib-body");
    body.className = `lib-body ${epList ? "list" : lib.view}`;
    if (onlyView && this._s.libItems) { body.innerHTML = this._s.libItems; return; }
    if (tab.id === "search" && !top) {
      if (lib.results) { body.innerHTML = this._searchHtml(lib.results); this._s.libItems = body.innerHTML; }
      else body.innerHTML = `<p class="lmsg">Suchbegriff eingeben und Enter drücken.</p>`;
      setTimeout(() => sheet.querySelector(".search-in")?.focus(), 50);
      return;
    }
    const id = moreId || (top ? top.id : `${NODE}${tab.node}@0`);
    if (!moreId) body.innerHTML = `<p class="lmsg">Wird geladen …</p>`;
    try {
      const { items, more } = await this._loadNode(id);
      if (this._s.sheet !== "library") return;
      const mine = FIND[tab.id] && !top;   // eigene Playlists / abonnierte Podcasts
      if (mine) for (const it of items) if (it.uri) lib.saved.add(it.uri);
      const html = items.map((it) => this._row(it, "", mine && FIND[tab.id].unfollow ? "mine" : "")).join("");
      const moreBtn = more ? `<button class="more-btn" data-a="more" data-id="${esc(more)}">Mehr laden</button>` : "";
      const isShow = top && /^flex:node:show:/.test(top.id);
      const newest = isShow && !moreId ? items.find((it) => it.type === "episode" && it.play_id) : null;
      const head = top && /#spotify:/.test(top.id) ? `<div class="play-row">
          ${newest ? `<button class="pill play-all" data-a="play" data-id="${esc(this._resumeId(newest))}" data-title="${esc(newest.title)}">${svg("podcast")} Neueste Folge</button>` : ""}
          <button class="pill play-all" data-a="play-all" data-shuffle="0" data-id="${esc(top.id)}" data-title="${esc(top.title)}">${svg("play")} Alles abspielen</button>
          <button class="pill play-all" data-a="play-all" data-shuffle="1" data-id="${esc(top.id)}" data-title="${esc(top.title)}">${svg("shuffle")} Zufällig abspielen</button>
          ${/^flex:node:(playlist|album):/.test(top.id) ? `<button class="pill play-all pend" data-a="play-pending" data-ctx="${esc(top.id.split("#")[1] || "")}" data-title="${esc(top.title)}" title="Spielt nur die Titel, deren Liedtext noch nicht exakt analysiert ist – danach ist die Liste komplett" hidden>${svg("lyrics")} <span>Noch nicht exakte abspielen</span></button>` : ""}</div>` : "";
      // Podcasts: gespeicherte einzelne Folgen als eigener Eintrag oben
      const savedEps = tab.id === "shows" && !top && !moreId ? this._row({ title: "Gespeicherte Folgen", subtitle: "Einzelne Folgen, die du dir gemerkt hast",
        type: "directory", icon: "podcast", browse_id: `${NODE}episodes@0` }) : "";
      if (moreId) {
        body.querySelector(".more-btn")?.remove();
        body.insertAdjacentHTML("beforeend", html + moreBtn);
      } else {
        const f = this._find();
        const found = FIND[tab.id] && !top && f.results ? this._findResultsHtml(tab.id, f.results) : "";
        body.innerHTML = (found + (found ? `<h4 class="grp">${FIND[tab.id].mine}</h4>` : "") + savedEps + head + html + moreBtn) || `<p class="lmsg">Hier ist nichts.</p>`;
      }
      if (top && /^flex:node:(playlist|album):/.test(top.id)) this._coverage(body, moreId ? null : items);
      this._s.libItems = body.innerHTML;
    } catch (err) {
      body.innerHTML = `<p class="lmsg err">${esc(err.message || err)}</p>`;
    }
  }

  async _runSearch(q) {
    q = String(q || "").trim();
    if (!q) return;
    const lib = this._s.lib;
    lib.query = q;
    const link = spotifyLink(q);
    if (link) {
      lib.results = { groups: [{ type: link.type, items: [this._linkResult(link)] }] };
      const b = this._$(".sheet .lib-body");
      if (b) { b.innerHTML = this._searchHtml(lib.results); this._s.libItems = b.innerHTML; }
      return;
    }
    const body = this._$(".sheet .lib-body");
    if (body) body.innerHTML = `<p class="lmsg">Suche „${esc(q)}“ …</p>`;
    await this._once("search", async () => {
      lib.results = await this._resp("search", { query: q, types: ["track", "artist", "album", "playlist", "show"] });
      if (this._s.sheet === "library" && lib.tab === "search") {
        const b = this._$(".sheet .lib-body");
        b.innerHTML = this._searchHtml(lib.results);
        this._s.libItems = b.innerHTML;
      }
    });
  }

  _linkResult(link) {
    const names = { playlist: "Playlist", album: "Album", track: "Titel", artist: "Künstler", show: "Podcast", episode: "Folge" };
    // Sammlungen (Playlist, Podcast, Album, Künstler) lassen sich öffnen, einzelne Titel/Folgen direkt abspielen
    const browse = /^(playlist|album|artist|show)$/.test(link.type) ? `${NODE}${link.type}:${link.uri.split(":")[2]}@0` : null;
    return { title: browse ? `${names[link.type]} aus Spotify-Link` : `${names[link.type]} aus Spotify-Link abspielen`,
      subtitle: link.uri, image: null, type: link.type, uri: link.uri,
      play_id: browse ? `${browse}#${link.uri}` : link.uri, browse_id: browse };
  }

  /** Suchzustand des aktuellen Tabs (Playlists oder Podcasts). */
  _find(tab = this._s.lib.tab) { return (this._s.lib.find[tab] ||= { q: "", results: null }); }

  /** Eine Ebene der Bibliothek. Mit dem Dienst „browse“ (App ≥ 1.10) samt Untertiteln und Hörfortschritt. */
  async _loadNode(id) {
    if (this._hass.services?.[DOMAIN]?.browse) {
      const res = await this._resp("browse", { node: id });
      return { items: res.items || [], more: res.next || null };
    }
    const res = await this._hass.callWS({ type: "media_player/browse_media", entity_id: this._config.entity, media_content_id: id, media_content_type: "directory" });
    const isMore = (c) => c.title === "Mehr …" && c.can_expand && !c.can_play;
    return {
      items: (res.children || []).filter((c) => !isMore(c)).map((c) => ({
        title: c.title, subtitle: "", image: c.thumbnail,
        type: c.media_class, play_id: c.can_play ? c.media_content_id : null,
        browse_id: c.can_expand ? c.media_content_id.split("#")[0] : null,
        uri: c.can_play && !c.can_expand ? c.media_content_id.split("|")[0]
          : (c.media_content_id.split("#")[1] || null),
      })),
      more: (res.children || []).find(isMore)?.media_content_id || null,
    };
  }

  /** Playlist/Album: wie viele Titel haben schon genaue Wortzeiten (Liedtext-Analyse)? */
  async _coverage(body, items) {
    if (!this._hass.services?.[DOMAIN]?.lyrics_coverage) return;
    if (items) this._s.lib.covUris = [];
    const uris = (this._s.lib.covUris ||= []);
    (items || []).forEach((it) => { if (/^spotify:track:/.test(it.uri || "")) uris.push(it.uri); });
    if (!items) body.querySelectorAll(".item-main[data-id]").forEach((b) => {
      const u = (b.dataset.id || "").split("|")[0];
      if (/^spotify:track:/.test(u) && !uris.includes(u)) uris.push(u);
    });
    if (!uris.length) return;
    const r = await this._resp("lyrics_coverage", { uris }).catch(() => null);
    if (!r || !r.available || this._s.sheet !== "library") return;
    let el = body.querySelector(".cov");
    if (!el) {
      el = document.createElement("p");
      el.className = "cov";
      (body.querySelector(".play-row") || body.firstElementChild)?.after(el);
    }
    el.textContent = `Liedtext exakt: ${r.exact} von ${r.total} Titeln${r.exact === r.total ? " ✓" : " – der Rest folgt beim Abspielen"}`;
    if (items) this._pendingButton(body);
  }

  /** Knopf „Noch nicht exakte abspielen (N)“: zählt über die ganze Liste (nicht nur die geladene Seite). */
  async _pendingButton(body) {
    const btn = body.querySelector('[data-a="play-pending"]');
    if (!btn || !btn.dataset.ctx || !this._hass.services?.[DOMAIN]?.lyrics_play_pending) return;
    const r = await this._resp("lyrics_play_pending", { context_uri: btn.dataset.ctx, dry_run: true }).catch(() => null);
    if (!r || this._s.sheet !== "library" || !btn.isConnected) return;
    btn.hidden = !(r.pending > 0);
    btn.dataset.pending = String(r.pending || 0);
    btn.querySelector("span").textContent = `Noch nicht exakte abspielen (${r.pending})`;
    const cov = body.querySelector(".cov");
    if (cov && Number.isFinite(r.exact) && Number.isFinite(r.total)) {   // Zahlen der ganzen Liste
      cov.textContent = `Liedtext exakt: ${r.exact} von ${r.total} Titeln${r.pending ? " – der Rest folgt beim Abspielen" : " ✓"}`;
    }
  }

  /** Podcast-Folge an der gemerkten Stelle fortsetzen. */
  _resumeId(it) { return it.play_id && it.resume_ms && !it.fully_played ? `${it.play_id};t=${Math.round(it.resume_ms)}` : it.play_id; }

  async _runPlaylistSearch(q) {
    q = String(q || "").trim();
    if (!q) return;
    const lib = this._s.lib, tab = lib.tab, cfg = FIND[tab];
    if (!cfg) return;
    const f = this._find(tab);
    f.q = q;
    const link = spotifyLink(q);
    if (link) { f.results = [this._linkResult(link)]; return this._renderLibrary(); }
    await this._once("plsearch", async () => {
      const res = await this._resp("search", { query: q, types: cfg.types });
      f.results = (res.groups || []).flatMap((g) => g.items);
      if (this._s.sheet === "library" && lib.tab === tab) await this._renderLibrary();
    });
  }

  _findResultsHtml(tab, items) {
    const cfg = FIND[tab], saved = this._s.lib.saved;
    const rows = items.map((it) => this._row(it, "", saved.has(it.uri) ? (cfg.unfollow ? "saved mine" : "saved") : "follow")).join("");
    return `<h4 class="grp">${cfg.found}</h4>${rows || `<p class="lmsg">${cfg.none}</p>`}${cfg.hint ? `<p class="hint">${cfg.hint}</p>` : ""}`;
  }

  _searchHtml(res) {
    const names = { track: "Titel", artist: "Künstler", album: "Alben", playlist: "Playlists", show: "Podcasts", episode: "Folgen", audiobook: "Hörbücher" };
    const groups = res?.groups || [];
    if (!groups.length) return `<p class="lmsg">Nichts gefunden.</p>`;
    return groups.map((g) => `<h4 class="grp">${esc(names[g.type] || g.type)}</h4>${g.items.map((it) => this._row(it)).join("")}`).join("");
  }

  _row(it, extra = "", follow = "") {
    const icon = it.icon || { track: "note", episode: "podcast", album: "album", artist: "artist", playlist: "playlist", show: "podcast", podcast: "podcast", directory: "playlist", category: "playlist" }[it.type] || "note";
    const ep = it.type === "episode";
    const resume = ep ? this._resumeId(it) : it.play_id;
    const open = it.browse_id ? `data-a="open" data-id="${esc(it.browse_id + (it.play_id && it.play_id.includes("#") ? "#" + it.play_id.split("#")[1] : ""))}" data-title="${esc(it.title)}"`
      : it.play_id ? `data-a="play" data-id="${esc(resume)}" data-title="${esc(it.title)}"` : "";
    const canQueue = it.uri && /^spotify:(track|episode):/.test(it.uri);
    const kind = it.type === "show" ? "show" : "playlist";
    const unf = follow.includes("mine") && it.uri && /^spotify:show:/.test(it.uri) ? it.uri : "";
    const menu = (it.play_id || canQueue) && extra !== "current"
      ? `<button class="nb xs dots" data-a="item-menu" data-id="${esc(resume || "")}" data-start="${esc(ep && resume !== it.play_id ? it.play_id : "")}" data-uri="${esc(canQueue ? it.uri : "")}" data-pl="${esc(follow === "follow" && it.uri ? it.uri : "")}" data-unf="${esc(unf)}" data-ep="${esc(ep && it.uri ? it.uri : "")}" data-kind="${kind}" data-title="${esc(it.title)}" aria-label="Mehr zu ${esc(it.title)}">${svg("dots")}</button>` : "";
    const badge = follow.includes("saved") ? `<span class="saved-badge" title="${kind === "show" ? "Abonniert" : "In deinen Playlists"}">${svg("heart")}</span>` : "";
    const prog = ep && (it.progress > 0) ? `<span class="ep-bar ${it.fully_played ? "done" : ""}" aria-hidden="true"><i style="width:${Math.round(Math.min(1, it.progress) * 100)}%"></i></span>` : "";
    return `<div class="item ${extra} ${ep && it.fully_played ? "played" : ""}">
      <button class="item-main" ${open}>
        <span class="thumb ${it.type === "artist" ? "round" : ""}">${it.image ? `<img loading="lazy" alt="" src="${esc(it.image)}">` : svg(icon)}</span>
        <span class="item-txt"><span class="item-t">${esc(it.title)}</span>${it.subtitle ? `<span class="item-s">${esc(it.subtitle)}</span>` : ""}${prog}</span>
      </button>${badge}${menu}</div>`;
  }

  _itemMenu(btn) {
    this._closeMenu();
    const m = document.createElement("div");
    m.className = "menu";
    const d = btn.dataset, cfg = FIND[d.kind === "show" ? "shows" : "playlists"];
    m.innerHTML = `${d.id ? `<button data-a="play" data-id="${esc(d.id)}" data-title="${esc(d.title)}">${svg("play")}<span>${d.start ? "Weiterhören" : "Abspielen"}</span></button>` : ""}
      ${d.start ? `<button data-a="play" data-id="${esc(d.start)}" data-title="${esc(d.title)}">${svg("prev")}<span>Von vorn</span></button>` : ""}
      ${d.uri ? `<button data-a="enqueue" data-uri="${esc(d.uri)}">${svg("queueAdd")}<span>Zur Warteschlange</span></button>` : ""}
      ${d.ep ? `<button data-a="ep-save" data-uri="${esc(d.ep)}" data-title="${esc(d.title)}">${svg("heartO")}<span>Folge merken</span></button>` : ""}
      ${d.pl ? `<button data-a="pl-follow" data-uri="${esc(d.pl)}" data-kind="${esc(d.kind)}" data-title="${esc(d.title)}">${svg("heartO")}<span>${cfg.follow}</span></button>` : ""}
      ${d.unf ? `<button data-a="pl-unfollow" data-uri="${esc(d.unf)}" data-title="${esc(d.title)}">${svg("close")}<span>${FIND.shows.unfollow}</span></button>` : ""}`;
    const item = btn.closest(".item");
    item.append(m);
    this._menuEl = m;
    setTimeout(() => {
      this._menuOff = (e) => { if (!e.composedPath().includes(m)) this._closeMenu(); };
      this.shadowRoot.addEventListener("pointerdown", this._menuOff, { once: true });
    });
  }

  _closeMenu() { this._menuEl?.remove(); this._menuEl = null; }

  async _playItem(id, title, shuffle = null) {
    if (!id) return;
    await this._once("play", async () => {
      // Zufallswiedergabe vorher setzen: der Empfänger startet dann mit einem zufälligen Titel
      if (shuffle !== null) await this._player("shuffle_set", { shuffle });
      await this._svc("media_player", "play_media", { entity_id: this._config.entity, media_content_id: id, media_content_type: "music" });
      // war vorher noch nichts geladen, greift die Einstellung erst jetzt
      if (shuffle) await this._player("shuffle_set", { shuffle: true });
      this._closeMenu();
      if (this._s.sheet === "library") this._closeSheet();
      this._toast(shuffle ? `Zufällig: ${title || "Auswahl"}` : `Spielt: ${title || "Auswahl"}`);
      if (!(this._attrs.speakers || []).length) this._toast("Kein Lautsprecher aktiv – oben links Lautsprecher wählen.", true);
    });
  }
}
