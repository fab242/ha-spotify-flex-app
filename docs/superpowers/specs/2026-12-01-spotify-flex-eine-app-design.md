# Spotify Flex – eine private App (Design)

Stand: 01.12.2026, 2. Fassung (mit Soloist) · **freigegeben am 01.12.2026 (Option 1, nur für den Umsetzungsplan); Ergänzung „komplett in HA“ vom selben Tag** · PROJEKT_ID ha-spotify-flex-app
Gelesen: ha-spotify-flex-app `c2051ea`, spotify-flex-flow-card `5eb8929`, flex-lyrics-aligner `fec67bc`; Regeln ai-project-sync `825f3ac`. Live nur lesend geprüft.

## 1. Absicht und Grund
Spotify Flex besteht heute aus App, Integration, Karte und Aligner. Das ist schwer zu pflegen und zu durchschauen. Ziel ist **eine App** mit besserer Leistung, höherer Qualität und einfacher Bedienung. Sie ist **nur für den privaten Gebrauch** und wird nicht veröffentlicht.

## 2. Ziele
- Eine App, ein Repo, eine Versionsnummer, eine Stelle zur Fehlersuche.
- Wiedergabe über **Spotify Soloist** statt go-librespot (Fabs Entscheidung vom 01.12.).
- Wortgenauer Liedtext, springender Punkt (den ganzen Titel sichtbar), Takterkennung, Live-Dynamik und Durchsage bleiben.
- Sauberer Sync mit nur einer Stelle, an der die hörbare Position berechnet wird.
- Das Analysemodell belegt im Leerlauf keinen Speicher.
- Spotify läuft komplett in HA, nichts mehr auf Unraid. Der Neubau ersetzt alte Integration `spotify_flex`, bisherige App, Aligner-App, Aligner-Container auf Unraid und separate Karte vollständig (Fabs Vorgabe vom 01.12.). Andere Unraid-Dienste bleiben unberührt.
- Fehler sind auf der App-Seite erkennbar, die Logs lesbar.
- Analyse für Titel oder Playlists zurücksetzen, mit zweiter Bestätigung.

## 3. Nicht-Ziele
- Keine Veröffentlichung, kein HACS, keine Images für andere, keine signierten Releases.
- Keine Unterstützung mehrerer Nutzer.
- Keine Stimmfreistellung (MDX/PyTorch). **Mein Vorschlag, von Fab änderbar.** Es ist ein eigener, heute standardmäßig ausgeschalteter Schritt, der den Gesang vor der Zuordnung herausfiltert. Er braucht zusätzliche Pakete, Rechenzeit und Speicher, und die Analyse war schon ohne ihn langsam. Laut Code-Kommentar gelingen rund 98 % der Zeilen ohne ihn; selbst nachgemessen habe ich das nicht, auch nicht seine Kosten auf dem Yellow.
- Keine neuen Funktionen bis zur Abnahme. **Mein Vorschlag, von Fab änderbar.** So lässt sich Neu mit Alt vergleichen, und Umbaufehler vermischen sich nicht mit neuen Wünschen. Neue Wünsche folgen danach, oder Fab benennt sie jetzt und sie kommen in den Entwurf. Der Wechsel auf Soloist ist keine neue Funktion, aber ein Umbau des Wiedergabekerns.

## 4. Anti-Ziele (dann ist es gescheitert, auch wenn es läuft)
- Es entstehen wieder mehrere Teile, die man einzeln installieren oder aktualisieren muss.
- Die Analyse stört die Wiedergabe.
- Die Morgenroutine funktioniert nicht mehr.
- Anmeldungen, eigene Liedtexte, Gruppen, Lautsprecher- oder EQ-Einstellungen gehen verloren.
- Es gibt keinen geprüften Weg zurück.

## 5. Randbedingungen
- Gerät: HA Yellow, CM4, 8 GB; dort laufen weitere Apps.
- Keine Secrets in Dateien oder Commits; `.storage` nicht direkt bearbeiten.
- Keine automatische oder stumme Hintergrundwiedergabe zum Analysieren. Analysiert wird nur beim normalen Abspielen; „Noch nicht exakte abspielen“ bleibt.
- **Korrektur zur Projektdoku vom 24.10.:** „Nur beim normalen Abspielen“ macht die Analyse nicht regelkonform. Spotifys Entwicklerregeln (III.13/14) verbieten nach meiner Lesart die Analyse von Spotify-Inhalten und das Einspeisen in KI-Modelle, auch privat. Fab hat sich in Kenntnis des Hinweises für die Analyse entschieden. Restrisiko: gesperrter Zugang. Keine Rechtsberatung.
- Das Standardmodell der Ausrichtung ist nur nicht-kommerziell lizenziert (CC-BY-NC 4.0).
- Aufgenommenes Audio wird nicht dauerhaft gespeichert, nur im Arbeitsspeicher gehalten.
- Soloist ändert am Analyse-Hinweis nichts. Laut Doku von Music Assistant ist auch die Nutzung über andere Apps nicht klar erlaubt. Der Zugang läuft über Fabs persönlichen API-Schlüssel.
- **Soloist laut Spotify-Doku:** geschlossene Software; Ausgabe nur über PipeWire oder PulseAudio; jede Version läuft nach 90 Tagen ab; Weitergabe verboten; eigener API-Schlüssel (Premium), der bei jedem Start auf der Befehlszeile übergeben wird; Anmeldung durch Koppeln im Heimnetz; WebSocket ohne Anmeldung und ohne Verschlüsselung. Eine Wiedergabe je Konto (Doku Music Assistant).
- **Bekannte Probleme (Drittberichte, nicht selbst geprüft):** spotify/soloist#15, am 01.12. offen: mit PulseAudio bleibt nach regulärem Titelende der nächste Titel stumm (HA-OS-App auf Raspberry Pi); als Umgehung wird PipeWire mit WirePlumber genannt. Nötig sei glibc ab 2.38. Der Schlüssel lässt sich nur per Befehlszeile übergeben (#24). Ein einzelner Bericht nennt Abstürze bei mehr als 8 IPv4-Adressen.

## 6. Ausgangslage (belegt)
| Punkt | Befund |
|---|---|
| RAM im Leerlauf | App ca. 72 MB, Aligner ca. 1,8 GB |
| Analysetempo (Aligner 1.5.2) | 237 s Audio, Modelllauf 1033 s (4,4-fache Titeldauer). Neuere Version nicht gemessen. |
| Aligner-Code | doppelt in zwei Repos, auseinandergelaufen |
| Position | App zieht Latenz ab → Integration setzt Zeitstempel → Karte schätzt die Uhrabweichung und korrigiert mit eigenen Reglern (`lyrics_offset`, `karaoke_delay_ms`, Zeilenvorlauf) |
| Live-Dynamik | läuft als Player-Attribute, bis zu 2 Meldungen je Sekunde |
| Logs | die letzten 150 Zeilen bestanden nur aus Avahi-Meldungen |
| Parallelbetrieb | alte Integration `spotify_flex` noch aktiv; Aligner-Container auf Unraid läuft, die App nutzt aber `127.0.0.1:8770` |

## 7. Betrachtete Wege
| Weg | Abwägung | Ergebnis |
|---|---|---|
| A: eine App ohne Audioanalyse | am schlanksten; wortgenauer Text nur mit passender Quelle, keine Takterkennung/Dynamik | nicht gewählt |
| B: öffentliche App plus private Analyse | behält Analyse, aber zwei Teile | gewählt, dann ohne Veröffentlichung |
| C: Music Assistant | wenig Eigenpflege; Liedtext, EQ, Oberfläche, Durchsage wären zu prüfen oder neu zu bauen | nicht gewählt |
| B privat, 1: **eine App mit eingebauter Analyse** | eine Installation; größerer Umbau, Basis-Image wechselt | **gewählt (Fab)** |
| B privat, 2: zwei private Apps | kleinerer Umbau, bessere Abtrennung; zwei Teile | Rückfallweg, falls Phase 0 scheitert (neue Entscheidung nötig) |

**Wiedergabekern**
| Weg | Abwägung | Ergebnis |
|---|---|---|
| go-librespot behalten, Soloist später | läuft heute mit Fabs Konto, kleinerer Umbau; inoffiziell, bei librespot gibt es Berichte über nicht abspielende neuere Konten | meine Empfehlung, nicht gewählt |
| **jetzt Soloist** | offizieller Spotify-Client; geschlossen, 90-Tage-Ablauf, PipeWire/PulseAudio, offener Fehler #15, weniger dokumentierte Startbefehle | **gewählt (Fab)** |
| beide umschaltbar | Rückfall im Betrieb; doppelte Pflege, widerspricht „verschlanken“ | verworfen |

## 8. Entwurf

### 8.1 Was „neu entwickeln“ heißt
**Neu:** Anbindung an Soloist, Positionsweg, Liedtext- und Analyseablauf, Übergabe an die Karte, Aufteilung der Karte.
**Entfällt:** go-librespot samt Build, Konfiguration und Geräte-Code-Anmeldung.
**Übernommen und nur angepasst:** `flex-eq`, Build von OwnTone, `netheal` (bis ein Test zeigt, ob Soloist es noch braucht), Web-API-Anmeldung, Durchsage, Lautsprecher/Gruppen/EQ, Textquellen, die Rechenkerne der Ausrichtung (`engines`, Zeilenlogik, `beats`).
Es wird im bestehenden Repo auf Arbeitsbranches gearbeitet, ein PR je Phase.

### 8.2 Was unverändert bleiben muss
- App-Slug `spotify_flex` (lokal `local_spotify_flex`), damit `/data` erhalten bleibt.
- Integrations-Domain `spotify_flex_app`, Entitäts-IDs und Dienstnamen. Die Morgenroutine nutzt `spotify_flex_app.announce` (Gruppe „Wohnzimmer“, `wait`, `timeout`), `spotify_flex_app.stop_announcement` und `media_player.spotify_flex_player`.
- Kartenname `spotify-flex-flow-card`, damit Dashboards weiterlaufen.
- Dateien in `/data` bleiben lesbar. Formatwechsel nur mit Übernahme, ohne die alte Datei zu zerstören.

### 8.3 Aufbau
```
Spotify Flex (eine lokale App, Debian-13-Basis)
├─ Ton:      Soloist → PipeWire/PulseAudio → flex-eq → OwnTone → HomePods
├─ Dienst (Python), getrennte Module:
│   ├─ Empfänger   (einzige Stelle, die Soloist kennt)
│   ├─ Uhr         (hörbare Position)
│   ├─ Liedtext    (Quellen, eigene Texte, Ergebnisspeicher)
│   ├─ Aufnahme    (PCM-Abgriff, Live-Dynamik, Warteschlange)
│   ├─ Durchsage, Lautsprecher, Bibliothek
│   └─ HA-Brücke   (installiert die Integration)
├─ Analyse:  Kindprozess, nur bei Bedarf
└─ Integration spotify_flex_app → liefert die Karte mit aus
```
Technisch bleibt die Integration nötig, weil der Player eine HA-Entität ist. Nach Änderungen an ihr ist ein HA-Neustart nötig; die App weist darauf hin.

### 8.4 Wiedergabekern Soloist
- **Programm:** wird zur Laufzeit von Spotifys offizieller Adresse geladen (arm64), liegt weder im Repo noch in einem weitergegebenen Image. Eine Prüfsumme habe ich auf der Download-Seite nicht gesehen.
- **90-Tage-Ablauf:** Die App prüft täglich, aktualisiert rechtzeitig und nur ohne laufende Wiedergabe. Die alte Version bleibt, bis die neue startet. Schlägt es fehl oder ist die Version abgelaufen (Exit-Code 10), kommt eine HA-Benachrichtigung.
- **API-Schlüssel:** Passwort-Option der App. Fab legt ihn selbst an und trägt ihn selbst ein; nie in Chat, Repo oder Log. Er ist in der Prozessliste sichtbar, das lässt sich derzeit nicht vermeiden.
- **Steuerung:** WebSocket nur an `127.0.0.1`. Wegen `host_network` ist das der lokale Anschluss des Yellow, den auch andere Dienste im Host-Netz erreichen.
- **Anmeldung:** einmaliges Koppeln über Spotify Connect; die Sitzung liegt in `/data`. Die Web-API-Anmeldung bleibt.
- **Ton:** In Phase 0 werden PipeWire und PulseAudio geprüft und eines gewählt; wegen #15 ist PipeWire mein Ausgangspunkt. Format zu `flex-eq` und Wirkung des zusätzlichen Puffers auf Sync und Aufnahmezuordnung werden gemessen.
- **Zeit:** Soloist liefert Positionen mit Wanduhr-Zeit, `flex-eq` markiert mit der monotonen Uhr. Die Uhr rechnet an genau einer Stelle um und verkraftet Zeitsprünge.
- **Offene Punkte, vor dem Umbau zu prüfen:**
  - Die App startet heute einen bestimmten Titel in einer Playlist, auch ab einer Position. Der dokumentierte Soloist-Befehl `play` nimmt nur eine Adresse (`uri`). Mögliche Alternative ist der Wiedergabe-Aufruf der Web API; ob er mit Fabs Zugang geht, ist ungeprüft.
  - Autoplay ist heute abgeschaltet; dafür ist keine Soloist-Option dokumentiert.
  - Bitrate und Lautstärke-Angleichung haben keine dokumentierte Startoption.
  - Koppeln im Netz des Yellow.

### 8.5 Uhr und Sync
- Nur das Modul „Uhr“ berechnet die hörbare Position: Spotify-Position minus gemessene Latenz (Messverfahren über OwnTone bleibt).
- Es liefert einen **Anker**: Titel, hörbare Position, Server-Zeitpunkt, läuft/pausiert, laufende Nummer. Neuer Anker bei Start, Pause, Spulen, Titelwechsel und regelmäßig zur Kontrolle.
- Die Integration setzt daraus `media_position` und gibt den Anker zusätzlich über ein WebSocket-Abo an die Karte.
- Die Karte misst die Uhrabweichung mit Anfrage und Antwort (Probe mit kürzester Laufzeit zählt) und rechnet vom Anker weiter. Die heutige Schätzung aus 12 Zustellzeiten entfällt.
- Ein einziger Feinregler in den App-Einstellungen gilt für Text und Punkt. Er ersetzt `lyrics_offset` und `karaoke_delay_ms`. Der feste Zeilenvorlauf bleibt als Darstellungsregel.
- Live-Dynamik läuft über dasselbe Abo, nur solange eine Karte zuhört. Die `dynamics_*`-Attribute entfallen. `beat_*` bleibt.
- Diagnose je Titel: Latenz, Zuordnung der Aufnahme gegenüber der hörbaren Position, Abweichung von den Quell-Zeilenzeiten. Damit lässt sich beim offenen Fehler „Punkt hängt Zeilen nach“ trennen, ob die Analyse falsch einrastet oder die App das Audio falsch zuordnet. Der Referenztitel steht in der Projektdoku vom 24.10.

### 8.6 Analyse
**Auslöser:** wie heute. Nach dem Titel, mindestens 30 s gehört, höchstens 15 min je Titel. Optional nur Playlist-Titel und Lieblingssongs.

**Ablauf:** Der Dienst startet einen Kindprozess und übergibt Audio und Textzeilen direkt. HTTP, Port 8770, Token, eigenes Übergabeformat und eigener Watchdog entfallen.
1. Takt bestimmen (ohne großes Modell).
2. Audio auf 16 kHz mono verkleinern, das Stereo-Original verwerfen.
3. Modell einmal über den Titel laufen lassen, Zeilen anlegen und prüfen.
4. Ergebnis schreiben. Wartet kein Auftrag, beendet sich der Prozess, und der Speicher ist frei.

**Grenzen:** ein laufender und ein wartender Auftrag. Kommt ein weiterer, wird der älteste wartende verworfen und beim nächsten Abspielen erneut aufgenommen. Der Prozess läuft mit niedriger Priorität, wird bei Speichermangel vor der Wiedergabe beendet und hat eine Zeitgrenze (Wert aus Phase 0). Absturz oder App-Neustart: Auftrag verfällt, Wiedergabe läuft weiter, die Seite zeigt den Grund.

**Folge für das Tempo:** Beim gemessenen Wert wird bei Dauerbetrieb nur etwa jeder vierte neue Titel fertig. Die App zeigt fertig, wartend, verworfen und fehlgeschlagen.

**Ergebnisspeicher:** eine versionierte Datei je Titel unter `/data/tracks`. Ein späterer Lauf ergänzt nur fehlende Zeilen. Gespeicherte Dynamik entfällt; die Live-Dynamik kommt allein aus dem Abgriff. Das erspart die heutige Zusammenführungslogik für Dynamik.

**Zurücksetzen:** wie in der Spezifikation vom 30.11. (Titel oder Playlist, zweite Bestätigung), jetzt rein lokal.

**Modell:** fest im Image, nicht in `/data`, damit es nicht in den App-Daten landet. Im Build früh eingebunden, damit der Zwischenspeicher bei Updates greifen kann.

### 8.7 Karte
- Liegt im App-Repo; die Integration stellt sie bereit und lädt sie selbst, mit Version in der Adresse.
- Aufgeteilt in überschaubare Teile (Player, Liedtext und Punkt, Bibliothek und Suche, Lautsprecher und EQ, Editor).
- Alle heutigen Funktionen bleiben.
- Die alte Dashboard-Ressource wird beim Umzug entfernt, sonst wäre die Karte doppelt registriert. Das getrennte Deployment per SSH entfällt.

### 8.8 App-Seite und Optionen
- Vorhandene Reiter bleiben. Neu ist **„Analyse“**: Zustand, aktueller Auftrag, Zähler, letzte Fehler, Diagnose je Titel, Zurücksetzen.
- Neu: `soloist_api_key` (Passwortfeld), `lyrics_analysis` (an/aus), `analysis_threads` (Standard aus Phase 0). Die Seite zeigt Soloist-Version, Restlaufzeit und Kopplungsstatus.
- Entfallen: `lyrics_aligner_url`, `lyrics_aligner_token`, `ha_integration` (immer an), `zeroconf`.
- `bitrate`, `normalisation` und `log_level` entfallen, soweit Phase 0 keinen Weg zeigt, sie bei Soloist zu setzen.

### 8.9 Weniger Ballast
- Entfallen: `release_tools`, `tests_release`, Signaturablauf, getrennte Aligner-Ordner.
- Eine Versionsquelle (`config.yaml`); die anderen Stellen werden daraus erzeugt oder geprüft.
- Kurze Doku: README, Bedienung, Änderungen, Entscheidungen, eine knappe Agenten-Datei. Vorgaben der zentralen Regeln gehen vor.
- Avahi-Meldungen abstellen oder filtern, ohne echte Fehler zu verschlucken.

## 9. Phasen, Prüfungen, Tore

**Phase 0 – Wegwerf-Test** (Live-Schritt, eigene Freigabe; Testcode bleibt auf einem Wegwerf-Branch; getrennte Test-App auf dem Yellow, außerhalb von Hörzeiten und Morgenroutine). Reihenfolge:

**0a Build:** Baut alles auf Debian 13/aarch64 (OwnTone, `flex-eq`, Audiodienst, Analyse mit Modell)? Wie lange, wie viel Platz? Vorschlag: höchstens 60 min. Die Alt-App läuft weiter; die Test-App startet noch keine Ton- und Netzwerkdienste.

**0b Soloist (wichtigstes Tor):** ganze Tonkette mit hörbarer Wiedergabe. Dafür ist die Alt-App gestoppt (Folgen siehe 10).
- Vorher legt Fab seinen API-Schlüssel an und trägt ihn selbst ein.
- Programm laden, Version prüfen, koppeln, auch nach Neustart angemeldet.
- 20 reguläre Titelwechsel hintereinander ohne stummen Titel.
- Pause, Spulen, Vor/Zurück, Lautstärke, Warteschlange.
- Bestimmten Titel in einer Playlist und ab einer Position starten.
- Positionsdaten und Verzögerung der Tonkette; Autoplay, Bitrate, Angleichung beobachten.

**0c Analyse:** mit selbst erzeugtem oder eigenem Testaudio, keine Spotify-Aufnahme.
- Analysezeit für 4 min Audio mit 2, 3 und 4 Threads; zusätzlich ein verkleinertes (int8-)Modell, mit Vergleich der Zeilenzeiten.
- Spitzenspeicher. Vorschlag: Das System behält mindestens 1,5 GB verfügbar.
- Ist der Speicher nach Prozessende wieder frei?

**Tore:** Scheitert Soloist in 0b (stumme Titel, kein Koppeln, gezielter Start nicht lösbar), wird nicht weitergebaut, sondern neu entschieden. Dasselbe gilt für Build oder Speicher (dann etwa „zwei private Apps“). Das Analysetempo wird berichtet, ist aber kein Tor.

**Phase 1 – Dienst, Soloist und Uhr** auf Debian 13. Prüfung: angepasste bestehende Tests für Ton, Netz, Anmeldung und Durchsage; Tests für Update und Ablauf von Soloist; neue Tests für den Anker bei Pause, Spulen und Titelwechsel.

**Phase 2 – Analyse einbauen.** Prüfung: übernommene Ausrichtungstests; Warteschlange voll, Absturz, Zurücksetzen.

**Phase 3 – Integration und Karte.** Prüfung: Dienste und Entitäten unverändert; Karte im Browser und in der Mobil-App.

**Phase 4 – Umzug** (siehe 10). **Phase 5 – Aufräumen.**

**Abnahme (Vorschlag):**
- RAM der App im Leerlauf unter 250 MB.
- 60 min Wiedergabe mit laufender Analyse ohne hörbare Aussetzer.
- Auf 5 Referenztiteln mit exakter Analyse, einschließlich des Fehlertitels: Zeilenwechsel höchstens 0,3 s daneben (Diagnose und Fabs Höreindruck), Punkt durchgehend sichtbar.
- Durchsage und Stoppen der Morgenroutine funktionieren.
- Keine stummen Titel nach regulärem Titelwechsel; die Funktionen der Karte zum Abspielen gehen wie bisher, Abweichungen sind von Fab ausdrücklich akzeptiert.
- Soloist-Update einmal erfolgreich geprüft und Fehlermeldung ausgelöst.
- Logs zeigen eigene Meldungen ohne Avahi-Flut.

## 10. Umzug und Rückweg
Jeder Live-Schritt braucht eine eigene Freigabe.

**Übergang:** Fab kann während des Umbaus über die offizielle Spotify-App hören. Die Alt-App läuft weiter, bis ein freigegebener Test oder der Umzug sie stoppt. **Solange sie gestoppt ist,** gibt es keinen Flex-Liedtext, keinen EQ und keine Durchsage, und **die ganze Morgenroutine läuft nicht** (Morgenansage): Das Skript startet nur, wenn `media_player.spotify_flex_player` verfügbar ist. Sie wird deshalb nicht ohne Fabs ausdrückliches Wissen über eine Routine hinweg gestoppt. Am Skript wird ohne eigenen Auftrag nichts geändert.

1. HA-Backup mit beiden Apps (Daten und Konfiguration). Alten App-Ordner sichern. **Vorher prüfen, ob sich die lokale App daraus wirklich wiederherstellen lässt**; der Weg ist noch nicht getestet.
2. Alle Dashboards nach alten Entitäten, alter Karte und `dynamics_*` durchsuchen (bisher nur Automationen und Skripte geprüft).
3. Neue Version lokal einspielen; Fab trägt den API-Schlüssel ein und koppelt Soloist; HA neu starten. Wie die Dateien auf den Yellow kommen, legt der Plan fest, nachdem der heutige Weg geprüft ist.
4. Vorhandene Analyseergebnisse einmalig aus dem laufenden Aligner holen (`/lookup`, `/tracks/<id>`) für bekannte Titel aus Playlists und Lieblingssongs. Titel außerhalb dieser Liste werden bei Bedarf neu analysiert.
5. Aligner-App **stoppen, nicht entfernen**. Abnahme durchführen.
6. Erst nach bestandener Abnahme, jeweils mit Freigabe: Aligner-App entfernen, Unraid-Container stoppen (vorher andere Nutzer ausschließen), alte Integration `spotify_flex` entfernen, alte Repos archivieren, `repository.yaml` und alten Aligner-Ordner entfernen, Projektregister in ai-project-sync anpassen.

Reihenfolge beachten: Die installierte Aligner-App stammt aus dem App-Repo. `repository.yaml` und `flex_lyrics_aligner/` bleiben auf `main` unverändert, bis sie entfernt ist. Der neue Analysecode entsteht im App-Ordner; PRs, die beides nicht anfassen, dürfen vorher mergen.

**Rückweg bis Schritt 5:** alte App (noch mit go-librespot) aus Sicherung wiederherstellen, Aligner-App starten, alte Kartenressource wieder eintragen, HA neu starten.

## 11. Risiken
| Risiko | Umgang |
|---|---|
| Debian-Build scheitert oder dauert zu lang | Phase 0 als Tor |
| Analyse zu langsam | messen; begrenzte Warteschlange; kein Versprechen auf Beschleunigung |
| Speicherspitze neben anderen Apps | messen; Analyse wird zuerst beendet |
| OwnTone verhält sich auf Debian anders | Hörtest in Phase 4, Rückweg |
| Nächster Titel bleibt stumm (#15) | 0b als Tor; PipeWire prüfen |
| Soloist kann gezielten Start oder Autoplay-Aus nicht | in 0b prüfen; Abweichung nur mit Fabs Zustimmung |
| Version läuft ab, Download oder neue Version fehlerhaft | rechtzeitiges Update, alte Version behalten, Benachrichtigung; nach Ablauf keine Wiedergabe über Flex |
| Spotify ändert oder beendet Soloist | geschlossene Software, nicht selbst reparierbar; Empfänger bleibt gekapselt |
| API-Schlüssel wird sichtbar | nur Passwortfeld, nie loggen; Prozessliste bleibt Restrisiko |
| Spotify sperrt den Zugang | bewusst akzeptiertes Restrisiko |
| Inoffizielle Textquellen fallen aus | abschaltbar; eigene Texte bleiben |

## 12. Dem Umsetzer überlassen
Interne Modulschnitte und Nachrichtenformate, Aufteilung und eventueller Build-Schritt der Karte, Intervall der Kontroll-Anker, Python- und Paketversionen auf Debian, Testaufbau, Art der Avahi-Lösung.

## 13. Meine Festlegungen zum Prüfen
Diese hat Fab nicht einzeln entschieden:
1. go-librespot wird ganz entfernt, es gibt keinen zweiten Wiedergabekern. Zurück geht es nur über die alte App-Version.
2. Gleiches Repo, Slug, Domain und Kartenname.
3. `dynamics_*`-Attribute entfallen.
4. Ein Feinregler statt zwei.
5. Optionen laut 8.8.
6. Gespeicherte Dynamik entfällt.
7. Warteschlange: ein laufender, ein wartender Auftrag.
8. Grenzwerte in Phase 0 und Abnahme.
9. Repo bleibt vorerst unverändert sichtbar; „privat stellen“ ist eine spätere, eigene Entscheidung.
10. Keine Stimmfreistellung (Abschnitt 3).
11. Keine neuen Funktionen bis zur Abnahme (Abschnitt 3).
12. Debian 13 als Basis; die Analysepakete sind darauf noch ungetestet.
13. Soloist: Laufzeit-Download, Update-Regel, Schlüssel als Passwort-Option, WebSocket nur lokal (8.4).
14. Reihenfolge und Tore in Phase 0.
