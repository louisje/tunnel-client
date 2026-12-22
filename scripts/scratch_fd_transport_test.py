import os
import socket
import tempfile
import unittest
from scratch_fd_transport import receive_directory, send_directory

class DescriptorTransportTest(unittest.TestCase):
    def test_transfer_and_generation_rejection(self):
        with tempfile.TemporaryDirectory() as path:
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
            try:
                a, b = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                with a, b:
                    send_directory(a, fd, b"a" * 32)
                    received = receive_directory(b, b"a" * 32, os.getuid())
                    self.assertEqual(os.fstat(received).st_ino, os.fstat(fd).st_ino)
                    os.close(received)
                    send_directory(a, fd, b"a" * 32)
                    with self.assertRaises(ValueError):
                        receive_directory(b, b"b" * 32, os.getuid())
            finally:
                os.close(fd)
