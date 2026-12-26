# T2 kernel for Debian 13 with Kali containers

This fork packages one amd64 kernel for the **MacBookPro15,2 (A1989)**. Debian Trixie owns the host, kernel, firmware and bootloader. Kali Rolling is optional userspace in rootless Podman/Distrobox; it does not supply the host kernel. **Do not add Kali APT sources to Debian.** Use a VM, not Distrobox, for untrusted software.

For a fresh MacBook installation (Debian 13, upstream T2 fallback, custom kernel, conditional hardware fixes and Kali Distrobox), follow [SETUP-MACBOOK.md](SETUP-MACBOOK.md). For strict candidate verification and rollback on an existing T2 Debian host, see [INSTALL.md](INSTALL.md). A green Actions build is evidence about a Debian VM, **not** about the internal SSD, keyboard, Wi-Fi, audio, suspend or recovery on a T2 Mac. Keep a known-good upstream T2 kernel installed.

## What is maintained

- `downstream` is based on the conventional [T2 LTS branch](https://github.com/t2linux/T2-Debian-and-Ubuntu-Kernel/tree/LTS), not Mainline or XanMod. The initial upstream packaging commit is `8c54e255912b949462df98cd861dd4ba6944bfeb` (Linux 6.18.66). Keep `upstream/LTS` unmodified for comparisons.
- **T2-only CI baseline:** upstream's [Trixie job at that exact packaging commit](https://github.com/t2linux/T2-Debian-and-Ubuntu-Kernel/actions/runs/46508746628/job/142166313756) succeeded in 1h 18m 51s on `ubuntu-latest`; its [release](https://github.com/t2linux/T2-Debian-and-Ubuntu-Kernel/releases/tag/v6.18.66-1) contains the matching `6.18.66-1-t2-trixie` amd64 image and headers. This establishes the comparison build, not success of our fork. Upstream fetched its T2 branch by HEAD, so do not assume a byte-identical patch set.
- [sources.lock](sources.lock) identifies our build inputs; [PATCHES.md](PATCHES.md) records the audit. The stack contains 23 numbered T2 patches, reviewed 6.18 ports of Kali's two active wireless-testing patches, and one Debian package-integration patch. It enables the mac80211/cfg80211, RTL8187, ZD1211RW and CARL9170 paths used by those patches; external adapters still need their Debian-host firmware. Kali's unrelated D-WAV touchscreen patch and the rest of Debian's quilt series are excluded.
- The build uses the upstream Debian config, T2 modules and Linux Debian packaging in a digest-pinned Trixie container. It disables expensive debug information to fit the runner; this sacrifices BTF/CO-RE tooling. Image, modules and headers share a build-specific kernel release. No `linux-libc-dev` or debug package is distributed.
- Each candidate carries corresponding source, effective config, locked inputs, patch audit, build environment, package checks and VM logs. Use the scripts at its exact tag for build instructions. Debian build dependencies come from a signed timestamped snapshot; the hosted runner image can change. This is **not** a claim of bit-for-bit reproducibility. Never commit or redistribute extracted Apple firmware.

## Build from Windows

Git for Windows, `gh` and an account with workflow access suffice. WSL, Docker Desktop and a local compiler are not required. In PowerShell:

```powershell
git clone --branch downstream https://github.com/imag0r/t2-kali.git
cd t2-kali
git remote add upstream https://github.com/t2linux/T2-Debian-and-Ubuntu-Kernel.git
$repo = 'imag0r/t2-kali'
gh workflow run build.yml -R $repo --ref downstream
gh run list -R $repo --workflow build.yml --limit 3
```

Use `gh run watch RUN_ID -R $repo --exit-status` and `gh run view RUN_ID -R $repo --log-failed`. The job summary records duration and disk measurements. Successful trusted builds retain `tested-RUN_ID.ATTEMPT` for **one day**; download with `gh run download RUN_ID -R $repo -n tested-RUN_ID.ATTEMPT`. These are CI artifacts, not stable releases. PR jobs cannot publish. Source, build, package or VM failures stop the pipeline; inspect the Actions log and failure artifact.

For optional patch investigation in WSL2 Debian, clone into its Linux filesystem (`~/src/t2-kali`), not `/mnt/c` or `/mnt/d`. Use `python3 -m unittest discover -s tests` there. Do not configure a self-hosted runner.

Routine builds run exclusively on public `ubuntu-24.04` x64 (standard: 4 CPUs, 16 GB RAM, 14 GB SSD; 6-hour platform job limit). CI measures real free space, reclaims only unused SDKs on the disposable VM, builds a single variant and uses no cache. No paid runners or storage are required by design. Set a zero-spend budget before enabling Actions; account storage is shared. Keep release binaries in Releases, not Actions or Pages. Recheck [runner hardware](https://docs.github.com/en/actions/reference/runners/github-hosted-runners), [job/storage limits](https://docs.github.com/en/actions/reference/limits) (Free: 500 MB artifact allowance, 10 GB cache) and [billing](https://docs.github.com/en/billing/concepts/product-billing/github-actions) when changing retention or visibility.

## Review an upstream update

`upstream-check.yml` runs weekly on the default branch, or use `gh workflow run upstream-check.yml -R $repo --ref downstream`. Enable fork workflows explicitly; [GitHub can disable schedules after inactivity](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows#schedule). The job is read-only. It logs discovery, compares `sources.lock`, and, on change, attempts the proposed patch stack and saves `source-proposal` for seven days, including on patch failure. A failure never changes published releases.

1. `gh run download RUN_ID -R $repo -n source-proposal -D proposal`. Inspect `proposal/sources.diff` and `discovery.txt`. Compare the actual LTS recipe, T2 configs, T2 patch contents/order and Kali diff at the old/new commits; a checksum update is **not** a compatibility review.
2. `git fetch upstream LTS`; `git switch -c review/sources`. Copy the reviewed lock from `proposal/`; explicitly port changed upstream config/build steps and update `PATCHES.md`. For conflicts, inspect the first failed hunk against the new tree. Fix or consciously drop a patch with a documented reason. Do not ignore a failed apply, accept fuzz, or silently reuse an old resolution.
3. Commit only the reviewed changes, push that branch to `origin`, and open a PR with `gh pr create -R $repo --base downstream`. A human-created PR triggers `build.yml`; no bot PR, PAT or token-trigger dependency. Review actual package checks, resource usage and boot logs before merge. The default-branch build after merge supplies release assets, not the PR job.

## Publish and promote (two separate owner decisions)

1. Protect `downstream`, restrict workflow edits and restrict the `stable` deployment environment to trusted maintainers/default branch. Enable **immutable releases** in repository settings before publishing. An administrator can check `gh api repos/imag0r/t2-kali/immutable-releases --jq .enabled`; only if it returns `true`, set `gh variable set IMMUTABLE_RELEASES_CONFIRMED -R $repo --body true`. Clear this variable if the policy changes. No long-lived signing key is needed.
2. Before the trusted artifact expires, run `gh workflow run candidate.yml -R $repo --ref downstream -f build_run=RUN_ID`. Only a successful `build.yml` run at the **current** downstream commit qualifies. The workflow authenticates the manifest via GitHub OIDC, publishes `t2-kali-RUN_ID.ATTEMPT` as a prerelease, and checks the immutable release. It never replaces an existing asset or marks a build stable. An interrupted draft requires inspection, not `--clobber`.
3. Verify the release, signer, checksums, install and roll back as described in [INSTALL.md](INSTALL.md). Record the tested manifest digest and per-device results. A digest by itself does not identify the publisher.
4. **Only after the Mac test and known-good reboot**, dispatch `promote.yml` on `downstream` with `tag`, `manifest_sha256`, `report_url` and `tested=true`. Use a report in an issue, PR or discussion of this fork. The gate checks the existing immutable prerelease, attestation, digest and asset list before editing only its release metadata. No checkout of candidate code for execution, no rebuild, no upload and no machine deployment.

## Optional signed APT repository on GitHub Pages

`.github/workflows/apt-pages.yml` builds a signed Debian APT repository from the fork's verified **immutable releases** and deploys it as a GitHub Pages Actions artifact (no binaries in git; compatible with immutable releases; hard-capped under Pages' 1 GB site limit):

- `trixie-candidate`: latest CI-verified candidate releases, marked `NotAutomatic: yes` and `ButAutomaticUpgrades: no` so `apt upgrade` never auto-installs untested builds, while `sudo apt install linux-image-<release> linux-headers-<release>` works directly.
- `trixie`: latest Mac-validated promoted stable releases plus the `linux-t2-kali` metapackage tracking the newest promoted image + headers pair.

One-time repository setup:

1. In GitHub **Settings -> Pages**, set **Source** to **GitHub Actions**.
2. Create an `apt-pages` deployment environment restricted to `downstream`, and store a dedicated GPG signing key in its `APT_GPG_PRIVATE_KEY` secret (plus `APT_GPG_PASSPHRASE` if passphrase-protected).
3. Run `gh workflow run apt-pages.yml -R $repo --ref downstream` manually, or set `gh variable set APT_PAGES_ENABLED -R $repo --body true` so `candidate.yml` and `promote.yml` refresh the APT repository automatically after publishing/promoting.

Configure Debian 13 on the MacBook:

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
```

Keep your upstream `linux-t2-lts` fallback kernel marked manual (`apt-mark manual`) and pinned in GRUB when testing candidates.

## Credits

- @Redecorating - thanks for editing the scripts and CI for Ubuntu
- @fishpm-anu - thanks for the kernel upgrade script
- @marcosfad - thanks for the original script for Ubuntu
- @MCMrARM - thanks for all RE work
- @ozbenh - thanks for submitting NVME patch
- @roadrunner2 - thanks for SPI (touchbar) driver
- @aunali1 - thanks for ArchLinux Kernel CI and active support
- @jamlam - thanks for providing the Correlium wifi patch
- @ppaulweber - thanks for keyboard and Macbook Air patches
- @mikeeq - thanks for the fedora kernel project and compilation scripts
