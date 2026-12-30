---
name: 02-chip-grounding-datasheet
description: Step 2 开放式任意芯片三级真值反射与 Datasheet 解析 Skill：通过立创器件真值库、本地芯片手册 (.pdf/.txt/.md) 引脚抽取与 IPC-7351 封装几何合成，输出 100% 精确的引脚与焊盘真值 (02_grounded_parts.json)。面对任何陌生或自定义芯片时必须调用。
---

# Skill 02: 开放式任意芯片三级真值反射与手册解析 (`02-chip-grounding-datasheet`)

## 1. 职责边界
本 Skill 负责**彻底消灭大模型猜引脚号与猜封装坐标的幻觉**，提供三级真值获取机制：
1. **一级真值（立创已验证真值库 + `lceda-pro` 实时库反射）**：按型号（MPN）或立创 C 编号检索真实引脚列表、电气属性、单价与基础库/扩展库类型。
2. **二级/三级真值（本地 `.pdf` / `.txt` / `.md` 芯片手册自动解析 + 动态芯片注册）**：纯 Python 解压提取 PDF/文本手册中的 `Pin Configuration` 引脚表与封装名（如 `TSSOP-16`、`QFN-16`、`VSSOP-10`、`SOT-23-5`），自动按 **IPC-7351 标准间距规范**合成精确的原理图符号引脚坐标（`10 mil` 网格对齐）与 PCB 焊盘中心/尺寸/Courtyard 外框（`mil` 单位），并持久化缓存至 `<project_dir>/.part_cache/`。

## 2. 输入与输出契约
- **输入参数**：
  - `project_dir` *(必填)*：工程工作目录（若存在 `01_wish_spec.json` 会自动读取候选器件）
  - `part_queries` *(可选)*：待检索器件型号或立创 C 编号数组，如 `["CH224K", "INA226", "C14663"]`
  - `datasheet_paths` *(可选)*：本地芯片手册路径数组，如 `["examples/datasheets/DRV8833_motor_driver.txt"]`
  - `custom_chips` *(可选)*：内联声明任意陌生芯片引脚结构 `[{mpn, package, lcsc_code, pins:[{number, name, elec_type}]}]`
- **落盘产物**：
  - `<project_dir>/pipeline/02_grounded_parts.json`
  - `<project_dir>/.part_cache/*.json`（动态反射器件缓存）

## 3. 独立调用与单步验证方法

### 方式 A：通过 MCP 工具调用
调用 `skill_02_ground_chips`（或原子工具 `parse_local_datasheet` / `reflect_custom_chip`）：
```json
{
  "project_dir": "./verify_step_by_step",
  "datasheet_paths": ["examples/datasheets/DRV8833_motor_driver.txt"]
}
```

### 方式 B：通过 CLI 命令行独立测试
```powershell
python -m wishcraft.cli run-skill 02-chip-grounding-datasheet --project ./verify_step_by_step --params "{\"datasheet_paths\": [\"examples/datasheets/DRV8833_motor_driver.txt\"]}"
```

## 4. 单项有效性验收标准
1. 返回 `"ok": true`；
2. 打开 `pipeline/02_grounded_parts.json`，核验每个器件均包含完整的 `pins`（`number`, `name`, `elec_type`, `rel_x`, `rel_y`）与 `pads`（`num`, `rel_x_mil`, `rel_y_mil`, `width_mil`, `height_mil`），且 `len(pins) == len(pads)`；
3. 对本地手册 `DRV8833_motor_driver.txt`，准确识别出 `package: "TSSOP-16"` 与全部 `16` 个真实引脚（如 `Pin 12 = VM`, `Pin 13 = GND`）。
