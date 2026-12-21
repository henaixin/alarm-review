from alarm_review.cli import main


def test_version(capsys):
    assert main(["--version"]) == 0
    assert "alarm-review" in capsys.readouterr().out


def test_doctor_reports_missing_config(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("CRIP_URL", raising=False)
    assert main(["--doctor", "--config", str(tmp_path / "missing.yaml")]) == 2
    assert "config=invalid" in capsys.readouterr().out


def test_init_config_creates_template(tmp_path, capsys):
    path = tmp_path / "config.yaml"
    assert main(["--init-config", "--config", str(path)]) == 0
    template = path.read_text(encoding="utf-8")
    assert "CRIP_PASSWD" in template
    assert "providers:" in template
    assert 'api_key_env: "TYPESAFE_API_KEY"' in template
    assert "ai:\n  api_key_env:" not in template
    assert "config=created" in capsys.readouterr().out


def test_init_config_does_not_overwrite(tmp_path, capsys):
    path = tmp_path / "config.yaml"
    path.write_text("existing", encoding="utf-8")
    assert main(["--init-config", "--config", str(path)]) == 2
    assert path.read_text(encoding="utf-8") == "existing"


def test_doctor_network_check_is_optional(tmp_path, monkeypatch, capsys):
    config = tmp_path / "config.yaml"
    config.write_text(
        "platform:\n  base_url: http://127.0.0.1:1\n  username: admin\n  password: secret\n",
        encoding="utf-8",
    )
    assert main(["--doctor", "--check-network", "--config", str(config)]) == 3
    output = capsys.readouterr().out
    assert "crip_network=unreachable" in output
    assert "secret" not in output


def test_doctor_uses_default_local_config(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    config = tmp_path / "AlarmReview" / "config.yaml"
    config.parent.mkdir()
    config.write_text(
        "platform:\n  base_url: http://crip.test\n  username: admin\n  password: secret\n",
        encoding="utf-8",
    )
    assert main(["--doctor"]) == 0
    assert "credentials=present" in capsys.readouterr().out
