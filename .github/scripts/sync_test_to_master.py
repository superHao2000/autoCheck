"""Mirror Test commits to master while retaining production files only."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping


BASE_TEST_SHA = "6f2c5051ff78d5bce10e2931151677ecef21f64f"
BASE_MASTER_SHA = "85f7ba3569f0b38d1fafa5ac764cad424362e29b"
SOURCE_TRAILER = "AutoCheck-Test-Commit"
SOURCE_TRAILER_PATTERN = re.compile(
    rf"(?m)^{re.escape(SOURCE_TRAILER)}:\s*([0-9a-f]{{40}})\s*$"
)
SHA_PATTERN = re.compile(r"^[0-9a-f]{40}$")

# These paths are automation owned by master. The publisher always restores
# their trusted versions from the current master tree before creating mirrors.
MASTER_OWNED_PATHS = (
    ".github/workflows/sync-test-to-master.yml",
    ".github/scripts/sync_test_to_master.py",
)

ROOT_PRODUCTION_FILES = {
    ".gitignore",
    "README.md",
    "main.py",
    "requirements.txt",
}

TEST_NAME_PATTERN = re.compile(r"(^|[._-])test([._-]|$)", re.IGNORECASE)


class SyncError(RuntimeError):
    """Raised when a safe fast-forward production mirror cannot be made."""


def _git(
    repo: Path,
    *args: str,
    env: Mapping[str, str] | None = None,
    input_data: bytes | None = None,
    check: bool = True,
) -> bytes:
    command_env = os.environ.copy()
    if env:
        command_env.update(env)
    result = subprocess.run(
        ["git", *args],
        cwd=repo,
        env=command_env,
        input=input_data,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if check and result.returncode:
        error = result.stderr.decode("utf-8", errors="replace").strip()
        raise SyncError(f"git {' '.join(args)} failed: {error}")
    return result.stdout


def _git_text(repo: Path, *args: str, **kwargs: object) -> str:
    return _git(repo, *args, **kwargs).decode("utf-8", errors="surrogateescape").strip()


def _is_ancestor(repo: Path, ancestor: str, descendant: str) -> bool:
    result = subprocess.run(
        ["git", "merge-base", "--is-ancestor", ancestor, descendant],
        cwd=repo,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=False,
    )
    if result.returncode == 0:
        return True
    if result.returncode == 1:
        return False
    error = result.stderr.decode("utf-8", errors="replace").strip()
    raise SyncError(f"could not compare commit ancestry: {error}")


def _is_test_artifact(path: str) -> bool:
    parts = path.split("/")
    if any(part.lower() in {"tests", ".agents", ".filescope", "fixtures"} for part in parts):
        return True
    if path == "AGENTS.md":
        return True
    return bool(TEST_NAME_PATTERN.search(Path(path).name))


def is_production_path(path: str) -> bool:
    """Return whether a tracked path belongs in the production projection."""
    normalized = path.replace("\\", "/")
    while normalized.startswith("./"):
        normalized = normalized[2:]
    if not normalized or _is_test_artifact(normalized):
        return False
    if normalized in MASTER_OWNED_PATHS:
        return False
    if normalized in ROOT_PRODUCTION_FILES:
        return True
    if normalized == ".github/workflows/checkin.yml":
        return True
    if normalized.startswith(("checkin/", "utils/")):
        return True
    if normalized.startswith("config/services/") and normalized.endswith(".example.json"):
        return True
    return False


def _source_mapping(repo: Path, master_tip: str) -> dict[str, str]:
    output = _git(repo, "log", f"--format=%H%x00%B%x00", master_tip)
    fields = output.decode("utf-8", errors="surrogateescape").split("\0")
    mapping: dict[str, str] = {}
    for index in range(0, len(fields) - 1, 2):
        mirror_sha = fields[index].strip()
        message = fields[index + 1]
        if not SHA_PATTERN.fullmatch(mirror_sha):
            continue
        for match in SOURCE_TRAILER_PATTERN.finditer(message):
            mapping.setdefault(match.group(1), mirror_sha)
    mapping.setdefault(BASE_TEST_SHA, BASE_MASTER_SHA)
    return mapping


def _source_parents(repo: Path, source_sha: str) -> list[str]:
    output = _git_text(repo, "show", "-s", "--format=%P", source_sha)
    return output.split() if output else []


def _production_tree(repo: Path, source_sha: str, trusted_master_sha: str) -> str:
    """Build a filtered source tree while restoring master-owned automation."""
    with tempfile.TemporaryDirectory(prefix="autocheck-index-") as temporary_directory:
        index_path = Path(temporary_directory) / "index"
        index_env = {"GIT_INDEX_FILE": str(index_path)}
        _git(repo, "read-tree", source_sha, env=index_env)

        tracked_paths = _git(repo, "ls-files", "-z", env=index_env).split(b"\0")
        remove_paths = [
            path for path in tracked_paths if path and not is_production_path(path.decode("utf-8", "surrogateescape"))
        ]
        if remove_paths:
            _git(
                repo,
                "update-index",
                "--force-remove",
                "-z",
                "--stdin",
                env=index_env,
                input_data=b"\0".join(remove_paths) + b"\0",
            )

        for path in MASTER_OWNED_PATHS:
            entries = _git(
                repo,
                "ls-tree",
                "-r",
                "-z",
                "--full-tree",
                trusted_master_sha,
                "--",
                path,
            ).split(b"\0")
            for entry in entries:
                if not entry:
                    continue
                metadata, raw_path = entry.split(b"\t", 1)
                mode, object_type, object_sha = metadata.decode("ascii").split()
                if object_type != "blob":
                    continue
                file_path = raw_path.decode("utf-8", "surrogateescape")
                _git(
                    repo,
                    "update-index",
                    "--add",
                    "--cacheinfo",
                    f"{mode},{object_sha},{file_path}",
                    env=index_env,
                )

        tree_sha = _git_text(repo, "write-tree", env=index_env)
        if not SHA_PATTERN.fullmatch(tree_sha):
            raise SyncError("Git returned an invalid production tree")
        return tree_sha


def _source_commit_metadata(repo: Path, source_sha: str) -> tuple[str, str, str, str]:
    output = _git(
        repo,
        "show",
        "-s",
        "--format=%an%x00%ae%x00%aI%x00%B",
        source_sha,
    ).decode("utf-8", errors="surrogateescape")
    fields = output.split("\0", 3)
    if len(fields) != 4:
        raise SyncError(f"could not read source commit metadata for {source_sha}")
    author_name, author_email, author_date, message = fields
    message = message.rstrip("\n")
    if SOURCE_TRAILER_PATTERN.search(message):
        raise SyncError(f"source commit {source_sha} uses the reserved {SOURCE_TRAILER} trailer")
    return author_name, author_email, author_date, message


def _create_mirror_commit(
    repo: Path,
    source_sha: str,
    tree_sha: str,
    parent_shas: list[str],
) -> str:
    author_name, author_email, author_date, source_message = _source_commit_metadata(repo, source_sha)
    message = f"{source_message}\n\n{SOURCE_TRAILER}: {source_sha}\n"
    committer_date = datetime.now(timezone.utc).isoformat()
    commit_env = {
        "GIT_AUTHOR_NAME": author_name,
        "GIT_AUTHOR_EMAIL": author_email,
        "GIT_AUTHOR_DATE": author_date,
        "GIT_COMMITTER_NAME": "github-actions[bot]",
        "GIT_COMMITTER_EMAIL": "41898282+github-actions[bot]@users.noreply.github.com",
        "GIT_COMMITTER_DATE": committer_date,
    }
    args = ["commit-tree", tree_sha]
    for parent_sha in parent_shas:
        args.extend(["-p", parent_sha])
    mirror_sha = _git(repo, *args, env=commit_env, input_data=message.encode("utf-8")).decode().strip()
    if not SHA_PATTERN.fullmatch(mirror_sha):
        raise SyncError(f"Git returned an invalid mirror commit for {source_sha}")
    return mirror_sha


def sync_to_master(source_sha: str, repo: Path, push: bool = True) -> str:
    """Create production-only mirror commits through source_sha and optionally push."""
    if not SHA_PATTERN.fullmatch(source_sha):
        raise SyncError("SOURCE_SHA must be a full 40-character commit SHA")
    _git(repo, "cat-file", "-e", f"{source_sha}^{{commit}}")
    master_tip = _git_text(repo, "rev-parse", "HEAD")
    mapping = _source_mapping(repo, master_tip)

    if source_sha in mapping:
        return mapping[source_sha]
    if not _is_ancestor(repo, BASE_TEST_SHA, source_sha):
        raise SyncError("Test history no longer descends from the configured production baseline")

    commit_range = _git_text(
        repo,
        "rev-list",
        "--reverse",
        "--topo-order",
        "--ancestry-path",
        f"{BASE_TEST_SHA}..{source_sha}",
    )
    source_commits = commit_range.splitlines() if commit_range else []
    if not source_commits:
        raise SyncError("source commit is not present in the synchronized range")

    for source_commit in source_commits:
        if source_commit in mapping:
            continue
        source_parents = _source_parents(repo, source_commit)
        if not source_parents:
            raise SyncError(f"source commit {source_commit} has no mapped parent")
        try:
            mirror_parents = [mapping[parent] for parent in source_parents]
        except KeyError as error:
            raise SyncError(
                f"source parent {error.args[0]} has no production mapping. "
                "Merge or rebase the work onto the current Test baseline before retrying."
            ) from error

        tree_sha = _production_tree(repo, source_commit, master_tip)
        mapping[source_commit] = _create_mirror_commit(
            repo,
            source_commit,
            tree_sha,
            mirror_parents,
        )

    mirror_tip = mapping[source_sha]
    if not _is_ancestor(repo, master_tip, mirror_tip):
        raise SyncError("master advanced outside the synchronized Test history; refusing a non-fast-forward push")
    if push:
        _git(repo, "push", "origin", f"{mirror_tip}:refs/heads/master")
    return mirror_tip


def main() -> int:
    source_sha = os.environ.get("SOURCE_SHA", "")
    try:
        mirror_sha = sync_to_master(source_sha, Path(__file__).resolve().parents[2])
    except SyncError as error:
        print(f"Production sync failed safely: {error}", file=sys.stderr)
        return 1
    print(f"Production master is synchronized through Test commit {source_sha} as {mirror_sha}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
