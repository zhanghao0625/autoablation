"""Local, immutable inputs and independent per-attempt working copies."""
import contextlib
import fcntl
import hashlib
import json
import os
import re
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


def parse_json(text, source):
    """Reject duplicate keys before interpreting plans or hashing evidence."""
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError(f"JSON 键重复 {source}")
        return obj

    return json.loads(text, object_pairs_hook=unique)


def read_json(path):
    return parse_json(Path(path).read_text(encoding="utf-8"), path)


def write_json(path, value):
    write_text(path, json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n")


def plan_digest(plan):
    return hashlib.sha256(json.dumps(plan, sort_keys=True, allow_nan=False).encode()).hexdigest()


@contextlib.contextmanager
def exclusive_run(root, *, blocking=False):
    root.mkdir(parents=True, exist_ok=True)
    with (root / ".scheduler.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX if blocking else fcntl.LOCK_EX | fcntl.LOCK_NB)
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
    manifest = read_json(root / "manifest.json")
    if fingerprint(root / "source") != manifest["files"]:
        raise ValueError("Snapshot content changed. Restore or start a new run.")
    return manifest


def _git(source, *args):
    try:
        return subprocess.check_output(["git", "-C", str(source), *args],
                                       stderr=subprocess.DEVNULL)
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None


def copy_source(source, copy, root):
    """Capture tracked and untracked working files with the scheduler's exclusions."""
    tracked = _git(source, "ls-files", "--cached", "--others", "--exclude-standard", "-z", "--", ".")
    excluded = {".git", ".env", ".venv", "venv", "__pycache__", ".DS_Store", ".pytest_cache"}

    def ignored(directory, entries):
        return {n for n in entries if n in excluded or n.startswith(".env.") or n.endswith(".pyc") or Path(directory) / n == root}

    # In an ignored goal the enclosing checkout knows nothing about its private files.
    if tracked is None or (not tracked and goal_dir(source) and _git(source, "check-ignore", ".")):
        shutil.copytree(source, copy, symlinks=True, ignore=ignored)
    else:
        # Read file contents from disk, not HEAD or the index.
        for name in set(os.fsdecode(tracked).split("\0")) - {""}:
            src = source / name
            if excluded.intersection(Path(name).parts) or src.name.startswith(".env.") or src.is_relative_to(root):
                continue
            if src.is_symlink() or src.is_dir() or not src.resolve().is_relative_to(source):
                raise ValueError(f"Unsupported symlink or nested repository: {src}")
            if src.is_file():
                (copy / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, copy / name)


def prepare(plan, root):
    """Bind a run to one plan and one source tree, including uncommitted files."""
    source = Path(plan["execution"]["source"]).expanduser().resolve(strict=True)
    root = root.resolve()
    if not source.is_dir() or source == root or source.is_relative_to(root):
        raise ValueError("Choose a code directory outside the run directory")
    if "experiment" in plan["execution"] and root.is_relative_to(source):
        raise ValueError("模块实验输出目录不能放在冻结源码内")
    digest = plan_digest(plan)
    if (root / "plan.json").exists():
        if read_json(root / "plan.json") != plan:
            raise ValueError("Existing plan.json differs")
    if (root / "manifest.json").exists():
        previous = verify(root)
        if previous["plan_sha256"] != digest or previous["source"] != str(source):
            raise ValueError("Run already bound to a different plan or source path")
        return previous
    if any((root / item).exists() for item in ("source", "jobs.json")):
        raise ValueError("Refusing to overwrite an unrecognized run")
    with tempfile.TemporaryDirectory(dir=root) as tmp:
        copy = Path(tmp) / "source"
        if "experiment" in plan["execution"]:
            # Split designs are frozen snapshots, even in a Git-ignored output directory.
            shutil.copytree(source, copy, symlinks=True)
        else:
            copy_source(source, copy, root)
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


CHECKOUT = Path(__file__).resolve().parents[1]
GOALS = CHECKOUT / "workspaces"


def goal_dir(path):
    """Identify a private goal by its physical location, not a caller-supplied ID."""
    path = Path(path).resolve()
    if path.is_relative_to(GOALS) and path != GOALS:
        return GOALS / path.relative_to(GOALS).parts[0]
    return None


def lease_root(root):
    return GOALS if goal_dir(root) else root.parent


def new_goal(name, objective):
    if not re.fullmatch(r"[\w][\w.-]{0,79}", name) or not objective.strip():
        raise ValueError("请给出独立任务名和非空目标")
    if GOALS.is_symlink():
        raise ValueError("工作区目录禁止使用软链接")
    folder = GOALS / name
    folder.mkdir(parents=True, exist_ok=False)
    write_text(folder / ".gitignore", "*\n")
    for sub in ("base", "modified", "rounds"):
        (folder / sub).mkdir()
    request = {
        "project": name, "objective": objective.strip(), "round": "r01",
        "baseline": "base", "parameters": {},
        "research": {"source": "modified", "parameters": {}, "diagnosis": "",
                     "metrics_confirmed": False, "test_note": ""},
        "train_seeds": [], "confirmation_seeds": [], "training": {"iterations": None},
        "resources": {"hosts": ["localhost"], "gpus_per_run": 0},
        "execution": {"source": "base", "smoke": [], "train": [], "evaluate": []},
        "evaluation": {"primary": [], "checks": [], "policy": {}},
        "directions": {}, "modules": {},
    }
    write_json(folder / "request.json", request)
    return folder


def check_paths(plan_path, output=None, *inputs):
    """Keep generated files out of git and prevent crossing project boundaries."""
    owner = goal_dir(plan_path)
    for path in inputs:
        if path and (goal_dir(path) not in (None, owner) or GOALS.is_relative_to(path.resolve())):
            raise ValueError("不能跨目标混用研究或运行目录")
    if not output:
        return
    target = output.resolve()
    other = goal_dir(target)
    if owner and other != owner:
        raise ValueError("目标产物须写入该目标的独立工作区")
    if target.is_relative_to(CHECKOUT) and not other:
        raise ValueError("仓库内输出请先用 init 创建 workspaces/<目标>")
    if other and (other == target or not (other / ".gitignore").is_file()):
        raise ValueError("请选择 init 创建的工作区子目录")


def check_inputs(path, request):
    """Check paths embedded in the request as well as explicit CLI arguments."""
    paths = []
    for section, keys in (("execution", ("source",)),
                          ("research", ("source", "measurement", "reproduction_notes"))):
        config = request.get(section, {})
        if not isinstance(config, dict):
            raise ValueError(f"{section} 应为对象")
        for key in keys:
            if key in config:
                if not isinstance(config[key], str) or not config[key].strip():
                    raise ValueError(f"{section}.{key} 需为非空路径")
                paths.append(path.resolve().parent / config[key])
    check_paths(path, None, *paths)
