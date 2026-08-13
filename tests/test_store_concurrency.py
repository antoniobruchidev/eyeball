"""Two OS processes share one SQLite file, so read-modify-write must be atomic.

The dashboard (`api.py`) and the agent's MCP server (`mcp_server.py`) are
separate processes writing the same database. Every status change reads the
row, derives a new `note` from it, and writes it back — so a writer landing
between the read and the write used to be silently overwritten. The note is
the product of this tool; losing one leaves no trace.
"""

import threading

import pytest

from eyeball import store
from eyeball.errors import TransitionError


@pytest.fixture
def task(conn):
    return store.create_task(conn, title="t", path="/p", what_to_check="w")


class _Competitor:
    """A second writer, on its own connection, forced into the danger window.

    Patching `_append_note` puts us exactly between the read and the write.
    With the write lock held for that whole sequence the competitor blocks
    there and lands afterwards; without it, the competitor commits
    mid-flight and the caller's stale-derived write clobbers it. A separate
    connection opened inside the thread is what the MCP server's process
    really looks like from here.
    """

    def __init__(self, db_path, work, *, hold=0.75):
        self.db_path, self.work, self.hold = db_path, work, hold
        self.thread: threading.Thread | None = None
        self.error: BaseException | None = None

    def _run(self):
        conn = store.connect(self.db_path)
        try:
            self.work(conn)
        except BaseException as exc:  # re-raised on the main thread
            self.error = exc
        finally:
            conn.close()

    def hook_into(self, monkeypatch):
        real = store._append_note

        def hook(note, entry):
            if self.thread is None:
                self.thread = threading.Thread(target=self._run)
                self.thread.start()
                self.thread.join(timeout=self.hold)
            return real(note, entry)

        monkeypatch.setattr(store, "_append_note", hook)
        return self

    def settle(self):
        assert self.thread is not None, "the race window was never entered"
        self.thread.join(timeout=10)
        assert not self.thread.is_alive()
        if self.error is not None:
            raise self.error


def test_a_verdict_landing_mid_reopen_is_not_lost(db_path, conn, task, monkeypatch):
    store.set_verdict(conn, task["id"], "fail", note="first failure", actor="human")

    race = _Competitor(
        db_path,
        lambda c: store.set_verdict(
            c, task["id"], "fail", note="the real bug", actor="human"
        ),
    ).hook_into(monkeypatch)

    store.reopen_task(conn, task["id"], reason="agent thinks it fixed it")
    race.settle()
    assert "the real bug" in store.get_task(conn, task["id"])["note"]


def test_an_archive_landing_mid_reopen_is_not_undone(db_path, conn, task, monkeypatch):
    store.set_verdict(conn, task["id"], "fail", note="broken", actor="human")

    race = _Competitor(
        db_path,
        lambda c: store.archive_task(c, task["id"], reason="feature removed"),
    ).hook_into(monkeypatch)

    # Serialized either way round: the reopen either happens first and the
    # archive follows, or the archive wins and the reopen is refused. What must
    # never happen is a reopen resurrecting an archived task because its guard
    # read a pre-archive row.
    try:
        store.reopen_task(conn, task["id"], reason="racing the archive")
    except TransitionError:
        pass
    race.settle()
    assert store.get_task(conn, task["id"])["status"] == store.ARCHIVED


def test_a_failed_status_change_leaves_no_transaction_open(conn, task):
    """A rolled-back guard must release the write lock immediately."""
    store.archive_task(conn, task["id"], reason="gone")
    with pytest.raises(TransitionError):
        store.reopen_task(conn, task["id"], reason="never mind")
    assert not conn.in_transaction
    # And the connection is still usable for the next write.
    assert store.create_task(conn, title="t2", path="/p", what_to_check="w")["id"]
