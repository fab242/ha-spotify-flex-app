/*
 * Spotify Flex Flow – Player-Kachel im Aufbau von HOMEii Flow, für die Spotify-Flex-App.
 * Helles Neumorph ohne Logo/Farbverlauf, Liedtext synchron zum AirPlay-Ton, Mediathek,
 * Suche, Warteschlange, Lieblingssongs, Sleep-Timer, Equalizer und Lautsprecher/Gruppen.
 *
 * B3.2: Einstieg (ES-Modul, ohne Build). Die Karte ist auf card.js, player.js, lyrics.js,
 * speakers.js, library.js und editor.js aufgeteilt; Verhalten, Namen und CARD_VERSION unverändert.
 * B3.3: sync.js (Uhr-Anker per WebSocket-Abo) liefert die Position für Liedtext und Punkt; CARD_VERSION 3.0.0.
 */
import { CARD_VERSION, SpotifyFlexFlowCard, addMethods } from "./card.js";
import { PlayerMethods } from "./player.js";
import { LyricsMethods, parseLrc, appLines } from "./lyrics.js";
import { SpeakersMethods } from "./speakers.js";
import { LibraryMethods, spotifyLink } from "./library.js";
import { SpotifyFlexFlowCardEditor } from "./editor.js";

addMethods(SpotifyFlexFlowCard, PlayerMethods, LyricsMethods, SpeakersMethods, LibraryMethods);

// öffentliche Hilfen wie bisher aus der Kartendatei
export { spotifyLink, parseLrc, appLines };

if (!customElements.get("spotify-flex-flow-card-editor")) customElements.define("spotify-flex-flow-card-editor", SpotifyFlexFlowCardEditor);

if (!customElements.get("spotify-flex-flow-card")) customElements.define("spotify-flex-flow-card", SpotifyFlexFlowCard);
window.customCards = window.customCards || [];
if (!window.customCards.some((c) => c.type === "spotify-flex-flow-card")) {
  window.customCards.push({ type: "spotify-flex-flow-card", name: "Spotify Flex Flow", description: "Player im HOMEii-Aufbau für Spotify Flex", preview: false, documentationURL: "https://github.com/fab242/spotify-flex-flow-card" });
}
console.info(`%c SPOTIFY-FLEX-FLOW %c ${CARD_VERSION} `, "background:#1e9e55;color:#fff;border-radius:4px 0 0 4px;padding:2px 4px", "background:#f4f8fc;color:#283443;border-radius:0 4px 4px 0;padding:2px 4px");
