import fs from 'node:fs';
import path from 'node:path';

export type Category = 'ai' | 'semiconductor' | 'both';
export type Section = 'research' | 'industry' | 'news';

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
}

export interface SiteData {
  generated_at: string | null;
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
    return { generated_at: null, sources: [], articles: [] };
  }
  const data = JSON.parse(fs.readFileSync(DATA_FILE, 'utf-8')) as SiteData;
  data.articles = (data.articles ?? []).filter((a) => a.section);
  return data;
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
