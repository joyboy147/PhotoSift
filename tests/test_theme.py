from __future__ import annotations

import re
import unittest

from smart_cleanup import theme

HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


class ThemeTests(unittest.TestCase):
    def test_palettes_are_hex_colours_and_have_same_keys_used_by_app(self) -> None:
        for name, palette in theme.PALETTES.items():
            for key in ("bg", "fg", "field", "accent", "warning_fg", "preview_bg"):
                self.assertRegex(palette[key], HEX, f"{name}.{key}")

    def test_category_and_audit_colours_cover_every_tag_in_each_theme(self) -> None:
        for name in theme.PALETTES:
            self.assertEqual(
                set(theme.category_colours(name)),
                {"important", "review", "suggested_for_deletion"},
            )
            self.assertEqual(
                set(theme.audit_colours(name)), {"pass", "warning", "blocker"}
            )
            for colours in (
                *theme.category_colours(name).values(),
                *theme.audit_colours(name).values(),
            ):
                self.assertRegex(colours["background"], HEX)
                self.assertRegex(colours["foreground"], HEX)

    def test_three_themes_offered_in_order(self) -> None:
        self.assertEqual(
            list(theme.THEME_LABELS.values()), ["System default", "Light", "Dark"]
        )
        self.assertEqual(set(theme.PALETTES), set(theme.THEME_LABELS))

    def test_custom_themes_define_every_palette_key_they_need(self) -> None:
        needed = {"surface", "surface_alt", "border", "fg_muted"}
        for name in (theme.LIGHT, theme.DARK):
            self.assertTrue(needed <= set(theme.PALETTES[name]), name)
        for name in theme.PALETTES:
            self.assertIn("active_bg", theme.PALETTES[name], name)

    def test_labels_round_trip(self) -> None:
        for name in theme.PALETTES:
            self.assertEqual(theme.theme_for_label(theme.label_for(name)), name)
        self.assertEqual(theme.theme_for_label("nonsense"), theme.SYSTEM)

    def test_listbox_colours_follow_each_theme(self) -> None:
        for name, palette in theme.PALETTES.items():
            colours = theme.listbox_colours(name)
            self.assertEqual(colours["background"], palette["field"])
            self.assertEqual(colours["foreground"], palette["fg"])
            self.assertEqual(colours["selectbackground"], palette["accent"])
            self.assertEqual(colours["selectforeground"], palette["accent_fg"])


if __name__ == "__main__":
    unittest.main()
