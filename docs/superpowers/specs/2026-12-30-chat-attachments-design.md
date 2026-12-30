# Files in a Claude chat

Status: approved by the owner on 2026-12-30, with their layout for the buttons.

**Why:** the owner wants to give files to Claude from the chat, also from a device that is not the computer Eyeball runs on.

## Approaches

- **Saved on the computer, Claude is told the path (chosen).** Works for every kind of file, and Claude can use the file itself.
- Pictures put into the message: a little faster for pictures, nothing for other files, and Claude has no file to work with.
- A picker for files already on the computer: does not help from another device; Claude can already be told a path.

## What the owner sees

- Right of the text field: the **Attach** button on top of the microphone button. The two together are exactly as tall as
  the **Send** button beside them. Without voice input, Attach alone takes that height. Holds at 240 px and on a phone.
- Attach opens the device's file picker (several at once). Files can also be pasted into the field or dropped on the chat.
- Above the field one chip per file: name, size, progress while it uploads, the reason if it failed, and a button to remove
  it. Send is off while a file uploads or has failed, and says why. Files can go without text.
- The message in the chat lists its files by name. Waiting messages do too; taking one back brings its files back.

## How it works

- `POST /api/chats/{id}/attachments`: the file as the raw body, its name in the query, one file a request. Written as it
  arrives, never held whole in memory; a cut-off upload leaves nothing. `DELETE /api/chats/{id}/attachments/{file id}`
  removes one that was not sent. Same guards as sending a message: dashboard header, owner, terminal unlock.
- Files lie in `<repo>/.eyeball/attachments/<random id>/<cleaned name>`, in folders only the owner can enter, never executable, never
  over another file, no links followed. The folder brings its own `.gitignore` with `*`.
- `POST /{id}/messages` takes the ids beside the text. The server, not the page, builds what Claude gets: the owner's text,
  then a marked block naming each file's path. Live and from history that block is shown as the list of names, not as text.
- Limits: 10 files a message, 50 MB a file, 1 GB for the folder. Too much is refused in plain words.
- Files older than 30 days go, looked at at start and once a day; ones never sent go after a day.
- Names and contents are never logged. A locked device gets none of it. A name is outside text: shown through `Visible`.

## Not in this version

The phone app (comes with its chat), pictures shown in the chat, files Claude makes.
