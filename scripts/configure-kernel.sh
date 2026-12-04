#!/bin/bash
# Run in a fresh Kbuild output directory (not in the source tree).
set -euo pipefail
src=$1 template=$2 suffix=$3
cp "$template" .config
config=("$src/scripts/config" --file .config)
t2=(T2BCE_CORE T2BCE_VHCI T2BCE_AUDIO T2BCE_DMA T2BCE_AVE HID_APPLETB_BL
    HID_APPLETB_KBD DRM_APPLETBDRM BT_HCIBCM4377 APFS_FS)
for symbol in "${t2[@]}"; do "${config[@]}" --module "$symbol"; done

# Keep the T2 Debian template and upstream Binder, brcmfmac and boot verbosity
# settings. No host firmware, initramfs, key or machine-specific cert paths.
"${config[@]}" --set-str LOCALVERSION "$suffix" --disable LOCALVERSION_AUTO \
    --set-str SYSTEM_TRUSTED_KEYS '' --set-str SYSTEM_REVOCATION_KEYS '' \
    --set-str MODULE_SIG_KEY certs/signing_key.pem --set-str EXTRA_FIRMWARE '' \
    --set-str INITRAMFS_SOURCE '' --enable ANDROID_BINDER_IPC --enable ANDROID_BINDERFS \
    --set-str ANDROID_BINDER_DEVICES 'binder,hwbinder,vndbinder' --enable BRCMDBG \
    --set-val CONSOLE_LOGLEVEL_DEFAULT 4 --set-val CONSOLE_LOGLEVEL_QUIET 1 \
    --set-val MESSAGE_LOGLEVEL_DEFAULT 4

# This single standard-runner build cannot afford a Debian-wide DWARF build.
# No BTF/CO-RE or debug package; leave the rest of the distro driver set alone.
"${config[@]}" --disable DEBUG_INFO_DWARF_TOOLCHAIN_DEFAULT --disable DEBUG_INFO_DWARF4 \
    --disable DEBUG_INFO_DWARF5 --disable DEBUG_INFO_BTF --disable DEBUG_INFO_BTF_MODULES \
    --enable DEBUG_INFO_NONE --disable MODULE_COMPRESS_XZ --enable MODULE_COMPRESS_ZSTD \
    --disable MODULE_FORCE_LOAD --disable MODULE_FORCE_UNLOAD
make -C "$src" O="$PWD" olddefconfig

require() { grep -Eq "^CONFIG_$1=($2)$" .config || { echo "Required CONFIG_$1=($2) not satisfied" >&2; exit 1; }; }
for symbol in "${t2[@]}"; do require "$symbol" m; done
for symbol in CFG80211 MAC80211 RTL8187 ZD1211RW CARL9170; do require "$symbol" m; done
for symbol in X86_64 EFI EFI_STUB EFI_PARTITION INTEL_IOMMU MODULES MODVERSIONS FW_LOADER \
    PCI BRCMFMAC_PCIE BRCMDBG BLK_DEV_INITRD RD_GZIP SERIAL_8250 SERIAL_8250_CONSOLE \
    DEVTMPFS PROC_FS SYSFS TMPFS TMPFS_POSIX_ACL NAMESPACES USER_NS PID_NS UTS_NS IPC_NS NET_NS \
    CGROUPS MEMCG CGROUP_PIDS CPUSETS CGROUP_SCHED BLK_CGROUP CGROUP_BPF BPF_SYSCALL \
    SECCOMP SECCOMP_FILTER ANDROID_BINDER_IPC ANDROID_BINDERFS DEBUG_INFO_NONE MODULE_COMPRESS_ZSTD; do
    require "$symbol" y
done
for symbol in BLK_DEV_NVME BRCMFMAC BT_BCM BT_HCIUART HID_APPLE HID_MAGICMOUSE SENSORS_APPLESMC \
    HID_SENSOR_ALS APPLE_GMUX USB_HID USB4 SND_PCM DRM_I915 DM_CRYPT VIRTIO_BLK VIRTIO_PCI EXT4_FS \
    OVERLAY_FS FUSE_FS VETH TUN BRIDGE NF_TABLES NF_CONNTRACK NF_NAT NFT_NAT NFT_MASQ KVM KVM_INTEL; do
    require "$symbol" 'y|m'
done
for symbol in EXTRA_FIRMWARE INITRAMFS_SOURCE; do require "$symbol" '""'; done
if grep -Eq '^CONFIG_(DEBUG_INFO|DEBUG_INFO_BTF|MODULE_FORCE_LOAD|MODULE_FORCE_UNLOAD)=y$' .config; then
    echo 'Debug build or forced module loading/unloading unexpectedly enabled' >&2; exit 1
fi
