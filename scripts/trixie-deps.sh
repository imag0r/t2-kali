#!/bin/bash
# Only for the disposable amd64 Docker build container. Smoke commands in
# that same container must keep using these signed, time-pinned sources.
set -euo pipefail
. /etc/os-release
[[ $EUID == 0 && -f /.dockerenv && $ID == debian && $VERSION_CODENAME == trixie && $(dpkg --print-architecture) == amd64 ]] || {
    echo 'Use a disposable Debian Trixie amd64 Docker container as root.' >&2; exit 1;
}
stamp=$1
[[ $stamp =~ ^[0-9]{8}T[0-9]{6}Z$ ]]
export DEBIAN_FRONTEND=noninteractive
cat > /etc/apt/apt.conf.d/99t2-build-snapshot <<'EOF'
Dir::Etc::sourcelist "t2-build.sources";
Dir::Etc::sourceparts "-";
APT::Update::Error-Mode "any";
EOF
set_sources() {
    cat > /etc/apt/t2-build.sources <<EOF
Types: deb
URIs: $1://snapshot.debian.org/archive/debian/$stamp/
Suites: trixie trixie-updates
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
Check-Valid-Until: no

Types: deb
URIs: $1://snapshot.debian.org/archive/debian-security/$stamp/
Suites: trixie-security
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
Check-Valid-Until: no
EOF
    apt-get update
}
# Slim OCI images need Debian-signed CA certificates before HTTPS works.
if [[ ! -s /etc/ssl/certs/ca-certificates.crt ]]; then
    set_sources http
    apt-get install -y --no-install-recommends ca-certificates
fi
set_sources https
apt-get install -y --no-install-recommends bc bison build-essential ca-certificates cpio \
    debhelper flex gcc-x86-64-linux-gnu git gpg gpgv kmod libdw-dev libelf-dev libssl-dev \
    openssl patch pkgconf python3 rsync xz-utils zstd
apt-get clean
