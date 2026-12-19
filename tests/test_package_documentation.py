from pathlib import Path

import pytest

from build import validate_documentation
from cinecircuit_plugins.catalog import factories


def test_every_official_plugin_has_current_documentation():
    plugins = list(factories())
    assert plugins
    for directory, factory in plugins:
        validate_documentation(directory, factory.manifest.version)


def test_official_about_pages_use_the_common_structure():
    required = ["支持功能", "使用方法", "注意事项", "开发者与项目"]
    for directory, _ in factories():
        readme = (directory / "README.md").read_text(encoding="utf-8-sig")
        headings = [line[3:] for line in readme.splitlines() if line.startswith("## ")]
        assert [heading for heading in headings if heading in required] == required, directory.name
        assert headings[-1] == required[-1], directory.name
        assert "更新记录" not in headings, directory.name


def test_documentation_rejects_stale_or_empty_release_notes(tmp_path: Path):
    (tmp_path / "README.md").write_text("# About\n", encoding="utf-8")
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("## v1.0.0\n\n- Update\n", encoding="utf-8")
    with pytest.raises(ValueError, match="must begin with v1.0.1"):
        validate_documentation(tmp_path, "1.0.1")
    changelog.write_text("## v1.0.1\n\n## v1.0.0\n\n- Update\n", encoding="utf-8")
    with pytest.raises(ValueError, match="has no release notes"):
        validate_documentation(tmp_path, "1.0.1")


def test_formal_release_requires_valid_changelog_date(tmp_path: Path):
    (tmp_path / "README.md").write_text("# About\n", encoding="utf-8")
    changelog = tmp_path / "CHANGELOG.md"
    changelog.write_text("## v1.0.1\n\n- Update\n", encoding="utf-8")
    validate_documentation(tmp_path, "1.0.1")
    with pytest.raises(ValueError, match="requires a publication date"):
        validate_documentation(tmp_path, "1.0.1", formal_release=True)
    changelog.write_text("## v1.0.1 - 2026-02-30\n\n- Update\n", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid publication date"):
        validate_documentation(tmp_path, "1.0.1", formal_release=True)
    changelog.write_text("## v1.0.1 - 2026-12-19\n\n- Update\n", encoding="utf-8")
    validate_documentation(tmp_path, "1.0.1", formal_release=True)
