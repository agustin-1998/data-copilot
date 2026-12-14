"use client";

// The interactive part of the page: the question box, and the reply with its approval buttons.
// It holds all the state; the components in reply.tsx only draw it.

import { useState, type FormEvent } from "react";

import { Reply } from "@/components/reply";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { ApiError, askQuestion, MAX_QUESTION_LENGTH, sendApproval, type AgentReply } from "@/lib/api";

export function Copilot() {
  const [question, setQuestion] = useState("");
  const [reply, setReply] = useState<AgentReply | null>(null);
  const [error, setError] = useState<string | null>(null);
  // True while a request is in flight. It disables every button, so a double click sends one request.
  const [busy, setBusy] = useState(false);

  // Runs one request. Its reply replaces the one on screen; an error shows above it.
  async function send(request: () => Promise<AgentReply>) {
    setBusy(true);
    setError(null);
    try {
      setReply(await request());
    } catch (caught) {
      const failure = caught instanceof ApiError ? caught : new ApiError("generic");
      // A 404 says the pause is gone, and so does a timeout: the API ends the pause when the
      // approval starts. After any other error the question may still be waiting (the request
      // may never have reached the API), so the buttons stay for a retry.
      if (failure.kind === "notWaiting" || failure.kind === "tooSlow") setReply(null);
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  function ask(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy || question.trim() === "") return;
    setReply(null); // a new question replaces the last one
    void send(() => askQuestion(question.trim()));
  }

  function decide(approved: boolean) {
    if (busy || reply === null) return;
    const threadId = reply.thread_id;
    void send(() => sendApproval(threadId, approved));
  }

  return (
    <div className="flex flex-col gap-6">
      <form onSubmit={ask} className="flex flex-col gap-2">
        <label htmlFor="question" className="text-sm font-medium">
          Your question
        </label>
        <Textarea
          id="question"
          value={question}
          onChange={(event) => setQuestion(event.target.value)}
          maxLength={MAX_QUESTION_LENGTH}
          placeholder="How much did we sell in October 2017?"
          rows={3}
        />
        <div className="flex items-center justify-between">
          <span className="text-xs text-muted-foreground">
            {question.length}/{MAX_QUESTION_LENGTH}
          </span>
          <Button type="submit" disabled={busy || question.trim() === ""}>
            {busy ? "Working…" : "Ask"}
          </Button>
        </div>
      </form>

      <div aria-live="polite" className="flex flex-col gap-6">
        {error && (
          <Alert variant="destructive">
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        )}
        {reply && <Reply reply={reply} busy={busy} onDecide={decide} />}
      </div>
    </div>
  );
}
