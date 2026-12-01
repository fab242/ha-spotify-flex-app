# Wegwerf-Probe Phase 0: baut OwnTone, flex-eq, PipeWire und die Analyse auf Debian 13 (trixie, aarch64).
# Bewusst eine einzige Stufe: es geht um Machbarkeit, Dauer und Größe, nicht um ein schlankes Image.
# Basis ohne Digest-Pin (Spike); der echte Neubau pinnt per Digest.
FROM python:3.12-slim-trixie

ARG OWNTONE_VERSION=29.3
ARG OWNTONE_SHA256=aa0cbfc5651aa65776a8bd2112c9e0a904b2185c837900d3f6494b9ec6e8c547
ENV DEBIAN_FRONTEND=noninteractive PYTHONUNBUFFERED=1

# Paketnamen, die sich zwischen Debian-Versionen geändert haben, mit Ausweichnamen auflösen.
RUN apt-get update \
 && pick() { for p in "$@"; do apt-cache show "$p" >/dev/null 2>&1 && { echo "$p"; return; }; done; echo "$1"; } \
 && apt-get install -y --no-install-recommends \
      build-essential pkg-config gperf bison flex curl xz-utils ca-certificates gettext autopoint \
      libconfuse-dev libcurl4-openssl-dev libsodium-dev libxml2-dev libsqlite3-dev zlib1g-dev \
      libevent-dev libjson-c-dev "$(pick libplist-2.0-dev libplist-dev)" \
      libavcodec-dev libavformat-dev libavfilter-dev libavutil-dev libswscale-dev libswresample-dev \
      libavahi-client-dev libunistring-dev uuid-dev libgcrypt20-dev libprotobuf-c-dev \
      ffmpeg libsndfile1 libsamplerate0 espeak-ng avahi-daemon dbus \
      pipewire pipewire-bin wireplumber pipewire-pulse libspa-0.2-modules procps \
 && rm -rf /var/lib/apt/lists/*

# --- OwnTone: gleiche Quelle, Prüfsumme und Schalter wie die bisherige App ------------------
RUN curl -fsSL -o /tmp/owntone.tar.xz \
      "https://github.com/owntone/owntone-server/releases/download/${OWNTONE_VERSION}/owntone-${OWNTONE_VERSION}.tar.xz" \
 && echo "${OWNTONE_SHA256}  /tmp/owntone.tar.xz" | sha256sum -c - \
 && mkdir -p /src/owntone && tar xf /tmp/owntone.tar.xz -C /src/owntone --strip-components=1 \
 && cd /src/owntone \
 && ./configure --prefix=/usr --sysconfdir=/etc --localstatedir=/var \
      --disable-spotify --disable-lastfm --disable-mpd --disable-webinterface \
      --disable-install-user --disable-install-systemd --disable-install-conf-file \
      --without-alsa --without-pulseaudio --without-libwebsockets --with-avahi \
 && make -j"$(nproc)" && make install \
 && cd / && rm -rf /src/owntone /tmp/owntone.tar.xz

# --- flex-eq ------------------------------------------------------------------------------
COPY vendor/flexeq.c /src/flexeq.c
RUN gcc -O2 -Wall -Werror -o /usr/bin/flex-eq /src/flexeq.c -lm

# --- Analyse: Pakete und Modell früh, damit der Build-Zwischenspeicher greift ------------------
COPY vendor/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir -r /tmp/requirements.txt
COPY vendor/aligner /probe/aligner
ENV ALIGNER_MODEL_DIR=/models
RUN cd /probe && python -c "from aligner.engines import MmsAligner; MmsAligner(); print('Textmodell geladen')"

RUN useradd --system --no-create-home --home-dir /var/empty owntone
COPY pipewire/10-flex-pipe.conf /etc/pipewire/pipewire.conf.d/10-flex-pipe.conf
COPY vendor/make_song.py soloist_fetch.py soloist_probe.py analysis_bench.py run.sh avahi.conf owntone.conf.in /probe/
RUN chmod +x /probe/run.sh
WORKDIR /probe
CMD ["/probe/run.sh"]
