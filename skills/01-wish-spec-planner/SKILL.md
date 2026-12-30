---
name: 01-wish-spec-planner
description: Step 1 一句话硬件需求拆解与架构规划 Skill：将自然语言硬件构想拆解为供电树、功能模块列表、候选核心芯片、板框尺寸与 BOM 预算约束 (01_wish_spec.json)。当用户提出新的硬件许愿或需要评估系统架构规格时独立调用。
---

# Skill 01: 一句话硬件需求拆解与架构规划 (`01-wish-spec-planner`)

## 1. 职责边界
本 Skill 负责**许愿式硬件开发的第一步（需求工程化结构化）**：不直接画图也不直接猜引脚，而是将用户的模糊自然语言构想转化为可量化校核的硬件规格书 `WishSpec`：
- **供电树规划（Power Rails）**：识别输入源（如 USB Type-C 5V / PD 12V~20V / 单节锂电池 3.7V~4.2V）与次级稳压轨（如 3.3V LDO）、最大电流预算。
- **功能模块划分（Functional Blocks）**：拆分为 `POWER`、`CORE`、`SENSOR`、`ACTUATOR`、`INTERFACE` 独立功能子块（直接决定后续原理图分区框）。
- **物理与成本边界（Board Constraints）**：提取板框长宽（`width_mm × height_mm`）、层数（默认 2 层）、安装孔需求与目标 BOM 预算上限（`max_bom_cny`）。

## 2. 输入与输出契约
- **输入参数**：
  - `project_dir` *(必填)*：工程输出目录路径
  - `wish` *(必填)*：一句话自然语言硬件构想
  - `project_name` *(可选)*：英文工程标识名
  - `model_spec` *(可选)*：默认 `rule_planner`，或指定 `anthropic` / `openai` / `deepseek` / `gemini`
- **落盘产物**：
  - `<project_dir>/pipeline/01_wish_spec.json`

## 3. 独立调用与单步验证方法

### 方式 A：通过 MCP 工具调用（面向 AI 宿主）
调用工具 `skill_01_plan_wish_spec`：
```json
{
  "project_dir": "./verify_step_by_step",
  "wish": "做一块 USB Type-C PD 快充诱骗与电流电压监测小板，支持 12V 诱骗输出并留 I2C 接口读取 INA226 功率，总 BOM 成本控制在 15 元内，尺寸 46x34mm",
  "project_name": "VerifyPdMeter"
}
```

### 方式 B：通过 CLI 命令行独立测试
```powershell
python -m wishcraft.cli run-skill 01-wish-spec-planner --project ./verify_step_by_step --params "{\"wish\": \"做一块 USB Type-C PD 快充诱骗与电流电压监测小板，支持 12V 诱骗输出并留 I2C 接口读取 INA226 功率，总 BOM 成本控制在 15 元内，尺寸 46x34mm\", \"project_name\": \"VerifyPdMeter\"}"
```

## 4. 单项有效性验收标准
1. 返回 JSON 顶层 `"ok": true`；
2. 磁盘生成 `pipeline/01_wish_spec.json` 且非空；
3. `wish_spec.constraints` 准确提取出 `width_mm: 46.0`、`height_mm: 34.0`、`max_bom_cny: 15.0`；
4. `candidate_parts` 清单包含核心器件（如 `CH224K`、`INA226AIDGSR`、`AMS1117-3.3` 等）。
