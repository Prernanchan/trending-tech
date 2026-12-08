/**
 * The author's note on the welcome page. Edit freely: this is the only file to change.
 * `{sources}` in a paragraph is replaced with the live number of sources.
 */
export const AUTHOR = {
  name: 'Prerna Pandey',
  role: 'Creator of Trending Tech',
  // Optional: put a square photo in web/public/ (e.g. public/me.jpg) and set photo: '/me.jpg'
  photo: '' as string,
  greeting: 'A note before you dive in',
  paragraphs: [
    'Hi, I’m {name}.',
    'I built Trending Tech because keeping up with AI and semiconductors had turned into a full-time job: dozens of tabs, endless newsletters, and the constant feeling that I was missing the one story that actually mattered.',
    'So I made the page I wanted to read every morning. Every three hours it reads {sources} trusted sources and sorts what it finds into three places: the research the industry is reading, the technology big companies are actually shipping, and the news moving the business.',
    'Every item links to its original publisher. Think of this site as a map, not a replacement. Soon, short AI-written summaries will tell you in a few lines why each story matters.',
    'I hope it saves you time. If you have an idea or a source I should add, I’d love to hear it.',
  ],
  signoff: 'Happy reading,',
};

export function initials(name: string): string {
  return name
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((w) => w[0]!.toUpperCase())
    .join('');
}
