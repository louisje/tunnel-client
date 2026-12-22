import unittest
from build_scratch_measurement import peaks

class ScratchMeasurementTest(unittest.TestCase):
    def test_peaks(self):
        self.assertEqual(peaks(["tmpfs 100 20 80 20% /scratch",
                                "tmpfs 100 30 70 30% /scratch",
                                "tmpfs 100 2 98 2% /work"]),
                         {"/scratch": 30, "/work": 2})

    def test_invalid(self):
        for lines in ([], ["tmpfs 100 1 99 1% /scratch"], ["bad"],
                      ["tmpfs 100 -1 101 0% /scratch"]):
            with self.assertRaises(ValueError):
                peaks(lines)
