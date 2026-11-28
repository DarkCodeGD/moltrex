#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Phase 0 sandbox spike, fully automatic and headless: does extension -> native host -> app socket
# -> reply work in each installed browser? Uses throwaway profiles and a throwaway HOME for Firefox,
# so the real browser profiles are never touched. Usage: ./run-spike.sh
set -uo pipefail
cd "$(dirname "$0")"
WORK="$(mktemp -d)"; trap 'pkill -f "listener.py $WORK" 2>/dev/null; [[ -n "${KEEP:-}" ]] || rm -rf "$WORK"' EXIT
ID="$(cat chrome_id.txt)"; HOST="$PWD/host.py"
[[ -d node_modules/web-ext ]] || npm i --silent

./listener.py "$WORK/app.log" >/dev/null 2>&1 & sleep 1

ff_manifest() { printf '{"name":"moltrex.spike","description":"spike","path":"%s","type":"stdio","allowed_extensions":["nm-spike@moltrex.dev"]}' "$HOST"; }
cr_manifest() { printf '{"name":"moltrex.spike","description":"spike","path":"%s","type":"stdio","allowed_origins":["chrome-extension://%s/"]}' "$HOST" "$ID"; }

result() { if grep -q "moltrex spike reply" "$2"; then echo "✅ $1: round trip OK"; else echo "❌ $1: no reply (see $2)"; fi; }

if command -v firefox >/dev/null; then
  # Firefox reads per-user hosts from ~/.mozilla/native-messaging-hosts even with the XDG layout
  # (Mozilla bug 2005167), so the throwaway HOME gets exactly that.
  mkdir -p "$WORK/home/.mozilla/native-messaging-hosts"; ff_manifest > "$WORK/home/.mozilla/native-messaging-hosts/moltrex.spike.json"
  HOME="$WORK/home" timeout 30 npx web-ext run -s extension --firefox="$(command -v firefox)" --arg=--headless \
    --no-reload --no-input --verbose --pref=devtools.console.stdout.content=true > "$WORK/firefox.out" 2>&1
  result "Firefox $(firefox --version 2>/dev/null | awk '{print $3}')" "$WORK/firefox.out"
fi

# Chromium browsers read per-user hosts from a FIXED ~/.config/<vendor dir>/NativeMessagingHosts
# (not from --user-data-dir), so each one gets a throwaway HOME with that exact path.
declare -A CFG=([brave-browser]="BraveSoftware/Brave-Browser" [google-chrome]="google-chrome" [chromium]="chromium"
                [chromium-browser]="chromium" [microsoft-edge]="microsoft-edge" [vivaldi]="vivaldi")
for b in "${!CFG[@]}"; do
  command -v "$b" >/dev/null || continue
  H="$WORK/home-$b"; NM="$H/.config/${CFG[$b]}/NativeMessagingHosts"; UD="$WORK/$b"
  mkdir -p "$NM" "$UD"; cr_manifest > "$NM/moltrex.spike.json"
  HOME="$H" XDG_CONFIG_HOME="$H/.config" timeout 25 "$b" --headless=new --user-data-dir="$UD" --no-first-run --disable-features=DisableLoadExtensionCommandLineSwitch \
    --load-extension="$PWD/extension" --enable-logging=stderr --v=0 about:blank > "$WORK/$b.out" 2>&1
  result "$b" "$WORK/$b.out"
done
echo "messages the app received:"; cat "$WORK/app.log" 2>/dev/null | cut -c1-160
