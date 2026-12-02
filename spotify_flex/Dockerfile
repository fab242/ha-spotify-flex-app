ARG BUILD_ARCH

# =============================================================================
# Build stage: OwnTone (AirPlay 2 sender) + flex-eq auf Debian 13 (trixie)
# Dieselbe Debian-Version wie das Laufzeit-Image, damit die Bibliotheksversionen passen.
# =============================================================================
# debian:trixie-slim (Multi-Arch-Index), per Digest gepinnt
FROM docker.io/library/debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS build

ARG OWNTONE_VERSION=29.3
ARG OWNTONE_SHA256=aa0cbfc5651aa65776a8bd2112c9e0a904b2185c837900d3f6494b9ec6e8c547
ENV DEBIAN_FRONTEND=noninteractive

# Paketnamen, die sich zwischen Debian-Versionen geändert haben, mit Ausweichnamen auflösen.
RUN apt-get update \
 && pick() { for p in "$@"; do apt-cache show "$p" >/dev/null 2>&1 && { echo "$p"; return; }; done; echo "$1"; } \
 && apt-get install -y --no-install-recommends \
      build-essential pkg-config gperf bison flex curl xz-utils ca-certificates gettext autopoint \
      libconfuse-dev libcurl4-openssl-dev libsodium-dev libxml2-dev libsqlite3-dev zlib1g-dev \
      libevent-dev libjson-c-dev "$(pick libplist-2.0-dev libplist-dev)" \
      libavcodec-dev libavformat-dev libavfilter-dev libavutil-dev libswscale-dev libswresample-dev \
      libavahi-client-dev libunistring-dev uuid-dev libgcrypt20-dev libprotobuf-c-dev \
 && rm -rf /var/lib/apt/lists/*

# --- OwnTone ------------------------------------------------------------------
RUN curl -fsSL -o /tmp/owntone.tar.xz \
      "https://github.com/owntone/owntone-server/releases/download/${OWNTONE_VERSION}/owntone-${OWNTONE_VERSION}.tar.xz" \
 && echo "${OWNTONE_SHA256}  /tmp/owntone.tar.xz" | sha256sum -c - \
 && mkdir -p /src/owntone \
 && tar xf /tmp/owntone.tar.xz -C /src/owntone --strip-components=1 \
 && cd /src/owntone \
 && ./configure \
      --prefix=/usr --sysconfdir=/etc --localstatedir=/var \
      --disable-spotify --disable-lastfm --disable-mpd --disable-webinterface \
      --disable-install-user --disable-install-systemd --disable-install-conf-file \
      --without-alsa --without-pulseaudio --without-libwebsockets --with-avahi \
 && make -j"$(nproc)" \
 && make DESTDIR=/out install \
 && rm -rf /out/usr/share/doc /out/usr/share/man /out/usr/include /out/var /out/usr/lib/owntone/*.la /out/etc \
 && mkdir -p /out/usr/share/owntone/htdocs

# --- flex-eq: 6-Band-Equalizer zwischen PipeWire-Senke und OwnTone ------------------
COPY eq /src/eq
RUN mkdir -p /out/usr/bin \
 && gcc -O2 -Wall -Werror -o /out/usr/bin/flex-eq /src/eq/flexeq.c -lm

# --- Laufzeitpakete: die Debian-Pakete der gelinkten Bibliotheken ---------------------
RUN { ldd /out/usr/sbin/owntone /out/usr/bin/flex-eq; \
      find /out/usr/lib/owntone -name '*.so*' -exec ldd {} + 2>/dev/null; } \
      | awk '$3 ~ /^\// { print $3 }' | sort -u \
      | while read -r lib; do readlink -f "$lib"; done | sort -u \
      | grep -v '^/out/' \
      | xargs -r dpkg-query -S 2>/dev/null | cut -d: -f1 | sort -u \
      > /runtime-pkgs.txt \
 && cat /runtime-pkgs.txt

# =============================================================================
# Wheel-Stage: ctc-forced-aligner hat kein aarch64-Wheel und baut eine C++-Erweiterung.
# Das Laufzeit-Image hat keinen Compiler, daher hier bauen (gleiche Debian-Basis = gleiches Python 3.13).
# =============================================================================
FROM docker.io/library/debian:trixie-slim@sha256:8aa5a7bf5a1955bddbe7d74fcdd0b91ab30e74362a8b73af672b0481b35b44a0 AS wheels
ENV DEBIAN_FRONTEND=noninteractive
RUN apt-get update \
 && apt-get install -y --no-install-recommends build-essential python3-dev python3-venv python3-pip \
 && rm -rf /var/lib/apt/lists/*
COPY requirements-analysis.txt /tmp/requirements-analysis.txt
RUN python3 -m venv /tmp/wvenv \
 && /tmp/wvenv/bin/pip install --no-cache-dir wheel setuptools \
 && spec="$(grep -i '^ctc-forced-aligner==' /tmp/requirements-analysis.txt)" && test -n "$spec" \
 && /tmp/wvenv/bin/pip wheel --no-cache-dir --no-deps -w /wheels "$spec" \
 && ls /wheels

# =============================================================================
# Laufzeit: Home-Assistant-Debian-Basis (nur aarch64), Tag wie in build.yaml
# =============================================================================
FROM ghcr.io/home-assistant/aarch64-base-debian:trixie@sha256:7f87ca8f0a655be1d7dfd64b0d24e3d9a79c9489c7191086c80456595d107c7c AS base-aarch64
FROM base-${BUILD_ARCH}

ENV DEBIAN_FRONTEND=noninteractive

COPY --from=build /runtime-pkgs.txt /tmp/runtime-pkgs.txt
RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      python3 python3-venv ca-certificates avahi-daemon dbus ffmpeg jq \
      libsndfile1 libsamplerate0 espeak-ng \
      pipewire pipewire-bin wireplumber pipewire-pulse libspa-0.2-modules \
      $(cat /tmp/runtime-pkgs.txt) \
 && useradd --system --user-group --no-create-home --home-dir /var/empty --shell /usr/sbin/nologin owntone \
 && rm -f /tmp/runtime-pkgs.txt /etc/avahi/services/*.service \
 && rm -rf /var/lib/apt/lists/*

# Python-Umgebung der App mit den Analysepaketen (aiohttp, numpy, onnxruntime, ctc-forced-aligner, …).
# Pakete und Modell stehen früh, damit der Build-Zwischenspeicher bei Codeänderungen greift.
COPY requirements-analysis.txt /tmp/requirements-analysis.txt
COPY --from=wheels /wheels /tmp/wheels
RUN python3 -m venv /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir --find-links /tmp/wheels -r /tmp/requirements-analysis.txt \
 && rm -rf /tmp/wheels /tmp/requirements-analysis.txt

# Ausrichtungsmodell (MMS, ONNX) beim Bauen laden: flex/analysis/engines.py liest es aus
# $ALIGNER_MODEL_DIR/align/mms-fa.onnx, das Laufzeit-Image braucht dafür kein Netz.
# Prüfung: Mindestgröße und Testladen mit onnxruntime, sonst bricht der Build ab.
ENV ALIGNER_MODEL_DIR=/models
RUN /opt/venv/bin/python -c "from ctc_forced_aligner import MODEL_URL, ensure_onnx_model; ensure_onnx_model('/models/align/mms-fa.onnx', MODEL_URL)" \
 && test "$(stat -c %s /models/align/mms-fa.onnx)" -gt 100000000 \
 && /opt/venv/bin/python -c "import onnxruntime as o; s = o.SessionOptions(); s.graph_optimization_level = o.GraphOptimizationLevel.ORT_DISABLE_ALL; s.enable_cpu_mem_arena = False; s.enable_mem_pattern = False; s.add_session_config_entry('session.use_device_allocator_for_initializers', '1'); o.InferenceSession('/models/align/mms-fa.onnx', sess_options=s, providers=['CPUExecutionProvider']); print('Modell ladbar')"

COPY --from=build /out/ /
COPY rootfs /

RUN find /etc/s6-overlay/s6-rc.d \( -name run -o -name finish \) -exec chmod +x {} + \
 && chmod +x /etc/s6-overlay/s6-rc.d/init-flex/up-script \
 && (/usr/sbin/owntone -v || true) \
 && ! ldd /usr/sbin/owntone | grep -q 'not found' \
 && test -x /usr/bin/flex-eq \
 && pipewire --version \
 && test -x /usr/bin/wireplumber \
 && ffmpeg -hide_banner -encoders > /tmp/ffenc 2>/dev/null \
 && grep -q libmp3lame /tmp/ffenc && rm -f /tmp/ffenc \
 && /opt/venv/bin/python -c "import aiohttp, numpy, scipy, soundfile, onnxruntime, ctc_forced_aligner; print('aiohttp', aiohttp.__version__, 'numpy', numpy.__version__, 'onnxruntime', onnxruntime.__version__)"
