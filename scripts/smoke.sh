#!/bin/bash
# Run in the disposable Trixie build container. No privileged mounts or loop devices.
set -euo pipefail
[[ $# == 1 ]] || { echo 'usage: bash scripts/smoke.sh OUT' >&2; exit 2; }
out=$(realpath -e -- "$1")
scripts=$(cd -- "$(dirname -- "$0")" && pwd)
shopt -s nullglob
images=("$out"/linux-image-*.deb)
headers=("$out"/linux-headers-*.deb)
(( ${#images[@]} == 1 && ${#headers[@]} == 1 )) || { echo 'expected one image and one headers .deb' >&2; exit 1; }
image=$(dpkg-deb -f "${images[0]}" Package)
release=${image#linux-image-}
[[ $image == linux-image-*-t2-kali-* && $(dpkg-deb -f "${headers[0]}" Package) == "linux-headers-$release" ]]
version=$(dpkg-deb -f "${images[0]}" Version)
[[ $(dpkg-deb -f "${headers[0]}" Version) == "$version" ]]
for deb in "${images[0]}" "${headers[0]}"; do
  dpkg-deb -f "$deb" Package Version Architecture Depends
  [[ $(dpkg-deb -f "$deb" Architecture) == amd64 ]]
done

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get -y --no-install-recommends install qemu-system-x86 qemu-utils ovmf genisoimage curl ca-certificates
# Put the expanding guest alongside (not inside) the artifact directory on the job volume.
tmp=$(mktemp -d -- "$(dirname -- "$out")/smoke.XXXXXXXX")
trap 'rm -rf -- "$tmp"' EXIT
cd "$tmp"
mkdir seed
ln -s "${images[0]}" seed/image.deb
ln -s "${headers[0]}" seed/headers.deb
ln -s "$out/kernel.config" seed/kernel.config
ln -s "$scripts/smoke-guest.sh" seed/guest.sh
printf '%s\n' "$release" >seed/release
printf '%s\n' "$version" >seed/version
snapshot=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["build_image"]["apt_snapshot"])' "$scripts/../sources.lock")
[[ $snapshot =~ ^[0-9]{8}T[0-9]{6}Z$ ]]
for archive in debian debian-security; do
  suite=trixie
  if [[ $archive == debian-security ]]; then suite=trixie-security; fi
  cat >>seed/test.sources <<EOF
Types: deb
URIs: https://snapshot.debian.org/archive/$archive/$snapshot/
Suites: $suite
Components: main
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
Check-Valid-Until: no

EOF
done
printf 'instance-id: t2-smoke\nlocal-hostname: t2-smoke\n' >seed/meta-data
cat >seed/user-data <<'EOF'
#!/bin/bash
set -eu
mkdir -p /mnt/seed /var/lib/t2-smoke
mount -o ro LABEL=cidata /mnt/seed
install -m 755 /mnt/seed/guest.sh /var/lib/t2-smoke/guest.sh
exec /bin/bash /var/lib/t2-smoke/guest.sh install
EOF
genisoimage -quiet -follow-links -rock -joliet -volid cidata -output seed.iso seed

# Keep the guest image no newer than the locked APT snapshot. A newer image can
# contain a security-updated runtime with an older -dev package in the snapshot,
# making an otherwise valid local kernel package impossible to install.
build=20261123-2671
base="https://cloud.debian.org/images/cloud/trixie/$build/debian-13-genericcloud-amd64-$build.qcow2"
digest=76488ba3bea2349cc595fedad7748b8ba98d6b36da398eaf2bbbae3db896ba1017d4ff41cd277926784cef2c1c11145a0d600f9b4afde9b8f174d698db0cda03
echo "QEMU base: $base (SHA512 $digest); guest APT snapshot: $snapshot"
curl --fail --location --silent --show-error --proto '=https' --proto-redir '=https' --max-time 360 -o guest.qcow2 "$base"
printf '%s  guest.qcow2\n' "$digest" | sha512sum --check --strict
qemu-img resize -f qcow2 guest.qcow2 8G
cp /usr/share/OVMF/OVMF_VARS_4M.fd vars.fd
accel=tcg
if [[ -r /dev/kvm && -w /dev/kvm ]]; then accel=kvm:tcg; fi
qemu-system-x86_64 --version
echo "Accelerator preference: $accel; guest release under test: $release"

boot() {
  local phase=$1 limit=$2 nic=$3 log="$out/serial-$1.log"
  printf 'Booting %s (deadline %s); serial: %s\n' "$phase" "$limit" "$log"
  # The first boot needs signed Debian packages. Later boots keep a NIC but
  # cannot route to the host or internet. No credentials, file shares or port forwards.
  timeout --kill-after=10s "$limit" qemu-system-x86_64 \
    -machine "q35,accel=$accel" -cpu max -m 3072 -smp 2 \
    -drive if=pflash,format=raw,readonly=on,file=/usr/share/OVMF/OVMF_CODE_4M.fd \
    -drive if=pflash,format=raw,file=vars.fd \
    -drive if=virtio,format=qcow2,file=guest.qcow2 \
    -drive if=virtio,format=raw,readonly=on,file=seed.iso \
    -nic "$nic" -boot order=c -display none -monitor none -no-reboot -serial "file:$log"
  # A QEMU exit code alone is not evidence of userspace or the intended boot.
  # cloud-init prefixes first-boot output; later systemd stages write the same
  # marker to the console. Match the literal marker without trusting QEMU exit.
  if ! grep -Fq -- "T2-SMOKE $phase OK $release" "$log"; then
    echo "No successful $phase result in $log" >&2; return 1
  fi
}
boot install 30m user,model=virtio-net-pci
boot candidate 8m user,model=virtio-net-pci,restrict=on
boot rollback 8m user,model=virtio-net-pci,restrict=on
