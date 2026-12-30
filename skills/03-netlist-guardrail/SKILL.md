---
name: 03-netlist-guardrail
description: Step 3 符号化网表合成与通用硬件电气防呆自愈 Skill：构建绑定精确真值引脚的 NetlistIR，自动检查并补齐 Type-C 5.1kΩ CC 下拉（PD 诱骗芯片直驱时智能豁免）、IC 电源 100nF 去耦、I2C 4.7kΩ 上拉及短路/预算审计。
---

# Skill 03: 符号化网表合成与通用电气防呆自愈 (`03-netlist-guardrail`)

## 1. 职责边界
本 Skill 是连接“AI 逻辑意图”与“物理电路工程规范”的安全闸门：
- **精确引脚名/引脚号强校验**：拒绝任何不存在于 `VerifiedPart` 引脚真值表中的虚构引脚连接；
- **6 大通用电气防呆规则（自动诊断 + 自愈补齐）**：
  1. `POWER_GND_SHORT`：严查任意引脚同时跨接电源轨与 `GND`；
  2. `TYPEC_CC_PULLDOWN`：普通 Type-C 受电板自动在 `CC1`、`CC2` 独立补齐两颗 `5.1kΩ`（`C23186` 基础库）下拉电阻；若检测到 `CH224K`/`FUSB302`/`HUSB238` 等 PD 协议芯片直驱 CC，则**智能豁免**防止破坏快充握手！
  3. `IC_VDD_DECOUPLING`：遍历所有芯片 `U*` 的 `POWER` 引脚，对未配置高频退耦的供电轨自动补齐 `100nF`（`C14663` 基础库）去耦电容；
  4. `I2C_BUS_PULLUP`：自动为缺少上拉的开漏 `SDA` / `SCL` 总线补齐 `4.7kΩ`（`C23162` 基础库）上拉电阻至逻辑电源轨；
  5. `CRITICAL_ENABLE_RESET_FLOATING`：严查 `RESET/NRST/EN/CE/CHIP_PU` 等关键控制脚悬空；
  6. `BOM_BUDGET_AUDIT`：汇总立创实时参考单价并对比 `max_bom_cny` 预算约束。

## 2. 输入与输出契约
- **输入参数**：
  - `project_dir` *(必填)*：工程工作目录
  - `auto_fix_guardrails` *(可选，默认 `true`)*：是否自动插入缺失的防呆阻容
  - `netlist_plan` *(可选)*：由外部大模型编写的开放式陌生芯片自定义 JSON 网表计划
- **落盘产物**：
  - `<project_dir>/pipeline/03_netlist_ir.json`
  - `<project_dir>/pipeline/03_guardrail_report.json`

## 3. 独立调用与单步验证方法

### 方式 A：通过 MCP 工具调用
调用 `skill_03_build_guarded_netlist`：
```json
{
  "project_dir": "./verify_step_by_step",
  "auto_fix_guardrails": true
}
```

### 方式 B：通过 CLI 命令行独立测试
```powershell
python -m wishcraft.cli run-skill 03-netlist-guardrail --project ./verify_step_by_step
```

## 4. 单项有效性验收标准
1. 返回 `"ok": true` 且 `03_guardrail_report.json` 中 `"error_count": 0`；
2. 检查 `auto_fixes_applied` 列表：可清晰看到自动补齐了哪些 `100nF` 去耦电容、`4.7kΩ` I2C 上拉或 `5.1kΩ` CC 下拉电阻；
3. `within_budget` 为 `true`（预估 BOM 成本未超上限）。
