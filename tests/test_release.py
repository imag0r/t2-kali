import hashlib
import unittest

from scripts.release_gate import tested_candidate, trusted_build


class ReleaseTests(unittest.TestCase):
    def test_only_current_successful_trusted_build(self):
        run = dict(event='workflow_dispatch', status='completed', conclusion='success',
                   head_repository={'full_name': 'owner/kernel'}, head_branch='downstream',
                   head_sha='abc', path='.github/workflows/build.yml', id=42, run_attempt=2)
        def check(item):
            return trusted_build(item, 'owner/kernel', 'downstream', 'abc')
        self.assertEqual(check(run), '42.2')
        self.assertEqual(check(run | {'event': 'push'}), '42.2')
        for key, value in [('event', 'pull_request'), ('status', 'queued'), ('conclusion', 'failure'),
                           ('head_branch', 'LTS'), ('head_repository', {'full_name': 'other/kernel'}),
                           ('head_sha', 'old'), ('path', '.github/workflows/other.yml')]:
            with self.subTest(key), self.assertRaises(ValueError):
                check(run | {key: value})

    def test_promote_only_exact_immutable_tested_assets(self):
        manifest = b'1' * 64 + b'  kernel.deb\n'
        digest = hashlib.sha256(manifest).hexdigest()
        tag = 't2-kali-42.2'
        report = 'https://github.com/owner/kernel/issues/3'
        assets = [{'name': 'kernel.deb', 'digest': 'sha256:' + '1' * 64},
                  {'name': 'SHA256SUMS', 'digest': 'sha256:' + digest}]
        release = dict(tag_name=tag, prerelease=True, draft=False, immutable=True, assets=assets)
        def check(item, url=report, tested=digest):
            tested_candidate(item, 'owner/kernel', tag, url, tested, manifest)
        check(release)
        for key, value in [('tag_name', 'other'), ('prerelease', False), ('draft', True), ('immutable', False),
                           ('assets', assets[:1]), ('assets', assets + [{'name': 'extra', 'digest': 'unknown'}])]:
            with self.subTest(key), self.assertRaises(ValueError):
                check(release | {key: value})
        with self.assertRaises(ValueError):
            check(release, tested='0' * 64)
        with self.assertRaises(ValueError):
            check(release, url='https://github.com/other/kernel/issues/3')
