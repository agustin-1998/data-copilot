// The model's answer. The model writes markdown (bold numbers, short lists, sometimes a table),
// so it is drawn as formatted text instead of showing the ** and | characters.
//
// The answer is untrusted text, like the SQL: only plain formatting is drawn.
// - react-markdown builds React elements and never renders raw HTML, so a <script> in the text stays text.
// - Images and links are dropped, keeping a link's words. The browser loads an image on its own, so an image
//   URL could carry data out to another site; and a sales answer never needs a link.

import Markdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";

// Tailwind resets the browser's default styles, so lists, headings and tables get their classes back here.
const components: Components = {
  p: ({ children }) => <p className="mb-2 last:mb-0">{children}</p>,
  ul: ({ children }) => <ul className="mb-2 list-disc pl-6">{children}</ul>,
  ol: ({ children }) => <ol className="mb-2 list-decimal pl-6">{children}</ol>,
  h1: ({ children }) => <p className="mb-2 font-semibold">{children}</p>,
  h2: ({ children }) => <p className="mb-2 font-semibold">{children}</p>,
  h3: ({ children }) => <p className="mb-2 font-semibold">{children}</p>,
  table: ({ children }) => (
    <div className="mb-2 overflow-auto">
      <table className="text-base">{children}</table>
    </div>
  ),
  th: ({ children }) => <th className="border-b px-2 py-1 text-left font-medium">{children}</th>,
  td: ({ children }) => <td className="border-b px-2 py-1">{children}</td>,
  code: ({ children }) => <code className="rounded bg-muted px-1 text-base">{children}</code>,
};

export function Answer({ text }: { text: string }) {
  return (
    <div className="text-lg">
      <Markdown
        remarkPlugins={[remarkGfm]}
        components={components}
        disallowedElements={["img", "a"]}
        unwrapDisallowed
      >
        {text}
      </Markdown>
    </div>
  );
}
