import sys
import unittest
from pathlib import Path

import mandate_chain
from mandate_chain import __version__

REPO_ROOT = Path(__file__).resolve().parents[1]


class TestPackaging(unittest.TestCase):
    def test_version_is_0_2_6(self):
        self.assertEqual(__version__, "0.2.6")

    @unittest.skipUnless(sys.version_info >= (3, 11), "tomllib requires Python 3.11+")
    def test_pyproject_dynamic_version_resolves(self):
        import tomllib

        with open(REPO_ROOT / "pyproject.toml", "rb") as fh:
            data = tomllib.load(fh)

        project = data["project"]
        self.assertNotIn("version", project)
        self.assertEqual(project["dynamic"], ["version"])
        attr = data["tool"]["setuptools"]["dynamic"]["version"]["attr"]
        self.assertEqual(attr, "mandate_chain.__version__")
        self.assertEqual(getattr(mandate_chain, attr.split(".")[1]), __version__)

        self.assertEqual(project["readme"], "README.md")
        self.assertEqual(project["requires-python"], ">=3.10")
        self.assertEqual(project["license"], "MIT")
        urls = project["urls"]
        self.assertEqual(
            urls["Homepage"], "https://github.com/MatanShahars/mandate-chain"
        )
        self.assertEqual(
            urls["Repository"], "https://github.com/MatanShahars/mandate-chain"
        )
        self.assertEqual(
            urls["Issues"], "https://github.com/MatanShahars/mandate-chain/issues"
        )
        classifiers = project["classifiers"]
        for prefix in (
            "Development Status ::",
            "Intended Audience ::",
            "Programming Language ::",
            "Topic ::",
        ):
            self.assertTrue(
                any(c.startswith(prefix) for c in classifiers),
                f"missing classifier prefix: {prefix}",
            )

    def test_importlib_metadata_matches_when_installed(self):
        import importlib.metadata

        try:
            installed = importlib.metadata.version("mandate-chain")
        except importlib.metadata.PackageNotFoundError:
            self.skipTest("mandate-chain is not installed")
        self.assertEqual(installed, __version__)


if __name__ == "__main__":
    unittest.main()
