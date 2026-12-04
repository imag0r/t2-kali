#!/bin/bash
# Runs only in the disposable Debian cloud guest, initially via NoCloud.
set -Eeuxo pipefail
PS4='+ guest:${LINENO}: '
export LC_ALL=C DEBIAN_FRONTEND=noninteractive
cd /var/lib/t2-smoke
phase=${1:-$(cat phase)}
trap 'echo "T2-SMOKE $phase FAIL at line $LINENO: $BASH_COMMAND" >&2' ERR
trap 'if (( $? != 0 )); then systemctl --no-block poweroff; fi' EXIT
source /etc/os-release
[[ $ID == debian && $VERSION_CODENAME == trixie && $(dpkg --print-architecture) == amd64 ]]
[[ $(cat /proc/1/comm) == systemd && -d /sys/firmware/efi ]]
printf 'Stage %s; booted %s, %s\n' "$phase" "$(uname -r)" "$PRETTY_NAME"

if [[ $phase == install ]]; then
  cp /mnt/seed/{release,version} .
  uname -r >stock
fi
release=$(cat release)
version=$(cat version)
stock=$(cat stock)
[[ $stock != "$release" ]]
image=linux-image-$release
headers=linux-headers-$release
cfg=/boot/grub/grub.cfg

installed() {
  [[ $(dpkg-query -W -f='${Status} ${Version} ${Architecture}' "$1") == "install ok installed $version amd64" ]]
}

grub_entry() {
  local uuid parent leaf
  uuid=$(grub-probe --target=fs_uuid /)
  parent="gnulinux-advanced-$uuid"
  leaf="gnulinux-$1-advanced-$uuid"
  grep -F -- "'$parent'" "$cfg" >/dev/null || return 1
  grep -F -- "'$leaf'" "$cfg" >/dev/null || return 1
  printf '%s>%s\n' "$parent" "$leaf"
}

case "$phase" in
  install)
    sha256sum "/boot/vmlinuz-$stock" >stock.sha256
    test -s "/boot/initrd.img-$stock"
    mkdir -p /etc/default/grub.d
    cat >/etc/default/grub.d/99-t2-smoke.cfg <<'EOF'
GRUB_DEFAULT=saved
GRUB_SAVEDEFAULT=false
GRUB_DISABLE_SUBMENU=false
GRUB_DISABLE_UUID=false
GRUB_TIMEOUT_STYLE=menu
GRUB_TIMEOUT=1
GRUB_CMDLINE_LINUX="$GRUB_CMDLINE_LINUX console=ttyS0,115200n8"
EOF
    update-grub
    old_entry=$(grub_entry "$stock")
    grub-set-default "$old_entry"
    apt=(apt-get -o Dir::Etc::sourcelist=/mnt/seed/test.sources -o Dir::Etc::sourceparts=-
      -o DPkg::Lock::Timeout=60 -o Dpkg::Use-Pty=0 -o Dpkg::Progress-Fancy=0
      -o APT::Color=0 -o Acquire::Retries=3)
    "${apt[@]}" update --error-on=any
    "${apt[@]}" install -y --no-install-recommends --no-remove podman uidmap dbus-user-session \
      busybox-static passt nftables /mnt/seed/headers.deb /mnt/seed/image.deb
    installed "$image"
    installed "$headers"
    sha256sum --check stock.sha256
    cmp /mnt/seed/kernel.config "/boot/config-$release"
    test -s "/boot/vmlinuz-$release"
    test -s "/boot/initrd.img-$release"
    test -s "/lib/modules/$release/modules.dep"
    test -f "/lib/modules/$release/build/Makefile"
    grep -Fx "#define UTS_RELEASE \"$release\"" "/lib/modules/$release/build/include/generated/utsrelease.h"
    # Do NOT run update-initramfs or update-grub here: it is the package hooks we test.
    grub-script-check "$cfg"
    candidate_entry=$(grub_entry "$release")
    [[ $(grub_entry "$stock") == "$old_entry" ]]
    grub-editenv - list | grep -Fx "saved_entry=$old_entry"
    grub-reboot "$candidate_entry"
    grub-editenv - list | grep -Fx "next_entry=$candidate_entry"
    useradd --create-home --shell /bin/bash smokeuser
    cat >/etc/systemd/system/t2-smoke.service <<'EOF'
[Unit]
Description=Verify the next T2 kernel smoke stage
After=systemd-user-sessions.service systemd-logind.service
[Service]
Type=oneshot
ExecStart=/bin/bash /var/lib/t2-smoke/guest.sh
StandardOutput=journal+console
StandardError=journal+console
TimeoutStartSec=7min
[Install]
WantedBy=multi-user.target
EOF
    echo candidate >phase
    systemctl enable t2-smoke.service
    ;;
  candidate)
    [[ $(uname -r) == "$release" ]]
    installed "$image"
    installed "$headers"
    [[ $(stat -fc %T /sys/fs/cgroup) == cgroup2fs ]]
    for controller in cpu memory pids; do grep -w "$controller" /sys/fs/cgroup/cgroup.controllers; done
    modinfo -k "$release" kvm_intel >/dev/null # Packaging only; no nested-KVM assertion.
    for module in cfg80211 mac80211 rtl8187 zd1211rw carl9170; do modinfo -k "$release" "$module" >/dev/null; done
    ip link add smoke0 type veth peer name smoke1
    ip link add smokebr type bridge
    ip link set smoke0 master smokebr
    nft add table inet smoke
    nft 'add chain inet smoke post { type nat hook postrouting priority srcnat; }'
    # Test native overlay mounts independently of Podman's storage driver selection.
    mkdir -p overlay/{lower,upper,work,merged}
    echo original >overlay/lower/item
    mount -t overlay overlay -o "lowerdir=$PWD/overlay/lower,upperdir=$PWD/overlay/upper,workdir=$PWD/overlay/work" overlay/merged
    echo changed >overlay/merged/item
    [[ $(cat overlay/lower/item) == original && $(cat overlay/upper/item) == changed ]]
    umount overlay/merged
    uid=$(id -u smokeuser)
    systemctl start "user@$uid.service"
    runuser -u smokeuser -- env HOME=/home/smokeuser XDG_RUNTIME_DIR="/run/user/$uid" \
      DBUS_SESSION_BUS_ADDRESS="unix:path=/run/user/$uid/bus" \
      systemd-run --user --pipe --wait --collect /bin/bash -seu -o pipefail -- "$release" <<'EOF'
cd "$HOME"
[[ $(id -u) != 0 && $(podman info --format '{{.Host.Security.Rootless}}') == true ]]
tar -C "$(dirname "$(command -v busybox)")" --transform='s|^busybox$|bin/busybox|' -cf - busybox \
  | podman import - localhost/t2-smoke:local
podman run --pull=never --rm --network=none --cap-drop=all --security-opt=no-new-privileges \
  --memory=64m --pids-limit=32 localhost/t2-smoke:local /bin/busybox sh -ec '
    [ "$(/bin/busybox uname -r)" = "$1" ]
    [ "$(/bin/busybox id -u)" = 0 ]
    [ "$(/bin/busybox cat /sys/fs/cgroup/memory.max)" = 67108864 ]
    [ "$(/bin/busybox cat /sys/fs/cgroup/pids.max)" = 32 ]
  ' sh "$1"
EOF
    # GRUB must have consumed next_entry; leave the saved stock default untouched.
    grub-editenv - list >grub.env
    grep -Fx "saved_entry=$(grub_entry "$stock")" grub.env
    if grep '^next_entry=.' grub.env; then echo 'one-shot GRUB entry still set' >&2; exit 1; fi
    echo rollback >phase
    ;;
  rollback)
    [[ $(uname -r) == "$stock" ]]
    sha256sum --check stock.sha256
    installed "$image"
    installed "$headers"
    # Also exercise removal hooks, but only after booting into the separate stock kernel.
    apt-get -y --no-download purge "$headers" "$image"
    [[ ! -e /boot/vmlinuz-$release && ! -e /boot/initrd.img-$release ]]
    if grub_entry "$release"; then echo 'stale candidate GRUB entry after purge' >&2; exit 1; fi
    grub_entry "$stock"
    sha256sum --check stock.sha256
    test -s "/boot/initrd.img-$stock"
    test -d "/lib/modules/$stock/kernel"
    ;;
  *) echo "unknown smoke phase: $phase" >&2; exit 2 ;;
esac
sync
printf '\nT2-SMOKE %s OK %s\n' "$phase" "$release"
systemctl --no-block poweroff
