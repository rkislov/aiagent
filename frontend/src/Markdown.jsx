import React from 'react';
import ReactMarkdown, {defaultUrlTransform} from 'react-markdown';
import remarkGfm from 'remark-gfm';
import rehypeHighlight from 'rehype-highlight';
import Diagram from './Diagram';
import {parseDiagram} from './diagram-format.js';
import {Copy} from 'lucide-react';
import {resolveSandboxLink} from './chat-artifacts';

function plain(children){return React.Children.toArray(children).map(child=>typeof child==='string'||typeof child==='number'?String(child):React.isValidElement(child)?plain(child.props.children):'').join('')}
function CodeBlock({children}){
 const [copied,setCopied]=React.useState(false);
 return <div className="markdown-code"><button type="button" title="Копировать код" onClick={async()=>{try{await navigator.clipboard.writeText(plain(children));setCopied(true);setTimeout(()=>setCopied(false),1800)}catch{setCopied(false)}}}><Copy size={14}/>{copied?'Скопировано':'Копировать'}</button><pre>{children}</pre></div>
}
function LocalScheme({children,source}){
 const [body,change]=React.useState(source);
 try {
   const graph=parseDiagram(body);
   return <div className="artifact-viewer"><Diagram graph={graph} onChange={change}/>
     <small>Правки остаются на устройстве до закрытия схемы. Скачайте нужную версию.</small></div>;
 } catch {return <CodeBlock>{children}</CodeBlock>;}
}
function LocalBlock({node,children}){
 const classes=node?.children?.[0]?.properties?.className||[];
 if(classes.length&&!classes.some(name=>/^language-(diagram|json)$/i.test(name)))return <CodeBlock>{children}</CodeBlock>;
 const source=plain(children);
 if(!/^\s*\{/.test(source)||!source.includes('"nodes"'))return <CodeBlock>{children}</CodeBlock>;
 return <LocalScheme key={source} source={source}>{children}</LocalScheme>;
}
function ArtifactCode({node,children}){
 const classes=node?.children?.[0]?.properties?.className||[];
 const block=<CodeBlock>{children}</CodeBlock>;
 if(!classes.some(name=>/^language-(diagram|chart|table|csv|tsv|html|slides|presentation|markdown|md)$/.test(name)))return block;
 return <details className="art-original"><summary>Исходник артефакта</summary>{block}</details>;
}
export default function Markdown({text, files = [], compactArtifacts = false, sourceUrls}){
 return <div className="markdown-body"><ReactMarkdown skipHtml urlTransform={(url, key) =>
   sourceUrls ? (key === 'href' && sourceUrls.has(url) ? url : '') :
   key === 'href' && url.startsWith('sandbox:') ? resolveSandboxLink(url, files) : defaultUrlTransform(url)} remarkPlugins={[remarkGfm]} rehypePlugins={[[rehypeHighlight,{detect:false}]]} components={{
  pre:compactArtifacts?ArtifactCode:LocalBlock,
  a:({href,children})=>href ? <a href={href} download={/^\/api\/(files\/[a-f0-9]{32}\/download|images\/[a-f0-9]{32})$/.test(href) || undefined} target={/^(https?:|\/\?source=)/.test(href||'')?'_blank':undefined} rel="noopener noreferrer">{children}</a> : <span>{children}</span>,
  img:({src,alt})=>/^\/api\/images\/[a-f0-9]{32}$/.test(src||'')?<img src={src} alt={alt||'Изображение'}/>:<span className="muted">[Изображение: {alt||'внешний источник'}]</span>,
 }}>{text||''}</ReactMarkdown></div>
}
