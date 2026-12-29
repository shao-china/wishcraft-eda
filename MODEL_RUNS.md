# 多厂商大模型实测运行记录（Model Execution Records）

`#嘉立创EDA AI生态热身赛`

依据赛事《模型运行记录》核验规范：
- **统一作品版本**：`wishcraft-eda v0.1.0`
- **统一测试样例**：标准 4 案例基准集（`case01_555_breathing_charger`、`case02_pd_decoy_power_meter` + `DRV8833` 本地手册反射、`case03_esp32c3_env_node`、`case04_eco_and_anomaly_guard`）
- **统一核验标准**：生成合法 `.eprj3` V3 工程 + 全套 Gerber/BOM/CPL 制造文件，`erc.error_count == 0`、`autoroute.unrouted_nets == []`、`drc.error_count == 0`；异常场景 `10x10mm` 准确拦截并完成快照无损回滚。

---

## 一、已实测通过的宿主与模型记录

### 厂商 1：Google（Google Antigravity 宿主 + MCP 工具链实测通过）

- **厂商名称**：Google
- **模型名称与版本**：`Gemini Carbon (High)`（运行于 Google Antigravity Agent 宿主环境，通过标准 `stdio` MCP 协议调用 `wishcraft.mcp_server`）
- **实测时间**：`2026-12-29`
- **本地 EDA 客户端环境**：`lceda-pro v41.2.1-jlc-sa-win-x64.6` / Python `3.12.0` (Windows x64)
- **复现运行命令**：
  ```powershell
  cd wishcraft-eda
  python examples/run_benchmark_suite.py --all
  ```
- **实测结果摘要（4/4 全部一次通过）**：
  1. `Case 1 (Type-C 锂电充电 555 呼吸灯板)`：**PASS** —— 20 器件，156 段双层走线 / 27 过孔，`ERC=0, DRC=0`，100% 双层布通，预估 BOM `¥1.95`，导出 `Gerber_Case01_555BreathingCharger.zip` / `BOM` / `CPL`。
  2. `Case 2 (PD 快充诱骗 + INA226 功率计 & 本地手册 DRV8833 电机驱动板)`：**PASS** —— `CH224K+INA226` 板预估 BOM `¥6.07 ≤ ¥15.00`，`ERC=0, DRC=0`；本地手册解析 `DRV8833` (TSSOP-16) 动态合成板 `ERC=0, DRC=0`。
  3. `Case 3 (ESP32-C3 环境监测物联网板)`：**PASS** —— 18 器件，146 段双层走线 / 42 过孔，`ERC=0, DRC=0`，同步生成 `firmware/board_pins.h`。
  4. `Case 4 (真增量 ECO 改版 + 10x10mm 异常拦截回滚)`：**PASS** —— 4A 锁定原 20 个器件位号与布局不变，新增 5 个器件（`J3, LED3, R8, R9, R10`）并生成 `ECO_Report.md`（`ERC=0, DRC=0`）；4B `10x10mm` 触发 `BoardAreaInfeasibleError` 并自动原子回滚至安全快照（推荐最小可行尺寸 `33x28mm`）。

---

## 二、多厂商 API 一键横向评测与复现说明（Claude / GPT / DeepSeek / Qwen / GLM / Kimi）

本项目内置零依赖多厂商模型统一评测器 `wishcraft benchmark`，使用**完全相同的作品版本与完全相同的 3 组核心许愿输入**横向评测各大模型厂商，并自动将实测耗时、Token 消耗、ERC/DRC 结果写入 `benchmarks/output_projects/benchmark_evidence.json`：

### 1. Anthropic Claude 系列
```powershell
$env:ANTHROPIC_API_KEY="sk-ant-..."
python -m wishcraft.cli benchmark --vendors anthropic:claude-sonnet-4-5-20250929
```

### 2. OpenAI GPT 系列
```powershell
$env:OPENAI_API_KEY="sk-..."
python -m wishcraft.cli benchmark --vendors openai:gpt-4o
```

### 3. DeepSeek 系列（API 直连及 DeepSeek Harness / DSH 宿主模式）
- **API 评测模式**：
  ```powershell
  $env:DEEPSEEK_API_KEY="sk-..."
  python -m wishcraft.cli benchmark --vendors deepseek:deepseek-chat
  ```
- **DeepSeek Harness (DSH) 宿主模式**：
  在 DSH 工作区加载仓库根目录 `AGENTS.md` 与 `skills/wishcraft-hardware-agent/SKILL.md` 及 `mcp_config.json`，直接输入标准测试提示词即可驱动同一 MCP 工具链完成端到端建板与 ECO 复验。

### 4. 多厂商联合刷榜命令（一次跑通全部已配置厂商）
```powershell
python -m wishcraft.cli benchmark --vendors anthropic:claude-sonnet-4-5-20250929,openai:gpt-4o,deepseek:deepseek-chat,gemini:gemini-2.5-pro
```
- **预期结果**：每家通过的模型均在 `benchmarks/output_projects/<vendor_model>/` 下生成独立的 `.eprj3` 工程与 `mfg/` 打样文件包，且 `benchmark_evidence.json` 中 `all_cases_passed` 字段为 `true`。
