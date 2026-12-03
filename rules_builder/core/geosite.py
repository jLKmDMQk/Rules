"""Pure-function loader for v2fly/domain-list-community geosite files."""

from __future__ import annotations

import threading
from pathlib import Path


class GeositeLoader:
    """Load and expand geosite entries with thread-safe caching."""

    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir
        self._cache: dict[str, tuple[str, ...]] = {}
        self._lock = threading.Lock()

    def load(self, spec: str) -> tuple[str, ...]:
        """Expand a geosite spec (e.g. 'geolocation-cn', 'google@!cn', 'apple@all').

        Returns Surge-formatted rule lines (DOMAIN, DOMAIN-SUFFIX, DOMAIN-KEYWORD),
        matching the exact semantics of the legacy geosite.py script.
        """
        with self._lock:
            cached = self._cache.get(spec)
            if cached is not None:
                return cached

        parts = spec.split("@")
        root_name = parts[0]
        category = parts[-1]

        site_list: list[str] = []
        include_stack: list[str] = [root_name]
        visited: set[str] = set()

        while include_stack:
            filename = include_stack.pop()
            if filename in visited:
                continue
            visited.add(filename)

            file_path = self.data_dir / filename
            content = file_path.read_text(encoding="utf-8", errors="replace")
            for raw_line in content.split("\n"):
                line = raw_line.split("#", 1)[0].strip()
                if not line:
                    continue
                if line.startswith("include:"):
                    include_stack.append(line.split(":", 1)[1].split()[0])
                    continue
                if line.startswith("regexp:"):
                    continue

                tokens = line.split()
                site = tokens[0]
                attrs = {tok for tok in tokens[1:] if tok.startswith("@")}

                if category == "all":
                    pass
                elif category == "!cn":
                    if "@cn" in attrs:
                        continue
                else:
                    if "@!cn" in attrs:
                        continue
                if ":" in site:
                    if site.startswith("domain:"):
                        site = site.replace("domain:", "DOMAIN-SUFFIX,", 1)
                    elif site.startswith("full:"):
                        site = site.replace("full:", "DOMAIN,", 1)
                    elif site.startswith("keyword:"):
                        site = site.replace("keyword:", "DOMAIN-KEYWORD,", 1)
                    else:
                        continue
                else:
                    site = f"DOMAIN-SUFFIX,{site}"

                site_list.append(site)

        result = tuple(site_list)
        with self._lock:
            self._cache[spec] = result
        return result
