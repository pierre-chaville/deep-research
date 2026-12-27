# Frontend (`frontend/`)

Vue 3 with Vite 7, plain JavaScript (no TypeScript), Tailwind CSS v4 through `@tailwindcss/vite`, Headless UI for Vue, Vue Router, markdown-it (reports) and Cytoscape.js (citation graph). There is no store and no frontend test framework. The plan for the remaining views is in [FRONTEND_PLAN.md](../FRONTEND_PLAN.md).

## Layout

| Path | Holds |
| --- | --- |
| `src/App.vue`, `src/router.js` | Shell (navigation, theme) and routes; views are lazy-loaded |
| `src/api.js` | `getJson` and `postJson`: the fetch helpers (relative `/api` URLs, `detail` messages; `postJson` sends the `X-Gene-Research-Request` header writes require) |
| `src/labels.js` | Display labels for the backend vocabularies, identifier links, date and cost formatting |
| `src/views/` | One component per route: `SearchView`, `RunsView`, `RunView`, `KbView`, `KbCompareView`, `StudyView`, `WatchView`, `WatchWeekView`, `EvalView`, `EvalResultView` |
| `src/components/ui/` | Shared pieces: `AsyncState`, `Badge`, `EvidenceBadges`, `IdentifierLink`, `ModelText`, `QuoteBlock`, `NotReported`, `MeterBar`, `MarkdownView` |
| `src/components/runs/` | The research-run tabs (overview, plan, rounds, sub-agents, evidence, critic checks, searches, citations, report) |
| `src/components/kb/` | Knowledge-base pieces: vocabulary filters (`useVocabularies`, `KbFilters`), the scope panel, search hits, trial version history |
| `src/components/watch/` | Weekly-watch pieces: listed records, rule matches and escalations, source health |
| `src/components/launch/` | Starting jobs: `useLaunch` (launch status), `ConfirmDialog`, `JobPanel` (running job, log, Stop), `RunControls` (Resume), `WatchLaunch`, `ScoreRun` |
| `src/components/eval/` | `metrics.js`: wording of evaluation checks and metrics, and score-to-score trends |

## Commands

Run from `frontend/`:

- `npm run dev`: dev server. It proxies `/api` to `http://127.0.0.1:8000`, so start the backend first (see the root [AGENTS.md](../AGENTS.md)).
- `npm run build`: the only automated check. It must pass after every frontend change.

Because nothing tests behavior automatically, check UI changes by hand in the dev server and say so in your report.

## Conventions

- Use single-file components with `<script setup>` and the Composition API (`ref`, `computed`). Keep JavaScript unless the task is to migrate to TypeScript.
- Put a new page in `src/views/` with a route in `router.js`, and reuse `components/ui/` before writing a new widget. Add a store only when several views actually need shared state.
- Call the API through `getJson` and `postJson` from `src/api.js`. Anything that spends money or stops a job goes through `ConfirmDialog` first, stating the worst-case cost.
- Call the API with relative `/api/...` URLs via `fetch`, never hard-coded hosts. Handle errors like `search()`: check `response.ok`, show `detail` when it is a string, and fall back to a generic message.
- Every async action has visible loading, error and empty states, and guards against double submission (`if (loading.value) return`).
- Name no disease in the UI text: take names and related disorders from `useDiseases()` and offer the choice with `DiseaseSelect` (both in `components/disease/`). Pages whose state is in the URL keep the disease in `?disease=`, and links between them carry it (`diseaseQuery`). Drop an answer for a disease that is no longer selected.
- Field names follow the backend's snake_case JSON (`unavailable_sources`, `trial_id`). Do not rename them on the client.

## Styling

- Use Tailwind utility classes in templates. Theme tokens and base styles live in `src/style.css` (`@theme`, `@layer base`). Do not add a `tailwind.config.js`; v4 is configured in CSS.
- Dark mode uses the `data-theme="dark"` attribute on `<html>` via the `@custom-variant dark` in `style.css`. The early script in `index.html` prevents a theme flash. Give every new element a `dark:` variant that keeps contrast.
- Reuse the existing palette (emerald tones, `#245240` primary, serif headings) instead of adding new colors.
- Use Headless UI components (`Disclosure`, and others as needed) for interactive widgets rather than hand-rolled ARIA.

## Accessibility and layout

- Every input has a `<label for>`. Status messages use `role="status"`, errors use `role="alert"`, and result counts use `aria-live`.
- Keep the visible `:focus-visible` outline from `style.css`. Do not remove outlines.
- Layouts work from narrow mobile widths up (`max-w-5xl`, `sm:` breakpoints, `flex-wrap`).

## Research display rules

- Show each record's source and identifiers (PMID, DOI, NCT/EU CT) and link to the original source.
- Always surface `unavailable_sources`. Results from a partial search must never look complete.
- Label evidence type: peer-reviewed paper, review, preprint or registry record; human, animal or cell-based.
- Display `null` fields as "Not reported" and never infer a value. This matters most for `adult_relevance`.
- Visually separate quoted source evidence from generated interpretation or hypotheses, and show uncertainty, limitations and conflicting findings when the API provides them. Use `QuoteBlock` for verified excerpts and `ModelText` for anything a model wrote (summaries, rationales, hypotheses, task descriptions, reports).
- Render untrusted Markdown only through `MarkdownView` (markdown-it with `html: false`). Never use `v-html` on other content.
- Do not word UI text as clinical advice or present unreplicated findings as established.
- For long-running research runs, show progress, sources searched, and gaps or failures. Let the user reconnect rather than holding one long request open: `RunView` re-reads the run every 5 s while it is active.
