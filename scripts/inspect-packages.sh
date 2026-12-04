#!/bin/bash
# Inspect the shipped .debs, not Kbuild's intermediate staging directories.
set -euo pipefail
repo=$1 probe=$2 out=$3 release=$4 version=$5
mkdir "$probe"
for kind in image headers; do
    name=linux-$kind-$release
    deb=$out/${name}_${version}_amd64.deb
    dpkg-deb --info "$deb"
    for field in Package Version Architecture Source; do
        case $field in
            Package) expected=$name;; Version) expected=$version;; Architecture) expected=amd64;; Source) expected=linux-t2-kali;;
        esac
        [[ $(dpkg-deb -f "$deb" "$field") == "$expected" ]] || { echo "Wrong $field in $deb" >&2; exit 1; }
    done
    for field in Conflicts Breaks Replaces Provides; do
        [[ -z $(dpkg-deb -f "$deb" "$field") ]] || { echo "Unexpected $field in $deb" >&2; exit 1; }
    done
    dpkg-deb -e "$deb" "$probe/$kind-control"
    deps=$(dpkg-deb -f "$deb" Depends)
    if [[ $kind == image ]]; then
        [[ $deps == *kmod* && $deps == *'initramfs-tools | linux-initramfs-tool'* ]]
        for script in preinst postinst prerm postrm; do
            hook=$probe/image-control/$script
            [[ -x $hook ]]
            grep -Fq 'export INITRD=Yes' "$hook"
            grep -Fq '/etc/kernel /usr/share/kernel' "$hook"
            grep -Fq "run-parts --arg=\"$release\" --arg=\"/boot/vmlinuz-$release\"" "$hook"
        done
        dpkg-deb --fsys-tarfile "$deb" | python3 "$repo/scripts/inspect-image.py" "$release" "$out/kernel.config"
    else
        for dep in build-essential libelf-dev libdw-dev libssl-dev; do [[ $deps == *"$dep"* ]]; done
        [[ -x $probe/headers-control/postinst ]]
        grep -Fq '/etc/kernel/header_postinst.d' "$probe/headers-control/postinst"
        dpkg-deb -x "$deb" "$probe/root"
    fi
done
headers=/usr/src/linux-headers-$release
other=$(find "$probe/root" ! -type d ! -path "$probe/root$headers/*" \
    ! -path "$probe/root/lib/modules/$release/build" \
    ! -path "$probe/root/usr/share/doc/linux-headers-$release/*" -print -quit)
[[ -z $other ]] || { echo "Unversioned or unexpected header payload: $other" >&2; exit 1; }
[[ $(readlink "$probe/root/lib/modules/$release/build") == "$headers" ]]
[[ $(cat "$probe/root$headers/include/config/kernel.release") == "$release" ]]
[[ -s $probe/root$headers/Module.symvers ]]

# Never install or load a probe module on the runner. Matching vermagic and
# a successful modpost demonstrate the exported header tree can serve DKMS.
mkdir "$probe/extmod"
printf '%s\n' 'obj-m := header_probe.o' > "$probe/extmod/Makefile"
cat > "$probe/extmod/header_probe.c" <<'EOF'
#include <linux/init.h>
#include <linux/module.h>
static int __init probe_start(void) { return 0; }
static void __exit probe_stop(void) { }
module_init(probe_start);
module_exit(probe_stop);
MODULE_LICENSE("GPL");
EOF
make -C "$probe/root$headers" M="$probe/extmod" modules
vermagic=$(modinfo -F vermagic "$probe/extmod/header_probe.ko")
[[ ${vermagic%% *} == "$release" ]]
printf 'External header probe built successfully; vermagic: %s\n' "$vermagic"
