"""Liedtext-Analyse in der App: Takterkennung, Wortzeiten (CTC-Forced-Alignment) und Ergebnisspeicher.

Übernommen aus dem früheren Analyse-Container (flex_lyrics_aligner, c2051ea), ohne HTTP-Server,
Hintergrund-Worker, Stimmfreistellung und Dynamik. Schwere Bibliotheken (onnxruntime, ctc_forced_aligner)
werden erst beim Anlegen von ``engines.MmsAligner`` geladen."""
