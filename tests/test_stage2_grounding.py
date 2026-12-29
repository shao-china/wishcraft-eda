"""Stage 2 tests: 3-tier arbitrary chip truth reflection, datasheet parser, and electrical guardrails."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wishcraft.grounding.datasheet_retriever import load_and_reflect_datasheet_file
from wishcraft.grounding.design_guardrails import apply_electrical_guardrails
from wishcraft.grounding.part_reflector import PartReflector
from wishcraft.ir.schema import BoardConstraintSpec, ComponentInstance, NetlistIR, WishSpec


class TestStage2GroundingAndGuardrails(unittest.TestCase):
    def test_builtin_catalog_and_arbitrary_chip_reflection(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ref = PartReflector(cache_dir=tmp)
            ina = ref.lookup("INA226")
            self.assertIsNotNone(ina)
            assert ina is not None
            self.assertEqual(ina.lcsc_code, "C47264")
            self.assertEqual(len(ina.pins), 10)
            self.assertEqual(len(ina.pads), 10)

            # Reflect a completely unseen chip (e.g. MAX98357A I2S Class-D Amp in QFN-16)
            novel = ref.reflect_arbitrary_chip(
                mpn="MAX98357AETE",
                package="QFN-16",
                pin_definitions=[
                    {"number": str(i), "name": name}
                    for i, name in enumerate(
                        [
                            "DIN", "GAIN_SLOT", "GND", "SD_MODE",
                            "NC1", "NC2", "VDD", "VDD2",
                            "OUTP", "OUTN", "GND2", "NC3",
                            "NC4", "LRCLK", "GND3", "BCLK",
                        ],
                        start=1,
                    )
                ],
            )
            self.assertEqual(len(novel.pins), 16)
            self.assertEqual(len(novel.pads), 16)
            # Reload from persistent cache
            ref2 = PartReflector(cache_dir=tmp)
            self.assertIsNotNone(ref2.lookup("MAX98357AETE"))

    def test_local_datasheet_pin_extraction(self) -> None:
        sample_ds = """
        DRV8833 Dual H-Bridge Motor Driver Datasheet
        Package: TSSOP-16
        Pin Configuration:
        Pin 1: nSLEEP - Logic input sleep control
        Pin 2: AOUT1 - H-bridge A output 1
        Pin 3: AISEN - Bridge A ground / sense
        Pin 4: AOUT2 - H-bridge A output 2
        Pin 5: BOUT2 - H-bridge B output 2
        Pin 6: BISEN - Bridge B ground / sense
        Pin 7: BOUT1 - H-bridge B output 1
        Pin 8: nFAULT - Fault open-drain output
        Pin 9: BIN1 - Bridge B input 1
        Pin 10: BIN2 - Bridge B input 2
        Pin 11: VCP - Charge pump capacitor
        Pin 12: VM - Motor power supply (2.7V to 10.8V), place 100nF decoupling capacitor
        Pin 13: GND - Device ground
        Pin 14: VINT - Internal regulator bypass
        Pin 15: AIN2 - Bridge A input 2
        Pin 16: AIN1 - Bridge A input 1
        """
        with tempfile.TemporaryDirectory() as tmp:
            ds_file = Path(tmp) / "DRV8833_datasheet.txt"
            ds_file.write_text(sample_ds, encoding="utf-8")
            ref = PartReflector()
            part = load_and_reflect_datasheet_file(ds_file, ref, lcsc_code="C50506")
            self.assertEqual(part.mpn, "DRV8833")
            self.assertEqual(part.package, "TSSOP-16")
            self.assertEqual(len(part.pins), 16)
            vm_pin = part.get_pin("VM")
            self.assertIsNotNone(vm_pin)
            assert vm_pin is not None
            self.assertEqual(vm_pin.number, "12")

    def test_electrical_guardrails_auto_heals_typec_decoupling_and_i2c(self) -> None:
        ref = PartReflector()
        spec = WishSpec(
            title="TestGuardrailBoard",
            raw_wish="Test Type-C + SHT30 sensor guardrails",
            constraints=BoardConstraintSpec(max_bom_cny=20.0),
        )
        nl = NetlistIR(project_name="TestGuardrailBoard", spec=spec)
        j1 = ref.lookup("USB_TYPE_C_16P")
        u1 = ref.lookup("SHT30-DIS")
        assert j1 and u1
        nl.components["J1"] = ComponentInstance("J1", "USB_IN", "POWER", j1)
        nl.components["U1"] = ComponentInstance("U1", "TEMP_SENSOR", "SENSOR", u1)

        # Intentionally omit Type-C CC1/CC2 5.1k resistors, U1 100nF decoupling cap, and I2C pull-ups!
        nl.connect("3V3", "J1", "VBUS")
        nl.connect("GND", "J1", "GND")
        nl.connect("GND", "J1", "SHIELD")
        nl.connect("3V3", "U1", "VDD")
        nl.connect("3V3", "U1", "NRESET")
        nl.connect("GND", "U1", "VSS")
        nl.connect("GND", "U1", "R_GND")
        nl.connect("GND", "U1", "ADDR")
        nl.connect("I2C_SDA", "U1", "SDA")
        nl.connect("I2C_SCL", "U1", "SCL")

        report = apply_electrical_guardrails(nl, ref, auto_fix=True)
        self.assertTrue(report.ok)
        # Should have added: 2x 5.1k CC resistors + 1x 100nF decoupling cap + 2x 4.7k I2C pullups = 5 passives!
        self.assertEqual(len(report.auto_fixes_applied), 5)
        self.assertEqual(len(nl.components), 7)

        # Serialization roundtrip check
        reloaded = NetlistIR.from_dict(nl.to_dict())
        self.assertEqual(len(reloaded.components), 7)


if __name__ == "__main__":
    unittest.main()
