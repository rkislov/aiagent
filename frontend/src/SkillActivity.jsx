import React,{useEffect,useId,useLayoutEffect,useRef,useState} from 'react';
import {createPortal} from 'react-dom';
import {Elapsed} from './Progress';
import {useComposerPopup} from './useComposerPopup';
import {activityText,currentSite,phaseLabel,phaseCount} from './chat-activity';
import {isMailProgress,isMailReader} from './mail-batch';
import {exchangeTools} from './exchange-tools';
export {stageLabels} from './chat-activity';
import {ArrowRight,ArrowRightLeft,GitBranch,Globe,X,PenLine,PauseCircle,Brain,Search,BookOpen,Mail,Calendar,ContactRound,FileText,ImagePlus,Presentation,Sparkles,ShieldCheck,Settings2,ChevronDown,Check,FolderOpen,XCircle} from 'lucide-react';

const labels={delegate_tasks:'Поручения помощникам',office_redline:'Рецензирование Word',office_compare_redline:'Сравнение с исправлениями Word',shodan_check:'Проверка инвентаря в Shodan',web_search:'Поиск в интернете',web_read:'Чтение страницы',rss_read:'Чтение RSS',imap_read:'Чтение почты',caldav_read:'Чтение календаря',office_create:'Создание документа',office_read:'Чтение документа',office_edit:'Изменение документа',office_compare:'Сравнение документов',office_list:'Личные документы',image_generate:'Генерация изображения',knowledge_search:'Поиск в базе знаний',knowledge_index:'Добавление знаний',knowledge_list:'Подключённые базы знаний',knowledge_forget:'Обновление базы знаний',dialog_search:'Поиск по диалогам',schedule_save:'Настройка расписания'};
Object.assign(labels, {exchange_access:'Доступ к Exchange на время задания',git_repository:'Чтение Git-репозитория', presentation_create: 'Презентация PowerPoint', garant_search: 'Поиск в ГАРАНТе',
  gmail_read:'Чтение Gmail', mailru_mail_read:'Чтение почты Mail.ru', yandex_mail_read:'Чтение Яндекс Почты',
  garant_info: 'Реквизиты документа ГАРАНТа', garant_excerpt: 'Чтение фрагмента из ГАРАНТа',
  folder_search: 'Смысловой поиск по папке', folder_analyze: 'Анализ документа целиком', folder_index: 'Индексация документа'});
const exchangeIcon = skill => ({contacts:ContactRound, calendar:Calendar, mail:Mail})[exchangeTools[skill]?.kind];
export const skillLabel=skill=>exchangeTools[skill]?.title||labels[skill]||({folder_documents:'Просмотр умной папки',smart_folder_read:'Чтение умной папки',legal_practice_report:'Подборка судебной практики',contract_team:'Чтение договора и приложений'})[skill]||skill?.replaceAll('_',' ')||'Работа с моделью';
export function SkillIcon({skill,active=false}){
 const web=skill==='web_search'||skill==='web_read';
 const Icon=skill==='git_repository'?GitBranch:web?Globe:skill?.startsWith('knowledge_')||skill?.startsWith('garant_')?BookOpen:skill?.startsWith('office_')?FileText:skill?.startsWith('presentation_')?Presentation:skill==='image_generate'?ImagePlus:isMailReader(skill)?Mail:skill==='caldav_read'?Calendar:skill?.startsWith('folder_')?FolderOpen:exchangeIcon(skill)||Settings2;
 return <span className={'skill-symbol '+(active?'is-active ':'')+(web?'is-web ':'')+(skill==='web_read'?'is-reading':'')} aria-hidden="true"><Icon size={21} className="skill-main-icon"/>{skill==='web_read'&&<Search size={13} className="skill-lens"/>}{active&&<span className="skill-orbit-dot"/>}</span>
}
function statusIcon(current) {
  if (current?.kind==='model_switch'||current==='model_switch') return ArrowRightLeft;
  if (current==='waiting'||current==='exchange_access') return ShieldCheck;
  if (current==='thinking'||current==='analysis') return Brain;
  if (current==='writing') return PenLine;
  if (current==='web_search'||current==='folder_search'||current==='knowledge_search') return Search;
  if (current==='web_read') return Globe;
  if (current==='git_repository') return GitBranch;
  if (exchangeTools[current]) return exchangeIcon(current);
  if (isMailProgress(current?.kind||current)||isMailReader(current)) return Mail;
  if (current.startsWith('office_')||current==='legal_word') return FileText;
  if (current.startsWith('presentation_')) return Presentation;
  if (current==='image_generate') return ImagePlus;
  return Sparkles;
}

export default function SkillActivity(props) {
  const {steps, started, active, outcome, stopping, reconnecting, onDetach, tool, wordGuideTitle} = props;
  const [expanded, setExpanded] = useState(false);
  const trigger=useRef(null), popup=useRef(null), list=useRef(null), id=useId();
  const current=steps.at(-1)||'thinking';
  const visible=!!steps.length||!!onDetach;
  const open=expanded&&visible;
  const waiting=active&&(current==='waiting'||current==='exchange_access')&&!stopping&&!reconnecting;
  const changes=outcome==='error' ? steps.filter(step=>step?.kind==='model_switch').length : 0;
  const title=activityText(props,current)+(changes?' · Замен модели — '+changes:'');
  const site=current===tool?.skill&&!stopping&&!reconnecting&&currentSite(tool);
  const guide=wordGuideTitle && 'Автоматически выбран навык «'+wordGuideTitle+'»';
  const showGuide=guide && !site && !waiting && !stopping && !reconnecting && !outcome && current?.kind!=='model_switch';
  const Icon=active?statusIcon(current):outcome==='error'?XCircle:outcome==='stopped'?PauseCircle:Check;
  useComposerPopup(trigger,popup,open);
  useEffect(()=>{setExpanded(false);},[started,visible]);
  useLayoutEffect(()=>{
    if(!open)return;
    const el=list.current;
    el.scrollTop=el.scrollHeight;
    el.focus({preventScroll:true});
  },[open]);
  function close() {
    setExpanded(false);
    trigger.current?.focus({preventScroll:true});
  }
  useEffect(()=>{
    if(!open)return;
    function outside(e) {
      if (!popup.current?.contains(e.target)&&!trigger.current?.contains(e.target)) setExpanded(false);
    }
    function escape(e) {
      if(e.key==='Escape'){e.preventDefault();close();}
    }
    document.addEventListener('keydown',escape);
    document.addEventListener('pointerdown',outside);
    document.addEventListener('focusin',outside);
    return ()=>{
      document.removeEventListener('keydown',escape);
      document.removeEventListener('pointerdown',outside);
      document.removeEventListener('focusin',outside);
    };
  },[open]);
  if(!visible)return null;
  const count=phaseCount(steps.length||1);
  return <div className="activity-line" data-state={waiting?'waiting':active?'working':outcome||'done'}>
    <button className="activity-toggle" type="button" ref={trigger} aria-expanded={open} aria-haspopup="dialog"
      aria-controls={open?id:undefined} onClick={()=>setExpanded(!open)} title={showGuide?guide:title+' · Этапы работы'}
      aria-label={['Этапы работы',title,count,guide].filter(Boolean).join(' · ')}>
      <Icon aria-hidden="true" size={15}/>
      <span className="activity-title" role="status" aria-atomic="true"
        data-mail-progress={isMailProgress(current?.kind||current)||undefined}>{title}</span>
      {active&&!waiting&&<span className="activity-pulse" aria-hidden="true"><i/><i/><i/></span>}
      {site&&<span className="activity-site" title={site}>{site}</span>}
      {showGuide&&<span className="activity-guide">{wordGuideTitle}</span>}
      {active&&started?<Elapsed started={started}/>:!active&&<span className="activity-count">{count}</span>}
      <ChevronDown size={13} className="activity-chevron" aria-hidden="true"/>
    </button>
    {onDetach && <button type="button" className="chat-detach" disabled={stopping} onClick={onDetach}
      aria-label="Оставить в фоне" title="Оставить в фоне и открыть новый диалог">
      <span>Оставить в фоне</span><span className="activity-short">В фон</span><ArrowRight size={14}/>
    </button>}
    {open&&createPortal(<div ref={popup} id={id} role="dialog" aria-label="Этапы работы" className="activity-log">
      <header>Этапы работы <span>{count}</span>
        <button type="button" onClick={close} aria-label="Закрыть этапы работы"><X size={15}/></button>
      </header>
      {guide&&<div className="activity-guide"><FileText size={14} aria-hidden="true"/>{guide}</div>}
      <ol ref={list} tabIndex={0} aria-label="Ход выполнения">
        {(steps.length?steps:[current]).map((step,index)=>{
          const last=index===(steps.length||1)-1;
          return <li key={index} aria-current={last&&active?'step':undefined}>
            <span>{index+1}</span>{phaseLabel(step)}
          </li>;
        })}
      </ol>
      {tool?.input&&tool.skill!=='office_redline'&&<details key={tool.id||tool.skill}>
        <summary>{tool.tool_title||skillLabel(tool.skill)} · параметры</summary>
        <pre>{JSON.stringify(tool.input,null,2)}</pre>
      </details>}
    </div>,document.body)}
  </div>;
}
