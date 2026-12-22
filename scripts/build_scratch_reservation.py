"""Candidate disk scratch reservation. Mount provisioning remains external."""
SCRATCH = 768 * 1024**2
WORKSPACE = 256 * 1024**2
SEALED_INPUT = 480 * 1024**2

class ScratchReservation:
    """Hold the global charge until the caller confirms unmount and disposal."""
    def __init__(self, budget, generation):
        if generation is None:
            raise ValueError("generation required")
        self.generation = generation
        self.lease = budget.reserve(SCRATCH)
        try:
            self.lease.classify(generation, "ACTIVE")
        except BaseException:
            self.lease.close()
            raise

    def quarantine(self):
        self.lease.classify(self.generation, "QUARANTINED")

    def release_after_cleanup(self, *, unmounted, disposed):
        if unmounted is not True or disposed is not True:
            self.quarantine()
            raise ValueError("scratch cleanup incomplete")
        self.lease.close()
