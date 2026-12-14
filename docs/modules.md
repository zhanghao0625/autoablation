# AutoAblation 模块划分

**V0.1 实现** · Codex 管研究和定时接续，已有项目脚本管训练与评测，静态页面展示最近一次确认的结果。使用 [Codex 工作规则](../program.md) 和 [命令行入口](../aa.py)。[本地示例](../examples/mini/plan.json) 可验证端到端流程。

## 一、八个模块

| 模块 | 谁负责 | 输入 → 输出 | 第一版边界与 GitHub 参考 |
|---|---|---|---|
| 1. 研究目标与假设 | Codex | 用户目标、历史结论 → 目标、约束、可证伪假设 | 先定义成功和停止条件。沿用 [AutoResearch 的规则文件](https://github.com/karpathy/autoresearch/blob/master/program.md) |
| 2. 实验设计与审查 | Codex | 假设、基线差异 → `plan.json` | 区分新方法、模块消融和调参。审查对照、种子、预算和预期指标，允许否决全部候选。参考 [AI-Scientist-v3 候选模型](https://github.com/SakanaAI/AI-Scientist-v3/blob/main/src/variants_pipeline/models.py#L11-L51) 和 [审查规则](https://github.com/SakanaAI/AI-Scientist-v3/blob/main/src/prompts/variant_select.md#L36-L56) |
| 3. 项目适配与工作区 | 项目适配器 | 已审计划、项目路径 → 隔离目录、配置、代码差异、启动命令 | 先支持 PartyMimic。记录基线、工作区源码快照和评测版本。配置相同的种子可共享只读代码，输出分开。参考 [AI-Scientist-v3 工作区](https://github.com/SakanaAI/AI-Scientist-v3/blob/main/src/variants_pipeline/README.md#L49-L57) |
| 4. 调度与执行 | 现有服务器脚本 | 命令、资源 → 作业、日志、退出码、模型 | 复用短训、双卡分配、依赖和有限重试。每个任务只交给一个调度器。参考 [ARIS 实验队列](https://github.com/wanshuiyin/Auto-claude-code-research-in-sleep/blob/main/skills/experiment-queue/SKILL.md#L9-L15) |
| 5. 独立评测 | 项目评测脚本 | 通过校验的模型、固定初态与参考 → 逐样本及逐种子指标 | 模型完成即可评测。核验评测版本、输出覆盖率和配对身份。参考 [AI-Scientist-v3 宿主评测](https://github.com/SakanaAI/AI-Scientist-v3/blob/main/src/variants_pipeline/execute.py#L446-L489) |
| 6. 状态与唤醒 | 状态采集脚本 + Codex | 计划、服务器事实 → `status.json` 与下次检查时间 | 脚本汇总一次即退出。Codex 估时，更新并核验同一对话的定时任务。参考 [NanoResearch 阶段恢复](https://github.com/OpenRaiser/NanoResearch/blob/main/nanoresearch/pipeline/base_orchestrator.py#L127-L145) |
| 7. 统计、决策与记忆 | 统计脚本 + Codex | 完整指标、配对方案 → `metrics.csv`、研究进度记录 | 脚本计算，Codex 解释收益、代价、失败和下一轮。保留原始证据。参考 [Eureka 训练反馈](https://github.com/eureka-research/Eureka/blob/main/eureka/eureka.py#L190-L247) |
| 8. 实验看板 | 只读 HTML | 计划、状态、指标、研究进度 → `index.html` | 展示目标、下次检查、实验树、失败原因、最新结论。参考 [DVCLive 摘要与报告](https://github.com/treeverse/dvclive/blob/main/src/dvclive/live.py#L859-L901) |

八个模块按职责划分。第一版共用一个 Codex 对话，不为每个模块部署 Agent 或服务。

## 二、数据和接续

一个项目包含多轮实验，每轮有多个方案。**一个方案 × 一个训练种子 = 一个逻辑任务**。重试沿用同一任务 ID，另记尝试编号。训练种子和评测初态分开保存。参考 [MLflow 的运行记录](https://github.com/mlflow/mlflow/blob/master/mlflow/entities/run_info.py#L41-L48)。

| 文件 | 唯一写入方 | 最少记录 |
|---|---|---|
| `plan.json` | Codex，启动前定稿 | 项目、轮次、假设、基线、变量、配对、训练预算、评测约定。变更实验设计另开版本 |
| `status.json` | 状态采集脚本 | 快照时间、任务 ID、尝试编号、机器与卡、步数、阶段、退出码、评测完成项、错误、预计完成时间、已验证的下次检查时间 |
| `metrics.csv` | 统计脚本 | 项目、轮次、方案、种子、检查点、配对对象、指标、数值、单位、可用样本数及来源 |
| `研究进度.md` | Codex，按轮追加 | 研究目标、预算与停止条件、目录、被否决的方案、异常、证据、判断和接续安排。沿用现有文件 |
| `tree.json` | 实验树生成脚本 | 任务目标、各轮改善需求、父方案、改动和判定依据。下轮可从此处接续 |
| `index.html` | 看板生成脚本 | 内嵌上述数据的摘要，双击可打开。修改页面不会触发训练或调整调度 |

**每次唤醒**，Codex 先读进度并核对服务器状态。仍在运行时，按最慢队列剩余时间加未重叠的评测和余量估时，更新当前任务，核验成功后将下次检查时间交给采集脚本。生成快照和页面后结束回合。调度未核实就显示“未确认”。预计完成与下次检查分别显示。

**快照规则**，两台机器只提供原始事实，由同一采集端汇总后原子替换快照。离线或状态冲突标为未知，保留最后确认时间，禁止据此重复提交。页面显示快照时间，倒计时归零后显示“等待更新”。看板关闭不影响实验。

## 三、以 VBot 第 18 轮验收

[查看计划示例](../examples/vbot_recovery/round18/plan.json)。仅演示数据结构，不可直接发起训练。

| 场景 | 第一版必须做到 |
|---|---|
| 复用 16d | 三个基线种子单列。核对模型、评测版本和初态一致性，复用数据不计入新训练进度 |
| 18a–d 各三个种子 | 12 个新任务，分别展示训练完成数和评测齐全数。短训状态写入快照 |
| 两个种子启动时显存不足 | 保留两次失败记录，补跑后仍为 12 个任务。只有通过校验的结果可参与分析 |
| 训练完成但评测缺项 | 继续显示待评测或评测异常，缺失指标不填零，不宣布最佳方案 |
| 输出齐全 | 按种子计算全样本指标的配对差及交互项 18c − 18a − 18b + 16d，再汇总均值和样本标准差。全样本恢复率与共同成功样本的连续性分开，报告有效样本数 |
| 自动研究继续或结束 | 记录下一轮依据，达到约定停止条件则取消本实验唤醒。用户未授权新一轮时只汇报结果 |

## 四、接入顺序

1. **先只读接入**。用已有第 18 轮目录校验计划，复用 `status.py`、退出码和评测文件，生成一次快照与离线看板。不要重新训练。
2. **再接入执行**。适配器实现准备、提交、查询、评测四项操作，复用 `train_one.sh`、`dispatch.py`、`evaluate.py` 及实际补跑记录。首次启动与恢复走同一套任务去重检查。
3. **最后扩展**。第二个项目接入后再提取通用调度逻辑，按需增加视频对照和实时数据更新。第一版不引入数据库、常驻轮询服务或独立模型接口。
