# 0008. Web app model: Groq's free tier with a Gemini fallback

- **Status:** Accepted
- **Date:** 2026-12-03

> I chose Groq's free tier (`gpt-oss-120b`) as the web app's model, with Gemini Flash-Lite's free tier as the fallback, because it costs nothing and the fallback is at another provider, so one provider's quota or outage does not stop the demo; what I pay is small daily quotas, eval runs split into batches, and limits the providers can change without notice; if the free limits drop or the evals show the SQL is not good enough, I move to a small paid model (Claude Haiku 5.5) with a hard monthly spend cap, and keep Groq as the fallback.

## Context

The web app's LangGraph agent calls a free-tier model API: there is no budget for a paid API, and the owner's subscription never serves other people ([ADR 0001](0001-llm-strategy-two-entry-points.md)). Free tiers change often. By December 2026, Cerebras had ended its free tier, Gemini had cut Flash to about 20 requests a day, and Groq had retired Llama 3.3 70B. One question costs about 5K to 9K tokens: the semantic layer alone is about 2,500, and a question takes up to three calls (write the SQL, rewrite it once if the validator rejects it, answer). The limits below were checked on 2026-12-03.

## Options considered

1. **Groq first, Gemini Flash-Lite as the fallback:** `gpt-oss-120b` on Groq (30 requests a minute, 1,000 a day, 8K tokens a minute, 200K tokens a day); Flash-Lite (about 500 requests a day) when Groq fails. No cost.
2. **OpenRouter with a one-time 10 USD credit:** its free models rise to 1,000 requests a day behind one API, and OpenRouter falls back between models itself. One intermediary is a single point of failure, and free models come and go.
3. **Claude Haiku 5.5, paid, with a spend cap, and Groq as the fallback:** about 0.002 USD a question, stable limits. It needs a card and a budget, which ADR 0001 rules out.

## Decision

The agent writes SQL with `openai/gpt-oss-120b` on Groq's free tier. Each call has a 20-second timeout and one retry after a short wait, only on a rate limit (429), a server error (5xx) or a timeout; a 400 is not retried, because the same request fails the same way. If the retry fails too, that call goes to Gemini Flash-Lite on Google's free tier.

## Trade-off

- Small quotas: Groq's 200K tokens a day is about 25 to 40 questions, and one question with a rewrite comes close to the 8K-tokens-a-minute limit, so the fallback will fire in normal use, not only during outages.
- A run of the 50 evals uses about 350K tokens, more than one day on Groq. Evals run in batches, and the eval score must count only answers from the primary model.
- Two models write SQL in different ways, so answer quality changes when the fallback answers. The validator checks both the same way ([ADR 0007](0007-sql-validation-with-sqlglot.md)).
- Free-tier prompts may be used by the provider to improve its models. The prompts carry no personal data ([ADR 0005](0005-hide-personal-data-with-column-grants.md)).
- Revisit if the free limits drop (one unconfirmed report says Groq goes to 100 requests a day on 2026-12-14) or if the evals show the SQL is not good enough. Then a paid Claude Haiku 5.5 with a monthly cap, in a new ADR that supersedes the free-tier part of ADR 0001.

## Consequences

- The model names and the two API keys come from settings: `.env.example` lists `GROQ_API_KEY` and `GEMINI_API_KEY` with empty values, and changing a model is a settings change, not a code change.
- Every model call is traced in LangSmith with its provider, model, latency and tokens, so each answer shows which model wrote it and the week 3 dashboard can count fallbacks.
- Tests and CI use a fake model and never call a real provider, so they do not spend the quota.
- The demo still needs its own daily limit per visitor (ADR 0001); the number is set with the API.
- The owner creates both API keys and puts them in `.env`.
