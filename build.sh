#!/bin/bash
# Build one native amd64 Trixie T2 candidate in a disposable Docker container.
set -euo pipefail
export LC_ALL=C TZ=UTC
umask 022
fail() { printf 'Build error: %s\n' "$*" >&2; exit 1; }
[[ $# == 2 && $1 == /* && $2 == /* ]] || fail 'usage: bash build.sh /fresh/work /empty/out'
repo=$(pwd -P)
work=$(realpath -m "$1")
out=$(realpath -m "$2")
[[ $work != / && $out != / && ! -e $work && $work != "$out" && $out != "$work"/* && $work != "$out"/* ]] ||
    fail 'WORK must be new; WORK and OUT must be separate'
mkdir -p -- "$(dirname "$work")" "$out"
[[ -z $(find "$out" -mindepth 1 -maxdepth 1 -print -quit) ]] || fail 'OUT must be empty'
[[ ${GITHUB_RUN_ID:-} =~ ^[1-9][0-9]*$ && ${GITHUB_RUN_ATTEMPT:-} =~ ^[1-9][0-9]*$ ]] ||
    fail 'set positive GITHUB_RUN_ID and GITHUB_RUN_ATTEMPT; do not reuse a build identity'
revision=$GITHUB_RUN_ID.$GITHUB_RUN_ATTEMPT
[[ ${GITHUB_SHA:-} =~ ^[0-9a-f]{40}$ ]] || fail 'GITHUB_SHA must identify the checked-out commit'
: "${BUILD_IMAGE:?pass the pinned OCI reference}"

# Bootstrap before Python is available. Require exactly one timestamp and check
# it against the parsed JSON after installing dependencies.
stamp=$(sed -nE 's/^[[:space:]]*"apt_snapshot"[[:space:]]*:[[:space:]]*"([0-9]{8}T[0-9]{6}Z)",?[[:space:]]*$/\1/p' sources.lock)
[[ $stamp =~ ^[0-9]{8}T[0-9]{6}Z$ ]] || fail 'expected one apt_snapshot timestamp in sources.lock'
space=$(dirname "$work")
free_kib() { df -Pk "$1" | awk 'END {print $4}'; }
sample() {
    printf '%s\t%s\t%s\t%s\t%s\t%s\n' "$(date -u +%FT%TZ)" "$1" "$SECONDS" \
        "$(free_kib "$space")" "$(free_kib "$out")" "$(awk '/^MemAvailable:/ {print $2}' /proc/meminfo)" >> "$out/resources.tsv"
}
printf 'utc\tstage\telapsed_s\twork_fs_free_KiB\tout_fs_free_KiB\thost_mem_available_KiB\n' > "$out/resources.tsv"
sample start
(while sleep 60; do sample sample; done) >/dev/null 2>&1 &
sampler=$!
finish() {
    status=$?
    kill "$sampler" 2>/dev/null || :
    wait "$sampler" 2>/dev/null || :
    sample "exit=$status"
}
trap finish EXIT
(( $(free_kib "$space") >= 10 * 1024 * 1024 )) || fail 'less than 10 GiB free on WORK filesystem before build'
bash scripts/trixie-deps.sh "$stamp"
python3 - "$stamp" "$BUILD_IMAGE" <<'PY'
import json, sys
with open("sources.lock") as lock:
    image = json.load(lock)["build_image"]
if sys.argv[1:] != [image["apt_snapshot"], image["reference"]]:
    sys.exit("Build environment declaration differs from sources.lock")
PY
[[ $(git rev-parse HEAD) == "$GITHUB_SHA" ]] || fail 'checked-out commit differs from declared source commit'
git --no-optional-locks diff --quiet HEAD -- || fail 'tracked build inputs differ from the archived commit'

jobs=$(nproc)
(( jobs <= 4 )) || jobs=4
export KBUILD_BUILD_USER=t2-kali KBUILD_BUILD_HOST=trixie-amd64
export KBUILD_DEBARCH=amd64 KDEB_CHANGELOG_DIST=trixie KDEB_SOURCENAME=linux-t2-kali
export DEBFULLNAME='T2 Kali kernel builder' DEBEMAIL=builder@localhost.invalid
export LOCALVERSION='' DPKG_DEB_COMPRESSOR_TYPE=zstd DPKG_DEB_THREADS_MAX=$jobs
{
    printf 'image=%s\njobs=%s\n' "$BUILD_IMAGE" "$jobs"
    cat /etc/os-release /etc/apt/t2-build.sources
    uname -a
    gcc --version
    ld --version
    dpkg-query -W -f='${binary:Package}\t${Version}\n'
} > "$out/build-environment.txt"
sample dependencies
python3 scripts/sources.py prepare "$work"
sample prepared
src=$work/linux obj=$work/obj
mkdir "$obj"
kernel_make=(make --no-print-directory -C "$src" O="$obj")
version=$("${kernel_make[@]}" -s kernelversion)
release=$version-t2-kali-$revision
export KDEB_PKGVERSION=$version-$revision
(( ${#release} <= 64 )) || fail 'kernel release exceeds UTS_RELEASE size'
(cd "$obj"; bash "$repo/scripts/configure-kernel.sh" "$src" "$repo/templates/default-config-debian" "-t2-kali-$revision")
# kernelrelease is a no-sync Kbuild target; prepare writes auto.conf before
# asking setlocalversion for an authoritative ABI in this new object tree.
"${kernel_make[@]}" -j"$jobs" prepare
actual=$("${kernel_make[@]}" -s kernelrelease)
[[ $actual == "$release" ]] || fail "generated ABI $actual differs from $release"
cp "$obj/.config" "$out/kernel.config"

# Archive the complete patched, still-clean source (Kbuild output is separate),
# the effective config, input provenance/licenses and the actual tracked recipe.
# This precedes compilation, so generated signing keys/objects are never assets.
mkdir "$work/recipe"
# Do not ship unrelated tracked files (or anything untracked) from a checkout.
git archive "$GITHUB_SHA" -- build.sh 'scripts/*.sh' 'scripts/*.py' \
    .github/workflows/build.yml templates/default-config-debian sources.lock \
    LICENSE README.md INSTALL.md PATCHES.md | tar -xf - -C "$work/recipe"
ln -s ../source-inputs/patches "$work/recipe/patches"
cat > "$work/REBUILD.txt" <<EOF
Corresponding source for $release ($KDEB_PKGVERSION), commit $GITHUB_SHA.
Extract in an empty directory. linux/ is the complete patched source: do NOT
reapply the patches in source-inputs/. recipe/ holds the downstream build files.
For the same build setup, run these commands from the extracted directory,
as root inside a fresh $BUILD_IMAGE amd64 container:

bash recipe/scripts/trixie-deps.sh '$stamp'
mkdir obj
cp kernel.config obj/.config
export LOCALVERSION='' KBUILD_BUILD_USER=t2-kali KBUILD_BUILD_HOST=trixie-amd64
export KBUILD_DEBARCH=amd64 KDEB_CHANGELOG_DIST=trixie KDEB_SOURCENAME=linux-t2-kali
export DEBFULLNAME='T2 Kali kernel builder' DEBEMAIL=builder@localhost.invalid
export KDEB_PKGVERSION='$KDEB_PKGVERSION' DPKG_DEB_COMPRESSOR_TYPE=zstd DPKG_DEB_THREADS_MAX=$jobs
make -C linux O="\$PWD/obj" olddefconfig
make -C linux O="\$PWD/obj" -j$jobs bindeb-pkg DPKG_FLAGS=-j$jobs

Use only linux-image-$release and linux-headers-$release; do not install
linux-libc-dev. For a new distributable candidate, use a Git checkout of the
downstream recipe and a new run/attempt rather than reusing this ABI.
No bit-identical rebuild claim.
EOF
tar --exclude='.git' -cf - -C "$work" linux source-inputs recipe REBUILD.txt -C "$out" kernel.config |
    zstd -q -T"$jobs" -3 -o "$out/corresponding-source-$release.tar.zst"
sample source_archived
(( $(free_kib "$space") >= 7 * 1024 * 1024 )) || fail 'less than 7 GiB free on WORK filesystem before compilation'
"${kernel_make[@]}" -j"$jobs" bindeb-pkg DPKG_FLAGS="-j$jobs"
sample packaged
[[ $(dpkg-parsechangelog -l"$obj/debian/changelog" -S Distribution) == trixie ]] || fail 'incorrect Debian changelog distribution'
cmp "$out/kernel.config" "$obj/.config"
for kind in image headers; do
    mv "$work/linux-$kind-${release}_${KDEB_PKGVERSION}_amd64.deb" "$out/"
done
bash scripts/inspect-packages.sh "$repo" "$work/probe" "$out" "$release" "$KDEB_PKGVERSION"
{
    printf 'source_commit=%s\nrun_id=%s\nrun_attempt=%s\nkernel_release=%s\ndebian_version=%s\n' \
        "$GITHUB_SHA" "$GITHUB_RUN_ID" "$GITHUB_RUN_ATTEMPT" "$release" "$KDEB_PKGVERSION"
    printf 'distribution=trixie\narchitecture=amd64\nbuild_image=%s\napt_snapshot=%s\njobs=%s\n' "$BUILD_IMAGE" "$stamp" "$jobs"
    printf 'elapsed_through_inspection_s=%s\nwork_KiB_before_cleanup=%s\n' "$SECONDS" "$(du -sk "$work" | cut -f1)"
    sha256sum sources.lock
    (cd "$out"; sha256sum kernel.config)
    printf '\nPatch order (also in corresponding source):\n'
    cat "$work/source-inputs/applied-series.json"
} > "$out/manifest.txt"
# WORK was required not to exist on entry and is exclusively build scratch.
# Release the objects, staging dirs, generated keys and download cache for QEMU.
rm -rf -- "$work"
sample cleaned
