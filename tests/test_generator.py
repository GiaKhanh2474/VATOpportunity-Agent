"""The synthetic dataset must regenerate byte-identically from its seed."""
import json

from data.generator import main


def test_generator_is_reproducible(tmp_path):
    a = main(["--seed", "42", "--out", str(tmp_path / "a")])
    b = main(["--seed", "42", "--out", str(tmp_path / "b")])
    assert a["sha256"] == b["sha256"] and a["rows"] > 20000
    truth = json.loads((tmp_path / "a" / "truth_manifest.json").read_text())
    assert len(truth["cases"]) >= 20
    assert {c["signal_type"] for c in truth["cases"]} == {"emerging", "untapped", "seasonal", "blue_ocean"}
    assert any(not c["expected"] for c in truth["cases"])


def test_committed_dataset_matches_manifest():
    from pathlib import Path
    from data.generator import sha256_file
    root = Path(__file__).resolve().parent.parent / "data"
    manifest = json.loads((root / "dataset_manifest.json").read_text())
    assert sha256_file(root / manifest["dataset"]) == manifest["sha256"]
