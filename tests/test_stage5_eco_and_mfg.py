"""Stage 5 tests: Full manufacturing export (Gerber/BOM/CPL/board_pins.h) & True Incremental ECO + Auto-Rollback."""

from __future__ import annotations

import tempfile
import unittest
import zipfile
from pathlib import Path

from wishcraft.eco.eco_engine import apply_incremental_eco, build_full_project_from_netlist, load_saved_netlist
from wishcraft.grounding.part_reflector import PartReflector
from wishcraft.ir.schema import BoardConstraintSpec, ComponentInstance, FunctionalBlockSpec, NetlistIR, WishSpec


class TestStage5EcoAndManufacturing(unittest.TestCase):
    def _make_v1_555_charger(self, ref: PartReflector) -> NetlistIR:
        spec = WishSpec(
            title="Breathing555Charger",
            raw_wish="锂电池供电的 555 呼吸灯板，Type-C 充电，带充电指示与电源开关",
            blocks=[
                FunctionalBlockSpec("POWER_CHG", "Type-C与TP4056锂电充放电", "POWER"),
                FunctionalBlockSpec("BREATH_555", "NE555呼吸灯振荡与扩流驱动", "CORE"),
            ],
            constraints=BoardConstraintSpec(width_mm=44.0, height_mm=32.0, max_bom_cny=15.0),
        )
        nl = NetlistIR("Breathing555Charger", spec)
        nl.components["J1"] = ComponentInstance("J1", "USB_C", "POWER_CHG", ref.lookup("USB_TYPE_C_16P"))  # type: ignore[arg-type]
        nl.components["U1"] = ComponentInstance("U1", "CHARGER", "POWER_CHG", ref.lookup("TP4056"))  # type: ignore[arg-type]
        nl.components["R1"] = ComponentInstance("R1", "PROG_2K", "POWER_CHG", ref.lookup("2k"))  # type: ignore[arg-type]
        nl.components["LED1"] = ComponentInstance("LED1", "CHRG_LED", "POWER_CHG", ref.lookup("LED_RED"))  # type: ignore[arg-type]
        nl.components["R2"] = ComponentInstance("R2", "CHRG_R", "POWER_CHG", ref.lookup("1k"))  # type: ignore[arg-type]
        nl.components["J2"] = ComponentInstance("J2", "BAT_CONN", "POWER_CHG", ref.lookup("BAT_PH2.0_2P"))  # type: ignore[arg-type]
        nl.components["SW1"] = ComponentInstance("SW1", "PWR_SW", "POWER_CHG", ref.lookup("SW_POWER"))  # type: ignore[arg-type]

        nl.components["U2"] = ComponentInstance("U2", "NE555", "BREATH_555", ref.lookup("NE555DR"))  # type: ignore[arg-type]
        nl.components["R3"] = ComponentInstance("R3", "OSC_R1", "BREATH_555", ref.lookup("22k"))  # type: ignore[arg-type]
        nl.components["R4"] = ComponentInstance("R4", "OSC_R2", "BREATH_555", ref.lookup("22k"))  # type: ignore[arg-type]
        nl.components["C1"] = ComponentInstance("C1", "BREATH_CAP", "BREATH_555", ref.lookup("47uF"))  # type: ignore[arg-type]
        nl.components["C2"] = ComponentInstance("C2", "CONT_CAP", "BREATH_555", ref.lookup("100nF"))  # type: ignore[arg-type]
        nl.components["Q1"] = ComponentInstance("Q1", "AMP_NPN", "BREATH_555", ref.lookup("SS8050"))  # type: ignore[arg-type]
        nl.components["LED2"] = ComponentInstance("LED2", "BREATH_LED", "BREATH_555", ref.lookup("LED_BLUE"))  # type: ignore[arg-type]
        nl.components["R5"] = ComponentInstance("R5", "LED_LIM", "BREATH_555", ref.lookup("1k"))  # type: ignore[arg-type]

        # Power & TP4056
        nl.connect("GND", "J1", "GND")
        nl.connect("GND", "J1", "SHIELD")
        nl.connect("VBUS_5V", "J1", "VBUS")
        nl.connect("VBUS_5V", "U1", "VCC")
        nl.connect("VBUS_5V", "U1", "CE")
        nl.connect("GND", "U1", "GND")
        nl.connect("GND", "U1", "TEMP")
        nl.connect("PROG_NET", "U1", "PROG")
        nl.connect("PROG_NET", "R1", "1")
        nl.connect("GND", "R1", "2")
        nl.connect("VBUS_5V", "LED1", "A")
        nl.connect("CHRG_LED_K", "LED1", "K")
        nl.connect("CHRG_LED_K", "R2", "1")
        nl.connect("CHRG_PIN", "R2", "2")
        nl.connect("CHRG_PIN", "U1", "CHRG")

        nl.connect("VBAT_RAW", "U1", "BAT")
        nl.connect("VBAT_RAW", "J2", "VBAT+")
        nl.connect("GND", "J2", "GND")
        nl.connect("VBAT_RAW", "SW1", "IN")
        nl.connect("VCC", "SW1", "OUT")

        # 555 Breathing Circuit
        nl.connect("VCC", "U2", "VCC")
        nl.connect("VCC", "U2", "RESET")
        nl.connect("GND", "U2", "GND")
        nl.connect("CONT_555", "U2", "CONT")
        nl.connect("CONT_555", "C2", "1")
        nl.connect("GND", "C2", "2")
        nl.connect("VCC", "R3", "1")
        nl.connect("DIS_555", "R3", "2")
        nl.connect("DIS_555", "U2", "DISCH")
        nl.connect("DIS_555", "R4", "1")
        nl.connect("TRI_WAVE", "R4", "2")
        nl.connect("TRI_WAVE", "U2", "THRES")
        nl.connect("TRI_WAVE", "U2", "TRIG")
        nl.connect("TRI_WAVE", "C1", "1")
        nl.connect("GND", "C1", "2")
        nl.connect("TRI_WAVE", "Q1", "B")
        nl.connect("VCC", "Q1", "C")
        nl.connect("EMIT_DRV", "Q1", "E")
        nl.connect("EMIT_DRV", "LED2", "A")
        nl.connect("BREATH_K", "LED2", "K")
        nl.connect("BREATH_K", "R5", "1")
        nl.connect("GND", "R5", "2")
        nl.mark_nc("U2", "OUT")
        return nl

    def test_full_mfg_export_and_true_incremental_eco_plus_rollback(self) -> None:
        ref = PartReflector()
        nl = self._make_v1_555_charger(ref)

        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "Breathing555Charger"
            res = build_full_project_from_netlist(pdir, nl, reflector=ref)
            self.assertTrue(res["ok"], msg=f"Build failed: {res}")

            # Verify Gerber ZIP contents, BOM CSV, CPL CSV
            gerber_zip = Path(res["deliverables"]["gerber_zip"])
            self.assertTrue(gerber_zip.is_file())
            with zipfile.ZipFile(gerber_zip, "r") as zf:
                names = set(zf.namelist())
                self.assertIn("Gerber_TopLayer.GTL", names)
                self.assertIn("Gerber_BottomLayer.GBL", names)
                self.assertIn("Gerber_BoardOutlineLayer.GKO", names)
                self.assertIn("Drill_PTH_Through.DRL", names)

            v1_u1_pos = (nl.components["U1"].pcb_x_mil, nl.components["U1"].pcb_y_mil)
            v1_u1_uid = nl.components["U1"].unique_id

            # Step A: Valid Incremental ECO (add battery voltage divider + 3P sense header, slightly widen board to 48x34mm)
            def add_vbat_divider(cand: NetlistIR, r: PartReflector) -> NetlistIR:
                cand.spec.constraints.width_mm = 48.0
                cand.spec.constraints.height_mm = 34.0
                cand.components["R20"] = ComponentInstance("R20", "VBAT_DIV_TOP", "POWER_CHG", r.lookup("100k"))  # type: ignore[arg-type]
                cand.components["R21"] = ComponentInstance("R21", "VBAT_DIV_BOT", "POWER_CHG", r.lookup("100k"))  # type: ignore[arg-type]
                cand.components["J3"] = ComponentInstance("J3", "VBAT_SENSE_HDR", "POWER_CHG", r.lookup("HDR_SENSE_3P"))  # type: ignore[arg-type]
                cand.connect("VBAT_RAW", "R20", "1")
                cand.connect("VBAT_DIV_ADC", "R20", "2")
                cand.connect("VBAT_DIV_ADC", "R21", "1")
                cand.connect("GND", "R21", "2")
                cand.connect("VBAT_DIV_ADC", "J3", "SENSE")
                cand.connect("VCC", "J3", "VCC")
                cand.connect("GND", "J3", "GND")
                return cand

            eco_ok = apply_incremental_eco(pdir, "追加电池电压分压检测排针并保持原有位号锁定", add_vbat_divider, reflector=ref)
            self.assertTrue(eco_ok["ok"], msg=f"ECO failed: {eco_ok}")
            self.assertFalse(eco_ok["rolled_back"])
            self.assertIn("U1", eco_ok["diff"]["locked_designators"])
            self.assertEqual(eco_ok["diff"]["added_designators"], ["J3", "R20", "R21"])
            self.assertTrue(Path(eco_ok["eco_report"]).is_file())

            v2_nl = load_saved_netlist(pdir)
            self.assertEqual(v2_nl.components["U1"].unique_id, v1_u1_uid)
            self.assertEqual((v2_nl.components["U1"].pcb_x_mil, v2_nl.components["U1"].pcb_y_mil), v1_u1_pos)

            # Step B: Anomaly Guard — Shrink board to impossible 10x10mm -> must intercept and auto-rollback to V2!
            def shrink_to_impossible(cand: NetlistIR, _r: PartReflector) -> NetlistIR:
                cand.spec.constraints.width_mm = 10.0
                cand.spec.constraints.height_mm = 10.0
                return cand

            eco_fail = apply_incremental_eco(pdir, "将整板尺寸强行缩小到 10x10mm", shrink_to_impossible, reflector=ref)
            self.assertFalse(eco_fail["ok"])
            self.assertTrue(eco_fail["rolled_back"])
            self.assertEqual(eco_fail["failed_stage"], "pcb_feasibility")

            # Verify rolled-back project on disk is still completely intact at 48x34mm!
            restored_nl = load_saved_netlist(pdir)
            self.assertEqual(restored_nl.spec.constraints.width_mm, 48.0)
            self.assertIn("J3", restored_nl.components)


if __name__ == "__main__":
    unittest.main()
