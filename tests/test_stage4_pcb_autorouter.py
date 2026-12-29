"""Stage 4 tests: Topology-gravity PCB placer, area feasibility guard, dual-layer A* router, and 0-DRC check."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wishcraft.eda.eprj3_codec import load_eprj3_project, write_eprj3_skeleton
from wishcraft.grounding.design_guardrails import apply_electrical_guardrails
from wishcraft.grounding.part_reflector import PartReflector
from wishcraft.ir.schema import BoardConstraintSpec, ComponentInstance, NetlistIR, WishSpec
from wishcraft.synthesis.drc_healer import compile_pcb_and_verify_drc, render_pcb_svg
from wishcraft.synthesis.erc_healer import run_erc_check_and_heal
from wishcraft.synthesis.pcb_autorouter import autoroute_pcb
from wishcraft.synthesis.pcb_placer import BoardAreaInfeasibleError, place_pcb_components


class TestStage4PcbPlacerAndAutorouter(unittest.TestCase):
    def _build_pd_power_meter_netlist(self, width_mm: float = 42.0, height_mm: float = 30.0) -> tuple[NetlistIR, PartReflector]:
        ref = PartReflector()
        spec = WishSpec(
            title="PdPowerMeter",
            raw_wish="Type-C PD 12V decoy + INA226 I2C power monitor",
            constraints=BoardConstraintSpec(width_mm=width_mm, height_mm=height_mm, max_bom_cny=15.0),
        )
        nl = NetlistIR("PdPowerMeter", spec)
        nl.components["J1"] = ComponentInstance("J1", "TYPEC_IN", "POWER", ref.lookup("USB_TYPE_C_16P"))  # type: ignore[arg-type]
        nl.components["U1"] = ComponentInstance("U1", "PD_SINK", "POWER", ref.lookup("CH224K"))  # type: ignore[arg-type]
        nl.components["U2"] = ComponentInstance("U2", "LDO_3V3", "POWER", ref.lookup("AMS1117-3.3"))  # type: ignore[arg-type]
        nl.components["U3"] = ComponentInstance("U3", "INA226_MON", "SENSOR", ref.lookup("INA226"))  # type: ignore[arg-type]
        nl.components["R1"] = ComponentInstance("R1", "CH224_VDD_R", "POWER", ref.lookup("1k"))  # type: ignore[arg-type]
        nl.components["R2"] = ComponentInstance("R2", "CFG1_12V", "POWER", ref.lookup("22k"))  # type: ignore[arg-type]
        nl.components["R3"] = ComponentInstance("R3", "SHUNT_10MR", "SENSOR", ref.lookup("10mR"))  # type: ignore[arg-type]
        nl.components["J2"] = ComponentInstance("J2", "I2C_HDR", "INTERFACE", ref.lookup("HDR_I2C_4P"))  # type: ignore[arg-type]
        nl.components["J3"] = ComponentInstance("J3", "LOAD_OUT", "INTERFACE", ref.lookup("HDR_OUT_2P"))  # type: ignore[arg-type]

        # Type-C + CH224K connections
        nl.connect("GND", "J1", "GND")
        nl.connect("GND", "J1", "SHIELD")
        nl.connect("VBUS_PD", "J1", "VBUS")
        nl.connect("PD_CC1", "J1", "CC1")
        nl.connect("PD_CC1", "U1", "CC1")
        nl.connect("PD_CC2", "J1", "CC2")
        nl.connect("PD_CC2", "U1", "CC2")
        nl.connect("USB_DP", "J1", "DP")
        nl.connect("USB_DP", "U1", "DP")
        nl.connect("USB_DM", "J1", "DM")
        nl.connect("USB_DM", "U1", "DM")
        nl.connect("VBUS_PD", "U1", "VBUS_DET")
        nl.connect("VBUS_PD", "R1", "1")
        nl.connect("CH224_VDD", "R1", "2")
        nl.connect("CH224_VDD", "U1", "VDD")
        nl.connect("CFG1_NET", "U1", "CFG1")
        nl.connect("CFG1_NET", "R2", "1")
        nl.connect("GND", "R2", "2")

        # 3V3 LDO & INA226 high-side shunt + I2C header
        nl.connect("VBUS_PD", "U2", "VIN")
        nl.connect("GND", "U2", "GND")
        nl.connect("3V3", "U2", "VOUT")

        nl.connect("VBUS_PD", "R3", "1")
        nl.connect("VBUS_PD", "U3", "VIN+")
        nl.connect("VBUS_PD", "U3", "VBUS")
        nl.connect("VOUT_LOAD", "R3", "2")
        nl.connect("VOUT_LOAD", "U3", "VIN-")
        nl.connect("VOUT_LOAD", "J3", "VOUT")
        nl.connect("GND", "J3", "GND")

        nl.connect("3V3", "U3", "VS")
        nl.connect("GND", "U3", "GND")
        nl.connect("GND", "U3", "A0")
        nl.connect("GND", "U3", "A1")
        nl.connect("I2C_SDA", "U3", "SDA")
        nl.connect("I2C_SCL", "U3", "SCL")

        nl.connect("GND", "J2", "GND")
        nl.connect("3V3", "J2", "VCC")
        nl.connect("I2C_SCL", "J2", "SCL")
        nl.connect("I2C_SDA", "J2", "SDA")

        apply_electrical_guardrails(nl, ref, auto_fix=True)
        return nl, ref

    def test_infeasible_tiny_board_triggers_structured_guard(self) -> None:
        nl, _ = self._build_pd_power_meter_netlist(width_mm=10.0, height_mm=10.0)
        with self.assertRaises(BoardAreaInfeasibleError) as ctx:
            place_pcb_components(nl)
        err_dict = ctx.exception.to_dict()
        self.assertGreater(err_dict["recommended_min_board_mm"]["width"], 20.0)

    def test_end_to_end_placement_autorouting_and_zero_drc(self) -> None:
        nl, _ = self._build_pd_power_meter_netlist(width_mm=46.0, height_mm=34.0)
        erc = run_erc_check_and_heal(nl)
        self.assertTrue(erc.ok, msg=f"ERC failed: {erc.to_dict()}")

        place_res = place_pcb_components(nl)
        self.assertTrue(place_res["ok"])

        route_res = autoroute_pcb(nl)
        self.assertTrue(route_res.ok, msg=f"Unrouted nets: {route_res.unrouted_nets}")
        self.assertEqual(route_res.unrouted_nets, [])
        self.assertGreater(len(route_res.segments), 10)

        drc = compile_pcb_and_verify_drc(nl, route_res)
        self.assertTrue(drc.ok, msg=f"DRC violations: {drc.to_dict()}")

        pcb_svg = render_pcb_svg(nl, route_res)
        self.assertIn("<svg", pcb_svg)

        with tempfile.TemporaryDirectory() as tmp:
            pdir = Path(tmp) / "PdPowerMeter"
            write_eprj3_skeleton(pdir, "PdPowerMeter", erc.compiled.esch_lines, drc.epcb_lines)
            loaded = load_eprj3_project(pdir)
            self.assertEqual(loaded.errors, [])
            self.assertEqual(len(loaded.pcb_components), len(nl.components))
            self.assertEqual(len(loaded.pcb_outline_lines), 4)
            self.assertEqual(len(loaded.pcb_pours), 2)
            self.assertGreater(len(loaded.pcb_tracks), 10)


if __name__ == "__main__":
    unittest.main()
