#!/bin/zsh
set -eu

cd -- "${0:A:h}"
build_dir="${PWD:h}/build"
app="$build_dir/AI 额度.app"
mkdir -p "$app/Contents/MacOS" "$build_dir/module-cache"
/usr/bin/xcrun swiftc -O -parse-as-library \
    -target "$(/usr/bin/uname -m)-apple-macosx13.0" \
    -module-cache-path "$build_dir/module-cache" \
    Sources/*.swift -o "$app/Contents/MacOS/QuotaMeter"
/bin/cp Info.plist "$app/Contents/Info.plist"
/usr/bin/codesign --force --sign - "$app"
print -r -- "$app"
