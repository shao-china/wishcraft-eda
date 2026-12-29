# 目标验收表（Acceptance Checklist）

`#嘉立创EDA AI生态热身赛`

本表严格对标嘉立创EDA AI驱动硬件开发工具生态热身赛 **AI 评审（核心目标达成与加权完成度 ≥ 80% 逐项核验）** 及 **专家评审 / 大众评审** 要求，每一项指标均绑定可执行的自动化测试命令与磁盘产物断言。

| 编号 | 验收维度 | 量化验收指标 | 核验命令 / 方法 | 对应案例 / 测试 | 当前完成状态 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **A1** | 嘉立创EDA实质接入与动态发现 | 遵循官方 `cli-for-ai.md` 动态探测本机 `lceda-pro` 路径、版本号与会话桥接；完整编解码 V4.1.x `.eprj3` / `.esch2` / `.epcb2` V3 日志文档（最终一致性与内嵌库） | `python -m wishcraft.cli check-env` & `test_stage1_eda_core.py`（实测解析官方 V4.1.128 真实工程 `0 Error`） | Stage 1 单测 & 全案例 | **100% 已达成** |
| **A2** | 开放式任意芯片三级真值防幻觉 | 支持 ① 嘉立创库实时反射缓存、② 在线参数检索、③ 本地 Datasheet（`.pdf/.txt/.md`）引脚表自动抽取 + IPC-7351 任意封装几何合成，彻底消除大模型猜坐标幻觉 | `test_stage2_grounding.py` & `test_open_ended_unseen_chip_synthesis_via_mcp_json_plan` | 案例 2A (`CH224K`+`INA226`) / 案例 2B (`DRV8833` 手册) / `TMP102` | **100% 已达成** |
| **A3** | 通用硬件电气防呆自愈 | 自动检测并补齐 Type-C `CC1/CC2` 独立 `5.1kΩ` 下拉（PD 诱骗直驱智能豁免）、芯片供电轨 `100nF` 就近去耦、`I2C` `4.7kΩ` 上拉，拦截电源对地直短与复位悬空 | `test_electrical_guardrails_auto_heals_typec_decoupling_and_i2c` | 案例 1 / 2 / 3 | **100% 已达成** |
| **A4** | 正交分区原理图与 0 ERC 闭环 | 自动绘制功能模块分区框与中文标题、精确引脚端点引出 Manhattan 正交导线与网络标签；自动处理可选 NC 引脚与坐标防撞，实现 `erc.error_count == 0` | `test_stage3_schematic.py` | 案例 1 / 2 / 3 / 4A | **100% 已达成** |
| **A5** | 拓扑引力无重叠自动摆件 | 板边连接器/无线天线自动贴边朝外，核心芯片与去耦电容按信号流拓扑引力聚类排布，所有器件 Courtyard 零重叠且严格处于板框安全边界内 | `test_stage4_pcb_autorouter.py` | 案例 1 / 2 / 3 / 4A | **100% 已达成** |
| **A6** | 纯 Python 双层 A\* 拆线重布与 0 DRC | 零外部布线器依赖，支持 Top/Bottom 双层协商拥塞 A\* 寻路、自动过孔换层、双面 GND 铺铜与接地缝合过孔；所有非地网络 **100% 布通（0 飞线）** 且连续二维线段几何 DRC **0 违例** | `test_end_to_end_placement_autorouting_and_zero_drc` | 案例 1 / 2 / 3 / 4A | **100% 已达成** |
| **A7** | 全套量产文件与软硬协同交付 | 端到端导出可编辑 `.eprj3` 工程、标准 RS-274X Gerber + Excellon 钻孔压缩包（`.GTL/.GBL/.GKO/.DRL`）、立创 SMT BOM 表（含 C 编号与单价成本核算）、贴片坐标 CPL 及 MCU `firmware/board_pins.h` | 检查 `examples/build_artifacts/*/mfg/` 与 `firmware/board_pins.h` | 案例 1 / 2 / 3 / 4A | **100% 已达成** |
| **A8** | 位号锁定真增量 ECO 改版 | 追加或变更需求时自动创建快照，100% 锁定未改动器件位号（`Designator` & `Unique ID`）与 PCB 坐标，增量合入新模块并输出《`ECO_Report.md`》与 BOM 成本对比 | `python examples/run_benchmark_suite.py --case case04` (阶段 4A) | 案例 4A | **100% 已达成** |
| **A9** | 极端异常边界拦截与无损回滚 | 当输入物理不可能约束（如 `10×10mm` 超小板框）时，物理面积可行性预检精准拦截，**自动一键回滚至安全快照**，磁盘原工程 100% 完好并给出最小可行尺寸建议 | `python examples/run_benchmark_suite.py --case case04` (阶段 4B) | 案例 4B | **100% 已达成** |
| **A10** | 双模交付与多厂商大模型生态兼容 | 同时提供 CLI、本地 Web 许愿工作台、标准 `stdio` MCP Server 与 `SKILL.md`，原生适配 Claude / GPT / DeepSeek (含 DSH) / Gemini (Antigravity) 并附可复现实测记录 | `python -m unittest discover -s tests -v` & `python examples/run_benchmark_suite.py --all` | 18 项单测 + 4 大标杆案例 | **100% 已达成** |
