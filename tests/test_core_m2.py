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


def test_batch_persists_threshold_snapshot(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    batch_id = store.create_batch(
        "阈值批次", positive_threshold=0.9, negative_threshold=0.4
    )

    batch = store.get_batch(batch_id)

    assert batch[0].positive_threshold == 0.9
    assert batch[0].negative_threshold == 0.4


def test_batch_threshold_snapshot_is_unchanged_when_items_are_added(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    batch_id = store.create_batch(
        "固定阈值批次", positive_threshold=0.9, negative_threshold=0.4
    )
    store.add_to_batch(batch_id, [AlarmRecord.from_crip({"data_id": "snapshot-1"})])

    batch = store.get_batch(batch_id)

    assert (batch[0].positive_threshold, batch[0].negative_threshold) == (0.9, 0.4)


def test_batch_add_excludes_duplicates_from_other_open_batches(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    alarm = AlarmRecord.from_crip({"data_id": "shared"})
    first = store.create_batch("第一批")
    second = store.create_batch("第二批")

    first_result = store.add_to_batch_with_summary(first, [alarm])
    second_result = store.add_to_batch_with_summary(second, [alarm, alarm])

    assert first_result["added_count"] == 1
    assert second_result["added_count"] == 0
    assert second_result["excluded_count"] == 1
    assert second_result["excluded"][0]["reason"] == "active_batch"
    assert store.get_batch(second)[1] == []


def test_batch_add_allows_alarm_after_previous_batch_completed(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    alarm = AlarmRecord.from_crip({"data_id": "reusable"})
    first = store.create_batch("已完成批次")
    store.add_to_batch(first, [alarm])
    store.claim_next_batch_item()
    store.complete_batch_item(first, alarm.alarm_id, "completed")

    second = store.create_batch("新批次")
    result = store.add_to_batch_with_summary(second, [alarm])

    assert result["added_count"] == 1
    assert result["excluded_count"] == 0
    assert store.get_batch(second)[1] == [alarm.alarm_id]


def test_batch_excludes_alarm_in_running_and_cancelling_batches(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    alarm = AlarmRecord.from_crip({"data_id": "in-flight"})
    first = store.create_batch("执行中批次")
    store.add_to_batch(first, [alarm])
    store.claim_next_batch_item()

    running_batch = store.create_batch("运行中冲突批次")
    running_result = store.add_to_batch_with_summary(running_batch, [alarm])
    assert running_result["excluded"][0]["reason"] == "active_batch"

    store.cancel_batch(first)
    cancelling_batch = store.create_batch("取消中冲突批次")
    cancelling_result = store.add_to_batch_with_summary(cancelling_batch, [alarm])
    assert cancelling_result["excluded"][0]["reason"] == "active_batch"


def test_batch_can_persist_candidates_near_ten_thousand(tmp_path):
    store = LocalStore(tmp_path / "review.sqlite3")
    alarms = [AlarmRecord.from_crip({"data_id": f"bulk-{index}"}) for index in range(9_999)]

    result = store.create_batch_from_alarms(
        "近万条批次", alarms, filters={"alert_type": "bulk"}, matched_count=9_999
    )

    assert result["matched_count"] == 9_999
    assert result["added_count"] == 9_999
    assert store.get_batch(result["batch_id"])[0].item_count == 9_999
