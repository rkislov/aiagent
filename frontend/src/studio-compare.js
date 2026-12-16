import {examples, price} from './studio-test.js';

export function criteriaFor(message) {
  switch (message) {
    case examples['Сводка']: return {phrases:'Ирина\nсмету | смета\nпятница | пятницу | пятнице',tool:''};
    case examples['Договор']: return {phrases:'риск | риски\nцена | цену | цены\nсогласия | согласованию | соглашению | соглашения',tool:''};
    case examples['Письмо']: return {phrases:'четверг\n11:00',tool:''};
    case examples['Документ']: return {phrases:'',tool:'office_create'};
    default: return {phrases:'', tool:''};
  }
}

// Match whole words, not substrings ("риск" is not "безрисковый"). Treat
// punctuation, Markdown delimiters and whitespace as boundaries.
const words = text=>text.toLowerCase().replaceAll('ё','е').replace(/[^\p{L}\p{N}]+/gu,' ').trim();
export function checkAnswer({answer,calls}, {phrases,tool}) {
  const text = ' '+words(answer)+' ';
  const rules = new Map();
  for(const line of phrases.split('\n')) {
    const variants=line.split('|').map(words).filter(Boolean);
    if(!variants.length) continue;
    const id=[...new Set(variants)].sort().join('|');
    rules.set(id,{label:line.trim(),passed:variants.some(v=>text.includes(' '+v+' '))});
  }
  if(tool) rules.set('tool:'+tool,{label:'Вызов '+tool,passed:calls.some(c=>c.available && c.name===tool)});
  return [...rules.values()];
}

export function duration(ms) {
  if(!Number.isFinite(ms)) return '—';
  return ms<1000 ? ms+' мс' : (ms/1000).toLocaleString('ru-RU',{maximumFractionDigits:2})+' с';
}

// Never present unknown tariffs as free or aggregate different currencies.
export function totals(rows) {
  let tokens=0, unknown=0, estimated=false;
  const byCurrency = new Map();
  for(const {plan,rate,data} of rows) {
    if(plan.demo) continue;
    const usage = data?.usage || plan.estimate;
    if(usage.estimated) estimated=true;
    tokens+=usage.total_tokens;
    const n=price(usage,rate);
    if(n==null) unknown++;
    else byCurrency.set(rate.currency,(byCurrency.get(rate.currency)||0)+n);
  }
  return {tokens, unknown, estimated, amounts:[...byCurrency]};
}

// Only compare successful live responses. Don't choose a winner on a tie.
export function highlights(rows) {
  const live=rows.filter(r=>r.data && !r.plan.demo);
  if(live.length<2) return {};
  function minimum(read) {
    const values=live.map(read);
    if(!values.every(Number.isFinite)) return;
    const best=Math.min(...values);
    if(values.indexOf(best)===values.lastIndexOf(best)) return live[values.indexOf(best)].plan.model;
  }
  return {
    fastest:minimum(r=>r.data.duration_ms),
    cheapest:new Set(live.map(r=>r.rate?.currency)).size===1
      ? minimum(r=>price(r.data.usage,r.rate)) : undefined,
  };
}
