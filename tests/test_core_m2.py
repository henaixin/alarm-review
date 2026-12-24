from alarm_review.domain import AlarmRecord, stable_alarm_id
from alarm_review.storage import LocalStore


def test_stable_id_prefers_data_id():
    assert stable_alarm_id({"id": 7, "alert_id": 3, "data_id": 9}) == "9"


def test_alarm_normalization():
    alarm = AlarmRecord.from_crip({
        "id": 7, "data_id": 9, "camera_uuid": "cam", "camera_name": "大厅",
        "algorithms": ["烟火"], "analysis_job_id": 2, "analysis_job_name": "任务",
        "url": "/image.jpg",
    })
    assert alarm.alarm_id == "9"
    assert alarm.algorithm_name == "烟火"
    assert alarm.task_id == "2"


def test_batch_persists_selected_alarms(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    alarm = AlarmRecord.from_crip({"id": 7, "data_id": 9})
    batch_id = store.create_batch("第一批")
    assert store.add_to_batch(batch_id, [alarm, alarm]) == 1
    batch = store.get_batch(batch_id)
    assert batch is not None
    assert batch[0].item_count == 1
    assert batch[1] == ["9"]
