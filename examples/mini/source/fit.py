"""Small, real CPU regression fit. No packages or network required."""
import csv
import json
import math
import os
import random
import sys
from pathlib import Path

variant = json.loads(os.environ["AA_VARIANT_JSON"])
out = Path(os.environ["AA_OUTPUT_DIR"])
rng = random.Random(int(os.environ["AA_SEED"]))
smoke = sys.argv[1] == "smoke"
steps = 2 if smoke else int(os.environ["AA_ITERATIONS"])
weights = [0.0] * 4
data = []
for _ in range(100):
    x = rng.uniform(-1, 1)
    y = 0.2 + 0.5*x + 0.12*x*x + 0.15*math.sin(math.pi*x) + rng.gauss(0, 0.02)
    data.append(([1.0, x, x*x*variant["quadratic"], math.sin(math.pi*x)*variant["sine"]], y))

with (out / ("smoke.csv" if smoke else "curve.csv")).open("w", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["step", "mse"])
    for step in range(1, steps + 1):
        residuals = [sum(a*b for a,b in zip(weights, features))-y for features,y in data]
        mse = sum(e*e for e in residuals)/len(data)
        if not math.isfinite(mse):
            raise ValueError("Non-finite loss")
        for j in range(len(weights)):
            grad = sum(e*f[j] for e,(f,_) in zip(residuals,data))/len(data)
            weights[j] -= 0.25*grad
        writer.writerow([step, mse])
if not smoke:
    (out / "model.json").write_text(json.dumps(weights))
