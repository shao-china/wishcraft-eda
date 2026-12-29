"""Stage 3 tests: Orthogonal partitioned schematic synthesis, V3 roundtrip, SVG preview, and ERC self-healing."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wishcraft.eda.eprj3_codec import load_eprj3_project, write_eprj3_skeleton
from wishcraft.grounding.design_guardrails import apply_electrical_guardrails
from wishcraft.grounding.part_reflector import PartReflector
from wishcraft.ir.schema import ComponentInstance, FunctionalBlockSpec, NetlistIR, WishSpec
from wishcraft.synthesis.erc_healer import run_erc_check_and_heal
from wishcraft.synthesis.schematic_builder import render_schematic_svg


class TestStage3SchematicAndErc(unittest.TestCase):
    def test_schematic_compilation_erc_healing_and_v3_roundtrip(self) -> None:
        ref = PartReflector()
        spec = WishSpec(
            title="Test555Sch",
            raw_wish="555 LED blinker with WS2812 indicator",
            blocks=[
                FunctionalBlockSpec("POWER", "电源模块", "POWER"),
                FunctionalBlockSpec("CORE_555", "555振荡与灯驱", "CORE"),
            ],
        )
        nl = NetlistIR(project_name="Test555Sch", spec=spec)
        nl.components["U1"] = ComponentInstance("U1", "TIMER", "CORE_555", ref.lookup("NE555DR"))  # type: ignore[arg-type]
        nl.components["R1"] = ComponentInstance("R1", "RA", "CORE_555", ref.lookup("10k"))  # type: ignore[arg-type]
        nl.components["R2"] = ComponentInstance("R2", "RB", "CORE_555", ref.lookup("22k"))  # type: ignore[arg-type]
        nl.components["C1"] = ComponentInstance("C1", "CT", "CORE_555", ref.lookup("10uF"))  # type: ignore[arg-type]
        nl.components["C2"] = ComponentInstance("C2", "CONT_FILT", "CORE_555", ref.lookup("100nF"))  # type: ignore[arg-type]
        nl.components["LED1"] = ComponentInstance("LED1", "RGB", "CORE_555", ref.lookup("WS2812B"))  # type: ignore[arg-type]

        nl.connect("VCC", "U1", "VCC")
        nl.connect("VCC", "U1", "RESET")
        nl.connect("GND", "U1", "GND")
        nl.connect("CONT_NET", "U1", "CONT")
        nl.connect("CONT_NET", "C2", "1")
        nl.connect("GND", "C2", "2")

        nl.connect("VCC", "R1", "1")
        nl.connect("DISCH_NET", "R1", "2")
        nl.connect("DISCH_NET", "U1", "DISCH")
        nl.connect("DISCH_NET", "R2", "1")
        nl.connect("TIMING_NET", "R2", "2")
        nl.connect("TIMING_NET", "U1", "THRES")
        nl.connect("TIMING_NET", "U1", "TRIG")
        nl.connect("TIMING_NET", "C1", "1")
        nl.connect("GND", "C1", "2")

        nl.connect("OUT_PWM", "U1", "OUT")
        nl.connect("OUT_PWM", "LED1", "DIN")
        nl.connect("VCC", "LED1", "VDD")
        nl.connect("GND", "LED1", "VSS")
        # Intentionally leave LED1.DOUT unconnected -> ERC healer should mark it NC automatically!

        guard = apply_electrical_guardrails(nl, ref, auto_fix=True)
        self.assertTrue(guard.ok)

        erc = run_erc_check_and_heal(nl)
        self.assertTrue(erc.ok, msg=f"ERC failed: {erc.to_dict()}")
        self.assertGreaterEqual(len(erc.healed_actions), 1)

        svg = render_schematic_svg(nl, erc.compiled)
        self.assertIn("<svg", svg)
        self.assertIn("NE555DR", svg)

        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "Test555Sch"
            write_eprj3_skeleton(pdir, "Test555Sch", erc.compiled.esch_lines, [])
            loaded = load_eprj3_project(pdir)
            self.assertEqual(loaded.errors, [])
            self.assertEqual(len(loaded.sch_components), len(nl.components))
            self.assertIn("TIMING_NET", loaded.nets)

    def test_erc_catches_single_pin_net_and_unconnected_required_pin(self) -> None:
        ref = PartReflector()
        nl = NetlistIR("BadSch", WishSpec("BadSch", "broken"))
        nl.components["U1"] = ComponentInstance("U1", "LDO", "POWER", ref.lookup("AMS1117-3.3"))  # type: ignore[arg-type]
        nl.connect("GND", "U1", "GND")
        nl.connect("FLOATING_NET", "U1", "VOUT")
        # U1.VIN left completely unconnected, FLOATING_NET has only 1 pin
        erc = run_erc_check_and_heal(nl)
        self.assertFalse(erc.ok)
        codes = {v.code for v in erc.violations}
        self.assertIn("SINGLE_PIN_NET", codes)
        self.assertIn("UNCONNECTED_PIN", codes)


if __name__ == "__main__":
    unittest.main()
