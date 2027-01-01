#!/bin/bash
# Builds the proxmark3 client as a Debian package for the CardputerZero. See docs/proxmark3.md.
# Runs as root in an arm64 Debian 13 container; the CardputerZero itself has too little memory for it.
#
# Usage: tools/build-proxmark3.sh [COMMIT]
# COMMIT has to be the version of the firmware on the Proxmark3. The default is the one Field Check is tested with.
set -euo pipefail

commit=${1:-da509461b}
platform=${PLATFORM:-PM3GENERIC}
skip=(SKIPQT=1 SKIPBT=1 SKIPPYTHON=1 SKIPGD=1)
out=$PWD
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get install -y -q --no-install-recommends build-essential ca-certificates dpkg-dev git libbz2-dev liblz4-dev \
    libreadline-dev libssl-dev pkg-config python3 zlib1g-dev

git clone -q --filter=blob:none https://github.com/RfidResearchGroup/proxmark3.git "$work/source"
cd "$work/source"
git checkout -q "$commit"
version=$(git describe --tags --match 'v4.*' | sed 's/^v//; s/-/+/; s/-/./g')

# GCC 14 for arm64 warns about code that is fine, and the build treats warnings as errors.
sed -i 's/-Wstringop-overread -Wstringop-overflow$/& -Wno-error=stringop-overflow/' Makefile.defs
echo "PLATFORM=$platform" > Makefile.platform
make -j"$(nproc)" client "${skip[@]}"
make client/install "${skip[@]}" DESTDIR="$work/package" PREFIX=/usr

mkdir -p "$work/shlibs/debian" "$work/package/DEBIAN" "$work/package/usr/share/doc/proxmark3"
cp LICENSE.txt "$work/package/usr/share/doc/proxmark3/copyright"
strip "$work/package/usr/bin/proxmark3"
echo "Source: proxmark3" > "$work/shlibs/debian/control"
depends=$(cd "$work/shlibs" && dpkg-shlibdeps -O "$work/package/usr/bin/proxmark3" | sed 's/^shlibs:Depends=//')
cat > "$work/package/DEBIAN/control" <<END
Package: proxmark3
Version: $version
Architecture: arm64
Maintainer: Field Check <https://github.com/c-sprinks/fieldcheck>
Section: utils
Priority: optional
Depends: $depends
Homepage: https://github.com/RfidResearchGroup/proxmark3
Description: client for the Proxmark3 RFID tool
 Only the client. The firmware on the Proxmark3 has to be the same version.
END
dpkg-deb --root-owner-group --build "$work/package" "$out"
