from pathlib import Path


def test_inno_setup_keeps_user_data_outside_installation():
    script = Path("packaging/AlarmReview.iss").read_text(encoding="utf-8")
    assert 'DefaultDirName={autopf}\\{#MyAppName}' in script
    assert 'Name: "{localappdata}\\AlarmReview"' in script
    assert "{localappdata}\\AlarmReview" not in script.split("[UninstallDelete]", 1)[1]
    assert 'Name: "{autodesktop}\\AlarmReview"' in script
