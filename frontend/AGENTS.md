# Frontend (`frontend/`)

Vue 3 with Vite 7, plain JavaScript (no TypeScript), Tailwind CSS v4 through `@tailwindcss/vite`, and Headless UI for Vue. The whole UI is currently `src/App.vue`. There is no router, no store and no frontend test framework.

## Commands

Run from `frontend/`:

- `npm run dev`: dev server. It proxies `/api` to `http://127.0.0.1:8000`, so start the backend first (see the root [AGENTS.md](../AGENTS.md)).
- `npm run build`: the only automated check. It must pass after every frontend change.

Because nothing tests behavior automatically, check UI changes by hand in the dev server and say so in your report.

## Conventions

- Use single-file components with `<script setup>` and the Composition API (`ref`, `computed`). Keep JavaScript unless the task is to migrate to TypeScript.
- When `App.vue` grows a distinct section (results list, study card, evidence panel), extract it into `src/components/`. Add a router or store only when several views actually need shared state.
- Call the API with relative `/api/...` URLs via `fetch`, never hard-coded hosts. Handle errors like `search()`: check `response.ok`, show `detail` when it is a string, and fall back to a generic message.
- Every async action has visible loading, error and empty states, and guards against double submission (`if (loading.value) return`).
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
- Visually separate quoted source evidence from generated interpretation or hypotheses, and show uncertainty, limitations and conflicting findings when the API provides them.
- Do not word UI text as clinical advice or present unreplicated findings as established.
- For long-running research runs (planned), show progress, sources searched, and gaps or failures. Let the user reconnect rather than holding one long request open.
