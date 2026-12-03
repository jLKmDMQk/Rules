"""Tests for GeositeLoader."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from rules_builder.core.geosite import GeositeLoader


class TestGeositeLoader(unittest.TestCase):
    def test_categories_includes_and_cycle_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = Path(tmp)
            (data_dir / "root").write_text(
                "\n".join(
                    [
                        "# comment",
                        "include:child",
                        "example.com",
                        "full:api.example.com",
                        "domain:cn-only.com @cn",
                        "domain:cn-telemetry.com @cn @telemetry",
                        "domain:overseas.com @!cn",
                        "domain:overseas-note.com @!cn # overseas edge",
                        "keyword:secret",
                        "regexp:^foo.*$",
                    ]
                ),
                encoding="utf-8",
            )
            (data_dir / "child").write_text(
                "include:root\nchild.org\n",
                encoding="utf-8",
            )

            loader = GeositeLoader(data_dir)

            default_rules = set(loader.load("root"))
            self.assertIn("DOMAIN-SUFFIX,example.com", default_rules)
            self.assertIn("DOMAIN,api.example.com", default_rules)
            self.assertIn("DOMAIN-SUFFIX,cn-only.com", default_rules)
            self.assertIn("DOMAIN-SUFFIX,cn-telemetry.com", default_rules)
            self.assertIn("DOMAIN-SUFFIX,child.org", default_rules)
            self.assertIn("DOMAIN-KEYWORD,secret", default_rules)
            self.assertNotIn("DOMAIN-SUFFIX,overseas.com", default_rules)
            self.assertNotIn("DOMAIN-SUFFIX,overseas-note.com", default_rules)

            non_cn_rules = set(loader.load("root@!cn"))
            self.assertIn("DOMAIN-SUFFIX,overseas.com", non_cn_rules)
            self.assertIn("DOMAIN-SUFFIX,overseas-note.com", non_cn_rules)
            self.assertNotIn("DOMAIN-SUFFIX,cn-only.com", non_cn_rules)
            self.assertNotIn("DOMAIN-SUFFIX,cn-telemetry.com", non_cn_rules)

            all_rules = set(loader.load("root@all"))
            self.assertIn("DOMAIN-SUFFIX,cn-only.com", all_rules)
            self.assertIn("DOMAIN-SUFFIX,cn-telemetry.com", all_rules)
            self.assertIn("DOMAIN-SUFFIX,overseas.com", all_rules)
            self.assertIn("DOMAIN-SUFFIX,overseas-note.com", all_rules)


if __name__ == "__main__":
    unittest.main()
