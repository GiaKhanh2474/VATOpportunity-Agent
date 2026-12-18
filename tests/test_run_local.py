import re
import zipfile

import pytest

import run_local

PINS = dict(line.split("==") for line in (run_local.ROOT / "requirements.txt").read_text().split())


def _normal(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


@pytest.mark.parametrize("minor", [12, 13, 14, 15])
def test_bundle_holds_every_pinned_package(minor):
    wheels = run_local.bundled_wheels(minor=minor, platform="win_amd64")
    bundled = dict(wheel.name.split("-")[:2] for wheel in wheels)
    bundled = {_normal(name): version for name, version in bundled.items()}
    assert len(bundled) == len(wheels)
    assert {_normal(name): bundled.get(_normal(name)) for name in PINS} == {_normal(n): v for n, v in PINS.items()}


@pytest.mark.parametrize("minor, platform", [(11, "win_amd64"), (16, "win_amd64"), (15, "win32"), (15, "win_arm64"),
                                             (13, "linux_x86_64")])
def test_bundle_is_not_used_where_it_cannot_load(minor, platform):
    assert run_local.bundled_wheels(minor=minor, platform=platform) == []


def test_unpack_runs_once_and_recovers_from_an_interrupted_start(tmp_path):
    wheel = tmp_path / "demo-1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        archive.writestr("demo/__init__.py", "VALUE = 1\n")
    target = run_local.unpack([wheel], tmp_path / "runtime")
    module = target / "demo" / "__init__.py"
    assert module.read_text() == "VALUE = 1\n"

    module.write_text("kept")
    assert run_local.unpack([wheel], tmp_path / "runtime") == target
    assert module.read_text() == "kept"

    (target / "unpacked").unlink()
    run_local.unpack([wheel], tmp_path / "runtime")
    assert module.read_text() == "VALUE = 1\n"


def test_pages_load_nothing_from_the_internet():
    pages = (run_local.ROOT / "web" / "templates").glob("*.html")
    remote = [page.name for page in pages
              if re.search(r"<(?:script|link|img)[^>]+(?:src|href)=\"https?://", page.read_text(encoding="utf-8"))]
    assert remote == []
