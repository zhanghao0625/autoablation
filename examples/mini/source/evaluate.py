"""Fixed test grid. Neither seed nor variant changes the targets."""
import csv
import json
import math
import os
from pathlib import Path

out = Path(os.environ["AA_OUTPUT_DIR"])
a, b, c, d = json.loads((out / "model.json").read_text())
errors = []
with (out / "trials.csv").open("w", newline="") as f:
    writer = csv.writer(f)
    writer.writerow(["trial_id", "x", "target", "prediction"])
    for i in range(101):
        x = i/50 - 1
        y = 0.2 + 0.5*x + 0.12*x*x + 0.15*math.sin(math.pi*x)
        pred = a + b*x + c*x*x + d*math.sin(math.pi*x)
        writer.writerow([i, x, y, pred])
        errors.append(abs(y-pred))
metrics = {"mae": sum(errors)/len(errors),
           "rmse": math.sqrt(sum(e*e for e in errors)/len(errors))}
(out / "metrics.json").write_text(json.dumps(metrics, allow_nan=False))
