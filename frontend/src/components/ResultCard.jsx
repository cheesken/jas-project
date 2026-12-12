import React from 'react';

const styles = {
  card: {
    backgroundColor: '#FFFFFF',
    borderLeft: '4px solid #7B4A27',
    padding: '16px',
    marginBottom: '12px',
    fontFamily: "'DM Sans', -apple-system, BlinkMacSystemFont, sans-serif",
    color: '#1F1B16',
    boxSizing: 'border-box',
    minWidth: 0,
  },
  header: {
    display: 'flex',
    alignItems: 'center',
    justifyContent: 'space-between',
    marginBottom: '8px',
    gap: '12px',
  },
  badge: {
    backgroundColor: '#EAE7E1',
    color: '#1F1B16',
    fontSize: '11px',
    padding: '2px 8px',
    borderRadius: '999px',
    whiteSpace: 'nowrap',
  },
  fileName: {
    fontSize: '16px',
    fontWeight: 600,
    color: '#1F1B16',
    margin: '0 0 6px 0',
    overflowWrap: 'anywhere',
  },
  excerpt: {
    fontSize: '14px',
    color: '#1F1B16',
    margin: '0 0 8px 0',
    display: '-webkit-box',
    WebkitLineClamp: 3,
    WebkitBoxOrient: 'vertical',
    overflow: 'hidden',
    textOverflow: 'ellipsis',
    // Long URLs with no spaces (login redirects) must wrap, or the card
    // stretches past the window and drags the answer box with it.
    overflowWrap: 'anywhere',
  },
  date: {
    fontSize: '12px',
    color: '#6B6259',
  },
};

// Per-source styling, matching the search results mockup: border + badge colors,
// and what the result's timestamp means for that source.
const SOURCE_STYLES = {
  Document: { accent: '#7B4A27', badgeBg: '#EAE7E1', badgeText: '#1F1B16', dateLabel: 'Modified' },
  'Browser History': { accent: '#3B6EA5', badgeBg: '#DCE8F5', badgeText: '#1E4A75', dateLabel: 'Visited' },
  Image: { accent: '#C47A2C', badgeBg: '#F7E4CF', badgeText: '#7A4512', dateLabel: 'Captured' },
};

const sourceStyle = (sourceType) => SOURCE_STYLES[sourceType] || SOURCE_STYLES.Document;

const formatDate = (iso, label) => {
  if (!iso) return '';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return '';
  const formatted = new Intl.DateTimeFormat('en-US', {
    year: 'numeric',
    month: 'short',
    day: '2-digit',
  }).format(d);
  return `${label}: ${formatted}`;
};

export default function ResultCard({
  content,
  fileName,
  sourceType,
  lastModified,
  score,
}) {
  const source = sourceStyle(sourceType);
  return (
    <div data-testid="result-card" style={{ ...styles.card, borderLeftColor: source.accent }}>
      <div style={styles.header}>
        <span data-testid="result-source" style={{ ...styles.badge, backgroundColor: source.badgeBg, color: source.badgeText }}>
          {sourceType}
        </span>
      </div>
      <h3 data-testid="result-file" style={styles.fileName}>{fileName}</h3>
      <p data-testid="result-excerpt" style={styles.excerpt}>{content}</p>
      <div data-testid="result-date" style={styles.date}>{formatDate(lastModified, source.dateLabel)}</div>
    </div>
  );
}
