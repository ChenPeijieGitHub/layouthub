import unittest
from pathlib import Path

from layouthub.common.layer import Layer as CommonLayer
from layouthub.generator import AND, DRCGenerator, Layer, Rule


class DRCGeneratorTests(unittest.TestCase):
    def test_uses_common_layer_objects_and_layer_names(self) -> None:
        metal_1 = CommonLayer(31, 250, name="M1", purpose="drawing")
        via_1 = CommonLayer(32, 0, name="VIA1", purpose="drawing")
        generator = DRCGenerator(
            gds_path=Path("input/layout.gds"),
            top_cell="TOP_CELL",
            precision=1000,
        )
        generator.add_layer(metal_1)
        generator.add_layer("M2", 33, 0)
        generator.add_derived_layer("M1_OR_M2", AND(metal_1, "M2"))
        generator.add_rule(Rule("M1_WIDTH", metal_1, value=0.07))
        generator.add_rule(
            Rule(
                "VIA1_SPACING",
                "M1",
                check="spacing",
                value=0.08,
                second_layer=via_1,
            )
        )
        generator.add_rule(
            Rule("M1_OR_M2_WIDTH", "M1_OR_M2", value=0.09)
        )

        deck = generator.generate()

        self.assertIs(Layer, CommonLayer)
        self.assertIn(
            'LAYOUT PATH "{}"'.format(Path("input/layout.gds")),
            deck,
        )
        self.assertIn('LAYOUT PRIMARY "TOP_CELL"', deck)
        self.assertIn("LAYOUT SYSTEM GDSII", deck)
        self.assertIn("PRECISION 1000", deck)
        self.assertIn("LAYER M1 31 250", deck)
        self.assertIn("LAYER M2 33 0", deck)
        self.assertIn("LAYER VIA1 32 0", deck)
        self.assertIn("M1_OR_M2 = (M1 AND M2)", deck)
        self.assertIn("DRC CHECK M1_WIDTH M1 < 0.07", deck)
        self.assertIn("DRC CHECK VIA1_SPACING M1 VIA1 < 0.08", deck)

    def test_layout_metadata_is_required(self) -> None:
        generator = DRCGenerator()

        with self.assertRaisesRegex(ValueError, "gds_path is required"):
            generator.generate()

    def test_spacing_rule_requires_a_second_layer(self) -> None:
        with self.assertRaisesRegex(ValueError, "require a second layer"):
            Rule("MIN_SPACE", "M1", check="spacing", value=0.1)

    def test_precision_must_be_positive_and_finite(self) -> None:
        generator = DRCGenerator(
            gds_path="layout.gds",
            top_cell="TOP",
            precision=float("inf"),
        )

        with self.assertRaisesRegex(ValueError, "positive finite"):
            generator.generate()

    def test_argus_layout_templates_are_used(self) -> None:
        generator = DRCGenerator(
            dialect="argus",
            gds_path="layout.gds",
            top_cell="TOP",
            precision=1000,
        )
        generator.add_layer(CommonLayer(7, 0, name="M1"))
        generator.output_to_gds(CommonLayer(7, 0, name="M1"), "checked.gds")

        deck = generator.generate()

        self.assertIn('LAYOUT PATH "layout.gds";', deck)
        self.assertIn('LAYOUT PRIMARY "TOP";', deck)
        self.assertIn("PRECISION 1000;", deck)
        self.assertIn("WRITE GDS checked.gds LAYER M1;", deck)


if __name__ == "__main__":
    unittest.main()
