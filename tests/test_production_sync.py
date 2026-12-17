"""Tests for the production-only Test-to-master commit projection."""

from __future__ import annotations

import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT_PATH = Path(__file__).resolve().parents[1] / ".github" / "scripts" / "sync_test_to_master.py"
SPEC = importlib.util.spec_from_file_location("sync_test_to_master", SCRIPT_PATH)
assert SPEC is not None and SPEC.loader is not None
sync_module = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(sync_module)


def git(repo: Path, *args: str, input_text: str | None = None) -> str:
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        input=input_text,
        text=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode:
        raise AssertionError(f"git {' '.join(args)} failed: {result.stderr}")
    return result.stdout.strip()


class ProductionSyncTests(unittest.TestCase):
    def test_production_path_policy_excludes_dev_and_private_configuration(self) -> None:
        production_paths = (
            ".gitignore",
            "README.md",
            "main.py",
            "requirements.txt",
            ".github/workflows/checkin.yml",
            "checkin/sub2api.py",
            "utils/config.py",
            "config/services/sub2api.example.json",
        )
        excluded_paths = (
            "tests/test_sub2api.py",
            ".agents/skills/tdd/SKILL.md",
            ".filescope/index.json",
            "AGENTS.md",
            ".github/workflows/test-push-signal.yml",
            "config/sub2api.json",
            "config/services/test-only.example.json",
            ".github/scripts/sync_test_to_master.py",
        )

        for path in production_paths:
            with self.subTest(path=path):
                self.assertTrue(sync_module.is_production_path(path))
        for path in excluded_paths:
            with self.subTest(path=path):
                self.assertFalse(sync_module.is_production_path(path))

    def test_projection_filters_test_files_and_restores_master_automation(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            repo = Path(temporary_directory)
            git(repo, "init", "-b", "master")
            git(repo, "config", "user.name", "Test Author")
            git(repo, "config", "user.email", "test@example.com")

            self._write(repo, ".github/workflows/sync-test-to-master.yml", "trusted workflow\n")
            self._write(repo, ".github/scripts/sync_test_to_master.py", "trusted helper\n")
            self._write(repo, ".github/workflows/checkin.yml", "check-in workflow\n")
            self._write(repo, "main.py", "production entry\n")
            self._commit(repo, "chore: trusted production baseline")
            trusted_master = git(repo, "rev-parse", "HEAD")

            self._write(repo, ".github/workflows/sync-test-to-master.yml", "untrusted workflow\n")
            self._write(repo, ".github/scripts/sync_test_to_master.py", "untrusted helper\n")
            self._write(repo, "README.md", "production documentation\n")
            self._write(repo, "tests/test_example.py", "test only\n")
            self._write(repo, ".agents/skills/example.md", "agent only\n")
            self._write(repo, "AGENTS.md", "agent instructions\n")
            self._write(repo, "config/sub2api.json", "private local config\n")
            self._write(repo, "config/services/site.example.json", "production template\n")
            self._write(repo, "config/services/test-only.example.json", "test config\n")
            self._commit(repo, "feat: add production and test files")
            source_commit = git(repo, "rev-parse", "HEAD")

            tree = sync_module._production_tree(repo, source_commit, trusted_master)
            paths = set(git(repo, "ls-tree", "-r", "--name-only", tree).splitlines())

        self.assertIn("README.md", paths)
        self.assertIn("main.py", paths)
        self.assertIn("config/services/site.example.json", paths)
        self.assertIn(".github/workflows/checkin.yml", paths)
        self.assertIn(".github/workflows/sync-test-to-master.yml", paths)
        self.assertIn(".github/scripts/sync_test_to_master.py", paths)
        self.assertNotIn("tests/test_example.py", paths)
        self.assertNotIn(".agents/skills/example.md", paths)
        self.assertNotIn("AGENTS.md", paths)
        self.assertNotIn("config/sub2api.json", paths)
        self.assertNotIn("config/services/test-only.example.json", paths)

    def test_sync_preserves_each_commit_and_maps_empty_test_only_commit(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            repo = Path(temporary_directory)
            git(repo, "init", "-b", "Test")
            git(repo, "config", "user.name", "Source Author")
            git(repo, "config", "user.email", "source@example.com")

            self._write(repo, "main.py", "baseline\n")
            self._write(repo, "tests/test_example.py", "baseline test\n")
            self._commit(repo, "chore: source baseline")
            source_base = git(repo, "rev-parse", "HEAD")

            git(repo, "branch", "master")
            git(repo, "checkout", "master")
            git(repo, "commit", "--allow-empty", "-m", "chore: production baseline")
            fallback_master_base = git(repo, "rev-parse", "HEAD")
            self._write(repo, ".github/workflows/test-push-signal.yml", "trusted signal\n")
            self._write(repo, ".github/workflows/sync-test-to-master.yml", "trusted publisher\n")
            self._write(repo, ".github/scripts/sync_test_to_master.py", "trusted helper\n")
            self._commit(repo, f"ci: initialize sync\n\n{sync_module.SOURCE_TRAILER}: {source_base}")
            trusted_master_base = git(repo, "rev-parse", "HEAD")

            git(repo, "checkout", "Test")
            git(repo, "branch", "feature")
            self._write(repo, "main.py", "production update\n")
            self._commit(repo, "feat: update production entry")
            code_commit = git(repo, "rev-parse", "HEAD")
            self._write(repo, "tests/test_example.py", "updated test only\n")
            self._commit(repo, "test: add regression coverage")
            test_only_commit = git(repo, "rev-parse", "HEAD")

            git(repo, "checkout", "feature")
            self._write(repo, "checkin/feature.py", "feature branch production code\n")
            self._commit(repo, "feat: add feature branch service")
            feature_commit = git(repo, "rev-parse", "HEAD")

            git(repo, "checkout", "Test")
            git(repo, "merge", "--no-ff", "feature", "-m", "merge: integrate feature branch")
            merge_commit = git(repo, "rev-parse", "HEAD")
            git(repo, "checkout", "master")

            with (
                patch.object(sync_module, "BASE_TEST_SHA", source_base),
                patch.object(sync_module, "BASE_MASTER_SHA", fallback_master_base),
            ):
                mirror_tip = sync_module.sync_to_master(merge_commit, repo, push=False)

            commit_count = int(git(repo, "rev-list", "--count", f"{trusted_master_base}..{mirror_tip}"))
            self.assertEqual(commit_count, 4)
            mapping = sync_module._source_mapping(repo, mirror_tip)
            mirrored_code = mapping[code_commit]
            mirrored_test_only = mapping[test_only_commit]
            mirrored_feature = mapping[feature_commit]
            self.assertIn(
                "feat: update production entry",
                git(repo, "show", "-s", "--format=%B", mirrored_code),
            )
            self.assertEqual(
                git(repo, "show", "-s", "--format=%an <%ae>", mirrored_code),
                "Source Author <source@example.com>",
            )
            self.assertIn(
                "test: add regression coverage",
                git(repo, "show", "-s", "--format=%B", mirrored_test_only),
            )
            self.assertIn(
                "feat: add feature branch service",
                git(repo, "show", "-s", "--format=%B", mirrored_feature),
            )
            self.assertIn(
                "merge: integrate feature branch",
                git(repo, "show", "-s", "--format=%B", mirror_tip),
            )
            self.assertEqual(len(git(repo, "show", "-s", "--format=%P", mirror_tip).split()), 2)

            source_code_blob = git(repo, "rev-parse", f"{code_commit}:main.py")
            mirrored_code_blob = git(repo, "rev-parse", f"{mirrored_code}:main.py")
            mirrored_code_tree = git(repo, "show", "-s", "--format=%T", mirrored_code)
            empty_commit_tree = git(repo, "show", "-s", "--format=%T", mirrored_test_only)
            self.assertEqual(source_code_blob, mirrored_code_blob)
            self.assertEqual(mirrored_code_tree, empty_commit_tree)

            paths = set(git(repo, "ls-tree", "-r", "--name-only", mirror_tip).splitlines())
            self.assertIn("main.py", paths)
            self.assertIn("checkin/feature.py", paths)
            self.assertIn(".github/scripts/sync_test_to_master.py", paths)
            self.assertNotIn("tests/test_example.py", paths)

            git(repo, "update-ref", "refs/heads/master", mirror_tip, trusted_master_base)
            repeated_tip = sync_module.sync_to_master(merge_commit, repo, push=False)
            self.assertEqual(repeated_tip, mirror_tip)
            self.assertEqual(
                int(git(repo, "rev-list", "--count", f"{trusted_master_base}..{repeated_tip}")),
                4,
            )

    @staticmethod
    def _write(repo: Path, relative_path: str, content: str) -> None:
        path = repo / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")

    @staticmethod
    def _commit(repo: Path, message: str) -> None:
        git(repo, "add", "--all")
        git(repo, "commit", "-m", message)


if __name__ == "__main__":
    unittest.main()
