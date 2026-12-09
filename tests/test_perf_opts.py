import unittest

from dashboard.modules.aura_bg import build_hollow_border_region


class TestPerfOptimizations(unittest.TestCase):
    def test_hollow_border_region_cuts_compositor_damage_area(self) -> None:
        import cairo  # type: ignore[import-not-found]

        w, h, band = 380, 750, 26
        reg = build_hollow_border_region(cairo, w, h, band)
        total_area = w * h
        damaged_area = 0
        for i in range(reg.num_rectangles()):
            r = reg.get_rectangle(i)
            damaged_area += r.width * r.height
        # Hollow 4-edge strip should damage <= 25% of total window pixels (~80% reduction)
        self.assertLess(damaged_area / total_area, 0.25)
        # Center point must NOT be inside the damaged region
        self.assertFalse(reg.contains_point(w // 2, h // 2))
        # Outer edge pixel MUST be inside the damaged region
        self.assertTrue(reg.contains_point(5, h // 2))


if __name__ == "__main__":
    unittest.main()
