"""Owned scratch volume lifecycle over a trusted privileged provisioning backend.

The backend must create a side-effect-free handle, provision a private mount
and retain its cleanup identity even when provisioning fails.
"""
from disk_scratch_authority import verify_mount

class DiskScratch:
    def __init__(self, backend, generation):
        self.backend = backend
        self.generation = generation
        self.handle = None
        self.state = "NEW"

    def open(self):
        if self.state != "NEW":
            raise ValueError("scratch already opened")
        self.handle = self.backend.create_handle(self.generation)
        self.state = "PROVISIONING"
        try:
            self.handle.mount()
            self.root = self.handle.root
            self.image_fd = self.handle.image_fd
            self.loop_fd = self.handle.loop_fd
            verify_mount(self.root, self.image_fd, self.loop_fd)
            self.state = "ACTIVE"
        except BaseException:
            self.state = "QUARANTINED"
            raise

    def close(self):
        if self.state == "CLOSED":
            return
        self.state = "QUARANTINED"
        if self.handle is not None:
            # Backend operations must be idempotent and verify ownership.
            self.handle.unmount()
            self.handle.dispose()
        self.state = "CLOSED"

class TrustedDiskScratchProvider:
    def __init__(self, trusted_backend):
        self.backend = trusted_backend

    def create(self, generation):
        if generation is None:
            raise ValueError("generation required")
        return DiskScratch(self.backend, generation)
