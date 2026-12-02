import React, {useEffect, useRef, useState} from 'react';
import {Check, Circle, ExternalLink, Loader2, Rocket, TriangleAlert} from 'lucide-react';
import Markdown from './Markdown';
import {ReleaseSelect, useReleaseOptions} from './ReleaseOptions';

const emptyLaunch = {name: '', jira_project: '', jira_version: '', jira_version_id: null, redmine_project: '', redmine_version: ''};
const stages = [['jira', 'Jira'], ['redmine', 'Redmine'], ['draft', 'Черновик'], ['review', 'Подтверждение'], ['publishing', 'Confluence']];
const activeSteps = ['jira', 'redmine', 'publishing'];
const stageLabels = {jira: 'Собираю задачи Jira', redmine: 'Собираю задачи Redmine', draft: 'Черновик готов',
  review: 'Ожидает подтверждения', publishing: 'Публикация в Confluence', published: 'Опубликовано',
  failed: 'Сбор остановлен', verify_publication: 'Проверьте публикацию'};

function ProgressSteps({run}) {
  const failed = run.step === 'failed' || run.step === 'verify_publication';
  const current = stages.findIndex(([id]) => id === (run.failed_step || (run.step === 'verify_publication' ? 'publishing' : run.step)));
  return <ol className="release-steps" aria-label="Шаги подготовки релиза">
    {stages.map(([id, label], index) => {
      const done = run.step === 'published' || index < current;
      const selected = index === current;
      const Icon = done ? Check : selected && failed ? TriangleAlert : selected && activeSteps.includes(id) ? Loader2 : Circle;
      const count = run.sources[id];
      const project = run.launch[id + '_project'];
      return <li key={id} className={selected ? 'current' : done ? 'complete' : ''} aria-current={selected ? 'step' : undefined}>
        <Icon size={16} aria-hidden="true" className={selected && !failed && activeSteps.includes(id) ? 'spin' : ''}/>
        <div><strong>{label}</strong>{project && <small>{project} · {run.launch[id + '_version_name'] || run.launch[id + '_version']}</small>}
          {count && <small>Найдено {count.count}{count.truncated ? ' · неполная выборка' : ''}</small>}</div>
      </li>;
    })}
  </ol>;
}

function DraftEditor({api, run, configured, busy, onPreview}) {
  const [title, setTitle] = useState(run.title);
  const [markdown, setMarkdown] = useState(run.markdown);
  const [space, setSpace] = useState(run.destination?.space || '');
  const [parent, setParent] = useState(() => run.destination?.parent_id ? {
    value: run.destination.parent_id, name: run.destination.parent_title || 'Ранее выбранная страница',
  } : null);
  const [parentSearch, setParentSearch] = useState('');
  const [editing, setEditing] = useState(false);
  const spaces = useReleaseOptions(api, 'confluence', configured);
  const savedSpace = run.destination?.space_details && {value: run.destination.space,
    name: run.destination.space_details.name, code: run.destination.space_details.key};
  const validSpace = spaces.options.some(item => item.value === space) || savedSpace?.value === space;
  const search = parentSearch.trim();
  const parents = useReleaseOptions(api, 'confluence/pages', configured && validSpace, {space, q: search}, search ? 300 : 0);
  const noMatches = search && parents.enabled && !parents.loading && !parents.error && !parents.options.length && !parents.next_cursor;
  return <form className="release-editor" onSubmit={event => {
    event.preventDefault();
    onPreview({revision: run.revision, title, markdown, space, parent_id: parent?.value || ''});
  }}>
    <h3>Черновик release notes</h3>
    <fieldset disabled={busy}>
      <label>Заголовок страницы<input required maxLength={255} value={title} onChange={event => setTitle(event.target.value)}/></label>
      <div className="button-row" role="group" aria-label="Режим черновика">
        <button type="button" className="button secondary" aria-pressed={!editing} onClick={() => setEditing(false)}>Просмотр</button>
        <button type="button" className="button secondary" aria-pressed={editing} onClick={() => setEditing(true)}>Редактировать текст</button>
      </div>
      {editing ? <label>Текст release notes · Markdown<textarea rows={13} required maxLength={100000} value={markdown} onChange={event => setMarkdown(event.target.value)}/></label> :
        <div className="release-preview" aria-label="Черновик release notes"><Markdown text={markdown}/></div>}
      <div className="release-fields">
        <ReleaseSelect label="Пространство Confluence" placeholder="Выберите пространство" empty="Нет доступных пространств"
          catalog={spaces} value={space} saved={savedSpace} onChange={item => {setSpace(item.value); setParent(null); setParentSearch('');}}/>
        <div>
          {validSpace && <label>Поиск родительской страницы
            <input type="search" value={parentSearch} maxLength={120} placeholder="Часть названия"
              onChange={event => setParentSearch(event.target.value)} onKeyDown={event => {if (event.key === 'Enter') event.preventDefault();}}/>
          </label>}
          <ReleaseSelect label="Родительская страница" placeholder={validSpace ? 'Без родительской страницы' : 'Сначала выберите пространство'}
            empty="Без родительской страницы" catalog={parents} value={parent?.value} saved={parent} required={false}
            onChange={item => setParent(item || null)}/>
          {noMatches && <p className="muted" role="status">Страницы с таким названием не найдены.</p>}
        </div>
      </div>
      <button className="button primary" disabled={!configured || !title.trim() || !markdown.trim() || markdown.length > 100000 || !validSpace}>
        {busy ? 'Проверяю место публикации…' : 'Предпросмотр публикации'}
      </button>
    </fieldset>
  </form>;
}

export default function Releases({api, onConnections}) {
  const [overview, setOverview] = useState(null);
  const [launch, setLaunch] = useState(emptyLaunch);
  const [selected, setSelected] = useState('');
  const [run, setRun] = useState(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const progress = useRef(null);
  const view = run?.id === selected ? run : null;
  const tracking = activeSteps.includes(view?.step);
  const connection = overview?.connections || {};
  const jiraProjects = useReleaseOptions(api, 'jira', connection.jira);
  const redmineProjects = useReleaseOptions(api, 'redmine', connection.redmine);
  const jiraProject = jiraProjects.options.find(item => item.value === launch.jira_project || item.id === launch.jira_project);
  const redmineProject = redmineProjects.options.find(item => item.value === launch.redmine_project || item.id === launch.redmine_project);
  const jiraVersions = useReleaseOptions(api, 'jira', !!jiraProject, {project: jiraProject?.value});
  const redmineVersions = useReleaseOptions(api, 'redmine', !!redmineProject, {project: redmineProject?.value});
  const jiraVersion = jiraVersions.options.find(item => launch.jira_version_id ? item.value === launch.jira_version_id : item.name === launch.jira_version);
  const redmineVersion = redmineVersions.options.find(item => item.value === launch.redmine_version);
  const canCollect = jiraProject && jiraVersion && redmineProject && redmineVersion;

  useEffect(() => {
    if (view?.id && matchMedia('(max-width:790px)').matches) progress.current?.scrollIntoView({block: 'start'});
  }, [view?.id]);

  useEffect(() => {
    const request = new AbortController();
    api('/releases', {signal: request.signal}).then(data => {
      setOverview(data);
      setSelected(data.runs[0]?.id || '');
    }).catch(error => {if (!request.signal.aborted) setError(error.message);});
    return () => request.abort();
  }, [api]);

  function apply(next) {
    setRun(next);
    setOverview(current => {
      if (!current) return current;
      const summary = {id: next.id, title: next.title, step: next.step, created: next.created};
      const runs = current.runs.some(item => item.id === next.id)
        ? current.runs.map(item => item.id === next.id ? summary : item) : [summary, ...current.runs].slice(0, 25);
      return {...current, runs};
    });
  }

  useEffect(() => {
    if (!selected) return undefined;
    const request = new AbortController();
    let timer;
    async function refresh() {
      try {
        const next = await api('/releases/' + selected, {signal: request.signal});
        if (request.signal.aborted) return;
        apply(next);
        if (activeSteps.includes(next.step)) timer = setTimeout(refresh, 850);
      } catch (error) {
        if (request.signal.aborted) return;
        setError(error.message);
        if (tracking) timer = setTimeout(refresh, 2000);
      }
    }
    refresh();
    return () => {request.abort(); clearTimeout(timer);};
  }, [api, selected, tracking]);

  async function submit(path, body) {
    setBusy(true);
    setError('');
    try {
      const next = await api(path, {method: 'POST', body: JSON.stringify(body)});
      apply(next);
      setSelected(next.id);
    } catch (error) {
      setError(error.message);
      if (view) {
        try {apply(await api('/releases/' + view.id));} catch {}
      }
    } finally {setBusy(false);}
  }

  function collect(event) {
    event.preventDefault();
    if (!canCollect) return;
    submit('/releases', {name: launch.name.trim(), jira_project: jiraProject.value, jira_version: jiraVersion.name,
      jira_version_id: jiraVersion.value, redmine_project: redmineProject.value, redmine_version: redmineVersion.value,
      redmine_version_name: redmineVersion.name});
  }

  const ready = overview && connection.jira && connection.redmine;
  const path = view ? '/releases/' + view.id : '';
  return <div className="workspace-page releases-page">
    <div className="page-heading"><div><h1>Подготовка релиза</h1><p>Закрытые задачи Jira и Redmine, черновик и публикация в Confluence.</p></div></div>
    {error && <p className="panel" role="alert">{error}</p>}
    {overview && (!ready || !connection.confluence) && <div className="panel release-connections">
      <span>Настройте подключение {['jira', 'redmine', 'confluence'].filter(name => !connection[name]).map(name => ({jira:'Jira', redmine:'Redmine', confluence:'Confluence'})[name]).join(', ')}.</span>
      <button className="button secondary" onClick={onConnections}>Открыть подключения</button>
    </div>}
    <div className="release-layout">
      <div className="release-sidebar">
        <form className="panel" onSubmit={collect}>
          <h2>Новый релиз</h2>
          <fieldset disabled={busy || !ready}>
            <label>Название релиза<input required maxLength={200} placeholder="1.8.0" value={launch.name}
              onChange={event => setLaunch(current => ({...current, name: event.target.value}))}/></label>
            <ReleaseSelect label="Проект Jira" placeholder="Выберите проект" empty="Нет доступных проектов Jira"
              catalog={jiraProjects} value={jiraProject?.value} onChange={item => setLaunch(current => ({...current,
                jira_project: item.value, jira_version: '', jira_version_id: null}))}/>
            <ReleaseSelect label="Версия Jira" placeholder={jiraProject ? 'Выберите версию' : 'Сначала выберите проект'} empty="В проекте нет версий"
              catalog={jiraVersions} value={jiraVersion?.value} onChange={item => setLaunch(current => ({...current,
                jira_version: item.name, jira_version_id: item.value}))}/>
            <ReleaseSelect label="Проект Redmine" placeholder="Выберите проект" empty="Нет доступных проектов Redmine"
              catalog={redmineProjects} value={redmineProject?.value} onChange={item => setLaunch(current => ({...current,
                redmine_project: item.value, redmine_version: ''}))}/>
            <ReleaseSelect label="Версия Redmine" placeholder={redmineProject ? 'Выберите версию' : 'Сначала выберите проект'} empty="В проекте нет версий"
              catalog={redmineVersions} value={redmineVersion?.value} onChange={item => setLaunch(current => ({...current, redmine_version: item.value}))}/>
            <button className="button primary" disabled={tracking || !canCollect}><Rocket size={16}/>Собрать задачи</button>
          </fieldset>
        </form>
        {!!overview?.runs.length && <section className="panel release-history">
          <h2>Последние запуски</h2>
          {overview.runs.map(item => <button type="button" className="button secondary" aria-pressed={selected === item.id}
            key={item.id} disabled={busy} onClick={() => {setError(''); setSelected(item.id);}}>
            <strong>{item.title}</strong><small>{stageLabels[item.step]} · {new Date(item.created * 1000).toLocaleDateString('ru-RU')}</small>
          </button>)}
        </section>}
      </div>
      <section ref={progress} className="panel release-current" aria-label="Ход подготовки релиза">
        {view ? <>
          <div className="release-title"><h2>{view.title}</h2><p role="status">{stageLabels[view.step]}</p></div>
          <ProgressSteps run={view}/>
          {view.error && <p className="release-error" role="alert">{view.error}</p>}
          {view.step === 'failed' && <button className="button secondary" disabled={busy} onClick={() => setLaunch(view.launch)}>Перенести параметры в новый запуск</button>}
          {view.step === 'draft' && <DraftEditor key={view.id + ':' + view.revision} api={api} run={view} configured={connection.confluence}
            busy={busy} onPreview={draft => submit(path + '/preview', draft)}/>}
          {['review', 'publishing', 'published', 'verify_publication'].includes(view.step) && <>
            <dl className="release-target"><div><dt>Сервер</dt><dd>{view.review.server}</dd></div>
              <div><dt>Пространство</dt><dd>{view.review.space_details?.name || view.review.space}
                {view.review.space_details?.key && view.review.space_details.key !== view.review.space_details.name && <> ({view.review.space_details.key})</>}</dd></div>
              {view.review.parent_id && <div><dt>Родительская страница</dt><dd>{view.review.parent_title || view.review.parent_id}</dd></div>}
            </dl>
            <div className="release-preview" aria-label="Черновик release notes"><Markdown text={view.markdown}/></div>
          </>}
          {view.step === 'review' && <div className="button-row">
            <button className="button primary" disabled={busy} onClick={() => submit(path + '/publish', {preview_id: view.review.id, approved: true})}>
              Подтвердить и опубликовать
            </button>
            <button className="button secondary" disabled={busy} onClick={() => submit(path + '/edit', {preview_id: view.review.id})}>Вернуться к редактированию</button>
          </div>}
          {view.step === 'verify_publication' && <p>Проверьте, появилась ли страница «{view.title}» на <a href={view.review.server} target="_blank" rel="noreferrer">сервере Confluence</a>.</p>}
          {view.step === 'published' && <a className="button primary inline-flex items-center gap-2" href={view.result.url} target="_blank" rel="noreferrer">
            Открыть страницу Confluence<ExternalLink size={16}/>
          </a>}
        </> : <p role="status">{selected || !overview ? 'Загружаю ход подготовки…' : 'Запустите сбор задач, чтобы увидеть шаги подготовки.'}</p>}
      </section>
    </div>
  </div>;
}
