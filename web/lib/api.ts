// The client for the /v1 API (#26). The browser calls FastAPI directly: its CORS
// setting allows only this app's origin.
//
// The types are written by hand to mirror AgentReply in
// backend/src/data_copilot/api/schemas.py. If the API changes, change them here too.

export type Status = "answered" | "needs_approval" | "stopped";

/** Every reply has these fields, whatever the status. */
export type AgentReply = {
  thread_id: string;
  status: Status;
  sql: string | null;
  cost: number | null;
  columns: string[];
  rows: unknown[][];
  answer: string | null;
  error: string | null;
};

export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

/** The API's limit: a longer question gets 422. */
export const MAX_QUESTION_LENGTH = 500;

/**
 * How long the page waits for one request. The API gives up on a question at 90 seconds
 * (504); this covers a request that never comes back at all.
 */
export const REQUEST_TIMEOUT_MS = 100_000;

/** What the page shows when a request fails. The details stay in the API's log. */
export const MESSAGES = {
  unavailable: "The model is not available right now. Try again later.",
  notWaiting: "This question is no longer waiting for approval. Ask it again.",
  limitReached: "Today's question limit was reached. Try again tomorrow.",
  tooSlow: "The question took too long. Try again, or ask a simpler question.",
  unreachable: "Could not reach the API. Check your connection and try again.",
  generic: "Something went wrong. Try again.",
} as const;

export type ApiErrorKind = keyof typeof MESSAGES;

/**
 * A request that failed. Its message is ready to show to the user; its kind lets the page
 * decide what to keep on screen.
 */
export class ApiError extends Error {
  readonly kind: ApiErrorKind;

  constructor(kind: ApiErrorKind) {
    super(MESSAGES[kind]);
    this.kind = kind;
  }
}

export function askQuestion(question: string): Promise<AgentReply> {
  return post("/v1/questions", { question });
}

export function sendApproval(threadId: string, approved: boolean): Promise<AgentReply> {
  // 404 here means the pause is gone: already answered, or the API restarted and forgot it.
  return post(`/v1/questions/${encodeURIComponent(threadId)}/approval`, { approved }, "notWaiting");
}

async function post(path: string, body: unknown, notFound: ApiErrorKind = "generic"): Promise<AgentReply> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
  } catch (error) {
    // fetch rejects only when there is no HTTP response: the time ran out, the API is down,
    // or the network failed.
    if (error instanceof DOMException && error.name === "TimeoutError") throw new ApiError("tooSlow");
    throw new ApiError("unreachable");
  }

  if (response.status === 503) throw new ApiError("unavailable");
  if (response.status === 404) throw new ApiError(notFound);
  if (response.status === 429) throw new ApiError("limitReached");
  if (response.status === 504) throw new ApiError("tooSlow");
  if (!response.ok) throw new ApiError("generic");

  try {
    return (await response.json()) as AgentReply;
  } catch {
    throw new ApiError("generic");
  }
}
