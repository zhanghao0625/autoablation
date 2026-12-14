# 计划与配对统计

研究过程依次使用 [提出假设](../prompts/research.md)、[设计对照](../prompts/ablation.md)、[审查](../prompts/review.md) 和 [结果分析](../prompts/analysis.md)。下列 Python 接口仅生成数据，不会提交训练。

## 生成与检查

在仓库根目录运行以下示例，使用 Python 标准库。输入计划保持不变。

```sh
PYTHONPATH=src python3 - <<'PY'
import json
from pathlib import Path
from autoablation.design import generate, review
plan = json.loads(Path("examples/vbot_recovery/round18/plan.json").read_text())
plan["factor_hypotheses"] = {"progress_weight": "H1", "extra_smoothing_ms": "H2"}
grid = generate(plan, {"progress_weight": [0.5], "extra_smoothing_ms": [[100, 200]]})
print(review(grid))
print(json.dumps(grid["contrasts"], indent=2))
PY
```

`generate` 保留基线，替换其他候选和对照。各因素的基线值自动参与组合。每个背景下生成变化水平减基线水平的敏感性对照，其余因素固定在基线时再生成两两交互。没有假设映射的因素默认查找同名假设，找不到则生成待补充的文本。运行前要明确假设、核对新方案 ID 与适配器的对应关系，并进行人工或 Codex 审查。可用 `resources.max_runs` 限制新训练任务数，复用项不占用额度。

`review` 返回 `ok`、`errors`、`warnings`。单因素对照类型可选 `add_one`、`remove_one`、`replacement`、`sensitivity`，两组权重依次为 +1 与 −1。交互项 `interaction` 需要两个因素、各两个水平，四格均出现，相邻格权重相反。审查器能检查字段、对照结构及声明的共享预算，实际执行参数与评测数据仍需逐项核对。

## 统计与报告

`analysis.analyze(plan, rows)` 的输入是一组记录，每行含 `variant`、`seed` 和所有预注册的平铺指标。各组含复用基线必须各有一条有效记录对应每个种子。缺失、重复、非有限数或超出 0 至 100 的 `_pct` 指标会阻止正式比较。返回的 `complete` 表示数据完整性，不能单独用于判断研究目标是否已达成。

各方案见 `groups`，预注册对照见 `contrasts`。逐个训练种子计算加权和，再计算均值、样本标准差及种子数。单种子标准差记为 `null`。使用 `analysis.render_report(plan, result)` 生成 Markdown。配对子集必须先由评测端固定。例如 16d 分别和 18a、18b、18c 配对时若有效初态不同，这三个比较不能直接拼成一个交互项，应先计算四组共有的有效初态，并另报全样本恢复率。

## 按改善需求接续实验树

在计划旁放置同名的 `*.tree.json` 文件。例如 `plan.json` 配 `plan.tree.json`。若同目录有 `plan.tree.local.json`，将优先使用这份完整的本地配置。项目默认忽略此文件，生成的快照仍会包含其中的记录。训练计划和工作区指纹保持原样。可参考[第 18 轮](../examples/vbot_recovery/round18/plan.tree.json)及[单轮拟合示例](../examples/mini/plan.tree.json)。

| 字段 | 含义 |
|---|---|
| `project`、`round` | 与训练计划一致。同一项目内每轮使用独立编号和输出目录 |
| `goal` | 整个项目的任务目标。接续时可沿用旧树的目标 |
| `parent` | 实际继承的 `round` 和 `variant`，方案名与本轮 `baseline` 一致。独立起点可省略 |
| `need`、`reason` | 这一轮要改善的现象，以及上一轮留下的证据或新的使用需求 |
| `user_goals` | 可选列表。只记录用户提出的新增目标或优先级调整。每条包含 `text`，可附带时区的 `recorded_at`。默认 `status` 为 `active`，尚未纳入本轮实验的目标标为 `pending` |
| `needs` | 每个新训练方案的具体问题，键与所有 `source=train` 的方案一致。复用基线保留在原轮次 |
| `started_at` | 可选，带时区的实际启动时间。未提供时优先从训练记录取最早一次启动时间 |
| `directions` | 主指标及参与判定的约束指标。降低填 `min`，提高填 `max`，接近 1 填 `one` |
| `history` | 仅用于补录旧实验。按时间排列，每轮含 `round`、`need` 和 `arms`。有方向性结论的方案必须附 `evidence` |

「新增目标」和「研究假设」位于方案上方。「实验结论」位于各轮方案及展开的明细下方。每次快照把本轮 `研究进度.md` 的最新记录和核验状态写入 `tree.json`。旧轮次可以用 `progress_note` 补录结论。本轮经过核验且没有手写记录时，看板按方案的判定依据汇总结果。

训练完成数和评测文件齐全数不含复用基线。文件齐全后仍需核验。可在「实验结论」内展开此前记录和后续安排，总览保留下次唤醒时间。

本轮研究假设直接读取训练计划的 `hypotheses`，各轮单独编号。实验树按 `contrasts` 中权重为 +1 的非基线方案关联假设并去重。点击假设会高亮相应方案，展开方案可以查看对应假设的全文。高亮仅表示参与检验，能否支持假设需另看配对评测。历史回填时在各轮提供 `hypotheses`，在对应方案中填 `hypothesis_ids`。历史资料未记录假设时可以省略。

每次记录新增目标后，在下一次生成快照时更新看板。例如 `{"text": "让手部参与支撑，减少腿部集中发力。", "status": "pending"}` 会显示「待验证」。同一条目标只需在提出的轮次记录一次。新目标本身不会更改判色、训练或唤醒安排。

例如拟合示例的第二轮可以把 `both` 作为复用基线，单独研究噪声下的稳定性。以下为示意，要求另有与方案 ID 匹配的新训练计划。

```json
{
  "project": "curve_fit",
  "round": "round02",
  "parent": {"round": "round01", "variant": "both"},
  "need": "减小带噪样本上的预测偏差",
  "reason": "上一轮只测了无噪声样本，本轮保持验证点不变，单独研究训练噪声。",
  "needs": {
    "ridge": "抑制少量异常点造成的系数波动",
    "robust": "降低极端残差对拟合的影响"
  },
  "directions": {"rmse": "min", "mae": "min"}
}
```

首次审查和发布新一轮时，给 `review` 及 `run` 或 `snapshot` 传入 `--previous-tree results/mini/tree.json`。每次导入**时间上最新的整棵树**，再由 `parent` 选取任意更早的基线。这样从第 16 轮的 16d 另开第 18 轮时仍能看到第 17 轮。首次发布后，快照从本轮输出目录的 `tree.json` 接续，重算当前轮次，不重复追加。不要同时传入手工历史和旧树。独立旧计划缺少改善需求文件时，先显示原目标和假设，不自动推断优劣。

### 如何读颜色

- 历史回填用 `better`、`worse`、`mixed`、`neutral`、`pending` 解读当轮改善需求。读具体证据和代价。例如演示数据中 16d 标绿表示相对对照 B 的触地峰值下降且恢复率保持。
- 本轮数据未核验只显示任务状态。核验后对每个训练种子算候选与基线的差，再等权取均值。连续性指标只使用当前方案对应的共同有效子集。方向 `one` 比较每个种子相对 1 的绝对偏差，详情仍显示原量纲的差值。
- 至少一项主指标改善、参与判定的其他指标都未退化且达到明确的恢复率下限时标绿。主指标有退化且没有改善项时标红。升降混合或主指标改善但恢复率未达标时标橙。主指标持平或方向缺失时标灰。描述指标不参与判色。
- 颜色表示相对变化方向。实际采纳前还需要核查种子波动、独立初态、接触冲击、失败案例和跟踪代价。
