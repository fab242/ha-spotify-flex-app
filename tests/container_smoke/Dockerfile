# CI-only image: real Debian trixie (amd64), s6-overlay, bashio, D-Bus and Avahi.
# The OwnTone/Soloist/EQ/PipeWire executables are harmless test stand-ins; production
# service launchers and their s6 dependencies are copied unchanged (except the audio
# services svc-eq, svc-pipewire and svc-wireplumber, which only idle).
# Tag instead of digest: CI-only, runs on the amd64 runner (the app itself is aarch64-only).
FROM ghcr.io/home-assistant/amd64-base-debian:trixie

RUN apt-get update \
 && apt-get install -y --no-install-recommends avahi-daemon dbus \
 && rm -rf /var/lib/apt/lists/*
COPY spotify_flex/rootfs/etc/s6-overlay/s6-rc.d/ /etc/s6-overlay/s6-rc.d/
COPY spotify_flex/rootfs/etc/avahi/flex-avahi.conf /etc/avahi/flex-avahi.conf
COPY spotify_flex/rootfs/opt/flex/wait-service-ready /opt/flex/wait-service-ready
COPY tests/container_smoke/rootfs/ /

# Use a minimal CI initialization, no network-healing, HA integration, audio or API.
# svc-flexui is intentionally excluded; the original remaining s6 graph is intact.
RUN rm -f /etc/s6-overlay/s6-rc.d/user/contents.d/svc-flexui \
 && find /etc/s6-overlay/s6-rc.d \( -name run -o -name finish \) -exec chmod +x {} + \
 && chmod +x /etc/s6-overlay/s6-rc.d/init-flex/up-script \
    /usr/local/bin/dbus-daemon /usr/local/bin/avahi-daemon \
    /usr/sbin/owntone /data/soloist/current \
 && command -v dbus-send && command -v dbus-daemon && command -v avahi-daemon \
 && command -v bashio \
 && test -e /init

ENTRYPOINT ["/init"]
