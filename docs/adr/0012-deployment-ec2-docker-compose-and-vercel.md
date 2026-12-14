# 0012. Deployment: FastAPI and Postgres on one EC2 instance, the web app on Vercel

- **Status:** Accepted
- **Date:** 2026-12-14

> I chose to run FastAPI and Postgres with Docker Compose on one small AWS EC2 instance behind Caddy, with the web app on Vercel, because the API stays on (paused questions live in memory, and a visitor never waits for a cold start), it costs nothing during the AWS free plan and it runs the same containers as my laptop; what I pay is a server I maintain myself and a public API that needs its own limits; if the free plan ends or the demo needs more than one process, I move the same image to a managed host and the paused questions to a Postgres checkpointer.

## Context

The online demo needs three pieces: the Next.js web app, the FastAPI API with the agent, and Postgres with the Olist data (126 MB). The API keeps paused questions in an in-memory checkpointer ([#24](https://github.com/agustin-1998/data-copilot/issues/24)), so it runs as one process, and a restart forgets every pause. The model runs on free tiers ([ADR 0008](0008-web-app-model-groq-with-gemini-fallback.md)), so a public demo must not let one visitor spend the day's quota. The budget is zero where possible, and AWS is part of the practice stack.

## Options considered

1. **One EC2 instance with Docker Compose:** a `t4g.small` runs FastAPI and Postgres as containers, with Caddy in front for HTTPS. The web app goes on Vercel's free plan.
2. **Render and Neon free tiers:** FastAPI on Render's free plan, Postgres on Neon's free plan, the web app on Vercel. No server to maintain, but Render stops the service after 15 minutes without traffic, the next request waits about a minute, and the paused questions are lost.
3. **ECS Fargate and RDS:** managed containers and a managed database on AWS. The most production-like, but it needs a VPC, a load balancer and more IAM, and costs about US$30 a month or more.

Two related choices were made with it:

- **The browser calls FastAPI directly**, as it does on a laptop, instead of going through Next.js Server Actions with a shared secret. FastAPI would stay on the internet either way, because Vercel has no fixed IP address, so the limits belong in FastAPI.
- **Paused questions stay in memory with a time limit**, instead of moving to a Postgres checkpointer. One process that is always on is enough for a demo.

## Decision

Option 1:

- **Instance:** a new AWS account on the free plan, in `us-east-1`. One `t4g.small` instance (ARM, 2 GB of memory) runs Docker Compose with three containers: Caddy, FastAPI with one worker, and Postgres.
- **HTTPS:** Caddy gets a certificate automatically for a free hostname from sslip.io.
- **Network:** only ports 80 and 443 are open to the internet. The database port is never exposed.
- **Web app:** Vercel's free plan, with `NEXT_PUBLIC_API_URL` set to the API's hostname. The API allows CORS only from the Vercel address.
- **Limits on the public API:**
  - 10 questions per visitor per day, where a visitor is a client IP address as Caddy sees it.
  - 150 questions per day in total.
  - A 90-second deadline per question. The web app gives up after 100 seconds.
- **Paused questions:** they expire after 15 minutes.

## Trade-off

- **A server to maintain:** I run the operating system updates, the disk and the restarts myself. There are no backups, because the data is a public dataset that the seed rebuilds.
- **The free plan is temporary.** It lasts six months or until the credits run out, whichever comes first. After that, the instance costs a few dollars a month.
- **A restart or a deploy forgets every paused question.** The web app then shows "no longer waiting", and the visitor asks again.
- **The limits are approximate.** A visitor can share an IP address with others (an office, a mobile network), or switch IP addresses to get more questions. The total daily limit protects the model quota either way.
- **The instance is ARM**, so the API image must be built for `arm64`.
- **Revisit:**
  - When the free plan ends, either pay for the instance or move the same image to a managed host (option 2).
  - If the demo needs more than one process, paused questions move to a Postgres checkpointer, and the approval claim moves to the database with them (new ADR).
  - If abuse gets past the IP limits, add a captcha or sign-in.

## Consequences

- **New files:**
  - A Dockerfile for the API.
  - A production Compose file with Caddy and a `Caddyfile`.
  - A short deploy guide.
- **Secrets:** they live in a `.env` file on the instance, readable only by its owner, and never in git.
- **New API behavior:**
  - The API counts questions per IP address and per day, and answers 429 with a clear message when a limit is reached.
  - Every question gets a deadline.
  - Old pauses are removed.
  - The API reads the client's IP address from the proxy header that Caddy sets, and trusts that header only from Caddy.
- **The web app:**
  - It shows the 429 message.
  - Its `fetch` has a timeout.
  - It is deployed on Vercel.
- **Announcing the demo is a separate step.** The demo runs without being announced until the rest of the week's work is done.

## Notes

- **2026-12-14, during the deploy ([#31](https://github.com/agustin-1998/data-copilot/issues/31)):**
  - **Region:** the instance runs in `us-east-2` (Ohio), not `us-east-1`. An account on the AWS free plan is tied to one region, and this account got Ohio. The decision does not change: same instance type, same price, and the latency difference is small.
  - **A fourth container:** a one-shot `migrate` service runs the migrations before the API starts. It is the only container with the owner role's password, so the running API never holds a credential that can write.
