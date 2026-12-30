---
name: 04-schematic-erc
description: Step 4 模块化正交原理图自动布图与 ERC 自愈闭环 Skill：按功能模块绘制蓝色虚线分区框与中文标题、精确引脚端点 Manhattan 正交引出导线与网络标签、运行 ERC 悬空/碰撞自愈并导出嘉立创 .esch2 与 schematic.svg。
---

# Skill 04: 模块化正交原理图自动布图与 ERC 自愈闭环 (`04-schematic-erc`)

## 1. 职责边界
本 Skill 将符号化网表 `03_netlist_ir.json` 编译为符合嘉立创EDA专业版 V4.1.x 规范的 `.esch2` V3 日志原理图：
- **内嵌自包含器件库**：在 `.esch2` 头部自动写入全部引用器件的 `SYMBOL`、`FOOTPRINT`、`DEVICE` `DOCHEAD` 块，保证工程在离线客户端打开绝不丢符号或封装；
- **工程师风格模块化分区排版**：按 `供电模块 -> 主控/核心芯片 -> 外设/接口` 自动划分矩形功能框与标题，分配稳定 `Unique ID`（`gge1..ggeN`）用于后续原理图与 PCB 一一对应；
- **精确端点对准与正交连线**：通过旋转变换计算每个引脚精确端点（`10 mil` 单位），向外正交引出导线并挂接网络标签，同分区近邻双端信号自动绘制 Manhattan L/Z 型直连总线；
- **ERC 闭环自愈**：检查单端悬空网络（`SINGLE_PIN_NET`）、未连必选引脚（`UNCONNECTED_PIN`）、可选悬空脚自动标注 `NC` 以及导线端点坐标重叠防短路自愈，直至 `erc_errors == 0`。

## 2. 输入与输出契约
- **输入参数**：
  - `project_dir` *(必填)*：包含 `pipeline/03_netlist_ir.json` 的工程目录
  - `max_erc_rounds` *(可选，默认 `3`)*：最大自愈重排轮次
- **落盘产物**：
  - `<project_dir>/sch/MainSchematic/P1.esch2`
  - `<project_dir>/preview/schematic.svg`
  - `<project_dir>/pipeline/04_erc_report.json`

## 3. 独立调用与单步验证方法

### 方式 A：通过 MCP 工具调用
调用 `skill_04_build_schematic_erc`：
```json
{
  "project_dir": "./verify_step_by_step"
}
```

### 方式 B：通过 CLI 命令行独立测试
```powershell
python -m wishcraft.cli run-skill 04-schematic-erc --project ./verify_step_by_step
```

## 4. 单项有效性验收标准
1. 返回 `"ok": true` 且 `metrics.erc_errors == 0`；
2. 浏览器打开 `<project_dir>/preview/schematic.svg`，检查功能模块虚线分区框、器件位号参数、绿色正交引线与蓝色网络标签排版清晰无重叠；
3. `<project_dir>/sch/MainSchematic/P1.esch2` 存在且可被 V3 解析器无报错读取。
