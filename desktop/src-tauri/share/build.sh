#!/bin/bash
# Compila y firma la extensión «Compartir» (EurusShare.appex). Tauri la mete en Contents/PlugIns
# (bundle.macOS.files) y corre este script antes de empaquetar (build.beforeBundleCommand).
# Firma: APPLE_SIGNING_IDENTITY (la de la app, Developer ID); sin ella, firma local ad hoc.
set -euo pipefail
cd "$(dirname "$0")"
out=build/EurusShare.appex
rm -rf build && mkdir -p "$out/Contents/MacOS" "$out/Contents/Resources"
version=$(node -p "require('../tauri.conf.json').version")
sed "s/__VERSION__/$version/g" Info.plist > "$out/Contents/Info.plist"
cp ../icons/icon.icns "$out/Contents/Resources/icon.icns"
xcrun swiftc -O -parse-as-library -application-extension -module-name EurusShare \
  -target "$(uname -m)-apple-macos13.0" -framework Cocoa \
  -Xlinker -e -Xlinker _NSExtensionMain \
  -o "$out/Contents/MacOS/EurusShare" ShareViewController.swift
codesign --force --options runtime --timestamp --entitlements Entitlements.plist \
  ${SHARE_KEYCHAIN:+--keychain "$SHARE_KEYCHAIN"} --sign "${APPLE_SIGNING_IDENTITY:--}" "$out"
# CI (release.yml): the keychain was only for this; tauri imports the certificate again to sign the app.
if [ -n "${SHARE_KEYCHAIN:-}" ]; then security delete-keychain "$SHARE_KEYCHAIN"; fi
