import {routeFromEvent,routeSwitches} from './route-status.js';
import {gitActions} from './git-repository.js';
import {isMailProgress} from './mail-batch.js';
import {exchangeTools} from './exchange-tools.js';

// Display only phases reported by the running task. A phase describes activity,
// never a model's internal reasoning or the contents of a tool call.
export const stageLabels = {
  ...Object.fromEntries(Object.entries(exchangeTools).map(([skill, tool]) => [skill, tool.phase])),
  exchange_access:'Жду разрешения на доступ к Exchange',
  model_switch:'Переключаю модель',
  queued:'В очереди', thinking:'Думаю', analysis:'Анализирую результаты', writing:'Пишу ответ', waiting:'Жду подтверждения',
  web_search:'Ищу в интернете', web_read:'Читаю страницу', rss_read:'Читаю ленту',
  git_repository:'Читаю Git-репозиторий',
  legal_search:'Ищу акты в Верховном Суде и КАД', legal_verify:'Сверяю цитаты с решениями',
  legal_word:'Собираю подборку в Word', legal_practice_report:'Подбираю судебную практику',
  garant_search:'Ищу документы в ГАРАНТе', garant_info:'Проверяю реквизиты в ГАРАНТе', garant_excerpt:'Читаю текст в ГАРАНТе',
  office_list:'Проверяю список файлов', office_read:'Читаю документ', office_create:'Готовлю документ',
  office_word_layout:'Оформляю Word и проверяю вёрстку',
  office_edit:'Редактирую документ', office_compare:'Сравниваю документы',
  office_redline:'Вношу правки в Word', office_compare_redline:'Сравниваю версии Word',
  presentation_create:'Готовлю презентацию', presentation_illustrating:'Создаю иллюстрации',
  presentation_layout:'Оформляю слайды', image_generate:'Создаю изображение',
  folder_search:'Ищу по смыслу в папке', folder_reading:'Читаю документ целиком',
  folder_analyzing:'Проверяю разделы документа', folder_synthesizing:'Сопоставляю выводы',
  folder_documents:'Смотрю документы в папке', smart_folder_read:'Читаю умную папку',
  folder_analyze:'Изучаю документ', folder_index:'Индексирую документ',
  knowledge_search:'Ищу в базе знаний', knowledge_index:'Добавляю в базу знаний', knowledge_list:'Проверяю базы знаний',
  knowledge_forget:'Обновляю базу знаний', dialog_search:'Ищу в диалогах',
  contract_team:'Сверяю договор с приложениями', delegate_tasks:'Работаю с помощниками',
  load_guide:'Читаю инструкцию навыка', imap_read:'Читаю почту', caldav_read:'Смотрю календарь',
  gmail_read:'Читаю Gmail', mailru_mail_read:'Читаю почту Mail.ru', yandex_mail_read:'Читаю Яндекс Почту',
  mail_batch:'Разбираю почту', mail_summary:'Объединяю выводы',
  schedule_save:'Настраиваю расписание', schedule_list:'Проверяю расписание', schedule_control:'Меняю расписание',
};

export function mailProgressText({phase,detail,own}) {
  if (!isMailProgress(phase)) return '';
  return (own!==false && typeof detail==='string' && detail.trim()) || stageLabels[phase];
}

export function phaseLabel(phase) {
  if (phase?.kind==='model_switch') return phase.from+' → '+phase.to+' · '+phase.reason;
  if (isMailProgress(phase?.kind)) return phase.detail || stageLabels[phase.kind];
  if (Object.hasOwn(stageLabels,phase)) return stageLabels[phase];
  if (/^[123]\/3 · /.test(phase)) return phase; // Local privacy workflow.
  if (phase?.startsWith('mcp_')) return 'Обращаюсь к инструменту MCP';
  return phase ? 'Выполняю действие · '+phase.replaceAll('_',' ') : 'Думаю';
}

// Use identical transitions for live messages and a reconnected stream.
export function activityPhase(event) {
  if (event.type==='model_switch') return 'model_switch';
  if (event.type==='phase'||event.type==='snapshot') return event.phase;
  if (event.type==='skill_start') {
    if (event.skill==='office_create' && event.input?.format==='docx') return 'office_word_layout';
    return event.skill;
  }
  if (event.type==='delta') return 'writing';
  if (event.type==='confirmation') return event.skill==='exchange_access' ? 'exchange_access' : 'waiting';
  if (event.type==='word_preflight') return 'office_redline';
  if (['skill_result','confirmation_result','clarification'].includes(event.type)) return 'analysis';
  return null;
}

// A selected layout describes the whole turn. Keep it alongside real phases,
// so reconnecting or the final event cannot add a duplicate step.
export function nextActivity(activity,event) {
  const phase=activityPhase(event);
  let steps=activity.steps;
  const changes=event.routing && routeSwitches(routeFromEvent(null,event));
  if (changes?.length) {
    // Snapshots and terminal events can include switches skipped during a disconnect.
    const seen=steps.filter(step=>step?.kind==='model_switch').length;
    if (changes.length>seen) {
      if (steps.at(-1)==='model_switch') steps=steps.slice(0,-1);
      steps=[...steps,...changes.slice(seen).map(change=>({kind:'model_switch',...change}))];
    }
  }
  if (isMailProgress(phase)) {
    // Reading and merging alternate many times within a single call. Update
    // one step, keeping counters on a detail-less snapshot of the same phase.
    const previous=steps.at(-1);
    const previousPhase=previous?.kind||previous;
    const detail=typeof event.detail==='string' ? event.detail.trim() : '';
    if (previousPhase!==phase || (detail && previous.detail!==detail)) {
      steps=[...(isMailProgress(previousPhase)?steps.slice(0,-1):steps),detail?{kind:phase,detail}:phase];
    }
  } else if (phase && steps.at(-1)!==phase && !(phase==='model_switch' && changes?.length)) steps=[...steps,phase];
  const wordGuideTitle=(event.type==='phase'||event.type==='snapshot'||event.type==='done')
    && typeof event.word_guide_title==='string' && event.word_guide_title
    ? event.word_guide_title : activity.wordGuideTitle;
  return steps===activity.steps && wordGuideTitle===activity.wordGuideTitle ? activity : {steps,wordGuideTitle};
}

export function activityText({active, stopping, reconnecting, outcome, tool}, phase) {
  if (stopping) return 'Останавливаю';
  if (reconnecting) return 'Восстанавливаю связь';
  if (active && phase?.kind==='model_switch') return 'Перехожу на '+phase.to+' · '+phase.reason;
  if (active && phase==='git_repository' && tool?.skill===phase && Object.hasOwn(gitActions,tool.input?.action)) {
    return gitActions[tool.input.action].activity;
  }
  if (active) return phaseLabel(phase);
  if (outcome==='error') return 'Ошибка выполнения';
  if (outcome==='stopped') return 'Остановлено';
  return 'Готово';
}

const plurals = new Intl.PluralRules('ru');
export function phaseCount(count) {
  return count+' '+({one:'этап',few:'этапа'}[plurals.select(count)]||'этапов');
}

// A hostname is enough context for navigation, never include the query or credentials.
export function currentSite(tool) {
  if(!['web_read','git_repository'].includes(tool?.skill)||typeof tool.input?.url!=='string')return '';
  try {
    const url=new URL(tool.input.url);
    return ['https:','http:'].includes(url.protocol)?url.hostname.replace(/^www\./,''):'';
  }catch{return '';}
}
