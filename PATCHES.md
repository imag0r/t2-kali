# What goes into the kernel

**Decision (3 December 2026, revised for the owner's authorized wireless-testing requirement): keep the T2 LTS hardware stack, port Kali's two active monitor/injection patches, and add one Debian packaging patch.** Kali in Distrobox uses this host kernel. Nothing installs a Kali repository, bypasses regulatory enforcement, grants a container access to host interfaces, or distributes firmware. Monitor/injection tests remain limited to owned or explicitly authorized radios and networks.

## Inputs and ordering

| Input | Reviewed revision and role |
| --- | --- |
| [T2 Debian/Ubuntu packaging, `LTS`](https://github.com/t2linux/T2-Debian-and-Ubuntu-Kernel/tree/8c54e255912b949462df98cd861dd4ba6944bfeb) | `8c54e255912b949462df98cd861dd4ba6944bfeb`. Conventional stable kernel, not XanMod. Its build script selects 6.18.66, selects the Debian template and overlays the numbered T2 patches. Keep the Debian configuration as the baseline; downstream config and packaging choices live in the build recipe. |
| [Linux 6.18.66](https://cdn.kernel.org/pub/linux/kernel/v6.x/linux-6.18.66.tar.xz) | 6.18 is marked `longterm` and not EOL in [kernel.org's release feed](https://www.kernel.org/releases.json). Lock the compressed SHA-256 from [kernel.org's checksum list](https://cdn.kernel.org/pub/linux/kernel/v6.x/sha256sums.asc); verify the matching developer signature over the **uncompressed** tar using [published stable maintainer fingerprints](https://www.kernel.org/signature.html). A candidate SHA from the mirror alone is not authority to build. |
| [T2 patch branch `6.18`](https://github.com/t2linux/linux-t2-patches/tree/315efa360952654bdf3b74f30d667afada2ef203) | `315efa360952654bdf3b74f30d667afada2ef203`; the snapshot's `version` says **6.18.65**, not 6.18.66. Pinned Git commit plus reviewed SHA-256 of its GitHub archive. A regenerated archive with different bytes fails verification; inspect before repinning. |
| Embedded drivers | [`t2bce` export](https://github.com/AdityaGarg8/t2bce/tree/5733d01d5d9bf9beb1f92840bcd5ac2a89dcd36d) `5733d01d5d9bf9beb1f92840bcd5ac2a89dcd36d`: all 39 exported file IDs in patch 1001 match the driver tree using its `export-kernel-tree.sh` layout. [`linux-apfs-rw`](https://github.com/linux-apfs/linux-apfs-rw/tree/e9bd164b346c1cfae8bf4cb199ee41eef3438e30) `e9bd164b346c1cfae8bf4cb199ee41eef3438e30`: the T2 snapshot records this revision in `apfs_ver`. Build the exported sources in the T2 patches, **not** either driver's current HEAD. Upstream heads are independent update signals, not interchangeable with included revisions. |
| Build environment | Official [Debian `trixie`](https://hub.docker.com/_/debian) linux/amd64 child manifest (not a floating tag or multiarch index); see `build_image.reference` in the lock. The lock also records the [Debian APT snapshot](https://snapshot.debian.org/) timestamp corresponding to the image tag's update time. Neither a lock nor a successful patch apply demonstrates bit-identical binaries. |

[`patches/series`](patches/series) is the complete application order, not a list of examples. `t2/` denotes a file in the pinned T2 snapshot. We preserve upstream's numbered order rather than choosing device-specific hunks out of dependent patches:

| Series IDs | What is being retained |
| --- | --- |
| 1001–1003 | BCE driver export, Kconfig/build integration and the 6.18 adaptation. Communication with T2-attached devices; no separate floating DKMS fetch. |
| 2008–2009 | i915 lane quirk for MacBookPro15,1 and Apple gmux iGPU selection. Preserve supported T2 family baseline; not a claim the 15,2 has a discrete GPU. |
| 3001–3009 | AppleSMC refactoring, MMIO access, fan support and battery charge limiting. |
| 4001, 4003–4004 | Apple HID/trackpad series, device routing and magicmouse support. Keep together rather than duplicating an unrelated touchscreen driver. |
| 5001, 7001 | Touch Bar default keyboard layer option; discard oversized BIOS framebuffers in i915. |
| 8001–8002 | Embedded APFS sources and in-tree build integration. No recommendation to write to valuable APFS media. |
| 9003, 9006 | Broadcom FullMAC D3 timeout handling and ND-offload workaround for BCM4355/4364. These address driver behavior; they do not replace the Mac's firmware. |
| `0001-kali-wifi-injection.patch` | Reviewed 6.18 port of Kali's active mac80211/cfg80211, ZD1211RW and RTL8187 changes. It preserves injected sequence numbers, avoids monitor-mode QoS rewriting and fragment/ACK handling that breaks injection, enables ZD1211 sniffer filtering, and permits monitor-channel changes while another virtual interface exists. The Kali 7.2 refresh accidentally invokes `ieee80211_set_qos_hdr()` unconditionally and then conditionally; this port calls it once outside monitor mode, matching the patch's stated intent. Generic wireless behavior changes make this a regression-sensitive downstream patch. |
| `0002-kali-carl9170-monitor-injection.patch` | Semantic port of Kali/`wireless-patches` commit `c46a994d…`: enables the AR9170 monitor frame filter and promiscuous sniffer flag without re-enabling hardware ACK-in-sniffer. Applicable only to CARL9170 devices with suitable firmware. |
| `0001-trixie-package-integration.patch` (last) | Local change to 6.18's `mkdebian`/`builddeb`: image/initramfs dependencies, header build dependencies and the header post-install hook for DKMS. No radio, security-default or driver changes. Recheck the two upstream scripts and package/upgrade smoke results on every kernel bump. |

Maintenance cost: the 23 T2 files are carried as a unit and are the main source of rebase and hardware regression risk; there is no locally maintained driver fork. Git must apply each patch with matching context (line offsets are OK; no fuzzy context, reverse, three-way merge or rejected hunks). Missing, duplicate and unlisted patches, or a newly introduced upstream `series`, stop preparation. A failed tree is never published as `WORK/linux`. The release source inputs retain the original T2 snapshot/patch text, downstream patches, ordered digests, kernel signature material and the APFS project's omitted top-level GPLv2 license. Individual kernel, T2 and embedded component authorship/SPDX/third-party notices remain in their files, including APFS's BSD and dual-license notices.

## Kali audit: distribution-specific difference, not the entire Debian quilt stack

Compared the [Kali packaging revision](https://gitlab.com/kalilinux/packages/linux/-/tree/5ba7bfa9bd6a4b2373500f5a41e60e3d1e10335e/debian/patches) and its [active series](https://gitlab.com/kalilinux/packages/linux/-/blob/5ba7bfa9bd6a4b2373500f5a41e60e3d1e10335e/debian/patches/series) against [the imported Debian `7.2.15-1` commit](https://gitlab.com/kalilinux/packages/linux/-/tree/b84df42449cb8cd2c7816e6a9168cc952cb26c7b/debian/patches). Kali's `kali/master` changelog says `7.2.15-1kali1`, **kali-experimental**; this is an audit of the requested packaging source, not an assertion that Rolling is running that binary. `kali/stable` is an old 3.18 packaging branch. The [straight diff](https://gitlab.com/kalilinux/packages/linux/-/compare/b84df42449cb8cd2c7816e6a9168cc952cb26c7b...5ba7bfa9bd6a4b2373500f5a41e60e3d1e10335e?straight=true) and comparison of the raw series reveal exactly **three additional active entries**. The [wireless-patches repository](https://gitlab.com/kalilinux/packages/wireless-patches/-/tree/2e0b25aab4d3f0ed3901e9f986586bd5094ec561) is monitored separately, not inferred from the packaging date.

| Kali-only input | Decision for MacBookPro15,2 / 6.18; backport cost if carried |
| --- | --- |
| `features/all/kali-wifi-injection.patch` (active) | **Include as `0001-kali-wifi-injection.patch`.** Required for the owner's authorized external-adapter monitor/injection workflow. Ported across mac80211/cfg80211, ZD1211RW and RTL8187; compile plus device testing is mandatory. It does not add injection to internal PCIe brcmfmac. |
| `features/all/wireless-carl9170-Enable-sniffer-mode-promisc-flag-t.patch` (active) | **Include as `0002-kali-carl9170-monitor-injection.patch`.** Required for AR9170 probe-response visibility during authorized injection tests. Compile plus CARL9170/firmware testing is mandatory. |
| `features/all/dwav-usb-mt-driver.patch` (active) | **Exclude.** ODROID/D-WAV USB multi-touch display driver, not a wireless or Apple input driver. More than 500 unrelated lines plus HID IDs/quirks/Kconfig. |
| `0001-wireless-carl9170-Enable-sniffer-mode-promisc-flag-t.patch` (standalone wireless repo) | **Represented by `0002-kali-carl9170-monitor-injection.patch`, not applied twice.** It is the same `c46a994d…` change as Kali's packaged CARL9170 patch. |
| `bugfix/all/Renable-CIFS.patch` (not in series) | **Exclude.** Legacy CIFS authentication, including weaker LANMAN hashes, not ordinary CIFS availability (`CIFS=m` already). Would require reviving older client internals and legacy-policy testing. |
| `bugfix/all/allocate-physically-contiguous-params.patch` (not in series) | **Exclude.** Old Azure/Hyper-V guest PCI passthrough fix, identified in its header as upstream `0de8ce3e…`. Not bare-metal Intel Mac hardware; do not backport a historical hypervisor patch. |
| `bugfix/arm64/arm64-vdso32-fix-broken-compat-vdso-build-warnings.patch` (not in series) | **Exclude.** Old ARM64 compat VDSO cross-build fix (upstream `e0de01aa…`), not an amd64 build issue. No ARM architecture maintenance here. |

The Debian baseline already supplies the other active entries. For completeness, the **existing Debian patch files whose bytes differ** in Kali are accounted for below. Except for `gitignore.patch`, the added/removed payload lines are the same as in the Debian import; a changed refresh/context/header does not make them new Kali features. None are imported or tested as 7.2→6.18 backports. Paths are relative to `debian/patches/` in the two linked revisions.

| Modified inherited file | Why not add it to this build |
| --- | --- |
| `debian/gitignore.patch` | Changed ignore-file hunk; relates to carrying Debian packaging in Git, not kernel functionality. |
| `debian/arch-sh4-fix-uimage-build.patch` | SH4 image build, unrelated architecture. |
| `debian/dfsg/arch-powerpc-platforms-8xx-ucode-disable.patch` | Debian repack/PowerPC microcode exclusion; not the signed kernel.org archive. |
| `debian/dfsg/drivers-media-dvb-dvb-usb-af9005-disable.patch` | Debian repack for a DVB USB device; not a T2 driver. |
| `debian/firmware_loader-log-direct-loading-failures-as-info-for-d-i.patch` | Debian Installer logging policy, not a missing Apple firmware fix. |
| `debian/iwlwifi-do-not-request-unreleased-firmware.patch` | Intel, not the internal Broadcom interface. |
| `debian/kernelvariables.patch` | Debian source package's build-variable conventions, not the upstream T2 `deb-pkg` family of scripts. |
| `debian/perf-traceevent-support-asciidoctor-for-documentatio.patch` | perf documentation build, not shipped here. |
| `debian/tools-perf-perf-read-vdso-in-libexec.patch` | perf userspace helper paths, not the image or headers. |
| `debian/uname-version-timestamp.patch` | Debian build stamp plumbing; local release/version provenance is managed by our packaging. |
| `debian/wireless-add-debian-wireless-regdb-certificates.patch` | Debian certificate integration, not a Kali-specific wireless fix. No new regulatory policy is selected. |
| `features/all/drivers-media-dvb-usb-af9005-request_firmware.patch` | Companion DVB firmware change; no target peripheral or Debian DFSG repack. |

The unchanged Debian entries (including security/runtime defaults and non-x86 architecture fixes) do not add wireless-testing capabilities and are not imported from the 7.2 quilt tree. The effective config must keep `CFG80211=m`, `MAC80211=m`, `RTL8187=m`, `ZD1211RW=m`, and `CARL9170=m`; the build fails if any drift. `BRCMFMAC=m`/`BRCMFMAC_PCIE=y` retain ordinary internal Wi-Fi, but neither selected Kali patch makes brcmfmac injection-capable. Firmware for an external adapter is a host runtime input and is not redistributed.

## When the lock changes

`python3 scripts/sources.py update candidate.lock` resolves the supported LTS point release, T2 packaging and patch heads, embedded-driver origins, both Kali sources and the official Trixie amd64 image independently. Diff that file against `sources.lock`. Discovery does not run upstream build scripts and cannot bless its own review. Reconcile changes as follows:

* **Recipe/template:** compare the upstream commits' `build.sh`, `patch_driver.sh`, `templates/default-config-debian`, `patches/` tree and `.github/workflows/kernel.yml`. Port relevant differences and update the inherited template. Only the point version is normalized in the recipe digest. A series change/EOL requires an explicit port.
* **T2/drivers:** inspect changed patch bodies and metadata, check license notices and upstream driver differences. A driver head ahead of the embedded source is informational; do not silently replace the export. Reconcile `patches/series` when inventory changes, including any new upstream order. Never discard a failing hunk.
* **Kali:** compare the new patch directory with its matching Debian base. `patch_tree` includes inactive patches and in-place modifications even when the active series text is identical. Separately compare the wireless repository. Update this audit with the reviewed revisions and decisions.
* After human review, update only the corresponding `reviewed` fingerprint(s) to the candidate observations. Use a fresh empty work directory for `python3 scripts/sources.py prepare WORK`; publish neither a lock nor a release simply because this succeeds. Build, smoke, and Mac tests remain separate gates.

Focused check: `python3 -m unittest discover -s tests -p test_sources.py` exercises a two-patch dependency inside a checkout, an intentional context conflict (expected `patch does not apply`, no later patch), duplicates and an unlisted upstream addition. Source preparation then applies all 26 patches in order to the pristine signed `v6.18.66` source. The hosted build compiles every enabled wireless module, but QEMU has no real Wi-Fi radio; physical monitor/injection validation remains mandatory.
