from __future__ import annotations

from pathlib import Path

import pytest
from django.conf import settings
from django.test import override_settings

from django_spec_agents.guides import InvalidGuideError, load_app_guides, load_guides


def _write(root: Path, directory: str, name: str) -> None:
    (root / directory).mkdir()
    (root / directory / "SKILL.md").write_text(f"---\nname: {name}\ndescription: d\n---\nb\n")


def test_load_guides_reads_each_directory_in_name_order(tmp_path: Path) -> None:
    _write(tmp_path, "zeta", "zeta")
    _write(tmp_path, "alpha", "alpha")

    assert [guide.name for guide in load_guides(tmp_path)] == ["alpha", "zeta"]


def test_a_missing_directory_holds_no_guides(tmp_path: Path) -> None:
    assert load_guides(tmp_path / "absent") == ()


def test_a_guide_named_other_than_its_directory_is_refused(tmp_path: Path) -> None:
    _write(tmp_path, "alpha", "beta")

    with pytest.raises(InvalidGuideError, match="named 'beta', not its directory"):
        load_guides(tmp_path)


def test_a_broken_guide_names_its_path(tmp_path: Path) -> None:
    (tmp_path / "alpha").mkdir()
    (tmp_path / "alpha" / "SKILL.md").write_text("no frontmatter\n")

    with pytest.raises(InvalidGuideError, match=r"alpha/SKILL\.md: A SKILL\.md starts"):
        load_guides(tmp_path)


def test_load_app_guides_reads_each_installed_apps_guides() -> None:
    with override_settings(INSTALLED_APPS=[*settings.INSTALLED_APPS, "tests.guides.guidesapp"]):
        guides = load_app_guides()

    assert [guide.name for guide in guides] == ["week-first"]
    assert guides[0].routes == ("agenda",)


def test_load_app_guides_follows_installed_apps_order() -> None:
    apps = [*settings.INSTALLED_APPS, "tests.guides.guidesapp", "tests.guides.orderapp"]
    with override_settings(INSTALLED_APPS=apps):
        guides = load_app_guides()

    assert [guide.name for guide in guides] == ["week-first", "agenda-first"]


def test_two_apps_shipping_one_guide_name_is_a_load_error() -> None:
    apps = [*settings.INSTALLED_APPS, "tests.guides.guidesapp", "tests.guides.clashapp"]
    with (
        override_settings(INSTALLED_APPS=apps),
        pytest.raises(InvalidGuideError, match="Two guides are named 'week-first'"),
    ):
        load_app_guides()


def test_apps_reads_only_the_named_apps_and_skips_a_broken_one() -> None:
    extra = ["tests.guides.brokenapp", "tests.guides.orderapp", "tests.guides.guidesapp"]
    with override_settings(INSTALLED_APPS=[*settings.INSTALLED_APPS, *extra]):
        with pytest.raises(InvalidGuideError, match="refuses 'allowed-tools'"):
            load_app_guides()
        guides = load_app_guides(apps=["guidesapp", "orderapp"])

    assert [guide.name for guide in guides] == ["agenda-first", "week-first"]


def test_an_unknown_app_label_raises() -> None:
    with pytest.raises(LookupError, match="nosuchapp"):
        load_app_guides(apps=["nosuchapp"])
