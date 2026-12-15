#!/bin/sh
# Compila el helper con un Info.plist embebido: macOS exige las descripciones de uso
# para dar permiso de micrófono / reconocimiento de voz a un binario de línea de comandos.
set -e
cd "$(dirname "$0")"
cat > Info.plist <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>io.github.dbeimer.eurus-stt-helper</string>
  <key>NSMicrophoneUsageDescription</key><string>Transcribir tu voz en tiempo real.</string>
  <key>NSSpeechRecognitionUsageDescription</key><string>Transcribir tu voz en tiempo real.</string>
</dict></plist>
EOF
mkdir -p ../../storage/bin
swiftc -O -swift-version 5 main.swift -o ../../storage/bin/stt-helper \
  -Xlinker -sectcreate -Xlinker __TEXT -Xlinker __info_plist -Xlinker Info.plist
# El linker firma ad-hoc sin enlazar el Info.plist; re-firmar lo enlaza y fija el identificador
# que TCC usa para los permisos.
codesign -s - -f -i io.github.dbeimer.eurus-stt-helper ../../storage/bin/stt-helper
rm Info.plist
echo "OK: $(cd ../../storage/bin && pwd)/stt-helper"
