#!/bin/zsh
# Build dist/Binjari.app and dist/Binjari.dmg (plus its .sha256) on macOS.
#
#     packaging/macos/build_app.sh
#
# Needs uv and Xcode (as on GitHub's macOS runners), for the widget and the macOS 26+ icon.
set -euo pipefail
here="${0:A:h}"
root="${here:h:h}"
cd "$root"
version=$(uv run --no-sync python -c 'import sys; sys.path.insert(0, "src"); from binjari import __version__; print(__version__)' 2>/dev/null \
  || python3 -c 'import sys; sys.path.insert(0, "src"); from binjari import __version__; print(__version__)')
app=dist/Binjari.app

uv run --group build pyinstaller --noconfirm --clean --distpath dist --workpath build packaging/binjari.spec

if xcrun --find actool >/dev/null 2>&1; then
  if xcrun actool "$here/AppIcon.icon" --compile "$app/Contents/Resources" --platform macosx \
       --minimum-deployment-target 11.0 --app-icon AppIcon --output-partial-info-plist build/icon.plist >/dev/null; then
    /usr/libexec/PlistBuddy -c "Add :CFBundleIconName string AppIcon" "$app/Contents/Info.plist" 2>/dev/null \
      || /usr/libexec/PlistBuddy -c "Set :CFBundleIconName AppIcon" "$app/Contents/Info.plist"
    echo "compiled AppIcon.icon into Assets.car"
  else
    echo "warning: actool could not compile AppIcon.icon; keeping AppIcon.icns" >&2
  fi
fi

# Adds the widget, then signs ad hoc (no Apple Developer ID): valid, so macOS offers "Open Anyway"
# instead of "damaged".
"$here/widget/build_widget.sh" "$app" "$version"
# In an empty data folder: never the real server list, its keychain passwords, or the widget's file.
BINJARI_HOME="$(mktemp -d)" "$app/Contents/MacOS/Binjari" --check

rm -f dist/Binjari.dmg
uv run --group build dmgbuild -s "$here/dmg_settings.py" -D app="$app" -D icon="$here/AppIcon.icns" Binjari dist/Binjari.dmg
(cd dist && shasum -a 256 Binjari.dmg > Binjari.dmg.sha256)
echo "Built dist/Binjari.dmg (Binjari $version)"
