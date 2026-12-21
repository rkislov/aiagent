// Static handbook. Build only the explicit public chapters below, never the workspace.
import {readFileSync, writeFileSync, existsSync} from 'node:fs';
import {dirname, resolve, relative} from 'node:path';
import {fileURLToPath} from 'node:url';
import {createHash} from 'node:crypto';
import React from 'react';
import {renderToStaticMarkup as render} from 'react-dom/server';
import ReactMarkdown from 'react-markdown';
import gfm from 'remark-gfm';
import {BookOpen, ChevronRight, Menu, Printer, Search, X, ArrowUpRight} from 'lucide-react';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const dir = resolve(root, 'superagent/web/static');
const offline = process.argv[2] === '--offline';
const chapters = [
  ['Рабочее пространство', [
    ['start','С чего начать','README.md'],
    ['chat','Чат и ответы','chat-guide.md'],
    ['files','Документы и знания','files-guide.md'],
    ['projects','Проекты и редактор','projects-prompts.md'],
    ['private','Приватный режим','web-privacy.md'],
    ['budget','Бюджет и токены','token-budgets.md']
  ]],
  ['Агенты', [
    ['agents','Агенты и расписание','agents-automation.md'],
    ['studio','Конструктор и Markdown','agent-markdown.md'],
    ['tools','Подбор инструментов MCP','mcp-selection.md']
  ]],
  ['Подключения', [
    ['connect','Сервисы и источники','connections-guide.md'],
    ['office','Word и работа с файлами','office-knowledge-users.md'],
    ['drafts','Задание из приложения','chat-drafts.md'],
    ['outlook','Outlook','outlook-addin.md'],
    ['vscode','VS Code','../extensions/vscode/README.md'],
    ['mobile','Android и iOS','mobile.md'],
    ['clients','Windows и Linux','../extensions/desktop-client/README.md'],
    ['mac','macOS','../extensions/macos-privacy/README.md'],
    ['mattermost','Mattermost','mattermost-bot.md']
  ]],
  ['Администрирование', [
    ['admin','Доступ и диагностика','admin-guide.md'],
    ['models','Центр моделей','model-center.md'],
    ['install','Установка и обновление','installation.md'],
    ['directory','Корпоративный вход','corporate-directory.md'],
    ['api','API, MCP и CLI','developer-guide.md']
  ]]
];
const pages = chapters.flatMap(([group, list]) => list.map(([id,title,source]) =>
  ({id,title,group,file:resolve(root,'docs',source)})));
const byPath = new Map(pages.map(page=>[page.file,page]));
const text = file => readFileSync(file,'utf8');
const esc = s => s.replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;');
const slug = s => s.toLowerCase().trim().replace(/[^\p{L}\d_\s-]/gu,'').replace(/\s+/g,'-');
const icon = (component,size=18) => render(React.createElement(component, {size, 'aria-hidden':true}));
const dataURL = file => 'data:image/'+(file.endsWith('.svg')?'svg+xml':'png')+';base64,'+readFileSync(file).toString('base64');
const anchors = new Set(), internal = new Set();
const sections = pages.map((page, index) => {
  const {id,group,file,title}=page;
  const raw=text(file);
  const aliases = new Map([...raw.matchAll(/<a id="([\w-]+)"><\/a>\s*\n#+ ([^\n]+)/g)].map(([,key,label])=>[slug(label),key]));
  const links = href => {
    if (!href || /^(https?:|mailto:)/i.test(href)) return href;
    const [path, fragment] = decodeURIComponent(href).split('#');
    const dest = path ? resolve(dirname(file),path) : file;
    if (byPath.has(dest)) {
      const key=byPath.get(dest).id+(fragment?'--'+fragment:'');
      internal.add(key);
      return '#'+key;
    }
    const source=relative(root,dest);
    if (!existsSync(dest) || source.startsWith('../')) throw Error('Missing local reference in '+file+' > '+href);
    if (source.startsWith('docs/examples/') || /^superagent\/web\/static\/word-install-(macos|windows)\.txt$/.test(source)) {
      return 'data:text/plain;charset=utf-8,'+encodeURIComponent(text(dest));
    }
    if (source.startsWith('superagent/web/static/') && !offline) return '/static/'+source.split('/').pop();
    return 'https://github.com/rkislov/aiagent/blob/HEAD/'+source;
  };
  const components={
    a: ({href,children}) => {
      const url=links(href);
      const download=url?.startsWith('data:') ? href.split('/').pop() : undefined;
      return React.createElement('a',{href:url,download,rel:'noopener noreferrer',
        target:url?.startsWith('http')?'_blank':undefined},children);
    },
    img: ({src,alt})=>{
      if(!/^screenshots\/[\w-]+\.png$/.test(src)) throw Error('Unexpected image '+src);
      return React.createElement('img',{src:dataURL(resolve(dirname(file),src)),alt,loading:'lazy'});
    },
    table: ({children})=>React.createElement('div',{className:'table-wrap',tabIndex:0},React.createElement('table',null,children))
  };
  for (const tag of ['h1','h2','h3','h4']) {
    components[tag]=({node,children})=>{
      const content=n=>n.type==='text'?n.value:(n.children||[]).map(content).join('');
      const name=slug(content(node));
      let key=tag==='h1'?id:id+'--'+name;
      if (anchors.has(key)) throw Error('Duplicate heading '+key);
      anchors.add(key);
      const alias=aliases.get(name);
      if (alias) anchors.add(id+'--'+alias);
      return React.createElement(tag,{id:key,tabIndex:-1},
        alias?React.createElement('span',{id:id+'--'+alias}):null, children);
    };
  }
  const html=render(React.createElement(ReactMarkdown,{remarkPlugins:[gfm],skipHtml:true,components},raw));
  if(!anchors.has(id)) throw Error('Missing H1 in '+file);
  const next=pages[index+1];
  return `<article data-chapter="${id}" data-title="${esc(title)}">
    <div class="kicker">${esc(group)} <span>/</span> ${String(index+1).padStart(2,'0')}</div>
    ${html}
    ${next?`<a class="next" href="#${next.id}">Далее · ${next.title} ${icon(ChevronRight)}</a>`:''}
  </article>`;
});
for (const key of internal) if (!anchors.has(key)) throw Error('Broken handbook link #'+key);
const nav=chapters.map(([group,list])=>`<div class="group"><h2>${esc(group)}</h2>${list.map(([id,title])=>
  `<a href="#${id}">${esc(title)}</a>`).join('')}</div>`).join('\n');
const css=text(resolve(dir,'guide.css')), js=text(resolve(dir,'guide.js'));
const hash=source=>createHash('sha256').update(source).digest('hex').slice(0,12);
const output=`<!doctype html>
<html lang="ru"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>Справка · aiagent</title>
${offline?`<style>${css}</style>`:`<link rel="stylesheet" href="guide.css?v=${hash(css)}"><link rel="icon" href="favicon.svg">`}
</head><body>
<header>
<button id="menu" class="mobile" aria-controls="side" aria-expanded="false" aria-label="Оглавление">${icon(Menu,21)}</button>
<a class="brand" href="#start"><img alt="" width="34" height="34" src="${offline?dataURL(resolve(dir,'favicon.svg')):'favicon.svg'}">aiagent <span>Справка</span></a>
<div class="search">${icon(Search)}<input type="search" aria-label="Поиск по руководству" id="query" placeholder="Поиск по руководству" autocomplete="off" maxlength="160" aria-controls="matches"><kbd>/</kbd></div>
<button id="print" aria-label="Печать" aria-expanded="false" aria-controls="options">${icon(Printer)}<span>Печать</span></button>
<div id="options" hidden><button id="one">Текущая глава</button><button id="all">Всё руководство</button></div>
${offline?'':`<a class="app" href="/">Открыть чат ${icon(ArrowUpRight,16)}</a>`}
</header>
<div class="layout">
<aside id="side"><nav aria-label="Главы">${nav}</nav></aside>
<main id="main">
<div id="matches" hidden><div class="results-header"><h1 id="summary" aria-live="polite">Поиск</h1><button id="clear" aria-label="Закрыть поиск">${icon(X)}</button></div><div id="results"></div></div>
<div id="chapters">${sections.join('\n')}</div>
</main>
<aside id="local"><nav aria-label="В этой главе"><h2>${icon(BookOpen,16)} В этой главе</h2><div id="contents"></div></nav></aside>
</div>
${offline?`<script>${js}</script>`:`<script src="guide.js?v=${hash(js)}"></script>`}
</body></html>`;
writeFileSync(offline?process.argv[3]:resolve(dir,'guide.html'),output.replace(/[ \t]+$/gm,''));
console.log('Handbook:',pages.length,'chapters,',anchors.size,'headings,',internal.size,'unique links');
