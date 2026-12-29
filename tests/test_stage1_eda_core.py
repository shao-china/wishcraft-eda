"""Stage 1 tests: EasyEDA Pro CLI discovery, V3 .eprj3 codec, coordinate transforms, and snapshots."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from wishcraft.eda.cli_driver import EasyEdaCliDriver, to_posix_path
from wishcraft.eda.eprj3_codec import (
    format_v3_record,
    load_eprj3_project,
    parse_v3_stream,
    transform_pcb_point,
    transform_sch_point,
    write_eprj3_skeleton,
)
from wishcraft.eda.snapshot import (
    create_snapshot,
    diff_project_against_snapshot,
    list_snapshots,
    rollback_snapshot,
)


class TestStage1EdaCore(unittest.TestCase):
    def test_cli_driver_discovers_local_binary_or_handles_gracefully(self) -> None:
        driver = EasyEdaCliDriver()
        caps = driver.discover_capabilities(probe_bridge=False)
        d = caps.to_dict()
        self.assertIn("python_version", d)
        if caps.executable:
            self.assertTrue(Path(caps.executable).is_file())

    def test_posix_path_normalization(self) -> None:
        p = to_posix_path(r"E:\Antigravity-works\wishcraft-eda")
        self.assertNotIn("\\", p)
        self.assertTrue(p.endswith("/wishcraft-eda"))

    def test_v3_eventual_consistency_and_deletion(self) -> None:
        lines = [
            format_v3_record({"type": "DOCHEAD", "ticket": 1}, {"docType": "SCH_PAGE", "uuid": "u1"}),
            format_v3_record({"type": "ATTR", "id": "a1", "ticket": 2}, {"key": "Value", "value": "10k"}),
            format_v3_record({"type": "ATTR", "id": "a1", "ticket": 5}, {"key": "Value", "value": "4.7k"}),
            format_v3_record({"type": "ATTR", "id": "a2", "ticket": 3}, {"key": "Value", "value": "100nF"}),
            format_v3_record({"type": "ATTR", "id": "a2", "ticket": 6}, ""),
        ]
        blocks, errs = parse_v3_stream("\n".join(lines))
        self.assertEqual(errs, [])
        self.assertEqual(len(blocks), 1)
        recs = blocks[0]["records"]
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["payload"]["value"], "4.7k")

    def test_coordinate_transforms(self) -> None:
        self.assertEqual(transform_sch_point(20, 0, 100, 200, 0, False), (120.0, 200.0))
        self.assertEqual(transform_sch_point(20, 0, 100, 200, 90, False), (100.0, 220.0))
        self.assertEqual(transform_sch_point(20, 0, 100, 200, 0, True), (80.0, 200.0))
        self.assertEqual(transform_pcb_point(50, 10, 1000, 500, 180, 1), (950.0, 490.0))

    def test_parse_real_official_v41_sample_if_present(self) -> None:
        sample = Path(__file__).resolve().parents[2] / "easyeda-stm32-agent" / "examples" / "示例工程_快速入门_copy"
        if sample.is_dir():
            model = load_eprj3_project(sample)
            self.assertEqual(model.errors, [])
            self.assertGreater(len(model.symbols), 5)
            self.assertGreater(len(model.footprints), 5)
            self.assertGreater(len(model.sch_components), 10)
            self.assertGreater(len(model.pcb_components), 10)
            self.assertGreater(len(model.pcb_tracks), 10)
            self.assertIn("GND", model.nets)
            self.assertIn("VCC", model.nets)

    def test_write_load_snapshot_diff_and_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            proj_dir = Path(tmp) / "DemoBoard"
            sch_lines = [
                "@@SCH_BODY@@"
                + format_v3_record(
                    {"type": "COMPONENT", "ticket": 2, "id": "c1"},
                    {"partId": "R0603.1", "x": 100, "y": 100, "rotation": 0, "isMirror": False, "attrs": {}},
                ),
                "@@SCH_BODY@@"
                + format_v3_record(
                    {"type": "ATTR", "ticket": 3, "id": "a1"},
                    {"parentId": "c1", "key": "Designator", "value": "R1"},
                ),
                "@@SCH_BODY@@"
                + format_v3_record(
                    {"type": "ATTR", "ticket": 4, "id": "a2"},
                    {"parentId": "c1", "key": "Value", "value": "10k"},
                ),
            ]
            pcb_lines = [
                "@@PCB_BODY@@"
                + format_v3_record(
                    {"type": "LINE", "ticket": 2, "id": "t1"},
                    {"layerId": 1, "netName": "GND", "startX": 0, "startY": 0, "endX": 100, "endY": 0, "width": 10},
                )
            ]
            write_eprj3_skeleton(proj_dir, "DemoBoard", sch_lines, pcb_lines)
            snap = create_snapshot(proj_dir, label="v1")
            self.assertTrue(snap["ok"])

            # Modify project (add R2)
            sch_lines.extend(
                [
                    "@@SCH_BODY@@"
                    + format_v3_record(
                        {"type": "COMPONENT", "ticket": 5, "id": "c2"},
                        {"partId": "R0603.1", "x": 200, "y": 100, "rotation": 0, "isMirror": False, "attrs": {}},
                    ),
                    "@@SCH_BODY@@"
                    + format_v3_record(
                        {"type": "ATTR", "ticket": 6, "id": "a3"},
                        {"parentId": "c2", "key": "Designator", "value": "R2"},
                    ),
                ]
            )
            write_eprj3_skeleton(proj_dir, "DemoBoard", sch_lines, pcb_lines)

            diff = diff_project_against_snapshot(proj_dir, snap["snapshot_id"])
            self.assertTrue(diff["ok"])
            self.assertEqual(diff["preserved_designators"], ["R1"])
            self.assertEqual(diff["added_designators"], ["R2"])

            snaps = list_snapshots(proj_dir)
            self.assertEqual(len(snaps["snapshots"]), 1)

            rb = rollback_snapshot(proj_dir, snap["snapshot_id"])
            self.assertTrue(rb["ok"])
            restored_model = load_eprj3_project(proj_dir)
            self.assertEqual([c.designator for c in restored_model.sch_components], ["R1"])


if __name__ == "__main__":
    unittest.main()
