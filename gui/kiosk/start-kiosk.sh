#!/bin/bash
# Launch XavierNX-LLM GUI in fullscreen portrait (600x1024) on a 7" 1024x600 HDMI touchscreen
# physically rotated 90 degrees counterclockwise (display rendered with xrandr --rotate right).
#
# Usage:
#   DISPLAY=:0 ./kiosk/start-kiosk.sh [GUI_URL]
# Example:
#   DISPLAY=:0 ./kiosk/start-kiosk.sh http://127.0.0.1:8085/?kiosk=1
set -euo pipefail

export DISPLAY="${DISPLAY:-:0}"
GUI_URL="${1:-http://127.0.0.1:8085/?kiosk=1}"

# Wait briefly for X11 display to come up
for _ in $(seq 1 20); do
    if xrandr --query >/dev/null 2>&1; then
        break
    fi
    sleep 0.5
done

# Detect first connected HDMI output (fallback to first connected output)
OUTPUT=$(xrandr --query | awk '/ connected/ && /HDMI/ {print $1; exit}')
if [ -z "$OUTPUT" ]; then
    OUTPUT=$(xrandr --query | awk '/ connected/ {print $1; exit}')
fi

if [ -n "$OUTPUT" ]; then
    # Apply 1024x600 if supported and rotate 90° CW (right -> 600x1024 portrait upright
    # when the physical panel is tilted 90° CCW)
    if xrandr --query | grep -q "1024x600"; then
        xrandr --output "$OUTPUT" --mode 1024x600 --rotate right
    else
        xrandr --output "$OUTPUT" --auto --rotate right
    fi
fi

# Align capacitive touchscreen axes for xrandr --rotate right (90° CW rendering).
# Guard against double-rotation when /etc/X11/xorg.conf.d/99-xaviernx-llm-touch-rotate-right.conf
# already sets "libinput Calibration Matrix" to a non-identity matrix.
if command -v xinput >/dev/null 2>&1; then
    while IFS= read -r tid; do
        [ -n "$tid" ] || continue
        cal=$(xinput list-props "$tid" 2>/dev/null | awk -F: '/libinput Calibration Matrix \(/ {gsub(/[[:space:]]+/, "", $2); print $2; exit}')
        if [ -z "$cal" ] || echo "$cal" | grep -qE '^1(\.0+)?,0(\.0+)?,0(\.0+)?,0(\.0+)?,1(\.0+)?,0(\.0+)?,0(\.0+)?,0(\.0+)?,1(\.0+)?$'; then
            xinput set-prop "$tid" "Coordinate Transformation Matrix" 0 1 0 -1 0 1 0 0 1 2>/dev/null || true
        fi
    done < <(xinput list --id-only | while read -r id; do
        xinput list-props "$id" 2>/dev/null | grep -qi "libinput Calibration Matrix" && echo "$id"
    done)
fi

# Show a standard mouse pointer cursor so touch behaves visibly like a mouse
if command -v xsetroot >/dev/null 2>&1; then
    xsetroot -cursor_name left_ptr 2>/dev/null || true
fi

# Disable screen blanking / DPMS for kiosk display
xset s off 2>/dev/null || true
xset -dpms 2>/dev/null || true
xset s noblank 2>/dev/null || true

# Start ultra-lightweight kiosk window manager if none is running (cursor enabled for mouse-style touch)
if command -v matchbox-window-manager >/dev/null 2>&1 && ! pgrep -x matchbox-window-manager >/dev/null 2>&1 && ! pgrep -x gnome-shell >/dev/null 2>&1 && ! pgrep -x openbox >/dev/null 2>&1; then
    matchbox-window-manager -use_titlebar no -use_cursor yes &
    sleep 0.5
fi

# Launch lightest available browser in kiosk mode
if command -v chromium-browser >/dev/null 2>&1; then
    exec chromium-browser --kiosk --noerrdialogs --disable-infobars --disable-session-crashed-bubble \
        --window-size=600,1024 --window-position=0,0 "$GUI_URL"
elif command -v chromium >/dev/null 2>&1; then
    exec chromium --kiosk --noerrdialogs --disable-infobars --disable-session-crashed-bubble \
        --window-size=600,1024 --window-position=0,0 "$GUI_URL"
elif command -v firefox >/dev/null 2>&1; then
    # Keep XInput2 touch disabled so Xorg emulates standard mouse pointer/click events for touch
    export MOZ_USE_XINPUT2=0
    export GTK_USE_PORTAL=0
    export NO_AT_BRIDGE=1
    unset DBUS_SESSION_BUS_ADDRESS || true
    PROFILE_DIR="${HOME}/.cache/xaviernx-llm-kiosk-firefox"
    mkdir -p "${PROFILE_DIR}/chrome"
    GUI_HOST_ONLY=$(printf '%s' "$GUI_URL" | sed -E 's#^[a-zA-Z0-9+.-]+://([^/:]+).*#\1#')
    NO_PROXIES="localhost, 127.0.0.1, ::1"
    if [ -n "$GUI_HOST_ONLY" ] && [ "$GUI_HOST_ONLY" != "localhost" ] && [ "$GUI_HOST_ONLY" != "127.0.0.1" ]; then
        NO_PROXIES="${NO_PROXIES}, ${GUI_HOST_ONLY}"
    fi
    cat > "${PROFILE_DIR}/user.js" <<EOF
user_pref("network.proxy.type", 1);
user_pref("network.proxy.http", "127.0.0.1");
user_pref("network.proxy.http_port", 65535);
user_pref("network.proxy.ssl", "127.0.0.1");
user_pref("network.proxy.ssl_port", 65535);
user_pref("network.proxy.share_proxy_settings", false);
user_pref("network.proxy.socks", "");
user_pref("network.proxy.socks_port", 0);
user_pref("network.proxy.failover_direct", false);
user_pref("network.proxy.no_proxies_on", "${NO_PROXIES}");
user_pref("network.proxy.allow_hijacking_localhost", false);
user_pref("network.proxy.allow_bypass", false);
EOF
    cat >> "${PROFILE_DIR}/user.js" <<'EOF'
user_pref("dom.ipc.processCount", 1);
user_pref("dom.ipc.processCount.webIsolated", 1);
user_pref("fission.autostart", false);
user_pref("gfx.webrender.software", false);
user_pref("gfx.webrender.all", true);
user_pref("layers.acceleration.disabled", false);
user_pref("webgl.disabled", true);
user_pref("media.hardware-video-decoding.enabled", false);
user_pref("browser.cache.disk.enable", false);
user_pref("browser.cache.memory.capacity", 32768);
user_pref("browser.sessionstore.resume_from_crash", false);
user_pref("browser.shell.checkDefaultBrowser", false);
user_pref("browser.tabs.warnOnClose", false);
user_pref("toolkit.telemetry.enabled", false);
user_pref("toolkit.telemetry.unified", false);
user_pref("toolkit.telemetry.archive.enabled", false);
user_pref("toolkit.telemetry.server", "data:,");
user_pref("datareporting.healthreport.uploadEnabled", false);
user_pref("datareporting.policy.dataSubmissionEnabled", false);
user_pref("app.update.enabled", false);
user_pref("app.update.auto", false);
user_pref("extensions.update.enabled", false);
user_pref("extensions.systemAddon.update.enabled", false);
user_pref("extensions.getAddons.cache.enabled", false);
user_pref("app.normandy.enabled", false);
user_pref("app.shield.optoutstudies.enabled", false);
user_pref("network.captive-portal-service.enabled", false);
user_pref("network.connectivity-service.enabled", false);
user_pref("network.trr.mode", 5);
user_pref("network.dns.disablePrefetch", true);
user_pref("network.prefetch-next", false);
user_pref("network.predictor.enabled", false);
user_pref("dom.push.enabled", false);
user_pref("dom.push.connection.enabled", false);
user_pref("services.settings.server", "https://127.0.0.1:65535/v1");
user_pref("services.settings.poll_interval", 2147483647);
user_pref("messaging-system.rsexperimentloader.enabled", false);
user_pref("browser.topsites.contile.enabled", false);
user_pref("browser.urlbar.quicksuggest.enabled", false);
user_pref("browser.safebrowsing.malware.enabled", false);
user_pref("browser.safebrowsing.phishing.enabled", false);
user_pref("browser.safebrowsing.downloads.enabled", false);
user_pref("browser.safebrowsing.downloads.remote.enabled", false);
user_pref("browser.safebrowsing.provider.mozilla.updateURL", "");
user_pref("browser.safebrowsing.provider.mozilla.gethashURL", "");
user_pref("browser.safebrowsing.provider.google4.updateURL", "");
user_pref("browser.safebrowsing.provider.google4.gethashURL", "");
user_pref("browser.region.network.url", "");
user_pref("browser.search.geoip.url", "");
user_pref("browser.search.suggest.enabled", false);
user_pref("browser.newtabpage.activity-stream.feeds.topsites", false);
user_pref("browser.newtabpage.activity-stream.feeds.section.topstories", false);
user_pref("browser.newtabpage.activity-stream.showSponsored", false);
user_pref("browser.newtabpage.activity-stream.showSponsoredTopSites", false);
user_pref("browser.newtabpage.activity-stream.telemetry", false);
user_pref("browser.ping-centre.telemetry", false);
user_pref("security.OCSP.enabled", 0);
user_pref("media.gmp-manager.url", "");
user_pref("media.gmp-provider.enabled", false);
user_pref("apz.allow_zooming", false);
user_pref("browser.aboutwelcome.enabled", false);
user_pref("trailhead.firstrun.didSeeAboutWelcome", true);
user_pref("browser.startup.homepage_override.mstone", "ignore");
user_pref("startup.homepage_welcome_url", "");
user_pref("startup.homepage_welcome_url.additional", "");
user_pref("datareporting.policy.firstRunURL", "");
user_pref("browser.uitour.enabled", false);
user_pref("browser.messaging-system.whatsNewPanel.enabled", false);
user_pref("browser.newtabpage.activity-stream.asrouter.userprefs.cfr.addons", false);
user_pref("browser.newtabpage.activity-stream.asrouter.userprefs.cfr.features", false);
user_pref("extensions.pocket.enabled", false);
user_pref("widget.use-xdg-desktop-portal.file-picker", 0);
user_pref("widget.use-xdg-desktop-portal.mime-handler", 0);
user_pref("widget.use-xdg-desktop-portal.settings", 0);
user_pref("widget.use-xdg-desktop-portal.location", 0);
user_pref("widget.use-xdg-desktop-portal.open-uri", 0);
user_pref("toolkit.legacyUserProfileCustomizations.stylesheets", true);
EOF
    cat > "${PROFILE_DIR}/chrome/userChrome.css" <<'EOF'
#notification-popup,
#appMenu-notification-popup,
.infobar,
notification-message,
panel[type="arrow"] {
  display: none !important;
  visibility: collapse !important;
}
EOF
    # Keep xinit session alive across browser self-restarts (e.g. first-run profile init)
    while true; do
        firefox --no-remote --profile "$PROFILE_DIR" --kiosk "$GUI_URL" || true
        sleep 2
        while pgrep -f "$PROFILE_DIR" >/dev/null 2>&1; do
            sleep 2
        done
    done
else
    echo "ERROR: No supported browser found (chromium-browser, chromium, or firefox)." >&2
    exit 1
fi
