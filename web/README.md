# web/

This is the source for the Eyeball Tracker dashboard (React + Vite). It is
not a standalone app — it is built into `src/eyeball/static/`, which is what
`eyeball serve` actually serves.

See the [root README](../README.md) for what this project is and how to run
it.

```bash
npm test         # frontend logic tests
npm run build    # rebuild into ../src/eyeball/static/
```
