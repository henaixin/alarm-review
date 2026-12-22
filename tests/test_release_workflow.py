from pathlib import Path


def test_release_workflow_only_publishes_zip_and_checksums():
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    assert "installer-output" not in workflow
    assert "AlarmReview-${{ github.ref_name }}-win32.zip" in workflow
    assert "SHA256SUMS.txt" in workflow
    assert "runs-on: [self-hosted, Windows, X64]" in workflow


def test_ci_windows_smoke_uses_the_configured_runner():
    workflow = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "runs-on: [self-hosted, Windows, X64]" in workflow
