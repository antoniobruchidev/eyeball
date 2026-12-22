import sqlite3

import pytest

from eyeball import store
from eyeball.devices import (
    ALLOWED, DENIED, PENDING, DeviceGate, default_name,
)
from eyeball.remoteauth import OWNER, TESTER

IPHONE = (
    "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 "
    "(KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
)
ANDROID = (
    "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/120.0.0.0 Mobile Safari/537.36"
)


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def waiting():
    return []


@pytest.fixture
def gate(tmp_path, clock, waiting):
    db = tmp_path / "db.sqlite"
    store.init_db(db)
    return DeviceGate(db, clock=clock, on_waiting=waiting.append)


def test_new_secretless_request_mints_pending(gate, waiting):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    assert d.state == PENDING
    assert d.new_secret
    assert d.device["name"] == default_name(IPHONE)
    assert len(waiting) == 1


def test_known_secret_returns_its_state(gate):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    gate.allow(d.device["id"], "Anto phone")
    again = gate.check(TESTER, d.new_secret.encode(), IPHONE, "10.0.0.2")
    assert again.state == ALLOWED
    assert again.new_secret is None


def test_other_kind_is_a_new_device(gate):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    gate.allow(d.device["id"], "Phone")
    other = gate.check(OWNER, d.new_secret.encode(), IPHONE, "10.0.0.2")
    assert other.state == PENDING
    assert other.new_secret and other.new_secret != d.new_secret
    assert len(gate.list()) == 2


def test_denied_stays_denied(gate):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    gate.deny(d.device["id"])
    assert gate.check(TESTER, d.new_secret.encode(), IPHONE, "10.0.0.2").state == DENIED
    assert len(gate.list()) == 1


def test_forget_lets_it_ask_again(gate):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    gate.deny(d.device["id"])
    gate.forget(d.device["id"])
    again = gate.check(TESTER, d.new_secret.encode(), IPHONE, "10.0.0.2")
    assert again.state == PENDING
    assert again.new_secret != d.new_secret


def test_pending_cap(gate):
    # Distinct addresses: one phone's racing requests collapse into one row.
    for i in range(20):
        assert gate.check(TESTER, b"", ANDROID, f"10.0.1.{i}").state == PENDING
    capped = gate.check(TESTER, b"", ANDROID, "10.0.0.3")
    assert capped.state == "capped"
    assert capped.device is None and capped.new_secret is None
    assert len(gate.list()) == 20
    assert gate.check(OWNER, b"", ANDROID, "10.0.0.3").state == PENDING


def test_pairing_allows_owner_once(gate, clock):
    code = gate.mint_pairing()
    d = gate.check(OWNER, b"", IPHONE, "10.0.0.2", pair=code.encode())
    assert d.state == ALLOWED and d.new_secret
    second = gate.check(OWNER, b"", IPHONE, "10.0.0.2", pair=code.encode())
    assert second.state == PENDING

    code = gate.mint_pairing()
    assert gate.check(TESTER, b"", IPHONE, "10.0.0.2", pair=code.encode()).state == PENDING
    # a tester attempt must not burn the code
    assert gate.check(OWNER, b"", IPHONE, "10.0.0.2", pair=code.encode()).state == ALLOWED

    code = gate.mint_pairing()
    clock.t += 601
    assert gate.check(OWNER, b"", IPHONE, "10.0.0.2", pair=code.encode()).state == PENDING


def test_pairing_uses_the_name_hint(gate):
    code = gate.mint_pairing()
    d = gate.check(OWNER, b"", IPHONE, "10.0.0.2", pair=code.encode(), name_hint="Front desk iPad")
    assert d.device["name"] == "Front desk iPad"


def test_no_mint_mode_never_writes(gate):
    d = gate.check(TESTER, b"nope", IPHONE, "10.0.0.2", may_mint=False)
    assert d.state == DENIED and d.device is None and d.new_secret is None
    assert gate.list() == []


def test_return_announced_after_600s(gate, clock):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    gate.allow(d.device["id"], "Phone")
    secret = d.new_secret.encode()
    gate.check(TESTER, secret, IPHONE, "10.0.0.2")
    clock.t += 599
    gate.check(TESTER, secret, IPHONE, "10.0.0.2")
    assert gate.returns(0) == []
    clock.t += 601
    gate.check(TESTER, secret, IPHONE, "10.0.0.2")
    returns = gate.returns(0)
    assert len(returns) == 1
    assert returns[0]["device_id"] == d.device["id"]
    assert returns[0]["name"] == "Phone"


def test_last_seen_writes_are_throttled(gate, clock):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    secret = d.new_secret.encode()
    clock.t += 5
    gate.check(TESTER, secret, IPHONE, "10.0.0.2")  # its first return is always written
    first = gate.list()[0]["last_seen"]
    clock.t += 30
    gate.check(TESTER, secret, IPHONE, "10.0.0.9")
    assert gate.list()[0]["last_seen"] == first
    clock.t += 31
    gate.check(TESTER, secret, IPHONE, "10.0.0.9")
    row = gate.list()[0]
    assert row["last_seen"] != first and row["last_ip"] == "10.0.0.9"


def test_forget_drops_push_tokens(gate, tmp_path):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    raw = sqlite3.connect(str(tmp_path / "db.sqlite"))
    raw.execute(
        "INSERT INTO push_tokens (token, created_at, device_id) VALUES ('t1', 'x', ?)",
        (d.device["id"],),
    )
    raw.execute("INSERT INTO push_tokens (token, created_at) VALUES ('t2', 'x')")
    raw.commit()
    gate.forget(d.device["id"])
    left = [r[0] for r in raw.execute("SELECT token FROM push_tokens")]
    raw.close()
    assert left == ["t2"]


def test_forget_kind_removes_only_that_kind(gate):
    gate.check(TESTER, b"", IPHONE, "1.1.1.1")
    gate.check(TESTER, b"", IPHONE, "1.1.1.2")
    gate.check(OWNER, b"", IPHONE, "1.1.1.1")
    assert gate.forget_kind(TESTER) == 2
    assert [d["kind"] for d in gate.list()] == [OWNER]


def test_forget_calls_closers(gate):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    other = gate.check(TESTER, b"", IPHONE, "10.0.0.3")
    gate.allow(d.device["id"], "Ann")  # only an allowed device has streams
    gate.allow(other.device["id"], "Bob")
    calls = []

    def boom():
        calls.append("boom")
        raise RuntimeError("already closed")

    gate.track(d.device["id"], lambda: calls.append("a"))
    gate.track(d.device["id"], boom)
    untrack = gate.track(other.device["id"], lambda: calls.append("other"))
    gate.forget(d.device["id"])
    assert sorted(calls) == ["a", "boom"]
    gate.forget(d.device["id"])  # registry was cleared
    assert len(calls) == 2
    untrack()
    gate.forget_kind(TESTER)
    assert "other" not in calls


def test_allow_and_deny_validate(gate):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    with pytest.raises(KeyError):
        gate.allow("nope", "x")
    with pytest.raises(KeyError):
        gate.deny("nope")
    with pytest.raises(ValueError):
        gate.allow(d.device["id"], "   ")
    with pytest.raises(ValueError):
        gate.allow(d.device["id"], "x" * 61)
    assert gate.allow(d.device["id"], "  Phone ")["name"] == "Phone"


def test_list_never_exposes_hash(gate):
    gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    row = gate.list()[0]
    assert set(row) == {
        "id", "name", "kind", "state", "user_agent", "first_ip", "last_ip",
        "created_at", "last_seen",
    }


def test_fingerprint_changes_with_the_list(gate):
    before = gate.fingerprint()
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    minted = gate.fingerprint()
    assert minted != before
    gate.allow(d.device["id"], "Phone")
    assert gate.fingerprint() != minted


def test_default_name():
    assert default_name(IPHONE) == "iPhone Safari"
    assert default_name(ANDROID) == "Android Chrome"
    assert default_name("") == "Unknown device"
    assert default_name("", "  Den  ") == "Den"
    assert default_name("Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:120.0) Gecko/20100101 Firefox/120.0") == "Mac Firefox"


def test_on_waiting_failure_still_returns_the_secret(tmp_path, clock):
    db = tmp_path / "db.sqlite"
    store.init_db(db)

    def boom(device):
        raise RuntimeError("push down")

    gate = DeviceGate(db, clock=clock, on_waiting=boom)
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    assert d.state == PENDING and d.new_secret
    assert gate.check(TESTER, d.new_secret.encode(), IPHONE, "10.0.0.2").state == PENDING


def test_on_waiting_only_for_pending_mints(gate, waiting):
    code = gate.mint_pairing()
    paired = gate.check(OWNER, b"", IPHONE, "10.0.0.2", pair=code.encode())
    assert paired.state == ALLOWED and waiting == []
    gate.check(OWNER, paired.new_secret.encode(), IPHONE, "10.0.0.2")
    assert waiting == []
    pending = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    gate.check(TESTER, pending.new_secret.encode(), IPHONE, "10.0.0.2")
    assert len(waiting) == 1


def test_deny_closes_streams(gate):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    calls = []
    gate.track(d.device["id"], lambda: calls.append("x"))
    gate.deny(d.device["id"])
    assert calls == ["x"]


def test_forget_kind_closes_exactly_the_removed(gate):
    t = gate.check(TESTER, b"", IPHONE, "1.1.1.1")
    o = gate.check(OWNER, b"", IPHONE, "1.1.1.1")
    gate.allow(t.device["id"], "T")  # only an allowed device has streams
    gate.allow(o.device["id"], "O")
    calls = []
    gate.track(t.device["id"], lambda: calls.append("t"))
    gate.track(o.device["id"], lambda: calls.append("o"))
    gate.forget_kind(TESTER)
    assert calls == ["t"]


def test_fingerprint_changes_on_last_seen_write(gate, clock):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    before = gate.fingerprint()
    clock.t += 61
    gate.check(TESTER, d.new_secret.encode(), IPHONE, "10.0.0.2")
    assert gate.fingerprint() != before


def test_mint_pairing_prunes_expired_codes(gate, clock):
    gate.mint_pairing()
    clock.t += 601
    gate.mint_pairing()
    assert len(gate._pairs) == 1


def test_pairing_approves_a_known_pending_owner_device(gate):
    d = gate.check(OWNER, b"", IPHONE, "10.0.0.2")
    code = gate.mint_pairing()
    r = gate.check(OWNER, d.new_secret.encode(), IPHONE, "10.0.0.2",
                   pair=code.encode(), name_hint="Den iPad")
    assert r.state == ALLOWED and r.new_secret is None
    assert r.device["id"] == d.device["id"] and r.device["name"] == "Den iPad"
    assert len(gate.list()) == 1
    # code was consumed
    assert gate.check(OWNER, b"", IPHONE, "10.0.0.2", pair=code.encode()).state == PENDING


def test_pairing_does_not_flip_denied_or_consume_code(gate):
    d = gate.check(OWNER, b"", IPHONE, "10.0.0.2")
    gate.deny(d.device["id"])
    code = gate.mint_pairing()
    r = gate.check(OWNER, d.new_secret.encode(), IPHONE, "10.0.0.2", pair=code.encode())
    assert r.state == DENIED
    assert gate.check(OWNER, b"", IPHONE, "10.0.0.2", pair=code.encode()).state == ALLOWED


def test_a_legacy_token_is_claimed_by_the_device_that_registers_it_again(gate, tmp_path):
    db = tmp_path / "db.sqlite"
    conn = store.connect(db)
    try:
        store.add_push_token(conn, "ExponentPushToken[legacy]")  # pre-v9: no device
        d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
        store.add_push_token(conn, "ExponentPushToken[legacy]", d.device["id"])
        row = conn.execute("SELECT device_id FROM push_tokens").fetchone()
        assert row["device_id"] == d.device["id"]
        # A later device-less registration does not drop the claim.
        store.add_push_token(conn, "ExponentPushToken[legacy]")
        assert conn.execute("SELECT device_id FROM push_tokens").fetchone()[0] == d.device["id"]
        gate.forget(d.device["id"])
        assert store.push_tokens(conn) == []
    finally:
        conn.close()


def test_racing_mints_from_one_phone_collapse_into_one_device(gate, waiting):
    # After a Forget the app's next poll tick sends several requests at
    # once, each with a secret the server no longer knows.
    decisions = [
        gate.check(TESTER, secret, ANDROID, "10.0.0.7")
        for secret in (b"", b"stale", b"stale", b"")
    ]
    assert len(gate.list()) == 1
    assert len(waiting) == 1
    secrets_seen = {d.new_secret for d in decisions}
    assert len(secrets_seen) == 1 and None not in secrets_seen
    for d in decisions:
        again = gate.check(TESTER, d.new_secret.encode(), ANDROID, "10.0.0.7")
        assert again.state == PENDING and again.device["id"] == decisions[0].device["id"]
        assert again.new_secret is None


def test_racing_mints_from_threads_collapse_too(gate, waiting):
    import threading

    out = []
    barrier = threading.Barrier(4)

    def hit():
        barrier.wait()
        out.append(gate.check(TESTER, b"stale", ANDROID, "10.0.0.7"))

    threads = [threading.Thread(target=hit) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(gate.list()) == 1 and len(waiting) == 1
    assert len({d.new_secret for d in out}) == 1
    assert gate.check(TESTER, out[0].new_secret.encode(), ANDROID, "10.0.0.7").state == PENDING


def test_collapse_is_per_phone_and_lasts_ten_seconds(gate, clock, waiting):
    a = gate.check(TESTER, b"", ANDROID, "10.0.0.7")
    assert gate.check(TESTER, b"", ANDROID, "10.0.0.8").device["id"] != a.device["id"]
    assert gate.check(TESTER, b"", IPHONE, "10.0.0.7").device["id"] != a.device["id"]
    assert gate.check(OWNER, b"", ANDROID, "10.0.0.7").device["id"] != a.device["id"]
    clock.t += 11
    later = gate.check(TESTER, b"", ANDROID, "10.0.0.7")
    assert later.device["id"] != a.device["id"] and later.new_secret != a.new_secret
    assert len(waiting) == 4  # it took the place of `a`, which never came back


def test_a_forgotten_collapse_target_is_not_handed_out_again(gate, waiting):
    a = gate.check(TESTER, b"", ANDROID, "10.0.0.7")
    gate.forget(a.device["id"])
    b = gate.check(TESTER, b"", ANDROID, "10.0.0.7")
    assert b.device["id"] != a.device["id"] and b.new_secret != a.new_secret
    assert len(waiting) == 2


def test_track_after_a_forget_closes_at_once(gate):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    gate.allow(d.device["id"], "Ann")
    gate.check(TESTER, d.new_secret.encode(), IPHONE, "10.0.0.2")  # middleware's check()
    gate.forget(d.device["id"])  # ...a forget lands before track()
    closed = []
    gate.track(d.device["id"], lambda: closed.append(True))
    assert closed == [True]


def test_track_after_a_deny_closes_at_once(gate):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    gate.allow(d.device["id"], "Ann")
    gate.deny(d.device["id"])
    closed = []
    gate.track(d.device["id"], lambda: closed.append(True))
    assert closed == [True]


def test_track_of_an_allowed_device_does_not_close(gate):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    gate.allow(d.device["id"], "Ann")
    closed = []
    untrack = gate.track(d.device["id"], lambda: closed.append(True))
    assert closed == []
    gate.forget(d.device["id"])
    assert closed == [True]
    untrack()


def test_on_forget_is_called_once_per_removed_device(gate):
    a = gate.check(TESTER, b"", IPHONE, "10.0.0.2")
    b = gate.check(TESTER, b"", IPHONE, "10.0.0.3")
    kept = gate.check(TESTER, b"", IPHONE, "10.0.0.4")
    owner = gate.check(OWNER, b"", IPHONE, "10.0.0.5")
    forgotten = []
    gate.set_on_forget(forgotten.append)
    gate.forget(owner.device["id"])
    assert forgotten == [owner.device["id"]]
    gate.forget(owner.device["id"])  # nothing left to remove
    assert forgotten == [owner.device["id"]]
    gate.forget_kind(TESTER, keep=kept.device["id"])
    assert sorted(forgotten[1:]) == sorted([a.device["id"], b.device["id"]])


def test_on_forget_failure_is_logged_not_raised(gate, caplog):
    d = gate.check(TESTER, b"", IPHONE, "10.0.0.2")

    def boom(_):
        raise RuntimeError("boom")

    gate.set_on_forget(boom)
    gate.forget(d.device["id"])
    assert gate.list() == []
    assert "boom" in caplog.text


def test_best_known_prefers_allowed_then_known_then_nothing(gate, waiting):
    def mint(kind, ip):
        d = gate.check(kind, b"", "ua", ip)
        return d.device["id"], d.new_secret.encode()

    allowed_id, allowed = mint(OWNER, "1")
    denied_id, denied = mint(OWNER, "2")
    _, pending = mint(OWNER, "3")
    tester_id, tester = mint(TESTER, "4")
    gate.allow(allowed_id, "Laptop")
    gate.deny(denied_id)
    gate.allow(tester_id, "Tablet")
    code = gate.mint_pairing()
    before, buzzes = gate.list(), len(waiting)

    assert gate.best_known(OWNER, [b"unknown", denied, pending, allowed]) == 3
    assert gate.best_known(OWNER, [tester, denied, pending]) == 1
    assert gate.best_known(OWNER, [tester, pending, denied]) == 1
    assert gate.best_known(OWNER, [tester, b"unknown", b""]) is None
    assert gate.best_known(TESTER, [allowed, tester]) == 1
    assert gate.best_known(OWNER, []) is None

    # It only looked.
    assert (gate.list(), len(waiting)) == (before, buzzes)
    paired = gate.check(OWNER, pending, "ua", "3", pair=code.encode())
    assert paired.state == ALLOWED


def test_a_client_without_cookies_cannot_fill_the_list(gate, clock, waiting):
    """It reloads the waiting page for minutes and never sends its secret back."""
    ids = set()
    for _ in range(60):
        ids.add(gate.check(OWNER, b"", IPHONE, "10.0.0.2").device["id"])
        assert len(gate.list()) == 1
        clock.t += 5
    assert len(waiting) == 1  # one device, one buzz
    assert len(ids) > 1
    clock.t += 3600  # much later it is news again
    gate.check(OWNER, b"", IPHONE, "10.0.0.2")
    assert len(gate.list()) == 1 and len(waiting) == 2
    other = gate.check(OWNER, b"", ANDROID, "10.0.0.3")
    assert other.state == PENDING and len(gate.list()) == 2 and len(waiting) == 3


def test_an_allow_never_reaches_the_client_that_took_the_place(gate, clock):
    """Two clients that look the same: the first keeps no cookie, the second
    comes later. What the owner allows is a record, and its secret is known to
    one of them only."""
    first = gate.check(OWNER, b"", IPHONE, "10.0.0.2")
    clock.t += 60
    second = gate.check(OWNER, b"", IPHONE, "10.0.0.2")
    assert second.device["id"] != first.device["id"]
    assert second.new_secret != first.new_secret
    with pytest.raises(KeyError):
        gate.allow(first.device["id"], "Phone")
    assert gate.check(OWNER, second.new_secret.encode(), IPHONE, "10.0.0.2").state == PENDING


def test_a_waiting_device_that_keeps_its_cookie_is_not_replaced(gate, clock, waiting):
    first = gate.check(OWNER, b"", IPHONE, "10.0.0.2")
    clock.t += 5
    assert gate.check(OWNER, first.new_secret.encode(), IPHONE, "10.0.0.2").state == PENDING
    for _ in range(3):  # somebody behind the same router with the same phone
        clock.t += 60
        gate.check(OWNER, b"", IPHONE, "10.0.0.2")
    assert len(gate.list()) == 2 and len(waiting) == 2
    gate.allow(first.device["id"], "Phone")
    assert gate.check(OWNER, first.new_secret.encode(), IPHONE, "10.0.0.2").state == ALLOWED


@pytest.mark.parametrize("change", ["ip", "agent", "kind", "allowed", "denied"])
def test_only_a_waiting_record_that_looks_the_same_is_replaced(gate, clock, change):
    old = gate.check(OWNER, b"", IPHONE, "10.0.0.2").device["id"]
    if change in ("allowed", "denied"):
        gate.allow(old, "Phone") if change == "allowed" else gate.deny(old)
    clock.t += 60
    gate.check(TESTER if change == "kind" else OWNER, b"",
               ANDROID if change == "agent" else IPHONE,
               "10.0.0.9" if change == "ip" else "10.0.0.2")
    assert old in [d["id"] for d in gate.list()] and len(gate.list()) == 2
