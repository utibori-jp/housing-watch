"""The searches file on the data volume, and the only code that writes it.

A plain YAML file rather than SQLite: the volume is Longhorn RWX, which is NFS
underneath, and SQLite locking over NFS cannot be trusted. One writer (the MCP
server, one replica) and an atomic rename keep the daily job's single read
consistent.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, replace
from datetime import datetime, timezone
from pathlib import Path

import yaml

from .config import Search, parse_searches, validate_id, validate_url

MAX_PAGES_LIMIT = 50


class SearchStore:
    def __init__(self, directory: Path):
        self.dir = Path(directory)
        self.path = self.dir / "searches.yaml"
        self.log = self.dir / "changes.jsonl"

    def list(self) -> list[Search]:
        if not self.path.exists():
            return []
        return parse_searches(yaml.safe_load(self.path.read_text(encoding="utf-8")))

    def _save(self, searches: list[Search], action: str, search: Search) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        doc = {"searches": [asdict(s) for s in searches]}
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False), encoding="utf-8")
        os.replace(tmp, self.path)
        entry = {"at": datetime.now(timezone.utc).isoformat(), "action": action, **asdict(search)}
        with self.log.open("a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def add(self, id: str, name: str, url: str, max_pages: int = 20, source: str = "suumo") -> Search:
        validate_id(id)
        validate_url(source, url)
        if not 1 <= max_pages <= MAX_PAGES_LIMIT:
            raise ValueError(f"max_pages must be between 1 and {MAX_PAGES_LIMIT}")
        current = self.list()
        if any(s.id == id for s in current):
            raise ValueError(f"search id already exists: {id}")
        s = Search(id=id, name=name, url=url, source=source, max_pages=max_pages)
        self._save(current + [s], "add", s)
        return s

    def set_enabled(self, id: str, enabled: bool) -> Search:
        current = self.list()
        for i, s in enumerate(current):
            if s.id == id:
                current[i] = replace(s, enabled=enabled)
                self._save(current, "enable" if enabled else "disable", current[i])
                return current[i]
        raise KeyError(id)
