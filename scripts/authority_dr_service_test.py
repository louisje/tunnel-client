"""Canonical bounded recovery framing tests."""
import unittest
from authority_dr_service import decode_large, LIMIT
from source_provenance import canonical


class RecoveryFramingTest(unittest.TestCase):
    def test_round_trip_large_message(self):
        record = dict(bundle='ab' * 20000)
        self.assertEqual(decode_large(canonical(record)), record)

    def test_reject_duplicate_noncanonical_and_oversized(self):
        for raw in (b'{"x":1,"x":2}', b'{"x":1}', b'x' * (LIMIT + 1)):
            with self.subTest(size=len(raw)):
                with self.assertRaises(ValueError):
                    decode_large(raw)


if __name__ == '__main__':
    unittest.main()
