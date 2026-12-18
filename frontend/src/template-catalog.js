// Template and tool IDs can be typed as words, e.g. "git repository".
const fold = text => text.normalize('NFC').toLowerCase().replaceAll('ё','е').replace(/[\s_-]+/g,' ').trim();

export function filterTemplates(items, category, query) {
  const terms = fold(query).split(' ').filter(Boolean);
  return items.filter(item => {
    if (category && category !== item.category) return false;
    if (!terms.length) return true;
    const text = fold([
      item.id, item.title, item.category, item.input, item.result,
      ...(item.guides || []).flatMap(guide => [guide.name, guide.description]),
      ...(item.tools || []).flatMap(tool => [tool.name, tool.title]),
    ].join(' '));
    return terms.every(term => text.includes(term));
  });
}
