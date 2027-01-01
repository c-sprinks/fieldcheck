#!/bin/sh
# Downloads the go2rtc release the package ships and checks it. Usage: packaging/fetch-go2rtc.sh [FILE]
set -eu
version=1.11.0
sha256=876cb62cd9140e8bb21db02b4539d44aed5b565bc24996cb94f8b9e87ea035f0
out=${1:-build/go2rtc}

mkdir -p "$(dirname "$out")"
if [ ! -f "$out" ]; then
    curl -fsSL -o "$out" "https://github.com/AlexxIT/go2rtc/releases/download/v$version/go2rtc_linux_arm64"
fi
echo "$sha256  $out" | sha256sum -c -
chmod 755 "$out"
