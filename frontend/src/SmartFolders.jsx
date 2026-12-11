import React, {useEffect, useRef, useState} from 'react';
import {Activity, Download, FileImage, FileText, FolderOpen, FolderPlus, Plus, Upload, Workflow} from 'lucide-react';
import {WORKSPACE_FILE_ACCEPT, OFFICE_FILE_LIMIT_MIB, imagePreviewUrl, isImageFile, uploadOfficeFile} from './officeUpload';
import Progress from './Progress';

const json = (method, body = {}) => ({method, body: JSON.stringify(body)});
const pathFor = id => `/smart-folders/${id}`;

export function FolderSelector({folders, selected, disabled, onChange, onManage}) {
  return <details className="chat-sources">
    <summary><FolderOpen size={16}/>Умные папки · {selected.length}</summary>
    <div className="chat-sources-menu">
      {folders.map(folder => <label className="checkbox-label" key={folder.id}>
        <input type="checkbox" checked={selected.includes(folder.id)} disabled={disabled || (selected.length >= 10 && !selected.includes(folder.id))}
          onChange={event => onChange(event.target.checked ? [...selected, folder.id] : selected.filter(id => id !== folder.id))}/>
        {folder.name} <small>{folder.count}</small>
      </label>)}
      <button type="button" className="button secondary" disabled={disabled} onClick={onManage}>Открыть умные папки</button>
    </div>
  </details>;
}

function FolderReview({api, folder, reportError, agents, models, onRuns, notify, display, preset}) {
  const [record, setRecord] = useState(undefined);
  const [draft, setDraft] = useState({agent: '', model: ''});
  const [approved, setApproved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const path = pathFor(folder) + '/review';
  const usableModels = new Set(models);
  useEffect(() => {
    const request = new AbortController();
    api(path, {signal: request.signal}).then(({rule}) => {
      if (request.signal.aborted) return;
      setRecord(rule);
      const selectedAgent = preset?.agent || rule;
      setDraft(selectedAgent ? {agent: selectedAgent.name || selectedAgent.agent, model: selectedAgent.model} : {agent: '', model: ''});
    }).catch(error => {if (!request.signal.aborted) setError(error.message);});
    return () => request.abort();
  }, [api, path, preset]);

  async function save(enabled) {
    setBusy(true);
    setApproved(false);
    try {
      const {rule} = await api(path, json('PUT', enabled ? {...draft, enabled} : {enabled}));
      setRecord(rule);
      notify?.(enabled ? 'Автопроверка включена' : 'Автопроверка приостановлена');
    } catch (error) {
      reportError(error);
    } finally {
      setBusy(false);
    }
  }

  return <details className="folder-review" open={preset ? true : undefined}>
    <summary><Workflow size={19}/><strong>Автопроверка договоров</strong>
      <span className={record?.enabled ? 'folder-review-enabled' : 'muted'}>
        {record?.enabled ? 'Включена' : record === undefined ? '—' : 'Выключена'}
      </span>
    </summary>
    <div className="folder-review-body">
      {error ? <p role="alert">{error}</p> : record === undefined ? <p role="status">Загружаем настройки…</p> :
        <form onSubmit={event => {event.preventDefault(); save(true);}}>
          <p>После включения правила новые Word, PDF и текстовые документы будут проверяться выбранной моделью. Готовый отчёт Word появится в «Запусках».</p>
          <div className="folder-review-fields">
            <label>Агент<select required value={draft.agent} disabled={busy} onChange={event => {
              const agent = agents.find(item => item.name === event.target.value);
              setApproved(false);
              setDraft({agent: agent?.name || '', model: usableModels.has(agent?.model) ? agent.model : ''});
            }}>
              <option value="">Выберите агента</option>
              {draft.agent && !agents.some(agent => agent.name === draft.agent) &&
                <option disabled value={draft.agent}>{display(draft.agent)} · недоступен</option>}
              {agents.map(agent => <option value={agent.name} key={agent.name}>{display(agent.name)}</option>)}
            </select></label>
            <label>Модель<select required value={draft.model} disabled={busy} onChange={event => {
              setApproved(false); setDraft({...draft, model: event.target.value});
            }}>
              <option value="">Выберите модель</option>
              {draft.model && !usableModels.has(draft.model) && <option disabled value={draft.model}>{draft.model} · недоступна</option>}
              {models.map(model => <option key={model}>{model}</option>)}
            </select></label>
          </div>
          <label className="checkbox-label folder-review-consent">
            <input type="checkbox" checked={approved} disabled={busy} onChange={event => setApproved(event.target.checked)}/>
            Разрешаю автоматически передавать текст новых договоров выбранной модели
          </label>
          <div className="button-row source-actions">
            <button type="submit" className="button primary"
              disabled={busy || !approved || !agents.some(agent => agent.name === draft.agent) || !usableModels.has(draft.model)}>
              {record?.enabled ? 'Сохранить правило' : 'Включить автопроверку'}
            </button>
            {record?.enabled && <button type="button" className="button secondary" disabled={busy} onClick={() => save(false)}>Приостановить</button>}
            <button type="button" className="button secondary" onClick={onRuns}><Activity size={15}/>Открыть запуски</button>
          </div>
        </form>}
    </div>
  </details>;
}

export default function SmartFolders({api, folders, reload, reportError, onConnect, selected, agents, models, onRuns, notify, display, preset}) {
  const [id, setId] = useState(preset?.folder || '');
  const [form, setForm] = useState(null);
  const [documents, setDocuments] = useState({files: [], next_offset: -1});
  const [library, setLibrary] = useState(null);
  const [selectedFiles, setSelectedFiles] = useState([]);
  const [busy, setBusy] = useState('');
  const [loading, setLoading] = useState(false);
  const [removeFolder, setRemoveFolder] = useState(false);
  const fileInput = useRef(null);
  const folder = folders.find(item => item.id === id) || folders[0];
  const folderId = folder?.id;

  useEffect(() => {
    if (!folderId) return;
    const controller = new AbortController();
    setDocuments({files: [], next_offset: -1});
    setLibrary(null);
    setSelectedFiles([]);
    setRemoveFolder(false);
    setLoading(true);
    api(pathFor(folderId) + '/files', {signal: controller.signal}).then(setDocuments)
      .catch(error => {if (!controller.signal.aborted) reportError(error);})
      .finally(() => {if (!controller.signal.aborted) setLoading(false);});
    return () => controller.abort();
  }, [api, folderId]);

  async function run(label, action) {
    if (busy) return;
    setBusy(label);
    try {await action();} catch (error) {reportError(error);}
    finally {setBusy('');}
  }

  async function reloadDocuments() {
    setDocuments(await api(pathFor(folderId) + '/files'));
    await reload();
  }

  function saveName(event) {
    event.preventDefault();
    run('Сохраняем папку', async () => {
      const saved = await api(form.id ? pathFor(form.id) : '/smart-folders', json(form.id ? 'PUT' : 'POST', {name: form.name}));
      await reload();
      setId(saved.id);
      setForm(null);
    });
  }

  function upload(event) {
    const files = Array.from(event.target.files);
    event.target.value = '';
    if (!files.length) return;
    run('Загружаем файлы', async () => {
      const errors = [];
      for (const [index, file] of files.entries()) {
        setBusy(`Загружаем ${index + 1} из ${files.length} · ${file.name}`);
        try {
          const uploaded = await uploadOfficeFile(file);
          await api(pathFor(folderId) + '/files', json('POST', {files: [uploaded.id]}));
        } catch (error) {errors.push(`${file.name}: ${error.message}`);}
      }
      await reloadDocuments();
      if (errors.length) throw new Error(errors.join('\n'));
    });
  }

  return <div className="workspace-page">
    <div className="page-heading"><div><h1>Умные папки</h1><p>Соберите документы и фото по теме и подключайте их к диалогу.</p></div>
      <button type="button" className="button primary" disabled={!!busy} onClick={() => setForm({name: ''})}><FolderPlus size={18}/>Новая папка</button></div>
    {form && <form className="panel smart-folder-form" onSubmit={saveName}><label>Название папки<input autoFocus required maxLength={100}
      value={form.name} onChange={event => setForm({...form, name: event.target.value})}/></label>
      <div className="button-row"><button className="button primary" disabled={!!busy || !form.name.trim()}>Сохранить</button>
        <button type="button" className="button secondary" disabled={!!busy} onClick={() => setForm(null)}>Отмена</button></div></form>}
    {busy && <div className="panel" role="status">{busy}<Progress label={busy}/></div>}
    {folder ? <div className="source-layout smart-folder-layout">
      <nav className="source-catalog" aria-label="Умные папки">{folders.map(item => <button key={item.id} type="button" disabled={!!busy}
        aria-pressed={folderId === item.id} onClick={() => setId(item.id)}><FolderOpen size={19}/><span><strong>{item.name}</strong><small>Файлы · {item.count}</small></span></button>)}</nav>
      <section className="panel smart-folder">
        <div className="source-form-heading"><h2>{folder.name}</h2><button className="button secondary" disabled={!!busy}
          onClick={() => setForm({id: folderId, name: folder.name})}>Переименовать</button></div>
        <div className="button-row source-actions">
          <button type="button" className="button primary" disabled={!!busy} onClick={() => fileInput.current.click()}><Upload size={16}/>Загрузить файлы</button>
          <input ref={fileInput} type="file" multiple accept={WORKSPACE_FILE_ACCEPT} hidden aria-label="Выбрать документы или фото" onChange={upload}/>
          <button type="button" className="button secondary" disabled={!!busy} onClick={() => run('Открываем личные файлы', async () => {
            setSelectedFiles([]); setLibrary(await api('/files'));
          })}><Plus size={16}/>Из личных файлов</button>
          <button type="button" className="button secondary" disabled={!!busy} onClick={() => run('Подключаем папку', () => onConnect(folderId))}>
            {selected.includes(folderId) ? 'Перейти в диалог' : 'Подключить к диалогу'}</button>
        </div>
        <p className="muted">Документы и фото HEIC, HEIF, JPEG, PNG или WebP до {OFFICE_FILE_LIMIT_MIB} МиБ на файл.</p>
        <FolderReview key={folderId} api={api} folder={folderId} reportError={reportError} agents={agents}
          models={models} onRuns={onRuns} notify={notify} display={display}
          preset={preset && (!preset.folder || preset.folder === folderId) ? preset : null}/>
        {library && <section className="smart-library" aria-label="Личные файлы">
          <h3>Личные файлы</h3>
          <div className="smart-library-list">{library.map(file => <label key={file.id} className="checkbox-label"><input type="checkbox" disabled={!!busy}
            checked={selectedFiles.includes(file.id)} onChange={event => setSelectedFiles(current => event.target.checked ? [...current, file.id] : current.filter(value => value !== file.id))}/>{file.name}</label>)}</div>
          {!library.length && <p className="muted">Личных файлов пока нет.</p>}
          <div className="button-row"><button type="button" className="button primary" disabled={!!busy || !selectedFiles.length}
            onClick={() => run('Добавляем документы', async () => {await api(pathFor(folderId) + '/files', json('POST', {files: selectedFiles})); setLibrary(null); await reloadDocuments();})}>Добавить выбранные</button>
            <button type="button" className="button secondary" disabled={!!busy} onClick={() => setLibrary(null)}>Закрыть</button></div>
        </section>}
        <ul className="smart-file-list">{documents.files.map(file => <li key={file.id}>
          {isImageFile(file) ? <><FileImage size={17}/><span><a href={imagePreviewUrl(file)} target="_blank" rel="noopener">{file.name}</a></span></> : <><FileText size={17}/><span>{file.name}</span></>}
          <a className="button secondary" href={file.url} aria-label={`Скачать ${file.name}`} title="Скачать"><Download size={15}/></a>
          <button type="button" className="button secondary" disabled={!!busy} onClick={() => run('Убираем документ', async () => {
            await api(pathFor(folderId) + '/files/' + file.id, json('DELETE')); await reloadDocuments();
          })}>Убрать из папки</button></li>)}</ul>
        {loading && <p role="status">Загружаем список…</p>}
        {!loading && !documents.files.length && <p className="muted">В папке пока нет файлов.</p>}
        {documents.next_offset >= 0 && <button className="button secondary" disabled={!!busy} onClick={() => run('Загружаем список', async () => {
          const next = await api(pathFor(folderId) + '/files?offset=' + documents.next_offset);
          setDocuments({...next, files: [...documents.files, ...next.files]});
        })}>Показать ещё</button>}
        <div className="smart-folder-footer">{removeFolder ? <><p>Удалить папку «{folder.name}»? Документы останутся в личных файлах.</p>
          <button className="button secondary" disabled={!!busy} onClick={() => run('Удаляем папку', async () => {
            await api(pathFor(folderId), json('DELETE')); await reload(); setRemoveFolder(false);
          })}>Да, удалить папку</button> <button className="button secondary" onClick={() => setRemoveFolder(false)}>Отмена</button></>
          : <button className="button secondary" disabled={!!busy} onClick={() => setRemoveFolder(true)}>Удалить папку</button>}</div>
      </section>
    </div> : <p className="panel muted">Создайте первую папку, чтобы добавить документы.</p>}
  </div>;
}
