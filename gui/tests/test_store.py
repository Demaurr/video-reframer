from video_reframer_gui.store import Store


def test_settings_recent_files_and_history(tmp_path):
    store = Store(tmp_path / "db.sqlite")
    assert store.get_setting("theme") is None
    store.set_setting("theme", "dark")
    store.set_setting("theme", "light")
    assert store.get_setting("theme") == "light"

    for index in range(20):
        store.add_recent_file(f"/v/{index}.mp4")
    store.add_recent_file("/v/5.mp4")
    recent = store.recent_files()
    assert len(recent) == 15 and recent[0] == "/v/5.mp4"

    store.record_export("/in.mp4", "/out.mp4", "done", "", 1.5)
    store.record_export("/in.mp4", "/bad.mp4", "failed", "boom")
    history = store.export_history()
    assert [r.status for r in history] == ["failed", "done"]
    store.clear_export_history()
    assert store.export_history() == []
    store.close()


def test_reopening_keeps_data(tmp_path):
    path = tmp_path / "db.sqlite"
    first = Store(path)
    first.set_setting("k", "v")
    first.close()
    second = Store(path)
    assert second.get_setting("k") == "v"
    second.close()
