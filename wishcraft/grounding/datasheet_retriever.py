"""Tier-2 & Tier-3 Truth Grounding: LCSC/Web parameter lookup and local PDF/Markdown datasheet pin extractor."""

from __future__ import annotations

import json
import re
import urllib.parse
import urllib.request
import zlib
from pathlib import Path
from typing import Any

from wishcraft.grounding.part_reflector import PartReflector
from wishcraft.ir.schema import VerifiedPart

PACKAGE_REGEX = re.compile(
    r"\b(ESOP-\d+|ESSOP-\d+|VSSOP-\d+|MSOP-\d+|TSSOP-\d+|SOP-\d+|SOIC-\d+|QFN-\d+|DFN-\d+|LQFP-\d+|SOT-23-5|SOT-23-6|SOT-23|SOT-223)\b",
    re.IGNORECASE,
)

# Matches common datasheet pinout lines such as:
# "Pin 1: VIN - Power supply input" or "1 | VDD | Power" or "1  GND  Ground"
PIN_LINE_PATTERNS = (
    re.compile(r"^\s*(?:Pin\s*)?(\d{1,2})\s*[:|\-\t]+\s*([A-Za-z0-9_+\-/~#]+)(?:\s*[:|\-\t]\s*(.*))?$"),
    re.compile(r"^\s*(\d{1,2})\s+([A-Z][A-Za-z0-9_+\-/]{1,14})\s+(?:I/O|IN|OUT|PWR|POWER|GND|Input|Output|Supply|Ground)\b(.*)$", re.IGNORECASE),
)


def extract_text_from_pdf_bytes(raw_bytes: bytes) -> str:
    """Lightweight pure-Python PDF text extractor (inflates FlateDecode streams and extracts text literals)."""
    chunks: list[str] = []
    for match in re.finditer(rb"stream[\r\n]+(.*?)[\r\n]+endstream", raw_bytes, re.DOTALL):
        stream_data = match.group(1)
        decoded: bytes | None = None
        for wbits in (zlib.MAX_WBITS, -zlib.MAX_WBITS):
            try:
                decoded = zlib.decompress(stream_data, wbits)
                break
            except Exception:
                continue
        target = decoded if decoded is not None else stream_data
        for lit in re.findall(rb"\(([^()\\]*(?:\\.[^()\\]*)*)\)\s*Tj", target):
            chunks.append(lit.decode("latin-1", errors="ignore"))
        for arr in re.findall(rb"\[(.*?)\]\s*TJ", target, re.DOTALL):
            parts = [p.decode("latin-1", errors="ignore") for p in re.findall(rb"\(([^()\\]*)\)", arr)]
            if parts:
                chunks.append("".join(parts))

    if chunks:
        return "\n".join(chunks)
    return raw_bytes.decode("utf-8", errors="ignore")


def parse_datasheet_text(text: str, fallback_mpn: str = "CUSTOM_IC") -> dict[str, Any]:
    """Extract MPN, package, pin definitions, and typical external application notes from datasheet text."""
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    mpn = fallback_mpn
    for ln in lines[:12]:
        m_title = re.search(r"\b([A-Z]{2,6}\d{2,5}[A-Z0-9\-]*)\b", ln)
        if m_title and not PACKAGE_REGEX.fullmatch(m_title.group(1)):
            mpn = m_title.group(1)
            break

    pkg_match = PACKAGE_REGEX.search(text)
    package = pkg_match.group(1).upper() if pkg_match else "SOP-8"

    pin_map: dict[int, dict[str, Any]] = {}
    notes: list[str] = []

    for ln in lines:
        if any(k in ln.lower() for k in ("typical", "application", "decoupl", "pull-up", "pulldown", "典型", "应用", "上拉", "下拉", "去耦", "电容", "电阻")):
            if len(ln) <= 160 and len(notes) < 8:
                notes.append(ln)
        for pat in PIN_LINE_PATTERNS:
            m = pat.match(ln)
            if m:
                pnum = int(m.group(1))
                pname = m.group(2).strip()
                if 1 <= pnum <= 64 and pname.upper() not in ("PIN", "NO", "NUMBER", "NAME", "TABLE"):
                    pin_map.setdefault(pnum, {"number": str(pnum), "name": pname})
                break

    ordered_pins = [pin_map[k] for k in sorted(pin_map)]
    return {
        "mpn": mpn,
        "package": package,
        "pin_count": len(ordered_pins),
        "pins": ordered_pins,
        "typical_notes": notes,
    }


def load_and_reflect_datasheet_file(
    file_path: str | Path,
    reflector: PartReflector,
    mpn_override: str = "",
    lcsc_code: str = "",
    unit_price_cny: float = 2.0,
) -> VerifiedPart:
    """Tier-3 Grounding: Read a local `.pdf`, `.md`, or `.txt` datasheet and register a `VerifiedPart`."""
    p = Path(file_path).resolve()
    if p.suffix.lower() == ".pdf":
        text = extract_text_from_pdf_bytes(p.read_bytes())
    else:
        text = p.read_text(encoding="utf-8", errors="replace")

    parsed = parse_datasheet_text(text, fallback_mpn=mpn_override or p.stem.upper())
    mpn = mpn_override or parsed["mpn"]
    pins = parsed["pins"]
    if not pins:
        raise ValueError(f"Could not extract a valid pinout table from datasheet: {p}")

    return reflector.reflect_arbitrary_chip(
        mpn=mpn,
        package=parsed["package"],
        pin_definitions=pins,
        lcsc_code=lcsc_code,
        unit_price_cny=unit_price_cny,
        description=f"从本地芯片手册 {p.name} 解析反射 ({parsed['package']}, {len(pins)} Pins)",
        typical_notes=parsed["typical_notes"],
        grounding_source=f"local_datasheet:{p.name}",
    )


def query_online_lcsc_summary(keyword: str, timeout_sec: int = 5) -> dict[str, Any]:
    """Tier-2 Grounding: Query public LCSC search API when network is available (graceful offline fallback)."""
    url = "https://wmsc.lcsc.com/ftps/wm/search/global?keyword=" + urllib.parse.quote(keyword)
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "WishCraft-EDA/0.1 (+https://oshwhub.com)",
            "Accept": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
            return {"ok": True, "keyword": keyword, "source": "lcsc_online", "raw": payload}
    except Exception as exc:
        return {
            "ok": False,
            "keyword": keyword,
            "source": "offline_fallback",
            "note": f"在线立创商城检索不可达（沙箱/离线环境自动回退本地真值库）: {exc}",
        }
