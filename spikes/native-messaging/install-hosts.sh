#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Phase 0 spike: register host.py as native-messaging host "moltrex.spike" for every browser
# location we care about (native + Flatpak). Pass --uninstall to remove them again.
set -euo pipefail
HERE="$(cd "$(dirname "$0")" && pwd)"; HOST="$HERE/host.py"; ID="$(cat "$HERE/chrome_id.txt")"
FF_DIRS=(~/.config/mozilla/native-messaging-hosts ~/.mozilla/native-messaging-hosts ~/.var/app/org.mozilla.firefox/.mozilla/native-messaging-hosts)
CR_DIRS=(~/.config/BraveSoftware/Brave-Browser/NativeMessagingHosts ~/.config/google-chrome/NativeMessagingHosts
         ~/.config/chromium/NativeMessagingHosts ~/.var/app/com.brave.Browser/config/BraveSoftware/Brave-Browser/NativeMessagingHosts
         ~/.var/app/org.chromium.Chromium/config/chromium/NativeMessagingHosts)
[[ $# -gt 0 ]] && CR_DIRS+=("${@:2}")  # extra dirs (e.g. a temp --user-data-dir) after --uninstall/--install
for d in "${FF_DIRS[@]}" "${CR_DIRS[@]}"; do
  if [[ "${1:-}" == "--uninstall" ]]; then rm -f "$d/moltrex.spike.json"; continue; fi
  # only register for browsers that exist (their parent config dir is present).
  # NEVER create ~/.mozilla: newer Firefox (XDG layout, ~/.config/mozilla) may fall back to the
  # legacy profile location if it appears.
  [[ -d "$(dirname "$d")" ]] || continue
  mkdir -p "$d"
done
[[ "${1:-}" == "--uninstall" ]] && { echo "removed"; exit 0; }
for d in "${FF_DIRS[@]}"; do [[ -d "$d" ]] && cat > "$d/moltrex.spike.json" <<J && echo "firefox: $d"
{"name":"moltrex.spike","description":"Moltrex NM spike","path":"$HOST","type":"stdio","allowed_extensions":["nm-spike@moltrex.dev"]}
J
done
for d in "${CR_DIRS[@]}"; do [[ -d "$d" ]] && cat > "$d/moltrex.spike.json" <<J && echo "chromium: $d"
{"name":"moltrex.spike","description":"Moltrex NM spike","path":"$HOST","type":"stdio","allowed_origins":["chrome-extension://$ID/"]}
J
done
