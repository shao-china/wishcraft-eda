---
name: wishcraft-hardware-agent
description: WishCraft-EDA 总控编排与路由索引 Skill：将许愿式硬件开发与增量改版拆解为 01～08 共 8 个职责单一、可独立调用与单步验证的模块化硬件 Skill，按用户任务精准路由到对应子 Skill 或多步 Workflow。
---

# WishCraft-EDA 8-Skill 模块化硬件开发总控索引

本仓库采用 **8-Skill 解耦流水线架构**（兼容 **DeepSeek Harness (DSH)**、**Claude Code**、**Codex**、**Google Antigravity** 与 **嘉立创专用 Agent**）。请勿用单一黑盒胡乱猜测芯片坐标，而是根据用户当前所处阶段，按需加载并调用以下 **8 个独立子 Skill**：

| 序号 | 子 Skill 目录与名称 | 对应 MCP 原子工具 | 核心职责与单步产出 |
| :--- | :--- | :--- | :--- |
| **01** | [01-wish-spec-planner](../01-wish-spec-planner/SKILL.md) | `skill_01_plan_wish_spec` | 自然语言需求拆解：供电树、功能分块、尺寸与 BOM 预算 (`01_wish_spec.json`) |
| **02** | [02-chip-grounding-datasheet](../02-chip-grounding-datasheet/SKILL.md) | `skill_02_ground_chips` | 任意芯片三级真值反射：立创库 / 本地 PDF&TXT 手册引脚表抽取与 IPC 焊盘合成 (`02_grounded_parts.json`) |
| **03** | [03-netlist-guardrail](../03-netlist-guardrail/SKILL.md) | `skill_03_build_guarded_netlist` | 符号化网表合成与电气防呆自愈：CC 下拉/PD 豁免、100nF 去耦、I2C 上拉 (`03_netlist_ir.json`) |
| **04** | [04-schematic-erc](../04-schematic-erc/SKILL.md) | `skill_04_build_schematic_erc` | 模块化分区正交原理图布图与 ERC 自愈闭环 (`P1.esch2` + `schematic.svg`) |
| **05** | [05-pcb-placement](../05-pcb-placement/SKILL.md) | `skill_05_place_pcb` | 物理面积可行性预检 + 板边锚定与拓扑引力零重叠自动摆件 (`pcb_placement_ratsnest.svg`) |
| **06** | [06-pcb-autoroute](../06-pcb-autoroute/SKILL.md) | `skill_06_autoroute_pcb` | **自研双层 45° Octilinear 协商拥塞 A\* 自动布线引擎**（零官方布线依赖，含平滑去锯齿与 GND 铺铜缝合，`pcb_layout.svg`） |
| **07** | [07-pcb-drc-mfg-export](../07-pcb-drc-mfg-export/SKILL.md) | `skill_07_verify_drc_and_export` | 独立图连通性证明 + 8 类全项几何 DRC + `.eprj3`/Gerber/BOM/CPL/`board_pins.h` 导出 |
| **08** | [08-incremental-eco](../08-incremental-eco/SKILL.md) | `skill_08_apply_incremental_eco` | 快照备份、位号与坐标锁定的真增量 ECO 改版 + `ECO_Report.md` + 异常超界无损回滚 |

## 路由与编排准则

1. **单步核验场景**：当用户指定测试某一步（如“测试你的摆件”、“只跑自研自动布线”、“解析这份芯片手册”）时，阅读对应编号的子 `SKILL.md` 并调用该步专属的 `skill_0X_*` 工具或 `python -m wishcraft.cli run-skill 0X-...`，汇报该步专属的 `pipeline/0X_*.json` 与 `preview/*.svg`。
2. **端到端全新建板场景**：按 `01 -> 02 -> 03 -> 04 -> 05 -> 06 -> 07` 顺序逐步推进（或通过 `run_skill_workflow` 执行 `workflows/01_full_wish_to_gerber.json`）；若涉及陌生芯片，在 Step 02/03 通过 `datasheet_paths`、`custom_chips` 或 `netlist_plan` 注入真值网表。
3. **需求变更与异常防护场景**：在已有工程上修改需求时，必须路由至 **Skill 08 (`08-incremental-eco`)**，严禁删掉原工程重新生成导致原有位号洗牌。
