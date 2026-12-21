function normalize(text) {
  return text.normalize("NFKC").toLowerCase().replace(/[^\p{L}\p{N}]+/gu, "");
}

function grams(value) {
  const tokens = new Set();
  for (let index = 1; index < value.length; index++) {
    tokens.add(value.slice(index - 1, index + 1));
  }
  return tokens;
}

function rank(pages, question) {
  const query = normalize(question);
  if (!query) return [];
  const terms = grams(query);
  const rows = pages.map(page => {
    const title = normalize(page.title);
    const aliases = page.tasks.map(normalize).filter(Boolean);
    const fields = [title, ...aliases, normalize(page.summary), normalize(page.evidence || "")];
    const words = new Set(fields.flatMap(field => [...grams(field)]));
    return {page, title, aliases, words};
  });
  const weights = new Map([...terms].map(term => {
    const count = rows.filter(row => row.words.has(term)).length;
    return [term, Math.log(1 + (pages.length + 0.5) / (count + 0.5))];
  }));
  return rows.map(({page, title, aliases, words}) => {
    const hits = [...terms].filter(term => words.has(term));
    const match = [title, ...aliases].some(field => field.length >= 2 && query.includes(field));
    const exact = title === query || (title.length >= 4 && query.includes(title));
    const enough = hits.length >= Math.min(2, Math.max(1, terms.size));
    const score = (exact ? 100 : 0) + (match ? 20 : 0) +
      (enough ? hits.reduce((sum, token) => sum + weights.get(token), 0) : 0);
    return {page, score};
  }).filter(row => row.score > 0).sort((left, right) => right.score - left.score)
    .slice(0, 3).map(row => row.page);
}

if (typeof module !== "undefined") module.exports = rank;
