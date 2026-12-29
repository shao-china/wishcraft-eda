---
name: wishcraft-hardware-agent
description: 面向嘉立创EDA专业版（.eprj3 与 lceda-pro CLI）的开放式任意芯片许愿式硬件开发与真增量 ECO 改版 Skill。当用户希望通过一句自然语言生成原理图、双层自动布线 PCB、BOM、Gerber 生产文件，或对现有工程追加/修改硬件需求时使用。
---

# WishCraft-EDA 开放式许愿硬件开发工作流

本 Skill 兼容 **DeepSeek Harness (DSH)**、**Claude Code**、**OpenAI Codex**、**Google Antigravity** 以及 **嘉立创专用 Agent**。执行硬件许愿或工程改版任务时严格遵循以下 5 步闭环协议：

## 1. 环境与真值优先（拒绝猜测引脚号与坐标）
1. 调用 `check_eda_env` 探测本机 Python 与嘉立创EDA专业版 `lceda-pro` CLI 环境。
2. 调用 `list_verified_parts` 查看已缓存的立创商城真实器件引脚表。
3. **面对任意陌生芯片**：
   - 若用户提供了本地 Datasheet（`.pdf` / `.md` / `.txt`），调用 `parse_local_datasheet` 抽取引脚表与封装；
   - 若由大模型或联网检索获得陌生芯片手册参数，调用 `reflect_custom_chip` 动态注册其完整引脚列表与 IPC 标准封装焊盘真值（或直接在 `synthesize_from_netlist_json` 的 `custom_chips` 字段中声明）。
   - **严禁直接手写未经校验的 `.esch2` / `.epcb2` 裸坐标！**

## 2. 符号化网表合成（Symbolic Netlist IR）
- 对于常见组合需求，可直接调用 `synthesize_wish_board` 一键端到端合成；
- 对于完全自定义或冷门芯片电路，由宿主大模型构建结构化 `netlist_plan` JSON（包含 `constraints`、`custom_chips`、`blocks`、`components`、`nets`），调用 `synthesize_from_netlist_json` 交由底层确定性几何引擎编译。
- 底层引擎会自动施加通用硬件防呆规则（Type-C `CC1/CC2` 独立 `5.1kΩ` 下拉、芯片供电轨 `100nF` 就近去耦、`I2C` `4.7kΩ` 上拉、关键复位/使能引脚悬空拦截）。

## 3. 闭环 ERC + 双层 A* 自动布线 + 0 DRC 核验
- 检查返回 JSON 中的 `erc.error_count == 0`、`autoroute.unrouted_nets == []`、`drc.error_count == 0`。
- 若存在单端悬空网络或漏连必选引脚，根据 `erc.violations` 修正 `netlist_plan` 后重新调用，直至 100% 零违例。

## 4. 真增量 ECO 改版与异常边界保护
- 当用户对已生成工程追加或变更需求时，必须调用 `apply_wish_eco`（而非删库重来），以自动创建 `.wishcraft-snapshots/` 快照、锁定未变更元件位号（`Designator` 与 `Unique ID`）和局部 PCB 布局，并输出 `ECO_Report.md`。
- 当改版触发物理面积不可行（`rolled_back == true`）时，向用户清晰汇报已自动无损回滚至安全快照，并给出 `recommended_min_board_mm` 最小可行尺寸建议。

## 5. 交付汇报清单
完成后向用户清晰列出生成的完整产物路径：
- 嘉立创EDA专业版工程索引（`<ProjectName>.eprj3`）
- RS-274X Gerber 与钻孔制板压缩包（`mfg/Gerber_<ProjectName>.zip`）
- 立创商城 SMT 贴片物料清单与预估成本（`mfg/BOM_<ProjectName>.csv`）
- SMT 贴片坐标文件（`mfg/CPL_PickAndPlace_<ProjectName>.csv`）
- 软硬协同引脚头文件（`firmware/board_pins.h`，含 MCU 板适用）与 `ECO_Report.md`（改版适用）
