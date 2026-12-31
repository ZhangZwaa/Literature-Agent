"""Branch-isolated fast-forward updater for Literature Agent.

Never reads or modifies private local files (.env, agent_settings.json,
user/llm.json, user/local_llm.json, user/profile.json, data/, downloads/,
or mirrored_library/). Refuses to update main or master branches.
"""

import argparse
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROTECTED_BRANCHES = {"main", "master"}
PRIVATE_GUARD_PATHS = (
    ".env",
    "agent_settings.json",
    "user/llm.json",
    "user/local_llm.json",
    "user/profile.json",
    "data/",
    "downloads/",
    "mirrored_library/",
)


def _run(cmd, check=True, capture=False):
    result = subprocess.run(
        cmd,
        cwd=ROOT,
        text=True,
        capture_output=capture,
    )
    if check and result.returncode != 0:
        detail = ""
        if capture:
            detail = (result.stderr or result.stdout or "").strip()
        raise RuntimeError(f"Command failed ({' '.join(cmd)}): {detail or f'exit {result.returncode}'}")
    return result


def _current_branch():
    r = _run(["git", "branch", "--show-current"], capture=True)
    return (r.stdout or "").strip()


def _tracked_dirty_files():
    r = _run(["git", "status", "--porcelain", "--untracked-files=no"], capture=True)
    return [line for line in (r.stdout or "").splitlines() if line.strip()]


def _ref_exists(ref):
    r = subprocess.run(["git", "show-ref", "--verify", "--quiet", ref], cwd=ROOT)
    return r.returncode == 0


def _run_checks():
    checks = [
        [sys.executable, "scripts/frontend_contract_check.py"],
        [sys.executable, "scripts/privacy_check.py"],
        [sys.executable, "scripts/local_library_smoke_test.py"],
    ]
    for cmd in checks:
        print(f"[CHECK] Running: {' '.join(cmd)}")
        _run(cmd, check=True, capture=False)


def main():
    parser = argparse.ArgumentParser(description="Update Literature Agent from an isolated feature branch.")
    parser.add_argument("--branch", default="feature/local-library-v2", help="Target branch name (default: feature/local-library-v2)")
    parser.add_argument("--remote", default="origin", help="Git remote name (default: origin)")
    parser.add_argument("--dry-run", action="store_true", help="Show what would be updated without changing files")
    parser.add_argument("--stash", action="store_true", help="Stash tracked local changes before switching/updating")
    parser.add_argument("--skip-checks", action="store_true", help="Skip post-update verification scripts")
    args = parser.parse_args()

    branch = args.branch.strip()
    remote = args.remote.strip()
    if not branch:
        print("[ERROR] Branch name cannot be empty.")
        return 2
    if branch.lower() in PROTECTED_BRANCHES:
        print(f"[ERROR] Refusing to target protected branch '{branch}'. Use a feature branch instead.")
        return 2

    if not (ROOT / ".git").exists():
        print("[ERROR] Current directory is not a Git repository.")
        return 2

    cur = _current_branch()
    dirty = _tracked_dirty_files()
    print(f"[INFO] Repository: {ROOT}")
    print(f"[INFO] Current branch: {cur or '(detached HEAD)'}")
    print(f"[INFO] Target branch: {remote}/{branch}")
    print("[INFO] Private paths are untouched: " + ", ".join(PRIVATE_GUARD_PATHS))

    if dirty:
        print("[WARN] Tracked local modifications detected:")
        for line in dirty:
            print("  " + line)
        if not args.dry_run and not args.stash:
            print("[ERROR] Aborting to protect tracked modifications. Commit/discard them or re-run with --stash.")
            return 1

    if args.dry_run:
        print("[DRY-RUN] Checking remote branch reachability...")
        r = _run(["git", "ls-remote", "--heads", remote, branch], check=False, capture=True)
        if r.returncode != 0:
            print(f"[DRY-RUN] Could not contact remote '{remote}': {(r.stderr or '').strip()}")
            return 1
        line = (r.stdout or "").strip()
        if not line:
            print(f"[DRY-RUN] Remote branch '{remote}/{branch}' was not found.")
            return 1
        remote_sha = line.split()[0]
        local_sha = ""
        if _ref_exists(f"refs/heads/{branch}"):
            local_sha = (_run(["git", "rev-parse", f"refs/heads/{branch}"], capture=True).stdout or "").strip()
        print(f"[DRY-RUN] Remote SHA: {remote_sha}")
        print(f"[DRY-RUN] Local SHA:  {local_sha or '(branch not created locally yet)'}")
        if local_sha == remote_sha and cur == branch:
            print("[DRY-RUN] Already up to date.")
        else:
            print(f"[DRY-RUN] Would fetch '{remote}/{branch}', switch to '{branch}', and fast-forward merge.")
        return 0

    stashed = False
    try:
        if dirty and args.stash:
            print("[INFO] Stashing tracked local changes (private untracked files remain untouched)...")
            _run(["git", "stash", "push", "-m", f"update_from_branch auto-stash before {branch}"])
            stashed = True

        print(f"[INFO] Fetching {remote}/{branch}...")
        _run(["git", "fetch", remote, branch])

        remote_ref = f"refs/remotes/{remote}/{branch}"
        if not _ref_exists(remote_ref):
            raise RuntimeError(f"Fetched ref not found: {remote_ref}")

        if cur != branch:
            if _ref_exists(f"refs/heads/{branch}"):
                print(f"[INFO] Switching to local branch '{branch}'...")
                _run(["git", "checkout", branch])
            else:
                print(f"[INFO] Creating local tracking branch '{branch}' from {remote}/{branch}...")
                _run(["git", "checkout", "-b", branch, "--track", f"{remote}/{branch}"])

        print(f"[INFO] Fast-forwarding '{branch}' from {remote}/{branch}...")
        _run(["git", "merge", "--ff-only", f"{remote}/{branch}"])

        if not args.skip_checks:
            _run_checks()

        print(f"[OK] Successfully updated branch '{branch}' from {remote}/{branch}.")
        return 0
    except Exception as exc:
        print(f"[ERROR] {exc}")
        return 1
    finally:
        if stashed:
            print("[INFO] Note: your previous tracked modifications are saved in 'git stash list'.")


if __name__ == "__main__":
    raise SystemExit(main())
