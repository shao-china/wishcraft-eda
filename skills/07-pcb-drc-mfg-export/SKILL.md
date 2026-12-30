---
name: 07-pcb-drc-mfg-export
description: Step 7 8 类全项几何 DRC 核验与全套量产文件导出 Skill：对自动布线结果执行独立图连通性证明与线-线/线-焊盘/过孔-线/过孔-焊盘/过孔-过孔全项连续几何 DRC 审查，零违例后封装 .eprj3 工程并一键导出 RS-274X Gerber+钻孔包、立创 SMT BOM、贴片 CPL 与 MCU board_pins.h。
---

# Skill 07: 8 类全项几何 DRC 核验与全套量产文件导出 (`07-pcb-drc-mfg-export`)

## 1. 职责边界
本 Skill 是出厂投产前的最终质量守门员（不信任上游布线器的自报结果，而是基于最终几何图元做**独立数学复验**）：
1. **8 大类严格几何与连通性 DRC 规则**：
   - `UNROUTED_AND_GRAPH_CONNECTIVITY`：基于并查集（Union-Find）对最终所有焊盘矩形、双层铜皮线段与跨层过孔做独立几何接触建图，**数学证明每条非地网络的所有焊盘处于同一连通分量（0 断路）**；
   - `BOARD_OUTLINE_CONTAINMENT`：检查所有器件外框与走线严格位于板框边界内；
   - `COURTYARD_OVERLAP`：检查同层所有器件 Courtyard 零重叠；
   - `MIN_TRACK_WIDTH_AND_VIA_DRILL`：核查最小线宽 `≥ 6 mil`（嘉立创双面板免费工艺安全线）；
   - `TRACK_TO_TRACK_CLEARANCE`：核查同层异网任意线段对连续欧氏净距 `≥ min_clearance`；
   - `TRACK_TO_FOREIGN_PAD_CLEARANCE`：核查所有走线与异网焊盘精确矩形净距；
   - `VIA_TO_TRACK_AND_PAD_CLEARANCE`：核查所有过孔与异网走线及异网焊盘净距；
   - `VIA_TO_VIA_CLEARANCE`：核查异网过孔中心距与外环净距。
2. **全套可制造与软硬协同文件导出**（仅当 DRC `error_count == 0` 时放行）：
   - 完整嘉立创EDA专业版文件夹工程：`<Name>.eprj3` + `sch/MainSchematic/P1.esch2` + `pcb/PCB.epcb2`；
   - 标准 RS-274X 制板压缩包：`mfg/Gerber_<Name>.zip`（含 `GTL` 顶层铜皮、`GBL` 底层铜皮、`GKO` 板框、`DRL` Excellon 钻孔文件）；
   - 嘉立创 SMT 贴片物料清单：`mfg/BOM_<Name>.csv`（含立创 C 编号、封装、基础库/扩展库标识与预估成本）；
   - SMT 贴片坐标文件：`mfg/CPL_PickAndPlace_<Name>.csv`（毫米坐标与旋转角）；
   - 若含 MCU（如 ESP32/STM32），自动生成 100% 同步的 `firmware/board_pins.h`。

## 2. 输入与输出契约
- **输入参数**：
  - `project_dir` *(必填)*：包含 `05_placed_netlist.json` 与 `06_autoroute_result.json` 的工程目录
  - `min_clearance_mil` *(可选，默认 `5.5`)*：DRC 最小铜皮安全净距（mil）
  - `min_track_width_mil` *(可选，默认 `6.0`)*：DRC 最小允许线宽（mil）
- **落盘产物**：
  - `<project_dir>/<ProjectName>.eprj3` & `pcb/PCB.epcb2`
  - `<project_dir>/pipeline/07_drc_report.json`
  - `<project_dir>/mfg/Gerber_*.zip`、`BOM_*.csv`、`CPL_PickAndPlace_*.csv`
  - `<project_dir>/wish_state.json`（原子写入，供后续 Skill 08 增量 ECO 读取）

## 3. 独立调用与单步验证方法

### 方式 A：通过 MCP 工具调用
调用 `skill_07_verify_drc_and_export`：
```json
{
  "project_dir": "./verify_step_by_step"
}
```

### 方式 B：通过 CLI 命令行独立测试
```powershell
python -m wishcraft.cli run-skill 07-pcb-drc-mfg-export --project ./verify_step_by_step
python -m wishcraft.cli inspect ./verify_step_by_step
```

## 4. 单项有效性验收标准
1. 返回 `"ok": true`、`metrics.drc_errors == 0`、`metrics.checked_rules_count == 8`；
2. `mfg/` 下三大生产文件（`Gerber_*.zip`、`BOM_*.csv`、`CPL_*.csv`）及根目录 `wish_state.json` 全部生成且字节数正常非空；
3. 执行 `python -m wishcraft.cli inspect ./verify_step_by_step` 返回 `"ok": true, "errors": []`。
