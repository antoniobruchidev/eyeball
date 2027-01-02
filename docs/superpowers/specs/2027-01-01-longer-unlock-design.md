# A longer unlock

Approved by the owner in conversation on 2027-01-01.

**Why:** the terminal password is asked for too often. The devices have a screen lock of their own. Following that
lock was the first wish: Firefox and Safari do not tell a page about it, and a phone app sleeps when it happens.

**What:** one setting for the whole computer, "Stay unlocked longer", off by default.

| | off | on |
|---|---|---|
| without activity | 10 minutes | 8 hours |
| page hidden, in a browser | 30 seconds | does not lock |
| app in the background, on the phone | at once | 30 minutes, then fingerprint or face, or the password |

**Added 2027-01-02, by the owner:** the lock has to follow the lock screen, so a computer that wakes from sleep asks for
the password before the shell is seen, with the setting on or off. `web/src/lib/wake.ts` tells a sleep from the time of day
going on without the page's timers. A screen locked without a sleep stays unnoticed: Firefox and Safari do not say it.
A locked terminal window hides its text.

A reload, a restart of the server, Forget, Rotate and a changed password lock as before.

**Approaches:** a setting on the dashboard behind the lock (chosen by the owner), a command on the computer, longer
times for everybody (a weaker default for people who never asked).

**How:** `terminal_lock.json` beside the password file, so every repo and the manager follow it. Unreadable means off.
`GET /api/terminal/lock-times` for the owner, `PUT` behind `_action_unlock_required`. The server applies the time
without activity to all unlocks at once. What a client does when hidden it learns with its unlock
(`hidden_seconds`, `background_seconds`), so an older app locks at once as before, and a newer app on an older server
too. Turning it off reaches an unlocked client at the latest after 10 minutes without activity.

The dashboard gets a **Lock now** button while it is unlocked. The phone's terminal comes back by itself when its
connection was lost in the background.
