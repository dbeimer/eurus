#!/bin/bash
# Memoria de los procesos WebKit WebContent de Eurus. Uso: scripts/webview-memory.sh
total=0
for asn in $(lsappinfo list | grep -E '"eurus(-tauri)? Web Content"' | grep -o 'ASN:[0-9a-fx-]*'); do
  pid=$(lsappinfo info -only pid "$asn" | sed -n "s/.*pid = \([0-9]*\).*/\1/p")
  [ -z "$pid" ] && continue
  kb=$(ps -o rss= -p "$pid" | tr -d ' ')
  [ -z "$kb" ] && continue
  echo "pid $pid  $((kb / 1024)) MB"
  total=$((total + kb))
done
echo "total $((total / 1024)) MB"
