// Draws one reply from the API: the answer, the paused query with its approval buttons,
// or the reason the question stopped. No state here: Copilot owns it.

import { Answer } from "@/components/answer";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import type { AgentReply } from "@/lib/api";

type ReplyProps = {
  reply: AgentReply;
  busy: boolean;
  onDecide: (approved: boolean) => void;
};

export function Reply({ reply, busy, onDecide }: ReplyProps) {
  switch (reply.status) {
    case "answered":
      return (
        <>
          {reply.answer && <Answer text={reply.answer} />}
          <ResultTable columns={reply.columns} rows={reply.rows} />
          {reply.sql && <SqlPanel sql={reply.sql} />}
        </>
      );
    case "needs_approval":
      return (
        <>
          <Alert>
            <AlertTitle>This query is expensive</AlertTitle>
            <AlertDescription>
              Postgres estimates a cost of {formatCost(reply.cost)}. Read the SQL and decide whether it runs.
            </AlertDescription>
          </Alert>
          {reply.sql && <SqlPanel sql={reply.sql} />}
          <div className="flex gap-2">
            <Button onClick={() => onDecide(true)} disabled={busy}>
              Approve
            </Button>
            <Button variant="outline" onClick={() => onDecide(false)} disabled={busy}>
              Reject
            </Button>
          </div>
        </>
      );
    case "stopped":
      return (
        <>
          <Alert variant="destructive">
            <AlertTitle>The question stopped</AlertTitle>
            <AlertDescription>{reply.error}</AlertDescription>
          </Alert>
          {reply.sql && <SqlPanel sql={reply.sql} />}
        </>
      );
  }
}

function ResultTable({ columns, rows }: { columns: string[]; rows: unknown[][] }) {
  if (rows.length === 0) {
    return <p className="text-sm text-muted-foreground">No rows</p>;
  }
  return (
    // Long results scroll inside this box, so the SQL stays on screen below it.
    <div className="max-h-96 overflow-auto rounded-lg border">
      <Table>
        <TableHeader>
          <TableRow>
            {/* Keyed by position: two columns can share a name (SELECT a.count, b.count). */}
            {columns.map((column, index) => (
              <TableHead key={index}>{column}</TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row, rowIndex) => (
            <TableRow key={rowIndex}>
              {row.map((value, columnIndex) => (
                <TableCell key={columnIndex}>{formatCell(value)}</TableCell>
              ))}
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

function SqlPanel({ sql }: { sql: string }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>SQL</CardTitle>
      </CardHeader>
      <CardContent>
        <pre className="text-sm break-words whitespace-pre-wrap">
          <code>{sql}</code>
        </pre>
      </CardContent>
    </Card>
  );
}

function formatCell(value: unknown): string {
  if (value === null) return "NULL";
  // Display only: at most two decimals, and no thousands separator, so a year stays 2017.
  if (typeof value === "number") {
    return value.toLocaleString("en-US", { maximumFractionDigits: 2, useGrouping: false });
  }
  return String(value);
}

function formatCost(cost: number | null): string {
  return cost === null ? "unknown" : Math.round(cost).toLocaleString("en-US");
}
