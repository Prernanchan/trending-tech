# Trending Technology: Project Plan

A website that collects new articles about **AI** and **semiconductors**, links to the original articles, and uses an AI model to give readers short summaries and a view of which topics are trending.

**Constraints:** a tech stack new to the project owner (no Supabase, Render, Vercel or Groq), and **100% free** services.

---

## 0. Site sections

| Section | Content | Sources | Window |
|---|---|---|---|
| 🔬 Research | Papers and corporate research labs | HF Daily Papers, arXiv, Google Research, DeepMind, Microsoft/Apple/IBM Research | 14 days |
| 🏭 Industry Tech | Tech big companies build and use (official blogs) | NVIDIA, Google, AWS, Meta, OpenAI, Hugging Face, Samsung, AMD, Arm, SemiEngineering | 30 days |
| 📰 Big Tech News | Industry news | TechCrunch, The Verge, MIT TR, IEEE Spectrum, Tom's Hardware, EE Times, HN | 7 days |

Each source in `sources.yaml` has a `section`. Every section page can be filtered to AI or Chips.

## 1. Goals

| Goal | What it means |
|---|---|
| Fresh news | New articles appear within a few hours of being published |
| Link, don't copy | We show a title, a short AI summary and a link to the original. We never republish full articles |
| Understand quickly | Each article gets a 2–3 sentence summary, key points and a "why it matters" line |
| Trending | A topic covered by many sources at once is highlighted as trending |
| AI model can change | The summarizer is an interface, so a different free LLM can be swapped in through config |
| Zero cost | Every part runs on a free tier, with no server running all the time |

**Not in the first version:** user accounts, comments, a mobile app, paywalled sources.

---

## 2. Tech stack (all free)

| Part | Tool | Why | Free tier (check before relying on it) |
|---|---|---|---|
| Scheduler and runner | **GitHub Actions** (cron workflow) | Runs the Python pipeline every 3 h. No server to manage | Unlimited minutes for public repos, 2,000 min/month for private ones |
| Pipeline language | **Python 3** | Best libraries for feeds and text | Free |
| Database | **Turso** (cloud SQLite / libSQL) | New, simple, plain SQL, works locally as a file | Free plan with several GB of storage |
| AI summaries | **Google Gemini API** (Flash models, Google AI Studio). Backup: **Cloudflare Workers AI** (open Llama/Mistral models) | Good quality, free, and the backup uses the same Cloudflare account as hosting | Rate-limited free tiers, enough for about 100 articles/day |
| Embeddings (trending) | **fastembed** (runs inside GitHub Actions) | Small local model, no API cost | Free |
| Website | **Astro** (hand-written CSS) | New framework, very fast static pages | Free |
| Site search | **Pagefind** | Search for static sites, no server needed | Free |
| Hosting | **Cloudflare Pages** | Global CDN, auto-deploys from GitHub | Unlimited static requests and bandwidth, 500 builds/month |
| Code and secrets | **GitHub** repo and GitHub Secrets | Stores the API keys safely | Free |

### Why this design is free

There is **no always-on backend**. Every 3 hours:

```
GitHub Actions (cron) ─▶ Python pipeline ─▶ Turso DB ─▶ exports JSON ─▶ Astro builds site ─▶ Cloudflare Pages
```

The site is **static HTML**, rebuilt with fresh data on each run. Static hosting is free and fast, and there is no API server to host, secure or keep running.

Budget check: 8 runs/day × about 5 min = about 40 min/day, about 1,200 min/month. That fits even a private repo's free minutes. 8 deploys/day is about 240/month, under Cloudflare's 500-build limit.

---

## 3. Architecture

```
 ┌──────────────── GitHub Actions (every 3 h) ─────────────────┐
 │                                                             │
 │  1. Collect ─▶ 2. Clean/Dedup ─▶ 3. Summarize ─▶ 4. Trending │
 │  RSS, HN,      URL normalize,    Gemini / CF AI  fastembed  │
 │  arXiv         keyword filter    (free tier)     clustering │
 │                      │                │              │      │
 │                      ▼                ▼              ▼      │
 │               ┌────────────── Turso (SQLite) ─────────────┐ │
 │               └───────────────────────────────────────────┘ │
 │                                   │                         │
 │                        5. Export JSON files                 │
 │                                   │                         │
 │                        6. Astro build + Pagefind index      │
 └───────────────────────────────────┼─────────────────────────┘
                                     ▼
                          Cloudflare Pages (users)
```

### Components

1. **Collector**: reads each source and stores raw articles (title, URL, source, published date, snippet).
2. **Cleaner and dedup**: normalizes URLs (removes `utm_` parameters), skips articles already seen, and keeps only articles on our topics (keyword filter plus the LLM's category label).
3. **Summarizer**: fetches the article text (with `trafilatura`), sends it to the free LLM, and stores the summary, key points, tags and "why it matters".
4. **Trending engine**: embeds articles with fastembed, groups similar ones, scores each group, and saves a ranked trending list.
5. **Exporter**: writes `articles.json`, `trending.json` and `tags.json` into the website's data folder.
6. **Website build**: Astro turns the JSON into pages, and Pagefind builds the search index. Then the site is deployed to Cloudflare Pages.

---

## 4. News sources (starting list)

Check that each feed URL still works before using it. Sources live in `sources.yaml`, so adding one needs no code change.

| Topic | Source | Type |
|---|---|---|
| AI | TechCrunch, AI category | RSS |
| AI | The Verge, AI section | RSS |
| AI | VentureBeat AI | RSS |
| AI | MIT Technology Review | RSS |
| AI | arXiv `cs.AI`, `cs.LG`, `cs.CL` (research papers) | RSS/API |
| AI | Hacker News (Algolia search API, filtered by keyword) | API |
| Semis | IEEE Spectrum (semiconductors topic) | RSS |
| Semis | Tom's Hardware | RSS |
| Semis | EE Times | RSS |
| Semis | SemiEngineering | RSS |
| Both | Google News RSS search (e.g. `"TSMC" OR "Nvidia" OR "chip"`) | RSS |

Free sources only: no paid news APIs.

**Rules:** follow each site's `robots.txt` and terms, send a clear User-Agent, and never store or show full article text publicly (it is used only to make the summary).

---

## 5. Data model (Turso / SQLite)

```
sources        id, name, url, type(rss/api), category(ai/semi/both), active, last_fetched_at

articles       id, source_id, url (unique), url_hash, title, author, published_at,
               fetched_at, snippet, language, status(new/summarized/failed/skipped)

summaries      id, article_id, model_name, summary, key_points (json), why_it_matters,
               tags (json), category(ai/semi), created_at

embeddings     article_id, vector (blob)

clusters       id, label, summary, first_seen, last_seen, article_count, source_count, score
cluster_items  cluster_id, article_id

tags           id, name, slug      (e.g. "LLMs", "GPUs", "EUV", "TSMC", "Nvidia")
article_tags   article_id, tag_id
```

During local development, the same code uses a local `dev.db` SQLite file with no account needed.

---

## 6. Pluggable AI summarizer

```python
class Summarizer(Protocol):
    def summarize(self, title: str, text: str, source: str) -> SummaryResult: ...

@dataclass
class SummaryResult:
    summary: str            # 2–3 sentences, plain language
    key_points: list[str]   # 3–5 bullets
    why_it_matters: str     # 1 sentence
    tags: list[str]
    category: Literal["ai", "semiconductor", "other"]
```

Implementations, selected with `SUMMARIZER=...`:
- `dummy`: uses the first sentences of the article, no AI. Use it while developing.
- `gemini`: the main option, free tier. Note: Google may use free-tier data to improve its models. That is fine for public news articles.
- `cloudflare`: the backup, Cloudflare Workers AI through its REST API (free daily allowance).

**Staying inside the free limits:**
- Summarize each article **once** and keep the result. Never re-summarize.
- Cap new summaries per run (e.g. 40) and queue the rest for the next run.
- Send at most about 2,000 words of article text.
- If the API returns a rate-limit error, wait and retry. If it fails again, leave the article as `new` for the next run.
- If Gemini is unavailable or out of quota, use Cloudflare Workers AI.

The prompt asks for **JSON output** so results can be stored reliably, and every result is saved with `model_name`.

---

## 7. Trending algorithm

1. Embed each article (title and summary) with **fastembed** (a small model such as `BAAI/bge-small-en`).
2. Articles from the last 48 h with cosine similarity above about 0.8 join the same **cluster**.
3. Score each cluster:
   `score = (number of distinct sources) × recency_decay(hours since last article) × (1 + growth in the last 6 h)`
4. The top 5–10 clusters become **"Trending now"**. One LLM call per cluster writes its label and a combined summary.

---

## 8. Website (Astro, static)

Pages are built from the exported JSON:

| Page | Path |
|---|---|
| Home: a "Trending now" strip, then the latest article cards | `/` |
| AI feed | `/ai` |
| Semiconductor feed | `/semiconductors` |
| Trending topic: combined summary and every source covering it | `/topic/[slug]` |
| Tag page | `/tag/[slug]` |
| Search (Pagefind) | `/search` |
| About: how it works and an "AI-generated summaries" note | `/about` |

Each article card shows the title, source, time, summary, key points, tags and a **"Read original →"** link to the publisher.

Free extras for later: an **RSS feed of our summaries** (`@astrojs/rss`), dark mode, and a weekly digest page.

---

## 9. Folder structure

```
Trending_Technology/
├── pipeline/                    # Python
│   ├── app/
│   │   ├── config.py            # settings from env vars
│   │   ├── db.py                # Turso/libSQL connection and schema
│   │   ├── collectors/          # rss.py, hackernews.py, arxiv.py
│   │   ├── pipeline/            # dedup.py, extract.py, trending.py, export.py
│   │   ├── summarizers/         # base.py, dummy.py, gemini.py, cloudflare_ai.py
│   │   └── run.py               # runs every step in order
│   ├── sources.yaml
│   ├── tests/
│   └── requirements.txt
├── web/                         # Astro site
│   ├── src/pages/ ...
│   ├── src/data/                # JSON written by the pipeline
│   └── package.json
├── .github/workflows/
│   └── update.yml               # cron: run the pipeline, build, deploy
├── .env.example
└── PLAN.md
```

**Python libraries:** `feedparser`, `httpx`, `trafilatura`, `libsql` (the Turso client), `google-genai`, `fastembed`, `pydantic`, `pyyaml`, `pytest`.
**Web:** `astro`, `tailwindcss`, `pagefind`, `@astrojs/rss`.
**Deploy:** Cloudflare's `wrangler pages deploy`, run from the GitHub Action.

### Secrets (stored in GitHub Secrets, never in code)
`TURSO_DATABASE_URL`, `TURSO_AUTH_TOKEN`, `GEMINI_API_KEY`, `CLOUDFLARE_API_TOKEN`, `CLOUDFLARE_ACCOUNT_ID`

---

## 10. Roadmap

| Phase | Deliverable | Done when |
|---|---|---|
| **0. Setup** | GitHub repo, folders, Python venv, Astro starter | `python -m app.run --help` and `npm run dev` both work |
| **1. Collector** | RSS collector, dedup, local SQLite | About 100 relevant articles stored with no duplicates |
| **2. Basic site** | JSON export, Astro home page listing articles | Titles and links show on localhost |
| **3. Summarizer** | Interface, the `dummy` summarizer, then Gemini | Cards show a summary, key points and tags |
| **4. Cloud** | Turso DB, GitHub Actions cron, Cloudflare Pages deploy | The live site updates itself every 3 h |
| **5. Trending** | fastembed clustering, topic pages | The "Trending now" strip shows sensible topics |
| **6. Polish** | Pagefind search, tag pages, mobile layout, RSS output | Usable on a phone |
| **7. Extras** | Weekly digest page, more sources, Cloudflare AI fallback | Optional |

---

## 11. Free service options (with the chosen one)

Not used: Supabase, Render, Vercel or Groq (already used before). Free-tier details change, so check each one when signing up.

### Hosting the website (static site)
| Service | Free tier | Verdict |
|---|---|---|
| **Cloudflare Pages** | Unlimited bandwidth, 500 builds/month, fast global CDN | **Chosen**: the most generous, and the same account gives AI and a DB if needed |
| Netlify | About 100 GB bandwidth/month, 300 build minutes | Good alternative, very easy setup |
| GitHub Pages | Free for public repos, soft 100 GB/month bandwidth | Simplest, but no preview deploys |

### Database
| Service | Free tier | Verdict |
|---|---|---|
| **Turso** (libSQL/SQLite) | Several GB of storage, many DBs | **Chosen**: plain SQLite, the same code runs locally on a file |
| Cloudflare D1 (SQLite) | 5 GB, daily read/write limits | Good if everything stays on Cloudflare. Harder to reach from Python |
| Neon (Postgres) | 0.5 GB per project | Good if you want Postgres |
| MongoDB Atlas M0 | 512 MB | Fine, but document DBs suit this data less well |

### Running the pipeline (the "deploy" for the backend)
| Service | Free tier | Verdict |
|---|---|---|
| **GitHub Actions** (cron) | Unlimited on public repos, 2,000 min/month on private | **Chosen**: no server needed, and it also does the site deploy |
| Cloudflare Workers Cron | 100k requests/day | Very light jobs only. Heavy Python libraries (fastembed, trafilatura) won't run there |
| Hugging Face Spaces | Free CPU container | Sleeps when idle, so not reliable for schedules |

### AI summaries
| Service | Free tier | Verdict |
|---|---|---|
| **Google Gemini API** | Free Flash models with rate limits | **Chosen (main)**: good quality, enough for this volume |
| **Cloudflare Workers AI** | Daily free allowance | **Chosen (backup)**: same account as hosting |
| GitHub Models | Free, rate-limited access with a GitHub account | Another backup option |
| OpenRouter (`:free` models) | Free models with daily request limits | Another backup option |
| Ollama (local) | Free, runs on your PC | Only for local testing, can't run in GitHub Actions in practice |

## 12. Accounts to create (all free)

- [ ] GitHub (you probably have one already)
- [ ] Turso: turso.tech
- [ ] Google AI Studio: aistudio.google.com (Gemini API key, main AI)
- [ ] Cloudflare: dash.cloudflare.com (Pages hosting and Workers AI backup)

## 13. Risks and how to handle them

| Risk | Mitigation |
|---|---|
| Free-tier limits change | The LLM can be swapped (Gemini → Cloudflare Workers AI → local Ollama), and the DB is plain SQLite, so moving it is easy |
| GitHub Actions cron runs late or stops | Timing doesn't need to be exact for news. GitHub disables scheduled workflows after 60 days with no repo activity, so the pipeline can commit a small status file to keep the repo active |
| Copyright | Show a summary and a link only, never full text. Credit the source clearly |
| Feeds break | Sources live in config. Log errors per source, and a failure in one source doesn't stop the run |
| Wrong AI summaries | Use a strict prompt that keeps to the article, a low temperature, and an "AI-generated" note |
| Off-topic articles | Keyword filter plus the LLM's category label. Skip anything labeled "other" |
