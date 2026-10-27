# Hosted previews

Sometimes there is no URL to point at: the component isn't routed yet, or
the page is behind a login. An agent can hand over a complete HTML document
instead. Back to the [README](../README.md).

## Contents

- [Publishing a preview](#publishing-a-preview)
  - [Filing one](#filing-one)
  - [Where it is served](#where-it-is-served)
- [Versions and verdicts](#versions-and-verdicts)
  - [Every republish is kept](#every-republish-is-kept)
  - [The verdict is pinned](#the-verdict-is-pinned)
- [Isolation](#isolation)
  - [A separate origin](#a-separate-origin)
  - [What a preview can and cannot load](#what-a-preview-can-and-cannot-load)

## Publishing a preview

### Filing one

The agent passes the document in the `html` argument:

```
create_eyeball(title=…, what_to_check=…, html="<!doctype html>…")
```

### Where it is served

The preview host serves the document on its own port (`preview_port`,
default 7318; see [Ports](serving.md#ports)), and the dashboard shows it in
a frame.

## Versions and verdicts

### Every republish is kept

Each time the agent republishes onto the same task, the document is kept
as a new version.

### The verdict is pinned

The version you passed or failed stays pinned to your verdict, so
"Verified" always means you looked at that exact document.

## Isolation

### A separate origin

Hosted documents are isolated from the dashboard by a separate origin, a
sandboxed iframe and a Content-Security-Policy. The
[docs strip](docs-strip.md) renders on the same origin for the same reason.

### What a preview can and cannot load

A preview has to be able to look like the real thing, so stylesheets,
fonts, images and scripts still load from a CDN. The document can't make
network calls of its own: no `fetch`, `XMLHttpRequest`, WebSocket,
`EventSource`, `sendBeacon` or form submission. So it has no way to reach
eyeball's API.
