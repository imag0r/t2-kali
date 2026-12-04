# Trial and rollback on a T2 MacBook Pro

For Debian 13 (Trixie), amd64, already booting a **known-good upstream T2 kernel** on MacBookPro15,2 (2018 13-inch A1989), using GRUB and initramfs-tools. This is not a first-time Linux installation. A QEMU boot can test Debian package hooks, GRUB, containers and rollback; it cannot test an Apple keyboard at the disk-unlock prompt, the internal SSD, audio, radio firmware or suspend. Do not start if you cannot recover the machine locally.

## Before changing the Mac

1. Boot the known-good kernel. Record `uname -r` (call it `GOOD`), `cat /sys/class/dmi/id/product_name`, `dpkg --print-architecture`, `/etc/os-release`, the exact versioned GRUB entry, and the baseline for the checklist below. Check `findmnt /`, `findmnt -T /boot`, `findmnt /boot/efi`, `lsblk -f`, and `df -h / /boot /boot/efi /usr/src`. Ensure the intended ESP and any separate `/boot` are mounted. Allow space for **both** kernels, initramfs files, module trees, headers and temporary initramfs generation.
2. Have current, recoverable data backups, power, a USB keyboard, and tested T2-capable rescue media with access to the internal disk, unlock credentials and EFI boot picker. Make a **private offline backup** of the mounted EFI System Partition, bootloader config (`/etc/default/grub*`, `/etc/grub.d`, `/boot/grub`), known-good `/boot` files and `/lib/modules/$GOOD`, `/etc/initramfs-tools`, and your working firmware (`/usr/lib/firmware`, including extracted Apple/Broadcom files and symlinks). Save `sudo efibootmgr -v` privately for reference. Verify you can read the backup independently. Do not upload firmware, recovery keys, serial numbers or raw personal machine dumps.
3. Identify the owner with `dpkg-query -S "/boot/vmlinuz-$(uname -r)"`. Mark that **exact** image package (and separately installed known-good modules/headers, if any) manual with `sudo apt-mark manual PACKAGE`. Confirm `test -s "/boot/initrd.img-$(uname -r)"` and `test -d "/lib/modules/$(uname -r)/kernel"`. Do not remove the upstream T2 metapackage, run autoremove, or change Apple startup security, EFI boot order or signing policy for this test. GitHub attestations are **not** EFI kernel or module signatures; stop if the existing boot policy cannot boot the supplied kernel.

### Keep the known-good entry as the automatic default

The generic top GRUB entry normally tracks the newest kernel; **index `0` is not a rollback strategy**. While only using the known-good setup:

```bash
sudo grep -E '^[[:space:]]*(submenu|menuentry) ' /boot/grub/grub.cfg
sudo grub-editenv - list
```

Use the actual **versioned, non-recovery** entry for `GOOD` and its parent submenu (if present). Copy the quoted IDs following `$menuentry_id_option`, not their numeric positions. If the only choice is an unversioned entry, first enable submenus (`GRUB_DISABLE_SUBMENU=false` in your GRUB defaults), run `sudo update-grub`, and inspect the generated entries again.

Set the following in a local `/etc/default/grub.d/99-t2-trial.cfg` using `sudoedit`. Substitute the real IDs; if the versioned entry is at top level, omit `PARENT-ID>`. Do **not** edit generated `grub.cfg`.

```sh
GRUB_DEFAULT='PARENT-ID>VERSIONED-KNOWN-GOOD-ID'
GRUB_SAVEDEFAULT=false
GRUB_TIMEOUT_STYLE=menu
GRUB_TIMEOUT=10
```

Check there is no later config overriding this choice or pending one-time `next_entry` in the GRUB environment. If an intentional one-time boot is scheduled, resolve it first; `sudo grub-editenv - unset next_entry` clears it. Run `sudo update-grub` and `sudo grub-script-check /boot/grub/grub.cfg`. Check the generated `set default=` line contains your fixed entry. **Reboot now without touching the menu.** Confirm `uname -r` is `GOOD` and that you can access the GRUB menu and the USB keyboard. Stop if any of this fails. Keep this default during and after the trial.

## Authenticate one release, install exactly two packages

Use a published versioned candidate (or its promotion), not a moving “latest” link, a PR artifact, or an APT repository. In Bash on the Mac, use a fresh empty directory and a GitHub CLI with attestation support. Set `tag` to the exact release being tested. Keep this terminal and note the work directory, tag, digest, `GOOD`, `release` and package names for use after reboot.

```bash
set -euo pipefail
repo=imag0r/t2-kali
read -r -p 'Exact t2-kali-<run ID>.<attempt> tag: ' tag
[[ $tag =~ ^t2-kali-[0-9]+\.[0-9]+$ ]]
GOOD=$(uname -r)
dir=$(mktemp -d "$HOME/t2-trial.XXXXXXXX"); cd "$dir"
gh release view "$tag" --repo "$repo"
gh release verify "$tag" --repo "$repo"      # signed immutable tag and asset list
gh release download "$tag" --repo "$repo"
sha=$(gh api "repos/$repo/commits/$tag" --jq .sha)
gh attestation verify SHA256SUMS --repo "$repo" --deny-self-hosted-runners \
  --source-ref refs/heads/downstream --source-digest "$sha" \
  --signer-workflow "$repo/.github/workflows/candidate.yml"
sha256sum --check --strict SHA256SUMS
sha256sum SHA256SUMS                         # retain this exact manifest digest

# Select ONLY files listed in the authenticated manifest. Never apt install *.deb.
mapfile -t images < <(awk '$2 ~ /^linux-image-.*_amd64\.deb$/ {print $2}' SHA256SUMS)
mapfile -t heads  < <(awk '$2 ~ /^linux-headers-.*_amd64\.deb$/ {print $2}' SHA256SUMS)
(( ${#images[@]} == 1 && ${#heads[@]} == 1 ))
image=./${images[0]}; headers=./${heads[0]}
image_pkg=$(dpkg-deb -f "$image" Package); release=${image_pkg#linux-image-}
header_pkg=$(dpkg-deb -f "$headers" Package)
[[ $image_pkg == linux-image-*-t2-kali-"${tag#t2-kali-}" && $release != "$GOOD" ]]
[[ $header_pkg == "linux-headers-$release" ]]
[[ ! -e /boot/vmlinuz-$release && ! -e /lib/modules/$release && ! -e /usr/src/linux-headers-$release ]]
[[ $(dpkg-deb -f "$image" Architecture) == amd64 && $(dpkg-deb -f "$headers" Architecture) == amd64 ]]
[[ $(dpkg-deb -f "$image" Version) == "$(dpkg-deb -f "$headers" Version)" ]]
for pkg in "$headers" "$image"; do dpkg-deb -f "$pkg" Package Version Architecture Depends Installed-Size; done
printf 'Keep %s; trial %s\n' "$GOOD" "$release"
apt-get -s --no-remove install "$headers" "$image"
```

**Stop** on any verification error, wrong repo/signer/tag, missing checksum, architecture/version mismatch, existing candidate collision, insufficient space, or unexpected dependency changes. Review the build manifest, serial logs and `PATCHES.md`. Checksums alone do not authenticate a publisher. Use only the normal Debian host dependencies and the existing T2 setup; do not add Kali sources or import firmware from a release. The local image contains the kernel **and its modules**; there is no third modules package. When satisfied with the simulation, install just these same authenticated files (do not substitute shell globs):

```bash
sudo apt-get --no-remove install "$headers" "$image"
dpkg-query -W -f='${Package} ${Version} ${Status}\n' "$image_pkg" "$header_pkg"
[[ -s /boot/vmlinuz-$release && -s /boot/initrd.img-$release ]]
[[ -f /lib/modules/$release/build/Makefile && -s /lib/modules/$release/modules.dep ]]
[[ -s /boot/vmlinuz-$GOOD && -s /boot/initrd.img-$GOOD ]]
sudo grub-script-check /boot/grub/grub.cfg
sudo grep -E 'set default=|^[[:space:]]*(submenu|menuentry) ' /boot/grub/grub.cfg
sudo grub-editenv - list
```

Verify **both** versioned menu entries and the same fixed `GOOD` default. Review all postinst / initramfs output and `dkms status` if you use DKMS: each required module must be installed for the exact `$release`, not just for `GOOD`. On encrypted-root/internal-keyboard machines, compare `lsinitramfs /boot/initrd.img-$GOOD` with `lsinitramfs /boot/initrd.img-$release` and your existing `/etc/initramfs-tools/{modules,hooks}`. Check the T2 DMA/core/VHCI drivers (`t2bce_dma`, `t2bce_core`, `t2bce_vhci`), USB HID/Apple keyboard drivers, NVMe, root filesystem, cryptroot/keymap hooks and required firmware for your actual storage/unlock path. A driver compiled into `kernel.config` need not appear as a `.ko`. Stop and resolve missing modules, keys, firmware, initramfs or GRUB entries **before reboot**. Do not overwrite the fallback initramfs to fix the candidate.

Reboot **manually**, choose the candidate's exact versioned entry under Advanced options **for this boot only**, then check `uname -r` equals the recorded `release`. Do not set the candidate as saved/default and do not configure unattended deployment.

## Physical evidence and rollback drill

For each item record **known-good result, candidate result and any limitation** on the actual Mac. Use only owned/authorized devices and networks. A working baseline is more meaningful than a model-wide claim.

- [ ] Boot and, if applicable, unlock using the internal keyboard; internal SSD read/write, clean shutdown and reboot.
- [ ] Internal keyboard, trackpad, Touch Bar, keyboard/display backlight and display output.
- [ ] Internal Wi-Fi association/traffic and Bluetooth pairing/audio compared with baseline. For each intended external adapter, record `lsusb`, loaded driver/firmware, `iw list` monitor support, monitor-mode capture and an injection self-test against owned or explicitly authorized equipment. Confirm ordinary association still works afterward. The selected Kali changes target mac80211/cfg80211, RTL8187, ZD1211RW and CARL9170—not internal brcmfmac injection.
- [ ] Speakers (start quietly), microphone capture and webcam image.
- [ ] USB-C/Thunderbolt peripherals, external display and reconnect.
- [ ] Suspend/resume more than once, lid wake, input/network recovery, AC/battery charging and drain compared with baseline.
- [ ] Matching headers, required DKMS modules loaded, boot/initramfs and GRUB intact; compare relevant `journalctl -b -k` warnings with `GOOD`.
- [ ] As a normal user, test rootless Podman (`podman info`) and run a trusted image. Enter the existing Kali Distrobox, verify `uname -r` matches the host and run a normal application. With none set up yet, install `podman distrobox` **from Debian** and run `distrobox create --name kali-t2 --image docker.io/kalilinux/kali-rolling:latest`, then `distrobox enter kali-t2`. Install any Kali userspace packages **inside** that box only; do not grant broad privileges or treat Distrobox as a malware sandbox.
- [ ] If Kali tools must control a host wireless interface from Distrobox, use a dedicated test container and grant only the required host networking plus `NET_ADMIN`/`NET_RAW` access for the authorized session. Rootless defaults normally cannot administer the host radio. Do not make the general Kali box privileged; remove the dedicated container or access afterward.
- [ ] Check `/dev/kvm` access as the normal VM user and boot an existing trusted VM **with KVM acceleration**, not TCG. Record if unavailable.
- [ ] Reboot again without choosing the candidate. Confirm `uname -r` equals `GOOD` and the known-good hardware baseline is restored. This rollback boot is mandatory even for an otherwise successful candidate.

**If the candidate fails:** restart to the GRUB menu (use an external keyboard if needed), manually select the recorded `GOOD` entry if not already selected, then confirm `uname -r`. If GRUB itself is inaccessible, use the previously tested T2 rescue/EFI boot route and private backups; do not purge a kernel blindly from the failing boot. Once on `GOOD`, it is safe to leave the candidate installed with the fixed default. To remove it, use the **two exact package names recorded above**: first simulate `apt-get -s purge "$header_pkg" "$image_pkg"`, ensure no fallback, its modules or metapackage would be removed, then `sudo apt-get purge "$header_pkg" "$image_pkg"`. Never purge the running kernel. Confirm the fallback initramfs and GRUB entry still exist, run `sudo update-grub`, verify the fixed default and boot it again. Do not use `autoremove` as rollback.

**Promotion evidence:** put the release tag, lowercase SHA-256 of the attested `SHA256SUMS`, model, exact candidate and rollback `uname -r` outputs, checklist results and regressions/known limitations in an issue, discussion or pull request in this repository. Redact machine identifiers, SSIDs, addresses, keys and firmware. Report failures; do not promote on a missing or failed mandatory check. A maintainer may then manually promote **that tested build only**, using `tag`, `manifest_sha256`, the same-repository HTTPS `report_url`, and `tested=true`. A rebuilt package or different manifest requires a new trial. No stable status follows from CI alone.
