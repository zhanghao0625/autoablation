"""Finite command runner. No resident service or repeated remote status checks."""
import json
import os
import re
import shlex
import shutil
import subprocess
import threading
import uuid
from collections import deque
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime, timezone
from pathlib import Path

from . import evaluator, experiment, monitor, search, workspace

_LOCAL = {"local", "localhost", "127.0.0.1"}
_NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
_ID = re.compile(r"[\w][\w.-]*")
_SSH = ["ssh", "-oBatchMode=yes", "-oConnectTimeout=10"]
_OOM = re.compile(r"out of memory|\bOOM\b", re.IGNORECASE)


class ResourcesPending(RuntimeError):
    """The finite scheduler exited with queued work and no available GPU group."""


def _now():
    return datetime.now(timezone.utc).isoformat()


def _jobs(plan):
    jobs = []
    for variant, spec in plan["variants"].items():
        if spec["source"] == "reuse":
            continue
        if spec["source"] != "train" or not _ID.fullmatch(variant):
            raise ValueError(f"Invalid training variant: {variant}")
        for seed in plan["train_seeds"]:
            if type(seed) is not int or seed < 0:
                raise ValueError(f"Invalid seed: {seed}")
            jobs.append(dict(id=f"{variant}-s{seed}", variant=variant, seed=seed,
                             host="", gpus=[], stage="queued", step=0,
                             total=plan["training"]["iterations"], attempt=0,
                             smoke_attempt=0, smoke_passed=False, error="", outputs=[]))
    if len({j["id"] for j in jobs}) != len(jobs):
        raise ValueError("Duplicate job IDs")
    return jobs


def _validate(plan):
    if plan.get("example_only") or plan.get("adapter", "command") != "command":
        raise ValueError("Read-only example. Prepare an executable plan first.")
    cfg = plan.get("execution") or {}
    for stage in ("smoke", "train", "evaluate"):
        argv = cfg.get(stage)
        if not isinstance(argv, list) or not argv or not all(isinstance(a, str) and a for a in argv):
            raise ValueError(f"execution.{stage} must be a nonempty argument list")
    if not isinstance(cfg.get("source"), str) or not cfg["source"]:
        raise ValueError("execution.source must point to a trusted code directory")
    timeout = cfg.get("timeout_seconds")
    if timeout is not None and (type(timeout) is not int or timeout <= 0):
        raise ValueError("timeout_seconds must be a positive integer")
    resources = plan.get("resources", {})
    hosts = resources.get("hosts")
    if not isinstance(hosts, list) or not hosts or not all(isinstance(h, str) and _NAME.fullmatch(h) for h in hosts):
        raise ValueError("Specify an explicit list of local hosts or SSH aliases")
    if set(hosts) - _LOCAL and cfg.get("ssh") is not True:
        raise ValueError("Remote dispatch requires execution.ssh=true and a shared run directory")
    for key, val, low in [("gpus_per_run", resources.get("gpus_per_run", 0), 0),
                          ("max_parallel", cfg.get("max_parallel", 1), 1),
                          ("max_retries", cfg.get("max_retries", 0), 0)]:
        if type(val) is not int or val < low:
            raise ValueError(f"Invalid {key}")
    names = plan["evaluation"].get("required_outputs", [])
    if not isinstance(names, list):
        raise ValueError("evaluation.required_outputs must be a list")
    for name in names:
        if not isinstance(name, str) or not _ID.fullmatch(name):
            raise ValueError(f"Expected a plain output name: {name}")


def _free(host):
    cmd = ["nvidia-smi", "--query-gpu=index,memory.used,utilization.gpu", "--format=csv,noheader,nounits"]
    if host not in _LOCAL:
        cmd = _SSH + [host, shlex.join(cmd)]
    lines = subprocess.check_output(cmd, text=True, timeout=30).splitlines()
    rows = [map(int, line.split(",")) for line in lines]
    return [idx for idx, mib, util in rows if mib < 100 and util == 0]


def _reserve(root, hosts, width):
    """Atomic GPU lease directories coordinate schedulers under one runs parent."""
    reason = "No idle GPU group"
    for host in hosts:
        if width == 0:
            return host, [], [], ""
        leases, gpus = [], []
        try:
            free = _free(host)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            reason = f"{host} unavailable: {exc}"
            continue
        location = workspace.lease_root(root) / ".aa-gpus" / ("local" if host in _LOCAL else host)
        location.mkdir(parents=True, exist_ok=True)
        for gpu in free:
            lease = location / str(gpu)
            try:
                lease.mkdir()
            except FileExistsError:
                continue
            leases.append(lease)
            gpus.append(gpu)
            if len(gpus) == width:
                return host, gpus, leases, ""
        for lease in leases:
            lease.rmdir()
    return "", [], [], reason


def _command(host, argv, cwd, env, log, timeout):
    """Only explicit remote mode uses SSH. No application data is uploaded."""
    kwargs = {"cwd": cwd, "env": {**os.environ, **env}}
    if host not in _LOCAL:
        marker = ".shared-" + uuid.uuid4().hex
        (cwd / marker).touch()
        command = shlex.join(["env", *(k+"="+v for k, v in env.items()), *argv])
        remote = f"cd {shlex.quote(str(cwd))} && test -f {marker} && exec {command}"
        argv, kwargs = _SSH + [host, remote], {}
    try:
        with log.open("wb") as out:
            result = subprocess.run(argv, **kwargs, stdout=out, stderr=subprocess.STDOUT,
                                    stdin=subprocess.DEVNULL, timeout=timeout, check=False)
    finally:
        if host not in _LOCAL:
            (cwd / marker).unlink(missing_ok=True)
    if result.returncode == 255 and host not in _LOCAL:
        raise ConnectionError("SSH disconnected; check remote ownership before resuming")
    return result.returncode


def _attempt(plan, root, job, smoke, update):
    config = plan["execution"]
    key = "smoke_attempt" if smoke else "attempt"
    number = job[key] + 1
    update(job, **{key: number}, error="", step=0, outputs=[],
           stage="validating" if smoke else "training")
    base = workspace.new_attempt(root, job["id"], number, smoke=smoke)
    output = base / "out"
    env = {"AA_JOB_ID": job["id"], "AA_SEED": str(job["seed"]),
           "AA_VARIANT": job["variant"], "AA_ATTEMPT": str(number),
           "AA_ITERATIONS": str(job["total"]), "AA_OUTPUT_DIR": str(output),
           "CUDA_VISIBLE_DEVICES": ",".join(map(str, job["gpus"])),
           "PYTHONDONTWRITEBYTECODE": "1"}
    entry = dict(id=job["id"], host=job["host"], gpus=job["gpus"], attempt=number,
                 started=_now(), exit_codes={})
    status = {"stage": "unknown", "error": "Interrupted"}
    try:
        variant = experiment.materialize(plan, job["variant"], base / "code")
        entry["plan_digest"] = workspace.plan_digest(plan)
        entry["input_digest"] = workspace.plan_digest([workspace.fingerprint(base / "code"), variant])
        env["AA_VARIANT_JSON"] = json.dumps(variant)
        for phase in (["smoke"] if smoke else ["train", "evaluate"]):
            cwd = base / "code"
            if phase == "evaluate":
                update(job, stage="evaluating", step=job["total"])
                if (output / "metrics.json").exists() or (output / "metrics.json").is_symlink():
                    raise ValueError("metrics.json must be produced by the independent evaluator")
                # Re-create evaluator code independently of training side effects.
                cwd = base / "evaluator"
                shutil.copytree(root / "source", cwd)
            log = base / (phase + ".log")
            code = _command(job["host"], config[phase], cwd, env, log,
                            config.get("timeout_seconds"))
            entry["exit_codes"][phase] = code
            if code:
                with log.open("rb") as f:
                    f.seek(max(0, log.stat().st_size - 16384))
                    oom = bool(_OOM.search(f.read().decode(errors="replace")))
                retry = oom and number <= config.get("max_retries", 0)
                status = dict(stage="queued" if retry else "failed",
                              error=f"{phase} exited {code}" + (" (OOM)" if oom else ""))
                return retry
        if smoke:
            status = dict(stage="queued", smoke_passed=True, error="")
        else:
            names = plan["evaluation"].get("required_outputs", [])
            evaluator.validate_outputs(plan, output)
            data = evaluator.read_metrics(plan, output)
            trials = output / "trials.csv"
            if trials.is_symlink():
                raise ValueError("Linked trials.csv")
            if trials.is_file():
                if (base.parent / "trials.csv").is_symlink():
                    raise ValueError("Linked published trial file")
                shutil.copyfile(trials, base.parent / "trials.csv")
            elif set(plan["evaluation"].get("pair_by", [])) - {"train_seed"}:
                raise ValueError("Missing trials.csv for paired comparisons")
            workspace.write_json(base.parent / "metrics.json", data)
            status = dict(stage="completed", outputs=names, error="")
    except (ConnectionError, subprocess.TimeoutExpired) as exc:
        status = dict(stage="unknown", error=str(exc))
    except (OSError, ValueError) as exc:
        status = dict(stage="failed", error=str(exc))
    finally:
        entry.update(ended=_now(), error=status["error"], stage=status["stage"])
        workspace.write_json(base / "result.json", entry)
        update(job, **status)
    return False


def _dispatch(plan, root, jobs, pending, smoke):
    hosts = deque(plan["resources"]["hosts"])
    width = plan["resources"].get("gpus_per_run", 0)
    limit = plan["execution"].get("max_parallel", 1)
    lock = threading.Lock()

    def update(job, **changes):
        with lock:
            job.update(updated_at=_now(), **changes)
            workspace.write_json(root / "jobs.json", jobs)

    with ThreadPoolExecutor(max_workers=limit) as pool:
        running = {}
        while pending or running:
            while pending and len(running) < limit:
                host, gpus, leases, reason = _reserve(root, hosts, width)
                if not host:
                    if not running:
                        for job in pending:
                            update(job, stage="queued", error=reason, waiting_for_resources=True)
                        return
                    break
                hosts.rotate(-1)
                job = pending.popleft()
                update(job, host=host, gpus=gpus, waiting_for_resources=False)
                task = pool.submit(_attempt, plan, root, job, smoke, update)
                running[task] = job, leases
            if running:
                for task in wait(running, return_when=FIRST_COMPLETED).done:
                    job, leases = running.pop(task)
                    retry = task.result()
                    if job["stage"] != "unknown":
                        for lease in leases:
                            lease.rmdir()
                    if retry:
                        pending.append(job)


def run_plan(plan: dict, run_dir: Path, *, execute=False, _internal=False) -> list:
    """Dry run by default. Re-entering an existing run schedules only queued work."""
    if not _internal and "experiment" in plan.get("execution", {}):
        source = Path(plan["execution"]["source"])
        experiment.verify(plan, source.parent / "plan.json")
    search.budget(plan)
    jobs = _jobs(plan)
    if not execute:
        return jobs
    _validate(plan)
    root = Path(run_dir).resolve()
    with workspace.exclusive_run(root):
        if (root / "jobs").is_symlink() or any((root / "jobs" / j["id"]).is_symlink() for j in jobs):
            raise ValueError("Refusing linked job directories")
        manifest = workspace.prepare(plan, root)
        study = plan["execution"].get("experiment")
        if study and workspace.plan_digest(manifest["files"]) != study["source_digest"]:
            raise ValueError("基线快照与拆分时不一致")
        previous = root / "jobs.json"
        if previous.exists():
            saved = json.loads(previous.read_text(encoding="utf-8"))
            keys = ("id", "variant", "seed", "total")
            if [[j[k] for k in keys] for j in saved] != [[j[k] for k in keys] for j in jobs]:
                raise ValueError("jobs.json does not match this plan")
            jobs = saved
            for job in jobs:
                if job["stage"] in {"validating", "training", "evaluating"}:
                    job.update(stage="unknown", error="Previous scheduler interrupted; verify ownership")
        workspace.write_json(previous, jobs)
        checks = deque(j for j in jobs if j["stage"] == "queued" and not j["smoke_passed"])
        _dispatch(plan, root, jobs, checks, True)
        if all(j["smoke_passed"] for j in jobs):
            work = deque(j for j in jobs if j["stage"] == "queued")
            _dispatch(plan, root, jobs, work, False)
        if monitor.waiting_for_resources(jobs):
            reason = next(j["error"] for j in jobs if j.get("waiting_for_resources"))
            raise ResourcesPending(reason)
        return jobs
