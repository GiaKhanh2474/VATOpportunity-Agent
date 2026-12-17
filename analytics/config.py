"""Load frozen metric configuration and the public taxonomy."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = ROOT / "config"
DATA_DIR = ROOT / "data"
DEFAULT_DATASET = DATA_DIR / "synthetic_vat_invoices.csv"
SYNTHETIC_BANNER = "SYNTHETIC DATA — DEMONSTRATION ONLY"


@lru_cache(maxsize=None)
def load_config(path: str | None = None) -> dict:
    with open(path or CONFIG_DIR / "metrics.yaml", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


@lru_cache(maxsize=None)
def load_taxonomy(path: str | None = None) -> dict:
    with open(path or CONFIG_DIR / "taxonomy.yaml", encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def region_label(code: str) -> str:
    return load_taxonomy()["regions"].get(code, code)


def category_label(code: str) -> str:
    cat = load_taxonomy()["categories"].get(code)
    return f"Category {code} – {cat['name']}" if cat else code
