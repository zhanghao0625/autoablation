"""One-shot collection and ETA. Scheduling remains with the Codex conversation."""
import csv
import json
import math
import re
import statistics
from datetime import datetime, timedelta

from . import workspace


def snapshot_identity(plan):
    """Bind a snapshot to the plan, independent of the path to the local source copy."""
    if "execution" in plan:
        plan = {**plan, "execution": {**plan["execution"], "source": "source"}}
    return {"project": plan["project"], "round": plan["round"],
            "plan_digest": workspace.plan_digest(plan)}


def import_snapshot(plan, raw):
    if not isinstance(raw, dict):
        raise ValueError("外部快照应为 JSON 对象")
    identity = snapshot_identity(plan)
    for key, expected in identity.items():
        if key in raw and raw[key] != expected:
            raise ValueError(f"外部快照的 {key} 与当前计划不一致")
    if not identity.keys() <= raw.keys():
        return {**raw, "verified": False, "identity_warning": "外部快照缺少计划身份，仅展示未核验数据"}
    return raw


def waiting_for_resources(jobs):
    return (all(j["stage"] in ("completed", "queued") for j in jobs)
            and any(j["stage"] == "queued" and j.get("waiting_for_resources") for j in jobs))


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def timepoint(value):
    stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if stamp.tzinfo is None:
        raise ValueError("请指定时区，例如 +08:00")
    return stamp


def local_state(root):
    path = root / "jobs.json"
    jobs = json.loads(path.read_text(encoding="utf-8"))
    events = []
    for job in jobs:
        # Curves are optional. Only inspect the known output directory.
        jid = job["id"]
        if not re.fullmatch(r"[\w][\w.-]*", jid):
            raise ValueError("无效任务 ID")
        attempt = int(job.get("attempt", 0))
        folder = root / "jobs" / jid
        curve = folder / f"attempt-{attempt:03d}" / "out" / "curve.csv"
        if curve.is_file() and not curve.is_symlink():
            points = []
            with curve.open(encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    if not (row.get("step") or "").isdigit():
                        continue
                    point = {"step": int(row["step"])}
                    for k,v in row.items():
                        if k and k != "step":
                            try:
                                if math.isfinite(float(v)):
                                    point[k] = float(v)
                            except (ValueError,TypeError):
                                pass
                    if len(point)>1 and (not points or point["step"]>points[-1]["step"]):
                        points.append(point)
            if len(points)>80:
                points = [points[round(i*(len(points)-1)/79)] for i in range(80)]
            job["curve"] = points
            if job["stage"]=="training" and points:
                job["step"] = points[-1]["step"]
        job["retries"] = []
        for result in sorted(folder.glob("attempt-*/result.json")):
            record = json.loads(result.read_text(encoding="utf-8"))
            if record.get("id") != jid:
                raise ValueError(f"尝试记录不匹配 {jid}")
            ok = record["stage"]=="completed"
            if record["attempt"]<attempt:
                job["retries"].append({"time":record["ended"],"error":record["error"],
                                       "code":next((v for v in record["exit_codes"].values() if v),None)})
            events.append(dict(time=record["ended"], kind="finish" if ok else "failure",
                               message=jid+(" 训练与评测完成" if ok else " "+record["error"])))
    return {"jobs":jobs,"generated_at":now(),"events":events,"history":[],
            "smoke":{"passed":sum(bool(j.get("smoke_passed")) for j in jobs),"total":len(jobs)}}


def estimate(jobs, defaults):
    """List scheduling over known live lanes, preserving host affinity."""
    if any(type(value) not in (int,float) or not math.isfinite(value) or value < 0 for value in defaults.values()):
        raise ValueError("估算参数必须为非负数")
    if not jobs or any(j["stage"] in ("unknown", "failed", "blocked") for j in jobs):
        return None
    if all(j["stage"] == "completed" for j in jobs):
        return None
    speeds = [j.get("seconds_per_step") for j in jobs if (j.get("seconds_per_step") or 0) > 0]
    fallback = statistics.median(speeds) if speeds else defaults.get("seconds_per_step")
    lanes, pending = {}, []
    for j in jobs:
        host = j.get("host")
        key = (host, tuple(j.get("gpus") or [j["id"]]))
        if j["stage"] in ("completed", "evaluating"):
            lanes.setdefault(key, 0)
        elif j["stage"] == "queued":
            pending.append(j)
        elif j["stage"] in ("training", "initializing"):
            rate = j.get("seconds_per_step") or fallback
            if not rate or rate <= 0:
                return None
            lanes[key] = max(lanes.get(key, 0), (j["total"] - j["step"]) * rate)
        else:
            return None
    for job in pending:
        pool = [key for key in lanes if not job.get("host") or job["host"] == key[0]]
        if not pool or not fallback:
            return None
        key = min(pool, key=lanes.get)
        lanes[key] += job["total"] * fallback + defaults.get("startup_minutes", 0) * 60
    secs = max(lanes.values(), default=0)
    tail = defaults.get("evaluation_minutes", 0)
    if secs <= 0 and not tail:
        return None
    return {"training_minutes": math.ceil(secs / 60), "evaluation_minutes": tail,
            "margin_minutes": defaults.get("margin_minutes", 5)}


def summarize(plan, raw, next_check=None):
    stamp = timepoint(raw["generated_at"])
    expected = {f"{v}-s{s}": (v,s) for v, config in plan["variants"].items()
                if config["source"] == "train" for s in plan["train_seeds"]}
    jobs, seen = [], {}
    for job in raw["jobs"]:
        jid = job["id"]
        if (jid not in expected or jid in seen or type(job["seed"]) is not int
                or (job["variant"], job["seed"]) != expected[jid]):
            raise ValueError(f"任务不在计划中、重复或身份不符 {jid}")
        seen[jid] = job
    required = set(plan["evaluation"].get("required_outputs", []))
    total = plan["training"]["iterations"]
    for jid, (v, seed) in expected.items():
        j = dict(seen.get(jid, {"id":jid, "variant":v, "seed":seed, "stage":"unknown",
                               "step":0, "total":total, "error":"状态未返回"}))
        for k,default in dict(host="",gpus=[],outputs=[],error="",attempt=0).items():
            j.setdefault(k,default)
        if (type(j["step"]) is not int or type(j["total"]) is not int
                or j["total"] != total or not 0 <= j["step"] <= total):
            raise ValueError(f"{jid} 步数与计划不符")
        if j["stage"] not in ("queued", "validating", "initializing", "training", "evaluating",
                             "completed", "unknown", "failed", "blocked"):
            raise ValueError(f"{jid} 未知阶段")
        if j["stage"] == "completed" and (j["step"]!=total or not required.issubset(j.get("outputs", []))):
            j.update(stage="unknown", error="评测产物未齐")
        jobs.append(j)
    occupied = {}
    for j in jobs:
        if j["stage"] in ("training","initializing","validating"):
            for card in j["gpus"]:
                key = (j["host"],card)
                if key in occupied:
                    for conflict in (j,occupied[key]):
                        conflict.update(stage="unknown",error="多个在训任务声明同一张 GPU，请核验")
                occupied[key] = j
    waiting = waiting_for_resources(jobs)
    eta = None if waiting else estimate(jobs, plan.get("timing", {}))
    if eta:
        finish = stamp + timedelta(minutes=eta["training_minutes"]+eta["evaluation_minutes"])
        eta.update(finish=finish.isoformat(timespec="seconds"), suggested_check=(
            finish+timedelta(minutes=eta["margin_minutes"])).isoformat(timespec="seconds"))
    if next_check:
        next_check = timepoint(next_check).isoformat(timespec="seconds")
    return {**raw, **snapshot_identity(plan), "jobs": jobs, "eta": eta, "next_check": next_check,
            "waiting_for_resources": waiting,
            "trained": sum(j["stage"] in ("completed", "evaluating") and j["step"]==total for j in jobs),
            "evaluated": sum(j["stage"]=="completed" for j in jobs),
            "reused": sum(c["source"]=="reuse" for c in plan["variants"].values())*len(plan["train_seeds"])}
