from pathlib import Path

ROOT = Path(__file__).parents[1]


def test_packaging_inputs_exist():
    assert (ROOT / "config.example.yaml").is_file()
    assert (ROOT / "mcp_entry.py").is_file()
    assert (ROOT / "packaging" / "AlarmReview.spec").is_file()
    assert (ROOT / "packaging" / "build_windows.ps1").is_file()
    assert (ROOT / "docs" / "mcp-config.example.json").is_file()


def test_spec_includes_user_facing_assets():
    spec = (ROOT / "packaging" / "AlarmReview.spec").read_text(encoding="utf-8")
    assert '"client/static"' in spec
    assert '"docs"' in spec
    assert '"config.example.yaml"' in spec
    assert "exclude_binaries=True" in spec
