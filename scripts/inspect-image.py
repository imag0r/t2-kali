"""Inspect the actual data.tar stream without unpacking a second modules tree."""
import re
import sys
import tarfile
from pathlib import Path


def inspect(release, config_path):
    prefix = f"lib/modules/{release}/"
    needed_files = {f"boot/{name}-{release}" for name in ("vmlinuz", "System.map", "config")}
    needed_files.update(prefix + name for name in ("modules.dep", "modules.order", "modules.builtin"))
    needed_modules = {
        "t2bce_core", "t2bce_dma", "t2bce_vhci", "t2bce_audio", "t2bce_ave",
        "hid-appletb-bl", "hid-appletb-kbd", "appletbdrm", "hci_bcm4377", "apfs",
        "cfg80211", "mac80211", "rtl8187", "zd1211rw", "carl9170",
    }
    config = Path(config_path).read_bytes()
    count = 0
    with tarfile.open(mode="r|", fileobj=sys.stdin.buffer) as archive:
        for entry in archive:
            name = entry.name.removeprefix("./")
            if name.startswith("usr/lib/"):
                name = name[4:]  # usr-merged module paths are equivalent
            if name == "lib/firmware" or name.startswith("lib/firmware/"):
                raise ValueError(f"unexpected firmware in candidate: {entry.name}")
            if name.startswith("lib/modules/") and name.split("/")[2] != release:
                raise ValueError(f"foreign kernel ABI in candidate: {entry.name}")
            if not entry.isdir() and ("/../" in f"/{name}/" or
                    not (name in needed_files or name.startswith((
                        prefix, f"lib/linux-image-{release}/", f"usr/share/doc/linux-image-{release}/")))):
                raise ValueError(f"unversioned or unexpected image payload: {entry.name}")
            if not entry.isfile() or not entry.size:
                continue
            needed_files.discard(name)
            if name == f"boot/config-{release}" and config != archive.extractfile(entry).read():
                raise ValueError("packaged boot config does not match kernel.config")
            if name.startswith(prefix + "kernel/"):
                module = re.fullmatch(r"(.+)\.ko(?:\.(?:zst|xz|gz))?", name.rsplit("/", 1)[-1])
                if module:
                    count += 1
                    needed_modules.discard(module[1])
    # Tar readers stop at the end marker. Consume its block padding so the
    # dpkg-deb producer cannot see SIGPIPE in a pipefail-enabled shell.
    while sys.stdin.buffer.read(65536):
        pass
    if needed_files or needed_modules:
        raise ValueError(f"missing candidate payload: {sorted(needed_files | needed_modules)}")
    print(f"Image contains {count} versioned modules including the required T2 stack.")


if __name__ == "__main__":
    inspect(*sys.argv[1:])
