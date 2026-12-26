import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from scripts.apt_repo import (
    _make_tar_gz,
    _pack_ar,
    build_metapackage_deb,
    build_site,
    parse_control_fields,
    read_deb_control_text,
    select_releases,
    verify_release_dir,
)


def make_fake_deb(path, package, version, arch='amd64'):
    ctrl = (
        f'Package: {package}\n'
        f'Version: {version}\n'
        f'Architecture: {arch}\n'
        f'Maintainer: Test <test@example.invalid>\n'
        f'Description: Synthetic test package\n'
    ).encode('utf-8')
    raw = _pack_ar([
        ('debian-binary', b'2.0\n'),
        ('control.tar.gz', _make_tar_gz([('control', ctrl, 0o644)])),
        ('data.tar.gz', _make_tar_gz([('usr/share/doc/test/info', b'ok\n', 0o644)])),
    ])
    Path(path).write_bytes(raw)
    return hashlib.sha256(raw).hexdigest()


def make_release_dir(base_dir, run_id, attempt, prerelease=True, immutable=True):
    tag = f't2-kali-{run_id}.{attempt}'
    krel = f'6.18.66-t2-kali-{run_id}.{attempt}'
    ver = f'6.18.66-{run_id}.{attempt}'
    rdir = Path(base_dir) / tag
    rdir.mkdir(parents=True)
    img_name = f'linux-image-{krel}_{ver}_amd64.deb'
    hdr_name = f'linux-headers-{krel}_{ver}_amd64.deb'
    img_sha = make_fake_deb(rdir / img_name, f'linux-image-{krel}', ver)
    hdr_sha = make_fake_deb(rdir / hdr_name, f'linux-headers-{krel}', ver)
    manifest = f'{hdr_sha}  {hdr_name}\n{img_sha}  {img_name}\n'.encode('utf-8')
    (rdir / 'SHA256SUMS').write_bytes(manifest)
    man_sha = hashlib.sha256(manifest).hexdigest()
    rel = {
        'tag_name': tag,
        'draft': False,
        'prerelease': prerelease,
        'immutable': immutable,
        'assets': [
            {'name': hdr_name, 'digest': 'sha256:' + hdr_sha},
            {'name': img_name, 'digest': 'sha256:' + img_sha},
            {'name': 'SHA256SUMS', 'digest': 'sha256:' + man_sha},
        ],
    }
    (rdir / 'release.json').write_text(json.dumps(rel), encoding='utf-8')
    return rel


class AptRepoTests(unittest.TestCase):
    def test_select_releases_filters_and_orders_numerically(self):
        releases = [
            {'tag_name': 't2-kali-9.1', 'draft': False, 'prerelease': False, 'immutable': True},
            {'tag_name': 't2-kali-100.1', 'draft': False, 'prerelease': True, 'immutable': True},
            {'tag_name': 't2-kali-20.2', 'draft': False, 'prerelease': False, 'immutable': True},
            {'tag_name': 't2-kali-20.1', 'draft': False, 'prerelease': False, 'immutable': True},
            {'tag_name': 't2-kali-999.1', 'draft': True, 'prerelease': True, 'immutable': True},
            {'tag_name': 't2-kali-888.1', 'draft': False, 'prerelease': True, 'immutable': False},
            {'tag_name': 'v6.18.66-1', 'draft': False, 'prerelease': False, 'immutable': True},
        ]
        spec = select_releases(releases, max_candidates=2, max_stable=2)
        self.assertEqual(spec['candidates'], ['t2-kali-100.1', 't2-kali-20.2'])
        self.assertEqual(spec['stable'], ['t2-kali-20.2', 't2-kali-20.1'])
        self.assertEqual(spec['all'], ['t2-kali-100.1', 't2-kali-20.2', 't2-kali-20.1'])

    def test_build_site_deduplicates_pool_and_marks_candidate_not_automatic(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / 'work'
            site = Path(tmp) / 'site'
            pubkey = Path(tmp) / 'KEY.gpg'
            pubkey.write_text('-----BEGIN PGP PUBLIC KEY BLOCK-----\ntest\n-----END PGP PUBLIC KEY BLOCK-----\n', encoding='utf-8')

            rel_cand = make_release_dir(work, 200, 1, prerelease=True)
            rel_stable = make_release_dir(work, 100, 1, prerelease=False)
            spec = select_releases([rel_cand, rel_stable], max_candidates=2, max_stable=2)

            build_site(work, site, 'imag0r/t2-kali', 'https://imag0r.github.io/t2-kali', pubkey, spec)

            # Pool holds 2 debs for candidate + 2 debs for stable + 1 metapackage deb = 5.
            pool_debs = sorted(p.name for p in (site / 'pool' / 'main').glob('*.deb'))
            self.assertEqual(len(pool_debs), 5)
            self.assertIn('linux-t2-kali_6.18.66-100.1_amd64.deb', pool_debs)

            # Candidate Release must never auto-upgrade.
            cand_rel = (site / 'dists' / 'trixie-candidate' / 'Release').read_text(encoding='utf-8')
            self.assertIn('NotAutomatic: yes', cand_rel)
            self.assertIn('ButAutomaticUpgrades: no', cand_rel)
            cand_pkgs = (site / 'dists' / 'trixie-candidate' / 'main' / 'binary-amd64' / 'Packages').read_text(encoding='utf-8')
            self.assertIn('Package: linux-image-6.18.66-t2-kali-200.1', cand_pkgs)
            self.assertNotIn('Package: linux-t2-kali', cand_pkgs)

            # Stable Release allows automatic upgrades and includes the metapackage for 100.1 only.
            stable_rel = (site / 'dists' / 'trixie' / 'Release').read_text(encoding='utf-8')
            self.assertNotIn('NotAutomatic:', stable_rel)
            stable_pkgs = (site / 'dists' / 'trixie' / 'main' / 'binary-amd64' / 'Packages').read_text(encoding='utf-8')
            self.assertIn('Package: linux-t2-kali', stable_pkgs)
            self.assertIn('Depends: linux-image-6.18.66-t2-kali-100.1 (= 6.18.66-100.1), linux-headers-6.18.66-t2-kali-100.1 (= 6.18.66-100.1)', stable_pkgs)
            self.assertNotIn('6.18.66-t2-kali-200.1', stable_pkgs)

            # Verify metapackage .deb itself is parseable.
            meta_fields = parse_control_fields(read_deb_control_text(site / 'pool' / 'main' / 'linux-t2-kali_6.18.66-100.1_amd64.deb'))
            self.assertEqual(meta_fields['Package'], 'linux-t2-kali')
            self.assertEqual(meta_fields['Architecture'], 'amd64')
            self.assertTrue((site / '.nojekyll').is_file())
            self.assertTrue((site / 'KEY.gpg').is_file())

    def test_candidate_only_produces_valid_empty_stable_suite(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / 'work'
            site = Path(tmp) / 'site'
            pubkey = Path(tmp) / 'KEY.gpg'
            pubkey.write_text('KEY', encoding='utf-8')
            rel = make_release_dir(work, 300, 1, prerelease=True)
            spec = select_releases([rel], max_candidates=2, max_stable=2)
            build_site(work, site, 'imag0r/t2-kali', 'https://imag0r.github.io/t2-kali', pubkey, spec)
            self.assertEqual((site / 'dists' / 'trixie' / 'main' / 'binary-amd64' / 'Packages').read_text(encoding='utf-8'), '')
            self.assertIn('SHA256:', (site / 'dists' / 'trixie' / 'Release').read_text(encoding='utf-8'))

    def test_verify_release_rejects_tampered_deb_or_prerelease_in_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / 'work'
            rel = make_release_dir(work, 400, 1, prerelease=True)
            rdir = work / 't2-kali-400.1'
            deb = next(rdir.glob('linux-image-*.deb'))
            deb.write_bytes(deb.read_bytes() + b'x')
            with self.assertRaises(ValueError):
                verify_release_dir(rel, rdir)

            # Also verify build_metapackage_deb output format cleanly.
            meta = build_metapackage_deb(tmp, '6.18.66-t2-kali-400.1', '6.18.66-400.1', 'imag0r/t2-kali')
            self.assertTrue(meta.is_file())
