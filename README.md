# AutoAblation

用 Codex 提出假设、设计对照并决定后续研究。Python 负责在隔离目录跑实验、检查配对、计算结果和生成可双击打开的离线 HTML。每次采集后结束，无需数据库或常驻服务。

[八个模块](docs/modules.md) · [研究与统计](docs/science.md) · [执行与故障恢复](docs/execution.md) · [评测和 VBot 适配](docs/adapter.md) · [Codex 接续规则](program.md)

## 三步跑一个完整实验

在仓库根目录运行。macOS 或 Linux，Python 3.9+，框架和 CPU 示例只用标准库。下方旧版 GPT 示例才需要另装依赖。

```bash
python3 aa.py review examples/mini/plan.json
python3 aa.py run examples/mini/plan.json --out results/mini --execute
open results/mini/index.html
```

示例使用合成数据，在线性拟合中分别加入二次项和正弦项。四个方案各跑三个种子。先短训，再正式拟合，在相同的 101 个留出点上独立评测。检查各组误差、配对差及交互项。相同目录重新运行只接续排队任务，测试标为失败或状态未知时先查证。

省略 `--execute` 只预览任务。带有 `execution` 的计划可以调用本机命令，只执行受信任且经过审查的计划。GPU 与 SSH 模式见 [执行器文档](docs/execution.md)。训练器、数据和模型留在目标工作区。

## 设计、复查及更新

```bash
python3 aa.py design examples/mini/plan.json --factors '{"sine":[true],"quadratic":[true]}' --out results/grid.json
python3 aa.py review results/grid.json
python3 aa.py snapshot examples/mini/plan.json --out results/mini
```

- `design` 以基线为原点生成全因子组合、单因素差值和二阶交互。每个方案可以引用同一源代码，通过环境变量读取独立配置。新文件若包含占位假设，先补全预测与反证条件。
- `snapshot` 只读采集，更新 `status.json`、`analysis.json`、`tree.json`、`report.md`、`metrics.csv` 和 `index.html`。用 `--note` 追加到本轮的 `研究进度.md`。页面只展示上次采集的数据，刷新浏览器不会主动连接服务器。
- `--next-check` 只记录已经由 Codex 核验的带时区时间。实际定时任务由 [program.md](program.md) 中的当前对话管理，不提供额外调度服务。电脑需要保持唤醒，使用本地文件时桌面应用也需要保持运行。
- VBot 训练记录可用 [第 18 轮只读计划](examples/vbot_recovery/round18/plan.json)。它读取特定的 PartyMimic 目录，拒绝启动训练。其他项目可使用通用命令计划。

## 实验树

「任务明细」以任务目标为树根，每轮依次展示新增目标、研究假设、实验方案和实验结论。点击一条假设可高亮本轮相关方案，再次点击取消高亮。点击轮次标题展开该轮的实验矩阵。点击树上的方案卡片或矩阵中的方案编号，查看对照证据、历史种子指标或本轮的种子任务。可以在方案内按任务、服务器或状态筛选，点击任务查看配置和重试记录。

每轮在计划旁填写 `plan.tree.json`。如有仅供本地使用的记录，保存为 `plan.tree.local.json`。程序优先读取本地版本，Git 默认忽略它。公开示例中的历史结论为演示数据。首次接续时用 `--previous-tree` 导入上轮的 `tree.json`，用 `parent` 指向实际基线。见[改善需求与判色规则](docs/science.md#按改善需求接续实验树)。

## 验证

```bash
PYTHONPATH=src python3 -m unittest discover -s tests
```

可选浏览器测试需要本地 Playwright 和 Chromium。生成 CPU 示例后运行 `node tests/browser.cjs mini`。另有第 18 轮快照时运行 `node tests/browser.cjs mini round18`。测试打开本地 HTML 并检查切换、筛选、导出和不同视口宽度。

---

## 原始 AutoResearch GPT 示例

以下内容仅用于 GPT 示例，使用独立的 [program.gpt.md](program.gpt.md)。

![teaser](progress.png)

*One day, frontier AI research used to be done by meat computers in between eating, sleeping, having other fun, and synchronizing once in a while using sound wave interconnect in the ritual of "group meeting". That era is long gone. Research is now entirely the domain of autonomous swarms of AI agents running across compute cluster megastructures in the skies. The agents claim that we are now in the 10,205th generation of the code base, in any case no one could tell if that's right or wrong as the "code" is now a self-modifying binary that has grown beyond human comprehension. This repo is the story of how it all began. -@karpathy, March 2026*.

The idea: give an AI agent a small but real LLM training setup and let it experiment autonomously overnight. It modifies the code, trains for 5 minutes, checks if the result improved, keeps or discards, and repeats. You wake up in the morning to a log of experiments and (hopefully) a better model. The training code here is a simplified single-GPU implementation of [nanochat](https://github.com/karpathy/nanochat). The core idea is that you're not touching any of the Python files like you normally would as a researcher. Instead, you are programming the `program.gpt.md` Markdown files that provide context to the AI agents and set up your autonomous research org. The default `program.gpt.md` in this repo is intentionally kept as a bare bones baseline, though it's obvious how one would iterate on it over time to find the "research org code" that achieves the fastest research progress, how you'd add more agents to the mix, etc. A bit more context on this project is here in this [tweet](https://x.com/karpathy/status/2029701092347630069) and [this tweet](https://x.com/karpathy/status/2031135152349524125).

## How it works

The repo is deliberately kept small and only really has three files that matter:

- **`prepare.py`** — fixed constants, one-time data prep (downloads training data, trains a BPE tokenizer), and runtime utilities (dataloader, evaluation). Not modified.
- **`train.py`** — the single file the agent edits. Contains the full GPT model, optimizer (Muon + AdamW), and training loop. Everything is fair game: architecture, hyperparameters, optimizer, batch size, etc. **This file is edited and iterated on by the agent**.
- **`program.gpt.md`** — baseline instructions for one agent. Point your agent here and let it go. **This file is edited and iterated on by the human**.

By design, training runs for a **fixed 5-minute time budget** (wall clock, excluding startup/compilation), regardless of the details of your compute. The metric is **val_bpb** (validation bits per byte) — lower is better, and vocab-size-independent so architectural changes are fairly compared.

If you are new to neural networks, this ["Dummy's Guide"](https://x.com/hooeem/status/2030720614752039185) looks pretty good for a lot more context.

## Quick start

**Requirements:** A single NVIDIA GPU (tested on H100), Python 3.10+, [uv](https://docs.astral.sh/uv/).

```bash

# 1. Install uv project manager (if you don't already have it)
curl -LsSf https://astral.sh/uv/install.sh | sh

# 2. Install dependencies
uv sync

# 3. Download data and train tokenizer (one-time, ~2 min)
uv run prepare.py

# 4. Manually run a single training experiment (~5 min)
uv run train.py
```

If the above commands all work ok, your setup is working and you can go into autonomous research mode.

## Running the agent

Simply spin up your Claude/Codex or whatever you want in this repo (and disable all permissions), then you can prompt something like:

```
Hi have a look at program.gpt.md and let's kick off a new experiment! let's do the setup first.
```

The `program.gpt.md` file is essentially a super lightweight "skill".

## Project structure

```
prepare.py      — constants, data prep + runtime utilities (do not modify)
train.py        — model, optimizer, training loop (agent modifies this)
program.gpt.md      — agent instructions
pyproject.toml  — dependencies
```

## Design choices

- **Single file to modify.** The agent only touches `train.py`. This keeps the scope manageable and diffs reviewable.
- **Fixed time budget.** Training always runs for exactly 5 minutes, regardless of your specific platform. This means you can expect approx 12 experiments/hour and approx 100 experiments while you sleep. There are two upsides of this design decision. First, this makes experiments directly comparable regardless of what the agent changes (model size, batch size, architecture, etc). Second, this means that autoresearch will find the most optimal model for your platform in that time budget. The downside is that your runs (and results) become not comparable to other people running on other compute platforms.
- **Self-contained.** No external dependencies beyond PyTorch and a few small packages. No distributed training, no complex configs. One GPU, one file, one metric.

## Platform support

This code currently requires that you have a single NVIDIA GPU. In principle it is quite possible to support CPU, MPS and other platforms but this would also bloat the code. I'm not 100% sure that I want to take this on personally right now. People can reference (or have their agents reference) the full/parent nanochat repository that has wider platform support and shows the various solutions (e.g. a Flash Attention 3 kernels fallback implementation, generic device support, autodetection, etc.), feel free to create forks or discussions for other platforms and I'm happy to link to them here in the README in some new notable forks section or etc.

Seeing as there seems to be a lot of interest in tinkering with autoresearch on much smaller compute platforms than an H100, a few extra words. If you're going to try running autoresearch on smaller computers (Macbooks etc.), I'd recommend one of the forks below. On top of this, here are some recommendations for how to tune the defaults for much smaller models for aspiring forks:

1. To get half-decent results I'd use a dataset with a lot less entropy, e.g. this [TinyStories dataset](https://huggingface.co/datasets/karpathy/tinystories-gpt4-clean). These are GPT-4 generated short stories. Because the data is a lot narrower in scope, you will see reasonable results with a lot smaller models (if you try to sample from them after training).
2. You might experiment with decreasing `vocab_size`, e.g. from 8192 down to 4096, 2048, 1024, or even - simply byte-level tokenizer with 256 possibly bytes after utf-8 encoding.
3. In `prepare.py`, you'll want to lower `MAX_SEQ_LEN` a lot, depending on the computer even down to 256 etc. As you lower `MAX_SEQ_LEN`, you may want to experiment with increasing `DEVICE_BATCH_SIZE` in `train.py` slightly to compensate. The number of tokens per fwd/bwd pass is the product of these two.
4. Also in `prepare.py`, you'll want to decrease `EVAL_TOKENS` so that your validation loss is evaluated on a lot less data.
5. In `train.py`, the primary single knob that controls model complexity is the `DEPTH` (default 8, here). A lot of variables are just functions of this, so e.g. lower it down to e.g. 4.
6. You'll want to most likely use `WINDOW_PATTERN` of just "L", because "SSSL" uses alternating banded attention pattern that may be very inefficient for you. Try it.
7. You'll want to lower `TOTAL_BATCH_SIZE` a lot, but keep it powers of 2, e.g. down to `2**14` (~16K) or so even, hard to tell.

I think these would be the reasonable hyperparameters to play with. Ask your favorite coding agent for help and copy paste them this guide, as well as the full source code.

## Notable forks

- [miolini/autoresearch-macos](https://github.com/miolini/autoresearch-macos) (MacOS)
- [trevin-creator/autoresearch-mlx](https://github.com/trevin-creator/autoresearch-mlx) (MacOS)
- [jsegov/autoresearch-win-rtx](https://github.com/jsegov/autoresearch-win-rtx) (Windows)
- [andyluo7/autoresearch](https://github.com/andyluo7/autoresearch) (AMD)

## License

MIT
