// The page's behaviour against a fake API. fetch is replaced with a stub, so these tests need
// no backend and no model. They find elements the way a user does: by role, label and text.

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { Copilot } from "@/components/copilot";
import { MESSAGES, type AgentReply } from "@/lib/api";

const API = "http://localhost:8000";
const QUESTION = "How much did we sell in October 2017?";
const SQL = "SELECT SUM(price) AS revenue FROM order_items LIMIT 1000";
const THREAD_ID = "6f1c2a7e-0000-4000-8000-000000000001";

function reply(overrides: Partial<AgentReply>): AgentReply {
  return {
    thread_id: THREAD_ID,
    status: "answered",
    sql: SQL,
    cost: 7068,
    columns: [],
    rows: [],
    answer: null,
    error: null,
    ...overrides,
  };
}

const ANSWERED = reply({
  status: "answered",
  columns: ["month", "revenue"],
  rows: [["2017-10-01", 648247.65]],
  answer: "We sold 648,247.65 in October 2017.",
});
const PAUSED = reply({ status: "needs_approval", cost: 335012.4 });
const NOT_APPROVED = reply({ status: "stopped", error: "The query was not approved, so it did not run." });

function json(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

const fetchMock = vi.fn<typeof fetch>();

beforeEach(() => {
  vi.stubGlobal("fetch", fetchMock);
});

afterEach(() => {
  fetchMock.mockReset();
  vi.unstubAllGlobals();
});

async function ask(question = QUESTION) {
  const user = userEvent.setup();
  render(<Copilot />);
  await user.type(screen.getByLabelText("Your question"), question);
  await user.click(screen.getByRole("button", { name: "Ask" }));
  return user;
}

function sentBody(call: number): unknown {
  return JSON.parse(fetchMock.mock.calls[call][1]?.body as string);
}

describe("asking", () => {
  it("shows the answer, the rows and the SQL", async () => {
    fetchMock.mockResolvedValueOnce(json(ANSWERED));

    await ask();

    expect(await screen.findByText(ANSWERED.answer!)).toBeInTheDocument();
    expect(screen.getByRole("columnheader", { name: "revenue" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "648247.65" })).toBeInTheDocument();
    expect(screen.getByText(SQL)).toBeInTheDocument();
    expect(fetchMock.mock.calls[0][0]).toBe(`${API}/v1/questions`);
    expect(sentBody(0)).toEqual({ question: QUESTION });
  });

  it("sends the question without surrounding spaces", async () => {
    fetchMock.mockResolvedValueOnce(json(ANSWERED));

    await ask(`  ${QUESTION}  `);

    expect(sentBody(0)).toEqual({ question: QUESTION });
  });

  it("says so when the query returns no rows", async () => {
    fetchMock.mockResolvedValueOnce(json(reply({ answer: "There were no sales.", columns: ["revenue"] })));

    await ask();

    expect(await screen.findByText("No rows")).toBeInTheDocument();
  });

  it("cannot send a blank question, and stops typing at 500 characters", async () => {
    const user = userEvent.setup();
    render(<Copilot />);
    const box = screen.getByLabelText("Your question");

    await user.type(box, "   ");

    expect(screen.getByRole("button", { name: "Ask" })).toBeDisabled();
    expect(box).toHaveAttribute("maxLength", "500");
  });

  it("keeps columns that share a name apart", async () => {
    // Two columns can share a name, e.g. SELECT a.count, b.count.
    const errors = vi.spyOn(console, "error").mockImplementation(() => {});
    fetchMock.mockResolvedValueOnce(json(reply({ answer: "Two counts.", columns: ["count", "count"], rows: [[1, 2]] })));

    await ask();

    expect(await screen.findAllByRole("columnheader", { name: "count" })).toHaveLength(2);
    expect(screen.getByRole("cell", { name: "1" })).toBeInTheDocument();
    expect(screen.getByRole("cell", { name: "2" })).toBeInTheDocument();
    expect(errors).not.toHaveBeenCalled(); // React reports duplicate keys with console.error
    errors.mockRestore();
  });

  it("rounds long decimals to two places for display", async () => {
    fetchMock.mockResolvedValueOnce(
      json(reply({ answer: "The average score is 4.09.", columns: ["average_score"], rows: [[4.086758958]] })),
    );

    await ask();

    expect(await screen.findByRole("cell", { name: "4.09" })).toBeInTheDocument();
  });

  it("draws the answer's markdown instead of showing its symbols", async () => {
    const answer = "We sold **648,247.65** in October 2017.\n\n- boleto: 19,784\n- voucher: 3,866";
    fetchMock.mockResolvedValueOnce(json(reply({ answer, columns: ["revenue"], rows: [[648247.65]] })));

    await ask();

    expect(await screen.findByText("648,247.65", { selector: "strong" })).toBeInTheDocument();
    expect(screen.getAllByRole("listitem")).toHaveLength(2);
    expect(screen.queryByText(/\*\*/)).not.toBeInTheDocument();
  });

  it("draws no HTML, image or link from the answer, only its words", async () => {
    // The answer is the model's text, so it is untrusted: an image URL could send data to another site.
    const answer =
      'Revenue was 648,247.65 <img src="https://evil.example/a.png"> ' +
      "![chart](https://evil.example/b.png?d=648247) [details](https://evil.example/c)";
    fetchMock.mockResolvedValueOnce(json(reply({ answer, columns: ["revenue"], rows: [[648247.65]] })));

    await ask();

    expect(await screen.findByText(/Revenue was 648,247.65/)).toBeInTheDocument();
    expect(screen.getByText(/details/)).toBeInTheDocument();
    expect(document.querySelector("img")).toBeNull();
    expect(screen.queryByRole("link")).not.toBeInTheDocument();
  });

  it("shows why a question stopped, with its SQL", async () => {
    const error = "I could not write a safe query for this question. Try asking it another way.";
    fetchMock.mockResolvedValueOnce(json(reply({ status: "stopped", error })));

    await ask();

    expect(await screen.findByText(error)).toBeInTheDocument();
    expect(screen.getByText(SQL)).toBeInTheDocument();
  });

  it("asks to try again later when the model is down (503)", async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: "The model is not available right now." }, 503));

    await ask();

    expect(await screen.findByText(MESSAGES.unavailable)).toBeInTheDocument();
  });

  it("says the daily limit is reached (429)", async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: "You reached today's limit of questions." }, 429));

    await ask();

    expect(await screen.findByText(MESSAGES.limitReached)).toBeInTheDocument();
  });

  it("says the question took too long when the API gives up on it (504)", async () => {
    fetchMock.mockResolvedValueOnce(json({ detail: "The question took too long." }, 504));

    await ask();

    expect(await screen.findByText(MESSAGES.tooSlow)).toBeInTheDocument();
  });

  it("gives up after 100 seconds and says the question took too long", async () => {
    // The API's own deadline is 90 seconds; this one covers a request that never comes back.
    const timeout = vi.spyOn(AbortSignal, "timeout");
    fetchMock.mockRejectedValueOnce(new DOMException("The operation timed out.", "TimeoutError"));

    await ask();

    expect(await screen.findByText(MESSAGES.tooSlow)).toBeInTheDocument();
    expect(timeout).toHaveBeenCalledWith(100_000);
    expect(fetchMock.mock.calls[0][1]?.signal).toBe(timeout.mock.results[0].value);
    timeout.mockRestore();
  });

  it("shows a message instead of crashing when the API cannot be reached", async () => {
    fetchMock.mockRejectedValueOnce(new TypeError("Failed to fetch"));

    await ask();

    expect(await screen.findByText(MESSAGES.unreachable)).toBeInTheDocument();
  });
});

describe("approving an expensive query", () => {
  it("shows the SQL and its cost, and runs it on Approve", async () => {
    fetchMock.mockResolvedValueOnce(json(PAUSED)).mockResolvedValueOnce(json(ANSWERED));

    const user = await ask();
    expect(await screen.findByText(/335,012/)).toBeInTheDocument();
    expect(screen.getByText(SQL)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Approve" }));

    expect(await screen.findByText(ANSWERED.answer!)).toBeInTheDocument();
    expect(fetchMock.mock.calls[1][0]).toBe(`${API}/v1/questions/${THREAD_ID}/approval`);
    expect(sentBody(1)).toEqual({ approved: true });
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("sends approved: false on Reject and shows that it did not run", async () => {
    fetchMock.mockResolvedValueOnce(json(PAUSED)).mockResolvedValueOnce(json(NOT_APPROVED));

    const user = await ask();
    await user.click(await screen.findByRole("button", { name: "Reject" }));

    expect(await screen.findByText(NOT_APPROVED.error!)).toBeInTheDocument();
    expect(sentBody(1)).toEqual({ approved: false });
  });

  it("sends one approval when Approve is double-clicked", async () => {
    // The approval stays in flight until the test resolves it, as a slow query would.
    let finish: (response: Response) => void = () => {};
    fetchMock
      .mockResolvedValueOnce(json(PAUSED))
      .mockReturnValueOnce(new Promise<Response>((resolve) => (finish = resolve)));

    const user = await ask();
    const approve = await screen.findByRole("button", { name: "Approve" });
    await user.dblClick(approve);

    expect(approve).toBeDisabled();
    expect(screen.getByRole("button", { name: "Reject" })).toBeDisabled();
    finish(json(ANSWERED));
    expect(await screen.findByText(ANSWERED.answer!)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(2); // the question and one approval
  });

  it("says the question is no longer waiting when the pause is gone (404)", async () => {
    fetchMock
      .mockResolvedValueOnce(json(PAUSED))
      .mockResolvedValueOnce(json({ detail: "There is no paused question for this thread_id." }, 404));

    const user = await ask();
    await user.click(await screen.findByRole("button", { name: "Approve" }));

    expect(await screen.findByText(MESSAGES.notWaiting)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("drops the approval buttons when the approval took too long (504)", async () => {
    fetchMock
      .mockResolvedValueOnce(json(PAUSED))
      .mockResolvedValueOnce(json({ detail: "The question took too long." }, 504));

    const user = await ask();
    await user.click(await screen.findByRole("button", { name: "Approve" }));

    expect(await screen.findByText(MESSAGES.tooSlow)).toBeInTheDocument();
    // The API ends the pause when the approval starts, so a second Approve could only get 404.
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
  });

  it("keeps the pause for a retry when the approval never reaches the API", async () => {
    fetchMock
      .mockResolvedValueOnce(json(PAUSED))
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      .mockResolvedValueOnce(json(ANSWERED));

    const user = await ask();
    await user.click(await screen.findByRole("button", { name: "Approve" }));

    expect(await screen.findByText(MESSAGES.unreachable)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Approve" }));

    expect(await screen.findByText(ANSWERED.answer!)).toBeInTheDocument();
    expect(screen.queryByText(MESSAGES.unreachable)).not.toBeInTheDocument();
  });
});
