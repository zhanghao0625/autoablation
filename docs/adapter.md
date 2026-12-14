# 独立评测与 PartyMimic 快照

## 通用运行

每个方案和训练种子只对应一行结果。运行目录内的任务 ID 采用 `<variant>-s<seed>`。调度器完成评测后将 `metrics.json` 和可选的 `trials.csv` 从该次尝试的 `out/` 发布到 `jobs/<id>/`，首次使用的预训练对照也按此布局提供两张表。对照先核对评测版本、训练预算、初态和参考一致性。对外部导入的历史指标，框架无法仅凭表格证明原模型的来源。

- `metrics.json` 使用扁平数值字典，包含计划中的主指标、检查项和描述量。缺少数值、非有限值、重复键和保留字段 `variant` 或 `seed` 都会拒绝汇总。
- `evaluation.pair_by` 只有 `train_seed` 时使用训练种子配对。加入 `trial_id` 或其他配对字段后，每个任务还须输出 `trials.csv`，按同种子各方案的完整样本键集合严格匹配。保留失败样本，允许调整行序。可用 `evaluation.trials_per_seed` 固定每个种子的样本数。相同编号若对应不同初态，应加入 `initial_hash`、`reference_hash` 等键。
- `evaluator.collect(plan, run_dir)` 只在完成记录、训练步数、检查产物、尝试退出码、发布表和样本校验全部通过后返回指标行。若存在工作区清单，还会复核源码及计划摘要。

## VBot 第 18 轮

在仓库根目录执行下列命令。将服务器工作区绝对路径和本地输出目录替换为实际路径。公开的 `plan.tree.json` 使用模拟历史。采集真实训练时，在计划旁放置核实过的 `plan.tree.local.json`，避免混用演示数据。

```bash
PYTHONPATH=src python3 -B -m autoablation snapshot \
  examples/vbot_recovery/round18/plan.json \
  --host baiduyun3 --source /absolute/path/to/round18 \
  --out results/round18
```

也可以省略 `--host` 直接读取本地目录。适配器只读取现有记录，既不启动训练也不调用评测程序。时间采用北京时间。状态为采集时的文件证据，不探测 GPU 进程或占用。

- 训练速度取最近 20 个有效记录的每秒迭代数中位数，再换算成秒每步。训练曲线按全程等间隔抽取最多 20 个点，超过 15 分钟无日志更新标记未知。
- 历史失败单独保留。百度云 2 以 `validated-yz-ai-4090-02.exit` 为准，原调度失败退出码不覆盖补跑的复核结果。百度云 3 采用 `training-yz-ai-4090-03.exit`。
- 核验四类输出时同时读取评测结束日志、NPZ 文件目录和跟踪汇总。最终还要求五次短训通过、启动检查通过、双机复核与 `evaluation.exit` 均成功、每个方案的三个种子指标齐全。数值有效性和初态身份比对仍依赖服务器的独立评测程序。
- 历史表取自 `diagnostic/baseline-per-seed.csv`。16d 对 17a 的校验数据来自 `diagnostic/continuity-validation.csv`。第 18 轮结束后读取 `per-seed.csv` 与 `diagnostic/continuity18.csv`，后者必须由服务器现有诊断流程另行生成。按对照组、方案和种子保留连续性数据。各次对照共同成功的样本集不同，不能合成一条共享的 16d 连续性基线。
