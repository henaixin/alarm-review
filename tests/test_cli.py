from alarm_review.cli import main


def test_version(capsys):
    assert main(["--version"]) == 0
    assert "alarm-review" in capsys.readouterr().out


def test_doctor_reports_missing_config(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("CRIP_URL", raising=False)
    assert main(["--doctor", "--config", str(tmp_path / "missing.yaml")]) == 2
    assert "config=invalid" in capsys.readouterr().out
