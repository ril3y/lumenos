"""scripts/source-identity.py: the build's source commit, or a refusal before destructive work."""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('source_identity', ROOT / 'scripts/source-identity.py')
S = importlib.util.module_from_spec(spec)
spec.loader.exec_module(S)
GIT_ENV = {'GIT_AUTHOR_NAME': 'Fixture', 'GIT_AUTHOR_EMAIL': 'fixture@example.invalid',
           'GIT_COMMITTER_NAME': 'Fixture', 'GIT_COMMITTER_EMAIL': 'fixture@example.invalid'}


class SourceIdentity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.repo = self.base / 'repo'
        self.repo.mkdir()
        self.git('init', '-q')
        (self.repo / '.gitignore').write_text('build/out/\n')
        (self.repo / 'file').write_text('one\n')
        self.git('add', '.')
        self.git('commit', '-qm', 'one')

    def git(self, *args, cwd=None):
        return subprocess.run(['git', '-C', str(cwd or self.repo), *args], check=True, capture_output=True,
                              text=True, env={**os.environ, **GIT_ENV}).stdout.strip()

    def test_clean_commit_and_ignored_outputs(self):
        (self.repo / 'build/out').mkdir(parents=True)
        (self.repo / 'build/out/x').write_text('ignored build output')
        got = S.identity(self.repo, require_clean=True)
        self.assertEqual(got, {'commit': self.git('rev-parse', 'HEAD'), 'tree_clean': True})

    def test_modified_or_untracked_tree_is_recorded_and_refused_for_release(self):
        for change in ('modified', 'untracked'):
            with self.subTest(change=change):
                path = self.repo / ('file' if change == 'modified' else 'new')
                path.write_text('changed\n')
                self.assertFalse(S.identity(self.repo)['tree_clean'])
                with self.assertRaisesRegex(S.SourceError, 'clean checkout'):
                    S.identity(self.repo, require_clean=True)
                self.git('checkout', '--', 'file') if change == 'modified' else path.unlink()

    def test_head_moved_during_build(self):
        start = S.identity(self.repo)['commit']
        (self.repo / 'file').write_text('two\n')
        self.git('commit', '-qam', 'two')
        with self.assertRaisesRegex(S.SourceError, 'HEAD moved'):
            S.identity(self.repo, expect_commit=start)

    def test_worktree_refused_for_bind_mount_and_inaccessible_gitdir_refused(self):
        tree = self.base / 'tree'
        self.git('worktree', 'add', '-q', str(tree))
        self.assertTrue(S.identity(tree)['tree_clean'])
        with self.assertRaisesRegex(S.SourceError, 'outside .*full clone'):
            S.identity(tree, bind_mount=True)
        # What a container that mounts only the worktree sees: its gitdir is gone.
        shutil.move(self.repo / '.git', self.base / 'moved-git')
        with self.assertRaisesRegex(S.SourceError, 'git rev-parse .*full clone'):
            S.identity(tree)
        proc = subprocess.run(['python3', '-I', str(ROOT / 'scripts/source-identity.py'), '--repo', str(tree)],
                              capture_output=True, text=True)
        self.assertEqual(proc.returncode, 1)
        self.assertIn('source identity REFUSED', proc.stderr)
        self.assertEqual(proc.stdout, '')

    def test_container_build_from_worktree_refuses_before_docker(self):
        tree = self.base / 'tree'
        self.git('worktree', 'add', '-q', str(tree))
        for name in ('scripts/build-in-container.sh', 'scripts/source-identity.py'):
            (tree / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, tree / name)
        tools = self.base / 'bin'
        tools.mkdir()
        log = self.base / 'docker.log'
        (tools / 'docker').write_text('#!/bin/sh\necho "$@" >> %s\n' % log)
        (tools / 'docker').chmod(0o755)
        env = dict(os.environ, PATH=str(tools) + os.pathsep + os.defpath)
        # slot mode needs no SDK/control inputs, so it reaches the preflight in a fixture;
        # image/reproducibility run the same block after their input checks (see below).
        for mode in ('slot',):
            with self.subTest(mode=mode):
                proc = subprocess.run(['bash', str(tree / 'scripts/build-in-container.sh'), mode],
                                      env=env, capture_output=True, text=True)
                self.assertNotEqual(proc.returncode, 0)
                self.assertIn('outside', proc.stderr)
                self.assertFalse(log.exists())

    def test_build_scripts_run_the_preflight_before_destructive_work(self):
        image = (ROOT / 'image/build-image.sh').read_text()
        self.assertLess(image.index('scripts/source-identity.py'), image.index('rm -rf "$WORK"'))
        self.assertIn('--expect-commit "$SOURCE_COMMIT"', image)
        self.assertIn('--source-commit "$SOURCE_COMMIT" --source-tree-clean "$SOURCE_TREE_CLEAN"', image)
        system = (ROOT / 'scripts/build-system.sh').read_text()
        self.assertLess(system.index('scripts/source-identity.py'), system.index('scripts/build-kernel.py'))
        container = (ROOT / 'scripts/build-in-container.sh').read_text()
        self.assertLess(container.index('source-identity.py'), container.index('docker build --build-arg'))
        self.assertIn('if [[ "$MODE" == image || "$MODE" == slot || "$MODE" == reproducibility ]]; then\n'
                      '    # Builds record the exact source commit', container)
        self.assertIn('GIT_CONFIG_VALUE_0=/workspace', container)
        self.assertIn('LUMENOS_IMAGE_FLAVOR=', container)


if __name__ == '__main__':
    unittest.main()
