// B3.3: Abgleich von Liedtext und Wiedergabe über die Uhr-Anker der App (www/sync.js).
import test from "node:test";
import assert from "node:assert/strict";

const { estimateSkew, positionAt, AnchorSync } =
  await import("../spotify_flex/rootfs/opt/flex/integration/spotify_flex_app/www/sync.js");

/* ---------------------------------------------------------------- reine Funktionen */

test("estimateSkew picks min RTT", () => {
  const samples = [
    { t0: 1000, t1: 1200, server_ms: 5000 },   // RTT 200 → 3900
    { t0: 2000, t1: 2040, server_ms: 6120 },   // RTT 40  → 4100
    { t0: 3000, t1: 3090, server_ms: 7000 },   // RTT 90  → 3955
  ];
  assert.equal(estimateSkew(samples), 6120 - (2000 + 2040) / 2);
});

test("positionAt paused stays", () => {
  const anchor = { track_uri: "spotify:track:A", heard_ms: 12345, wall_ms: 1000, playing: false, seq: 1 };
  for (const now of [0, 1000, 5000, 999999]) assert.equal(positionAt(anchor, now, 250), 12345);
});

test("positionAt playing: heard_ms + now + skew − wall_ms", () => {
  const anchor = { track_uri: "spotify:track:A", heard_ms: 10000, wall_ms: 50000, playing: true, seq: 1 };
  assert.equal(positionAt(anchor, 49000, 1500), 10000 + 49000 + 1500 - 50000);
});

test("positionAt null without heard_ms", () => {
  assert.equal(positionAt({ heard_ms: null, wall_ms: 1, playing: true }, 10, 0), null);
  assert.equal(positionAt(null, 10, 0), null);
});

test("positionAt never goes backwards within anchor", () => {
  const anchor = { track_uri: "spotify:track:A", heard_ms: 3000, wall_ms: 100000, playing: true, seq: 4 };
  let prev = -Infinity;
  for (let now = 99000; now < 110000; now += 37) {
    const p = positionAt(anchor, now, -120);
    assert.ok(p >= prev, `${p} < ${prev} bei now=${now}`);
    prev = p;
  }
});

/* ---------------------------------------------------------------- AnchorSync mit Fake-hass */

function fakeHass({ failSubscribe = false, failPing = false, server = (t) => t + 1000 } = {}) {
  const conn = {
    subs: [], unsubbed: 0, pings: 0, clock: 0,
    async sendMessagePromise(msg) {
      assert.equal(msg.type, "spotify_flex_app/ping");
      conn.pings += 1;
      if (failPing) throw new Error("unknown_command");
      return { server_ms: server(conn.clock) };
    },
    subscribeMessage(cb, msg) {
      assert.equal(msg.type, "spotify_flex_app/subscribe");
      if (failSubscribe) return Promise.reject(new Error("unknown_command"));
      const sub = { cb, msg, active: true };
      conn.subs.push(sub);
      return Promise.resolve(() => { sub.active = false; conn.unsubbed += 1; });
    },
    emit(ev) { conn.subs.filter((s) => s.active).forEach((s) => s.cb(ev)); },
  };
  return { connection: conn };
}

const flush = () => new Promise((r) => setTimeout(r, 0));
const anchor = (seq, track = "spotify:track:A", extra = {}) =>
  ({ track_uri: track, heard_ms: 1000 * seq, mono_ns: 0, wall_ms: 5000, playing: false, seq, offset_ms: 0, ...extra });

function makeSync(hass, opts = {}) {
  const timers = [];
  const sync = new AnchorSync(hass, {
    now: () => hass.connection.clock,
    setInterval: (fn, ms) => { timers.push({ fn, ms }); return timers.length; },
    clearInterval: (id) => { if (timers[id - 1]) timers[id - 1].cleared = true; },
    ...opts,
  });
  return { sync, timers };
}

test("start: 5 Pings, dann alle 60 s einer; Uhrabweichung aus der kürzesten Probe", async () => {
  const hass = fakeHass();
  const { sync, timers } = makeSync(hass);
  sync.start();
  await flush(); await flush();
  assert.equal(hass.connection.pings, 5);
  assert.equal(timers.length, 1);
  assert.equal(timers[0].ms, 60000);
  assert.equal(sync.skew, 1000);
  timers[0].fn();
  await flush();
  assert.equal(hass.connection.pings, 6);
  sync.stop();
});

test("new anchor with higher seq replaces; lower seq is ignored", async () => {
  const hass = fakeHass();
  const { sync } = makeSync(hass);
  const seen = [];
  sync.onAnchor((a) => seen.push(a.seq));
  sync.start();
  await flush();
  hass.connection.emit({ anchor: anchor(5), track_uri: "spotify:track:A" });
  hass.connection.emit({ anchor: anchor(3), track_uri: "spotify:track:A" });   // älter: ignoriert
  hass.connection.emit({ anchor: anchor(5), track_uri: "spotify:track:A" });   // gleich: ignoriert
  assert.equal(sync.anchor.seq, 5);
  hass.connection.emit({ anchor: anchor(6), track_uri: "spotify:track:A" });
  assert.equal(sync.anchor.seq, 6);
  assert.deepEqual(seen, [5, 6]);
  sync.stop();
});

test("track_uri change is accepted even with a lower seq", async () => {
  const hass = fakeHass();
  const { sync } = makeSync(hass);
  sync.start();
  await flush();
  hass.connection.emit({ anchor: anchor(9), track_uri: "spotify:track:A" });
  hass.connection.emit({ anchor: anchor(1, "spotify:track:B"), track_uri: "spotify:track:B" });
  assert.equal(sync.anchor.track_uri, "spotify:track:B");
  assert.equal(sync.anchor.seq, 1);
  sync.stop();
});

test("position: nur für den passenden Titel und erst mit bekannter Uhrabweichung", async () => {
  const hass = fakeHass();
  const { sync } = makeSync(hass);
  assert.equal(sync.position(0), null);
  sync.start();
  await flush(); await flush();
  hass.connection.emit({ anchor: anchor(2, "spotify:track:A", { playing: true, wall_ms: 6000 }), track_uri: "spotify:track:A" });
  // heard 2000 + now 5500 + skew 1000 − wall 6000
  assert.equal(sync.position(5500), 2500);
  assert.equal(sync.position(5500, "spotify:track:A"), 2500);
  assert.equal(sync.position(5500, "spotify:track:B"), null);
  sync.stop();
});

test("dynamics events and empty anchors do not break the state", async () => {
  const hass = fakeHass();
  const { sync } = makeSync(hass);
  sync.start();
  await flush();
  hass.connection.emit({ anchor: null, track_uri: "spotify:track:A" });
  assert.equal(sync.anchor, null);
  hass.connection.emit({ anchor: anchor(2), track_uri: "spotify:track:A" });
  hass.connection.emit({ dynamics: { rms: 0.3 } });
  assert.equal(sync.anchor.seq, 2);
  sync.stop();
});

test("stop() unsubscribes and stops pinging", async () => {
  const hass = fakeHass();
  const { sync, timers } = makeSync(hass);
  sync.start();
  await flush(); await flush();
  sync.stop();
  assert.equal(hass.connection.unsubbed, 1);
  assert.ok(timers[0].cleared);
  assert.equal(sync.anchor, null);
  hass.connection.emit({ anchor: anchor(7), track_uri: "spotify:track:A" });
  assert.equal(sync.anchor, null);
});

test("stop() before the subscription resolves still unsubscribes", async () => {
  const hass = fakeHass();
  const { sync } = makeSync(hass);
  sync.start();
  sync.stop();
  await flush(); await flush();
  assert.equal(hass.connection.unsubbed, 1);
});

test("start() twice does not double-subscribe", async () => {
  const hass = fakeHass();
  const { sync, timers } = makeSync(hass);
  sync.start();
  sync.start();
  await flush(); await flush();
  assert.equal(hass.connection.subs.length, 1);
  assert.equal(hass.connection.pings, 5);
  assert.equal(timers.length, 1);
  sync.stop();
  sync.start();   // nach stop() wieder möglich
  await flush();
  assert.equal(hass.connection.subs.filter((s) => s.active).length, 1);
  sync.stop();
});

test("fallback: without subscription (old integration) position is null and nothing throws", async () => {
  const hass = fakeHass({ failSubscribe: true, failPing: true });
  const { sync } = makeSync(hass);
  sync.start();
  await flush(); await flush();
  assert.equal(sync.available, false);
  assert.equal(sync.position(1234, "spotify:track:A"), null);
  sync.stop();
  // hass ohne connection (z. B. Testumgebung): ebenfalls kein Fehler
  const bare = new AnchorSync({});
  bare.start();
  assert.equal(bare.position(1), null);
  bare.stop();
});

test("refresh() re-subscribes once (after an integration reload)", async () => {
  const hass = fakeHass();
  const { sync } = makeSync(hass);
  sync.start();
  await flush();
  sync.refresh();
  await flush();
  assert.equal(hass.connection.unsubbed, 1);
  assert.equal(hass.connection.subs.filter((s) => s.active).length, 1);
  sync.stop();
});

/* ---------------------------------------------------------------- Fix-Runde 1 */

test("failed subscribe (not_loaded) is retried on the 60 s tick until it succeeds", async () => {
  const hass = fakeHass();
  const conn = hass.connection, realSub = conn.subscribeMessage;
  let attempts = 0;
  conn.subscribeMessage = (cb, msg) => {
    attempts += 1;
    return attempts === 1 ? Promise.reject(new Error("not_loaded")) : realSub(cb, msg);
  };
  const { sync, timers } = makeSync(hass);
  sync.start();
  await flush(); await flush();
  assert.equal(sync.available, false);
  assert.equal(attempts, 1);                         // die 5 Start-Pings versuchen kein neues Abo
  timers[0].fn();                                    // 60-s-Takt
  await flush();
  assert.equal(attempts, 2);
  assert.equal(sync.available, true);
  conn.emit({ anchor: anchor(3), track_uri: "spotify:track:A" });
  assert.equal(sync.anchor.seq, 3);
  timers[0].fn();                                    // läuft das Abo, kein weiterer Versuch
  await flush();
  assert.equal(attempts, 2);
  assert.equal(conn.subs.filter((s) => s.active).length, 1);
  sync.stop();
});

test("refresh() drops the old anchor: after an app restart seq 1 for the same track is accepted", async () => {
  const hass = fakeHass();
  const { sync } = makeSync(hass);
  sync.start();
  await flush();
  hass.connection.emit({ anchor: anchor(42), track_uri: "spotify:track:A" });
  assert.equal(sync.anchor.seq, 42);
  sync.refresh();
  assert.equal(sync.anchor, null);
  await flush();
  hass.connection.emit({ anchor: anchor(1), track_uri: "spotify:track:A" });   // App neu gestartet: seq wieder 1
  assert.equal(sync.anchor.seq, 1);
  sync.stop();
});

/* ---------------------------------------------------------------- Abschluss-Fix: hängender Anker */

test("seq reset, same track, newer wall_ms is accepted", async () => {
  const hass = fakeHass();
  const { sync } = makeSync(hass);
  sync.start();
  await flush(); await flush();                       // Uhrabweichung 1000
  const T = "spotify:track:A";
  hass.connection.emit({ anchor: anchor(700, T, { playing: true, heard_ms: 30000, wall_ms: 100000 }), track_uri: T });
  assert.equal(sync.anchor.seq, 700);
  // App neu gestartet: seq beginnt bei 1, Anker pausiert bei 65000, wall_ms deutlich neuer
  hass.connection.emit({ anchor: anchor(1, T, { playing: false, heard_ms: 65000, wall_ms: 140000 }), track_uri: T });
  assert.equal(sync.anchor.seq, 1);
  assert.equal(sync.position(150000, T), 65000);
  // niedrigere seq mit kaum neuerer wall_ms bleibt ein alter/doppelter Anker
  hass.connection.emit({ anchor: anchor(1, T, { playing: true, heard_ms: 1, wall_ms: 140500 }), track_uri: T });
  assert.equal(sync.anchor.heard_ms, 65000);
  sync.stop();
});

test("no anchor for 15 s triggers one refresh", async () => {
  const hass = fakeHass();
  const conn = hass.connection;
  const { sync } = makeSync(hass);
  sync.start();
  await flush(); await flush();
  conn.emit({ anchor: anchor(1), track_uri: "spotify:track:A" });   // Wiederholung beim Abo-Beginn
  conn.clock = 1000;
  conn.emit({ anchor: anchor(2), track_uri: "spotify:track:A" });   // echter neuer Anker
  for (conn.clock = 1000; conn.clock < 15900; conn.clock += 250) assert.equal(sync.check(), false);
  conn.clock = 16000;
  assert.equal(sync.check(), true);
  assert.equal(conn.unsubbed, 1);
  assert.equal(sync.anchor, null);
  await flush();
  assert.equal(conn.subs.filter((s) => s.active).length, 1);
  // gleich danach kein zweiter Versuch
  for (conn.clock = 16250; conn.clock < 30900; conn.clock += 250) assert.equal(sync.check(), false);
  assert.equal(conn.unsubbed, 1);
  // ein neuer Anker setzt die Frist zurück (das erste Ereignis des neuen Abos ist die Wiederholung)
  conn.emit({ anchor: anchor(1), track_uri: "spotify:track:A" });
  conn.emit({ anchor: anchor(2), track_uri: "spotify:track:A" });
  conn.clock = 45000;
  assert.equal(sync.check(), false);
  assert.equal(conn.unsubbed, 1);
  sync.stop();
});

test("refresh backoff is bounded", async () => {
  const hass = fakeHass();
  const conn = hass.connection;
  const { sync } = makeSync(hass);
  sync.start();
  await flush(); await flush();                       // Frist ab Abo-Beginn (clock 0)
  const at = [];
  for (conn.clock = 0; conn.clock <= 300000; conn.clock += 250) {
    if (sync.check()) at.push(conn.clock);
    await flush();
  }
  // 3 Versuche im 15-s-Abstand, danach höchstens einer je 60 s
  assert.deepEqual(at.slice(0, 3), [15000, 30000, 45000]);
  for (let i = 3; i < at.length; i++) assert.ok(at[i] - at[i - 1] >= 60000, `${at[i]} - ${at[i - 1]}`);
  assert.ok(at.length <= 3 + Math.ceil((300000 - 45000) / 60000));
  // ein Anker beendet den Rückzug: danach wieder 15 s
  conn.emit({ anchor: anchor(1), track_uri: "spotify:track:A" });   // Wiederholung des neuen Abos
  conn.emit({ anchor: anchor(2), track_uri: "spotify:track:A" });
  const t0 = conn.clock;
  conn.clock = t0 + 14750;
  assert.equal(sync.check(), false);
  conn.clock = t0 + 15000;
  assert.equal(sync.check(), true);
  sync.stop();
});

test("the replayed anchor of a new subscription does not count as a sign of life", async () => {
  const hass = fakeHass();
  const conn = hass.connection, realSub = conn.subscribeMessage;
  conn.subscribeMessage = (cb, msg) => {             // wie ws.py: sofort der zuletzt bekannte Anker
    const p = realSub(cb, msg);
    cb({ anchor: anchor(4), track_uri: "spotify:track:A" });
    return p;
  };
  const { sync } = makeSync(hass);
  sync.start();
  await flush(); await flush();
  assert.equal(sync.anchor.seq, 4);                  // übernommen …
  const at = [];
  for (conn.clock = 0; conn.clock <= 200000; conn.clock += 250) { if (sync.check()) at.push(conn.clock); await flush(); }
  assert.deepEqual(at.slice(0, 4), [15000, 30000, 45000, 105000]);   // … aber der Rückzug greift trotzdem
  sync.stop();
});
