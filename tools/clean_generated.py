#!/usr/bin/env python3
"""Safely remove generated local Hugo output from the repository.

Logseq watches the graph directory, so generated Markdown under
``site/content/pages`` can make the graph look cluttered.  Those files are
derived, ignored by Git, and recreated by the normal build.  This script
defaults to a dry run; pass ``--delete`` to remove the allowlisted paths.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]

# Only these known build outputs may be removed.  This includes generated
# Markdown, copied graph assets, Hugo output/cache, and Python bytecode.
GENERATED_PATHS = (
    "site/content/pages",
    "site/content/_index.md",
    "site/static/assets",
    "site/static/legacy-redirect.js",
    "site/.generated",
    "site/public",
    "site/resources",
    "site/.hugo_build.lock",
    "site/data/youtube.json",
    "tools/__pycache__",
)


def run_git(*args: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(ROOT), *args],
        check=check,
        capture_output=True,
        text=True,
    )


def human_size(size: int) -> str:
    if size < 1024:
        return f"{size} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KiB"
    return f"{size / (1024 * 1024):.1f} MiB"


def describe(path: Path) -> tuple[int, int]:
    """Return file count and total size without following symlinks."""
    if path.is_symlink():
        return 1, path.lstat().st_size
    if path.is_file():
        return 1, path.stat().st_size
    files = [item for item in path.rglob("*") if item.is_file() or item.is_symlink()]
    return len(files), sum(item.lstat().st_size for item in files)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--delete",
        action="store_true",
        help="Delete the generated paths instead of only showing the plan.",
    )
    args = parser.parse_args()

    try:
        git_root = run_git("rev-parse", "--show-toplevel").stdout.strip()
    except (OSError, subprocess.CalledProcessError) as error:
        print(f"Not inside a Git checkout: {error}", file=sys.stderr)
        return 1
    if Path(git_root).resolve() != ROOT:
        print(
            f"Refusing to run: script root is {ROOT}, Git root is {git_root}",
            file=sys.stderr,
        )
        return 1

    existing: list[tuple[str, Path]] = []
    for relative in GENERATED_PATHS:
        path = ROOT / relative
        try:
            path.resolve(strict=False).relative_to(ROOT)
        except ValueError:
            print(f"Refusing path outside repository: {relative}", file=sys.stderr)
            return 1
        if path.is_symlink():
            print(f"Refusing to remove symlink: {relative}", file=sys.stderr)
            return 1
        if path.exists() or path.is_symlink():
            existing.append((relative, path))

    if not existing:
        print("No generated local output found. Nothing to clean.")
        return 0

    # Refuse to delete any path that Git tracks or that is not ignored.  The
    # graphs' source pages live in pages/, which is never in this allowlist.
    tracked = run_git("ls-files", "-z", "--", *[relative for relative, _ in existing]).stdout
    if tracked:
        print("Refusing cleanup: allowlisted output contains tracked files:", file=sys.stderr)
        for path in tracked.rstrip("\0").split("\0"):
            if path:
                print(f"  {path}", file=sys.stderr)
        return 1
    for relative, _ in existing:
        ignored = run_git(
            "check-ignore", "--quiet", "--no-index", "--", relative, check=False
        )
        if ignored.returncode != 0:
            print(f"Refusing cleanup: path is not Git-ignored: {relative}", file=sys.stderr)
            return 1

    print("Generated local output that can be cleaned up:")
    total_files = 0
    total_size = 0
    for relative, path in existing:
        files, size = describe(path)
        total_files += files
        total_size += size
        suffix = "/" if path.is_dir() else ""
        print(f"  {relative}{suffix:<1} ({files} files, {human_size(size)})")
    print(f"\nTotal: {len(existing)} paths, {total_files} files, {human_size(total_size)}")

    if not args.delete:
        print("\nDry run only. Re-run with --delete to remove these generated paths.")
        return 0

    for relative, path in existing:
        print(f"Removing {relative} ...")
        if path.is_dir():
            shutil.rmtree(path)
        else:
            path.unlink()
    print(
        "\nCleanup complete. The Hugo site can be rebuilt with scripts/check.sh "
        "or scripts/preview.sh. If Logseq still shows old pages, reload its graph."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
