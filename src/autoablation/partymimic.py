"""Read a PartyMimic VBot R18 workspace. Standalone so it can run over SSH stdin.

No training imports, GPU queries, unpickling, subprocesses or writes. Only read
the selected run's known log files, summary tables and archive directories.
"""
import csv
import json
import math
import re
import shlex
import statistics
import sys
import zipfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

ZONE = timezone(timedelta(hours=8))
TOTAL = 30000
ARMS = ("18a", "18b", "18c", "18d")
SMOKES = ("18a-s1", "18b-s1", "18c-s1", "18d-s1", "18b-s0")
METRICS = (
    "success_count success_pct success3_pct stable_s_p50 stable_s_mean hit120_pct "
    "hit_ms_mean output_Nm_p90 all_pct all_local_mm ground_pct ground_local_mm "
    "swing_rad_s_p90 vz_m_s_p90 moving_acc40_rms_p90 jerk40_rms_p90 "
    "action_delta_rms_p90 joint_rad_s_p90"
).split()


def _read(path):
    return path.read_text(encoding="utf-8", errors="replace").strip() if path.is_file() else ""


def _code(path):
    code = _read(path)
    return int(code) if re.fullmatch(r"-?\d+", code) else None


def _when(path):
    if path.is_file():
        return datetime.fromtimestamp(path.stat().st_mtime, ZONE).isoformat(timespec="seconds")
    return None


def _float(v):
    try:
        n = float(v)
        return n if math.isfinite(n) else None
    except (TypeError, ValueError):
        return None


def _table(path):
    if path.is_file():
        with path.open(encoding="utf-8", errors="replace", newline="") as f:
            for row in csv.DictReader(f):
                # Ignore partial log lines during a concurrent write.
                if None not in row and None not in row.values():
                    yield row


def _progress(path):
    points, speeds = [], []
    bad = False
    for r in _table(path):
        if not r.get("iteration", "").isdigit():
            continue
        step = int(r["iteration"])
        vals = {k: _float(r.get(k)) for k in ("wm_loss", "pi_loss", "sim_rew")}
        if None in vals.values() or _float(r.get("nonfinite")) != 0:
            bad = True
        points.append(dict(step=step, **vals))
        speed = _float(r.get("it_per_s"))
        if speed and speed > 0:
            speeds.append(speed)
    period = round(1 / statistics.median(speeds[-20:]), 6) if speeds else None
    if len(points) > 20:
        points = [points[round(i * (len(points) - 1) / 19)] for i in range(20)]
    return points, period, bad


def _results(root, name, finished):
    files = {
        "fall": [root / "fall" / (name + "-030000.npz")],
        "contact": [root / "contacts" / (name + ".npz")],
        "torque": [root / "torque" / (name + s) for s in (".npz", "-timeline.npz")],
        "tracking": [root / "tracking" / name / "030000" / "summary.json"],
    }
    required_arrays = {
        "fall": [{"actual", "reference", "trial_id", "numeric_valid"}],
        "contact": [{"trial_ids", "ground_force", "initial"}],
        "torque": [{"trial_id", "peak_by_joint"}, {"peak_5ms", "vel"}],
    }
    valid = []
    for key, paths in files.items():
        if (key, name) not in finished or not all(p.is_file() for p in paths):
            continue
        try:
            if key == "tracking":
                summary = json.loads(_read(paths[0]))
                if (not isinstance(summary, dict) or summary.get("count") != 1769
                        or type(summary.get("passed")) is not int or not 0 <= summary["passed"] <= 1769):
                    continue
            else:
                for p, keys in zip(paths, required_arrays[key]):
                    with zipfile.ZipFile(p) as archive:
                        names = {i.filename for i in archive.infolist() if i.file_size}
                        if not all(k + ".npy" in names for k in keys):
                            raise zipfile.BadZipFile("missing arrays")
        except (zipfile.BadZipFile, ValueError, OSError):
            continue
        valid.append(key)
    return valid


def _attempts(root, name):
    attempts = []
    for d in sorted(root.glob(f"retries-*/{name}-*")):
        log = d / "driver.log"
        if log.is_file():
            with log.open("rb") as f:
                f.seek(max(0, log.stat().st_size - 16384))
                oom = b"out of memory" in f.read().lower()
        else:
            oom = False
        attempts.append(dict(time=_when(d / "exit_code"), code=_code(d / "exit_code"),
                             error="显存不足" if oom else "启动失败"))
    return attempts


def _job(root, arm, seed, finished, evaluation):
    name = f"{arm}-s{seed}"
    folder = root / "train" / name
    cmd = folder / "command.sh"
    train = folder / "train_log.csv"
    host = _read(folder / "host").replace("yz-ai-4090-0", "baiduyun")
    retries = _attempts(root, name)
    try:
        gpus = [int(v) for v in shlex.split(_read(cmd))[3].split(",")]
    except (IndexError, ValueError):
        gpus = []
    curve, period, bad = _progress(train)
    step = curve[-1]["step"] if curve else 0
    rc = _code(folder / "exit_code")
    outputs, error = [], ""
    if rc is not None and rc != 0:
        stage, error = "failed", f"训练退出码 {rc}"
    elif bad or step > TOTAL:
        stage, error = "failed", "训练记录存在异常值"
    elif rc == 0:
        ckpt = folder / "ckpt_030000.pt"
        if step != TOTAL or not ckpt.is_file() or not ckpt.stat().st_size:
            stage, error = "failed", "训练步数或检查点缺失"
        else:
            outputs = _results(root, name, finished)
            stage = "completed" if len(outputs) == 4 else "evaluating"
            if evaluation is not None and stage != "completed":
                stage, error = "failed", "评测退出且产物不全"
    elif step:
        stage = "training"
    elif folder.is_dir():
        stage = "initializing"
    else:
        stage = "queued"
    updated = _when(folder / "exit_code") or _when(train) or _when(cmd)
    if stage in ("initializing", "training") and updated and (
            datetime.now(ZONE) - datetime.fromisoformat(updated) > timedelta(minutes=15)):
        stage, error = "unknown", "训练记录超过 15 分钟未更新"
    return dict(id=name, variant=arm, seed=seed, host=host or ("baiduyun2" if seed == 0 else "baiduyun3"),
                gpus=gpus, stage=stage, step=step, total=TOTAL, attempt=len(retries) + int(folder.is_dir()),
                error=error, outputs=outputs, seconds_per_step=period, curve=curve, retries=retries,
                started_at=_when(cmd), updated_at=updated, exit_code=rc)


def _metrics(path, groups):
    result = []
    for r in _table(path):
        if r.get("group") in groups and r.get("seed") in ("0", "1", "2"):
            vals = {k: _float(r[k]) for k in METRICS if k in r}
            result.append(dict(variant=r["group"], seed=int(r["seed"]), **vals))
    return result


def _continuity(path):
    for r in _table(path):
        vals = {k: _float(v) for k, v in r.items() if k not in ("group", "seed", "pair")}
        seed = int(r["seed"]) if r["seed"].isdigit() else r["seed"]
        yield dict(pair=r["pair"], variant=r["group"], seed=seed, **vals)


def collect(root):
    root = Path(root)
    if not (root / "train").is_dir() or not (root / "diagnostic").is_dir():
        raise ValueError("缺少 PartyMimic 训练或评测目录")
    evaluation = _code(root / "evaluation.exit")
    finished = set(re.findall(r"\bfinished\s+(fall|contact|torque|tracking)\s+(18[a-d]-s[012])\b",
                              _read(root / "evaluation.log")))
    jobs = [_job(root, arm, s, finished, evaluation) for arm in ARMS for s in range(3)]
    checks = dict(baseline=_read(root / "baseline.ok") == "ok", preflight=_read(root / "preflight.ok") == "ok",
                  training={"baiduyun2": _code(root / "validated-yz-ai-4090-02.exit"),
                            "baiduyun3": _code(root / "training-yz-ai-4090-03.exit")}, evaluation=evaluation)
    smoke = dict(passed=sum(_code(root / "smoke" / (n + ".exit")) == 0 for n in SMOKES), total=len(SMOKES))
    valid = (checks["baseline"] and checks["preflight"] and smoke["passed"] == smoke["total"]
             and evaluation == 0 and all(v == 0 for v in checks["training"].values())
             and all(j["stage"] == "completed" for j in jobs))
    diagnostic = root / "diagnostic"
    history = _metrics(diagnostic / "baseline-per-seed.csv", {f"{i}{a}" for i in (16, 17) for a in "abcd"})
    rows = [r for r in history if r["variant"] == "16d"] if checks["baseline"] else []
    if valid:
        current = _metrics(root / "per-seed.csv", ARMS)
        candidate = rows + current
        expected = {(arm, seed) for arm in ("16d", *ARMS) for seed in range(3)}
        valid = (len(candidate) == len(expected)
                 and {(r["variant"], r["seed"]) for r in candidate} == expected
                 and all(r.get(k) is not None for r in candidate for k in METRICS))
        if valid:
            rows.extend(current)
    continuity = diagnostic / ("continuity18.csv" if valid and (diagnostic / "continuity18.csv").is_file()
                               else "continuity-validation.csv")
    events = []

    def add(when, kind, message):
        if when:
            events.append(dict(time=when, kind=kind, message=message))

    if checks["baseline"]:
        add(_when(root / "baseline.ok"), "baseline", "历史评测基线核验通过")
    if checks["preflight"]:
        add(_when(root / "preflight.ok"), "smoke", f"启动校验通过，短训完成 {smoke['passed']}/{smoke['total']}")
    for j in jobs:
        for old in j["retries"]:
            add(old["time"], "failure", j["id"] + " " + old["error"])
        action = "补跑" if j["retries"] else "启动"
        cards = ",".join(map(str, j["gpus"]))
        add(j["started_at"], "retry" if j["retries"] else "start",
            f"{j['id']} 在 {j['host']} {action}，GPU {cards}")
        if j["exit_code"] is not None:
            add(j["updated_at"], "finish", f"{j['id']} 训练退出码 {j['exit_code']}")
    if evaluation is not None:
        add(_when(root / "evaluation.exit"), "evaluation", f"自动评测退出码 {evaluation}")
    return dict(jobs=jobs, checks=checks, smoke=smoke, verified=valid, history=history, rows=rows,
                continuity=list(_continuity(continuity)), events=sorted(events, key=lambda e: e["time"]),
                generated_at=datetime.now(ZONE).isoformat(timespec="seconds"))


if __name__ == "__main__":
    print(json.dumps(collect(sys.argv[1]), ensure_ascii=False, allow_nan=False))
