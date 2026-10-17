import sqlite3

import pytest

from eyeball import room, store
from eyeball.errors import NotFound, PermissionDenied, ValidationError

OWNER = {"id": "owner", "name": "Owner", "kind": "owner"}
ANN = {"id": "dev-ann", "name": "Ann", "kind": "tester"}
BOB = {"id": "dev-bob", "name": "Bob", "kind": "tester"}
AUDIO = b"\x00\x00\x00\x18ftypM4A fake"


@pytest.fixture
def conn(tmp_path):
    db = tmp_path / "db.sqlite"
    store.init_db(db)
    c = store.connect(db)
    yield c
    c.close()


@pytest.fixture
def room_dir(tmp_path):
    return tmp_path / "room"


def voice(conn, room_dir, sender=ANN, **kw):
    args = dict(data=AUDIO, content_type="audio/mp4", duration_ms=1500, secret=False)
    args.update(kw)
    return room.post_voice(conn, room_dir, sender, **args)


def test_text_is_trimmed_and_limited(conn):
    assert room.post_text(conn, ANN, "  hi  ", False)["body"] == "hi"
    for bad in ("", "   \n"):
        with pytest.raises(ValidationError):
            room.post_text(conn, ANN, bad, False)
    assert room.post_text(conn, ANN, "x" * 4000, False)["id"]
    with pytest.raises(ValidationError):
        room.post_text(conn, ANN, "x" * 4001, False)


def test_voice_limits(conn, room_dir):
    with pytest.raises(ValidationError):
        voice(conn, room_dir, content_type="audio/wav")
    with pytest.raises(ValidationError):
        voice(conn, room_dir, data=b"")
    with pytest.raises(ValidationError):
        voice(conn, room_dir, data=b"x" * (room.MAX_VOICE_BYTES + 1))
    with pytest.raises(ValidationError):
        voice(conn, room_dir, duration_ms=room.MAX_VOICE_MS + 1)
    with pytest.raises(ValidationError):
        voice(conn, room_dir, duration_ms=0)
    assert voice(conn, room_dir, duration_ms=room.MAX_VOICE_MS)["audio"] is True
    assert voice(conn, room_dir, data=b"x" * room.MAX_VOICE_BYTES)["audio"] is True


def test_voice_file_is_private_and_named_by_row_id(conn, room_dir):
    msg = voice(conn, room_dir)
    path = room_dir / f"{msg['id']}.m4a"
    assert path.read_bytes() == AUDIO
    assert path.stat().st_mode & 0o777 == 0o600
    assert room_dir.stat().st_mode & 0o777 == 0o700
    assert room.audio_path(conn, room_dir, msg["id"]) == path


def test_failed_write_leaves_no_row(conn, tmp_path):
    blocker = tmp_path / "room"
    blocker.write_text("a file where the directory should be")
    with pytest.raises(OSError):
        voice(conn, blocker)
    assert room.list_messages(conn) == []


def test_failure_after_the_temp_write_cleans_up(conn, room_dir, monkeypatch):
    def boom(*_a):
        raise OSError("disk went away")

    monkeypatch.setattr(room.os, "replace", boom)
    with pytest.raises(OSError):
        voice(conn, room_dir)
    assert room.list_messages(conn) == []
    assert list(room_dir.iterdir()) == []  # no temp file, no .m4a


def test_a_planted_symlink_is_not_followed(tmp_path):
    target = tmp_path / "victim"
    link = tmp_path / "link"
    link.symlink_to(target)
    with pytest.raises(OSError):
        room._write_private(link, b"x")
    assert not target.exists()


def test_delete_by_sender_owner_but_not_another_tester(conn, room_dir):
    msg = voice(conn, room_dir, ANN)
    with pytest.raises(PermissionDenied):
        room.delete(conn, room_dir, msg["id"], BOB)
    gone = room.delete(conn, room_dir, msg["id"], ANN)
    assert gone["deleted"] is True and gone["body"] is None and gone["audio"] is False
    assert not (room_dir / f"{msg['id']}.m4a").exists()
    with pytest.raises(NotFound):
        room.audio_path(conn, room_dir, msg["id"])
    other = room.post_text(conn, BOB, "bob", False)
    assert room.delete(conn, room_dir, other["id"], OWNER)["deleted"] is True
    with pytest.raises(NotFound):
        room.delete(conn, room_dir, 999, OWNER)


def test_clear_removes_rows_and_files(conn, room_dir):
    voice(conn, room_dir)
    room.post_text(conn, ANN, "hi", False)
    room.mark_read(conn, "local", 2)
    room.clear(conn, room_dir)
    assert room.list_messages(conn) == []
    assert list(room_dir.glob("*.m4a")) == []
    again = room.post_text(conn, ANN, "again", False)
    assert again["id"] == 3  # ids are never reused
    assert room.cleared_through(conn) == 2
    assert room.unread(conn, "local", "owner") == 1


def test_clear_twice_keeps_the_highest_mark_and_moves_the_fingerprint(conn, room_dir):
    room.post_text(conn, ANN, "a", False)
    before = room.fingerprint(conn)
    room.clear(conn, room_dir)
    assert room.fingerprint(conn) != before
    assert room.cleared_through(conn) == 1
    room.clear(conn, room_dir)  # nothing left: the mark does not fall back
    assert room.cleared_through(conn) == 1


def test_a_fresh_room_was_never_cleared(conn):
    assert room.cleared_through(conn) == 0


def test_mark_read_is_clamped_to_what_exists(conn):
    m = room.post_text(conn, ANN, "a", False)
    room.mark_read(conn, "local", 10_000)
    assert room.post_text(conn, ANN, "b", False)["id"] > m["id"]
    assert room.unread(conn, "local", "owner") == 1


def test_unread_skips_own_and_deleted_and_respects_the_mark(conn, room_dir):
    a = room.post_text(conn, ANN, "one", False)
    room.post_text(conn, OWNER, "mine", False)
    b = room.post_text(conn, BOB, "two", False)
    c = room.post_text(conn, BOB, "three", False)
    assert room.unread(conn, "local", "owner") == 3
    room.delete(conn, room_dir, c["id"], BOB)
    assert room.unread(conn, "local", "owner") == 2
    room.mark_read(conn, "local", a["id"])
    assert room.unread(conn, "local", "owner") == 1
    room.mark_read(conn, "local", 0)  # never moves backwards
    assert room.unread(conn, "local", "owner") == 1
    room.mark_read(conn, "local", b["id"])
    assert room.unread(conn, "local", "owner") == 0
    assert room.unread(conn, "dev-ann", "dev-ann") == 2  # the owner's line and Bob's first; Bob's second is deleted


def test_owner_device_and_loopback_are_one_sender(conn):
    room.post_text(conn, OWNER, "from loopback", False)
    room.post_text(conn, {"id": "owner", "name": "Owner", "kind": "owner"}, "from a phone", False)
    msgs = room.list_messages(conn, viewer="owner")
    assert {m["sender"]["id"] for m in msgs} == {"owner"}
    assert all(m["mine"] for m in msgs)
    assert not any(m["mine"] for m in room.list_messages(conn, viewer="dev-ann"))


def test_list_after_and_limit(conn):
    ids = [room.post_text(conn, ANN, str(i), False)["id"] for i in range(5)]
    assert [m["id"] for m in room.list_messages(conn, after=ids[2])] == ids[3:]
    assert [m["id"] for m in room.list_messages(conn, limit=2)] == ids[3:]
    # after an id the oldest come first, so a client can page forward
    assert [m["id"] for m in room.list_messages(conn, after=ids[0], limit=2)] == ids[1:3]


def test_fingerprint_moves_on_post_and_delete(conn, room_dir):
    seen = [room.fingerprint(conn)]
    m = room.post_text(conn, ANN, "a", False)
    seen.append(room.fingerprint(conn))
    room.delete(conn, room_dir, m["id"], ANN)
    seen.append(room.fingerprint(conn))
    assert len(set(seen)) == 3
