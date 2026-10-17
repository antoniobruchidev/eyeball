"""The room: one chat between the owner and the allowed devices.

Text and voice notes, kept in the repo's own database and `.eyeball/room/`.
A message is sent as "owner" (loopback and the owner's own devices are the
one sender) or as a device id, so a tester can delete only what it said.
Nothing here knows about HTTP: the routes build the sender from the request.
"""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from typing import Any

from .errors import NotFound, PermissionDenied, ValidationError
from .store import _now, _writing

MAX_TEXT = 4000
MAX_VOICE_MS = 120_000
MAX_VOICE_BYTES = 4 * 1024 * 1024
AUDIO_TYPES = {"audio/mp4", "audio/m4a", "audio/x-m4a", "audio/aac"}

# Only store.py imports sqlite3 (a test pins it), so rows and connections
# are duck-typed here.
Conn = Any

OWNER_ID = "owner"


def _message(row: Conn, viewer: str | None = None) -> dict:
    deleted = row["deleted_at"] is not None
    return {
        "id": row["id"],
        "created_at": row["created_at"],
        "sender": {
            "id": row["sender"],
            "name": row["sender_name"],
            "kind": row["sender_kind"],
        },
        "mine": viewer is not None and row["sender"] == viewer,
        "body": None if deleted else row["body"],
        "audio": bool(row["audio"]) and not deleted,
        "duration_ms": None if deleted else row["duration_ms"],
        "secret": bool(row["secret"]),
        "deleted": deleted,
    }


def _get(conn: Conn, message_id: int) -> Conn:
    row = conn.execute("SELECT * FROM room_messages WHERE id = ?", (message_id,)).fetchone()
    if row is None:
        raise NotFound(f"no message {message_id}")
    return row


def post_text(conn: Conn, sender: dict, body: str, secret: bool) -> dict:
    text = body.strip() if isinstance(body, str) else ""
    if not text:
        raise ValidationError("a message cannot be empty")
    if len(text) > MAX_TEXT:
        raise ValidationError(f"a message is at most {MAX_TEXT:,} characters")
    cur = conn.execute(
        "INSERT INTO room_messages (created_at, sender, sender_name, sender_kind, body, secret) "
        "VALUES (?,?,?,?,?,?)",
        (_now(), sender["id"], sender["name"], sender["kind"], text, int(bool(secret))),
    )
    conn.commit()
    return _message(_get(conn, cur.lastrowid), sender["id"])


def _write_private(path: Path, data: bytes) -> None:
    # 0600 from the first byte, like the token files: a voice note is
    # someone's voice, so it is never briefly world-readable. O_EXCL and
    # O_NOFOLLOW so a planted symlink in the room directory is never followed.
    fd = os.open(
        path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600
    )
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def post_voice(
    conn: Conn,
    room_dir: Path,
    sender: dict,
    data: bytes,
    content_type: str,
    duration_ms: int,
    secret: bool,
) -> dict:
    media = (content_type or "").split(";")[0].strip().lower()
    if media not in AUDIO_TYPES:
        raise ValidationError("voice notes are AAC in an .m4a file (audio/mp4)")
    if not data:
        raise ValidationError("the recording is empty")
    if len(data) > MAX_VOICE_BYTES:
        raise ValidationError("a voice note is at most 4 MiB")
    if not isinstance(duration_ms, int) or duration_ms <= 0:
        raise ValidationError("duration_ms must be a positive number")
    if duration_ms > MAX_VOICE_MS:
        raise ValidationError("a voice note is at most two minutes")
    room_dir.mkdir(mode=0o700, exist_ok=True)
    os.chmod(room_dir, 0o700)
    # The row id names the file, but the 4 MiB write must not run inside the
    # write lock: write a private temp file first, then insert the row and
    # rename it into place. Any failure rolls the row back and removes both.
    temp = room_dir / f".{secrets.token_hex(8)}.tmp"
    final = None
    try:
        _write_private(temp, data)
        with _writing(conn):
            cur = conn.execute(
                "INSERT INTO room_messages "
                "(created_at, sender, sender_name, sender_kind, duration_ms, secret) "
                "VALUES (?,?,?,?,?,?)",
                (_now(), sender["id"], sender["name"], sender["kind"], duration_ms, int(bool(secret))),
            )
            message_id = cur.lastrowid
            final = room_dir / f"{message_id}.m4a"
            os.replace(temp, final)
            conn.execute("UPDATE room_messages SET audio = ? WHERE id = ?", (final.name, message_id))
    except BaseException:
        temp.unlink(missing_ok=True)
        if final is not None:
            final.unlink(missing_ok=True)
        raise
    return _message(_get(conn, message_id), sender["id"])


def list_messages(
    conn: Conn, after: int = 0, limit: int = 200, viewer: str | None = None
) -> list[dict]:
    """Oldest first. From the start (after=0) the newest `limit`; after an id,
    the oldest `limit` following it, so a client can page forward."""
    if after > 0:
        rows = conn.execute(
            "SELECT * FROM room_messages WHERE id > ? ORDER BY id LIMIT ?", (after, limit)
        ).fetchall()
    else:
        rows = list(reversed(conn.execute(
            "SELECT * FROM room_messages ORDER BY id DESC LIMIT ?", (limit,)
        ).fetchall()))
    return [_message(r, viewer) for r in rows]


def audio_path(conn: Conn, room_dir: Path, message_id: int) -> Path:
    row = _get(conn, message_id)
    if row["deleted_at"] is not None or not row["audio"]:
        raise NotFound(f"no voice note {message_id}")
    path = room_dir / row["audio"]
    if not path.is_file():
        raise NotFound(f"no voice note {message_id}")
    return path


def delete(conn: Conn, room_dir: Path, message_id: int, by: dict) -> dict:
    row = _get(conn, message_id)
    if by["id"] != row["sender"] and by["kind"] != "owner":
        raise PermissionDenied("you can only delete your own messages")
    if row["deleted_at"] is None:
        conn.execute(
            "UPDATE room_messages SET deleted_at = ?, body = NULL, audio = NULL, "
            "duration_ms = NULL WHERE id = ?",
            (_now(), message_id),
        )
        conn.commit()
        if row["audio"]:
            (room_dir / row["audio"]).unlink(missing_ok=True)
    return _message(_get(conn, message_id), by["id"])


def clear(conn: Conn, room_dir: Path) -> None:
    # Ids are never reused (AUTOINCREMENT), so read marks stay valid and are
    # kept. Clients learn of the clear from cleared_through and drop what
    # they cached at or below it.
    with _writing(conn):
        top = conn.execute(
            "SELECT coalesce((SELECT seq FROM sqlite_sequence WHERE name = 'room_messages'), 0) AS n"
        ).fetchone()["n"]
        conn.execute("DELETE FROM room_messages")
        conn.execute(
            "INSERT INTO room_meta (key, value) VALUES ('cleared_through', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = max(value, excluded.value)",
            (top,),
        )
    if room_dir.is_dir():
        for pattern in ("*.m4a", ".*.tmp"):
            for path in room_dir.glob(pattern):
                path.unlink(missing_ok=True)


def cleared_through(conn: Conn) -> int:
    row = conn.execute("SELECT value FROM room_meta WHERE key = 'cleared_through'").fetchone()
    return row["value"] if row else 0


def unread(conn: Conn, reader: str, sender_id: str | None = None) -> int:
    """Other people's undeleted messages after this reader's mark.

    `sender_id` is who the reader speaks as: an owner device reads under its
    device id but writes as "owner", so the two differ. Defaults to the reader."""
    mine = sender_id if sender_id is not None else reader
    row = conn.execute(
        "SELECT count(*) AS n FROM room_messages WHERE deleted_at IS NULL AND sender != ? "
        "AND id > coalesce((SELECT last_read_id FROM room_reads WHERE reader = ?), 0)",
        (mine, reader),
    ).fetchone()
    return row["n"]


def mark_read(conn: Conn, reader: str, last_id: int) -> None:
    # Clamped to what exists, so a client cannot mark messages not yet sent.
    top = conn.execute("SELECT coalesce(max(id), 0) AS n FROM room_messages").fetchone()["n"]
    last_id = min(last_id, top)
    conn.execute(
        "INSERT INTO room_reads (reader, last_read_id) VALUES (?, ?) "
        "ON CONFLICT(reader) DO UPDATE SET last_read_id = max(last_read_id, excluded.last_read_id)",
        (reader, last_id),
    )
    conn.commit()


def fingerprint(conn: Conn) -> str:
    row = conn.execute(
        "SELECT count(*) AS n, coalesce(max(id), 0) AS m, count(deleted_at) AS d FROM room_messages"
    ).fetchone()
    return f"{row['n']}:{row['m']}:{row['d']}:{cleared_through(conn)}"
