import tempfile
import unittest
from pathlib import Path

from layouthub.generator import HCellGenerator


class HCellGeneratorTests(unittest.TestCase):
    def test_string_cells_map_to_themselves(self) -> None:
        generator = HCellGenerator(["INV", "NAND2"])

        self.assertEqual(generator.generate(), "INV INV\nNAND2 NAND2\n")

    def test_layout_source_pairs_and_write(self) -> None:
        generator = HCellGenerator(
            ["INV", ("layout_macro", "source_macro"), ("layout_ff", "source_ff")]
        )
        with tempfile.TemporaryDirectory() as temp_dir:
            output_path = Path(temp_dir) / "pv" / "design.hcell"

            written_path = generator.write(output_path)

            self.assertEqual(written_path, output_path)
            self.assertEqual(
                output_path.read_text(encoding="utf-8"),
                "INV INV\nlayout_macro source_macro\nlayout_ff source_ff\n",
            )

    def test_duplicate_mapping_is_written_once(self) -> None:
        generator = HCellGenerator(["INV", ("INV", "INV")])

        self.assertEqual(generator.generate(), "INV INV\n")

    def test_conflicting_mapping_for_layout_cell_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "maps to multiple source cells"):
            HCellGenerator([("layout_cell", "source_1"), ("layout_cell", "source_2")])

    def test_invalid_or_empty_input_is_rejected(self) -> None:
        with self.assertRaisesRegex(ValueError, "at least one"):
            HCellGenerator([])
        with self.assertRaisesRegex(ValueError, "single tokens"):
            HCellGenerator(["cell name"])
        with self.assertRaisesRegex(TypeError, "name pairs"):
            HCellGenerator("INV")


if __name__ == "__main__":
    unittest.main()
