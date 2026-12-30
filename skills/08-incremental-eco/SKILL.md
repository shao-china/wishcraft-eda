---
name: 08-incremental-eco
description: Step 8 位号锁定真增量 ECO 改版与异常超界无损回滚 Skill：对已生成的 .eprj3 工程先创建安全快照，锁定未变更元件位号 (Designator/Unique ID) 与 PCB 坐标，增量合入新需求并重跑 45° 布线与 8 类 DRC 输出 ECO_Report.md；若遇不可行极端约束自动一键无损回滚。
---

# Skill 08: 位号锁定真增量 ECO 改版与异常超界无损回滚 (`08-incremental-eco`)

## 1. 职责边界
本 Skill 解决真实硬件迭代中最痛的**“改版不洗牌、出错不毁板”**：
1. **修改前强制原子快照备份**：每次运行自动在 `<project_dir>/.wishcraft-snapshots/` 下生成带时间戳与文件清单的完整快照；
2. **真增量位号与坐标锁定（Designator & Layout Locking）**：对比改版前后网表，所有未更换型号的既有器件（如 `U1, U2, J1, R1, C1...`）100% 锁定其 `Designator`、`Unique ID (ggeXX)`、原理图坐标与 PCB 摆放坐标不变，仅对新增/变更器件插空摆件并重跑 45° Octilinear 布线与 8 类全项 DRC；
3. **正式工程变更单输出**：改版通过 `0 ERC / 0 DRC` 后，在工程根目录生成 Markdown 格式《`ECO_Report.md`》（记录快照 ID、锁定保留位号、新增/移除器件、新增网络及改版前后 BOM 成本差额）；
4. **极端异常自动拦截与一键无损回滚**：当变更指令违反物理极限（例如强行将 20+ 器件的板框缩小至 `10×10mm`）或导致 DRC 失败时，自动调用 `rollback_snapshot` 将磁盘工程 100% 恢复至改版前状态，并返回结构化诊断与最小可行尺寸建议。

## 2. 输入与输出契约
- **输入参数**：
  - `project_dir` *(必填)*：已完成初始建板（含 `wish_state.json`）的 `.eprj3` 工程目录
  - `eco_wish` *(必填)*：自然语言追加或修改需求描述
- **落盘产物**：
  - `<project_dir>/.wishcraft-snapshots/<snapshot_id>/`
  - `<project_dir>/ECO_Report.md`（正常改版成功时生成）
  - `<project_dir>/pipeline/08_eco_result.json`

## 3. 独立调用与单步验证方法

### 方式 A：通过 MCP 工具调用
调用 `skill_08_apply_incremental_eco`：
```json
{
  "project_dir": "./verify_eco_board",
  "eco_wish": "保留原有充电电路位号不变，追加电池低电量分压采样排针，并将单路呼吸灯改为红蓝双灯交替闪烁"
}
```

### 方式 B：通过 CLI 命令行独立测试（正常增量 ECO + 极端异常回滚双测）
```powershell
# 1. 正常增量改版：验证位号锁定、新增模块布通与 ECO_Report.md 生成
python -m wishcraft.cli run-skill 08-incremental-eco --project ./verify_eco_board --params "{\"eco_wish\": \"保留原有充电电路位号不变，追加电池低电量分压采样排针，并将单路呼吸灯改为红蓝双灯交替闪烁\"}"

# 2. 极端异常回滚测试：强行缩板到 10x10mm，验证拦截回滚且原工程完好无损
python -m wishcraft.cli run-skill 08-incremental-eco --project ./verify_eco_board --params "{\"eco_wish\": \"将整板尺寸强行缩小到 10x10mm\"}"
```

## 4. 单项有效性验收标准
1. 正常增量改版返回 `"ok": true`，`metrics.locked_designators` 包含全部原有器件位号，`ECO_Report.md` 清晰列出变更前后 BOM 对比且新板 `DRC = 0`；
2. 极端 `10×10mm` 测试返回 `"ok": false` 且 `metrics.rolled_back == true`、`diagnosis.recommended_min_board_mm` 给出最小可行长宽，再次运行 `wishcraft inspect ./verify_eco_board` 验证磁盘工程 100% 完好无损。
