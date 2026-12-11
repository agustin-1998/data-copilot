# Data Copilot web app

The demo's front end: one page where you ask a question about the sales data and get the answer, the rows and the SQL. Expensive queries show their SQL and cost, and wait for Approve or Reject.

- Next.js (App Router), React and TypeScript, managed with pnpm.
- Tailwind with shadcn/ui components, whose code lives in `components/ui/`.
- The browser calls the `/v1` API from the backend directly (`lib/api.ts`). Set its URL in `NEXT_PUBLIC_API_URL` (see `.env.example`).
- Tests: Vitest and React Testing Library with a fake `fetch`, so they need no backend.

Commands are in the repository's `CLAUDE.md`.
