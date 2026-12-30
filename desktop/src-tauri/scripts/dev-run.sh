#!/bin/bash
# Runner de Cargo: firma eurus-tauri como la app instalada para que el Llavero no vuelva
# a preguntar en cada compilación. Sin certificado o si la firma falla, arranca igual.
if [ "$(basename "$1")" = eurus-tauri ]; then
  id=${APPLE_SIGNING_IDENTITY:-$(security find-identity -v -p codesigning | awk '/Developer ID Application/{print $2; exit}')}
  if [ -n "$id" ]; then
    codesign --force --timestamp=none --identifier io.github.dbeimer.eurus --sign "$id" "$1" ||
      echo "dev-run: no se pudo firmar; el Llavero volverá a pedir acceso" >&2
  fi
fi
exec "$@"
