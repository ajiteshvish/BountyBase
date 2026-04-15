const normalizeChecklistItem = (value: string): string =>
  value
    .replace(/^\s*(?:[-*]\s+|\d+\.\s+)/, '')
    .replace(/\s+/g, ' ')
    .trim()
    .replace(/^[,'"[\]()\s]+|[,'"[\]()\s]+$/g, '');

export const parseChecklistItems = (value?: string | null): string[] => {
  if (!value) {
    return [];
  }

  const text = value.trim();
  if (!text) {
    return [];
  }

  let candidates: string[] = [];

  if (text.startsWith('[') && text.endsWith(']')) {
    try {
      const parsed = JSON.parse(text);
      if (Array.isArray(parsed)) {
        candidates = parsed.map((item) => String(item));
      }
    } catch {
      const quotedMatches = [...text.matchAll(/'([^']+)'|"([^"]+)"/g)]
        .map((match) => match[1] || match[2] || '')
        .filter(Boolean);
      if (quotedMatches.length) {
        candidates = quotedMatches;
      } else {
        candidates = text.slice(1, -1).split(',');
      }
    }
  } else if (text.includes('\n')) {
    candidates = text.split('\n');
  } else {
    candidates = text.split(/\s*(?:\d+\.\s+|[-*]\s+)/);
  }

  const seen = new Set<string>();
  const items: string[] = [];

  for (const candidate of candidates) {
    const normalized = normalizeChecklistItem(candidate);
    if (!normalized) {
      continue;
    }
    const key = normalized.toLowerCase();
    if (seen.has(key)) {
      continue;
    }
    seen.add(key);
    items.push(normalized);
  }

  return items;
};

export const formatChecklistText = (value?: string | null): string => {
  const items = parseChecklistItems(value);
  if (!items.length) {
    return value?.trim() || '';
  }
  return items.map((item) => `- ${item}`).join('\n');
};
