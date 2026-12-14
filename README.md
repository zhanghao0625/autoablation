# AutoAblation

用同一基线做消融实验与参数实验。Python 3.9+，macOS / Linux，运行时仅需标准库。

**给 Codex 的提示词**

> 按 [program.md](program.md) 研究「目标」。新目标建独立工作区。先测基线，与我确认指标与预算后再自动迭代。

## 最终工作流程

![AutoAblation 最终工作流程，从研究目标、模块拆分和实验筛选，到独立复评、基线切换与下一轮研究](assets/workflow.png)

## 工作区

```mermaid
flowchart LR
  A["aa.py init"] --> B["workspaces/目标名/ · Git 忽略"]
  B --> C["request.json · 目标与预算"]
  B --> D["base/ → modified/ · 工作副本"]
  B --> E["rounds/轮次/"]
  E --> F["research/ · 差异与假设"]
  F -->|可选| G["screen/ · 保留与淘汰"]
  G --> H["design/ · 对照与计划"]
  F --> H
  H --> I["run/ · index.html 与 tree.json"]
  I --> J["baseline/ + baseline.json"]
```

```bash
W=$(python3 aa.py init study --goal "填写本次研究目标")
R="$W/rounds/r01"
```

每个目标使用新名称。只把可信的必要代码放进 `base/`，复制到 `modified/` 后修改。任务命令、私有接口和输出留在该工作区。密钥不得写入源码或计划。执行命令拥有当前用户权限。

## 填写 request.json

| 字段 | 内容 |
|---|---|
| `execution` | `smoke`、`train`、`evaluate` 分别填写前台命令数组。`max_parallel` 控制并发，`max_retries` 限制显存不足重试 |
| `training.iterations`、`train_seeds` | 固定正式预算与配对种子。另在 `confirmation_seeds` 预留不重叠的新种子 |
| `evaluation` | `primary` 主指标按优先级排序，`checks` 为约束，`descriptive` 只记录。可用 `labels` 和 `units` 设置显示 |
| `directions` | 主指标和约束逐项指定 `min`、`max` 或 `one`（接近 1） |
| `evaluation.policy` | 每项可设置 `min_gain`（仅主指标）、`tolerance`（允许退化）、`floor`、`ceiling`。使用指标原单位 |
| `resources` | `hosts`、`gpus_per_run`、`max_runs`、`max_iterations`。远程执行需 `execution.ssh=true` 及同路径共享目录 |
| `research` | 填写 `diagnosis`、基线 `measurement` 路径或 `test_note`。指标达成一致后设 `metrics_confirmed=true`。采用论文方案时记录 `method=paper2code`、`paper` 与 `reproduction_notes` |
| `parameters`、`research.parameters` | 基线参数和拟改动的值。只改参数时可省略 `research.source` |
| `modules` | 按差异编号分组，每处改动只分配一次。相互依赖的改动归到同组，`dependencies` 列出组内依赖的差异编号。否决模块填写 `changes` 与 `reject_reason` |

命令通过 `AA_VARIANT_JSON`、`AA_SEED`、`AA_ITERATIONS`、`AA_OUTPUT_DIR` 读取实际参数、种子、步数、输出目录。评测使用基线代码，写出扁平数值对象 `metrics.json` 和 `evaluation.required_outputs`。所有指标须为有限数值，`_pct` 结尾的指标须在 0 到 100 之间。逐样本配对时指定 `pair_by` 并提供 `trials.csv`。

```json
{
  "modules": {
    "rate": {
      "changes": ["param:rate"],
      "hypothesis": "提高更新幅度可降低固定步数下的误差",
      "metric": "error",
      "falsifier": "误差未达到约定降幅",
      "dependencies": [],
      "values": [0.1, 0.2, 0.4],
      "search": {"iterations": 20, "keep": 1}
    }
  }
}
```

消融模块省略 `values` 和 `search`。参数组的 `values` 须包含修改值，基线取值自动去重。省略 `search` 则全部正式训练。

## 执行

```bash
# 填好命令、测量条件与资源后，先预览。以下 --execute 仅用于获授权的任务。
python3 aa.py measure "$W/request.json" --out "$W/pilot"
python3 aa.py measure "$W/request.json" --out "$W/pilot" --execute
# 将 research.measurement 设为 pilot/measurement.json。先看差异，再填写 modules。
python3 aa.py research "$W/request.json"
python3 aa.py research "$W/request.json" --out "$R/research"
P="$R/research/research.json"
# 按配置二选一。普通候选直接生成。
python3 aa.py candidates "$P" --out "$R/design"
# 配置 search 时改用以下两行
# python3 aa.py screen "$P" --out "$R/screen" --execute
# python3 aa.py candidates "$P" --out "$R/design" --screen "$R/screen"
D="$R/design/plan.json"
python3 aa.py review "$D"
python3 aa.py run "$D" --out "$R/run"
python3 aa.py run "$D" --out "$R/run" --execute
python3 aa.py history "$R/run/tree.json"
```

- **筛选**　预留正式训练与复评预算，再从修改值出发覆盖间隔最大的取值。短训后优先保留指定指标达到改善门槛且满足约束的候选，同档按平均配对收益排序。每组取 `keep` 个点从头正式训练。`max_runs` 计筛选、正式和复评任务数，`max_iterations` 另计重试预留。基线测量单独计费。
- **切换**　至少两个正式种子。`metric` 指定的主指标在正式评测和独立复评中均须满足多数种子改善、平均收益大于 1e−9 且达到 `min_gain` 和配对差的一个标准误。其余指标满足容差与绝对界限。该门槛不代表统计显著性。未预留独立种子则保留基线。复评运行或核验失败时整轮未完成。
- **接续**　更新轮次、研究副本与改善需求，两次 `research` 均加 `--from-round "$R/run"`。程序核对历史实验树和原始回执，自动用上轮入选方案的可比数据替代沿用的旧测量。用 `research.evidence_from` 引用历史 `round` 和 `variant`。确需重复时填写 `research.repeat_reason`。
- **等待资源**　退出码 `3` 表示 GPU 不足，任务保留在队列，调度器已退出。资源可用后在原目录重跑相同的 `--execute` 命令，已完成任务不会重跑。
- **快照**　`snapshot "$D" --out "$R/run"` 只读刷新。`--next-check` 仅记录已核验的唤醒时间。外部任务用 `--from-json` 导入独立目录。采集时将原计划 `review` 输出中 `snapshot_identity` 的 `project`、`round`、`plan_digest` 写入快照顶层。冲突时拒绝导入，缺字段时仅作未核验展示。

```bash
python3 -B -m unittest discover -s tests
node tests/browser.cjs  # 可选，需 Playwright 与 Chromium
```
