import AutoModelSettings from './AutoModelSettings';
import {changeProvider, providersForSave} from './auto-model-settings.js';
import PrivacyConnection from './PrivacyConnection';
import Progress from './Progress';
import ModelToolsSettings from './ModelToolsSettings';
import Users from './Users';
import ModelDiscovery from './ModelDiscovery';
import SourceSettings from './SourceSettings';
import MCPConnections from './MCPConnections';
import CloudServices from './CloudServices';
import ExchangeConnection from './ExchangeConnection';
import React, {useEffect, useState} from 'react';
const chatModels=entry=>entry.base_url?.includes('api.openai.com')?entry.models.filter(m=>!/(embedding|image|dall-e|whisper|tts|moderation|realtime|transcribe|audio|instruct|codex|deep-research|^babbage|^davinci)/i.test(m)):entry.models;
const labels = {
 owner_user_id:'ID владельца бота в Mattermost', allow_direct_messages:'Принимать личные чаты других пользователей',
 command_trigger:'Команда помощника без /', enabled:'Включено', type:'Тип', base_url:'Адрес API',
 verify_tls:'Проверять TLS-сертификат API',
 api_key:'API-ключ', models:'Модели (JSON-массив)', username:'Логин / JID', url:'Адрес сервера',
 agent:'Агент (пусто — обычный чат)', model:'Модель обычного чата', secret:'Токен / пароль',
 allowed:'Разрешённые ID чатов или JID (по одному на строку)',
};
function Field({name,value,onChange,present,onInvalid}) {
 const list = name === 'allowed';
 const structured = Array.isArray(value);
 const display = list ? value.join('\n') : structured ? JSON.stringify(value,null,2) : value ?? '';
 const [text,setText] = useState(display);
 useEffect(() => setText(display), [display]);
 if (typeof value === 'boolean') return <label className="checkbox-label">
  <input type="checkbox" checked={value} onChange={event => onChange(event.target.checked)}/>{labels[name]||name}
 </label>;
 function commit() {
  try {
   const values = list ? text.split('\n').map(line => line.trim()).filter(Boolean) : JSON.parse(text);
   if (name === 'models' && (!Array.isArray(values) || values.some(m => typeof m !== 'string' || !m.trim()))) throw Error();
   onChange(values);
  } catch {
   onInvalid?.(Error('Проверьте список моделей в формате JSON'));
   setText(display);
  }
 }
 return <label>{labels[name]||name}{structured
  ? <textarea value={text} rows={3} onChange={event => setText(event.target.value)} onBlur={commit}/>
  : <input type={['api_key','secret'].includes(name) ? 'password' : 'text'} value={text}
    placeholder={present?'Уже сохранён; пустое поле сохраняет значение':''}
    onChange={event => {setText(event.target.value);onChange(event.target.value);}}/>}
 </label>;
}
function initialTab() {
 const source = new URLSearchParams(location.search).get('cloud');
 return source === 'google' ? 'cloud' : source === 'exchange' ? 'exchange' : '';
}

export default function Connections({api,currentUser,refresh,notify,reportError,onTestRelease, exchangeSetup, privacySetup=false}) {
 const isAdmin = !!currentUser?.admin;
 const settingsPath = isAdmin ? '/settings' : '/connections/settings';
 const [channelStates,setChannelStates]=useState([]),[tab,setTab]=useState(privacySetup?'providers':exchangeSetup?'exchange':initialTab),[selected,setSelected]=useState({}),[data,setData]=useState(null),[busy,setBusy]=useState(false),[tests,setTests]=useState({}),[results,setResults]=useState({}),[presets,setPresets]=useState({}),[testModels,setTestModels]=useState({}),[activeTest,setActiveTest]=useState('');
 const activeTab = !tab || (!isAdmin && !['connections', 'channels', 'mcp', 'cloud', 'exchange'].includes(tab)) ? 'connections' : tab;
 useEffect(()=>{const load=()=>api('/channels/status').then(setChannelStates).catch(()=>{});load();const t=setInterval(load,5000);return()=>clearInterval(t)},[api]);
 useEffect(() => {
  const controller = new AbortController();
  const options = {signal: controller.signal};
  const failed = error => {if (!controller.signal.aborted) reportError(error);};
  api(settingsPath, options).then(value => {if (!controller.signal.aborted) {
    setData({path: settingsPath, value});
    if (privacySetup && isAdmin) {
     const models = Object.entries(value.providers);
     const local = models.find(([,p])=>p.privacy_model) || models.find(([,p])=>p.type==='ollama');
     if (local) setSelected({providers:local[0]});
    }
   }}).catch(failed);
  if (isAdmin) {
   api('/connection-examples', options).then(examples => {if (!controller.signal.aborted) setTests(Object.fromEntries(Object.entries(examples).map(([name,input])=>[name,JSON.stringify(input,null,2)])));}).catch(failed);
   api('/provider-presets', options).then(value => {if (!controller.signal.aborted) setPresets(value);}).catch(failed);
  }
  return () => controller.abort();
 }, [api, isAdmin, settingsPath, privacySetup]);
 const settings = data?.path === settingsPath ? data.value : null;
 function setSettings(update) {
  setData(current => ({path: settingsPath, value: typeof update === 'function' ? update(current.value) : update}));
 }
 if (!settings) return <div className="workspace-page"><p role="status">Загрузка подключений…</p><Progress label="Загружаются подключения"/></div>;
 async function save() {
  setBusy(true);
  try {
   const {connections, ...editable} = settings;
   if (isAdmin && editable.providers) editable.providers = providersForSave(editable.providers);
   setSettings(await api(settingsPath,{method:'PUT',body:JSON.stringify(editable)}));
   await refresh();
   notify('Подключения сохранены');
   return true;
  } catch (error) {reportError(error);return false;}
  finally {setBusy(false);}
 }
 async function test(name, channel = false) {
  setActiveTest(name);
  try {
   if (!await save()) return;
   const model = name.includes(':') && !channel;
   const payload = channel ? {} : model ? {model: name} : JSON.parse(tests[name] || '{}');
   const output = await api(channel ? '/channels/'+name+'/test' : model ? '/providers/test' : '/connections/'+name+'/test',
    {method:'POST',body:JSON.stringify(payload)});
   setResults(current => ({...current, [channel ? 'channel:'+name : name]: JSON.stringify(output,null,2)}));
  } catch (error) {reportError(error);}
  finally {setActiveTest('');}
 }
 function changeField(group, name, key, value) {
  setSettings(current => {
   const previous = current[group][name];
   const next = group === 'providers' ? changeProvider(previous, key, value) : {...previous, [key]: value};
   return {...current, [group]: {...current[group], [name]: next}};
  });
 }
 function section(group,title){return <section><h2>{title}</h2><label>Выберите подключение<select value={selected[group]||Object.keys(settings[group])[0]||''} onChange={e=>setSelected(v=>({...v,[group]:e.target.value}))}>{Object.keys(settings[group]).map(name=><option key={name} value={name}>{presets[name]?.title||name}</option>)}</select></label><div className="settings-card">{Object.entries(settings[group]).filter(([name])=>name===(selected[group]||Object.keys(settings[group])[0])).map(([name,entry])=><div className="panel" key={name} id={group+'-'+name}><h2>{group==='providers'?(presets[name]?.title||name):name}</h2>{group==='channels'&&<><p className="muted">{({running:'Бот подключён',connecting:'Подключение…',stopped:'Остановлен',error:'Ошибка'})[channelStates.find(c=>c.name===name)?.status]||'Остановлен'} · {channelStates.find(c=>c.name===name)?.error||'После включения бот запускается автоматически'}</p><button className="button secondary" disabled={busy||!!activeTest} onClick={()=>test(name,true)}>Сохранить и проверить бота</button>{results['channel:'+name]&&<pre className="test-output">{results['channel:'+name]}</pre>}</>}{group==='providers'&&presets[name]&&<p className="muted"><a href={presets[name].key_url} target="_blank" rel="noreferrer">Создать API-ключ ↗</a></p>}{group==='providers'&&<PrivacyConnection name={name} entry={entry} models={chatModels(entry)} setSettings={setSettings}/>}
 {Object.entries(group==='providers' ? {verify_tls:true,...entry} : entry).filter(([k])=>!k.endsWith('_present')&&!k.endsWith('_env')&&!['api_key','password','secret','privacy_model','privacy_server','routing'].includes(k)).map(([key,value])=><Field key={key} name={key} value={value} present={entry[key+'_present']} onInvalid={reportError} onChange={v=>changeField(group, name, key, v)}/>)}{['api_key','password','secret'].filter(k=>(k+'_present' in entry) || (k in entry)).map(k=><Field key={k} name={k} value={entry[k]??''} present={entry[k+'_present']} onChange={v=>setSettings(d=>({...d,[group]:{...d[group],[name]:{...d[group][name],[k]:v}}}))}/>)}{group==='providers' && <>{entry.verify_tls===false&&<p className="muted">Сертификат по этому адресу проверяться не будет. Отключайте проверку только для доверенного сервера.</p>}<ModelDiscovery name={name} entry={entry} onModels={models=>{const suitable=chatModels({...entry,models});refresh().catch(reportError);changeField(group,name,'models',models);setTestModels(current=>({...current,[name]:suitable.includes(current[name])?current[name]:suitable[0]}));}}/>
  {isAdmin && <AutoModelSettings entry={entry} models={chatModels(entry)} onChange={routing=>changeField(group,name,'routing',routing)}/>}
  <label>Модель для проверки<select value={testModels[name]||chatModels(entry)[0]||''} onChange={e=>setTestModels({...testModels,[name]:e.target.value})}>{chatModels(entry).map(m=><option key={m} value={m}>{m}</option>)}</select></label><button className="button secondary" disabled={busy||!!activeTest||!chatModels(entry).length} onClick={()=>test(name+':'+(testModels[name]||chatModels(entry)[0]))}>Сохранить и проверить модель</button></>}{group==='providers' && results[name+':'+(testModels[name]||chatModels(entry)[0])] && <pre>{results[name+':'+(testModels[name]||chatModels(entry)[0])]}</pre>}</div>)}</div></section>}
 return <div className="workspace-page"><div className="page-heading"><div><h1>Подключения</h1><p>{isAdmin ? 'Модели, источники и мессенджеры.' : 'Ваши личные источники данных и мессенджеры.'}</p></div>{!['connections', 'users', 'tests', 'mcp', 'cloud', 'exchange'].includes(activeTab) && <button className="button primary" disabled={busy||!!activeTest} onClick={save}>Сохранить настройки</button>}</div><nav className="settings-tabs" aria-label="Разделы настроек">{[['connections','Источники'],['cloud','Google, Яндекс и Mail'],['exchange','Exchange'],['mcp','MCP'],...(isAdmin?[['providers','Модели']]:[]),['channels','Мессенджеры'],...(isAdmin?[['tests','Проверка'],['tools','Изображения и база знаний'],['users','Пользователи']]:[])].map(([id,label])=><button type="button" key={id} className={activeTab===id?'active':''} onClick={()=>setTab(id)}>{label}</button>)}</nav>{activeTab==='mcp'&&<MCPConnections api={api}/>}
 {activeTab==='exchange'&&<ExchangeConnection initialSource={exchangeSetup} api={api} sources={settings.connections}
   onSaved={(name, entry) => {setSettings(current => ({...current, connections: {...current.connections, [name]: entry}})); refresh().catch(reportError);}}/>}
 {activeTab==='cloud'&&<CloudServices api={api} sources={settings.connections} notify={notify}
   onSaved={(name, entry) => {setSettings(current => ({...current, connections: {...current.connections, [name]: entry}})); refresh().catch(reportError);}}/>}
 {activeTest&&<div className="panel connection-progress" role="status"><p>Выполняется проверка · {activeTest}</p><Progress label="Выполняется проверка"/></div>}{isAdmin&&activeTab==='users'&&<Users api={api} currentUser={currentUser} notify={notify} reportError={reportError}/>}{isAdmin&&activeTab==='tools'&&<ModelToolsSettings data={settings} setData={setSettings} api={api} reportError={reportError}/>}{isAdmin&&activeTab==='providers'&&<><section className="panel"><h2>Подключить модель</h2><p className="muted">Для облачной модели укажите API-ключ. Для приватных процессов отметьте доверенную текстовую модель в её подключении.</p><div className="button-row"><button className="button secondary" onClick={()=>{
    const found=Object.entries(settings.providers).find(([,p])=>p.type==='ollama');
    let name=found?.[0] || 'ollama';
    if (!found) {
     while (settings.providers[name]) name+='_local';
     setSettings(d=>({...d,providers:{...d.providers,[name]:{type:'ollama',base_url:'http://127.0.0.1:11434',api_key_env:null,models:['llama3.1:8b']}}}));
    }
    setSelected(v=>({...v,providers:name}));
   }}>Настроить Ollama</button>{Object.entries(presets).map(([id,preset])=><button className="button secondary" key={id} onClick={()=>{if(settings.providers[id]){setSelected(v=>({...v,providers:id}));return;}setSelected(v=>({...v,providers:id}));setSettings(d=>({...d,providers:{...d.providers,[id]:structuredClone(preset.config)}}));notify('Настройки добавлены. Введите API-ключ и сохраните.')}}>{settings.providers[id]?'Настроить':'Добавить'} {preset.title}</button>)}</div></section>{section('providers','Модели')}<button className="button secondary" onClick={()=>{const name=window.prompt('Имя провайдера (латиницей)');if(name && /^[a-z][a-z0-9_]*$/.test(name))setSettings({...settings,providers:{...settings.providers,[name]:{type:'openai',base_url:'http://localhost:1234/v1',api_key_env:null,api_key:'',models:[]}}})}}>Добавить провайдера</button></>}<div hidden={activeTab !== 'connections'}>
  <SourceSettings active={activeTab === 'connections'} sources={settings.connections} api={api} refresh={refresh} reportError={reportError}
    onSaved={(name, entry) => setSettings(current => ({...current, connections: {...current.connections, [name]: entry}}))}/>
 </div>{isAdmin&&activeTab==='tests'&&<section className="panel"><h2>Проверка источников и навыков</h2><button type="button" className="button secondary" onClick={onTestRelease}>Открыть тест подготовки релиза</button><p className="muted">Проверка читает реальные данные после сохранения настроек. IMAP и CalDAV не изменяют письма и события.</p>{['web_read','web_search','imap_read','caldav_read','rss_read','morning_digest','meeting_prep','topic_monitor','commitment_scan','invoice_check','reply_drafts','task_dispatch','stalled_tasks','release_notes','one_c_read','jira_search','jira_issue','confluence_search','confluence_page','redmine_issues','redmine_issue','bitrix24_tasks','bitrix24_task','bitrix24_leads'].map(name=><details key={name} className="connection-test"><summary>{name}</summary><label>Входные данные<textarea rows={3} placeholder="Входные данные навыка — JSON" value={tests[name]||''} onChange={e=>setTests({...tests,[name]:e.target.value})}/></label><button className="button secondary" disabled={busy||!!activeTest} onClick={()=>test(name)}>Сохранить и проверить {name}</button>{results[name]&&<pre className="test-output">{results[name]}</pre>}</details>)}</section>}{activeTab==='channels'&&<>{section('channels','Telegram · Mattermost · XMPP')}<div className="button-row">{['telegram','mattermost','xmpp'].map(type=><button className="button secondary" key={type} onClick={()=>{
 const existing=Object.entries(settings.channels).find(([, channel])=>channel.type===type)?.[0];
 let name=existing || type;
 if (!existing) {
   let suffix=2;
   while (settings.channels[name]) name=type+'_'+suffix++;
 }
 if (!existing) setSettings(current=>({...current,channels:{...current.channels,[name]:{type,enabled:false,agent:'office_assistant',url:'',username:'',secret:'',secret_env:null,allowed:[]}}}));
 setSelected(current=>({...current,channels:name}));
}}>{Object.values(settings.channels).some(channel=>channel.type===type)?'Настроить':'Добавить'} {type}</button>)}</div><p className="muted">После сохранения включённый бот запускается на сервере автоматически. Альтернатива для CLI: python -m superagent channels run ИМЯ. Для Telegram allowed — ID чатов, Mattermost — ID каналов, XMPP — bare JID. В Mattermost ответьте трёхзначным кодом, который пришлёт бот. Запись данных и SSH подтверждайте в веб-интерфейсе.</p></>}</div>;
}
