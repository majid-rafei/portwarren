#!/bin/sh
# Turn the PyInstaller folder dist/PortWarren into a .deb. Usage: build-deb.sh VERSION
set -eu
cd "$(dirname "$0")/.."
version=$1
root=$(mktemp -d)
trap 'rm -rf "$root"' EXIT
chmod 755 "$root"

mkdir -p "$root/DEBIAN" "$root/opt" "$root/usr/bin" "$root/usr/share/applications" \
    "$root/usr/share/icons/hicolor/scalable/apps" "$root/usr/share/doc/portwarren"
cp -a dist/PortWarren "$root/opt/portwarren"
ln -s /opt/portwarren/PortWarren "$root/usr/bin/portwarren"
cp portwarren/assets/portwarren.svg "$root/usr/share/icons/hicolor/scalable/apps/"
cp LICENSE "$root/usr/share/doc/portwarren/copyright"
cp packaging/portwarren.desktop "$root/usr/share/applications/"
chmod -R u+rwX,go=rX "$root/opt" "$root/usr"

cat > "$root/DEBIAN/control" <<EOF
Package: portwarren
Version: $version
Architecture: amd64
Maintainer: Majid Rafei <94196567+majid-rafei@users.noreply.github.com>
Installed-Size: $(du -sk "$root/opt" | cut -f1)
Depends: openssh-client, libc6 (>= 2.35), libegl1, libgl1, libfontconfig1, libdbus-1-3, libnss3, libxkbcommon0, libxkbcommon-x11-0, libxcb-cursor0, libxcb-icccm4, libxcb-keysyms1, libxcb-shape0, libxcb-image0, libxcb-render-util0, libxcb-xkb1, libxcomposite1, libxdamage1, libxrandr2, libxtst6, libxkbfile1, libasound2 | libasound2t64
Section: net
Priority: optional
Homepage: https://github.com/majid-rafei/portwarren
Description: Desktop manager for SSH connections and port forwards
 Keeps SSH connections and port forwards organised, reconnects them when they
 drop, and gives you a shell on each server.
EOF

dpkg-deb --build --root-owner-group "$root" "dist/portwarren_${version}_amd64.deb"
