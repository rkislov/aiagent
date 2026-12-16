import React from 'react';
import Progress, {Elapsed} from './Progress';
import {ArrowRight,Globe,Search,BookOpen,Mail,Calendar,FileText,ImagePlus,Presentation,Sparkles,ShieldCheck,Settings2,ChevronDown,Check,FolderOpen,XCircle} from 'lucide-react';

const labels={delegate_tasks:'Поручения помощникам',office_redline:'Рецензирование Word',office_compare_redline:'Сравнение с исправлениями Word',shodan_check:'Проверка инвентаря в Shodan',web_search:'Поиск в интернете',web_read:'Чтение страницы',rss_read:'Чтение RSS',imap_read:'Чтение почты',caldav_read:'Чтение календаря',office_create:'Создание документа',office_read:'Чтение документа',office_edit:'Изменение документа',office_compare:'Сравнение документов',office_list:'Личные документы',image_generate:'Генерация изображения',knowledge_search:'Поиск в базе знаний',knowledge_index:'Добавление знаний',knowledge_list:'Подключённые базы знаний',knowledge_forget:'Обновление базы знаний',dialog_search:'Поиск по диалогам',schedule_save:'Настройка расписания'};
Object.assign(labels, {presentation_create: 'Презентация PowerPoint', garant_search: 'Поиск в ГАРАНТе',
  garant_info: 'Реквизиты документа ГАРАНТа', garant_excerpt: 'Чтение фрагмента из ГАРАНТа',
  folder_search: 'Смысловой поиск по папке', folder_analyze: 'Анализ документа целиком', folder_index: 'Индексация документа'});
export const skillLabel=skill=>labels[skill]||({folder_documents:'Просмотр умной папки',smart_folder_read:'Чтение умной папки',legal_practice_report:'Подборка судебной практики',contract_team:'Чтение договора и приложений'})[skill]||skill?.replaceAll('_',' ')||'Работа с моделью';
export function SkillIcon({skill,active=false}){
 const web=skill==='web_search'||skill==='web_read';
 const Icon=web?Globe:skill?.startsWith('knowledge_')||skill?.startsWith('garant_')?BookOpen:skill?.startsWith('office_')?FileText:skill?.startsWith('presentation_')?Presentation:skill==='image_generate'?ImagePlus:skill==='imap_read'?Mail:skill==='caldav_read'?Calendar:skill?.startsWith('folder_')?FolderOpen:Settings2;
 return <span className={'skill-symbol '+(active?'is-active ':'')+(web?'is-web ':'')+(skill==='web_read'?'is-reading':'')} aria-hidden="true"><Icon size={21} className="skill-main-icon"/>{skill==='web_read'&&<Search size={13} className="skill-lens"/>}{active&&<span className="skill-orbit-dot"/>}</span>
}
export const stageLabels = {thinking: 'Обдумываю запрос', analysis: 'Анализирую результаты', writing: 'Пишу ответ', waiting: 'Жду вашего подтверждения',
  legal_search: 'Ищу акты в Верховном Суде и КАД', legal_verify: 'Сверяю цитаты с текстами актов',
  legal_word: 'Собираю подборку в Word', garant_search: 'Ищу документы в ГАРАНТе',
  presentation_create: 'Готовлю презентацию', presentation_illustrating: 'Генерирую иллюстрации',
  presentation_layout: 'Оформляю слайды и сохраняю PowerPoint',
  folder_search: 'Ищу по смыслу в папке', folder_reading: 'Читаю весь документ',
  folder_analyzing: 'Проверяю разделы документа', folder_synthesizing: 'Сопоставляю выводы разделов',
  office_create: 'Собираю документ', office_redline: 'Проверяю и сохраняю правки Word', office_compare_redline: 'Сравниваю версии Word',
  web_search: 'Ищу в интернете', web_read: 'Читаю веб-страницу', image_generate: 'Генерирую изображение'};

export default function SkillActivity({steps, started, active, outcome, stopping, reconnecting, onDetach}) {
  if (!steps.length && !onDetach) return null;
  const current = steps.at(-1) || 'thinking';
  const title = stopping ? 'Останавливаю запуск…' : reconnecting ? 'Восстанавливаю связь…' : active ? stageLabels[current] || skillLabel(current) :
    outcome === 'stopped' ? 'Запуск остановлен' : 'Этапы работы';
  const process = ['thinking', 'analysis', 'writing', 'waiting'].includes(current);
  return <div className="activity-panel floating-tile">
    <details className="agent-activity">
      <summary>
        {active ? (current === 'waiting' ? <ShieldCheck size={19}/> : process ? <Sparkles size={19} className="model-breath"/> : <SkillIcon active skill={current}/>) : outcome ? <XCircle size={18}/> : <Check size={18}/>}
        <strong role={active ? 'status' : undefined}>{title}</strong>
        {active && started && <Elapsed started={started}/>}
        <ChevronDown size={16} className="activity-chevron" aria-hidden="true"/>
      </summary>
      <ol>{steps.map((step, index) => <li key={index}>{stageLabels[step] || skillLabel(step)}</li>)}</ol>
    </details>
    {onDetach && <button type="button" className="chat-detach" disabled={stopping} onClick={onDetach}>
      Оставить в фоне <ArrowRight size={14}/>
    </button>}
    {active && current !== 'waiting' && <Progress label={title}/>}
  </div>;
}
