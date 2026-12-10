# Changelog

## 2.0.1

- Durchsagen: Wählt OwnTone während einer Durchsage einen gewählten Lautsprecher ab (zuletzt bei der Morgenroutine HomePod Rechts nach einem AirPlay-Pairing-Fehler), wählt die App ihn beim Start und noch einmal etwa 3 Sekunden später wieder neu, mit der Lautstärke der Durchsage. Nach der Durchsage ist wieder dieselbe Auswahl wie vorher aktiv. Bisher lief der Rest der Durchsage still auf dem verbleibenden Lautsprecher und der abgewählte blieb danach aus.

## 2.0.0

Spotify Flex ist jetzt **eine** App: Wiedergabe über Spotify Soloist, eingebaute Liedtext-Analyse, die Player-Kachel steckt in der Integration. Der frühere Container flex-lyrics-aligner, go-librespot und die einzeln installierte Karte werden nicht mehr gebraucht.

- Abgenommen auf dem HA Yellow: Leerlauf-RAM unter 100 MB, über 60 Minuten Wiedergabe mit laufender Analyse, fünf Referenztitel aus der Playlist „Sport“ exakt, Punkt und Zeilenwechsel, Durchsagen und Stopp, Soloist „Jetzt prüfen“, Protokoll ohne Avahi-Flut.
- Die ausführliche Anleitung steht in der Dokumentation (Einrichtung, Liedtext-Analyse). Die Morgenroutine wird getrennt freigegeben.
- Bekannt: Am natürlichen Ende einer Durchsage startet OwnTone neu.
- Nach dem Update Home Assistant einmal neu starten, falls die Integration oder Karte aktualisiert wurde.

## 2.0.0-b10

- Liedtext-Analyse: Beim Titelwechsel kam der neue Titel kurz mit der Position des vorigen an. Lief vorher ein längerer Titel, lag diese Position hinter dem Ende des neuen Titels. Die Analyse hielt ihn dann sofort für zu Ende gehört und verwarf ihn ohne Ergebnis (zuletzt „You May Start“ nach einem 10½-Minuten-Titel).
  - Ein neuer Titel beginnt jetzt sofort bei 0.
  - Audio mit einer Position hinter dem Titelende wird verworfen (Diagnose: `beyond_end`).
  - Ein Titel gilt erst nach mindestens 30 s Mitschnitt als zu Ende gehört.

## 2.0.0-b9

- Lautstärke: Startet die Wiedergabe aus der Spotify-App, schickt Spotify die dort gemerkte Lautstärke (oft 100 %). Die App übernimmt diesen Wert in den ersten 3 Sekunden nach dem Start nicht mehr, sondern stellt den Regler in der Spotify-App auf die echte Lautstärke. Vorher sprang die Musik dabei auf 100 %.

## 2.0.0-b8

- Karte 3.1.0: neue Kartenoption `zoom` (0,3–1,5, z. B. `zoom: 0.6`). Die Karte verkleinert sich damit selbst. Bisher ging ein card_mod-Stil `:host { zoom: … }` beim Neuaufbau der Karte zeitweise verloren: Die Karte wurde dann groß und einspaltig, und der Punkt landete beim Umbau eine Zeile daneben. Wer card_mod nur für den Zoom nutzt, stellt auf die Option um.

## 2.0.0-b7

- Liedtext-Analyse: Die Speichergrenze sinkt von 1500 auf 1000 MB freien Arbeitsspeicher. Auf dem HA Yellow wurde die Analyse mit 1500 MB oft abgebrochen (zuletzt bei 1400–1498 MB frei). Wird der Speicher wirklich knapp, beendet das System zuerst die Analyse, nicht die Wiedergabe.

## 2.0.0-b6

- Lautstärke: Die Musik wird beim ersten Verstellen in der Spotify-App nicht mehr plötzlich laut. Weicht der Regler in der Spotify-App von der wirklichen Lautstärke ab, wird nur die Änderung übernommen und der Regler danach nachgezogen.
- Soloist startet mit der zuletzt eingestellten Lautstärke (`/data/flex_volume`, sonst 50) statt mit 100.
- Regler-Abgleich: Nach dem Aktivwerden und nach Änderungen aus Home Assistant oder der Karte erhält Soloist die echte Lautstärke, damit der Regler in der Spotify-App passt.

## 2.0.0-b5

- Mitsing-Punkt sitzt auch auf verkleinerten oder vergrößerten Karten auf dem Wort (z. B. card_mod `zoom` oder `transform: scale()`). Vorher lag er bei `zoom:0.6` deutlich über und links neben dem gesungenen Wort.

## 2.0.0-b4

- Player-Kachel jetzt in der Integration enthalten (Kachel 3.0.0): Home Assistant lädt sie automatisch, eine Dashboard-Ressource ist nicht mehr nötig. Der Kartenname `spotify-flex-flow-card` bleibt.
- Liedtext, Punkt und Fortschrittsbalken laufen nach der Uhr der App (Anker über den HA-WebSocket, Uhrabgleich per Ping) statt nach geschätzten Zustellzeiten. Ohne Abo bleibt die bisherige Position aus dem Player.
- Ein Feinregler: nur noch die App-Option `sync_offset_ms`. `lyrics_offset`, `karaoke_delay_ms` und die ±-Knöpfe der Kachel entfallen; alte Einstellungen laden ohne Fehler.
- Live-Dynamik nur noch auf Anfrage über das WebSocket-Abo `spotify_flex_app/subscribe` mit `dynamics: true`; die `dynamics_*`-Attribute am Player entfallen, `beat_*` bleibt.
- Nach dem Update Home Assistant einmal neu starten.

## 2.0.0-b3

- Diagnose: Das Analyseergebnis nennt die nicht gehörten Abschnitte eines Titels (`gaps_ms`); je Titel wird gezählt, wie viel Audio aus welchem Grund nicht mitgeschnitten wurde und ab welcher Stelle die Aufnahme beginnt (`dropped_ms`, `first_recorded_ms`, dazu eine Zeile im Protokoll).
- Reiter „Analyse“: Arbeitsspeicher aufgeschlüsselt nach Hauptprozess, anonymem Speicher und Dateicache.
- Ein unvollständig analysierter Titel wird nicht mehr bei jedem Hören komplett neu analysiert, wenn die neue Aufnahme keine offene Zeile abdeckt; ein fehlender Takt wird weiterhin ermittelt.

## 2.0.0-b2

- Die Liedtext-Analyse läuft jetzt in der App selbst, als Kindprozess mit niedriger Priorität.
- Der externe Aligner und seine Optionen (Adresse und Token) entfallen; die alten Einträge werden beim nächsten Speichern der Optionen entfernt.
- Neuer Reiter „Analyse“ und `GET /api/analysis` mit Zeitdiagnose je Titel.
- Speichergrenze: Die Analyse startet nur, wenn mindestens 1500 MB frei sind.

## 2.0.0-b1.3

- Log: Die Meldung „not fitting in legacy unicast packet“ stammt aus Soloists eigenem mDNS-Teil und wird jetzt auch in dessen Ausgabe gefiltert.

## 2.0.0-b1.2

- Neue Option „Ausführliches Soloist-Log“ (`soloist_verbose`, Standard aus) zur Fehlersuche.
- Avahi-Filter erkennt auch abgeschnittene „not fitting in legacy unicast packet“-Zeilen.

## 2.0.0-b1.1

- Diagnose: Die App zeigt unter `/api/debug/soloist` (nur über die App-Seite) die letzten 20 Nachrichten von Soloist, um Titel- und Positionsdaten mit echten Ereignissen abzugleichen.
- Log: Die Avahi-Meldung „not fitting in legacy unicast packet“ wird ebenfalls ausgefiltert.

## 2.0.0-b1

- Neuer Spotify-Empfänger: Spotify Soloist statt go-librespot. Der API-Schlüssel wird unter *Konfiguration* eingetragen; Soloist wird beim Start geladen, rechtzeitig vor Ablauf (etwa 90 Tage) erneuert und erst nach der Wiedergabe umgeschaltet.
- Neue Basis: Debian 13 (trixie) mit s6-overlay, PipeWire und flex-eq.
- Eine Uhr: Wiedergabeposition, Liedtext und Ton laufen nach derselben Zeitbasis.
- Neue Optionen für Soloist, Liedtext-Analyse und Feinregler; nicht mehr benötigte Empfänger-Optionen entfallen.
- Avahi-Meldungen werden gefiltert, das Protokoll hat ein einheitliches Format.
- Hinweis: Die Liedtext-Analyse (exakte Wortzeiten, Takt, Dynamik) kommt erst in einer späteren Version wieder.

## 1.18.0 (vorbereitet, nicht veröffentlicht)

- Liedtext-Analyse zurücksetzen: Bereich „Liedtext-Analyse" auf dem Reiter „System" der Einstellungsseite. Der laufende Titel oder eine ganze Playlist lässt sich zurücksetzen, mit Vorschau und zweiter Nachfrage („Ja, zurücksetzen", Bestätigung 60 s gültig). Schnittstellen: `GET /api/lyrics/reset/targets`, `POST /api/lyrics/reset`. Voraussetzung: flex-lyrics-aligner ab 1.6.0 (`POST /reset`). Gelöscht werden Wortzeiten, Takt und Dynamik; die Titel müssen danach neu gehört werden.

## 1.17.6

- Spotify Connect: `disable_autoplay: true` in der bei jedem App-Start erzeugten go-librespot-Konfiguration unterbindet automatische Empfehlungstitel nach Playlist-/Album-Ende; Playlist- und Titel-Wiederholung bleiben separat steuerbar. Der Receiver-Konfigurationswert bleibt bei Einstellungsänderungen erhalten.
- Musikdynamik: 44,1-kHz-Stereo-PCM in etwa 500-ms-Stücken an flex-lyrics-aligner ab 1.5.0; Abfrage validierter 100-ms-Dynamikframes zur hörbaren Position über `GET /tracks/{id}/dynamics`. Fehlende oder veraltete Messungen werden als ungültig gemeldet.
- App/WebSocket/HA-Integration: `player.track.dynamics` und `dynamics`-Push; am Player `dynamics_valid`, `dynamics_track_id`, `dynamics_frame_ms`, `dynamics_bass_energy`, `dynamics_energy` und `dynamics_onset_strength`, ohne Recorder-Verlauf. Keine automatische Ringsteuerung.
- PCM-Übertragung: kürzere Pakete, Überlappung von 10 ms und Rückstauverhalten, das alte Audioframes zugunsten aktueller verwirft; Lyrics-/Playlist-Filter bleiben erhalten.
- Voraussetzung für Dynamikdaten: laufender flex-lyrics-aligner >= 1.5.0; ohne passenden Dienst bleiben Dynamikwerte ungültig. Nach Aktualisierung der mitgelieferten HA-Integration kann ein HA-Neustart zum Laden des Python-Codes erforderlich sein.
- Qualitätssicherung: Regressionstests für Lyrics/PCM, go-librespot-Autoplay und HA-Dynamik sowie JavaScript-Syntaxprüfung im kombinierten PR-Workflow. Echte Spotify-/AirPlay- und HA-Laufzeittests erst nach gesonderter Freigabe.

## 1.17.5

- Abspielen: Antwortet der Spotify-Connect-Empfänger gar nicht, kommt nach 3 s eine klare Meldung statt nach 10 s „Empfänger nicht erreichbar (TimeoutError)“.
- Abspielen: Der Empfänger hat 15 s Zeit, den Spotify-Kontext zu laden (vorher 10 s). Hängt die Spotify-Verbindung, lautet die Meldung „Spotify-Verbindung antwortet gerade nicht – bitte erneut versuchen“.
- Netzwerk-Ausweich-IPs: Ein gesetzter Ausweich-Server bleibt, solange er antwortet, und wird erst nach zwei Fehlprüfungen in Folge gewechselt (kein Hin- und Herspringen mehr alle 30 Minuten).
- Netzwerk-Ausweich-IPs: Geprüft wird mit einer echten HTTPS-Anfrage statt nur dem Verbindungsaufbau; langsame Server (über 2 s) gelten als nicht erreichbar, unter mehreren Ausweich-Servern wird der schnellste gewählt.
- Ist gar kein Spotify-Server erreichbar (Netz weg), bleiben die bisherigen Ausweich-IPs unverändert.

## 1.17.4

- Takt je Titel aus dem Analyse-Container (ab flex-lyrics-aligner 1.5.0): Tempo, Taktstart und Vertrauen als Player-Attribute `beat_bpm`, `beat_offset_ms`, `beat_confidence` (nicht im Recorder). Taktstart in Titelposition, passend zu `media_position`.
- Titel ohne Liedtext (aus eigenen Playlists) füttern nur noch die Takterkennung; ältere Container lehnen das ab, dann bleibt alles wie bisher.
- Die mitgelieferte Integration ändert sich: nach dem App-Update ist ein Home-Assistant-Neustart nötig, damit die neuen Attribute erscheinen.

## 1.17.3

- Zusätzliche automatische Liedtext-Fallbacks: Better Lyrics (TTML, QQ, KuGou) und SyncLRC, insbesondere für Titel ohne Treffer in LRCLIB/Netease.
- Korrekte Priorität eigener und synchronisierter Texte; keine Änderungen an der lokalen Wortanalyse.
- Dokumentierte API-Endpunkte mit kurzen Timeouts, Schutz vor 429/401, SyncLRC-Anfragelimit und vorsichtigem Metadaten-/Dauerabgleich.
- Ohne API-Key ist Better-Lyrics-TTML bei nicht gecachten Titeln eventuell nicht verfügbar.

## 1.17.2

- Manuell eingegebene Liedtexte ohne Zeitstempel bleiben während der Grobausrichtung als Klartext sichtbar; erst eine abgeschlossene, ausreichend sichere Analyse aktiviert Karaoke-Zeitmarken.
- Unzuverlässige fertige Analysen werden nicht mehr als schnell durchlaufende, künstlich getaktete Liedzeilen dargestellt.

## 1.0.0
- Erste Version: go-librespot-Empfänger (Geräte-Code-Login), OwnTone-AirPlay-Ausgabe, Oberfläche mit Bibliothek, Playlists, Suche, Warteschlange, Lautsprechern und API-Konsole.

## 1.0.1
- Basis auf das offizielle Home-Assistant-Image (Alpine 3.22) umgestellt; das linuxserver-Image gibt es für ARM nicht mehr.
- OwnTone 29.3 und go-librespot v0.9.1 werden beim Installieren selbst kompiliert.
- Avahi veröffentlicht keine eigenen Hostnamen (kein Konflikt mit homeassistant.local).

## 1.0.2
- OwnTone: fehlendes htdocs-Verzeichnis ergänzt (Absturz beim Start behoben).
- Avahi: keine SSH-Dienste mehr veröffentlichen.

## 1.0.3
- Anmeldecode wird sofort angezeigt (go-librespot beantwortet /status erst nach dem Login).

## 1.0.4
- Netzwerk-Umgehung: nicht erreichbare Spotify-Server (z. B. gew4-spclient) werden automatisch auf eine funktionierende Spotify-IP umgeleitet; Prüfung beim Start und alle 30 Minuten.
- Verständliche Meldung, wenn ein HomePod die Verbindung ablehnt.

## 1.0.5
- Netzwerk-Umgehung leitet keine Spotify-Zugangspunkte (ap-*) mehr um – die haben ein eigenes Protokoll.

## 1.0.6

- HomePods mit HomePod-Software 27 lehnten die Verbindung mit „403 Forbidden“ ab: OwnTone meldet sich jetzt mit einem AirPlay-User-Agent (owntone #2042).

## 1.0.7

- Startprüfung, ob die AirPlay-2-Zeitports 319/320 frei sind (Music Assistant belegt sie ggf.).
- OwnTone protokolliert Warnungen; klarere Meldung, wenn ein Lautsprecher nicht verbindet (PIN, z. B. Apple TV).

## 1.1.0

- Lautsprecher-Gruppen: speichern, mit einem Tipp aktivieren, umbenennen, aktualisieren, löschen. Dazu ein Knopf „alle aus“.
- Neue Home-Assistant-Integration „Spotify Flex Player“ wird von der App mitgebracht und automatisch entdeckt: Player-Entität (Mediathek, Quelle/Gruppen, Gruppieren), eine Player-Entität je Lautsprecher und eine Auswahl für Gruppen.
- Direkter Zugriff von Home Assistant nur noch mit API-Token.

## 1.2.0

- Neue Player-Kachel `custom:spotify-flex-flow-card` im Aufbau von HOMEii Flow (helles Neumorph, ohne Logo/Farbverlauf, kein Ladeflackern): Cover mit Vorschau des nächsten Titels, Liedtext links (synchron, AirPlay-Verzögerung einstellbar), Mediathek mit Suche, Warteschlange, Lieblingssong, Sleep-Timer, Lautsprecher und Gruppen.
- Integration: Dienste `search`, `queue`, `add_to_queue`, `like`, `sleep_timer` (mit Antwort); die Kachel wird unter `/spotify_flex_app/spotify-flex-flow-card.js` bereitgestellt.

## 1.2.1

- Player-Kachel: eigener Knopf „Lautsprecher / Gruppe“, pro Box „Nur hier“, Schatten wie die übrigen Kacheln; Lautsprecher werden direkt über den Player gefunden.

## 1.2.2

- Player-Kachel: Lautsprecher-Anzeige oben links entfernt (Auswahl über den Lautsprecher-Knopf).

## 1.3.0

- Liedtext mit springendem Punkt: landet auf jedem Wort, wenn es gesungen wird (Wortzeiten aus erweitertem LRC, sonst nach Silben geschätzt); gesungene Wörter werden dunkel.
- Genauere Synchronisierung: Uhrabweichung zwischen Browser und Home Assistant wird ausgeglichen; Knopf „Takt“ misst den Versatz, wenn man beim Zeilenanfang tippt.

## 1.4.0

- Liedtext synchron zum hörbaren Ton: Die App meldet OwnTone über die Metadaten-Pipe die Spotify-Position und misst daraus die tatsächliche Verzögerung (Pipe, OwnTone-Puffer, AirPlay). Player-Position in Home Assistant = was gerade zu hören ist (auf Millisekunden, mit Messzeitpunkt).
- Knopf „Takt“ entfernt; −/+ nur noch zur Feinkorrektur (0,1 s).

## 1.4.1

- Künstler öffnen: „Spotify: Invalid limit“ behoben – Spotify liefert dort seit Februar 2026 höchstens 10 Alben pro Abruf (weitere über „Mehr laden“).

## 1.5.0

- Player: im Reiter „Playlists“ öffentliche Playlists suchen, abspielen, öffnen und über ⋮ → „Zu meinen Playlists“ speichern.
- Gespeicherte Titel/Playlists erscheinen sofort in der Bibliothek (Cache wird geleert).

## 1.5.1

- Suche akzeptiert Spotify-Links/URIs („Teilen → Link kopieren“): damit lassen sich auch Spotify-eigene Playlists wie „This Is …“ abspielen, die die Web-API seit Ende 2024 nicht mehr herausgibt.

## 1.5.2

- Liedtext nach Liedwechsel: lrclib meldet neue Titel beim ersten Abruf oft als „nicht gefunden“ – die Kachel fragt jetzt nach 6 und 20 s erneut nach (zeigt „Liedtext wird gesucht …“) und bricht hängende Abrufe nach 15 s ab.

## 1.6.0

- App-Seite ist jetzt eine reine Einstellungsseite im Design des aktiven Home-Assistant-Themes (hell/dunkel, Farben, Karten): Konten, Lautsprecher, Gruppen, System. Player und Bibliothek gibt es nur noch in der Kachel.
- Lautsprecher konfigurieren: Anzeigename, Lautstärke beim Einschalten, maximale Lautstärke, ausblenden, Koppeln per PIN (z. B. Apple TV).
- Gruppen anlegen, umbenennen, Mitglieder ändern, löschen (beliebig viele).
- Integration: Namensänderungen benennen auch das Gerät in Home Assistant um.

## 1.6.1

- Einstellungsseite: Gestaltung und Programm werden nach einem Update nicht mehr aus dem Browser-Zwischenspeicher geladen (Seite blieb sonst leer im alten Design).

## 1.6.2

- Einstellungsseite: Lautsprecher-Gruppen stehen jetzt im Reiter „Lautsprecher“ unter den Lautsprechern; der eigene Reiter „Gruppen“ entfällt.

## 1.6.3

- Einstellungsseite, Reiter „System“: Gerätename, Klangqualität und Lautstärke-Normalisierung direkt einstellbar. Die Werte bleiben die App-Optionen (auch unter Konfiguration sichtbar); beim Speichern startet nur der Spotify-Empfänger kurz neu, nicht die ganze App.

## 1.6.4

- Klangqualität: Wert wird im Format der App-Optionen gespeichert (Text statt Zahl).

## 1.6.5

- Klangqualität: Auswahlliste im HA-Design (vorher heller Hintergrund mit heller Schrift im dunklen Design).

## 1.7.0

- Neu: **Equalizer** (Reiter „Equalizer“ der Einstellungsseite) mit 6 Bändern (60 Hz – 15 kHz, ±12 dB) und 22 Voreinstellungen wie in der Spotify-App. Kurve mit der Maus/dem Finger ziehen oder Voreinstellung wählen – Änderungen wirken sofort und ohne Unterbrechung auf allen Lautsprechern.
- Audio läuft dafür durch den neuen Dienst `flex-eq` (go-librespot → Equalizer → OwnTone). Automatischer Headroom und weicher Limiter verhindern Übersteuern bei Anhebungen.

## 1.7.1

- Player-Kachel: neuer Button **Equalizer** (Regler-Symbol, grün wenn an) – Kurve ziehen, Voreinstellungen wählen, ein/aus; wirkt sofort.
- Integration: neuer Dienst `spotify_flex_app.equalizer` (abfragen oder einstellen, z. B. in Automationen). Nach dem Update Home Assistant einmal neu starten.

## 1.7.2

- Equalizer: Anhebungen (z. B. Bass-Booster) machen Stimmen und Mitten nicht mehr leiser. Statt die ganze Lautstärke um bis zu 5 dB abzusenken, fängt jetzt ein Look-ahead-Limiter (5,8 ms) nur die Spitzen ab, die übersteuern würden.

## 1.7.3

- Liedtext: flüssiger Zeilenwechsel – die Zeilen rollen weich weiter (eigene Ease-Animation statt Sprung), die aktuelle Zeile wird sanft hervorgehoben (kein Fettschrift-Sprung mehr), der Zeilenwechsel wird im Bildtakt statt alle 250 ms erkannt, und der springende Punkt hüpft am Zeilenende im Bogen zum ersten Wort der nächsten Zeile.

## 1.7.4

- Player-Kachel: in Playlists, Alben usw. neben „Alles abspielen“ jetzt auch **„Zufällig abspielen“** (startet mit einem zufälligen Titel, Zufallswiedergabe an). „Alles abspielen“ spielt in Reihenfolge.

## 1.7.5

- Player-Kachel: Hintergrund färbt sich passend zum Cover des laufenden Titels (zarter Farbton der prägenden Cover-Farbe, weicher Übergang beim Titelwechsel; Neumorph-Schatten passen sich an). Ohne Cover bleibt er weiß, bei schwarz-weißen Covern hellgrau.

## 1.7.6

- Player-Kachel: Hintergrund als **Farbverlauf aus den Cover-Farben** (bis zu drei prägende Farbtöne, bündig über die ganze Kachel, weiches Überblenden beim Titelwechsel). Knöpfe und Regler sind leicht durchscheinend, damit der Verlauf sichtbar bleibt. Ohne Cover weiß.

## 1.7.7

- Player-Kachel: Hintergrund ist jetzt – wie bei HOMEii – das **weichgezeichnete Cover selbst** statt eines berechneten Verlaufs; die Farben stimmen dadurch genau mit dem Cover überein. Ein heller Schleier (stärker bei dunklen Covern) hält Schrift und Neumorph-Look lesbar.

## 1.7.8

- Player-Kachel: Cover-Hintergrund kräftiger (stärkere Sättigung, dünnerer heller Schleier; nur sehr dunkle Cover werden stärker aufgehellt).

## 1.7.9

- Player-Kachel: Cover-Hintergrund deutlich kräftiger (kaum noch Aufhellung). Bei dunklen Covern wird der Hintergrund dunkel und Schrift/Symbole schalten automatisch auf Hell.

## 1.8.0

- Player-Kachel: ohne Cover – oder bei einfarbigen Platzhalter-Bildern – bleibt der Hintergrund weiß.
- Enthält die Kachel-Neuerungen aus 1.7.3–1.7.9 (flüssiger Liedtext, Zufällig abspielen, Cover-Hintergrund).

## 1.8.1

- Player-Kachel: Akzentfarbe (aktive Knöpfe, Fortschritts- und Lautstärkebalken, Mitsing-Punkt, Equalizer) passt sich dem Cover an – kräftigster Cover-Farbton, hell auf dunklem und dunkel auf hellem Hintergrund. Ohne Cover bleibt sie grün.
- Neumorph-Schatten ohne Cover wieder korrekt.

## 1.8.2

- Player-Kachel: bessere Lesbarkeit. Mittelhelle Cover-Hintergründe werden leicht aufgehellt (dunkle Schrift) bzw. abgedunkelt (helle Schrift), statt im unlesbaren Mittelbereich zu landen. Fenster (Equalizer, Mediathek, Warteschlange, Lautsprecher, Timer), Menüs und Meldungen haben immer eine helle, leicht in Cover-Farbe getönte Fläche mit dunkler Schrift.

## 1.8.3

- Player-Kachel: vertieftes Neumorph-Design (Mulde innen, feine helle Kante außen, 28 px Rundung) passend zu den übrigen Dashboard-Kacheln; die Innenschatten richten sich nach der Cover-Farbe.

## 1.8.4

- Player-Kachel: Vertiefung auch auf farbigem Cover-Hintergrund sichtbar (kräftigere neutrale Innenschatten mit scharfer Innenkante).

## 1.8.5

- Player-Kachel 2.0.0: visueller Editor („Spotify Flex Flow-Karte anpassen“) mit Breite/Ausrichtung, Hintergrund, Farbstärke, Akzentfarbe, Kachel-Optik, Liedtext-Optionen, Cover-Flow und Knopfauswahl.

## 1.9.0

- Neu: **Durchsagen** – Dienst `spotify_flex_app.announce` spielt TTS, Nachrichten oder andere Audio-Links synchron über die Spotify-Flex-Lautsprecher (Spotify wird pausiert, Lautstärken danach wiederhergestellt); `spotify_flex_app.stop_announcement` bricht ab. Ersatz für Music Assistant in Routinen.
- Die Player-Kachel ist jetzt ein eigenes HACS-Paket (fab242/spotify-flex-flow-card) und nicht mehr in der App enthalten.
- Nach dem Update Home Assistant einmal neu starten.

## 1.10.0
- Podcasts: Folgen kommen mit Erscheinungsdatum, Länge und Hörfortschritt („noch 12 Min.“, „angehört“).
- Weiterhören: Folgen starten an der Stelle, an der du aufgehört hast (`media_content_id` mit `;t=<ms>`), auf Wunsch auch von vorn.
- Neuer Dienst `spotify_flex_app.browse`: Bibliothek mit Untertiteln, z. B. für die Player-Kachel (ab Spotify Flex Flow 2.2.0).

## 1.10.1
- Durchsagen robuster: Jeder Link wird erst heruntergeladen und bei Bedarf mit ffmpeg in eine saubere MP3 umgewandelt (TTS-Streams aus Home Assistant kamen als WAV ohne gültige Länge an und brachten OwnTone zum Absturz – die Tagesschau der Morgenroutine fiel dadurch aus).
- Stürzt OwnTone während einer Durchsage trotzdem ab, wartet die App auf den Neustart, schaltet die Gruppe wieder ein und spielt den Eintrag erneut.

## 1.10.2
- Installation von 1.10.1 schlug fehl (Prüfung auf den MP3-Encoder im Bauvorgang brach mit SIGPIPE ab). Behoben.

## 1.10.3
- Durchsagen ohne Pause zwischen den Teilen: Alle Einträge werden gleich zu Beginn parallel vorbereitet; Einträge mit gleicher Lautstärke laufen direkt hintereinander aus einer Warteschlange (z. B. Begrüßung → Tagesschau).

## 1.11.0
- Liedtext-Analyse: Zusammen mit dem Container [flex-lyrics-aligner](https://github.com/fab242/flex-lyrics-aligner) (z. B. auf Unraid) sitzen Zeilenwechsel und springender Punkt wortgenau auf dem Gesang. Die App zweigt dafür beim Abspielen das Audio ab (flex-eq, nicht-blockierend), ordnet es exakt der Titelposition zu – inklusive der Pipe zu OwnTone – und schickt es stückweise an den Container. Gespeichert werden dort nur Wortzeiten.
- Jeder Titel wird beim ersten Abspielen automatisch analysiert; danach dauerhaft exakt. Option *Liedtext-Analyse (Adresse)*.
- Neue Dienste `spotify_flex_app.lyrics` (Liedtext samt Wortzeiten) und `spotify_flex_app.lyrics_coverage` (wie viele Titel einer Liste schon exakt sind).

## 1.11.1
- Liedtext-Analyse nicht erreichbar: Playlists zeigen dann keine Abdeckung statt „0 von N Titeln“.

## 1.12.0
- Neuer Dienst `spotify_flex_app.lyrics_play_pending`: spielt aus einer Playlist oder einem Album nur die Titel, deren Liedtext noch nicht exakt analysiert ist (max. 100 auf einmal). Titel ohne synchronen Liedtext werden dauerhaft gemerkt und nicht mitgezählt.
- Statusabfrage der Liedtext-Analyse (`/api/lyrics/health`) zur Fehlersuche.

## 1.13.0
- Liedtext-Analyse nur noch für Titel aus den eigenen Playlists (neue Option *Liedtext-Analyse nur für Playlist-Titel*, Standard an). Die Titelliste wird alle 30 Minuten über die `snapshot_id` abgeglichen (unveränderte Playlists werden nicht neu gelesen) und in `/data/lyrics_playlists.json` gespeichert. Ein gerade hinzugefügter Titel ist beim nächsten Abspielen dabei.
- „Noch nicht exakte abspielen“ zählt nur Titel, die auch analysiert werden.

## 1.13.1
- Liedtext-Analyse: Lieblingssongs zählen wie eine Playlist (Abgleich über Anzahl und zuletzt hinzugefügten Titel).

## 1.14.0
- Mehr Liedtexte: Findet lrclib.net nichts, sucht die App zusätzlich bei Netease Cloud Music (neue Option *Weitere Liedtext-Quellen*, Standard an). Treffer zählen nur bei passendem Titel, Künstler und Länge (±8 s); Mitwirkenden-Zeilen („作词 : …“) werden entfernt.
- lrclib-Suche robuster: zweiter Versuch mit bereinigtem Titel (ohne „- Remastered 2011“, „(feat. …)“, „- Radio Edit“ …), Suche auch über alle Künstler; Suchtreffer in falscher Länge (andere Fassung) werden verworfen.
- Ein synchroner Text schlägt einen reinen Klartext, auch wenn er aus der zweiten Quelle kommt.
- Titel ohne Liedtext werden 6 Stunden lang nicht erneut gesucht. Die dauerhafte Liste „ohne Liedtext“ der Liedtext-Analyse beginnt neu (`/data/lyrics_none_v2.json`), damit bisherige Fehlschläge mit den neuen Quellen noch einmal versucht werden.

## 1.15.0
- Eigener Liedtext für Titel, die keine Quelle kennt: neuer Dienst `spotify_flex_app.set_lyrics` (und Knopf in der Kachel ab 2.5.0). Gespeichert in `/data/lyrics_custom/<Titel-ID>.txt`; eigener Text geht vor lrclib. Ohne Zeitstempel legt die Liedtext-Analyse (Container ≥ 1.2.0) den Text nach dem ersten ganzen Durchlauf an den Gesang an.

## 1.16.0
- Liedtext „exakt“ nur noch, wenn mindestens die Hälfte der Zeilen wirklich auf dem Gesang liegt. Sonst meldet die App `analysis: unsure`, die Kachel zeigt die Feinkorrektur, und „Noch nicht exakte abspielen“ nimmt den Titel wieder mit.
- Hat der Analyse-Container (≥ 1.3.0) die lrclib-Zeiten verworfen (andere Fassung, z. B. Remix), nimmt die App seine Zeilenzeiten statt der von lrclib.

## 1.16.1
- Eigenen Liedtext geändert, während der Titel läuft: Die laufende Analyse mit dem alten Text wird abgebrochen; beim nächsten vollständigen Abspielen wird der neue Text angelegt.

## 1.17.0
- Fehlersuche Liedtext-Analyse: Die App hält je Titel fest, wie das abgezweigte Audio zeitlich zugeordnet wurde (im Vergleich zur Spotify-Position und zur hörbaren Position). Abrufbar unter `/api/lyrics/track/<id>` als `app_mapping`.
