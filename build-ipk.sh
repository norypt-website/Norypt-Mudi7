#!/usr/bin/env bash
# Build norypt-ghost_VERSION-Script-BUILDMETHOD.ipk without the OpenWrt SDK.
# ("Script" marks the build path, alongside the SDK workflow's -SDK- assets.)
# Usage: ./build-ipk.sh
# BUILD_METHOD env var controls the suffix: Local (default) | CI | Release
set -e

PKG_NAME=norypt-ghost
PKG_VERSION=1.1.1
BUILD_METHOD="${BUILD_METHOD:-Local}"
ARCH=aarch64_cortex-a53

REPO="$(cd "$(dirname "$0")" && pwd)"
BUILD_DIR="${REPO}/build"
STAGING="${BUILD_DIR}/staging"
CONTROL_DIR="${BUILD_DIR}/control"
OUTPUT="${REPO}/${PKG_NAME}_${PKG_VERSION}-Script-${BUILD_METHOD}.ipk"

# ── Preflight ─────────────────────────────────────────────────────────────────

for _tool in ar tar install file; do
    command -v "$_tool" >/dev/null || { echo "ERROR: '$_tool' not found"; exit 1; }
done

# The touch daemon is a build artifact, never committed — build it on demand
# from src/ so the shipped binary can never drift from the source. The daemon
# is multi-file, so rebuild whenever ANY src/ source or header is newer than
# the binary, not just the top-level norypt-ghost-touch.c.
TOUCH_BIN="$REPO/files/usr/bin/norypt-ghost-touch"
_touch_stale=0
[ -f "$TOUCH_BIN" ] || _touch_stale=1
if [ "$_touch_stale" = 0 ] && [ -n "$(find "$REPO/src" -name '*.c' -o -name '*.h' -newer "$TOUCH_BIN" 2>/dev/null)" ]; then
    _touch_stale=1
fi
if [ "$_touch_stale" = 1 ]; then
    echo "==> Touch daemon missing or out of date — building from src/"
    "$REPO/tools/build-touch.sh"
fi

# An unstripped binary ships ~290 KB of debug symbols to the router for nothing.
if file "$TOUCH_BIN" | grep -q 'not stripped'; then
    echo "ERROR: $TOUCH_BIN is unstripped — rebuild with 'gcc -s' or run aarch64 strip on it"
    exit 1
fi

echo "==> Building $(basename "$OUTPUT")"

rm -rf "$BUILD_DIR"
mkdir -p "$STAGING" "$CONTROL_DIR"

# ── Stage files ───────────────────────────────────────────────────────────────

install -d "$STAGING/lib/norypt-ghost"
install -m 0644 "$REPO/files/lib/norypt-ghost/functions.sh"         "$STAGING/lib/norypt-ghost/functions.sh"
install -m 0644 "$REPO/files/lib/norypt-ghost/imei_generate.lua"    "$STAGING/lib/norypt-ghost/imei_generate.lua"
install -m 0644 "$REPO/files/lib/norypt-ghost/luhn.lua"             "$STAGING/lib/norypt-ghost/luhn.lua"
install -m 0644 "$REPO/files/lib/norypt-ghost/profile.sh"           "$STAGING/lib/norypt-ghost/profile.sh"
install -m 0644 "$REPO/files/lib/norypt-ghost/identity.sh"          "$STAGING/lib/norypt-ghost/identity.sh"
install -m 0644 "$REPO/files/lib/norypt-ghost/clean.sh"             "$STAGING/lib/norypt-ghost/clean.sh"

install -d "$STAGING/usr/bin"
install -m 0755 "$REPO/files/usr/bin/norypt-ghost"                  "$STAGING/usr/bin/norypt-ghost"
install -m 0755 "$REPO/files/usr/bin/norypt-ghost-touch"            "$STAGING/usr/bin/norypt-ghost-touch"

install -d "$STAGING/usr/libexec"
install -m 0755 "$REPO/files/usr/libexec/norypt-ghost"              "$STAGING/usr/libexec/norypt-ghost"

install -d "$STAGING/etc/init.d"
install -m 0755 "$REPO/files/etc/init.d/norypt-ghost-wireless"      "$STAGING/etc/init.d/norypt-ghost-wireless"
install -m 0755 "$REPO/files/etc/init.d/norypt-ghost-sim-swap"      "$STAGING/etc/init.d/norypt-ghost-sim-swap"
install -m 0755 "$REPO/files/etc/init.d/norypt-ghost-clean"         "$STAGING/etc/init.d/norypt-ghost-clean"
install -m 0755 "$REPO/files/etc/init.d/norypt-ghost-touch"         "$STAGING/etc/init.d/norypt-ghost-touch"
install -m 0755 "$REPO/files/etc/init.d/norypt-ghost-ttl"           "$STAGING/etc/init.d/norypt-ghost-ttl"
install -m 0755 "$REPO/files/etc/init.d/norypt-ghost-rat"           "$STAGING/etc/init.d/norypt-ghost-rat"

install -d "$STAGING/usr/share/norypt-ghost"
install -m 0644 "$REPO/files/usr/share/norypt-ghost/tac_pool.json"  "$STAGING/usr/share/norypt-ghost/tac_pool.json"
install -m 0644 "$REPO/files/usr/share/norypt-ghost/oui_pool.json"  "$STAGING/usr/share/norypt-ghost/oui_pool.json"
install -m 0644 "$REPO/files/usr/share/norypt-ghost/profiles.json"  "$STAGING/usr/share/norypt-ghost/profiles.json"

install -d "$STAGING/usr/share/norypt-ghost/screens"
for _f in "$REPO/files/usr/share/norypt-ghost/screens/"*.rgb565; do
    install -m 0644 "$_f" "$STAGING/usr/share/norypt-ghost/screens/$(basename "$_f")"
done

install -d "$STAGING/usr/share/luci/menu.d"
install -m 0644 "$REPO/files/usr/share/luci/menu.d/luci-app-norypt-ghost.json" \
    "$STAGING/usr/share/luci/menu.d/luci-app-norypt-ghost.json"

install -d "$STAGING/usr/share/rpcd/acl.d"
install -m 0644 "$REPO/files/usr/share/rpcd/acl.d/luci-app-norypt-ghost.json" \
    "$STAGING/usr/share/rpcd/acl.d/luci-app-norypt-ghost.json"

install -d "$STAGING/www/luci-static/resources/view"
install -m 0644 "$REPO/files/www/luci-static/resources/view/norypt_ghost.js" \
    "$STAGING/www/luci-static/resources/view/norypt_ghost.js"

# ── Installed size (kB) ───────────────────────────────────────────────────────

INSTALLED_SIZE=$(du -sk "$STAGING" | awk '{print $1}')

# ── Control file ──────────────────────────────────────────────────────────────

cat > "$CONTROL_DIR/control" <<EOF
Package: ${PKG_NAME}
Version: ${PKG_VERSION}
Depends: luci-base, lua, luabitop
Source: ${PKG_NAME}
License: GPL-2.0-only
Section: utils
Maintainer: Norypt Team
Architecture: ${ARCH}
Installed-Size: ${INSTALLED_SIZE}
Description: Coordinated device-identity rotation for GL-iNet GL-E5800 (Mudi 7)
 norypt-ghost rotates the device identity of the
 GL-iNet GL-E5800 (Mudi 7) 5G mobile Wi-Fi router by randomizing IMEI,
 MAC addresses, SSID, hostname, and Wi-Fi password on demand or at boot.
EOF

# ── preinst ───────────────────────────────────────────────────────────────────

cat > "$CONTROL_DIR/preinst" <<'PREINST'
#!/bin/sh
[ -n "${IPKG_INSTROOT}" ] && exit 0

_require_tty() {
    if [ ! -t 0 ]; then
        echo "Non-interactive install — cannot confirm. Re-run 'opkg install' from an SSH shell."
        exit 1
    fi
}

_abort_model() {
    echo ""
    echo "Norypt Ghost is designed for the GL-iNet GL-E5800 (Mudi 7)."
    [ -f /tmp/sysinfo/model ] && echo "Detected device: $(cat /tmp/sysinfo/model)"
    _require_tty
    printf "Continue installation on unsupported device? (y/N): "
    read -r answer
    case "$answer" in [yY]*) ;; *) exit 1 ;; esac
}

_abort_version() {
    echo ""
    echo "Norypt Ghost supports GL-E5800 firmware 4.8.3, 4.8.5, 4.10.3 and 4.10.4."
    [ -f /etc/glversion ] && echo "Detected firmware: $(cat /etc/glversion)"
    echo "Newer firmware versions may have changed the AT interface or UCI layout."
    _require_tty
    printf "Continue installation on untested firmware? (y/N): "
    read -r answer
    case "$answer" in [yY]*) ;; *) exit 1 ;; esac
}

if ! grep -qi "E5800" /tmp/sysinfo/model 2>/dev/null; then
    _abort_model
fi

if [ -f /etc/glversion ]; then
    GL_VERSION="$(cat /etc/glversion)"
    case "$GL_VERSION" in
        4.8.3|4.8.5|4.10.3|4.10.4)
                echo "Firmware $GL_VERSION confirmed supported." ;;
        4.8.*|4.10.*)
                echo "Firmware $GL_VERSION is not a verified release — probably compatible."
                _abort_version ;;
        4.*)    echo "Firmware $GL_VERSION has not been tested with Norypt Ghost."
                _abort_version ;;
        *)      echo "Unrecognised firmware version: $GL_VERSION"
                _abort_version ;;
    esac
fi

[ -x /etc/init.d/gl_clients ] && /etc/init.d/gl_clients stop 2>/dev/null
exit 0
PREINST

# ── postinst ──────────────────────────────────────────────────────────────────

cat > "$CONTROL_DIR/postinst" <<'POSTINST'
#!/bin/sh
[ -n "${IPKG_INSTROOT}" ] && exit 0

# Disable GL-iNet's BSSID randomization (per radio, and per interface on
# 4.10.x) — norypt-ghost owns MAC rotation.
. /lib/norypt-ghost/functions.sh
GL_RANDOM_BSSID_OFF
uci -q commit wireless

/etc/init.d/norypt-ghost-clean enable
/etc/init.d/norypt-ghost-wireless enable
/etc/init.d/norypt-ghost-sim-swap enable
/etc/init.d/norypt-ghost-ttl enable
/etc/init.d/norypt-ghost-rat enable

# Touchscreen trigger: respect a preference saved by a previous install
# (LuCI toggle persists it to UCI); default to enabled on fresh installs.
if [ "$(uci -q get norypt-ghost.options.touch_enabled 2>/dev/null)" != "0" ]; then
    /etc/init.d/norypt-ghost-touch enable
    /etc/init.d/norypt-ghost-touch start
fi

# Apply the no-log state now: client database and vendor log directories to
# RAM, on-flash logs deleted (with eMMC discard), GoodCloud off.
. /lib/norypt-ghost/clean.sh
_with_discard CLEAN_APPLY
/etc/init.d/norypt-ghost-ttl start
[ -x /etc/init.d/gl_clients ] && /etc/init.d/gl_clients start 2>/dev/null

/usr/bin/norypt-ghost install
/etc/init.d/norypt-ghost-rat restart 2>/dev/null

echo "norypt-ghost: installation complete. Rotate identity via: norypt-ghost rotate"
exit 0
POSTINST

# ── prerm ─────────────────────────────────────────────────────────────────────

cat > "$CONTROL_DIR/prerm" <<'PRERM'
#!/bin/sh
[ -n "${IPKG_INSTROOT}" ] && exit 0

# Stop AND disable here, while the init scripts still exist — opkg deletes
# package files before postrm runs, so doing either there is a no-op.
/etc/init.d/norypt-ghost-touch stop 2>/dev/null
/etc/init.d/norypt-ghost-wireless stop 2>/dev/null
/etc/init.d/norypt-ghost-sim-swap stop 2>/dev/null
/etc/init.d/norypt-ghost-clean stop 2>/dev/null
/etc/init.d/norypt-ghost-ttl stop 2>/dev/null
/etc/init.d/norypt-ghost-rat stop 2>/dev/null

/etc/init.d/norypt-ghost-touch disable 2>/dev/null
/etc/init.d/norypt-ghost-wireless disable 2>/dev/null
/etc/init.d/norypt-ghost-sim-swap disable 2>/dev/null
/etc/init.d/norypt-ghost-clean disable 2>/dev/null
/etc/init.d/norypt-ghost-ttl disable 2>/dev/null
/etc/init.d/norypt-ghost-rat disable 2>/dev/null

echo "norypt-ghost: removed — device keeps its current identity (no-retention model)."
exit 0
PRERM

# ── postrm ────────────────────────────────────────────────────────────────────

cat > "$CONTROL_DIR/postrm" <<'POSTRM'
#!/bin/sh
[ -n "${IPKG_INSTROOT}" ] && exit 0

for _s in wifi0 wifi1 wifi2 wifi2g wifi5g wifi6g guest2g guest5g guest6g; do
    uci -q get "wireless.${_s}" >/dev/null 2>&1 && uci -q set "wireless.${_s}.random_bssid=1"
done
uci -q commit wireless

# Services were stopped/disabled in prerm (scripts are deleted by now);
# sweep any rc.d symlinks left behind so nothing dangles.
rm -f /etc/rc.d/S*norypt-ghost* /etc/rc.d/K*norypt-ghost*

# Give GL-iNet's eSIM client its execute permission back (see ESIM_BLOCK).
[ -f /etc/init.d/esim_lpa ] && chmod +x /etc/init.d/esim_lpa

# Remove the weekly SMS wipe job.
if [ -f /etc/crontabs/root ] && grep -q "norypt-ghost: weekly SMS wipe" /etc/crontabs/root; then
    grep -v "norypt-ghost: weekly SMS wipe" /etc/crontabs/root > /tmp/.ng_ct
    cat /tmp/.ng_ct > /etc/crontabs/root; rm -f /tmp/.ng_ct
    /etc/init.d/cron restart >/dev/null 2>&1
fi

rm -f /etc/norypt-ghost.last_imei_rotate \
      /etc/norypt-ghost.last_wireless_rotate \
      /etc/norypt-ghost.sim-swap-pending \
      /etc/norypt-ghost.identity-pending

echo "norypt-ghost: uninstalled."
exit 0
POSTRM

chmod 0755 "$CONTROL_DIR/preinst" "$CONTROL_DIR/postinst" \
           "$CONTROL_DIR/prerm"   "$CONTROL_DIR/postrm"

# ── Assemble archives ─────────────────────────────────────────────────────────

echo "  Packing data..."
(cd "$STAGING"     && tar czf "$BUILD_DIR/data.tar.gz"    --owner=0 --group=0 .)

echo "  Packing control..."
(cd "$CONTROL_DIR" && tar czf "$BUILD_DIR/control.tar.gz" --owner=0 --group=0 .)

printf '2.0\n' > "$BUILD_DIR/debian-binary"

# ── Build IPK (gzip-compressed tar) ──────────────────────────────────────────
# This opkg uses the classic ipkg format: a gzip-compressed tar containing
# ./debian-binary, ./control.tar.gz, and ./data.tar.gz — NOT a Debian ar archive.

echo "  Creating IPK..."
rm -f "$OUTPUT"
(cd "$BUILD_DIR" && tar czf "$OUTPUT" --owner=0 --group=0 \
    ./debian-binary ./control.tar.gz ./data.tar.gz)

# ── Done ──────────────────────────────────────────────────────────────────────

SIZE=$(du -sh "$OUTPUT" | awk '{print $1}')
echo ""
echo "==> ${OUTPUT} (${SIZE})"
echo ""
echo "Install on device:"
echo "  scp -O '${OUTPUT}' root@192.168.8.1:/tmp/"
echo "  ssh root@192.168.8.1 'opkg install --force-reinstall /tmp/$(basename "$OUTPUT")'"
