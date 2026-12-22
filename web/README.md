# ODT web app

React, TypeScript, Vite and Tailwind. `odt serve` serves the build from `web/dist`.
The specification is `docs/v2/DESIGN.md` §11 and §13, with `docs/v2/mockups/cockpit.html`.

```
make web-check   # types from the API, lint, type check, tests, build (part of make check)
make api-types   # only regenerate src/api/schema.d.ts
cd web && npm run dev   # proxies /api to odt serve on 127.0.0.1:8600 (ODT_API_URL overrides)
```

The dev server also has `/dev/components`: every shared component with invented data.

## Where things go

| Task | Folder under `src/features/` | Screens (files the router loads) |
|---|---|---|
| T22 | `projects/`, `columns/` | `/projects`, `…/data`, `…/runs`, `…/columns` |
| T23 | `run/grid/` | `/runs/:runId`: `RunHeader`, `RunGrid` |
| T24 | `run/inspector/`, `review/`, `palette/` | `RunInspector`, `…/review`, `CommandPalette` |
| T25 | `fleet/`, `run/lanes/` | `/fleet`, `RunLanes` |
| T26 | `phone/` | `/runs` and `/runs/:runId` below 768 px, `ConnectPhoneDialog` |
| T47 (M4) | `models/` | `/models` |

Replace the placeholders; keep the file names and default exports the router imports, and
`router.tsx` needs no change.

## Rules

- Talk to the server only through `@/api` (lint enforces it): `api.GET(…)` with `unwrap`,
  or `useEventStream`. Types come from `components["schemas"]`; never write them by hand.
- Use the colour names of the tokens (`bg-panel`, `text-muted`, `border-line`, `text-working`…).
  Yellow means working and nothing else; orange and red mean the user is needed.
- Shared pieces live in `src/components/`: `states.tsx` (`QueryState`, loading, empty, error),
  `table.tsx`, `status-badge.tsx`, `ui/` (button, dialog, inputs, field),
  `shell-slots.tsx` (top bar content, key hints, current project).
- `@tanstack/react-table`, `@tanstack/react-virtual`, `@dnd-kit/*` (T22), `cmdk` (T24) and
  `qrcode-generator` (T26) are installed already, so tasks do not edit the lock file.
- A pairing link is `/login#code=<code>`: the login page sends the code and removes it.
