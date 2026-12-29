"""Zero-Dependency Interactive Local Web Studio for WishCraft-EDA (`wishcraft studio`)."""

from __future__ import annotations

import json
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from wishcraft.agent.orchestrator import WishOrchestrator
from wishcraft.eda.cli_driver import EasyEdaCliDriver

STUDIO_HTML = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8" />
<title>WishCraft-EDA · 许愿式硬件开发工作台</title>
<style>
  :root { --bg: #0f172a; --card: #1e293b; --accent: #38bdf8; --ok: #22c55e; --warn: #f59e0b; --err: #ef4444; --txt: #f8fafc; --muted: #94a3b8; }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--txt); font-family: "Segoe UI", "Microsoft YaHei", sans-serif; }
  header { padding: 16px 28px; background: #020617; border-bottom: 1px solid #334155; display: flex; justify-content: space-between; align-items: center; }
  header h1 { margin: 0; font-size: 20px; color: var(--accent); }
  .tag { background: #0369a1; padding: 4px 10px; border-radius: 999px; font-size: 12px; }
  main { display: grid; grid-template-columns: 380px 1fr; gap: 18px; padding: 18px 24px; height: calc(100vh - 65px); }
  .panel { background: var(--card); border: 1px solid #334155; border-radius: 12px; padding: 16px; overflow-y: auto; }
  label { display: block; font-size: 13px; color: var(--muted); margin: 10px 0 5px; }
  textarea, input, select { width: 100%; background: #0f172a; color: var(--txt); border: 1px solid #475569; border-radius: 8px; padding: 9px 11px; font-size: 13px; }
  textarea { min-height: 84px; resize: vertical; }
  button { background: linear-gradient(135deg, #0284c7, #2563eb); color: #fff; border: none; border-radius: 8px; padding: 10px 14px; font-weight: 600; cursor: pointer; width: 100%; margin-top: 10px; }
  button.secondary { background: #334155; }
  button:hover { opacity: 0.93; }
  .presets { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
  .presets span { background: #0f172a; border: 1px solid #334155; border-radius: 6px; padding: 4px 8px; font-size: 11px; cursor: pointer; color: var(--accent); }
  .badges { display: flex; gap: 10px; flex-wrap: wrap; margin-bottom: 12px; }
  .badge { padding: 5px 11px; border-radius: 8px; font-size: 12px; font-weight: 600; background: #0f172a; border: 1px solid #334155; }
  .badge.ok { border-color: var(--ok); color: var(--ok); }
  .badge.err { border-color: var(--err); color: var(--err); }
  .tabs { display: flex; gap: 8px; margin-bottom: 12px; border-bottom: 1px solid #334155; padding-bottom: 8px; }
  .tabs button { width: auto; margin: 0; padding: 7px 14px; background: #0f172a; font-size: 13px; }
  .tabs button.active { background: #0284c7; }
  .viewer { background: #020617; border-radius: 10px; padding: 12px; min-height: 470px; overflow: auto; }
  .viewer svg { width: 100%; height: auto; max-height: 620px; border-radius: 8px; }
  pre { white-space: pre-wrap; font-size: 12px; color: #e2e8f0; margin: 0; }
</style>
</head>
<body>
<header>
  <h1>WishCraft-EDA · 开放式许愿硬件开发 AI Agent</h1>
  <span class="tag">#嘉立创EDA AI生态热身赛 · AI Agent 赛道</span>
</header>
<main>
  <section class="panel">
    <h3 style="margin-top:0">1. 一句话硬件许愿</h3>
    <label>自然语言产品构想</label>
    <textarea id="wishInput">做一块锂电池供电的 555 呼吸灯板，要能 Type-C 充电，带充电状态指示与电源开关，尺寸 44x32mm</textarea>
    <div class="presets">
      <span onclick="setPreset(1)">案例1: 锂电Type-C 555呼吸灯</span>
      <span onclick="setPreset(2)">案例2: PD快充诱骗+INA226功率计</span>
      <span onclick="setPreset(3)">案例3: ESP32-C3环境监测物联网板</span>
    </div>
    <label>驱动引擎 / 大模型渠道</label>
    <select id="modelSpec">
      <option value="rule_planner">内置组合式硬件编译器 (零延迟确定性基线)</option>
      <option value="anthropic">Anthropic Claude (需 ANTHROPIC_API_KEY)</option>
      <option value="openai">OpenAI GPT (需 OPENAI_API_KEY)</option>
      <option value="deepseek">DeepSeek (需 DEEPSEEK_API_KEY)</option>
      <option value="gemini">Google Gemini (需 GEMINI_API_KEY)</option>
    </select>
    <label>输出工程名</label>
    <input id="projName" value="StudioWishBoard" />
    <button onclick="runWish()">一键生成原理图 + 双层布线 PCB + 打样包</button>

    <hr style="border-color:#334155;margin:18px 0"/>
    <h3 style="margin:0">2. 追加/变更需求 (真增量 ECO)</h3>
    <label>在当前已生成工程上增量改版（位号锁定 + 快照防呆）</label>
    <textarea id="ecoInput" style="min-height:64px">保留原有充电电路位号不变，追加电池低电量分压采样排针，并将单路呼吸灯改为红蓝双灯交替闪烁</textarea>
    <button class="secondary" onclick="runEco()">执行真增量 ECO 改版并复验 DRC</button>
    <button class="secondary" onclick="openInLceda()" style="margin-top:8px">在嘉立创EDA专业版客户端中打开 (.eprj3)</button>
  </section>

  <section class="panel">
    <div class="badges" id="statusBadges">
      <span class="badge">等待输入硬件愿望...</span>
    </div>
    <div class="tabs">
      <button class="active" onclick="showTab('pcb', this)">双层自动布线 PCB (SVG)</button>
      <button onclick="showTab('sch', this)">模块化正交原理图 (SVG)</button>
      <button onclick="showTab('eco', this)">ECO 变更单 / JSON 报告</button>
    </div>
    <div class="viewer" id="viewerBox"><pre>点击左侧按钮实时合成嘉立创EDA .eprj3 工程、RS-274X Gerber、立创 BOM 与贴片坐标文件。</pre></div>
  </section>
</main>
<script>
let latestData = { pcb_svg: "", sch_svg: "", report: "" };
let currentTab = "pcb";
let currentProjectDir = "";

function setPreset(n) {
  if (n === 1) {
    document.getElementById("wishInput").value = "做一块锂电池供电的 555 呼吸灯板，要能 Type-C 充电，带充电状态指示与电源开关，尺寸 44x32mm";
    document.getElementById("projName").value = "Case01_555Breathing";
  } else if (n === 2) {
    document.getElementById("wishInput").value = "做一块 USB Type-C PD 快充诱骗与电流电压监测小板，支持 12V 诱骗输出并留 I2C 接口读取 INA226 功率，成本 15 元内，尺寸 46x34mm";
    document.getElementById("projName").value = "Case02_PdPowerMeter";
  } else {
    document.getElementById("wishInput").value = "做一块 ESP32-C3 桌面环境监测小板，Type-C 供电与原生 USB 烧录，集成 SHT30 温湿度传感器、0.96寸 OLED 排母和 WS2812 彩灯，尺寸 52x38mm";
    document.getElementById("projName").value = "Case03_Esp32EnvNode";
  }
}

function showTab(tab, btn) {
  currentTab = tab;
  document.querySelectorAll(".tabs button").forEach(b => b.classList.remove("active"));
  if (btn) btn.classList.add("active");
  const box = document.getElementById("viewerBox");
  if (tab === "pcb" && latestData.pcb_svg) box.innerHTML = latestData.pcb_svg;
  else if (tab === "sch" && latestData.sch_svg) box.innerHTML = latestData.sch_svg;
  else box.innerHTML = "<pre></pre>", box.querySelector("pre").textContent = latestData.report || "暂无数据";
}

function renderResponse(res) {
  const b = document.getElementById("statusBadges");
  if (res.ok) {
    const build = res.build || res;
    currentProjectDir = (build.eprj3 && build.eprj3.project_dir) || currentProjectDir;
    b.innerHTML = `
      <span class="badge ok">ERC 错误: ${build.erc.error_count}</span>
      <span class="badge ok">PCB 布通率: 100% (${build.autoroute.track_segment_count} 段走线 / ${build.autoroute.via_count} 过孔)</span>
      <span class="badge ok">PCB DRC 违例: ${build.drc.error_count}</span>
      <span class="badge ok">器件数: ${build.component_count} · 预估 BOM: ¥${build.deliverables.estimated_bom_cny}</span>
    `;
  } else {
    b.innerHTML = `<span class="badge err">拦截 / 回滚生效: ${res.failed_stage || res.stage || "Error"}</span>`;
  }
  latestData.pcb_svg = res.pcb_svg_inline || latestData.pcb_svg;
  latestData.sch_svg = res.sch_svg_inline || latestData.sch_svg;
  latestData.report = res.eco_markdown || JSON.stringify(res, null, 2);
  showTab(res.ok ? currentTab : "eco");
}

async function runWish() {
  document.getElementById("statusBadges").innerHTML = `<span class="badge">正在执行选型反射、ERC、双层 A* 自动布线与 DRC...</span>`;
  const resp = await fetch("/api/wish", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({
      wish: document.getElementById("wishInput").value,
      model_spec: document.getElementById("modelSpec").value,
      project_name: document.getElementById("projName").value
    })
  });
  renderResponse(await resp.json());
}

async function runEco() {
  if (!currentProjectDir) { alert("请先执行一次许愿建板！"); return; }
  const resp = await fetch("/api/eco", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({ project_dir: currentProjectDir, eco_wish: document.getElementById("ecoInput").value })
  });
  renderResponse(await resp.json());
}

async function openInLceda() {
  if (!currentProjectDir) { alert("请先生成一个工程！"); return; }
  const resp = await fetch("/api/open_eda", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({ project_dir: currentProjectDir })
  });
  const data = await resp.json();
  alert(JSON.stringify(data, null, 2));
}
</script>
</body>
</html>
"""


def start_studio_server(workspace_out_dir: str | Path, host: str = "127.0.0.1", port: int = 8765, open_browser: bool = False) -> None:
    out_root = Path(workspace_out_dir).resolve()
    out_root.mkdir(parents=True, exist_ok=True)
    orch = WishOrchestrator(cache_dir=out_root / ".part_cache")
    cli_drv = EasyEdaCliDriver()

    class Handler(BaseHTTPRequestHandler):
        def _send_json(self, obj: dict[str, Any], code: int = 200) -> None:
            raw = json.dumps(obj, ensure_ascii=False).encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:  # noqa: N802
            if self.path in ("/", "/index.html"):
                raw = STUDIO_HTML.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)
                return
            if self.path == "/api/health":
                self._send_json({"ok": True, "service": "wishcraft-studio"})
                return
            self._send_json({"ok": False, "error": "Not found"}, 404)

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            payload = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            if self.path == "/api/wish":
                pname = str(payload.get("project_name") or "StudioWishBoard").strip()
                pdir = out_root / pname
                res = orch.synthesize_wish(
                    wish_text=str(payload.get("wish") or ""),
                    output_dir=pdir,
                    model_spec=str(payload.get("model_spec") or "rule_planner"),
                    project_name=pname,
                )
                if res.get("ok"):
                    res["pcb_svg_inline"] = Path(res["deliverables"]["pcb_svg"]).read_text(encoding="utf-8")
                    res["sch_svg_inline"] = Path(res["deliverables"]["schematic_svg"]).read_text(encoding="utf-8")
                self._send_json(res)
                return

            if self.path == "/api/eco":
                pdir = Path(str(payload["project_dir"]))
                res = orch.run_natural_language_eco(pdir, str(payload.get("eco_wish") or ""))
                if res.get("ok"):
                    b = res["build"]
                    res["pcb_svg_inline"] = Path(b["deliverables"]["pcb_svg"]).read_text(encoding="utf-8")
                    res["sch_svg_inline"] = Path(b["deliverables"]["schematic_svg"]).read_text(encoding="utf-8")
                    res["eco_markdown"] = Path(res["eco_report"]).read_text(encoding="utf-8")
                self._send_json(res)
                return

            if self.path == "/api/open_eda":
                res = cli_drv.open_session(str(payload["project_dir"]))
                self._send_json(res)
                return

            self._send_json({"ok": False, "error": "Unknown endpoint"}, 404)

        def log_message(self, fmt: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer((host, port), Handler)
    url = f"http://{host}:{port}"
    print(f"WishCraft-EDA Web Studio running at {url} (projects -> {out_root})")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()
