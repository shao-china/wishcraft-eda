# WishCraft-EDA：开放式许愿硬件开发 AI Agent

`#嘉立创EDA AI生态热身赛`

> **参赛赛道**：**AI Agent 赛道**（独立多模型 Agent + 标准 MCP Server + 跨平台 Agent Skill + 本地可视化 Web Studio）  
> **核心定位**：以**嘉立创EDA专业版（`.eprj3` V3 文件夹工程与 `lceda-pro` CLI）**为底座，实现面向**开放式任意芯片**的**一句话许愿式硬件开发与真增量 ECO 改版闭环**——从一句自然语言产品构想出发，自动完成器件真值选型、电气防呆、模块化正交原理图、ERC 自愈、拓扑引力自动摆件、Python 双层 A\* 拆线重布自动布线、0 DRC 几何校验，端到端交付可编辑 `.eprj3` 工程、RS-274X Gerber 制板包、立创 SMT BOM、贴片坐标（CPL）与 MCU `board_pins.h`。

---

## 一、解决的核心硬件工程痛点

传统“AI 画板”之所以停留在玩具演示，核心卡在三大断层：
1. **陌生芯片引脚与坐标幻觉**：大模型直接猜引脚号与 `(x, y)` 像素坐标，导致 95% 以上图纸引脚错位、短路或悬空。
2. **止步于原理图，跨不过“零 DRC 可打样 PCB”**：缺乏确定性封装防重叠摆件与双层避障拆线重布能力，无法直接导出可投产的 Gerber + BOM + CPL。
3. **改需求就推倒重来，缺乏工程级 ECO 增量改版**：追加一个功能就全部洗牌原有元件位号（`U1/R1/C1`）与局部布局，一旦新约束超物理极限还会直接写坏工程。

**WishCraft-EDA 的架构解法：**
- **开放式任意芯片三级真值反射（绝不猜坐标）**：大模型仅工作在**符号化网表中间表示（Symbolic Netlist IR）**层；引脚坐标与封装焊盘全部来自 ① `lceda-pro` 实时器件库反射、② 立创商城 C 编号真值库检索、③ 本地 Datasheet（`.pdf/.txt/.md`）实时引脚表解析 + IPC-7351 标准封装几何合成，并叠加通用电气防呆护栏（Type-C `CC1/CC2` 独立 `5.1kΩ` 下拉、IC 供电轨 `100nF` 就近去耦、`I2C` `4.7kΩ` 上拉、复位/使能悬空拦截）。
- **零外部软件依赖的双层协商拥塞 A\* 自动布线引擎**：内置物理面积可行性预检、板边连接器锚定 + 信号流引力无重叠摆件器，以及基于 PathFinder 思想的**双层（Top/Bottom）A\* + 自动打过孔换层 + 拆线重布（Rip-up & Reroute）+ 双面 GND 铺铜缝合**求解器，配合连续二维线段几何 DRC 校验器确保 **100% 布通率、0 DRC 违例**。
- **位号锁定的真增量 ECO 与快照无损自愈**：每次改版自动创建 `.wishcraft-snapshots/` 快照，锁定未变更元件位号（`Designator` & `Unique ID`）与 PCB 坐标，输出正式《工程变更通知单 `ECO_Report.md`》与 BOM 成本前后对比；遇到极端不可行约束（如强行缩板至 `10×10mm`）自动拦截并一键原子回滚。
- **双模全栈与多模型兼容**：零第三方 pip 强制依赖（仅需 Python 3.10+ 标准库），原生兼容 **Anthropic Claude、OpenAI GPT、DeepSeek & DeepSeek Harness (DSH)、Google Antigravity (Gemini)**、通义千问、智谱 GLM、Kimi、Ollama 及嘉立创专用 Agent。

---

## 二、系统架构与目录结构

```text
wishcraft-eda/
├── wishcraft/
│   ├── eda/
│   │   ├── cli_driver.py           # lceda-pro / easyeda-pro 运行时动态发现与会话桥接驱动
│   │   ├── eprj3_codec.py          # .eprj3 / .esch2 / .epcb2 V3 日志文档完整编解码器
│   │   └── snapshot.py             # 工程级原子快照备份、一键无损回滚与结构化 Diff
│   ├── ir/
│   │   └── schema.py               # WishSpec 需求规格与 Symbolic Netlist IR 数据模型
│   ├── grounding/
│   │   ├── part_reflector.py       # 一级真值：立创库反射缓存 + IPC-7351 任意封装几何合成器
│   │   ├── datasheet_retriever.py  # 二/三级真值：在线检索与纯 Python 本地 PDF/TXT 手册引脚抽取
│   │   └── design_guardrails.py    # 通用电气防呆与自动补齐规则引擎（CC下拉/去耦/I2C上拉/预算审计）
│   ├── synthesis/
│   │   ├── schematic_builder.py    # 模块化功能框分区 + Manhattan 正交原理图合成与 SVG 渲染
│   │   ├── erc_healer.py           # 原理图 ERC 诊断与自愈闭环（联动 eda.sch_Drc.check）
│   │   ├── pcb_placer.py           # 物理面积可行性预检 + 板边约束与拓扑引力无重叠自动摆件
│   │   ├── pcb_autorouter.py       # 自研双层 45° Octilinear 协商拥塞 A* 自动布线 + 平滑去锯齿 + GND 铺铜缝合
│   │   ├── drc_healer.py           # 8 类全项连续几何 DRC 校验器、.epcb2 编译与高清 PCB SVG 渲染
│   │   └── mfg_exporter.py         # RS-274X Gerber+Excellon 钻孔包、立创 BOM、贴片 CPL、board_pins.h
│   ├── skills_engine/              # 8-Skill 解耦执行引擎与 JSON Workflow 编排器
│   │   ├── base.py                 # SkillResult 与 pipeline/ 中间产物原子存储
│   │   ├── skills_01_to_04.py      # Skill 01～04 执行器
│   │   ├── skills_05_to_08.py      # Skill 05～08 执行器（含独立 06-pcb-autoroute 自研布线 Skill）
│   │   └── registry.py             # Skill 注册表与工作流运行器
│   ├── eco/
│   │   └── eco_engine.py           # 位号/布局锁定的真增量 ECO 改版引擎与异常超界自动回滚
│   ├── llm/
│   │   └── providers.py            # Claude / GPT / DeepSeek / Gemini / OpenAI 兼容多厂商模型网关
│   ├── agent/
│   │   └── orchestrator.py         # 自然语言许愿拆解、引脚真值自纠错与组合式硬件编译器
│   ├── mcp_server.py               # 标准 stdio JSON-RPC 2.0 MCP Server (20 个模块化与总控工具)
│   ├── studio_web.py               # 本地可视化 Web 许愿工作台 (实时原理图/PCB SVG + BOM + ECO)
│   └── cli.py                      # 统一命令行入口（支持单步 run-skill / run-workflow / wish / benchmark）
├── skills/                         # 8 个职责单一可独立验证的子 Skill + 1 个总控路由索引 Skill
│   ├── 01-wish-spec-planner/SKILL.md
│   ├── 02-chip-grounding-datasheet/SKILL.md
│   ├── 03-netlist-guardrail/SKILL.md
│   ├── 04-schematic-erc/SKILL.md
│   ├── 05-pcb-placement/SKILL.md
│   ├── 06-pcb-autoroute/SKILL.md   # 核心自研双层 45° Octilinear 自动布线 Skill（零官方自动布线依赖）
│   ├── 07-pcb-drc-mfg-export/SKILL.md
│   ├── 08-incremental-eco/SKILL.md
│   └── wishcraft-hardware-agent/SKILL.md
├── workflows/                      # 3 套预设可组合 JSON 工作流
│   ├── 01_full_wish_to_gerber.json
│   ├── 02_custom_datasheet_to_pcb.json
│   └── 03_eco_revision_closed_loop.json
├── examples/
│   ├── datasheets/
│   │   └── DRV8833_motor_driver.txt# 本地陌生芯片 Datasheet 解析测试样本
│   └── run_benchmark_suite.py      # 4 大赛事标杆测试案例（通过真实 stdio MCP 协议一键复现）
├── docs/
│   ├── PROJECT_PROPOSAL.md         # OSHWHub 赛事报名立项申报书
│   └── VIDEO_SCRIPT.md             # 参赛功能演示视频分镜脚本
├── tests/                          # 7 大阶段 21 项全覆盖单元测试与契约测试套件
├── ACCEPTANCE.md                   # 量化目标验收表（对标 AI 评审 ≥80% 完成度核验）
├── MODEL_RUNS.md                   # 多厂商大模型统一测试集实测运行记录与复现指南
├── AGENTS.md                       # 面向 Coding Agent 宿主的快速引导规范
├── plugin.json                     # Antigravity / Claude 插件清单
└── mcp_config.json                 # 标准 MCP 服务配置文件
```

---

## 三、环境要求、安装与 8 个模块化 Skill 逐个独立验证

1. **Python 环境**：Python `3.10+`（已实测验证 Python `3.12.0`，**零第三方 pip 依赖**，克隆仓库即可直接运行）。
2. **嘉立创EDA专业版桌面客户端**：`v4.1.70` 及以上（已实测本机 `lceda-pro` `v41.2.1-jlc-sa-win-x64.6`）。

```powershell
git clone <本仓库公开 GitHub 地址>
cd wishcraft-eda

# 1. 检测环境并列出全部 8 个独立可验证的模块化 Skill
python -m wishcraft.cli check-env
python -m wishcraft.cli list-skills

# 2. 逐个单步运行并独立检验每个 Skill 的中间产物 (pipeline/01_*.json ～ 08_*.json & preview/*.svg)
python -m wishcraft.cli run-skill 01-wish-spec-planner --project ./step_verify --params "{\"wish\": \"做一块 USB Type-C PD 快充诱骗与电流电压监测小板，支持 12V 诱骗并留 I2C 接口读取 INA226 功率，成本 15 元内，尺寸 46x34mm\"}"
python -m wishcraft.cli run-skill 02-chip-grounding-datasheet --project ./step_verify
python -m wishcraft.cli run-skill 03-netlist-guardrail --project ./step_verify
python -m wishcraft.cli run-skill 04-schematic-erc --project ./step_verify
python -m wishcraft.cli run-skill 05-pcb-placement --project ./step_verify
python -m wishcraft.cli run-skill 06-pcb-autoroute --project ./step_verify
python -m wishcraft.cli run-skill 07-pcb-drc-mfg-export --project ./step_verify
python -m wishcraft.cli run-skill 08-incremental-eco --project ./step_verify --params "{\"eco_wish\": \"追加电池低电量分压采样排针\"}"

# 3. 运行全部 21 项单元测试套件
python -m unittest discover -s tests -v
```

---

## 四、4 大标杆测试案例一键复现（含运行命令与预期结果）

通过真实跨进程 `stdio` JSON-RPC 2.0 MCP 协议一键运行全部 **4 个递进式标杆案例**（覆盖正常生成、开放式陌生芯片与本地手册反射、MCU 软硬协同、真增量 ECO 改版及极端异常自动拦截回滚）：

```powershell
cd wishcraft-eda
python examples/run_benchmark_suite.py --all
```

### 各案例说明与预期输出

1. **案例 1（致敬官方练习题 · 充放电模拟闭环）**：`case01_555_breathing_charger`
   - **输入愿望**：*“做一块锂电池供电的 555 呼吸灯板，要能 Type-C 充电，带充电状态指示与电源开关，尺寸 44x32mm”*
   - **单独运行**：`python examples/run_benchmark_suite.py --case case01`
   - **预期结果**：输出 `[Case 1 PASS]`；自动补齐 Type-C 双 `5.1kΩ` CC 下拉与 IC `100nF` 去耦电容，生成 20 器件原理图与双层全布通 PCB（156 段走线 / 27 个过孔，`ERC = 0`, `DRC = 0`, 预估 BOM `¥1.95`），并在 `examples/build_artifacts/case01_555_breathing_charger/mfg/` 下生成 `Gerber_*.zip`、`BOM_*.csv`、`CPL_*.csv`。

2. **案例 2（开放式任意芯片 · 快充协议/高精度测量芯片 + 本地 Datasheet 反射）**：`case02_pd_decoy_power_meter` & `case02b_open_datasheet_drv8833`
   - **输入愿望 2A**：*“做一块 USB Type-C PD 快充诱骗与电流电压监测小板，支持 12V 诱骗输出并留 I2C 接口读取 INA226 功率，总 BOM 成本控制在 15 元内，尺寸 46x34mm”*
   - **输入手册 2B**：现场读取 `examples/datasheets/DRV8833_motor_driver.txt` 提取 16 引脚 `TSSOP-16` 封装真值并合成双 H 桥电机驱动板。
   - **单独运行**：`python examples/run_benchmark_suite.py --case case02`
   - **预期结果**：输出 `[Case 2 PASS]`；精准识别 `CH224K` 直驱 `CC1/CC2`（智能豁免多余 5.1k 下拉防止诱骗失效）、自动补齐 `INA226` `I2C` 上拉与去耦，整板 BOM `¥6.07 ≤ ¥15.00`；`DRV8833` 本地手册板同样一次性 `ERC = 0, DRC = 0`。

3. **案例 3（无线 MCU + 多传感器软硬一体协同）**：`case03_esp32c3_env_node`
   - **输入愿望**：*“做一块 ESP32-C3 桌面环境监测小板，Type-C 供电与原生 USB 烧录，集成 SHT30 温湿度传感器、0.96寸 OLED 排母和一颗 WS2812 彩灯，尺寸 52x38mm”*
   - **单独运行**：`python examples/run_benchmark_suite.py --case case03`
   - **预期结果**：输出 `[Case 3 PASS]`；完成 3.3V LDO 电源树、`EN` RC 延时复位、`GPIO9` BOOT 下载键、原生 USB `D+/D-` 直连与双 I2C 外设布线（18 器件 / 146 段走线，`ERC = 0, DRC = 0`），同步导出与网表 100% 一致的 `firmware/board_pins.h`。

4. **案例 4（位号锁定真增量 ECO 改版 + 极端异常边界拦截回滚）**：`case04_eco_and_anomaly_guard`
   - **输入操作**：
     - **4A（正常增量 ECO）**：在案例 1 工程上执行 *“保留原有充电电路位号不变，追加电池低电量分压采样排针，并将单路呼吸灯改为红蓝双灯交替闪烁”*；
     - **4B（异常压力测试）**：继续执行 *“将整板尺寸强行缩小到 10x10mm”*。
   - **单独运行**：`python examples/run_benchmark_suite.py --case case04`
   - **预期结果**：输出 `[Case 4 PASS]`；4A 阶段锁定原 20 个器件位号与 PCB 坐标不变，增量合入 5 个新器件（`J3, LED3, R8, R9, R10`）并输出 `ECO_Report.md`（`ERC = 0, DRC = 0`）；4B 阶段物理面积可行性预检精准拦截，**自动将磁盘工程原子回滚至安全快照**并给出最小可行板框尺寸建议（`33x28mm`）。

---

## 五、可视化 Web 许愿工作台与多平台 Agent 接入

### 1. 启动本地可视化 Web 许愿工作台
```powershell
python -m wishcraft.cli studio --port 8765 --open
```
在浏览器访问 `http://127.0.0.1:8765`，即可输入任意一句话愿望、切换模型渠道、实时查看双层走线 PCB 与分区原理图矢量 SVG、在线执行增量 ECO 并一键唤起本机嘉立创EDA专业版打开 `.eprj3`。

### 2. 接入 DeepSeek Harness (DSH) / Claude Code / Codex / Google Antigravity / 嘉立创 Agent
- **MCP 配置**：将 `mcp_config.json` 注册到宿主客户端（命令：`python -m wishcraft.mcp_server`）。
- **Agent Skill**：加载 `skills/wishcraft-hardware-agent/SKILL.md`（仓库根目录亦提供 `AGENTS.md` 与 `plugin.json`）。

### 3. 多厂商大模型统一基准评测命令
配置对应厂商环境变量（`ANTHROPIC_API_KEY` / `OPENAI_API_KEY` / `DEEPSEEK_API_KEY` / `GEMINI_API_KEY`）后，使用同一作品版本与统一测试集一键生成实测记录：
```powershell
python -m wishcraft.cli benchmark --vendors anthropic,openai,deepseek
```
详细实测记录与厂商版本说明见 [MODEL_RUNS.md](./MODEL_RUNS.md)，量化验收对照表见 [ACCEPTANCE.md](./ACCEPTANCE.md)。

---

## 六、开源协议

本项目基于 [MIT License](./LICENSE) 开源发布。
