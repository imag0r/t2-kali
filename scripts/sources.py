#!/usr/bin/env python3
"""Discover upstream candidates or prepare the reviewed sources. Never publish."""
import argparse
from datetime import datetime
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.parse import quote
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
LOCK = ROOT / 'sources.lock'
PACKAGING = 't2linux/T2-Debian-and-Ubuntu-Kernel'
T2 = 't2linux/linux-t2-patches'
APFS = 'linux-apfs/linux-apfs-rw'
BCE = 'AdityaGarg8/t2bce'
KERNEL = 'https://cdn.kernel.org/pub/linux/kernel'
# Greg Kroah-Hartman and Sasha Levin, https://www.kernel.org/signature.html
# WKD key files are untrusted until the verified primary fingerprint matches.
SIGNERS = {
    '647F28654894E3BD457199BE38DBBDC86092693E': 'e3n9xnm94c5apezqnj1pmrfuaoyfm8cf',
    'E27E5D8A3403A2EF66873BBCDEA66FF797772CDC': '7j1cnb5wfkj3ts7cgy4xz1gwsz9xs5mj',
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def get(url):
    return urlopen(Request(url, headers={'User-Agent': 't2-kali-source-manager/1'}), timeout=90)


def data(url):
    with get(url) as response:
        return response.read()


def api(url):
    return json.loads(data(url))


def sha(data_bytes):
    return hashlib.sha256(data_bytes).hexdigest()


def digest_file(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def rev(value):
    require(re.fullmatch('[0-9a-f]{40}', value), f'not an immutable Git object: {value}')
    return value


def raw(repo, commit, name):
    return data(f'https://raw.githubusercontent.com/{repo}/{rev(commit)}/{name}')


def gh_head(repo, branch='HEAD'):
    return rev(api(f'https://api.github.com/repos/{repo}/commits/{quote(branch, safe="")}')['sha'])


def archive_url(commit):
    return f'https://codeload.github.com/{T2}/tar.gz/{rev(commit)}'


def value(text, pattern, what):
    matches = re.findall(pattern, text, re.MULTILINE)
    require(len(matches) == 1, f'expected one {what}; upstream layout changed')
    return matches[0]


def point(version, series):
    require(re.fullmatch(re.escape(series) + r'\.\d+', version),
            f'{version} is outside reviewed {series}.x series; manual port required')
    return version


def kernel_url(version):
    require(re.fullmatch(r'\d+\.\d+\.\d+', version), f'invalid release: {version}')
    return f'{KERNEL}/v{version.split(".")[0]}.x/linux-{version}.tar.xz'


def kernel_update(k):
    series = k['series']
    rows = [r for r in api('https://www.kernel.org/releases.json')['releases']
            if r['version'].startswith(series + '.') and r['moniker'] == 'longterm' and not r['iseol']]
    require(len(rows) == 1, f'no single supported LTS {series}.x; manual series review required')
    version = point(rows[0]['version'], series)
    require(int(version.split('.')[-1]) >= int(k['version'].split('.')[-1]), 'kernel downgrade refused')
    url = kernel_url(version)
    require(rows[0]['source'] == url, 'kernel.org release URL layout changed')
    directory, name = url.rsplit('/', 1)
    sums = data(directory + '/sha256sums.asc').decode('ascii')
    checksum = value(sums, r'^([0-9a-f]{64}) [ *]' + re.escape(name) + '$', name)
    k.update(version=version, url=url, sha256=checksum)


def packaging_update(pkg, series):
    commit = gh_head(PACKAGING, pkg['branch'])
    build = raw(PACKAGING, commit, 'build.sh')
    pattern = rb'^KERNEL_VERSION=(\d+\.\d+\.\d+)$'
    version = point(value(build, pattern, 'KERNEL_VERSION').decode(), series)
    driver = raw(PACKAGING, commit, 'patch_driver.sh')
    require(value(driver, rb'^T2_PATCHES_BRANCH_NAME=(\S+)$', 'T2 patch branch').decode() == series,
            'upstream packaging changed T2 patch branch')
    config = sha(raw(PACKAGING, commit, 'templates/default-config-debian'))
    # build.sh copies every local patch. A new packaging patch or a change in
    # its CI invocation must not slip past review just because build.sh didn't move.
    root = api(f'https://api.github.com/repos/{PACKAGING}/git/trees/{commit}')
    patch_dirs = [e['sha'] for e in root['tree'] if e['path'] == 'patches' and e['type'] == 'tree']
    require(not root['truncated'] and len(patch_dirs) == 1, 'upstream packaging patch directory changed')
    hashes = {'build.sh': sha(re.sub(pattern, b'KERNEL_VERSION=<point-release>', build, flags=re.M)),
              'patch_driver.sh': sha(driver), 'templates/default-config-debian': config,
              'patches/': rev(patch_dirs[0]), '.github/workflows/kernel.yml': sha(raw(PACKAGING, commit, '.github/workflows/kernel.yml'))}
    pkg.update(commit=commit, kernel_version=version,
               recipe_sha256=sha(json.dumps(hashes, sort_keys=True).encode()), debian_config_sha256=config)


def bce_matches(commit, patch):
    # The exported driver has kernel/ Makefiles/Kconfig and otherwise verbatim
    # C/header blobs. The leading 'From' in format-patch is NOT its source rev.
    tree = api(f'https://api.github.com/repos/{BCE}/git/trees/{rev(commit)}?recursive=1')
    require(not tree['truncated'], 'incomplete t2bce source tree')
    ids = {e['path']: e['sha'] for e in tree['tree'] if e['type'] == 'blob'}
    files = re.findall(rb'^diff --git a/[^\n]+ b/drivers/staging/t2bce/([^\n]+)\n'
                       rb'new file mode [0-7]+\nindex 0+\.\.([0-9a-f]{7,40})$', patch, re.M)
    require(files and len(files) == patch.count(b'\ndiff --git '), 't2bce export format changed')
    for path, obj in files:
        path = path.decode()
        if path.rsplit('/', 1)[-1] in ('Kconfig', 'Makefile'):
            path = 'kernel/' + path
        if not ids.get(path, '').startswith(obj.decode()):
            return False
    return True


def t2_update(t2, drivers, series):
    require(t2['branch'] == series, 'T2 branch must match kernel series')
    commit = gh_head(T2, series)
    archive = data(archive_url(commit))
    with tarfile.open(fileobj=io.BytesIO(archive), mode='r:gz') as tf:
        def member(name):
            return tf.extractfile(f'linux-t2-patches-{commit}/{name}').read()
        version = point(value(member('version').decode(), r'^KVER=(\S+)$', 'T2 kernel base'), series)
        apfs = rev(value(member('apfs_ver').decode(), r'^CURRENT_HASH=([0-9a-f]+)$', 'APFS source pin'))
        patch = member('1001-Add-t2bce-driver-stack.patch')
    t2.update(commit=commit, archive_sha256=sha(archive), patch_base_version=version)
    bce = drivers['t2bce']
    head = gh_head(BCE)
    for candidate in dict.fromkeys([head, bce['included_commit']]):
        if bce_matches(candidate, patch):
            break
    else:
        raise ValueError('cannot identify t2bce export; inspect T2 source and set verified included_commit')
    bce.update(included_commit=candidate, upstream_head=head)
    drivers['linux-apfs-rw'].update(included_commit=apfs, upstream_head=gh_head(APFS),
                                    license_sha256=sha(raw(APFS, apfs, 'LICENSE')))


def kali_update(kali):
    for name, record in kali.items():
        project = 'https://gitlab.com/api/v4/projects/kalilinux%2Fpackages%2F' + name
        branch = quote(record['branch'], safe='')
        commit = rev(api(f'{project}/repository/branches/{branch}')['commit']['id'])
        record['commit'] = commit
        if name == 'linux':
            # Exact directory object: catches edited/added/inactive patches, not
            # just changes to the series text. Look up by path, not tree order.
            for page in range(1, sys.maxsize):
                rows = api(f'{project}/repository/tree?path=debian&ref={commit}&per_page=100&page={page}')
                found = [r for r in rows if r['path'] == 'debian/patches' and r['type'] == 'tree']
                if found:
                    record['patch_tree'] = rev(found[0]['id'])
                    break
                require(len(rows) == 100, 'Kali packaging no longer contains debian/patches')
            record['series_sha256'] = sha(data(f'{project}/repository/files/debian%2Fpatches%2Fseries/raw?ref={commit}'))


def image_update(image):
    tag = api('https://hub.docker.com/v2/repositories/library/debian/tags/' + image['tag'])
    digests = [e['digest'] for e in tag['images'] if e['architecture'] == 'amd64' and e['os'] == 'linux']
    require(len(digests) == 1 and re.fullmatch('sha256:[0-9a-f]{64}', digests[0]), 'ambiguous Trixie amd64 image')
    stamp = datetime.fromisoformat(tag['last_updated']).strftime('%Y%m%dT%H%M%SZ')
    image.update(reference='docker.io/library/debian@' + digests[0], apt_snapshot=stamp)


def update(lock, dest):
    require(dest.resolve() != LOCK, 'write candidate lock to a separate file for review')
    kernel_update(lock['kernel'])
    series = lock['kernel']['series']
    packaging_update(lock['upstream_packaging'], series)
    t2_update(lock['t2'], lock['drivers'], series)
    kali_update(lock['kali'])
    image_update(lock['build_image'])
    dest.write_text(json.dumps(lock, indent=2) + '\n', encoding='utf-8', newline='\n')


def check_review(lock):
    pkg = lock['upstream_packaging']
    changes = {'packaging_recipe_sha256': pkg['recipe_sha256'],
               'kali_patch_tree': lock['kali']['linux']['patch_tree'],
               'wireless_commit': lock['kali']['wireless-patches']['commit']}
    mismatches = [k for k, v in changes.items() if lock['reviewed'][k] != v]
    require(not mismatches, 'review required before build: ' + ', '.join(mismatches) + ' (see PATCHES.md)')
    require(digest_file(ROOT / 'templates/default-config-debian') == pkg['debian_config_sha256'],
            'inherited Debian template differs from lock; reconcile upstream template and config fragment')


def download(url, target, expected):
    digest = hashlib.sha256()
    with get(url) as response, target.open('xb') as out:
        while chunk := response.read(1024 * 1024):
            digest.update(chunk)
            out.write(chunk)
    require(digest.hexdigest() == expected, f'SHA256 mismatch: {url}')


def verify_kernel(archive, url, inputs, tmp):
    signature = inputs / archive.name.replace('.xz', '.sign')
    signature.write_bytes(data(url.removesuffix('.xz') + '.sign'))
    keys = inputs / 'kernel-release-keys.gpg'
    with keys.open('xb') as f:
        for wkd in SIGNERS.values():
            f.write(data('https://kernel.org/.well-known/openpgpkey/hu/' + wkd))
    home = tmp / 'gnupg'
    home.mkdir(mode=0o700)
    # kernel.org signs the uncompressed stream. Do not allocate a second tar.
    with subprocess.Popen(['xz', '-dc', archive], stdout=subprocess.PIPE) as xz:
        try:
            status = subprocess.check_output(['gpgv', '--homedir', home, '--keyring', keys,
                                              '--status-fd', '1', signature, '-'], stdin=xz.stdout)
        finally:
            xz.stdout.close()
        require(xz.wait() == 0, 'invalid kernel xz stream')
    valid = [l.split()[-1].decode() for l in status.splitlines() if l.startswith(b'[GNUPG:] VALIDSIG ')]
    require(len(valid) == 1 and valid[0] in SIGNERS, f'unapproved kernel release signer: {valid}')
    print('Verified kernel signer:', valid[0], flush=True)
    (inputs / 'kernel-signature.status').write_bytes(status)


def collect_series(local, t2):
    lines = [line.strip() for line in (local / 'series').read_text(encoding='utf-8').splitlines()]
    names = [line for line in lines if line and not line.startswith('#')]
    require(len(names) == len(set(names)), 'duplicate entry in patches/series')
    require(not any(t2.rglob('series')), 'T2 added an upstream series; review ordering rules')
    files = {}
    for prefix, directory in [('t2/', t2), ('', local)]:
        for path in directory.rglob('*'):
            if path.suffix.lower() not in ('.patch', '.diff'):
                continue
            require(path.is_file() and not path.is_symlink(), f'not a patch file: {path}')
            name = prefix + path.relative_to(directory).as_posix()
            require(name not in files, f'patch name collision: {name}')
            files[name] = path
    missing = sorted(set(names) - files.keys())
    unlisted = sorted(files.keys() - set(names))
    require(not (missing or unlisted), f'patch inventory differs from series: missing={missing}, unlisted={unlisted}')
    return [(n, files[n]) for n in names]


def apply_series(linux, patches):
    # Work may be nested inside the fork. Never let git apply treat it as a
    # subdirectory of an enclosing checkout (which silently skips paths).
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(linux.parent.resolve()))
    applied = []
    for name, patch in patches:
        print(f'Applying {name}', flush=True)
        result = subprocess.run(['git', '-c', 'apply.ignoreWhitespace=no', 'apply',
                                 '--whitespace=nowarn', '-p1', '--', patch.resolve()], cwd=linux, env=env)
        require(result.returncode == 0, f'patch conflict: {name}; no prepared tree produced')
        applied.append({'name': name, 'sha256': digest_file(patch)})
    return applied


def export_local(local, patches, dest):
    # A developer checkout may contain unrelated private files. Preserve
    # the reviewed local inputs, never the whole downstream directory.
    dest.mkdir()
    shutil.copyfile(local / 'series', dest / 'series')
    for _, patch in patches:
        if patch.is_relative_to(local):
            target = dest / patch.relative_to(local)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(patch, target)


def prepare(lock, work):
    check_review(lock)
    k, t2 = lock['kernel'], lock['t2']
    version = point(k['version'], k['series'])
    require(t2['branch'] == k['series'], 'T2/kernel series mismatch')
    require(k['url'] == kernel_url(version), 'kernel version/URL mismatch')
    work = work.resolve()
    work.mkdir(parents=True, exist_ok=True)
    require(not any(work.iterdir()), f'workspace must be empty: {work}')
    with tempfile.TemporaryDirectory(dir=work) as stage:
        tmp = Path(stage)
        inputs, linux = tmp / 'source-inputs', tmp / 'linux'
        inputs.mkdir()
        tdir = inputs / 't2'
        tdir.mkdir()
        bundle = tmp / 't2.tar.gz'
        download(archive_url(t2['commit']), bundle, t2['archive_sha256'])
        subprocess.run(['tar', '-xzf', bundle, '--strip-components=1', '-C', tdir], check=True)
        local = ROOT / 'patches'
        patches = collect_series(local, tdir)
        archive = tmp / k['url'].rsplit('/', 1)[1]
        download(k['url'], archive, k['sha256'])
        verify_kernel(archive, k['url'], inputs, tmp)
        linux.mkdir()
        subprocess.run(['tar', '-xJf', archive, '--strip-components=1', '-C', linux], check=True)
        archive.unlink()
        applied = apply_series(linux, patches)
        apfs = lock['drivers']['linux-apfs-rw']
        download(f'https://raw.githubusercontent.com/{APFS}/{rev(apfs["included_commit"])}/LICENSE',
                 inputs / 'linux-apfs-rw.LICENSE', apfs['license_sha256'])
        export_local(local, patches, inputs / 'patches')
        shutil.copyfile(LOCK, inputs / 'sources.lock')
        (inputs / 'applied-series.json').write_text(json.dumps(applied, indent=2) + '\n', encoding='utf-8')
        inputs.rename(work / inputs.name)
        linux.rename(work / linux.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    cmds = parser.add_subparsers(dest='cmd', required=True)
    cmds.add_parser('prepare', help='verify inputs and apply complete stack').add_argument('work', type=Path)
    cmds.add_parser('update', help='write proposed lock without changing review approvals').add_argument('output', type=Path)
    args = parser.parse_args()
    lock = json.loads(LOCK.read_bytes())
    require(lock['format'] == 1, 'unsupported lock format')
    if args.cmd == 'prepare':
        prepare(lock, args.work)
    else:
        update(lock, args.output)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f'sources: {error}')
