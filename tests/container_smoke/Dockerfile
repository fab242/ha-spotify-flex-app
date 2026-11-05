# CI-only image: real Alpine 3.22, s6-overlay, D-Bus and Avahi.
# The OwnTone/go-librespot/EQ executables are harmless test stand-ins; production
# service launchers and their s6 dependencies are copied unchanged.
FROM ghcr.io/home-assistant/base:3.22

RUN apk add --no-cache bash avahi dbus
COPY spotify_flex/rootfs/etc/s6-overlay/s6-rc.d/ /etc/s6-overlay/s6-rc.d/
COPY spotify_flex/rootfs/etc/avahi/flex-avahi.conf /etc/avahi/flex-avahi.conf
COPY spotify_flex/rootfs/opt/flex/wait-service-ready /opt/flex/wait-service-ready
COPY tests/container_smoke/rootfs/ /

# Use a minimal CI initialization, no network-healing, HA integration, audio or API.
# svc-flexui is intentionally excluded; the original remaining s6 graph is intact.
RUN rm -f /etc/s6-overlay/s6-rc.d/user/contents.d/svc-flexui \
 && find /etc/s6-overlay/s6-rc.d -name run -exec chmod +x {} + \
 && chmod +x /etc/s6-overlay/s6-rc.d/init-flex/up-script \
    /usr/local/bin/dbus-daemon /usr/local/bin/avahi-daemon \
    /usr/sbin/owntone /usr/bin/go-librespot \
 && command -v dbus-send && command -v dbus-daemon && command -v avahi-daemon \
 && test -e /init

ENTRYPOINT ["/init"]
