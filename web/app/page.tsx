// A Server Component: it has no state, so it renders on the server and ships no JavaScript.
// Only Copilot, the interactive part, runs in the browser.

import { Copilot } from "@/components/copilot";

export default function Home() {
  return (
    <main className="mx-auto flex w-full max-w-3xl flex-col gap-8 px-6 py-12">
      <header className="flex flex-col gap-2">
        <h1 className="text-3xl font-semibold tracking-tight">Data Copilot</h1>
        <p className="text-muted-foreground">
          Ask a question about the sales of an e-commerce store (the public Olist dataset, 2016 to 2018). You get the
          answer, the rows and the SQL that produced them. Expensive queries wait for your approval.
        </p>
        {/* A public demo: visitors' free text leaves this site, so they should know before typing. */}
        <p className="text-sm text-muted-foreground">
          Questions are sent to third-party AI models (Groq and Google Gemini) and logged, so do not type personal
          information.
        </p>
      </header>
      <Copilot />
    </main>
  );
}
