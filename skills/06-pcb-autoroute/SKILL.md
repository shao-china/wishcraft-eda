---
name: 06-pcb-autoroute
description: Step 6 自研双层 45° Octilinear 协商拥塞 A* 自动布线 Skill（零官方/外部自动布线依赖）：在已完成摆件的 PCB 上执行 8 方向 45° 斜角寻路、拐弯惩罚、连续空间碰撞避障、视线拉直倒角平滑、PathFinder 拆线重布与双面 GND 铺铜缝合，输出 100% 布通率走线与高清 pcb_layout.svg。
---

# Skill 06: 自研双层 45° Octilinear 协商拥塞 A\* 自动布线 (`06-pcb-autoroute`)

## 1. 核心算法与职责边界（100% 自研引擎，不依赖官方自动布线）
本 Skill 是 WishCraft-EDA 最核心的自研几何求解器（源码位于 `wishcraft/synthesis/pcb_autorouter.py`），专为嘉立创双面板量产工艺定制：
1. **8 方向 45° Octilinear A\* 寻路 + Octile 启发函数**：支持 `0°/45°/90°/135°/180°/225°/270°/315°` 八方向扩展，配合显式**方向拐弯惩罚**（直行 `0`、45° 倒角 `+0.42`、90° 直角 `+1.45`、严禁 `< 90°` 锐角酸角折返），从源头杜绝 10 mil 直角楼梯锯齿线。
2. **二维空间哈希桶 + 精确连续欧氏间距碰撞检测**：每一步候选直线或 45° 斜线均实时计算线段到异网线段（`seg_seg_dist`）、线段到异网矩形焊盘（`seg_rect_dist`）、线段到过孔与安装孔的**精确连续距离**，彻底消除斜线切焊盘角（Diagonal Corner-Clipping）隐患。
3. **Steiner 树节点锚定的视线拉直平滑器（Visibility Octilinear Dogleg Smoother）**：在保护多引脚网络 T 型分支交点（`pinned_junctions`）不断路的前提下，自动把绕障折线折叠为最短的“直线 + 45° 斜线”标准 EDA 走线，并对全网同层共线/重叠段做拓扑合并与零回退去重，彻底消灭原地折返微碎线。
4. **PathFinder 协商拥塞拆线重布（Negotiated-Congestion Rip-up & Reroute）**：首轮严格零冲突布线若有网络受阻，自动进入多轮历史拥塞加权拆线重布循环，动态推开阻塞线直至全板 100% 布通。
5. **网络分级线宽与稀疏低感抗 GND 铺铜缝合**：高速/时钟/I2C 优先细线直连（`8 mil`），电源轨自动加粗（`14 mil`）；`GND` 采用顶底双面整板实心铺铜（`POUR`）并在距离 `180 mil` 内无通孔地的贴片地焊盘旁自动打精简缝合过孔（`20/12 mil`），既大幅减少冗余过孔又保证地回流完整性。

## 2. 输入与输出契约
- **输入参数**：
  - `project_dir` *(必填)*：包含 `pipeline/05_placed_netlist.json` 的工程目录
  - `grid_step_mil` *(可选，默认 `10.0`)*：基础寻路网格分辨率（mil）
  - `max_ripup_rounds` *(可选，默认 `10`)*：最大协商拥塞拆线重布迭代轮次
- **落盘产物**：
  - `<project_dir>/pipeline/06_autoroute_result.json`（完整线段坐标、层号、线宽、45° 斜线段数、过孔坐标与总走线长度）
  - `<project_dir>/preview/pcb_layout.svg`（带顶层红线/底层蓝线/金焊盘网络标号/丝印位号外置/过孔环的高清双层 PCB 矢量图）

## 3. 独立调用与单步验证方法

### 方式 A：通过 MCP 工具调用
调用 `skill_06_autoroute_pcb`：
```json
{
  "project_dir": "./verify_step_by_step",
  "grid_step_mil": 10.0,
  "max_ripup_rounds": 10
}
```

### 方式 B：通过 CLI 命令行独立测试
```powershell
python -m wishcraft.cli run-skill 06-pcb-autoroute --project ./verify_step_by_step
```

## 4. 单项有效性验收标准
1. 返回 `"ok": true` 且 `metrics.unrouted_nets` 为空数组 `[]`（100% 布通，零飞线）；
2. `metrics.diagonal_45deg_segments > 0`（真实生成干净的 45° 斜角走线）；
3. 浏览器打开 `<project_dir>/preview/pcb_layout.svg` 肉眼核验：
   - 走线呈标准 45° 斜角 + 直线形态，无密集楼梯小锯齿、无原地折返毛刺；
   - 焊盘清晰压在走线端点之上并标有网络简称，白色丝印位号（`U1/R1/C1`）位于器件外框上方不压焊盘；
   - 过孔数量克制合理，不打在贴片焊盘内部（防贴片漏锡）。
