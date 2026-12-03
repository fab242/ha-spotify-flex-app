// B3.2: Platzhalter für die Abgleich-Tests; B3.3 ergänzt die echten Fälle.
import test from "node:test";
import assert from "node:assert/strict";

const sync = await import("../spotify_flex/rootfs/opt/flex/integration/spotify_flex_app/www/sync.js");

test("sync.js lässt sich als ES-Modul laden", () => {
  assert.equal(sync.SYNC_PLACEHOLDER, true);
});
