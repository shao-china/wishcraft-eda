---
name: 05-pcb-placement
description: Step 5 PCB 物理面积可行性预检与拓扑引力无重叠自动摆件 Skill：核算板框净面积与布线通道裕量（不可行时输出最小推荐长宽），完成连接器/天线贴边朝外、主芯片居中与去耦电容紧贴引脚的零重叠摆件，输出飞线预布局 SVG。
---

# Skill 05: PCB 物理面积预检与拓扑引力无重叠自动摆件 (`05-pcb-placement`)

## 1. 职责边界
本 Skill 负责在自动布线前解决**“板子放不放得下、怎么摆最利于布通与信号完整性”**：
1. **物理面积与单器件跨度可行性预检**：
   - 统计全部器件 Courtyard 面积总和 $\sum A_i$ 与四角安装孔禁布区面积；
   - 要求可用板内净面积 $\ge 1.65 \times \sum A_i$（预留充足双层走线通道）；若用户给定尺寸过小（如 `10×10mm`），立即拒绝盲目摆件，返回结构化 `BoardAreaInfeasibleError` 与精确计算的 `recommended_min_board_mm`。
2. **板边亲和 + 信号流拓扑引力自动摆件**：
   - **板边锚定**：USB Type-C 母座、锂电池座、排针接口、拨动开关以及带板载天线的 `ESP32-C3` 模组自动贴靠板边净空摆放；
   - **拓扑引力聚类**：构建全板网络连接权重矩阵，去耦电容与采样/振荡阻容自动受强引力吸附至对应主芯片周围，为多引脚 IC 保留 `≥ 75 mil` 扇出逃逸通道；
   - **严格零重叠保证**：所有器件旋转后 Courtyard AABB 保持安全间距，100% 零物理重叠，并支持锁定 ECO 保留器件坐标不动。

## 2. 输入与输出契约
- **输入参数**：
  - `project_dir` *(必填)*：工程目录
  - `width_mm` / `height_mm` *(可选)*：临时覆盖测试不同板框尺寸（可用于单独验证异常超小板框拦截！）
- **落盘产物**：
  - `<project_dir>/pipeline/05_placed_netlist.json`
  - `<project_dir>/pipeline/05_placement_report.json`
  - `<project_dir>/preview/pcb_placement_ratsnest.svg`（带黄色飞线 Ratsnest 的未布线摆件预览图）

## 3. 独立调用与单步验证方法

### 方式 A：通过 MCP 工具调用
调用 `skill_05_place_pcb`：
```json
{
  "project_dir": "./verify_step_by_step"
}
```

### 方式 B：通过 CLI 命令行独立测试（正常摆件 + 异常小板框拦截双测）
```powershell
# 1. 正常自动摆件并生成飞线预览图
python -m wishcraft.cli run-skill 05-pcb-placement --project ./verify_step_by_step

# 2. 单独测试极端 12x12mm 板框物理预检拦截能力
python -m wishcraft.cli run-skill 05-pcb-placement --project ./verify_step_by_step --params "{\"width_mm\": 12, \"height_mm\": 12}"
```

## 4. 单项有效性验收标准
1. 正常尺寸下返回 `"ok": true`，打开 `preview/pcb_placement_ratsnest.svg` 可见 Type-C/排针整齐贴边、IC 与阻容零重叠、黄色飞线短而集中；
2. 传入极端过小尺寸（如 `12×12mm`）时准确返回 `"ok": false` 并在 `diagnosis.recommended_min_board_mm` 中给出合理最小推荐尺寸。
