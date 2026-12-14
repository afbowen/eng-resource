#!/usr/bin/env bash
# Build the Pi launcher with the upstream openat2 fallback. Run unprivileged.
set -euo pipefail
export LC_ALL=C
umask 022

if [[ $# != 2 || $EUID = 0 ]]; then
  printf 'Usage as an unprivileged user: %s SOURCE_ARCHIVES NEW_BUILD_DIRECTORY\n' "$0" >&2
  exit 2
fi

source_dir=$(realpath -- "$1")
orig=bubblewrap_0.12.0.orig.tar.xz
debian=bubblewrap_0.12.0-1~deb13u1.debian.tar.xz
(
  cd "$source_dir"
  sha256sum --check --strict <<'SUMS'
9760d007363e3abba7c747489910f9f82d9fca53ba3bd3282e396fa3c97a3314  bubblewrap_0.12.0.orig.tar.xz
7b54f121aebf5d4b38360ea728274c26fa471582bc3e6658379b679ecd8b5a2f  bubblewrap_0.12.0-1~deb13u1.debian.tar.xz
SUMS
)

mkdir -- "$2"
cd "$2"
tar -xf "$source_dir/$orig"
tar -xf "$source_dir/$debian" -C bubblewrap-0.12.0

export DEB_BUILD_MAINT_OPTIONS=hardening=+pie,+bindnow
eval "$(dpkg-buildflags --export=sh)"
export CFLAGS CPPFLAGS LDFLAGS

cd bubblewrap-0.12.0
while IFS= read -r patch_file; do
  patch --batch -p1 < "debian/patches/$patch_file"
done < debian/patches/series

meson setup build --buildtype=plain -Dselinux=enabled -Dman=disabled \
  -Dtests=false -Dbash_completion=disabled -Dzsh_completion=disabled -Dassume_kernel=
meson compile -C build -j2
build/bwrap --version
sha256sum build/bwrap
