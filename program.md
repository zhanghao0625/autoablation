# 自动研究

[命令与参数](README.md)。实验改动和产物保存在各自的目标工作区。

```mermaid
flowchart TD
    START["核对目标、验收指标、授权范围和总预算"] --> ACTIVE{"有待核查的实验？"}
    ACTIVE -->|无| BASE["新目标用 init 建工作区 · 核验基线"]
    ACTIVE -->|有| SNAPSHOT
    BASE --> RESEARCH["依据证据提出假设 · 拆分改动 · 审查"]
    RESEARCH -->|通过| RUN["短训通过后并行训练和评测"]
    RESEARCH -->|全部否决| HOLD
    RUN --> SNAPSHOT["用 snapshot 核对一次任务状态"]
    SNAPSHOT -->|任务在运行或等待资源| WAIT["估算下次检查时间 · 记录接续命令 · 核验同一对话的唤醒"]
    WAIT -->|唤醒| SNAPSHOT
    SNAPSHOT -->|资源已可用| RESUME["核对进程和产物 · 用原计划接续缺项"]
    SNAPSHOT -->|可修复异常| RESUME
    RESUME --> SNAPSHOT
    SNAPSHOT -->|正式评测齐全| COMPARE{"配对核验后，有合格候选？"}
    COMPARE -->|有| CONFIRM["用独立种子复评候选与基线"]
    COMPARE -->|无| HOLD["保留基线 · 记录失败证据"]
    CONFIRM -->|需等待| WAIT
    SNAPSHOT -->|复评齐全| RESULT
    CONFIRM -->|当次完成| RESULT{"复评通过？"}
    RESULT -->|是| PROMOTE["切换基线"]
    RESULT -->|否| HOLD
    HOLD --> REPORT["更新统一 HTML · 记录目标差距和剩余预算 · 汇报结论与链接"]
    PROMOTE --> REPORT
    REPORT --> DECIDE{"目标达成或触发停止条件？"}
    DECIDE -->|未达标且仍在授权与预算内 · 当次接续| RESEARCH
    DECIDE -->|已达标、预算不足或用户叫停| END["说明结果 · 停用唤醒"]
    DECIDE -->|需要授权或有具体阻塞| PAUSE["记录所需决策或资源 · 暂停唤醒"]
    SNAPSHOT -->|无法解决的阻塞| PAUSE
```
