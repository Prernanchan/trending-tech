// Client-side helpers for the agents backend (FastAPI on Hugging Face Spaces).
// Set PUBLIC_AGENTS_API at build time, e.g. https://<user>-trending-tech-agents.hf.space
export const AGENTS_API: string =
  (import.meta.env.PUBLIC_AGENTS_API as string | undefined) ?? (import.meta.env.DEV ? 'http://localhost:8000' : '');

const esc = (s: string) =>
  s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');

/** Tiny, safe Markdown → HTML for digests and answers (headings, lists, links, bold, italic, [n] cites). */
export function renderMarkdown(md: string): string {
  const inline = (t: string) =>
    esc(t)
      .replace(/\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer">$1</a>')
      .replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>')
      .replace(/\*([^*]+)\*/g, '<em>$1</em>')
      .replace(/\[(\d+)\]/g, '<sup class="cite">[$1]</sup>');
  const out: string[] = [];
  let list = false;
  for (const raw of md.split('\n')) {
    const line = raw.trimEnd();
    const bullet = /^\s*[-*]\s+(.*)/.exec(line);
    if (bullet) {
      if (!list) { out.push('<ul>'); list = true; }
      out.push(`<li>${inline(bullet[1])}</li>`);
      continue;
    }
    if (list) { out.push('</ul>'); list = false; }
    const h = /^(#{1,3})\s+(.*)/.exec(line);
    if (h) out.push(`<h${h[1].length + 1}>${inline(h[2])}</h${h[1].length + 1}>`);
    else if (line.trim()) out.push(`<p>${inline(line)}</p>`);
  }
  if (list) out.push('</ul>');
  return out.join('\n');
}

export interface RunInfo {
  run_id: string;
  latency_s: number;
  llm_calls: number;
  input_tokens: number;
  output_tokens: number;
  cost_usd: number;
  cache_hit: boolean;
  trajectory: string[];
  errors: string[];
}

export function runLine(r: RunInfo): string {
  const path = r.trajectory.map((t) => t.split(':')[1]).join(' → ');
  return `${r.cache_hit ? '⚡ cache hit · ' : ''}${r.latency_s.toFixed(1)}s · ${r.llm_calls} model calls · ` +
    `${r.input_tokens + r.output_tokens} tokens · $${r.cost_usd.toFixed(4)}\n${path}`;
}
