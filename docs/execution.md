# 执行器与项目工作区

## 本地验收

使用 Python 3.9 及以上版本，当前执行器依赖 POSIX 文件锁。以下命令在仓库根目录运行。第一个命令只列出任务，第二个命令实际执行 [CPU 回归示例](../examples/mini/plan.json)，再次执行同一命令会接续同一目录。

```bash
python3 aa.py run examples/mini/plan.json --out results/mini
python3 aa.py run examples/mini/plan.json --out results/mini --execute
```

运行外部命令前需要核对计划和代码来源。命令继承当前用户的权限，工作区隔离只分开文件，不提供系统沙箱。标为 `example_only` 的计划不可执行。

## 接入训练项目

给项目提供一个小型源码目录和三个前台命令。以下片段来自本地示例。每个命令采用参数数组，等待对应阶段真正完成后退出。不要在命令中启动后台训练后直接返回成功。

```json
{
  "resources": {"hosts": ["localhost"], "gpus_per_run": 0},
  "execution": {
    "source": "source",
    "smoke": ["python3", "fit.py", "smoke"],
    "train": ["python3", "fit.py", "train"],
    "evaluate": ["python3", "evaluate.py"],
    "max_parallel": 3,
    "max_retries": 1
  }
}
```

- `source` 相对于计划文件解析。仅放置运行需要的代码和配置，避免数据集、密钥、大文件和软链接。Git 工程读取当前工作区的已跟踪文件和未忽略的新文件，包括未提交改动。普通目录复制常规文件，排除常见缓存和虚拟环境。代码归档在输出目录的 `source/`，`manifest.json` 记录 Git HEAD、文件哈希和计划摘要。接续时复核快照，原目录后续的改动不进入已启动的轮次。
- 每个新方案和种子都必须通过短训。任一项未通过时，整批正式训练暂停。短训输出与正式任务独立。训练和评测各用新代码副本，两者通过输出目录共享模型。脚本应将模型和指标写入输出目录，不能依赖训练阶段的当前目录。
- 环境变量有 `AA_JOB_ID`、`AA_VARIANT`、`AA_VARIANT_JSON`、`AA_SEED`、`AA_ITERATIONS`、`AA_ATTEMPT`、`AA_OUTPUT_DIR`、`CUDA_VISIBLE_DEVICES`。短训和正式任务分别从第 1 次尝试开始计数。短训的具体步数由项目脚本设定。
- 评测成功时写出 `AA_OUTPUT_DIR/metrics.json`，内容为指标到有限数值的扁平映射，并提供 `evaluation.required_outputs` 列出的非空文件或有非空文件的目录。逐样本配对还需要 `trials.csv`，包含 `evaluation.pair_by` 除 `train_seed` 外的所有字段。声明 `source=reuse` 的方案不进入执行队列，需提前在 `jobs/<variant>-s<seed>/` 放置历史指标和配对记录，使用前核对基线来源及评测条件。
- 可选 `timeout_seconds` 限制每个命令耗时。调度器按 `max_parallel` 并行运行，默认 1。日志末尾出现 OOM 且退出非零时，在 `max_retries` 额度内重新排队，默认 0。每次正式补跑从训练开始，旧目录保留。

## GPU 与 SSH

`gpus_per_run` 等于 0 时隐藏 GPU。正整数表示每个任务所需的 GPU 数量。分配前查询 `nvidia-smi`，只取显存占用低于 100 MiB 且利用率为 0 的卡。输出目录拥有同一父目录的本执行器实例通过 `.aa-gpus/<host>/<gpu>/` 互斥。外部调度器不受此锁约束，仍可能同时抢占资源。资源不足时，队列会等待本批释放的卡。所有卡均被外部占用时，保存 queued 状态后退出，下次再接续。

SSH 需要显式设置 `execution.ssh=true`，并将 `resources.hosts` 设为登录用户已获授权的 SSH 别名。各节点须能通过**完全相同的绝对路径**访问共享输出目录和资源锁，支持原子目录操作与文件锁。命令开跑前检查随机共享标记。建议使用服务器上的绝对解释器路径。远程命令执行不自动上传或同步代码。此模式在测试中仅模拟了连接和故障，尚未用真机提交训练。

## 查看与恢复

`jobs.json` 每个逻辑任务一条记录，在阶段切换时原子更新。每次尝试独立保留日志和结果。单个成功任务的目录示例如下。

```text
jobs/linear-s0/
├── smoke-001/      # 短训代码、输出、日志和退出码
├── attempt-001/    # 正式训练及评测
│   ├── code/
│   ├── evaluator/
│   ├── out/
│   ├── train.log
│   ├── evaluate.log
│   └── result.json
├── metrics.json
└── trials.csv
```

同一轮只能有一个调度器。再次执行时只处理 queued 项，已完成项跳过。SSH 断线、超时或接续时仍标记执行中的任务进入 unknown，保留资源锁，先核查实际进程和产物，避免重复提交。不要直接删除正在使用的锁。如果已经确认旧进程退出且资源释放，可以清理对应的失效锁，并在新一轮计划中仅补失败任务。已有输出和失败日志保留供审计。
