"""Build a verified, multi-suite Debian APT repository for GitHub Pages."""
import argparse
import email.utils
import gzip
import hashlib
import html
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path

TAG_RE = re.compile(r'^t2-kali-([1-9]\d*)\.([1-9]\d*)$')
MAX_SITE_BYTES = 900 * 1024 * 1024  # Leave safety margin under GitHub Pages' 1 GiB cap.


def tag_sort_key(tag):
    m = TAG_RE.fullmatch(tag)
    if not m:
        raise ValueError(f'invalid candidate tag: {tag}')
    return (int(m[1]), int(m[2]))


def select_releases(releases, max_candidates=2, max_stable=2):
    if not (1 <= max_candidates <= 5 and 1 <= max_stable <= 5):
        raise ValueError('retention counts must be between 1 and 5')
    valid = []
    for rel in releases:
        tag = rel.get('tag_name', '')
        if rel.get('draft') or not rel.get('immutable') or not TAG_RE.fullmatch(tag):
            continue
        valid.append(rel)
    valid.sort(key=lambda r: tag_sort_key(r['tag_name']), reverse=True)
    candidates = [r['tag_name'] for r in valid[:max_candidates]]
    stable = [r['tag_name'] for r in valid if not r.get('prerelease')][:max_stable]
    ordered_all = list(dict.fromkeys(candidates + stable))
    return {'candidates': candidates, 'stable': stable, 'all': ordered_all}


def parse_ar_members(data):
    if not data.startswith(b'!<arch>\n'):
        raise ValueError('not a Debian ar archive')
    pos = 8
    members = {}
    while pos < len(data):
        if pos + 60 > len(data):
            raise ValueError('truncated ar header')
        hdr = data[pos:pos + 60]
        if hdr[58:60] != b'`\n':
            raise ValueError('corrupt ar header magic')
        name = hdr[:16].decode('ascii').strip().rstrip('/')
        size = int(hdr[48:58].decode('ascii').strip())
        pos += 60
        if pos + size > len(data):
            raise ValueError(f'truncated ar member: {name}')
        members[name] = data[pos:pos + size]
        pos += size + (size % 2)
    return members


def hash_file(path, algos=('sha256',)):
    hashers = {a: hashlib.new(a) for a in algos}
    size = 0
    with Path(path).open('rb') as fh:
        while chunk := fh.read(65536):
            size += len(chunk)
            for h in hashers.values():
                h.update(chunk)
    return size, {a: h.hexdigest() for a, h in hashers.items()}


def read_deb_control_text(deb_path):
    dpkg_deb = shutil.which('dpkg-deb')
    if dpkg_deb:
        res = subprocess.run([dpkg_deb, '-f', str(deb_path)], check=True, capture_output=True, text=True)
        return res.stdout.strip()
    members = parse_ar_members(Path(deb_path).read_bytes())
    if members.get('debian-binary') != b'2.0\n':
        raise ValueError(f'unexpected debian-binary in {deb_path}')
    ctrl_name = next((n for n in members if n.startswith('control.tar')), None)
    if not ctrl_name:
        raise ValueError(f'missing control.tar in {deb_path}')
    raw_ctrl = members[ctrl_name]
    if ctrl_name.endswith('.zst'):
        try:
            from compression import zstd
            raw_ctrl = zstd.decompress(raw_ctrl)
        except ImportError:
            zstd_bin = shutil.which('zstd')
            if not zstd_bin:
                raise ValueError(f'zstd control archive unsupported without dpkg-deb or zstd: {deb_path}')
            raw_ctrl = subprocess.run([zstd_bin, '-dc'], input=raw_ctrl, check=True, capture_output=True).stdout
    with tarfile.open(fileobj=io.BytesIO(raw_ctrl), mode='r:*') as tf:
        for member in tf.getmembers():
            if member.isfile() and member.name.lstrip('./') == 'control':
                return tf.extractfile(member).read().decode('utf-8').strip()
    raise ValueError(f'missing control file in {deb_path}')


def parse_control_fields(control_text):
    fields = {}
    key = None
    for line in control_text.splitlines():
        if line[:1] in (' ', '\t') and key is not None:
            fields[key] += '\n' + line
        elif ':' in line:
            k, v = line.split(':', 1)
            key = k.strip()
            fields[key] = v.strip()
        else:
            raise ValueError(f'invalid control line: {line!r}')
    return fields


def verify_release_dir(release_json, release_dir):
    tag = release_json.get('tag_name', '')
    if not TAG_RE.fullmatch(tag) or release_json.get('draft') or not release_json.get('immutable'):
        raise ValueError(f'release {tag!r} is not a published immutable build tag')
    build_id = tag.removeprefix('t2-kali-')
    rdir = Path(release_dir)
    manifest_bytes = (rdir / 'SHA256SUMS').read_bytes()
    manifest_digest = hashlib.sha256(manifest_bytes).hexdigest()

    expected = {'SHA256SUMS': 'sha256:' + manifest_digest}
    checksums = {}
    for line in manifest_bytes.decode('utf-8').splitlines():
        m = re.fullmatch(r'([0-9a-f]{64})  ([\w.+-]+)', line, re.ASCII)
        if not m or m[2] in expected:
            raise ValueError(f'invalid or duplicate SHA256SUMS line in {tag}: {line!r}')
        expected[m[2]] = 'sha256:' + m[1]
        checksums[m[2]] = m[1]

    actual_assets = {a['name']: a['digest'] for a in release_json.get('assets', [])}
    if expected != actual_assets:
        raise ValueError(f'release assets for {tag} do not match SHA256SUMS')

    images = [n for n in checksums if re.fullmatch(r'linux-image-.*_amd64\.deb', n)]
    headers = [n for n in checksums if re.fullmatch(r'linux-headers-.*_amd64\.deb', n)]
    if len(images) != 1 or len(headers) != 1:
        raise ValueError(f'expected exactly one image and one headers deb in {tag}')

    info = {}
    for kind, fname in (('image', images[0]), ('headers', headers[0])):
        fpath = rdir / fname
        _, digests = hash_file(fpath, ('sha256',))
        actual_sha = digests['sha256']
        if actual_sha != checksums[fname]:
            raise ValueError(f'checksum mismatch for {fname} in {tag}')
        ctrl_text = read_deb_control_text(fpath)
        fields = parse_control_fields(ctrl_text)
        if fields.get('Architecture') != 'amd64':
            raise ValueError(f'unexpected architecture for {fname}')
        info[kind] = {'filename': fname, 'path': str(fpath), 'sha256': actual_sha, 'fields': fields}

    image_pkg = info['image']['fields'].get('Package', '')
    header_pkg = info['headers']['fields'].get('Package', '')
    if not image_pkg.startswith('linux-image-') or not image_pkg.endswith(f'-t2-kali-{build_id}'):
        raise ValueError(f'unexpected image package name {image_pkg!r} for {tag}')
    krel = image_pkg.removeprefix('linux-image-')
    if header_pkg != f'linux-headers-{krel}':
        raise ValueError(f'headers package {header_pkg!r} does not match {image_pkg!r}')
    if info['image']['fields'].get('Version') != info['headers']['fields'].get('Version'):
        raise ValueError(f'image and headers versions differ in {tag}')

    return {
        'tag': tag,
        'prerelease': bool(release_json.get('prerelease')),
        'kernel_release': krel,
        'deb_version': info['image']['fields']['Version'],
        'image': info['image']['filename'],
        'headers': info['headers']['filename'],
    }


def _make_tar_gz(files):
    buf = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', fileobj=buf, mtime=0) as gz:
        with tarfile.open(fileobj=gz, mode='w', format=tarfile.GNU_FORMAT) as tf:
            dirs_added = set()
            for rel_path, content, mode in files:
                parts = rel_path.strip('/').split('/')
                for i in range(1, len(parts)):
                    dpath = './' + '/'.join(parts[:i]) + '/'
                    if dpath not in dirs_added:
                        dirs_added.add(dpath)
                        di = tarfile.TarInfo(dpath)
                        di.type = tarfile.DIRTYPE
                        di.mode = 0o755
                        di.mtime = 0
                        tf.addfile(di)
                ti = tarfile.TarInfo('./' + rel_path.lstrip('/'))
                ti.size = len(content)
                ti.mode = mode
                ti.mtime = 0
                tf.addfile(ti, io.BytesIO(content))
    return buf.getvalue()


def _pack_ar(members):
    out = bytearray(b'!<arch>\n')
    for name, body in members:
        if len(name) > 16:
            raise ValueError(f'ar member name too long: {name}')
        hdr = f'{name:<16}{0:<12}{0:<6}{0:<6}{100644:<8}{len(body):<10}`\n'.encode('ascii')
        assert len(hdr) == 60
        out.extend(hdr)
        out.extend(body)
        if len(body) % 2 == 1:
            out.append(ord('\n'))
    return bytes(out)


def build_metapackage_deb(out_dir, kernel_release, deb_version, repo):
    control = (
        f'Package: linux-t2-kali\n'
        f'Version: {deb_version}\n'
        f'Architecture: amd64\n'
        f'Maintainer: t2-kali maintainers <noreply@github.com>\n'
        f'Section: kernel\n'
        f'Priority: optional\n'
        f'Homepage: https://github.com/{repo}\n'
        f'Depends: linux-image-{kernel_release} (= {deb_version}), '
        f'linux-headers-{kernel_release} (= {deb_version})\n'
        f'Description: MacBookPro15,2 T2 + Kali wireless kernel (metapackage)\n'
        f' Tracks the latest hardware-validated stable t2-kali kernel image and\n'
        f' matching headers from {repo}.\n'
    ).encode('utf-8')
    readme = (
        f'This metapackage tracks the Mac-validated stable release {kernel_release}\n'
        f'from https://github.com/{repo}.\n'
        f'Keep an upstream linux-t2-lts fallback kernel marked manual.\n'
    ).encode('utf-8')
    control_tar = _make_tar_gz([('control', control, 0o644)])
    data_tar = _make_tar_gz([('usr/share/doc/linux-t2-kali/README', readme, 0o644)])
    deb_bytes = _pack_ar([
        ('debian-binary', b'2.0\n'),
        ('control.tar.gz', control_tar),
        ('data.tar.gz', data_tar),
    ])
    fname = f'linux-t2-kali_{deb_version}_amd64.deb'
    dest = Path(out_dir) / fname
    dest.write_bytes(deb_bytes)
    return dest


def format_packages_stanza(deb_path, rel_pool_path):
    size, digests = hash_file(deb_path, ('md5', 'sha1', 'sha256'))
    ctrl_lines = [
        line for line in read_deb_control_text(deb_path).splitlines()
        if not re.match(r'^(Filename|Size|MD5sum|SHA1|SHA256):', line)
    ]
    ctrl_lines.extend([
        f'Filename: {rel_pool_path}',
        f'Size: {size}',
        f'MD5sum: {digests["md5"]}',
        f'SHA1: {digests["sha1"]}',
        f'SHA256: {digests["sha256"]}',
    ])
    return '\n'.join(ctrl_lines) + '\n'


def write_suite(site_dir, suite, label, description, deb_relpaths, not_automatic, now_rfc2822):
    dist_dir = Path(site_dir) / 'dists' / suite
    bin_dir = dist_dir / 'main' / 'binary-amd64'
    bin_dir.mkdir(parents=True, exist_ok=True)

    stanzas = [
        format_packages_stanza(Path(site_dir) / rel, rel)
        for rel in sorted(dict.fromkeys(deb_relpaths))
    ]
    packages_bytes = '\n'.join(stanzas).encode('utf-8')
    if packages_bytes and not packages_bytes.endswith(b'\n'):
        packages_bytes += b'\n'
    (bin_dir / 'Packages').write_bytes(packages_bytes)

    gz_buf = io.BytesIO()
    with gzip.GzipFile(filename='', mode='wb', fileobj=gz_buf, mtime=0) as gz:
        gz.write(packages_bytes)
    (bin_dir / 'Packages.gz').write_bytes(gz_buf.getvalue())

    comp_release = (
        f'Archive: {suite}\n'
        f'Component: main\n'
        f'Origin: {label}\n'
        f'Label: {label}\n'
        f'Architecture: amd64\n'
    ).encode('utf-8')
    (bin_dir / 'Release').write_bytes(comp_release)

    index_files = [
        'main/binary-amd64/Packages',
        'main/binary-amd64/Packages.gz',
        'main/binary-amd64/Release',
    ]
    headers = [
        f'Origin: {label}',
        f'Label: {label}',
        f'Suite: {suite}',
        f'Codename: {suite}',
        f'Date: {now_rfc2822}',
        'Architectures: amd64',
        'Components: main',
        f'Description: {description}',
    ]
    if not_automatic:
        headers.append('NotAutomatic: yes')
        headers.append('ButAutomaticUpgrades: no')

    md5_lines = ['MD5Sum:']
    sha256_lines = ['SHA256:']
    for rel in index_files:
        raw = (dist_dir / rel).read_bytes()
        md5_lines.append(f' {hashlib.md5(raw).hexdigest()} {len(raw):>16} {rel}')
        sha256_lines.append(f' {hashlib.sha256(raw).hexdigest()} {len(raw):>16} {rel}')

    release_text = '\n'.join(headers + md5_lines + sha256_lines) + '\n'
    (dist_dir / 'Release').write_text(release_text, encoding='utf-8')


def render_index_html(repo, site_url, stable_meta, candidate_meta):
    base = site_url.rstrip('/')
    e_repo = html.escape(repo)
    e_base = html.escape(base)
    def fmt_list(items):
        if not items:
            return '<li><em>None published yet.</em></li>'
        return '\n'.join(
            f'<li><code>{html.escape(it["tag"])}</code> — kernel <code>{html.escape(it["kernel_release"])}</code></li>'
            for it in items
        )
    return f'''<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <title>t2-kali Debian Trixie APT Repository</title>
  <style>
    body {{ font-family: system-ui, sans-serif; max-width: 54rem; margin: 2rem auto; padding: 0 1rem; line-height: 1.5; }}
    pre {{ background: #f4f4f4; padding: 0.9rem; overflow-x: auto; border-radius: 6px; }}
    code {{ font-family: ui-monospace, SFMono-Regular, monospace; }}
  </style>
</head>
<body>
  <h1>t2-kali Debian 13 (Trixie) APT Repository</h1>
  <p>Signed amd64 kernel packages built from <a href="https://github.com/{e_repo}">{e_repo}</a> for MacBookPro15,2 (A1989).</p>
  <h2>Suites</h2>
  <ul>
    <li><code>trixie</code> — hardware-validated stable releases plus the <code>linux-t2-kali</code> metapackage.</li>
    <li><code>trixie-candidate</code> — CI-verified candidate builds marked <code>NotAutomatic: yes</code> (never auto-installed by <code>apt upgrade</code>).</li>
  </ul>
  <h3>Published stable releases</h3>
  <ul>{fmt_list(stable_meta)}</ul>
  <h3>Published candidate releases</h3>
  <ul>{fmt_list(candidate_meta)}</ul>
  <h2>Configure on Debian 13 (Trixie)</h2>
  <pre><code>sudo install -d -m 0755 /etc/apt/keyrings
curl -fsSL {e_base}/KEY.gpg | sudo gpg --dearmor -o /etc/apt/keyrings/t2-kali.gpg
sudo chmod 0644 /etc/apt/keyrings/t2-kali.gpg

sudo tee /etc/apt/sources.list.d/t2-kali.sources &gt;/dev/null &lt;&lt;'EOF'
Types: deb
URIs: {e_base}
Suites: trixie trixie-candidate
Components: main
Architectures: amd64
Signed-By: /etc/apt/keyrings/t2-kali.gpg
EOF

sudo apt update</code></pre>
  <p>Install a specific candidate manually: <code>sudo apt install linux-image-&lt;release&gt; linux-headers-&lt;release&gt;</code>.<br>
  Track promoted stable kernels: <code>sudo apt install linux-t2-kali</code>.<br>
  Always keep an upstream <code>linux-t2-lts</code> fallback kernel marked manual (<code>apt-mark manual</code>) and pinned in GRUB during trials.</p>
</body>
</html>
'''


def build_site(work_dir, site_dir, repo, site_url, pubkey_path, spec):
    work = Path(work_dir)
    site = Path(site_dir)
    if site.exists():
        shutil.rmtree(site)
    pool = site / 'pool' / 'main'
    pool.mkdir(parents=True)

    verified = {}
    pool_hashes = {}

    def stage_deb(src_path):
        src = Path(src_path)
        _, digests = hash_file(src, ('sha256',))
        sha = digests['sha256']
        dest = pool / src.name
        if src.name in pool_hashes:
            if pool_hashes[src.name] != sha:
                raise ValueError(f'conflicting pool file for {src.name}')
        else:
            shutil.copy2(src, dest)
            pool_hashes[src.name] = sha
        return f'pool/main/{src.name}'

    for tag in spec['all']:
        rdir = work / tag
        rel_json = json.loads((rdir / 'release.json').read_text(encoding='utf-8'))
        meta = verify_release_dir(rel_json, rdir)
        meta['image_rel'] = stage_deb(rdir / meta['image'])
        meta['headers_rel'] = stage_deb(rdir / meta['headers'])
        verified[tag] = meta

    cand_meta = [verified[t] for t in spec['candidates']]
    stable_meta = [verified[t] for t in spec['stable']]

    cand_debs = []
    for m in cand_meta:
        cand_debs.extend([m['image_rel'], m['headers_rel']])

    stable_debs = []
    for m in stable_meta:
        if m['prerelease']:
            raise ValueError(f'prerelease {m["tag"]} cannot enter stable suite')
        stable_debs.extend([m['image_rel'], m['headers_rel']])

    if stable_meta:
        newest = stable_meta[0]
        meta_deb = build_metapackage_deb(pool, newest['kernel_release'], newest['deb_version'], repo)
        stable_debs.append(f'pool/main/{meta_deb.name}')

    now_rfc = email.utils.format_datetime(datetime.now(timezone.utc), usegmt=True)
    write_suite(
        site, 'trixie', 't2-kali',
        f'Hardware-validated stable T2 + Kali wireless kernels from {repo}',
        stable_debs, not_automatic=False, now_rfc2822=now_rfc,
    )
    write_suite(
        site, 'trixie-candidate', 't2-kali',
        f'CI-tested candidate T2 + Kali wireless kernels from {repo} (manual install only)',
        cand_debs, not_automatic=True, now_rfc2822=now_rfc,
    )

    shutil.copy2(pubkey_path, site / 'KEY.gpg')
    (site / '.nojekyll').write_text('', encoding='utf-8')
    (site / 'index.html').write_text(
        render_index_html(repo, site_url, stable_meta, cand_meta), encoding='utf-8'
    )

    total_bytes = sum(p.stat().st_size for p in site.rglob('*') if p.is_file())
    if total_bytes > MAX_SITE_BYTES:
        raise ValueError(f'site size {total_bytes} bytes exceeds {MAX_SITE_BYTES} byte limit')
    print(f'APT site staged: {len(stable_meta)} stable, {len(cand_meta)} candidate, '
          f'{total_bytes / (1024 * 1024):.1f} MiB total')


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)

    sel = sub.add_parser('select-releases')
    sel.add_argument('--max-candidates', type=int, default=2)
    sel.add_argument('--max-stable', type=int, default=2)

    bld = sub.add_parser('build-site')
    bld.add_argument('--work', required=True)
    bld.add_argument('--out', required=True)
    bld.add_argument('--repo', required=True)
    bld.add_argument('--site-url', required=True)
    bld.add_argument('--pubkey', required=True)
    bld.add_argument('--spec', required=True)

    args = ap.parse_args(argv)
    if args.cmd == 'select-releases':
        releases = json.load(sys.stdin)
        print(json.dumps(select_releases(releases, args.max_candidates, args.max_stable)))
    elif args.cmd == 'build-site':
        spec = json.loads(Path(args.spec).read_text(encoding='utf-8'))
        build_site(args.work, args.out, args.repo, args.site_url, args.pubkey, spec)


if __name__ == '__main__':
    main()
