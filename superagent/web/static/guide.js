// The same script runs over HTTP and inside the standalone handbook.
(() => {
  const byId = id => document.getElementById(id);
  const articles = [...document.querySelectorAll('article[data-chapter]')];
  const query = byId('query');
  const menu = byId('menu');
  const side = byId('side');
  const options = byId('options');
  const printButton = byId('print');
  const normal = value => value.toLowerCase().replace(/ё/g, 'е');
  const index = [];
  for (const article of articles) {
    let section;
    for (const node of article.children) {
      if (/^H[1-4]$/.test(node.tagName)) {
        const heading = node.textContent;
        section = {heading, id:node.id, title:article.dataset.title, text:''};
        index.push(section);
      } else if (section && !node.classList.contains('next')) {
        section.text += ' ' + node.textContent;
      }
    }
  }
  for (const item of index) {
    item.text = item.text.trim().replace(/\s+/g,' ');
    item.label = normal(item.heading + ' ' + item.title);
    item.body = normal(item.text);
  }
  function toggleMenu(open) {
    menu.setAttribute('aria-expanded', String(open));
    side.classList.toggle('open', open);
  }
  function togglePrint(open) {
    options.hidden = !open;
    printButton.setAttribute('aria-expanded', String(open));
  }
  function showResults(show) {
    byId('matches').hidden = !show;
    byId('chapters').hidden = show;
    byId('local').hidden = show || !byId('contents').childElementCount;
    printButton.disabled = show;
  }
  function decode(hash) {
    try { return decodeURIComponent(hash.slice(1)); } catch { return ''; }
  }
  function openSection(focus = false) {
    const target = byId(decode(location.hash));
    const page = target?.closest('article[data-chapter]') || articles[0];
    const heading = page.contains(target) ? target.closest('h1,h2,h3,h4') : page.querySelector('h1');
    query.value = '';
    toggleMenu(false);
    togglePrint(false);
    document.title = page.dataset.title + ' · Справка aiagent';
    for (const a of articles) a.hidden = a !== page;
    const nav = byId('contents');
    nav.replaceChildren();
    for (const h of page.querySelectorAll('h2')) {
      const link = document.createElement('a');
      link.textContent = h.textContent;
      link.href = '#' + h.id;
      if (h === heading) link.setAttribute('aria-current','location');
      nav.append(link);
    }
    for (const link of side.querySelectorAll('a')) {
      if (link.hash === '#' + page.dataset.chapter) {
        link.setAttribute('aria-current', 'page');
        link.scrollIntoView({block:'nearest'});
      } else link.removeAttribute('aria-current');
    }
    showResults(false);
    if (heading.tagName === 'H1') window.scrollTo(0,0);
    else heading.scrollIntoView({block:'start'});
    if (focus) heading.focus({preventScroll:true});
  }
  function search() {
    const words = [...new Set(normal(query.value).trim().split(/\s+/).filter(Boolean))];
    showResults(words.length > 0);
    if (!words.length) return;
    toggleMenu(false);
    togglePrint(false);
    const hits = index.filter(row => words.every(w => row.label.includes(w) || row.body.includes(w)));
    const score = row => words.reduce((n,w) => n + (row.label.includes(w) ? 1 : 0), 0);
    hits.sort((a,b) => score(b) - score(a));
    byId('summary').textContent = hits.length ? 'Найдено разделов · ' + hits.length : 'Ничего не найдено';
    const list = byId('results');
    list.replaceChildren();
    if (!hits.length) list.textContent = 'Попробуйте сократить запрос или ввести часть слова.';
    for (const row of hits) {
      const link = document.createElement('a');
      link.href = '#' + row.id;
      const title = document.createElement('small');
      title.textContent = row.title;
      const label = document.createElement('strong');
      label.textContent = row.heading;
      const pos = words.map(w => row.body.indexOf(w)).find(i => i >= 0);
      const start = pos > 60 ? pos - 50 : 0;
      const snippet = (start ? '…' : '') + row.text.slice(start, start+190) + (row.text.length > start + 190 ? '…' : '');
      link.append(title, label, snippet);
      list.append(link);
    }
    window.scrollTo(0,0);
  }
  menu.onclick = () => toggleMenu(!side.classList.contains('open'));
  printButton.onclick = () => togglePrint(options.hidden);
  function print(all) {
    togglePrint(false);
    document.body.classList.toggle('print-all', all);
    window.print();
  }
  window.addEventListener('afterprint', () => document.body.classList.remove('print-all'));
  byId('one').onclick = () => print(false);
  byId('all').onclick = () => print(true);
  byId('clear').onclick = () => openSection(true);
  query.addEventListener('input', search);
  document.addEventListener('click', event => {
    if (!event.target.closest('#options,#print')) togglePrint(false);
    if (!event.target.closest('#menu,#side')) toggleMenu(false);
    const anchor = event.target.closest('a[href^="#"]');
    if (anchor && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey &&
        decode(anchor.hash) === decode(location.hash)) {
      event.preventDefault();
      openSection(true);
    }
  });
  document.addEventListener('keydown', event => {
    if (event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === '/' && event.target !== query) {
      event.preventDefault();
      toggleMenu(false);
      query.focus();
      query.select();
    } else if (event.key === 'Escape') {
      event.preventDefault();
      if (!options.hidden) { togglePrint(false); printButton.focus(); }
      else if (side.classList.contains('open')) { toggleMenu(false); menu.focus(); }
      else openSection(true);
    } else if (event.key === 'Enter' && event.target === query && !byId('matches').hidden) {
      byId('results').querySelector('a')?.click();
    }
  });
  window.addEventListener('hashchange', () => openSection(true));
  openSection();
})();
