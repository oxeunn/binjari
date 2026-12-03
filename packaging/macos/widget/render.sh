#!/bin/zsh
# Render the widget at each size to PNGs (see render.swift).
#
#     packaging/macos/widget/render.sh OUT_DIR [widget.json]
set -euo pipefail
here="${0:A:h}"
out="${1:A}"
if [[ "$(xcode-select -p)" == */CommandLineTools ]]; then
  export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
fi
mkdir -p "$out"
xcrun swiftc -target arm64-apple-macos14.0 -sdk "$(xcrun --sdk macosx --show-sdk-path)" -D RENDER -parse-as-library \
  "$here/BinjariWidget.swift" "$here/render.swift" -o "$out/render"
"$out/render" "$out" ${2:+"${2:A}"}
