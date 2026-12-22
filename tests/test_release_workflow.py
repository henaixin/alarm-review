from pathlib import Path

import yaml


def test_release_workflow_only_publishes_zip_and_checksums():
    workflow = Path(".github/workflows/release.yml").read_text(encoding="utf-8")
    settings = yaml.safe_load(workflow)
    assert "installer-output" not in workflow
    assert "AlarmReview-${{ github.ref_name }}-win32.zip" in workflow
    assert "SHA256SUMS.txt" in workflow
    assert settings["jobs"]["windows-x86-package"]["runs-on"] == ["self-hosted", "Windows", "X64"]


def test_ci_windows_smoke_uses_github_hosted_runner():
    workflow = Path(".github/workflows/ci.yml").read_text(encoding="utf-8")
    settings = yaml.safe_load(workflow)
    assert settings["jobs"]["windows-x86"]["runs-on"] == "windows-2022"
