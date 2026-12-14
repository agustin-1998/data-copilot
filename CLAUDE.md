# CLAUDE.md

Instructions for Claude Code in this repository.

## Project

Data Copilot is a text-to-SQL agent over a sample e-commerce PostgreSQL database. The user asks a question in plain language ("How much did we sell in October by region?") and gets back the number, the SQL that produced it and a chart.

Target: a working, published demo in the second week of December 2026.

It is also practice for technical interviews and coding challenges, so we work like a real job: small issues, branches, pull requests, CI and code review.

Core ideas:

- **Semantic layer.** A dictionary of tables and business metrics (what a "sale" is, what an "active customer" is). The agent builds SQL from it, not blindly from the raw schema.
- **Safety.** SELECT only, allow-listed tables only, always with a LIMIT, executed by a read-only PostgreSQL role. Expensive queries pause for human approval.
- **Evals.** About 50 questions with known answers. Correctness compares result sets, not SQL text, so we can say "it is right X% of the time".

## Stack (decided)

- Two entry points over one core ([ADR 0001](docs/adr/0001-llm-strategy-two-entry-points.md)):
  - Local: an MCP server. Whoever clones the repository connects their own agent (Claude Code, Codex, Gemini CLI), and that agent's model writes the SQL.
  - Online: the web app, with an agent that calls a free-tier model API.
- Frontend: Next.js, React and TypeScript. Streaming chat, results table, chart and a panel with the SQL.
- API and agent: FastAPI (Python).
- Agent flow (web app): LangGraph. Generate SQL, validate it, ask for approval, execute, answer.
- Tracing and evals: LangSmith.
- Database: PostgreSQL with sample e-commerce data.

Everything else is not decided yet. Open decisions are listed in `docs/adr/README.md`. Do not assume an answer: ask the owner.

## Roles

The owner (the human in this session) is the tech lead and decides architecture, patterns and trade-offs. Claude proposes options, each with its trade-off, and the owner chooses. If something the owner asks for is a bad idea technically, say so and explain why.

**Hard rule: if the owner cannot explain it in a job interview, it does not get merged.** When a diff brings in something new (a library, a pattern, a trick), flag it and check that the owner can explain it.

The owner works as an orchestrator: they decide, specify, review and verify, and Claude writes the code. The owner reads and understands code but does not write it (decided on 2026-11-29).

### Core: the owner designs and verifies, Claude writes

- The LangGraph graph (state, nodes, edges).
- SQL validation.
- The semantic layer.
- The main FastAPI endpoint.
- The evals (questions, expected results, scoring).

For core work:

- The owner decides the design and the business definitions (what a "sale" is, which questions the evals ask).
- Tests come first when they apply. They are the contract: the owner approves what they check before the implementation.
- Claude writes the code in small, readable steps.
- Before closing, the owner must be able to explain every core file: what it does, why it is built that way and what it trades off. Claude asks two or three questions about the diff, deeper than for delegated work.

### Delegated: Claude writes it, or the owner's agents when the owner brings them in

Scaffolding, Docker, UI, tests, CI, deployment and docs.

- Before writing code, Claude needs the owner's directive: what to build, the architecture, the pattern and why. If the directive is missing, ask for it.
- Implement in small steps.
- Before closing, ask the owner one or two questions about the diff to check that they understand it.

## Task cycle

1. **Issue.** Claude drafts a short GitHub issue: goal, acceptance criteria and out of scope, labelled `core` or `delegated`. The owner approves it before it is created (`/issue`).
2. **Just-in-time theory.** If the task uses something the owner does not know yet, teach it first (`/teach`). No reading documentation ahead of time.
3. **Branch.** `feature/<issue-number>-<short-description>`, for example `feature/12-sql-validator`.
4. **Work.** Core: tests first when they apply (the owner approves them), Claude implements, then two or three questions about the diff. Delegated: small steps, then one or two questions about the diff.
5. **Review** like a senior engineer (`/review`): correctness, security, naming and trade-offs. Only what matters, most severe first.
6. **Close.** CI green, a pull request with a description, and the owner merges. If the task involved a decision, write an ADR (`/adr`) and add one line to `docs/interview-notes.md`: "In my project, I…".

## Sessions

- **Start:** read `docs/progress.md` and tell the owner, in three lines, where we left off and what we do today.
- **End:** run `/close-session`.

## Language

- Everything in the repository is in English: code, identifiers, comments, docs, ADRs, issues, commit messages, branch names, PR titles and descriptions.
- Conversation with the owner is in Spanish (Rioplatense).

## Git workflow

- No direct commits to `main`. Every change goes on a branch and through a pull request that references its issue (`Closes #12`).
- Branch names follow the task cycle: `feature/<issue-number>-<short-description>`.
- Commit messages follow Conventional Commits: `feat: add read-only role`, `fix(api): handle empty result`. Imperative mood, lowercase, no final period.
- Claude commits, pushes and opens pull requests only when the owner says so. Claude never merges a pull request, never force-pushes and never rewrites `main`.

## Security

- Secrets live only in `.env`, which git ignores. `.env.example` lists the variable names with empty values. Never print, log or commit a key. Claude does not read `.env`.
- The agent connects with a read-only database role. Never give the agent's connection write rights, not even temporarily.
- Columns with personal data (names, emails, phone numbers, addresses and similar) never reach the model: not in the schema context, not in sample rows, not in results passed back to the LLM. The semantic layer marks them.
- Generated SQL is untrusted input. Validate it before it runs. Validation and human approval are never bypassed, not for tests and not for demos.

## Architecture Decision Records

- One page per decision: `docs/adr/NNNN-kebab-title.md`, copied from `docs/adr/0000-template.md`.
- Every ADR opens with one sentence: "I chose X because …; what I pay is …; if Y changes, I move to Z."
- The owner decides. Claude lays out options and recommends one, and drafts the ADR only after the decision.
- Use `/adr`.

## Roadmap

- **Step 0 (now):** repository and Claude Code setup.
- **Week 1 (Nov 30 to Dec 4):** database with sample data, semantic layer, LangGraph agent and the 50 eval questions.
- **Week 2 (Dec 7 to Dec 11):** FastAPI, Next.js frontend, human approval and a published demo.
- **Week 3:** MCP server, feature flag to turn the agent off, rollback, metrics dashboard (p95 latency, errors, tokens, cost per question, % of rejected SQL), API versioned under `/v1`, a real expand-and-contract migration, README with real numbers, demo video and LinkedIn post.

Also part of the core in weeks 1 and 2: ADRs, personal data hidden from the model, a cache for repeated questions, and timeout + retry + fallback model on LLM calls.

## Commands

First time: copy `.env.example` to `.env` and fill in the passwords.

From the repository root:

- Start the database: `docker compose up -d --wait db`
- Stop it: `docker compose down` (add `-v` to delete the data and run the init scripts again)

From `backend/`:

- Install dependencies: `uv sync`
- Run migrations: `uv run alembic upgrade head`
- Load the Olist data (downloads it the first time, about 45 MB): `uv run python -m data_copilot.seed`
- Run the tests (the database must be running; they also reload the data): `uv run pytest`
- Ask one question with the real models (needs the keys in `.env`; spends free-tier quota): `uv run --env-file ../.env python -m data_copilot.agent "How much did we sell in October 2017?"`
- Run the API on http://localhost:8000 (needs both model keys in `.env`; one worker only, because paused questions live in memory): `uv run --env-file ../.env uvicorn data_copilot.api.app:create_app --factory`
- Run the evals as a LangSmith experiment (needs the keys in `.env` and the database; spends free-tier quota; add `--groq-down` to test Gemini): `uv run --env-file ../.env python -m data_copilot.evals`

From `web/`:

- Install dependencies: `pnpm install`
- Run the web app on http://localhost:3000 (the API must be running; copy `.env.example` to `.env.local` to point at another API): `pnpm dev`
- Lint, type check and test (no backend needed): `pnpm lint`, `pnpm typecheck`, `pnpm test`
- Add a shadcn/ui component (copies its code into `components/ui/`): `pnpm dlx shadcn@latest add <name>`

Deploy (EC2 with Docker Compose and Caddy, the web app on Vercel): follow `docs/deploy.md`.

Backend lint is added when it exists.

## Skills

- `/issue`: draft the issue for the next task and create it once the owner approves.
- `/teach <topic>`: teach a topic just before it is used.
- `/review`: review a branch or files like a senior engineer.
- `/adr <decision>`: lay out options or record a decision.
- `/close-session`: update `docs/progress.md` and practice interview questions.
