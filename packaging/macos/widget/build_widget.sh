#!/bin/zsh
# Compile the widget and the library the app redraws it with, put both into an existing
# Binjari.app, then sign everything.
#
#     packaging/macos/widget/build_widget.sh dist/Binjari.app 1.2.0
#
# Needs Xcode (not just the Command Line Tools) for the WidgetKit SDK.
set -euo pipefail
here="${0:A:h}"
app="${1:A}"
version="$2"
if [[ "$(xcode-select -p)" == */CommandLineTools ]]; then
  export DEVELOPER_DIR=/Applications/Xcode.app/Contents/Developer
fi
sdk="$(xcrun --sdk macosx --show-sdk-path)"
appex="$app/Contents/PlugIns/BinjariWidget.appex"
rm -rf "$appex"
mkdir -p "$appex/Contents/MacOS"
sed "s/__VERSION__/$version/g" "$here/Info.plist" > "$appex/Contents/Info.plist"
# Like Xcode, start the widget in the system's extension entry point, not in Swift's main.
xcrun swiftc -target arm64-apple-macos14.0 -sdk "$sdk" -O \
  -parse-as-library -application-extension -module-name BinjariWidget \
  -Xlinker -e -Xlinker _NSExtensionMain \
  "$here/BinjariWidget.swift" -o "$appex/Contents/MacOS/BinjariWidget"
# Next to the Python libraries, where the app looks for it (sys._MEIPASS).
xcrun swiftc -target arm64-apple-macos11.0 -sdk "$sdk" -O -emit-library -module-name BinjariWidgetReload \
  "$here/WidgetReload.swift" -o "$app/Contents/Frameworks/libBinjariWidgetReload.dylib"

# Ad-hoc signatures, inside out: the widget keeps its own sandbox entitlements, so the app is
# signed without --deep (which would re-sign the widget without them).
codesign --force --deep --sign - "$app"
codesign --force --sign - --entitlements "$here/BinjariWidget.entitlements" --options runtime "$appex"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
echo "added the widget to $app"
