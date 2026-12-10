# Spotify Flex

Eigenständiger Spotify-Player für Home Assistant – ohne Handy, ohne Music Assistant.

* **Empfänger:** Spotify Soloist meldet sich als Spotify-Connect-Gerät „Home Flex“ an und bleibt dauerhaft verfügbar.
* **Lautsprecher:** OwnTone schickt den Ton per AirPlay 2 an deine HomePods – einzeln oder mehrere synchron, je mit eigener Lautstärke.
* **Bedienung:** eigene Seite in der Seitenleiste mit Wiedergabe, Lautsprechern, Bibliothek, Playlists (anlegen, bearbeiten, sortieren), Lieblingssongs, Alben, Künstlern, Podcasts, Suche, Warteschlange und direktem Zugriff auf jeden Endpunkt der Spotify-Web-API.

## Einrichtung

1. **Soloist-API-Schlüssel anlegen:** Spotify Soloist ist der Spotify-Connect-Empfänger der App. Den Schlüssel legst du selbst im Spotify-Entwicklerportal an und trägst ihn unter *Konfiguration* → *soloist_api_key* ein. Er steht nur in den App-Optionen, nie in Dateien oder im Protokoll.
2. **Client-ID eintragen:** Im [Spotify-Entwickler-Dashboard](https://developer.spotify.com/dashboard) deine App öffnen, die *Client ID* kopieren und hier unter *Konfiguration* eintragen. Ein Client-Secret ist nicht nötig.
3. **Redirect-URI ergänzen:** In derselben App unter *Redirect URIs* `http://127.0.0.1:8765/callback` hinzufügen und speichern.
4. App starten und **Spotify Flex** in der Seitenleiste öffnen. Die Seite führt durch:
   * **Empfänger koppeln:** In der Spotify-App das Gerät „Home Flex“ auswählen. Einmalig. Unter *System* zeigt „Jetzt prüfen“, ob Soloist angemeldet und gekoppelt ist.
   * **Bibliothek verbinden:** Mit Spotify anmelden, die Adresse der danach nicht ladenden Seite (`http://127.0.0.1:8765/callback?code=…`) kopieren und einfügen. Einmalig.
   * **Lautsprecher einschalten.**

## Einstellungsseite

Die Seite der App (Seitenleiste „Spotify Flex“) enthält nur Einstellungen und übernimmt das aktive Home-Assistant-Design:

* **Konten:** Spotify-Bibliothek anmelden oder trennen.
* **Lautsprecher:** Anzeigename, Lautstärke beim Einschalten, maximale Lautstärke, ausblenden; Geräte mit PIN (z. B. Apple TV) koppeln.
* **Lautsprecher-Gruppen** (im Reiter Lautsprecher, unter den Lautsprechern): beliebig viele Gruppen anlegen, umbenennen, Mitglieder ändern, löschen. Eine Gruppe schaltet genau ihre Lautsprecher ein und alle anderen aus.
* **Equalizer:** 6 Bänder (60 Hz, 150 Hz, 400 Hz, 1 kHz, 2,4 kHz, 15 kHz, je ±12 dB) und Voreinstellungen wie in der Spotify-App (Akustik, Bass-Booster, Klassik, Rock, Gesangs-Booster …). Punkte der Kurve ziehen (oder mit den Pfeiltasten verstellen) – die Änderung ist sofort auf allen Lautsprechern zu hören, ohne Unterbrechung. Anhebungen machen den Rest nicht leiser: Nur Spitzen, die übersteuern würden, fängt ein unhörbarer Begrenzer (Limiter) ab.
* **System:** Gerätename des Spotify-Empfängers (beim Speichern startet nur der Empfänger kurz neu), Status der Home-Assistant-Integration, gemessene Audio-Verzögerung, API-Token, Netzwerkbericht.

Abgespielt wird über die Player-Kachel bzw. die Home-Assistant-Entitäten.

## Home Assistant (Kacheln, Automationen)

Die App installiert automatisch die Integration **Spotify Flex Player** (abschaltbar über die Option *Home-Assistant-Player*). Nach dem ersten Start einmal Home Assistant neu starten. Danach erscheint sie unter *Einstellungen → Geräte & Dienste* als „Entdeckt“ und wird mit einem Klick hinzugefügt.

Sie legt an:

* `media_player.spotify_flex_player`: Wiedergabe, Lautstärke, Zufall und Wiederholen, Mediathek durchsuchen, Quelle (Gruppen und einzelne Lautsprecher) und Gruppieren über den Standard-Dialog von Home Assistant.
* je Lautsprecher einen Player, z. B. `media_player.badezimmer_spotify_flex`: ein- und ausschalten, eigene Lautstärke, zur Wiedergabe hinzufügen (*Gruppieren*).
* `select.spotify_flex_lautsprecher_gruppe`: gespeicherte Gruppe wählen oder „Aus“.

Die Integration spricht nur lokal mit der App (127.0.0.1, mit eigenem Token).

### Player-Kachel

Die Kachel **Spotify Flex Flow** steckt ab 2.0.0-b4 in der Integration und wird mit ihr geladen: Es ist weder eine Dashboard-Ressource noch ein eigener HACS-Eintrag nötig (ein früher installiertes HACS-Paket `spotify-flex-flow-card` kann entfernt werden). Alle Einstellungen gibt es im visuellen Editor der Karte. Liegen Liedtext und Ton hörbar auseinander, gibt es genau einen Feinregler: die App-Option *Versatz Ton und Anzeige (ms)* (`sync_offset_ms`) unter *Konfiguration*. Positiv = Liedtext und Punkt früher, negativ = später.

Soll die Karte kleiner erscheinen, die Kartenoption **Zoom** (`zoom`, z. B. `0.6`) nutzen statt card_mod `:host { zoom: … }`. Den card_mod-Stil verliert die Karte beim Neuaufbau zeitweise; dann wird sie groß und einspaltig. Beim Umstieg den card_mod-Zoom entfernen (auch an einem umgebenden Stapel), sonst verkleinert sich die Karte doppelt.

### Liedtext exakt (Liedtext-Analyse)

Die Analyse ist in der App eingebaut, es braucht keinen weiteren Container und keine Adresse. Eine lokale KI legt den Liedtext Wort für Wort an die gespielte Aufnahme an. Zeilenwechsel und springender Punkt sitzen dann auf etwa 1/20 s genau.

* Jeder Titel wird beim ersten Abspielen mitgehört und **nach dem Titel** analysiert (mindestens 30 s gehört). Danach ist er exakt und der Takt bekannt. Schon fertige Titel werden gar nicht erst mitgehört. In Playlists zeigt die Kachel, wie viele Titel schon exakt sind.
* **Aufwand:** Die Analyse braucht auf dem HA Yellow etwa 25 Minuten pro Titel und dafür vorübergehend etwa 2 GB Arbeitsspeicher. Wird der freie Speicher knapp (unter 1000 MB), beendet das System zuerst die Analyse, nicht die Wiedergabe. Im Leerlauf braucht die App unter 100 MB.
* **Datenschutz:** Das Gehörte liegt nur im Arbeitsspeicher und wird nach der Übergabe an die Analyse verworfen. Gespeichert werden nur Wortzeiten, kein Audio.
* Analysiert werden nur Titel aus deinen eigenen Playlists oder den Lieblingssongs (Option *Liedtext-Analyse nur für Playlist-Titel*, Standard an). Neu hinzugefügte Titel sind beim nächsten Abspielen dabei. Fremde Playlists, deren Titel Spotify nicht herausgibt, zählen nicht. Option aus = jeder gespielte Titel.
* Vorab (ohne Abspielen) geht es nicht: Spotify gibt das Audio nur während der Wiedergabe heraus, und Mitschneiden verbieten die Spotify-Regeln.
* **Reiter „Analyse“:** zeigt, was läuft und was wartet, die letzten Titel mit Messwerten und Gründen, falls ein Titel verworfen wurde. Die Analyse für einen Titel oder eine Playlist lässt sich im Reiter *System* zurücksetzen; die Titel müssen danach neu gehört werden.
* **Kein Ergebnis:** Findet keine Quelle einen Liedtext (z. B. bei Instrumentalstücken oder sehr unbekannten Titeln), wird der Titel nicht analysiert. Zeilen, bei denen Text und Gesang nicht sicher zusammenpassen, behalten die Zeiten der Quelle.
* **Eigener Liedtext:** Kennt lrclib einen Titel nicht, in der Kachel unter dem Liedtext *Liedtext eintragen* wählen (oder Dienst `spotify_flex_app.set_lyrics`) und den Text einfügen – eine Zeile pro Liedzeile, ohne Zeitstempel. Beim nächsten Abspielen, das (fast) den ganzen Titel umfasst, legt die Analyse den Text an den Gesang an; danach laufen Zeilen und Punkt mit. Leerer Text löscht den eigenen Liedtext.

### Podcasts

In der Player-Kachel (Bibliothek → Podcasts) lassen sich Podcasts suchen oder per Spotify-Link öffnen, abonnieren und das Abo beenden. In einem Podcast gibt es „Neueste Folge“, „Alles abspielen“ und „Zufällig abspielen“. Jede Folge zeigt Datum, Länge und Hörfortschritt und startet dort, wo du aufgehört hast (im Menü der Folge auch „Von vorn“ und „Folge merken“). Gemerkte Folgen stehen unter „Gespeicherte Folgen“.

### Durchsagen (TTS, Nachrichten, Radio-Links)

`spotify_flex_app.announce` spielt Ansagen oder Audio-Links synchron über die Spotify-Flex-Lautsprecher (AirPlay 2 über OwnTone). Spotify wird dafür pausiert, die Lautstärken der Lautsprecher werden danach wiederhergestellt. `spotify_flex_app.stop_announcement` bricht ab.

```yaml
action: spotify_flex_app.announce
data:
  group: Wohnzimmer            # optional: Gruppe vorher einschalten
  media:
    - media_content_id: "media-source://tts/tts.piper?message=Guten%20Morgen"
      volume: 35
    - media_content_id: "https://example.org/nachrichten.mp3"
      volume: 50
  wait: true                   # erst zurück, wenn alles gespielt ist
```

Liedtexte werden zuerst aus eigenen Einträgen und anschließend über [LRCLIB](https://lrclib.net) geladen. Wenn *Weitere Liedtext-Quellen* eingeschaltet ist (Standard), sucht die App bei fehlenden synchronen Zeilen weiter über **Netease Cloud Music**, [Better Lyrics](https://docs.betterlyrics.org/) (**TTML**, **QQ Music**, **KuGou Music**) und [SyncLRC](https://synclrc.dev/). Synchrone Texte haben Vorrang vor Klartext; bereits gefundene Texte bleiben bevorzugt, wenn weitere Anbieter nur Klartext haben. Die externe Suche erfolgt ausschließlich aus der App, nicht aus der Player-Kachel.

An die Anbieter gehen Titel, Künstler und ggf. Album/Dauer, **keine Spotify-Tokens**. Better Lyrics kann TTML bei Cache-Misses ohne API-Key mit HTTP 401 verweigern; QQ und KuGou benötigen für den dokumentierten Endpunkt keinen API-Key. SyncLRC hat ein Limit von 30 Anfragen/Minute, zusätzlich schützen Timeouts und Backoff bei HTTP 429. Alternative, EBM, Darkwave, Industrial und Synthpop sind keine eigenen Datenbanken; die Trefferquote hängt von den jeweiligen Katalogen ab. Für Remixe werden Metadaten und Länge geprüft, damit bei Unstimmigkeiten kein falscher Treffer übernommen wird. Ein Lied ohne Treffer wird 6 Stunden zwischengespeichert. Die Verzögerung zwischen Spotify und Lautsprecher misst die App selbst (Attribut `audio_latency_ms` am Player).

## Voraussetzungen und Grenzen

* Spotify Premium.
* **Music Assistant darf nicht gleichzeitig laufen.** Für AirPlay 2 belegt es dieselben Zeitports 319/320 wie diese App. Beim Start meldet das Protokoll, ob die Ports frei sind.
* HomePods im selben Netz. Falls ein HomePod nicht reagiert: in der Home-App unter *Zuhause-Einstellungen → Lautsprecher und TV* den Zugriff auf „Alle im selben Netzwerk“ stellen.
* Die Web-API läuft über deine eigene Entwickler-App. Spotify-Kontingente und Einschränkungen des Entwicklungsmodus gelten weiter.
* AirPlay hat etwa 2 Sekunden Verzögerung zwischen Tippen und Ton.
