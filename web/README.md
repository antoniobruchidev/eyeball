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

`index.html` is a repo's dashboard and `manager.html` the repo manager's page.
`npm run dev` sends `/api` to a dashboard on port 7317; for the manager's page,
run `EYEBALL_DEV_API=http://localhost:7307 npm run dev` and open `/manager.html`.
