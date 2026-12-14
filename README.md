# AutoAblation

用同一基线做消融实验与参数实验。Python 3.9+，macOS / Linux，运行时仅需标准库。

**给 Codex 的提示词**

> 按 [program.md](program.md) 研究「目标」。新目标建独立工作区。先测基线，与我确认指标与预算后再自动迭代。每轮用 HTML 汇报。

## 工作流程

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
  H --> I["run/ · 状态与 tree.json"]
  I --> K["目标工作区 index.html · 统一汇报"]
  I --> J["baseline/ + baseline.json"]
```

```bash
W=$(python3 aa.py init study --goal "填写本次研究目标")
R="$W/rounds/r01"
```

每个目标使用独立名称。将可信的基线代码放进 `base/`，在 `modified/` 副本上修改。任务命令、私有接口和输出留在工作区。命令以当前用户权限执行，请勿将密钥写入源码或计划。

## 填写 request.json

| 字段 | 内容 |
|---|---|
| `execution` | `smoke`、`train`、`evaluate` 分别填写前台命令数组。`max_parallel` 控制并发，`max_retries` 限制显存不足重试 |
| `training.iterations`、`train_seeds` | 固定正式预算与配对种子。另在 `confirmation_seeds` 预留不重叠的新种子 |
| `evaluation` | `primary` 主指标按优先级排序，`checks` 为约束，`descriptive` 只记录。可用 `labels` 和 `units` 设置显示 |
| `directions` | 主指标和约束逐项指定 `min`、`max` 或 `one`（接近 1） |
| `evaluation.policy` | 每项可设置 `min_gain`（仅主指标）、`tolerance`（允许退化）、`floor`、`ceiling`。使用指标原单位 |
| `resources` | `hosts`、`gpus_per_run`。`max_runs` 包含筛选、正式训练和复评，`max_iterations` 另计重试预留。基线测量单独计费。远程执行需 `execution.ssh=true` 及同路径共享目录 |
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

消融模块省略 `values` 和 `search`。参数实验的 `values` 须包含修改值，自动排除基线值。省略 `search` 时全部正式训练。启用筛选时先预留正式训练和复评预算，再从修改值出发，优先选取与已有点间隔最大的值。短训后优先保留指定指标达到改善门槛且满足约束的候选，同档按平均配对收益排序。每组取 `keep` 个点从头训练。

## 执行

```bash
# 先预览。以下 --execute 仅用于获授权的任务。
python3 aa.py measure "$W/request.json" --out "$W/pilot"
python3 aa.py measure "$W/request.json" --out "$W/pilot" --execute
# 将 research.measurement 设为 pilot/measurement.json。先看差异，再填写 modules。
python3 aa.py research "$W/request.json"
python3 aa.py research "$W/request.json" --out "$R/research"
P="$R/research/research.json"
# 无 search 时直接生成候选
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

## 查看与接续

| 场景 | 处理 |
|---|---|
| 基线测量 | `measure --execute` 更新目标看板。已有测量记录用 `python3 aa.py measure-report "$W/request.json" --out "$W/pilot"` 更新，可加 `--from-json` 指定测量文件 |
| HTML 汇报 | 每个目标统一打开 `$W/index.html`。`run --execute` 与 `snapshot` 更新实验树，在同一页面切换「基线测量」和「任务明细」 |
| 刷新报告 | `python3 aa.py snapshot "$D" --out "$R/run"`。`--note` 将研究结论写进实验树。`--next-check` 记录已核验的唤醒时间 |
| 等待 GPU | 退出码 `3` 表示队列已保存、调度器已退出。资源可用时在原目录重跑原 `--execute` 命令，只接续排队任务 |
| 外部任务 | `snapshot --from-json` 导入独立目录。将原计划 `review` 输出中 `snapshot_identity` 的 `project`、`round`、`plan_digest` 写入快照顶层。冲突拒绝，缺字段仅作未核验展示 |
| 下一轮 | 更新轮次、研究副本与改善需求。两次 `research` 均加 `--from-round "$W/rounds/r01/run"` 指向上一轮，输出改用新目录。核验通过后沿用入选方案的可比数据 |
| 引用或重复实验 | `research.evidence_from` 引用历史 `round` 和 `variant`。重复实验须填写 `research.repeat_reason` |

已有测量记录按种子重算统计，核验状态仍由原流程决定。基线目录若有 `details.html`，统一看板会提供补充材料入口。仓库外的独立运行仍在输出目录生成 HTML。

**基线切换**需要至少两个正式种子和独立复评种子。两个阶段都要求 `metric` 在多数种子上改善，平均收益大于 1e−9 且达到 `min_gain` 和配对差的一个标准误，其他指标满足容差和绝对界限。该门槛不代表统计显著性。未预留复评种子时保留基线，复评运行或核验失败时整轮未完成。

## 测试

```bash
python3 -B -m unittest discover -s tests
node tests/browser.cjs  # 可选，需 Playwright 与 Chromium
```
