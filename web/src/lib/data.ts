import fs from 'node:fs';
import path from 'node:path';

export type Category = 'ai' | 'semiconductor' | 'both';
export type Section = 'research' | 'industry' | 'news';

/** AI notes written by the pipeline's summarizer; null until written. */
export interface Summary {
  text: string;
  key_points: string[];
  why_it_matters: string;
  /** "article" = the full page was read; "excerpt" = only the feed's excerpt was available. */
  basis: 'article' | 'excerpt';
  /** e.g. "gemini/gemini-2.5-flash" */
  model: string;
}

export interface Article {
  id: number;
  title: string;
  url: string;
  domain: string;
  source: string;
  section: Section;
  author: string | null;
  published_at: string;
  snippet: string;
  category: Category;
  keywords: string[];
  /** Importance score from the pipeline (higher = more important). */
  score: number;
  /** 1–10 if this is one of the section's top picks, else null. */
  top_rank: number | null;
  /** Number of different sources that ran this story. */
  coverage: number;
  /** Hugging Face upvotes or Hacker News points. */
  popularity: number | null;
  also_covered_by: { source: string; url: string }[];
  summary: Summary | null;
  /** AI importance rating 1–5, null until summarized. */
  importance: number | null;
}

export interface SiteData {
  generated_at: string | null;
  /** Ids of the top stories across all sections, best first. */
  home_top: number[];
  sources: string[];
  articles: Article[];
}

export interface SectionInfo {
  id: Section;
  href: string;
  icon: string;
  title: string;
  short: string;
  tagline: string;
  description: string;
}

/** The three sections of the site, in display order. */
export const SECTIONS: SectionInfo[] = [
  {
    id: 'research',
    href: '/research',
    icon: '🔬',
    title: 'Research',
    short: 'Research',
    tagline: 'Papers & breakthroughs shaping the industry',
    description:
      'The most-discussed research papers of the day and new work from industry labs: Google Research, DeepMind, Microsoft, Apple, IBM and arXiv.',
  },
  {
    id: 'industry',
    href: '/industry',
    icon: '🏭',
    title: 'Industry Tech',
    short: 'Industry Tech',
    tagline: 'What big tech is building & deploying',
    description:
      'Straight from the companies: the technology, chips, models and platforms that NVIDIA, Google, AWS, Meta, OpenAI, Samsung, AMD and Arm are shipping and using.',
  },
  {
    id: 'news',
    href: '/news',
    icon: '📰',
    title: 'Big Tech News',
    short: 'News',
    tagline: 'Deals, launches, policy & the business of tech',
    description:
      'The latest news on the big tech industry from TechCrunch, The Verge, MIT Technology Review, IEEE Spectrum, Tom’s Hardware, EE Times and Hacker News.',
  },
];

export const CATEGORY_LABEL: Record<Category, string> = {
  ai: 'AI',
  semiconductor: 'Chips',
  both: 'AI × Chips',
};

const DATA_FILE = path.join(process.cwd(), 'src', 'data', 'articles.json');

/** Data is written by the Python pipeline (`python -m app.run export`). */
export function loadData(): SiteData {
  if (!fs.existsSync(DATA_FILE)) {
    return { generated_at: null, home_top: [], sources: [], articles: [] };
  }
  const data = JSON.parse(fs.readFileSync(DATA_FILE, 'utf-8')) as SiteData;
  data.articles = (data.articles ?? [])
    .filter((a) => a.section)
    .map((a) => ({
      ...a,
      summary: a.summary ?? null,
      importance: a.importance ?? null,
      score: a.score ?? 0,
      top_rank: a.top_rank ?? null,
      coverage: a.coverage ?? 1,
      popularity: a.popularity ?? null,
      also_covered_by: a.also_covered_by ?? [],
    }));
  data.home_top = data.home_top ?? [];
  return data;
}

/** Split a section into its ranked top picks and everything else (newest first). */
export function splitTop(articles: Article[]): { top: Article[]; rest: Article[] } {
  const top = articles.filter((a) => a.top_rank).sort((a, b) => a.top_rank! - b.top_rank!);
  const rest = articles
    .filter((a) => !a.top_rank)
    .sort((a, b) => b.published_at.localeCompare(a.published_at));
  return { top, rest };
}

export function sectionOf(id: Section): SectionInfo {
  return SECTIONS.find((s) => s.id === id)!;
}

export function bySection(articles: Article[], section: Section): Article[] {
  return articles.filter((a) => a.section === section);
}

export function sourceCount(articles: Article[]): number {
  return new Set(articles.map((a) => a.source)).size;
}

export function isPaper(article: Article): boolean {
  return article.domain === 'arxiv.org';
}
