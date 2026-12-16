const FENCED_CODE_RE = /```[\s\S]*?```/g;
const INLINE_CODE_RE = /`([^`]+)`/g;
const MARKDOWN_LINK_RE = /\[([^\]]+)\]\((https?:\/\/[^)]+)\)/g;
const RAW_URL_RE = /https?:\/\/\S+/g;
const MARKDOWN_PREFIX_RE = /^\s{0,3}(?:#{1,6}\s+|[-*+]\s+|\d+\.\s+|>\s+)/gm;
const EMPHASIS_RE = /(\*{1,3}|_{1,3}|~~)/g;
const MULTISPACE_RE = /\s+/g;

export function sanitizeSpeechText(text: string): string {
  return text
    .replace(FENCED_CODE_RE, ' code block omitted. ')
    .replace(MARKDOWN_LINK_RE, '$1')
    .replace(RAW_URL_RE, 'link')
    .replace(INLINE_CODE_RE, '$1')
    .replace(MARKDOWN_PREFIX_RE, '')
    .replace(EMPHASIS_RE, '')
    .replace(/\|/g, ' ')
    .replace(MULTISPACE_RE, ' ')
    .trim();
}

/**
 * Extracts finalized sentences (bounded <= maxChars) from an accumulating streaming text buffer
 * without waiting for an entire response or producing overlapping duplicates.
 */
export function extractCompletedSpeechChunks(
  rawBuffer: string,
  flushAll = false,
  maxChunkChars = 300
): { chunks: string[]; remainder: string } {
  const chunks: string[] = [];
  let working = rawBuffer;

  if (!flushAll) {
    // Hold back incomplete fenced code blocks so partial code tokens aren't split mid-block
    const lastFenceIdx = working.lastIndexOf('```');
    const fenceCount = (working.match(/```/g) ?? []).length;
    if (fenceCount % 2 === 1 && lastFenceIdx !== -1) {
      const before = working.slice(0, lastFenceIdx);
      const tail = working.slice(lastFenceIdx);
      const sub = extractCompletedSpeechChunks(before, false, maxChunkChars);
      return { chunks: sub.chunks, remainder: `${sub.remainder}${tail}` };
    }

    const boundaryRegex = /^(.*?[.!?।])(?:\s+|$)/s;
    let match = boundaryRegex.exec(working);
    while (match !== null) {
      const rawSentence = match[1] ?? '';
      working = working.slice(match[0].length);
      const cleaned = sanitizeSpeechText(rawSentence);
      if (cleaned) {
        pushSplitChunks(cleaned, maxChunkChars, chunks);
      }
      match = boundaryRegex.exec(working);
    }
    return { chunks, remainder: working };
  }

  const cleanedAll = sanitizeSpeechText(working);
  if (cleanedAll) {
    const sentences = cleanedAll.split(/(?<=[.!?।])\s+/);
    for (const s of sentences) {
      const trimmed = s.trim();
      if (trimmed) {
        pushSplitChunks(trimmed, maxChunkChars, chunks);
      }
    }
  }
  return { chunks, remainder: '' };
}

function pushSplitChunks(sentence: string, maxChars: number, out: string[]): void {
  if (sentence.length <= maxChars) {
    out.push(sentence);
    return;
  }
  let current = '';
  for (const word of sentence.split(' ')) {
    if (!word) {
      continue;
    }
    if (word.length > maxChars) {
      if (current) {
        out.push(current);
        current = '';
      }
      out.push(word.slice(0, maxChars));
      continue;
    }
    const candidate = current ? `${current} ${word}` : word;
    if (candidate.length <= maxChars) {
      current = candidate;
    } else {
      if (current) {
        out.push(current);
      }
      current = word;
    }
  }
  if (current) {
    out.push(current);
  }
}
