"""Check the isolated L7 deployment inventory without installing a service."""
import ast
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from authority_deployment import FILES, stage

ROOT = Path(__file__).resolve().parent


class AuthorityDeploymentTests(unittest.TestCase):
    def test_local_import_closure(self):
        inventory = set(FILES)
        for name in FILES:
            tree = ast.parse((ROOT / name).read_text())
            for node in ast.walk(tree):
                modules = ([node.module] if isinstance(node, ast.ImportFrom) else
                           [a.name for a in node.names] if isinstance(node, ast.Import) else [])
                for module in modules:
                    if module and "." not in module and (ROOT / (module + ".py")).is_file():
                        with self.subTest(source=name, dependency=module):
                            self.assertIn(module + ".py", inventory)

    def test_isolated_deployment_imports(self):
        with tempfile.TemporaryDirectory() as tmp:
            destination = Path(tmp) / "deployment"
            stage(ROOT, destination)
            program = ("import sys; sys.path.insert(0, sys.argv[1]); "
                       "import authority_service, authority_witness_service, authority_dr_service, "
                       "authority_anchor_custody, authority_ssh_custody")
            subprocess.run([sys.executable, "-I", "-B", "-c", program, str(destination)],
                           check=True)
            self.assertEqual({p.name for p in destination.iterdir()}, set(FILES))


if __name__ == "__main__":
    unittest.main()
