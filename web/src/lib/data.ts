import fs from 'node:fs';
import path from 'node:path';

export type Category = 'ai' | 'semiconductor' | 'both';

export interface Article {
  id: number;
  title: string;
  url: string;
  domain: string;
  source: string;
  author: string | null;
  published_at: string;
  snippet: string;
  category: Category;
  keywords: string[];
}

export interface SiteData {
  generated_at: string | null;
  counts: Partial<Record<Category, number>>;
  sources: string[];
  articles: Article[];
}

const DATA_FILE = path.join(process.cwd(), 'src', 'data', 'articles.json');

/** Data is written by the Python pipeline (`python -m app.run export`). */
export function loadData(): SiteData {
  if (!fs.existsSync(DATA_FILE)) {
    return { generated_at: null, counts: {}, sources: [], articles: [] };
  }
  return JSON.parse(fs.readFileSync(DATA_FILE, 'utf-8')) as SiteData;
}

export function byCategory(articles: Article[], category: 'ai' | 'semiconductor'): Article[] {
  return articles.filter((a) => a.category === category || a.category === 'both');
}

export const CATEGORY_LABEL: Record<Category, string> = {
  ai: 'AI',
  semiconductor: 'Semiconductors',
  both: 'AI × Chips',
};
