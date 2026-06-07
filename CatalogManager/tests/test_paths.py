from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from CatalogManager.gui import default_production_dir


class RuntimePathTests(unittest.TestCase):
    def test_prefers_sibling_audio_deploy_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            manager_dir = root / "AudioBoxCatalogManager"
            production_dir = root / "AudioDeployTool"
            manager_dir.mkdir()
            production_dir.mkdir()
            (production_dir / "packages.csv").write_text(
                "filename,name,category\n", encoding="utf-8"
            )

            self.assertEqual(
                default_production_dir(manager_dir),
                production_dir,
            )


if __name__ == "__main__":
    unittest.main()
