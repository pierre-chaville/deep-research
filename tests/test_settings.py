import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from gene_research import cli, database
from gene_research.api import app


class RenamedSettingsTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        clean = {name: value for name, value in os.environ.items() if name[:5] != "RETT_"}
        for patcher in (
            patch.object(database, "ROOT", self.root),
            patch.dict(os.environ, clean, clear=True),
        ):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_new_names_are_accepted(self):
        (self.root / ".env").write_text("GENE_RESEARCH_HTTP_MODE=replay\n", encoding="utf-8")
        database.reject_renamed_settings()

    def test_old_name_in_env_file_is_reported_without_its_value(self):
        (self.root / ".env").write_text("RETT_HTTP_MODE=synthetic-value\n", encoding="utf-8")
        with self.assertRaises(ValueError) as raised:
            database.reject_renamed_settings()
        self.assertIn("RETT_HTTP_MODE -> GENE_RESEARCH_HTTP_MODE", str(raised.exception))
        self.assertNotIn("synthetic-value", str(raised.exception))

    def test_command_line_and_api_refuse_to_start_with_an_old_name(self):
        with patch.dict(os.environ, {"RETT_WEB_MAX_COST_USD": "1"}):
            with self.assertRaisesRegex(SystemExit, "GENE_RESEARCH_WEB_MAX_COST_USD"):
                cli.main(["research", "status"])
            with (
                self.assertRaisesRegex(ValueError, "GENE_RESEARCH_WEB_MAX_COST_USD"),
                TestClient(app),
            ):
                pass


if __name__ == "__main__":
    unittest.main()
