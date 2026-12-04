# 0009. Model client: one OpenAI-compatible client for both providers

- **Status:** Accepted
- **Date:** 2026-12-04

> I chose one `ChatOpenAI` client (`langchain-openai`) pointed at Groq's and Gemini's OpenAI-compatible endpoints because both providers then share one SDK and one set of errors, so the retry rule is written once and changing a provider is a settings change; what I pay is Gemini's compatibility layer, which is newer and does not support every OpenAI parameter, and tagging the provider in the traces myself; if we need a feature that only a provider's own API has, I move that provider to its native LangChain integration.

## Context

[ADR 0008](0008-web-app-model-groq-with-gemini-fallback.md) chose Groq as the web app's model and Gemini as the fallback, with a 20-second timeout and one retry only on a rate limit (429), a server error (5xx) or a timeout. Now we need the client library that calls them. The graph only sends chat messages and reads text back: the SQL and a short answer. Each provider's SDK already retries twice by default, so a second retry layer on top would stack and turn one slow call into minutes of waiting.

## Options considered

1. **Native LangChain integrations:** `ChatGroq` (`langchain-groq`) and `ChatGoogleGenerativeAI` (`langchain-google-genai`), wrapped in `.with_retry()` and `.with_fallbacks()`. Provider features and trace tags come for free, but there are two SDKs, two families of exceptions for the retry rule and two retry defaults to turn off.
2. **One `ChatOpenAI` client on both OpenAI-compatible endpoints:** `https://api.groq.com/openai/v1` and `https://generativelanguage.googleapis.com/v1beta/openai/`, with the same `.with_retry()` and `.with_fallbacks()`. One SDK and one set of errors; Gemini's compatibility layer is the weak spot.
3. **LiteLLM:** one interface for many providers, with its own retries and fallbacks. It is a large dependency, brings back a second retry layer, and hides the parts we want to be able to explain.

## Decision

Both providers use `ChatOpenAI` from `langchain-openai`, each with its own base URL, API key and model name from settings. `.with_retry()` retries each provider once and `.with_fallbacks()` switches from Groq to Gemini. The SDK's own retries are off (`max_retries=0`), so `.with_retry()` is the only retry layer.

## Trade-off

- Gemini's OpenAI-compatible endpoint is newer than its native API: Google lists it under `v1beta`, and not every OpenAI parameter works there.
- LangSmith sees both clients as "openai", so we add the provider and the model to each client's trace metadata ourselves.
- We depend on both providers keeping their OpenAI-compatible APIs. Groq's main API is OpenAI-compatible; Gemini's is an extra layer.
- Revisit if we need a feature only a native API offers, or if a provider's compatible endpoint behaves differently from its native one. Then that provider moves to its LangChain integration, in a new ADR.

## Consequences

- New dependency: `langchain-openai`, which brings the `openai` SDK. No Groq or Google SDK.
- The `openai` SDK maps errors by HTTP status, so a 429 from either provider is the same `RateLimitError`. The retry rule is one list: `RateLimitError`, `InternalServerError` and `APITimeoutError`.
- Settings hold `GROQ_API_KEY`, `GEMINI_API_KEY`, both base URLs and both model names; `.env.example` lists the keys with empty values.
- `build_graph` takes a LangChain `Runnable` instead of a `BaseChatModel`, because `.with_fallbacks()` returns a `Runnable`. The tests' scripted model still fits.
- A test counts the calls on a fake rate limit, so a second retry layer cannot come back unnoticed.
- Gemini gets the same single retry as Groq: in the first manual runs its free tier answered 503 "high demand" in about one run of three, and one retry usually gets through.
- One call waits about a minute and a half at worst (two attempts on each provider), and a question makes up to three calls (write the SQL, rewrite it, answer), so about four and a half minutes. The FastAPI endpoint sets its own deadline per question.
- When both providers fail, the caller gets Groq's error, so each provider logs its own error; a bad Gemini key shows up in the log.
