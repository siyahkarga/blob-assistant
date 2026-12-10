#!/usr/bin/env bash
# Create the Blob Assistant launcher icon.
#   Linux : application menu entry + GNOME dock favorite (right-click: Restart / Shut down everything)
#   macOS : ~/Applications/Blob Assistant.app + Dock icon
# Usage: scripts/install_desktop.sh [--no-dock]
set -euo pipefail
SCRIPT_DIR="$(cd "$(dirname "$(readlink -f "${BASH_SOURCE[0]}" 2>/dev/null || echo "${BASH_SOURCE[0]}")")" && pwd)"
PROJECT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
CTL="$PROJECT_DIR/scripts/my_assistant_ctl.sh"
ICON_SVG="$PROJECT_DIR/integrations/desktop/blob-assistant.svg"
ICON_ICNS="$PROJECT_DIR/integrations/desktop/blob-assistant.icns"
NO_DOCK="${1:-}"
chmod +x "$CTL" "$PROJECT_DIR/scripts/start.sh" 2>/dev/null || true

if [ "$(uname -s)" = "Darwin" ]; then
  APP="$HOME/Applications/Blob Assistant.app"
  mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
  cp "$ICON_ICNS" "$APP/Contents/Resources/blob-assistant.icns"
  cat >"$APP/Contents/MacOS/BlobAssistant" <<EOF
#!/bin/bash
exec "$CTL" open
EOF
  chmod +x "$APP/Contents/MacOS/BlobAssistant"
  cat >"$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Blob Assistant</string>
  <key>CFBundleDisplayName</key><string>Blob Assistant</string>
  <key>CFBundleIdentifier</key><string>com.blobidea.blobassistant</string>
  <key>CFBundleExecutable</key><string>BlobAssistant</string>
  <key>CFBundleIconFile</key><string>blob-assistant</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSUIElement</key><false/>
</dict></plist>
EOF
  echo "✓ $APP"
  if [ "$NO_DOCK" != "--no-dock" ] && ! defaults read com.apple.dock persistent-apps 2>/dev/null | grep -q "Blob%20Assistant.app"; then
    defaults write com.apple.dock persistent-apps -array-add \
      "<dict><key>tile-data</key><dict><key>file-data</key><dict><key>_CFURLString</key><string>file://$HOME/Applications/Blob%20Assistant.app/</string><key>_CFURLStringType</key><integer>15</integer></dict></dict></dict>"
    killall Dock 2>/dev/null || true
    echo "✓ Added to the Dock"
  fi
  exit 0
fi

APPS_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/applications"
DESKTOP_ID="blob-assistant.desktop"
OLD_ID="my-assistant.desktop"
mkdir -p "$APPS_DIR"

# Group the app window under this icon (Chromium-based --app windows use this class)
WM_CLASS="brave-127.0.0.1__-Default"
case "$(xdg-settings get default-web-browser 2>/dev/null || true)" in
  *chrome*) WM_CLASS="chrome-127.0.0.1__-Default" ;;
  *chromium*) WM_CLASS="chromium-127.0.0.1__-Default" ;;
esac

cat >"$APPS_DIR/$DESKTOP_ID" <<EOF
[Desktop Entry]
Type=Application
Version=1.0
Name=Blob Assistant
Comment=Local-first AI agent — by blobidea.com
Exec="$CTL" open
Icon=$ICON_SVG
Terminal=false
Categories=Utility;
StartupNotify=true
StartupWMClass=$WM_CLASS
Actions=Restart;Stop;

[Desktop Action Restart]
Name=Restart
Name[tr]=Yeniden başlat
Exec="$CTL" restart

[Desktop Action Stop]
Name=Shut down everything
Name[tr]=Kapat (her şeyi)
Exec="$CTL" stop
EOF
chmod +x "$APPS_DIR/$DESKTOP_ID"
rm -f "$APPS_DIR/$OLD_ID"
command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
echo "✓ $APPS_DIR/$DESKTOP_ID"

if [ "$NO_DOCK" != "--no-dock" ] && command -v gsettings >/dev/null 2>&1; then
  FAVS="$(gsettings get org.gnome.shell favorite-apps 2>/dev/null || echo "@as []")"
  FAVS="${FAVS//, \'$OLD_ID\'/}"
  FAVS="${FAVS//\'$OLD_ID\', /}"
  FAVS="${FAVS//\'$OLD_ID\'/}"
  if [[ "$FAVS" != *"'$DESKTOP_ID'"* ]]; then
    if [[ "$FAVS" == "@as []" || "$FAVS" == "[]" ]]; then
      FAVS="['$DESKTOP_ID']"
    else
      FAVS="${FAVS%]}, '$DESKTOP_ID']"
    fi
  fi
  gsettings set org.gnome.shell favorite-apps "$FAVS" && echo "✓ In the dock"
fi
