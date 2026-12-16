import React, {useEffect, useMemo, useState} from 'react';
import {ChevronRight, Layers} from 'lucide-react';
import {artifactIndex} from './artifact-library';
import {artifactIcons} from './ArtifactIcons';
import {ARTIFACT_NAMES} from './artifact-content';

const none=[];
export function useChatArtifacts(api,session,messages,reportError) {
  const [inventory,setInventory]=useState(null);
  const path=session?'/conversations/'+session+'/artifacts':null;
  const saved=path && inventory?.path===path?inventory.rows:none;
  useEffect(()=>{
    if(!path){setInventory(null);return;}
    const connection=new AbortController();
    api(path,{cache:'no-store',signal:connection.signal}).then(rows=>{
      if(!connection.signal.aborted)setInventory({path,rows});
    }).catch(e=>{if(!connection.signal.aborted)reportError(e);});
    return ()=>connection.abort();
  },[api,path]);
  const index=useMemo(()=>artifactIndex(path?messages:none,saved),[path,messages,saved]);
  function update(id,detail) {
    setInventory(old=>{
      const rows=(old?.path===path?old.rows:none).filter(row=>row.id!==id);
      if(detail){
        const {content,versions,...metadata}=detail;
        rows.unshift(metadata);
      }
      return {path,rows};
    });
  }
  return {...index,path,update};
}

export function ArtifactsButton({items,open,active}) {
  if(!items.length)return null;
  const label='Артефакты диалога · '+items.length;
  return <button type="button" className="chat-toolbar-button art-library" title={label} aria-label={label}
    aria-pressed={active} onClick={()=>open(items[0])}>
    <Layers size={17}/><span>Артефакты</span><small>{items.length}</small>
  </button>;
}

function Piece({item,onOpen}) {
  const Icon=artifactIcons[item.kind];
  const name=ARTIFACT_NAMES[item.kind];
  const title=item.title===name || item.title.startsWith(name+' · ')?item.title:name+' · '+item.title;
  return <button type="button" onClick={()=>onOpen(item)} title={title}
    aria-label={'Открыть артефакт · '+title+(item.version?' · Версия '+item.version:'')}>
    <Icon size={16}/><span>{title}</span>
    {item.version&&<small>v{item.version}</small>}<ChevronRight size={14}/>
  </button>;
}

export function ArtifactButtons({items,onOpen}) {
  if(!items?.length)return null;
  return <div className="art-row">
    {items.slice(0,2).map(item=><Piece key={item.key} item={item} onOpen={onOpen}/>)}
    {items.length>2&&<button type="button" onClick={()=>onOpen(items[2])}>Ещё {items.length-2}</button>}
  </div>;
}
