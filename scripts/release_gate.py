"""Validate GitHub API metadata before a workflow can publish or promote assets."""
import hashlib
import json
import os
import re
import sys
from pathlib import Path


def trusted_build(run, repo, branch, sha):
    if not (run['event'] in ('push', 'workflow_dispatch') and
            run['status'] == 'completed' and run['conclusion'] == 'success' and
            run['head_repository']['full_name'] == repo and run['head_branch'] == branch and
            run['head_sha'] == sha and run['path'] == '.github/workflows/build.yml'):
        raise ValueError('not a successful build of this default-branch revision')
    return f"{int(run['id'])}.{int(run['run_attempt'])}"


def tested_candidate(release, repo, tag, report, tested_hash, manifest):
    if not re.fullmatch(r't2-kali-[1-9]\d*\.[1-9]\d*', tag):
        raise ValueError('not a candidate build tag')
    if not re.fullmatch(r'https://github\.com/' + re.escape(repo) +
                        r'/(?:issues|discussions|pull)/[1-9]\d*(?:#[\w-]+)?', report):
        raise ValueError('hardware report must be an issue, discussion or PR in this repository')
    if release['tag_name'] != tag or not release['prerelease'] or release['draft'] or not release['immutable']:
        raise ValueError('not a published immutable prerelease')
    digest = hashlib.sha256(manifest).hexdigest()
    if digest != tested_hash:
        raise ValueError('manifest is not the one tested on the MacBook')
    # Compare GitHub asset digests as a set; reject omitted, additional or replaced assets.
    expected = {'SHA256SUMS': 'sha256:' + digest}
    for line in manifest.decode('utf-8').splitlines():
        m = re.fullmatch(r'([0-9a-f]{64})  ([\w.+-]+)', line, re.ASCII)
        if not m or m[2] in expected:
            raise ValueError('invalid or duplicate checksum entry')
        expected[m[2]] = 'sha256:' + m[1]
    if expected != {item['name']: item['digest'] for item in release['assets']}:
        raise ValueError('release assets do not match tested manifest')


if __name__ == '__main__':
    env = os.environ
    data = json.load(sys.stdin)
    if sys.argv[1:] == ['build']:
        print(trusted_build(data, env['GITHUB_REPOSITORY'], env['DEFAULT_BRANCH'], env['GITHUB_SHA']))
    elif sys.argv[1:] == ['promote']:
        tested_candidate(data, env['GITHUB_REPOSITORY'], env['TAG'], env['REPORT'], env['TESTED_HASH'],
                         Path('SHA256SUMS').read_bytes())
    else:
        sys.exit('expected build or promote')
