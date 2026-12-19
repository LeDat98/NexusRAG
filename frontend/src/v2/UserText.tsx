/**
 * What a person wrote, shown as Markdown (08 §14): the question bubble and the
 * composer's Preview. It is untrusted text, so HTML shows as text, links only
 * go to http(s) and mailto, and images are never loaded (a remote image is a
 * tracking pixel): they show as a link with their alt text.
 */
import { memo, type ReactNode } from "react";
import ReactMarkdown, { type Components } from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";

type Node = { type: string; value?: string; children?: Node[] };

/**
 * As typed: one newline is a line break (not a space), and HTML is text.
 * Code keeps its own lines and is left alone.
 */
export function remarkAsTyped() {
  const walk = (node: Node) => {
    if (!node.children) return;
    const out: Node[] = [];
    for (const child of node.children) {
      if (child.type === "html") {
        out.push({ type: "text", value: child.value ?? "" });
      } else if (child.type === "text" && child.value?.includes("\n")) {
        child.value.split("\n").forEach((part, i) => {
          if (i > 0) out.push({ type: "break" });
          if (part) out.push({ type: "text", value: part });
        });
      } else {
        walk(child);
        out.push(child);
      }
    }
    node.children = out;
  };
  return (tree: Node) => walk(tree);
}

const SAFE_HREF = /^(https?:\/\/|mailto:)/i;

/** A link the bubble may open, or null when it should stay text. */
export function safeHref(href: string | undefined | null): string | null {
  const h = (href ?? "").trim();
  return SAFE_HREF.test(h) ? h : null;
}

const heading = ({ children }: { children?: ReactNode }) => <p className="uh">{children}</p>;

const components: Components = {
  a: ({ href, children }) => {
    const h = safeHref(href);
    return h ? (
      <a className="ext" href={h} target="_blank" rel="noopener noreferrer">
        {children}
      </a>
    ) : (
      <span>{children}</span>
    );
  },
  img: ({ src, alt }) => {
    const h = typeof src === "string" ? safeHref(src) : null;
    const label = `Image: ${alt || "untitled"}`;
    return h ? (
      <a className="ext" href={h} target="_blank" rel="noopener noreferrer">
        {label}
      </a>
    ) : (
      <span>{label}</span>
    );
  },
  h1: heading,
  h2: heading,
  h3: heading,
  h4: heading,
  h5: heading,
  h6: heading,
  table: ({ children }) => (
    <div className="tscroll">
      <table>{children}</table>
    </div>
  ),
};

/** Only $$…$$ is math here: "$5M to $10M" in a question is money, not a formula. */
const MATH = [remarkMath, { singleDollarTextMath: false }] as const;

export const UserText = memo(function UserText({ text }: { text: string }) {
  return (
    <div className="utext">
      <ReactMarkdown
        remarkPlugins={[remarkGfm, MATH as never, remarkAsTyped]}
        rehypePlugins={[rehypeKatex]}
        components={components}
      >
        {text}
      </ReactMarkdown>
    </div>
  );
});
