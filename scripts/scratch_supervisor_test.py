import os
import socket
import tempfile
import threading
import unittest

from scratch_supervisor import ConnectedProvider


class SupervisorContractTest(unittest.TestCase):
    def test_generation_and_transfer(self):
        generation, nonce = object(), bytes(range(32))
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with tempfile.TemporaryDirectory() as directory:
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            provider = ConnectedProvider(os.getuid(), generation, nonce, child.detach(), fd)
            with self.assertRaises(ValueError):
                provider.create(object())
            scratch = provider.create(generation)
            with self.assertRaises(ValueError):
                provider.create(generation)
            scratch.open()
            received = []

            def supervisor():
                with parent:
                    received.append(parent.recv(32))
                    parent.sendall(b"TRANSFERRED" + nonce)

            thread = threading.Thread(target=supervisor)
            thread.start()
            scratch.close()
            thread.join()
            scratch.close()
            self.assertEqual(received, [nonce])
            self.assertEqual(scratch.state, "TRANSFERRED")
            with self.assertRaises(OSError):
                os.fstat(fd)

    def test_unconfirmed_transfer_is_quarantined(self):
        parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        with tempfile.TemporaryDirectory() as directory:
            fd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY)
            scratch = ConnectedProvider(os.getuid(), 1, bytes(32), child.detach(), fd).create(1)
            scratch.open()
            def reject():
                with parent:
                    parent.recv(32)
                    parent.sendall(b"DENIED")
            thread = threading.Thread(target=reject)
            thread.start()
            with self.assertRaises(RuntimeError):
                scratch.close()
            thread.join()
            scratch.conn.close()
            self.assertEqual(scratch.state, "QUARANTINED")


if __name__ == "__main__":
    unittest.main()
