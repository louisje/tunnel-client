import unittest
from build_scratch_reservation import SCRATCH, ScratchReservation
from toolchain_storage import Budget

class ScratchReservationTest(unittest.TestCase):
    def test_quarantine_retains_capacity(self):
        budget = Budget(SCRATCH)
        generation = object()
        reservation = ScratchReservation(budget, generation)
        with self.assertRaises(ValueError):
            reservation.release_after_cleanup(unmounted=False, disposed=False)
        self.assertEqual(budget.used, SCRATCH)
        with self.assertRaises(ValueError):
            ScratchReservation(budget, object())
        reservation.lease.classify(generation, "RETIRED")
        reservation.release_after_cleanup(unmounted=True, disposed=True)
        self.assertEqual(budget.used, 0)

    def test_generation_fencing(self):
        budget = Budget(SCRATCH)
        reservation = ScratchReservation(budget, object())
        with self.assertRaises(ValueError):
            reservation.lease.classify(object(), "QUARANTINED")
        reservation.release_after_cleanup(unmounted=True, disposed=True)
