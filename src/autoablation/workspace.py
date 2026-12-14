"""Local, immutable inputs and independent per-attempt working copies."""
import contextlib
import fcntl
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


def write_text(path, content):
    """Readers see either the previous value or the complete new value."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as f:
        try:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
            os.replace(f.name, path)
        finally:
            Path(f.name).unlink(missing_ok=True)


def write_json(path, value):
    write_text(path, json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n")


def plan_digest(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True, allow_nan=False).encode()).hexdigest()


@contextlib.contextmanager
def exclusive_run(root):
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".scheduler.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another scheduler owns this run") from exc
        yield


def _sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def fingerprint(tree):
    if tree.is_symlink():
        raise ValueError("Linked source snapshot")
    files = {}
    for path in sorted(tree.rglob("*")):
        if path.is_symlink():
            raise ValueError(f"Use regular files in the code snapshot: {path}")
        if path.is_file():
            files[path.relative_to(tree).as_posix()] = _sha256(path)
    if not files:
        raise ValueError("Empty source snapshot")
    return files


def verify(root):
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    if fingerprint(root / "source") != manifest["files"]:
        raise ValueError("Snapshot content changed. Restore or start a new run.")
    return manifest


def _git(source, *args):
    try:
        return subprocess.check_output(["git", "-C", str(source), *args],
                                       stderr=subprocess.DEVNULL)
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None


def prepare(plan, root):
    """Bind a run to one plan and one source tree, including uncommitted files."""
    source = Path(plan["execution"]["source"]).expanduser().resolve(strict=True)
    root = root.resolve()
    if not source.is_dir() or source == root or source.is_relative_to(root):
        raise ValueError("Choose a code directory outside the run directory")
    digest = plan_digest(plan)
    if (root / "plan.json").exists():
        if json.loads((root / "plan.json").read_text(encoding="utf-8")) != plan:
            raise ValueError("Existing plan.json differs")
    if (root / "manifest.json").exists():
        previous = verify(root)
        if previous["plan_sha256"] != digest or previous["source"] != str(source):
            raise ValueError("Run already bound to a different plan or source path")
        return previous
    if any((root / item).exists() for item in ("source", "jobs.json")):
        raise ValueError("Refusing to overwrite an unrecognized run")
    tracked = _git(source, "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", ".")
    excluded = {".git", ".env", ".venv", "venv", "__pycache__", ".DS_Store", ".pytest_cache"}

    def ignored(directory, entries):
        return {n for n in entries if n in excluded or n.endswith(".pyc") or Path(directory) / n == root}

    with tempfile.TemporaryDirectory(dir=root) as tmp:
        copy = Path(tmp) / "source"
        if tracked is None:
            shutil.copytree(source, copy, symlinks=True, ignore=ignored)
        else:
            # Read file contents from disk, not HEAD or the index.
            for name in set(os.fsdecode(tracked).split("\0")) - {""}:
                src = source / name
                if excluded.intersection(Path(name).parts) or src.is_relative_to(root):
                    continue
                if src.is_symlink() or src.is_dir() or not src.resolve().is_relative_to(source):
                    raise ValueError(f"Unsupported symlink or nested repository: {src}")
                if src.is_file():
                    (copy / name).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, copy / name)
        manifest = {"source": str(source), "plan_sha256": digest, "files": fingerprint(copy),
                    "git_head": (_git(source, "rev-parse", "HEAD") or b"").decode().strip() or None}
        copy.rename(root / "source")
    write_json(root / "plan.json", plan)
    write_json(root / "manifest.json", manifest)
    return manifest


def new_attempt(root, job_id, number, *, smoke=False):
    """Never reuse the directory of a failed or ambiguous attempt."""
    prefix = "smoke" if smoke else "attempt"
    path = root / "jobs" / job_id / f"{prefix}-{number:03d}"
    path.mkdir(parents=True, exist_ok=False)
    shutil.copytree(root / "source", path / "code")
    (path / "out").mkdir()
    return path
