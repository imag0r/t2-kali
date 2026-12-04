#!/bin/bash
# Entry point only for a disposable standard GitHub-hosted Ubuntu runner.
set -euo pipefail
: "${RUNNER_TEMP:?}" "${GITHUB_STEP_SUMMARY:?}"
export LC_ALL=C
job=$RUNNER_TEMP/t2-job
mkdir "$job"
started=$SECONDS
df -h "$job"
# The standard image preinstalls these SDKs; none is a Debian kernel dependency.
if (( $(df --output=avail -k "$job" | tail -1) < 30*1024*1024 )); then
  sudo rm -rf /usr/local/lib/android/sdk /usr/share/dotnet /usr/local/.ghcup
fi
df -h "$job"
BUILD_IMAGE=$(jq -er '.build_image.reference' sources.lock)
[[ $BUILD_IMAGE =~ ^docker.io/library/debian@sha256:[0-9a-f]{64}$ ]]
export BUILD_IMAGE
kvm=()
if [[ -c /dev/kvm ]]; then kvm+=(--device=/dev/kvm); fi
docker run --rm --platform linux/amd64 "${kvm[@]}" \
  -v "$PWD:/repo:ro" -v "$job:/job" -w /repo \
  -e BUILD_IMAGE -e GITHUB_RUN_ID -e GITHUB_RUN_ATTEMPT -e GITHUB_SHA \
  -e GIT_CONFIG_COUNT=1 -e GIT_CONFIG_KEY_0=safe.directory -e GIT_CONFIG_VALUE_0=/repo \
  "$BUILD_IMAGE" bash -euo pipefail -c '
    bash build.sh /job/work /job/out 2>&1 | tee /job/build.log
    bash scripts/smoke.sh /job/out 2>&1 | tee /job/smoke.log
    gzip -9 /job/build.log
    mv /job/build.log.gz /job/smoke.log /job/out/
    cp sources.lock PATCHES.md /job/out/
    cd /job/out
    sha256sum -- * > /job/checksums
    mv /job/checksums SHA256SUMS
    sha256sum --strict --check SHA256SUMS
  '
{
  printf 'Build, package checks and guest boots: %d minutes.\n\n' "$(((SECONDS-started)/60))"
  printf '```\n'; cat "$job/out/resources.tsv"; du -sh "$job/out"; df -h "$job"; printf '```\n'
} >> "$GITHUB_STEP_SUMMARY"
