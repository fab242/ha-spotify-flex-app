/*
 * Spotify Flex Flow – visueller Editor der Karte.
 * B3.2: aus spotify-flex-flow-card.js 2.8.8 (fab242/spotify-flex-flow-card, 5eb8929) unverändert herausgelöst.
 * B3.3: kein Feld mehr für lyrics_offset (der einzige Feinregler ist sync_offset_ms in der App).
 */
import { BUTTONS, DEFAULTS } from "./card.js";

/* ------------------------------------------------------------ visueller Editor */
const EDITOR_LABELS = {
  entity: "Player", height: "Höhe", width: "Breite", zoom: "Zoom", align: "Ausrichtung", background: "Hintergrund",
  cover_intensity: "Farbstärke des Cover-Hintergrunds", accent: "Akzentfarbe", depth: "Kachel-Optik",
  lyrics: "Liedtext anzeigen", karaoke_ball: "Springender Punkt im Liedtext",
  cover_flow: "Vorheriges/nächstes Cover zeigen", buttons: "Knöpfe unter dem Titel",
};
const EDITOR_HELP = {
  width: "Anteil der verfügbaren Breite – z. B. 75 % für 3 von 4 Spalten.",
  zoom: "Verkleinert die ganze Karte, z. B. 0,6. Ersetzt card_mod „:host { zoom }“ und bleibt beim Neuaufbau erhalten.",
  lyrics: "Gilt beim ersten Öffnen; danach merkt sich jedes Gerät den Liedtext-Knopf.",
  accent: "Farbe für aktive Knöpfe, Fortschritts- und Lautstärkebalken.",
};
const opts = (pairs) => ({ select: { mode: "dropdown", options: pairs.map(([value, label]) => ({ value, label })) } });
const EDITOR_SCHEMA = [
  { name: "entity", required: true, selector: { entity: { domain: "media_player" } } },
  { type: "grid", name: "", schema: [
    { name: "height", selector: { number: { min: 360, max: 1000, step: 10, mode: "box", unit_of_measurement: "px" } } },
    { name: "width", selector: { number: { min: 30, max: 100, step: 5, mode: "slider", unit_of_measurement: "%" } } },
  ] },
  { name: "zoom", selector: { number: { min: 0.3, max: 1.5, step: 0.05, mode: "box" } } },
  { name: "align", selector: opts([["left", "Links"], ["center", "Mittig"], ["right", "Rechts"]]) },
  { type: "expandable", name: "", title: "Aussehen", icon: "mdi:palette-outline", flatten: true, schema: [
    { name: "background", selector: opts([["cover", "Weichgezeichnetes Cover"], ["split", "Cover oben, helle Bedienleiste"], ["plain", "Weiß"]]) },
    { name: "cover_intensity", selector: opts([["subtle", "Dezent"], ["normal", "Normal"], ["strong", "Kräftig"]]) },
    { name: "accent", selector: opts([["cover", "Aus dem Cover"], ["default", "Grün"]]) },
    { name: "depth", selector: opts([["inset", "Vertieft"], ["raised", "Erhaben"], ["flat", "Flach"]]) },
  ] },
  { type: "expandable", name: "", title: "Liedtext", icon: "mdi:text-box-outline", flatten: true, schema: [
    { name: "lyrics", selector: { boolean: {} } },
    { name: "karaoke_ball", selector: { boolean: {} } },
  ] },
  { type: "expandable", name: "", title: "Knöpfe & Cover", icon: "mdi:gesture-tap-button", flatten: true, schema: [
    { name: "cover_flow", selector: { boolean: {} } },
    { name: "buttons", selector: { select: { multiple: true, mode: "list", options: BUTTONS.map((b) => ({ value: b.id, label: b.label })) } } },
  ] },
];

class SpotifyFlexFlowCardEditor extends HTMLElement {
  setConfig(config) { this._config = { ...config }; this._render(); }
  set hass(hass) { this._hass = hass; if (this._form) this._form.hass = hass; else this._render(); }

  async connectedCallback() {
    // ha-form wird von HA erst bei Bedarf geladen: über die Kartenhelfer nachladen
    if (!customElements.get("ha-form") && window.loadCardHelpers) {
      try {
        const helpers = await window.loadCardHelpers();
        const tile = await helpers.createCardElement({ type: "tile", entity: "sun.sun" });
        await tile.constructor?.getConfigElement?.();
      } catch (_) { /* egal – dann eben ohne */ }
    }
    this._render();
  }

  _render() {
    if (!this._config || !this._hass || !customElements.get("ha-form")) return;
    if (!this._form) {
      this._form = document.createElement("ha-form");
      this._form.computeLabel = (s) => EDITOR_LABELS[s.name] || s.name;
      this._form.computeHelper = (s) => EDITOR_HELP[s.name];
      this._form.addEventListener("value-changed", (ev) => this._changed(ev.detail.value));
      this.appendChild(this._form);
    }
    this._form.hass = this._hass;
    this._form.schema = EDITOR_SCHEMA;
    this._form.data = { ...DEFAULTS, ...this._config };
  }

  _changed(value) {
    const cfg = { type: this._config.type || "custom:spotify-flex-flow-card" };
    for (const [k, v] of Object.entries(value)) {
      if (k === "type" || v === undefined || v === "") continue;
      if (k in DEFAULTS && JSON.stringify(DEFAULTS[k]) === JSON.stringify(v) && !(k in this._config)) continue;  // Standardwerte nicht mitschreiben
      cfg[k] = v;
    }
    for (const k of ["grid_options", "view_layout", "visibility", "card_mod"]) if (this._config[k] !== undefined) cfg[k] = this._config[k];
    this._config = cfg;
    this.dispatchEvent(new CustomEvent("config-changed", { detail: { config: cfg }, bubbles: true, composed: true }));
  }
}

export { SpotifyFlexFlowCardEditor };
