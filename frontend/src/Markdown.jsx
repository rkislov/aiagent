import React from 'react';
import ReactMarkdown, {defaultUrlTransform} from 'react-markdown';
import remarkGfm from 'remark-gfm';
import rehypeHighlight from 'rehype-highlight';
import {Copy} from 'lucide-react';
import {resolveSandboxLink} from './chat-artifacts';

function plain(children){return React.Children.toArray(children).map(child=>typeof child==='string'||typeof child==='number'?String(child):React.isValidElement(child)?plain(child.props.children):'').join('')}
function CodeBlock({children}){
 const [copied,setCopied]=React.useState(false);
 return <div className="markdown-code"><button type="button" title="Копировать код" onClick={async()=>{try{await navigator.clipboard.writeText(plain(children));setCopied(true);setTimeout(()=>setCopied(false),1800)}catch{setCopied(false)}}}><Copy size={14}/>{copied?'Скопировано':'Копировать'}</button><pre>{children}</pre></div>
}
function ArtifactCode({node,children}){
 const classes=node?.children?.[0]?.properties?.className||[];
 const block=<CodeBlock>{children}</CodeBlock>;
 if(!classes.some(name=>/^language-(chart|table|csv|tsv|html|slides|presentation|markdown|md)$/.test(name)))return block;
 return <details className="art-original"><summary>Исходник артефакта</summary>{block}</details>;
}
export default function Markdown({text, files = [], compactArtifacts = false, sourceUrls}){
 return <div className="markdown-body"><ReactMarkdown skipHtml urlTransform={(url, key) =>
   sourceUrls ? (key === 'href' && sourceUrls.has(url) ? url : '') :
   key === 'href' && url.startsWith('sandbox:') ? resolveSandboxLink(url, files) : defaultUrlTransform(url)} remarkPlugins={[remarkGfm]} rehypePlugins={[[rehypeHighlight,{detect:false}]]} components={{
  pre:compactArtifacts?ArtifactCode:CodeBlock,
  a:({href,children})=>href ? <a href={href} download={/^\/api\/(files\/[a-f0-9]{32}\/download|images\/[a-f0-9]{32})$/.test(href) || undefined} target={/^(https?:|\/\?source=)/.test(href||'')?'_blank':undefined} rel="noopener noreferrer">{children}</a> : <span>{children}</span>,
  img:({src,alt})=>/^\/api\/images\/[a-f0-9]{32}$/.test(src||'')?<img src={src} alt={alt||'Изображение'}/>:<span className="muted">[Изображение: {alt||'внешний источник'}]</span>,
 }}>{text||''}</ReactMarkdown></div>
}
