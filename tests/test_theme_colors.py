# SMCstylus CRD Bridge – tests for theme colors.
#
# @author    Mihai Calin Simion <simion.mihai.calin@gmail.com> | https://smcstylus.com
# @copyright Copyright (c) 2026 Mihai Calin Simion
# @license   GPL-3.0-or-later, see the LICENSE file
# @link      https://github.com/smcstylus/encrypted-file-bridge
import re
import unittest

from crd_bridge.themes import THEME_LABELS, _COLOR_VARIANTS, theme_color, theme_stylesheet


def contrast(first: str, second: str) -> float:
    def luminance(color: str) -> float:
        rgb = [int(color[index:index + 2], 16) / 255 for index in (1, 3, 5)]
        linear = [value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4 for value in rgb]
        return sum(value * weight for value, weight in zip(linear, (0.2126, 0.7152, 0.0722)))

    darker, lighter = sorted((luminance(first), luminance(second)))
    return (lighter + 0.05) / (darker + 0.05)


class ThemeColorsTest(unittest.TestCase):
    def test_blue_preserves_exact_source_and_requested_label_order(self) -> None:
        source = "#panel { color: #EDF5FF; background: #061421; image: url(arrow-down-s-line.svg); }"
        self.assertEqual(theme_stylesheet(source, "blue"), source)
        self.assertEqual(theme_color("#EDF5FF"), "#EDF5FF")
        self.assertEqual(list(THEME_LABELS.values()), ["Dark mate", "Dark", "Blue", "Blue light"])

    def test_unknown_theme_is_rejected_even_without_color_tokens(self) -> None:
        with self.assertRaises(ValueError):
            theme_color("#ffffff", "unknown")
        with self.assertRaises(ValueError):
            theme_stylesheet("QWidget {}", "unknown")

    def test_stylesheet_maps_each_original_token_and_only_light_icon_variants(self) -> None:
        source = " ".join(_COLOR_VARIANTS)
        source += " #123456 #12345678 arrow-down-s-line.svg arrow-up-s-line.svg checkbox-circle-fill.svg"
        for name in ("dark_matte", "dark", "blue_light"):
            result = theme_stylesheet(source, name).split()
            self.assertEqual(result[:len(_COLOR_VARIANTS)], [theme_color(color, name) for color in _COLOR_VARIANTS])
            self.assertEqual(result[len(_COLOR_VARIANTS):len(_COLOR_VARIANTS) + 2], ["#123456", "#12345678"])
            self.assertEqual(result[-3:], [filename + ("-light.svg" if name == "blue_light" else ".svg")
                                          for filename in ("arrow-down-s-line", "arrow-up-s-line", "checkbox-circle-fill")])

    def test_all_current_base_stylesheet_colors_have_theme_mappings(self) -> None:
        from crd_bridge.desktop import STYLESHEET

        colors = {value.lower() for value in re.findall(r"#[0-9a-fA-F]{6}\b", STYLESHEET)}
        self.assertEqual(colors - _COLOR_VARIANTS.keys(), set())

    def test_light_text_status_and_button_contrast(self) -> None:
        text_colors = ("#edf5ff", "#9db0c7", "#20a9ff", "#3de38a", "#ffb743", "#ffaaa4")
        background_colors = ("#061421", "#0b1d2e", "#0e2336", "#102b40", "#1c405b", "#214866")
        for foreground in text_colors:
            for background in background_colors:
                with self.subTest(foreground=foreground, background=background):
                    self.assertGreaterEqual(contrast(theme_color(foreground, "blue_light"), theme_color(background, "blue_light")), 4.5)
        for background in ("#20a9ff", "#58c1ff"):
            self.assertGreaterEqual(contrast(theme_color("#041522", "blue_light"), theme_color(background, "blue_light")), 4.5)

    def test_new_dark_text_and_accent_contrast(self) -> None:
        for name in ("dark_matte", "dark"):
            for foreground in ("#edf5ff", "#9db0c7", "#20a9ff", "#3de38a", "#ffb743"):
                for background in ("#061421", "#0b1d2e", "#0e2336", "#102b40", "#1c405b", "#214866", "#234d68"):
                    with self.subTest(theme=name, foreground=foreground, background=background):
                        self.assertGreaterEqual(contrast(theme_color(foreground, name), theme_color(background, name)), 4.5)
            for background in ("#20a9ff", "#58c1ff"):
                self.assertGreaterEqual(contrast(theme_color("#041522", name), theme_color(background, name)), 4.5)

    def test_dark_palette_reference_anchors(self) -> None:
        for name, expected in {
            "dark_matte": ("#212429", "#34373c", "#292931", "#f4f4f5", "#b7b5c8", "#00b9ef"),
            "dark": ("#111111", "#1b1b1b", "#232323", "#f5f5f5", "#b3b3b3", "#ff6508"),
        }.items():
            with self.subTest(theme=name):
                actual = tuple(theme_color(color, name) for color in ("#061421", "#0b1d2e", "#0e2336", "#edf5ff", "#9db0c7", "#20a9ff"))
                self.assertEqual(actual, expected)
