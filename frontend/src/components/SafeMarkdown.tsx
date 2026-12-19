import type { ReactNode } from "react";

interface SafeMarkdownProps {
  content: string;
}

const SAFE_URL_RE = /^https?:\/\//i;
const NUMERIC_CELL_RE = /^[+-]?\s*(₹|INR|\$|€)?\s*[\d,.]+\s*(%|x|h|d|days?|hrs?|yrs?)?$/i;

function renderInline(text: string, keyPrefix: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  // Matches: **bold**, *italic*, `code`, [label](url)
  const tokenRe =
    /(\*\*[^*\n]+\*\*|`[^`\n]+`|\[[^\]\n]+\]\([^)\s]+\)|\*[^*\n]+\*)/g;
  let lastIndex = 0;
  let match: RegExpExecArray | null;
  let tokenIdx = 0;

  while ((match = tokenRe.exec(text)) !== null) {
    if (match.index > lastIndex) {
      nodes.push(text.slice(lastIndex, match.index));
    }

    const token = match[0];
    const key = `${keyPrefix}-${tokenIdx++}`;

    if (token.startsWith("**") && token.endsWith("**")) {
      const inner = token.slice(2, -2);
      const isAmount = NUMERIC_CELL_RE.test(inner.trim()) || inner.includes("₹");
      nodes.push(
        <strong
          key={key}
          className={`font-semibold text-[var(--text-primary)] ${
            isAmount ? "font-num" : ""
          }`}
        >
          {inner}
        </strong>,
      );
    } else if (token.startsWith("`") && token.endsWith("`")) {
      nodes.push(
        <code
          key={key}
          className="rounded border border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-1.5 py-0.5 font-mono text-[0.88em] text-[var(--accent-mint-text)]"
        >
          {token.slice(1, -1)}
        </code>,
      );
    } else if (token.startsWith("[")) {
      const linkMatch = /^\[([^\]]+)\]\(([^)]+)\)$/.exec(token);
      if (linkMatch && SAFE_URL_RE.test(linkMatch[2])) {
        nodes.push(
          <a
            key={key}
            href={linkMatch[2]}
            target="_blank"
            rel="noopener noreferrer"
            className="text-[var(--accent-mint-text)] underline decoration-dotted underline-offset-2 hover:opacity-80"
          >
            {linkMatch[1]}
          </a>,
        );
      } else {
        nodes.push(token);
      }
    } else if (token.startsWith("*") && token.endsWith("*")) {
      nodes.push(
        <em key={key} className="italic">
          {token.slice(1, -1)}
        </em>,
      );
    } else {
      nodes.push(token);
    }

    lastIndex = match.index + token.length;
  }

  if (lastIndex < text.length) {
    nodes.push(text.slice(lastIndex));
  }

  return nodes;
}

function splitTableRow(line: string): string[] {
  const trimmed = line.trim().replace(/^\|/, "").replace(/\|$/, "");
  return trimmed.split("|").map((cell) => cell.trim());
}

function isTableSeparator(line: string): boolean {
  const trimmed = line.trim();
  if (!trimmed.includes("|")) return false;
  const cells = splitTableRow(trimmed);
  return (
    cells.length > 0 &&
    cells.every((cell) => /^:?-{2,}:?$/.test(cell.trim()))
  );
}

export function SafeMarkdown({ content }: SafeMarkdownProps) {
  const lines = content.replace(/\r\n/g, "\n").split("\n");
  const blocks: ReactNode[] = [];
  let i = 0;

  while (i < lines.length) {
    const rawLine = lines[i];
    const line = rawLine.trim();

    if (!line) {
      i++;
      continue;
    }

    // Fenced code block
    if (line.startsWith("```")) {
      const codeLines: string[] = [];
      const lang = line.slice(3).trim();
      i++;
      while (i < lines.length && !lines[i].trim().startsWith("```")) {
        codeLines.push(lines[i]);
        i++;
      }
      i++; // skip closing fence
      blocks.push(
        <div
          key={`code-${i}`}
          className="my-2 overflow-hidden rounded-xl border border-[var(--border-hairline)] bg-[var(--bg-canvas)]"
        >
          {lang && (
            <div className="border-b border-[var(--border-hairline)] bg-[var(--bg-subtle)] px-3 py-1 font-mono text-[10px] uppercase tracking-wider text-[var(--text-muted)]">
              {lang}
            </div>
          )}
          <pre className="overflow-x-auto p-3 font-mono text-[11px] leading-relaxed text-[var(--text-primary)] sg-scroll">
            <code>{codeLines.join("\n")}</code>
          </pre>
        </div>,
      );
      continue;
    }

    // GFM pipe table
    if (
      line.includes("|") &&
      i + 1 < lines.length &&
      isTableSeparator(lines[i + 1])
    ) {
      const headers = splitTableRow(line);
      i += 2; // skip header & separator
      const rows: string[][] = [];
      while (
        i < lines.length &&
        lines[i].trim().includes("|") &&
        lines[i].trim() !== ""
      ) {
        rows.push(splitTableRow(lines[i]));
        i++;
      }

      blocks.push(
        <div
          key={`tbl-${i}`}
          className="my-2.5 overflow-x-auto rounded-xl border border-[var(--border-hairline)] sg-scroll"
        >
          <table className="w-full border-collapse text-left text-xs">
            <thead className="bg-[var(--bg-subtle)]">
              <tr>
                {headers.map((head, hIdx) => (
                  <th
                    key={hIdx}
                    className="whitespace-nowrap border-b border-[var(--border-hairline)] px-3 py-2 font-semibold text-[var(--text-primary)]"
                  >
                    {renderInline(head, `th-${i}-${hIdx}`)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody className="divide-y divide-[var(--border-hairline)] bg-[var(--bg-surface)]">
              {rows.map((row, rIdx) => (
                <tr
                  key={rIdx}
                  className="hover:bg-[var(--bg-subtle)]/40 transition-colors"
                >
                  {headers.map((_, cIdx) => {
                    const cell = row[cIdx] ?? "";
                    const plain = cell.replace(/\*\*/g, "").trim();
                    const isNum =
                      NUMERIC_CELL_RE.test(plain) || /^[-+]?₹/.test(plain);
                    return (
                      <td
                        key={cIdx}
                        className={`px-3 py-2 text-[var(--text-primary)] ${
                          isNum
                            ? "whitespace-nowrap text-right font-num"
                            : "align-top"
                        }`}
                      >
                        {renderInline(cell, `td-${i}-${rIdx}-${cIdx}`)}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }

    // Horizontal rule
    if (/^([-*_]){3,}$/.test(line)) {
      blocks.push(
        <hr
          key={`hr-${i}`}
          className="my-3 border-t border-[var(--border-hairline)]"
        />,
      );
      i++;
      continue;
    }

    // Headings
    const headingMatch = /^(#{1,6})\s+(.+)$/.exec(line);
    if (headingMatch) {
      const level = headingMatch[1].length;
      const text = headingMatch[2];
      const cls =
        level === 1
          ? "mt-3 mb-1.5 text-sm font-bold text-[var(--text-primary)]"
          : level === 2
            ? "mt-3 mb-1 text-[13px] font-semibold text-[var(--text-primary)]"
            : "mt-2.5 mb-1 text-xs font-semibold uppercase tracking-wide text-[var(--text-muted)]";
      blocks.push(
        <h3 key={`h-${i}`} className={cls}>
          {renderInline(text, `h-${i}`)}
        </h3>,
      );
      i++;
      continue;
    }

    // Blockquote
    if (line.startsWith(">")) {
      const quoteLines: string[] = [];
      while (i < lines.length && lines[i].trim().startsWith(">")) {
        quoteLines.push(lines[i].trim().replace(/^>\s?/, ""));
        i++;
      }
      blocks.push(
        <blockquote
          key={`bq-${i}`}
          className="my-2 border-l-2 border-[var(--accent-mint)] bg-[var(--accent-mint-bg)]/40 py-1.5 pl-3 pr-2 text-xs leading-relaxed text-[var(--text-primary)]"
        >
          {renderInline(quoteLines.join(" "), `bq-${i}`)}
        </blockquote>,
      );
      continue;
    }

    // Unordered list
    if (/^[-*+]\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^[-*+]\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^[-*+]\s+/, ""));
        i++;
      }
      blocks.push(
        <ul key={`ul-${i}`} className="my-1.5 space-y-1.5 pl-4 list-disc">
          {items.map((item, idx) => (
            <li
              key={idx}
              className="text-[13px] leading-relaxed text-[var(--text-primary)] marker:text-[var(--accent-mint)]"
            >
              {renderInline(item, `ul-${i}-${idx}`)}
            </li>
          ))}
        </ul>,
      );
      continue;
    }

    // Ordered list
    if (/^\d+\.\s+/.test(line)) {
      const items: string[] = [];
      while (i < lines.length && /^\d+\.\s+/.test(lines[i].trim())) {
        items.push(lines[i].trim().replace(/^\d+\.\s+/, ""));
        i++;
      }
      blocks.push(
        <ol key={`ol-${i}`} className="my-1.5 space-y-1.5 pl-4 list-decimal">
          {items.map((item, idx) => (
            <li
              key={idx}
              className="text-[13px] leading-relaxed text-[var(--text-primary)] marker:font-num marker:text-[var(--accent-mint-text)]"
            >
              {renderInline(item, `ol-${i}-${idx}`)}
            </li>
          ))}
        </ol>,
      );
      continue;
    }

    // Paragraph (collect consecutive plain lines)
    const paraLines: string[] = [];
    while (
      i < lines.length &&
      lines[i].trim() !== "" &&
      !lines[i].trim().startsWith("```") &&
      !/^#{1,6}\s+/.test(lines[i].trim()) &&
      !lines[i].trim().startsWith(">") &&
      !/^[-*+]\s+/.test(lines[i].trim()) &&
      !/^\d+\.\s+/.test(lines[i].trim()) &&
      !/^([-*_]){3,}$/.test(lines[i].trim()) &&
      !(
        lines[i].trim().includes("|") &&
        i + 1 < lines.length &&
        isTableSeparator(lines[i + 1])
      )
    ) {
      paraLines.push(lines[i].trim());
      i++;
    }

    if (paraLines.length === 0) {
      paraLines.push(lines[i].trim());
      i++;
    }

    blocks.push(
      <p
        key={`p-${i}`}
        className="my-1.5 text-[13px] leading-relaxed text-[var(--text-primary)]"
      >
        {renderInline(paraLines.join(" "), `p-${i}`)}
      </p>,
    );
  }

  return <div className="space-y-1 break-words">{blocks}</div>;
}
