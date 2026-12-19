import React from 'react';
import {skillLabel} from './SkillActivity';
import {gitActions} from './git-repository';
import {isMailReader,mailApproval} from './mail-batch';
import {exchangeTools, exchangePreview} from './exchange-tools';

const actionLabels = {
  git_repository: 'прочитать публичный Git-репозиторий',
  smart_folder_read: 'прочитать документы умной папки',
  delegate_tasks: 'передать поручения помощникам',
  contract_team: 'проверить договор и сверить приложения командой',
  imap_read: 'прочитать письма по IMAP', gmail_read: 'прочитать письма из Gmail',
  yandex_mail_read: 'прочитать письма из Яндекс Почты', mailru_mail_read:'прочитать письма из Mail.ru',
  caldav_read: 'прочитать события календаря',
  rss_read: 'прочитать публикации из RSS', office_read: 'прочитать документ', office_redline: 'сохранить Word с правками',
  office_compare_redline: 'сохранить сравнение документов в Word', office_edit: 'сохранить отредактированную копию',
  image_generate: 'сгенерировать изображение', knowledge_index: 'добавить документ в базу знаний',
  presentation_create: 'собрать презентацию', garant_search: 'выполнить поиск в ГАРАНТе',
  garant_info: 'проверить реквизиты документа в ГАРАНТе', garant_excerpt: 'прочитать фрагмент документа в ГАРАНТе',
  knowledge_search: 'выполнить поиск по базе знаний', knowledge_forget: 'удалить документ из индекса базы знаний',
  ssh_run: 'выполнить команду на SSH-сервере', confluence_publish_release: 'опубликовать заметки о релизе в Confluence',
  jira_create_issue: 'создать задачу в Jira', jira_update_issue: 'изменить задачу в Jira',
  redmine_create_issue: 'создать задачу в Redmine', redmine_update_issue: 'изменить задачу в Redmine',
  bitrix24_create_task: 'создать задачу в Битрикс24', bitrix24_update_task: 'изменить задачу в Битрикс24',
  schedule_save: 'сохранить задание по расписанию', schedule_control: 'изменить состояние задания',
};
const fields = {
  url: 'Адрес', ref: 'Ветка, тег или коммит', path: 'Путь', page: 'Страница',
  endpoint: 'Внешний сервер',
  contract: 'Договор', appendices: 'Приложения',
  folder: 'Папка', limit: 'Максимум записей', query: 'Запрос', start: 'Начало периода', end: 'Конец периода', calendar: 'Календарь',
  agent: 'Помощник', assignments: 'Поручения', files: 'Вложения',
  file_id: 'Исходный файл', other_id: 'Файл для сравнения', name: 'Название', prompt: 'Описание', size: 'Размер',
  target: 'Цель', command: 'Команда', input: 'Параметры запроса', notice: 'Что произойдёт', model: 'Модель', provider: 'Провайдер',
  markdown: 'Текст публикации', title: 'Заголовок', page_id: 'Страница', parent_id: 'Родительская страница', space: 'Пространство',
  server: 'Сервер', api_url: 'Адрес API', fields: 'Что изменится', request_fields: 'Поля запроса', current: 'Текущие значения',
  task: 'Задание', message: 'Запрос агенту', next_run_local: 'Следующий запуск', automatic_source_reading: 'Фоновое чтение источников',
  web_reading: 'Веб-доступ', action: 'Операция', operation: 'Операция', network: 'Сетевые адреса',
  filesystem: 'Пути к файлам', subprocess: 'Запуск программы', inventory: 'Список адресов и ожидаемых портов',
  slide_count: 'Слайдов', image_count: 'Иллюстраций', illustrations: 'Описания для провайдера',
  slide: 'Слайд', replace_slide: 'Изменить только слайд', style_from_slide: 'Образец оформления', topic: 'Документ ГАРАНТа',
};
const mailFields = {...fields,account:'Почтовый ящик',query:'Условия поиска',limit:'Сколько писем',batch_size:'Писем за один шаг'};
const exchangeFields = {...fields,service:'Подключение',account:'Учётная запись',to:'Кому',cc:'Копия',subject:'Тема',
  body:'Текст',location:'Место',start:'Начало',end:'Окончание',message_id:'ID письма',unread:'Только непрочитанные',offset:'Пропустить записей'};

export function approvalTitle(row) {
  if (row.skill === 'exchange_access') return 'Разрешить Exchange на это задание?';
  if (exchangeTools[row.skill]) return `Разрешить агенту ${exchangeTools[row.skill].approval}?`;
  if (row.skill === 'presentation_create' && row.preview?.replace_slide) return `Изменить слайд № ${row.preview.replace_slide} в копии презентации?`;
  if (row.tool_title) return 'Разрешить вызов «' + row.tool_title + '»?';
  return actionLabels[row.skill] ? `Разрешить агенту ${actionLabels[row.skill]}?` : `Разрешить действие «${skillLabel(row.skill)}»?`;
}

export function ExchangeScopeDetails({row, accounts, selected, toggle, busy}) {
  const first = row.exchange_scope?.first_skill;
  const tool = exchangeTools[first];
  const preview = row.preview || row.input || {};
  const {notice, service, server, account, fields: defaultSummary, ...values} = preview;
  const drafts = selected.some(name => name.endsWith('_create_draft'));
  const events = selected.some(name => name.endsWith('_create_event'));
  const details = exchangePreview(values);
  const firstLabel = tool && <>Первое действие · {tool.title}{!selected.includes(first) && ' · Не разрешено'}</>;
  return <>
    <p>Только для этого запроса, без повторных вопросов. Письма и приглашения не отправляются.</p>
    {accounts.map(item => <fieldset disabled={busy} key={item.source}>
      <legend>{item.service}{item.account && <> · <bdi>{item.account}</bdi></>}
        {item.server && <span> · <bdi>{item.server}</bdi></span>}
      </legend>
      <div className="exchange-options">
        {item.actions.map(action => <label key={action.name}>
          <input type="checkbox" checked={selected.includes(action.name)} onChange={() => toggle(action.name)}/>
          {action.title}
        </label>)}
      </div>
    </fieldset>)}
    {(drafts || events) && <p role="status">Агент сможет создать несколько {drafts && events
      ? 'черновиков и событий' : drafts ? 'черновиков' : 'событий'} без дополнительного подтверждения.</p>}
    {tool && (notice || Object.keys(details).length ? <details open={tool.write}>
      <summary>{firstLabel}</summary>
      {notice && selected.includes(first) && <p className="approval-notice">{notice}</p>}
      <DataFields data={details} labels={exchangeFields}/>
    </details> : <p>{firstLabel}</p>)}
  </>;
}

function valueDisplay(value) {
  if (typeof value === 'boolean') return value ? 'Да' : 'Нет';
  if (Array.isArray(value)) return value.length ? <ul>{value.map((item, index) => <li key={index}>{valueDisplay(item)}</li>)}</ul> : 'Нет';
  if (value && typeof value === 'object') return <DataFields data={value}/>;
  return value == null || value === '' ? '—' : String(value);
}

function DataFields({data,labels=fields}) {
  return <dl className="approval-fields">{Object.entries(data).map(([field, value]) => <div key={field}>
    <dt>{labels[field] || field.replaceAll('_', ' ')}</dt><dd>{valueDisplay(value)}</dd>
  </div>)}</dl>;
}

export default function ApprovalDetails({row}) {
  const {notice, request_fields, current, ...values} = row.preview || row.input || {};
  if (row.skill === 'git_repository' && Object.hasOwn(gitActions, values.action)) {
    values.action = gitActions[values.action].title;
  }
  if (row.skill==='delegate_tasks' && Array.isArray(values.assignments)) return <>
    <p className="approval-notice">{notice}</p>
    <div className="helper-plan">{values.assignments.map(item=><div key={item.agent}>
      <strong>{item.title||item.agent}</strong>
      <small>{item.model}</small>
      <p>{item.task}</p>
      <small>{item.files.length ? item.files.join(' · ') : 'Без вложений'}</small>
    </div>)}</div>
  </>;
  const rights = Object.fromEntries(Object.entries(row.permissions || {}).filter(([, value]) => Array.isArray(value) ? value.length : value));
  return <>
    {notice && <p className="approval-notice">{notice}</p>}
    {exchangeTools[row.skill] ? <DataFields data={exchangePreview(values)} labels={exchangeFields}/> :
      isMailReader(row.skill) ? <DataFields data={mailApproval(values)} labels={mailFields}/> : <DataFields data={values}/>}
    {(request_fields || current || Object.keys(rights).length > 0) && <details className="approval-more">
      <summary>Дополнительные детали и права</summary>
      <DataFields data={{...(request_fields ? {request_fields} : {}), ...(current ? {current} : {}), ...rights}}/>
    </details>}
  </>;
}
