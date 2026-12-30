#!/usr/bin/env bash
# Gera um pacote instalador .deb nativo e leve (~400 KB) para Ubuntu / Debian / Linux Mint.
# Usa Python 3 + WebKitGTK + cryptography + Pillow + evdev nativos do sistema (via apt Depends)
# e embute apenas pywebview (Python puro) em /opt/flow/vendor/.
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT_DIR"

PYTHON_BIN="${PYTHON_BIN:-python3}"
if [ -x ".venv/bin/python" ]; then
    PYTHON_BIN=".venv/bin/python"
fi

APP_VERSION="$($PYTHON_BIN -c 'import flow; print(flow.APP_VERSION)')"
ARCH="all"

mkdir -p Output
PKG_DIR="build/deb/flow_${APP_VERSION}_${ARCH}"
rm -rf "$PKG_DIR"

echo "[1/3] Preparando arquivos do Flow v${APP_VERSION}..."
mkdir -p \
    "$PKG_DIR/DEBIAN" \
    "$PKG_DIR/opt/flow/vendor" \
    "$PKG_DIR/usr/bin" \
    "$PKG_DIR/usr/share/applications" \
    "$PKG_DIR/usr/share/icons/hicolor/256x256/apps" \
    "$PKG_DIR/etc/udev/rules.d"

# Copia código-fonte e assets de UI/ícones (sem __pycache__)
cp -f main.py "$PKG_DIR/opt/flow/"
cp -a flow "$PKG_DIR/opt/flow/"
find "$PKG_DIR/opt/flow/flow" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

for f in Icon.png IconOff.png IconCursorBlcok.png favicon.ico faviconOff.ico faviconCursorBlock.ico favicon.svg faviconOff.svg faviconCursorBlock.svg; do
    if [ -f "$f" ]; then
        cp -f "$f" "$PKG_DIR/opt/flow/"
    fi
done

echo "[2/3] Empacotando dependências Python puras (pywebview) em /opt/flow/vendor..."
"$PYTHON_BIN" -m pip install --quiet --no-deps --upgrade --target "$PKG_DIR/opt/flow/vendor" \
    pywebview bottle proxy-tools typing-extensions
# Remove plataformas não-Linux do pywebview (DLLs Windows, Android, macOS) para manter o .deb mínimo
rm -rf "$PKG_DIR/opt/flow/vendor/webview/lib" \
       "$PKG_DIR/opt/flow/vendor/"*.dist-info \
       "$PKG_DIR/opt/flow/vendor/__pycache__" 2>/dev/null || true
find "$PKG_DIR/opt/flow/vendor" -name "__pycache__" -type d -exec rm -rf {} + 2>/dev/null || true

# Launcher em /usr/bin/flow
cat > "$PKG_DIR/usr/bin/flow" <<'EOF'
#!/usr/bin/env bash
export PYTHONPATH="/opt/flow/vendor:/opt/flow${PYTHONPATH:+:$PYTHONPATH}"
exec /usr/bin/python3 /opt/flow/main.py "$@"
EOF
chmod 0755 "$PKG_DIR/usr/bin/flow"

cp -f Icon.png "$PKG_DIR/usr/share/icons/hicolor/256x256/apps/flow.png"

cat > "$PKG_DIR/usr/share/applications/flow.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Flow
Comment=Multi-PC Mouse/Keyboard, Hotkeys, Audio & Clipboard on LAN
Exec=/usr/bin/flow
Icon=flow
Terminal=false
Categories=Utility;Network;
StartupWMClass=Flow
EOF

# Permite acesso ao /dev/uinput para usuários do grupo 'input' (X11 e Wayland sem root)
cat > "$PKG_DIR/etc/udev/rules.d/99-flow-uinput.rules" <<'EOF'
KERNEL=="uinput", GROUP="input", MODE="0660", OPTIONS+="static_node=uinput"
EOF

INSTALLED_SIZE_KB="$(du -sk "$PKG_DIR" | cut -f1)"

cat > "$PKG_DIR/DEBIAN/control" <<EOF
Package: flow
Version: ${APP_VERSION}
Section: utils
Priority: optional
Architecture: ${ARCH}
Installed-Size: ${INSTALLED_SIZE_KB}
Maintainer: Rafael Paroni <https://flow.rafaelparoni.dev>
Depends: python3, python3-gi, python3-gi-cairo, gir1.2-gtk-3.0, gir1.2-webkit2-4.1, python3-cryptography, python3-pil, python3-evdev, libx11-6, libxtst6, x11-xserver-utils, xclip, pulseaudio-utils
Recommends: gir1.2-ayatanaappindicator3-0.1 | gir1.2-appindicator3-0.1, wl-clipboard
Description: Flow — Multi-PC KVM (Mouse/Keyboard, Hotkeys, Audio & Clipboard)
 Share one mouse, keyboard, hotkeys, speaker audio and clipboard across
 Windows and Linux computers on the same local network.
EOF

cat > "$PKG_DIR/DEBIAN/postinst" <<'EOF'
#!/usr/bin/env bash
set -e
if command -v udevadm >/dev/null 2>&1; then
    udevadm control --reload-rules >/dev/null 2>&1 || true
fi
if [ -e /dev/uinput ]; then
    chgrp input /dev/uinput 2>/dev/null || true
    chmod 0660 /dev/uinput 2>/dev/null || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database /usr/share/applications >/dev/null 2>&1 || true
fi
if [ -n "${SUDO_USER:-}" ] && id "$SUDO_USER" >/dev/null 2>&1; then
    usermod -aG input "$SUDO_USER" >/dev/null 2>&1 || true
fi
exit 0
EOF
chmod 0755 "$PKG_DIR/DEBIAN/postinst"

echo "[3/3] Gerando pacote .deb..."
DEB_OUT="Output/Flow-Setup-v${APP_VERSION}-linux.deb"
dpkg-deb -Zgzip --build --root-owner-group "$PKG_DIR" "$DEB_OUT"

echo "Concluído! Pacote gerado: ${DEB_OUT} ($(du -h "$DEB_OUT" | cut -f1))"
