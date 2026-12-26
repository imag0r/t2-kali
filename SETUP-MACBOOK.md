# MacBookPro15,2 (A1989) Fresh Debian 13 + Custom Kernel + Kali Distrobox Guide

End-to-end installation and recovery guide for a 2018 13-inch MacBook Pro (`MacBookPro15,2`, A1989, EMC 3214, Apple T2) running **Debian 13 (Trixie) amd64** on the host, the custom `imag0r/t2-kali` kernel (`6.18.66` LTS + T2 stack + Kali wireless patches), and **Kali Rolling** inside rootless Podman/Distrobox.

For strict candidate authentication, GRUB rollback verification, and release promotion rules on an already-working T2 Debian host, see [INSTALL.md](INSTALL.md).

---

## 0. Prepare Before Touching the Mac

### 0.1 Build (and optionally publish) the custom kernel

CI artifacts from `build.yml` expire after **1 day**. Trigger a fresh build at the current `downstream` commit before starting:

```powershell
$repo = 'imag0r/t2-kali'
gh workflow run build.yml -R $repo --ref downstream
gh run list -R $repo --workflow build.yml --limit 3
gh run watch <RUN_ID> -R $repo --exit-status
```

Optional, recommended for attested downloads via [INSTALL.md](INSTALL.md):

1. In GitHub **Settings -> General -> Releases**, enable **Immutable releases**.
2. Confirm the setting and publish the tested prerelease before the 1-day artifact expires:

```powershell
gh api repos/imag0r/t2-kali/immutable-releases --jq .enabled   # must print: true
gh variable set IMMUTABLE_RELEASES_CONFIRMED -R $repo --body true
gh workflow run candidate.yml -R $repo --ref downstream -f build_run=<RUN_ID>
```

This creates tag `t2-kali-<RUN_ID>.<ATTEMPT>` with an OIDC-attested `SHA256SUMS`, matching image/headers `.deb` files, `kernel.config`, and corresponding source.

### 0.2 Hardware and media checklist

- **External USB keyboard and mouse:** standard Debian media does not include T2 internal input drivers.
- **Wired Ethernet:** prefer a simple standalone USB-C Ethernet adapter during installation. Multi-function USB-C hubs attached to the Intel JHL7540 Titan Ridge (`8086:15ec`) controllers can lose their Realtek `r8152` NIC across warm reboots (conditional fix in Section 5.2).
- **Debian 13 (Trixie) amd64 netinst ISO:** download from [debian.org](https://www.debian.org/download.en.html), verify its checksum/signature, and write raw to USB (always verify the exact target device before writing).
- **Separate offline USB backup:** store Apple firmware, EFI backups, and personal data separately from the internal EFI System Partition (ESP).

---

## 1. Pre-Install on the Mac (Firmware & Startup Security)

> **macOS Internet Recovery note:** Internet Recovery on T2 Macs can fail with `-2003F` (Wi-Fi) or `-1008F` (Ethernet; Apple documents retrying with `Option-Command-R` and temporarily disabling Activation Lock if required). Keep a verified offline firmware backup and recovery route before removing macOS.

1. **If macOS is still installed**, extract Apple Broadcom Wi-Fi/Bluetooth firmware first:
   ```bash
   curl -fsSL https://wiki.t2linux.org/tools/firmware.sh -o ~/Downloads/firmware.sh
   less ~/Downloads/firmware.sh   # inspect before executing
   bash ~/Downloads/firmware.sh
   ```
   Copy the extracted firmware both to the ESP **and** to your separate offline USB drive. Never commit proprietary Apple firmware to git.
2. **Startup Security Utility** (if not already configured): boot macOS Recovery (`Cmd+R`), open **Startup Security Utility**, and set:
   - **Secure Boot:** `No Security`
   - **Allowed Boot Media:** `Allow booting from external or removable media`
   GitHub attestations are not EFI Secure Boot signatures; do not re-enable a policy that blocks the Linux kernel.

---

## 2. Install Stock Debian 13 (Trixie)

1. Connect the external keyboard, mouse, wired Ethernet, and Debian Trixie USB drive.
2. Power on holding **Option** and choose **EFI Boot**.
   - **Conditional GRUB/NVRAM workaround:** only if the installer fails while installing GRUB, reboot the USB, press `e` on the installer entry, append `efi=noruntime` to the `linux` line, and press `F10`. Prefer the normal boot path when it succeeds.
3. Partition the internal NVMe drive:
   - Use **Manual partitioning** if preserving macOS or an ESP that holds extracted firmware.
   - Mount the existing ESP (verify partition first, typically `nvme0n1p1`) at `/boot/efi` **without formatting** it if it contains macOS or firmware backups.
   - Create `/` (`ext4` or `btrfs`). If using a separate `/boot`, allocate **at least 1.5-2 GB** so both the known-good upstream T2 kernel and the custom kernel + initramfs fit with room for `update-initramfs`.
   - **Do not** add Kali APT repositories to the Debian host.
4. Reboot without the USB stick, hold **Option**, select **EFI Boot**, and boot into Debian (still using external input and wired Ethernet).

---

## 3. Establish a Known-Good Upstream T2 Baseline

Keep a working upstream T2 LTS kernel installed as a permanent bootable fallback before trialing the custom kernel.

### 3.1 Add the upstream T2 Debian Trixie repository

```bash
sudo apt update
sudo apt install -y curl gpg ca-certificates gh jq git

curl -s --compressed "https://adityagarg8.github.io/t2-ubuntu-repo/KEY.gpg" \
  | gpg --dearmor | sudo tee /etc/apt/trusted.gpg.d/t2-ubuntu-repo.gpg >/dev/null
sudo curl -s --compressed -o /etc/apt/sources.list.d/t2.list \
  "https://adityagarg8.github.io/t2-ubuntu-repo/t2.list"

echo "deb [signed-by=/etc/apt/trusted.gpg.d/t2-ubuntu-repo.gpg] https://github.com/AdityaGarg8/t2-ubuntu-repo/releases/download/trixie ./" \
  | sudo tee -a /etc/apt/sources.list.d/t2.list

sudo apt update
sudo apt install -y linux-t2-lts apple-t2-audio-config tiny-dfr
```

- **Do not install** `apple-bce`, `apple-touchbar`, `applesmc-t2`, `apfs-dkms`, or `bcm5974-t2` alongside `linux-t2-lts` or the custom `t2-kali` kernel; those drivers are already built into the kernel packages.
- Prefer PipeWire for audio (and optionally `t2-dsp` for PipeWire speaker/mic DSP rather than deprecated `t2-apple-audio-dsp-*`). Test speakers at low volume first.

### 3.2 Configure T2 kernel parameters and initramfs modules

1. Append `intel_iommu=on iommu=pt pm_async=off` to `GRUB_CMDLINE_LINUX_DEFAULT` in `/etc/default/grub` (preserving existing flags).
2. Load `t2bce_vhci` on normal boot and include the T2 early-boot stack in initramfs (required for internal keyboard access at LUKS unlock or emergency shell):

```bash
echo t2bce_vhci | sudo tee /etc/modules-load.d/t2.conf

sudo tee -a /etc/initramfs-tools/modules >/dev/null <<'EOF'
# Built-in Apple T2 keyboard/USB bus for early boot / LUKS
t2bce_dma
t2bce_core
t2bce_vhci
EOF

sudo update-initramfs -u -k all
sudo update-grub
```

3. Silence recurring NetworkManager prompts for the internal T2 `cdc_ncm` USB-Ethernet interface (distinct from external Ethernet adapters):

```bash
sudo tee /etc/udev/rules.d/99-network-t2-ncm.rules >/dev/null <<'EOF'
SUBSYSTEM=="net", ACTION=="add", ATTR{address}=="ac:de:48:00:11:22", NAME="t2_ncm"
EOF

sudo tee /etc/NetworkManager/conf.d/99-network-t2-ncm.conf >/dev/null <<'EOF'
[main]
no-auto-default=t2_ncm
EOF
```

### 3.3 Restore Broadcom BCM4364/3 internal Wi-Fi & Bluetooth firmware

The intended driver is `brcmfmac`; **do not install `broadcom-wl`**.

- **From your ESP / offline backup:**
  ```bash
  findmnt /boot/efi
  ls -l /boot/efi/firmware.sh
  sudo bash /boot/efi/firmware.sh   # choose restore from EFI/backup
  ```
- **Without a saved backup:** follow [wiki.t2linux.org/guides/wifi-bluetooth/](https://wiki.t2linux.org/guides/wifi-bluetooth/) over Ethernet to extract firmware from an Apple recovery image.

Reboot into the upstream `linux-t2-lts` kernel and verify internal keyboard, trackpad, Wi-Fi (`sudo journalctl -k -b --grep=brcmfmac`, `ip -br link`, `rfkill list`), audio (`cat /proc/asound/cards`), and Touch Bar.

---

## 4. Pin the Known-Good Fallback & Install the Custom `t2-kali` Kernel

Perform these steps while booted into the working upstream T2 kernel.

### 4.1 Pin the fallback kernel and GRUB default

```bash
GOOD=$(uname -r)
sudo apt-mark manual "$(dpkg-query -S "/boot/vmlinuz-$GOOD" | cut -d: -f1)"
sudo grep -E '^[[:space:]]*(submenu|menuentry) ' /boot/grub/grub.cfg
sudo grub-editenv - list
```

Create `/etc/default/grub.d/99-t2-trial.cfg` using the exact quoted `$menuentry_id_option` IDs for `GOOD` (never numeric index `0`; omit `PARENT-ID>` if top-level):

```sh
GRUB_DEFAULT='PARENT-ID>VERSIONED-KNOWN-GOOD-ID'
GRUB_SAVEDEFAULT=false
GRUB_TIMEOUT_STYLE=menu
GRUB_TIMEOUT=10
```

Apply and verify automatic fallback before installing the candidate:

```bash
sudo grub-editenv - unset next_entry || true
sudo update-grub
sudo grub-script-check /boot/grub/grub.cfg
sudo grep 'set default=' /boot/grub/grub.cfg
```

Reboot once without touching GRUB and confirm `uname -r` equals `GOOD`.

### 4.2 Authenticate and install the custom kernel packages

**Path A — From an immutable GitHub prerelease (`candidate.yml`, recommended):**

```bash
set -euo pipefail
repo=imag0r/t2-kali
read -r -p 'Exact t2-kali-<run_id>.<attempt> tag: ' tag
[[ $tag =~ ^t2-kali-[0-9]+\.[0-9]+$ ]]
GOOD=$(uname -r)
dir=$(mktemp -d "$HOME/t2-trial.XXXXXXXX"); cd "$dir"

gh auth status   # run `gh auth login` first if needed
gh release verify "$tag" --repo "$repo"
gh release download "$tag" --repo "$repo"
sha=$(gh api "repos/$repo/commits/$tag" --jq .sha)
gh attestation verify SHA256SUMS --repo "$repo" --deny-self-hosted-runners \
  --source-ref refs/heads/downstream --source-digest "$sha" \
  --signer-workflow "$repo/.github/workflows/candidate.yml"
sha256sum --check --strict SHA256SUMS
sha256sum SHA256SUMS   # record this digest for promotion
```

**Path B — From the optional GitHub Pages APT repository (once enabled per `README.md`):**

```bash
sudo install -d -m 0755 /etc/apt/keyrings
curl -fsSL https://imag0r.github.io/t2-kali/KEY.gpg | sudo gpg --dearmor -o /etc/apt/keyrings/t2-kali.gpg
sudo chmod 0644 /etc/apt/keyrings/t2-kali.gpg

sudo tee /etc/apt/sources.list.d/t2-kali.sources >/dev/null <<'EOF'
Types: deb
URIs: https://imag0r.github.io/t2-kali
Suites: trixie trixie-candidate
Components: main
Architectures: amd64
Signed-By: /etc/apt/keyrings/t2-kali.gpg
EOF

sudo apt update
# Candidate suite has NotAutomatic: yes — install an exact candidate by version:
apt-cache madison linux-t2-kali
sudo apt install linux-image-6.18.66-t2-kali-<RUN_ID>.<ATTEMPT> linux-headers-6.18.66-t2-kali-<RUN_ID>.<ATTEMPT>
# After promoting a Mac-tested release to stable, track updates with:
# sudo apt install linux-t2-kali
```

**Path C — Directly from a fresh 1-day `build.yml` artifact (or local USB `/mnt/usb/t2-kali`):**

```bash
set -euo pipefail
repo=imag0r/t2-kali
GOOD=$(uname -r)
dir=$(mktemp -d "$HOME/t2-trial.XXXXXXXX"); cd "$dir"
gh run download <RUN_ID> -R "$repo" -n tested-<RUN_ID>.<ATTEMPT>
sha256sum --check --strict SHA256SUMS
```

**Dry-run, install, and verify both paths:**

```bash
mapfile -t images < <(awk '$2 ~ /^linux-image-.*_amd64\.deb$/ {print $2}' SHA256SUMS)
mapfile -t heads  < <(awk '$2 ~ /^linux-headers-.*_amd64\.deb$/ {print $2}' SHA256SUMS)
(( ${#images[@]} == 1 && ${#heads[@]} == 1 ))
image=./${images[0]}; headers=./${heads[0]}
image_pkg=$(dpkg-deb -f "$image" Package); release=${image_pkg#linux-image-}
header_pkg=$(dpkg-deb -f "$headers" Package)
[[ $release != "$GOOD" && $header_pkg == "linux-headers-$release" ]]

apt-get -s --no-remove install "$headers" "$image"
sudo apt-get --no-remove install "$headers" "$image"

[[ -s /boot/vmlinuz-$release && -s /boot/initrd.img-$release ]]
[[ -s /boot/vmlinuz-$GOOD && -s /boot/initrd.img-$GOOD ]]
[[ -f /lib/modules/$release/build/Makefile && -s /lib/modules/$release/modules.dep ]]
lsinitramfs "/boot/initrd.img-$release" | grep -E 't2bce_(dma|core|vhci)|hid-apple|nvme|crypt'
sudo grub-script-check /boot/grub/grub.cfg
sudo grep -E 'set default=|^[[:space:]]*(submenu|menuentry) ' /boot/grub/grub.cfg
```

### 4.3 Boot the candidate kernel and confirm required modules

Reboot manually, enter **Advanced options for Debian GNU/Linux**, select the exact `6.18.66-t2-kali-<RUN_ID>.<ATTEMPT>` entry for this boot only, and verify:

```bash
uname -r
for m in t2bce_core t2bce_dma t2bce_vhci t2bce_audio appletbdrm hid-appletb-kbd \
         cfg80211 mac80211 rtl8187 zd1211rw carl9170; do
  modinfo "$m" >/dev/null && echo "OK: $m"
done
```

---

## 5. Conditional Hardware Workarounds (Apply Only If Reproduced)

Test normal behavior on `6.18.66-t2-kali-...` first. Do not apply old workarounds unless the symptom still reproduces.

### 5.1 Touch Bar (`appletbdrm` and `tiny-dfr`)

Check status first:

```bash
ls -l /dev/tiny_dfr* /dev/dri/
sudo systemctl status tiny-dfr.service --no-pager
sudo journalctl -k -b --grep=appletbdrm
```

- **Missing shared libraries on minimal Debian:**
  ```bash
  ldd "$(command -v tiny-dfr)" | grep 'not found'
  sudo apt install -y libfontconfig1 librsvg2-2 libinput10
  sudo systemctl restart tiny-dfr.service
  ```
- **`appletbdrm` loaded but `/dev/tiny_dfr*` missing (`dev-tiny_dfr_display.device` failed):** switch the Touch Bar Display USB device (`05ac:8302`) from configuration `0` to `2` dynamically (never hardcode a bus address):
  ```bash
  for d in /sys/bus/usb/devices/*; do
    [ -r "$d/idVendor" ] && [ -r "$d/idProduct" ] || continue
    if [ "$(cat "$d/idVendor")" = 05ac ] && [ "$(cat "$d/idProduct")" = 8302 ]; then
      echo "$d: bConfigurationValue=$(cat "$d/bConfigurationValue")"
      echo 0 | sudo tee "$d/bConfigurationValue"
      sleep 1
      echo 2 | sudo tee "$d/bConfigurationValue"
    fi
  done
  sleep 3
  sudo systemctl restart tiny-dfr.service
  ```

### 5.2 USB-C Hub / Realtek Ethernet Disappearing After Reboot (`8086:15ec`)

Verify across cold boots and warm reboots first (`lsusb -t`, `ip -br link`, `sudo journalctl -k -b --grep='xhci|r8152|r8153'`).

**Only if the USB3 hub / Realtek NIC fails to enumerate after reboot:**

1. Test runtime power control dynamically on the Intel Titan Ridge (`8086:15ec`) controllers:
   ```bash
   for d in /sys/bus/pci/devices/*; do
     [ "$(cat "$d/vendor" 2>/dev/null)" = 0x8086 ] &&
     [ "$(cat "$d/device" 2>/dev/null)" = 0x15ec ] || continue
     echo on | sudo tee "$d/power/control"
   done
   ```
2. If that restores USB3 and `r8152`, persist it with a targeted udev rule (remove the file to restore `auto` and save idle battery power):
   ```bash
   sudo tee /etc/udev/rules.d/99-t2-titan-ridge-usb.rules >/dev/null <<'EOF'
   SUBSYSTEM=="pci", ATTR{vendor}=="0x8086", ATTR{device}=="0x15ec", ATTR{power/control}="on"
   EOF
   sudo udevadm control --reload-rules
   sudo udevadm trigger --subsystem-match=pci --attr-match=vendor=0x8086 --attr-match=device=0x15ec
   ```

### 5.3 Suspend / Resume (Open Upstream Limitation)

- Do **not** install old `apple-bce` unload hooks; `t2bce` manages suspend/resume internally.
- Test suspend once unplugged from external USB hubs and once with the hub connected, inspecting:
  ```bash
  cat /sys/power/mem_sleep
  cat /proc/acpi/wakeup
  sudo journalctl -k -b --grep='PM:|suspend|resume|wake|xhci|root hub|t2bce|appletbdrm'
  ```
- **Only if Touch Bar stops after an otherwise working resume**, install a bounded restart hook:
  ```bash
  sudo install -d -m 0755 /usr/lib/systemd/system-sleep
  sudo tee /usr/lib/systemd/system-sleep/99-tiny-dfr-resume >/dev/null <<'EOF'
  #!/bin/sh
  if [ "$1" = "post" ]; then
      sleep 2
      systemctl --no-block restart tiny-dfr.service
  fi
  EOF
  sudo chmod 0755 /usr/lib/systemd/system-sleep/99-tiny-dfr-resume
  ```
- Until sustained suspend is verified without immediate wake, shut down the laptop for transport instead of relying on lid sleep.

---

## 6. Install Kali Rolling in Podman + Distrobox

Debian Trixie owns the host kernel, firmware, and APT sources. Kali Rolling runs strictly inside containers.

### 6.1 Install host container tooling (from Debian Trixie only)

```bash
sudo apt update
sudo apt install -y podman distrobox uidmap slirp4netns fuse-overlayfs
podman info --format '{{.Host.Security.Rootless}}'
```

### 6.2 Daily-driver Kali container (rootless, unprivileged)

```bash
distrobox create --name kali-t2 --image docker.io/kalilinux/kali-rolling:latest
distrobox enter kali-t2
```

Inside `kali-t2`:

```bash
uname -r   # must match the host 6.18.66-t2-kali-... kernel
sudo apt update
sudo apt install -y kali-linux-headless   # or only the specific tools you need
```

> **Isolation boundary:** Distrobox shares the host kernel, home directory, and session services. It is not a malware sandbox; use a KVM/QEMU virtual machine on Debian for untrusted software.

### 6.3 Authorized external Wi-Fi adapter testing with Kali

- **Install adapter firmware on the Debian host**, not inside the container (for example Debian's `firmware-atheros` for `carl9170`, `firmware-zd1211` for `zd1211rw`, `firmware-realtek` if needed; enable Debian `non-free-firmware` if required, never Kali APT).
- The internal Broadcom `brcmfmac` interface is for normal connectivity; the integrated Kali patches target `mac80211`/`cfg80211`, `rtl8187`, `zd1211rw`, and `carl9170`.
- Rootless Distrobox cannot administer host wireless interfaces. Keep `kali-t2` rootless, and create a **separate, dedicated rootful wireless-testing container** only for authorized sessions with minimal network capabilities (`NET_ADMIN`, `NET_RAW`, host network):

```bash
distrobox create --root --name kali-wifi \
  --image docker.io/kalilinux/kali-rolling:latest \
  --additional-flags "--network=host --cap-add=NET_ADMIN --cap-add=NET_RAW"
distrobox enter --root kali-wifi
```

Inside `kali-wifi`, install wireless utilities (`sudo apt update && sudo apt install -y iw aircrack-ng tcpdump wireshark-common`) and validate on owned or explicitly authorized hardware/networks (`lsusb`, `iw list`, monitor capture, injection test). Remove the dedicated container when finished (`distrobox rm --root kali-wifi`).

---

## 7. Mandatory Rollback Drill & Optional Promotion

1. Run through the full hardware checklist in [INSTALL.md](INSTALL.md) (NVMe, internal input/Touch Bar, Wi-Fi/Bluetooth, audio, external USB-C/Ethernet, external Wi-Fi adapter, Podman/Distrobox, KVM if used, suspend observations).
2. **Reboot without touching GRUB** and confirm `uname -r` returns cleanly to `GOOD` (upstream `linux-t2-lts`).
3. Only after every required check passes, optionally update `/etc/default/grub.d/99-t2-trial.cfg` to default to the tested `6.18.66-t2-kali-...` entry while keeping `GOOD` installed and selectable.
4. If you published an immutable candidate via `candidate.yml`, post your redacted results and `SHA256SUMS` SHA-256 in an issue, discussion, or PR on `imag0r/t2-kali`, then manually dispatch `promote.yml` with `tag`, `manifest_sha256`, `report_url`, and `tested=true`.
