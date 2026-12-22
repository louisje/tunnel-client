"""Pure validation fixtures; privileged CAS is exercised by the two-host drill."""
import base64
import unittest

from authority_ssh_custody import normalize, render


def sshkey(byte):
    raw = bytes.fromhex('0000000b') + b'ssh-ed25519' + bytes.fromhex('00000020') + bytes([byte]) * 32
    return 'ssh-ed25519 ' + base64.b64encode(raw).decode()


class SSHCustodyTest(unittest.TestCase):
    def test_normalization_and_restricted_commands(self):
        self.assertEqual(normalize(sshkey(1) + ' comment'), sshkey(1))
        state = dict(keys=dict(witness=sshkey(1), recovery=sshkey(2)), retired=[],
                     commands=dict(witness='/usr/bin/python3 -I -B /opt/w.py /etc/w',
                                   recovery='/usr/bin/python3 -I -B /opt/r.py /etc/r'))
        self.assertIn(b'restrict,command=', render(state))
        state['commands']['witness'] += '; id'
        with self.assertRaises(ValueError):
            render(state)

    def test_reject_invalid_key_and_history_overflow(self):
        for key in ('ssh-rsa AAAA', 'ssh-ed25519 !!!', 'ssh-ed25519 AAAA'):
            with self.assertRaises(ValueError):
                normalize(key)
        state = dict(keys=dict(witness=sshkey(1), recovery=sshkey(2)), retired=[sshkey(3)] * 100,
                     commands=dict(witness='/usr/bin/python3 -I -B /opt/w.py /etc/w',
                                   recovery='/usr/bin/python3 -I -B /opt/r.py /etc/r'))
        with self.assertRaises(ValueError):
            render(state)


if __name__ == '__main__':
    unittest.main()
