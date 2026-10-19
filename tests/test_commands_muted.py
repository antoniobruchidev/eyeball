from eyeball import store


def _conn(tmp_path):
    db = tmp_path / "db.sqlite"
    store.init_db(db)
    return store.connect(db)


def test_mute_is_idempotent_and_keeps_since(tmp_path):
    conn = _conn(tmp_path)
    first = store.mute_program(conn, "git")
    conn.execute("UPDATE muted_programs SET since = 'earlier', skipped = 4")
    conn.commit()
    again = store.mute_program(conn, "git")
    assert again == {"program": "git", "since": "earlier", "skipped": 4}
    assert first["skipped"] == 0
    assert store.muted_set(conn) == {"git"}
    store.unmute_program(conn, "git")
    store.unmute_program(conn, "git")
    assert store.list_muted(conn) == []
    conn.close()


def test_note_skipped_counts_per_program(tmp_path):
    conn = _conn(tmp_path)
    store.mute_program(conn, "git")
    store.mute_program(conn, "./Run Me")
    store.note_skipped(conn, ["git", "git", "./Run Me", "ls"])
    store.note_skipped(conn, [])
    rows = {r["program"]: r["skipped"] for r in store.list_muted(conn)}
    assert rows == {"git": 2, "./Run Me": 1}  # "ls" is not muted: no row made
    conn.close()
