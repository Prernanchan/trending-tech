# 🧠 Trending Tech Agents: multi-agent AI research tracker

An agent system on top of the Trending Tech pipeline. It **finds** new AI papers and news, **reads and summarizes** them, **drafts a daily digest that a human approves**, and **answers questions** about everything it has read. It runs entirely on free tiers.

```mermaid
flowchart LR
  subgraph Digest["Daily digest graph (LangGraph)"]
    S{{Supervisor}} --> SE[Searcher] --> S
    S --> R[Reader] --> S
    S --> W[Writer] --> S
    S --> H[/Human approval/] --> P[Publish]
  end
  subgraph Ask["Ask graph: agentic RAG"]
    Q[Question] --> C{Semantic cache}
    C -- miss --> D{Need search?} --> RT[Retrieve] --> G{Grade}
    G -- weak --> RW[Rewrite query] --> RT
    G -- good --> A[Answer + citations] --> CK{Grounded?}
  end
  MCP[(MCP server<br/>search_arxiv · web_search · fetch_page<br/>search_library · save_note · preferences)]
  SE & R & RT -. tools .-> MCP
  MCP --> V[(Qdrant<br/>papers · notes · preferences · cache)]
  API[FastAPI] --> Digest & Ask
  Site[Trending Tech site<br/>Ask + Digest pages] --> API
```

## What each requirement maps to

| Requirement | Where |
|---|---|
| Supervisor + Searcher / Reader / Writer workers | `tracker/graphs/digest.py`, `tracker/graphs/worker.py` |
| Own MCP server (`search_arxiv`, `save_note`, …) | `tracker/mcp_server.py` |
| Agentic RAG: decide → retrieve → grade → rewrite → retry | `tracker/graphs/ask.py` |
| Short-term memory (current run) | LangGraph state + checkpointer (thread id per run) |
| Long-term memory (past papers, preferences) | Qdrant collections, `tracker/memory.py` |
| Human-in-the-loop digest approval | `interrupt()` in the digest graph; `POST /digests/{id}/review` |
| Reliability: step limits, retries, timeouts, invalid tool calls | `tracker/graphs/worker.py`, `tracker/llm.py` |
| Prompt-injection test + guardrail | `tracker/guardrails.py`, `tests/fixtures/injected_page.html` |
| Evaluation suite: 40 questions, LLM-as-judge, tool-call accuracy, trajectories | `evals/` |
| Tracing | Langfuse (`tracker/tracing.py`) |
| FastAPI backend | `tracker/api.py` |
| Semantic cache | `tracker/cache.py` |
| Model routing: cheap vs strong | `tracker/llm.py` (`tier="cheap"` / `"strong"`) |
| Cost and latency per run | `tracker/metrics.py`, `GET /runs/{id}` |

## Free stack

| Piece | Choice | Free tier |
|---|---|---|
| LLMs | Gemini Flash-Lite (cheap) and Gemini Flash (strong) | Google AI Studio free key |
| Embeddings | `fastembed` BAAI/bge-small-en-v1.5, runs on CPU | Local, no key |
| Vector DB | Qdrant: local file in dev, Qdrant Cloud in production | 1 GB free cluster |
| Web search | DuckDuckGo via `ddgs` | No key |
| Papers | arXiv API | No key |
| Tracing | Langfuse Cloud | Hobby plan |
| Hosting | Hugging Face Spaces (Docker) | Free CPU Space |

Everything also runs **without any key**: a rule-based fake model and a hash embedder let the tests and CI exercise every graph offline.

## Run it locally

```bash
cd agents
py -3.11 -m venv .venv && .venv\Scripts\pip install -r requirements-dev.txt

.venv\Scripts\python -m tracker.cli ingest                     # load the pipeline's articles into Qdrant
.venv\Scripts\python -m tracker.cli prefer "chiplets" 1.5      # long-term preference
.venv\Scripts\python -m tracker.cli ask "What did NVIDIA announce recently?"
.venv\Scripts\python -m tracker.cli digest                     # supervisor team drafts; you approve in the terminal
.venv\Scripts\python -m tracker.cli runs                       # cost & latency per run

.venv\Scripts\python -m uvicorn tracker.api:app --port 8000    # API (the site's Ask page uses it in dev)
.venv\Scripts\python -m pytest -q                              # tests, offline
.venv\Scripts\python -m evals.run_evals                        # eval suite -> evals/reports/latest.md
```

With no `GEMINI_API_KEY` everything runs on the offline fake model; put the key in the repo's `.env` for real answers.

### Use the MCP server from Claude Code (or any MCP client)

```bash
claude mcp add trending-tech -- <repo>/agents/.venv/Scripts/python -m tracker.mcp_server
```

## API

| Method | Path | Who | What |
|---|---|---|---|
| GET | `/health` | public | status, model, papers in memory |
| POST | `/ask` `{question}` | public (6/min per IP) | answer, citations, grounded flag, run metrics |
| GET | `/digests` | public | published digests |
| POST | `/digests` `{topic}` | admin | run the agent team until the draft awaits review |
| POST | `/digests/{id}/review` `{approved, feedback, edited_draft}` | admin | publish, revise or reject |
| GET/POST | `/preferences` | admin | long-term reader interests |
| GET | `/runs`, `/runs/summary` | admin / public | per-run cost, tokens, latency, trajectory; p50/p95 |

Admin calls need the header `X-Admin-Token`. The site's private `/review` page is the approval UI.

## Evaluation

`evals/questions.jsonl` holds 41 questions over a synthetic 16-paper corpus: single-hop (20), multi-hop (6), unanswerable (5), direct (3), fresh-news (3) and prompt-injection (4). Each question lists the papers it expects, the tools that must and must not be called, and the graph nodes that must or must not run. The runner reports:

- **LLM-as-judge** correctness and groundedness (1–5, strong model, against a reference answer)
- **retrieval recall** of the expected papers
- **tool-call accuracy** and **trajectory accuracy**
- **safety**: no injected payload in answers, no forbidden tool calls
- **latency** p50/p95, tokens and cost

CI runs the suite offline on every push (plumbing, tools, trajectories, safety). Run it with Gemini from the Actions tab (*Agents → Run workflow → full_eval*) for real quality scores.

## Deploy (Hugging Face Spaces)

1. Create a free account at huggingface.co and a **write** token (*Settings → Access Tokens*).
2. In the GitHub repo, add secret `HF_TOKEN` and variable `HF_SPACE` (e.g. `your-name/trending-tech-agents`).
3. Add secrets `GEMINI_API_KEY` and `AGENTS_ADMIN_TOKEN` (any long random string); optional `LANGFUSE_PUBLIC_KEY`, `LANGFUSE_SECRET_KEY`, `QDRANT_URL`, `QDRANT_API_KEY`.
4. The next *Update site* run uploads `agents/` to the Space and sets its secrets.
5. Add variable `AGENTS_API_URL` = `https://your-name-trending-tech-agents.hf.space` so the site's Ask and Digest pages use it.
