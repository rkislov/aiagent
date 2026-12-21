import {HistoryProgress, useRecentHistory} from './HistoryProgress';
import ModelCenter from './ModelCenter';
import {Cpu as ModelIcon} from 'lucide-react';
import MessageQueue from './MessageQueue';
import {emptyQueue, nextMessage, updateQueues} from './message-queue';
import ResultPanel from './ResultPanel';
import ArtifactPanel from './ArtifactPanel';
import {ArtifactButtons, ArtifactsButton, useChatArtifacts} from './ChatArtifacts';
import {answerDocument} from './artifact-library';
import ChatScroll from './ChatScroll';
import Continuations,{useContinuations} from './Continuations';
import TemporaryChat from './TemporaryChat';
import {reasoningControl, reasoningMenu} from './reasoning';
import {useTokenBudget} from './TokenBudget';
import ClientDraft, {UserMessage} from './ClientDraft';
import {draftId, draftMessage} from './client-draft';
import {contextTokens} from './token-budget';
import {GuideCards} from './TeamAccess';
import Projects from './Projects';
import PromptLibrary from './PromptLibrary';
import FileLibrary from './FileLibrary';
import {Files, FolderKanban, Library} from 'lucide-react';
import ChatArchive from './ChatArchive';
import ChatToolbar, {NavigationToggle} from './ChatToolbar';
import PrivateHistory from './PrivateHistory';
import {historyOwner, packPrivate, unpackPrivate} from './private-history.js';
import DialogHistory from './DialogHistory';
import WorkspaceSidebar from './WorkspaceSidebar';
import Audit from './Audit';
import Operations from './Operations';
import PendingApprovals from './PendingApprovals';
import {exchangeTools} from './exchange-tools';
import ExchangeResult from './ExchangeResult';
import WordReviewResult from './WordReviewResult';
import MailBatchResult from './MailBatchResult';
import {isMailReader} from './mail-batch';
import Schedules from './Schedules';
import Releases from './Releases';
import {readEvents, readPollingEvents} from './stream';
import {api, startChat} from './api-response.js';
import Composer from './Composer';
import KadChrome from './KadChrome';
import {legalChatRequest} from './kad-request.js';
import {imagePreviewUrl, PRIVATE_FILE_HINT, uploadOfficeFile} from './officeUpload';
import AgentStudio from './AgentStudio';
import ContractTeam, {stopTeamSteps} from './ContractTeam';
import ArtifactLinks from './ArtifactLinks';
import {answerArtifacts,artifactUrl} from './chat-artifacts';
import {GitBranch} from 'lucide-react';
import {ForkDialog,BranchBar} from './Branches';
import AnswerActions from './AnswerActions';
import ReuseDialog, {AppliedRules} from './ReuseDialog';
import ThemeToggle from './ThemeToggle';
import SharedAgents from './SharedAgents';
import UserManagement from './Users';
import AgentCreator, {TemplateAutomation, TemplateCatalog} from './AgentCreator';
import Knowledge from './Knowledge';
import KnowledgeSelector from './KnowledgeSelector';
import Markdown from './Markdown';
import {nextActivity} from './chat-activity';
import SkillActivity,{SkillIcon,skillLabel} from './SkillActivity';
import Login from './Login';
import SourceFragment from './SourceFragment';
import Connections from './Connections';
import SmartFolders, {FolderSelector} from './SmartFolders';
import EmailNotifications from './EmailNotifications';
import QuickActions from './QuickActions';
import PrivateAnswer from './PrivateAnswer';
import {RouteReceipt} from './AutoRouting';
import {routeFromEvent} from './route-status';
import {privateChat} from './private-chat';
import {reviewFromAnswer} from './private-word';
import {privateCompatible, privateSelection, publishDocuments, restorePrivateAttachments} from './chat-documents';
import React, {useEffect, useMemo, useRef, useState} from 'react';
import {createRoot} from 'react-dom/client';
import {Activity, ArrowRight, BarChart3, Bot, Check, CheckCircle2, ChevronDown, Code2, FileText, FolderOpen, History, Loader2, Mail, MessageSquare, Plus, Settings2, ShieldCheck, Terminal, Workflow, X, UsersRound, BookOpen} from 'lucide-react';
import {EditorView} from '@codemirror/view';
import {EditorState} from '@codemirror/state';
import {basicSetup} from 'codemirror';
import {python} from '@codemirror/lang-python';
import {parse as parseYaml, stringify as stringifyYaml} from 'yaml';

let agentTitles = {};
const display = name => agentTitles[name] || ({plain_chat:'Модель',office_assistant:'Офисный помощник',lawyer_rf:'Юрист РФ',accountant_1c:'Бухгалтер 1С',work_manager:'Диспетчер задач',security_auditor:'Аудитор безопасности',software_developer:'Разработчик'})[name] || (name||'Модель').replaceAll('_',' ');
const pretty = value => JSON.stringify(value, null, 2);
function metadataObject(text) {const match = text.match(/^---\s*\n([\s\S]*?)\n---/); return parseYaml(match ? match[1] : text) || {};}
const put = body => ({method: 'PUT', body: JSON.stringify(body)});
const post = body => ({method: 'POST', body: JSON.stringify(body)});

function CodeEditor({value, onChange, language = 'python'}) {
  const container = useRef(null), view = useRef(null), callback = useRef(onChange);
  callback.current = onChange;
  useEffect(() => {
    view.current = new EditorView({parent: container.current, state: EditorState.create({doc: value, extensions: [basicSetup, ...(language === 'python' ? [python()] : []),
      EditorView.theme({'&': {backgroundColor: '#141619', color: '#cbd1dc', height: '100%', fontSize: '13px'}, '.cm-content': {fontFamily: 'ui-monospace, SFMono-Regular, monospace', padding: '16px 0', caretColor: '#eab186'}, '.cm-gutters': {backgroundColor: '#141619', color: '#525860', border: 'none'}, '&.cm-focused .cm-cursor': {borderLeftColor: '#eab186'}, '.cm-activeLine, .cm-activeLineGutter': {backgroundColor: '#ffffff05'}, '&.cm-focused .cm-selectionBackground, .cm-selectionBackground': {backgroundColor: '#6e584855'}, '.cm-scroller': {overflow: 'auto'}}, {dark: true}),
      EditorView.updateListener.of(update => {if (update.docChanged) callback.current(update.state.doc.toString());})]})});
    return () => view.current.destroy();
  }, [language]);
  useEffect(() => {const editor = view.current; if (editor && editor.state.doc.toString() !== value) editor.dispatch({changes: {from: 0, to: editor.state.doc.length, insert: value}});}, [value]);
  return <div className="code-editor" ref={container}/>;
}

const mobileViewport = '(max-width:760px)';
const navigationKey = 'aiagent-navigation-mode';
const chatNavigationKey = 'aiagent-chat-navigation';
function savedNavigationMode(key = navigationKey, fallback = 'rail') {
  try {
    const mode = localStorage.getItem(key);
    if (['closed', 'expanded', 'rail'].includes(mode)) return mode;
  } catch {}
  return fallback;
}

function App({renderAccountMenu}) {
  const [catalogOpen, setCatalogOpen] = useState(false);
  const [automation, setAutomation] = useState(null);
  const [automationPreset, setAutomationPreset] = useState(null);
  const [filePicker,setFilePicker]=useState(false);
  const [openingDraft,setOpeningDraft] = useState(() => !!draftId(location));
  const [clientDraft,setClientDraft] = useState(null);
  const [developer,setDeveloper] = useState(null);
  const [trialFiles, setTrialFiles] = useState([]);
  const [privateFiles, setPrivateFiles] = useState([]);
  const [busy, setBusy] = useState(false);
  const [workspace, setWorkspace] = useState({agents: [], skills: [], guides: [], models: [], errors: {}});
  const [page, setPage] = useState(() => ['google', 'exchange'].includes(new URLSearchParams(location.search).get('cloud')) ? 'connections' : 'chat'), [agentName, setAgentName] = useState('office_assistant');
  const [chatMode,setChatMode]=useState(true),[connected,setConnected]=useState(''),[chatModel,setChatModel]=useState(''),[chatConnections,setChatConnections]=useState(null);
  const [webEnabled,setWebEnabled]=useState(false),[webBusy,setWebBusy]=useState(false);
  const [memoryEnabled, setMemoryEnabled] = useState(true), [memoryBusy, setMemoryBusy] = useState(false);
  const [skippedRules, setSkippedRules] = useState([]);
  const [reuseDraft, setReuseDraft] = useState(null);
  const [project,setProject]=useState(null);
  const [prompts,setPrompts]=useState(null);
  const [thinking,setThinking]=useState(null);
  const [historySearch, setHistorySearch] = useState(false);
  const [archiveOpen, setArchiveOpen] = useState(false);
  const [openedArchived, setOpenedArchived] = useState(false);
  const [settingsSection, setSettingsSection] = useState(null);
  const [attachedContext, setAttachedContext] = useState(null), [contextBusy, setContextBusy] = useState(false);
  const [knowledgeCollections,setKnowledgeCollections]=useState([]),[selectedKnowledge,setSelectedKnowledge]=useState([]),[knowledgeBusy,setKnowledgeBusy]=useState(false);
  const [folders, setFolders] = useState([]), [folderIds, setFolderIds] = useState([]), [foldersBusy, setFoldersBusy] = useState(false);
  const loadKnowledge=()=>api('/knowledge/collections').then(rows=>{setKnowledgeCollections(rows);setSelectedKnowledge(current=>current.filter(id=>rows.some(row=>row.id===id)));return rows});
  const recent = useRecentHistory(api, busy, workspace);
  const {sessions, setSessions} = recent;
  useEffect(()=>{if(page==='chat')loadKnowledge().catch(reportError)},[page]);
  async function loadFolders() {
    const rows = await api('/smart-folders');
    setFolders(rows);
    setFolderIds(current => current.filter(id => rows.some(folder => folder.id === id)));
    return rows;
  }
  useEffect(() => {if (['chat', 'folders','projects'].includes(page)) loadFolders().catch(reportError);}, [page]);
  const [messages, setMessages] = useState([]), [session, setSession] = useState(null);
  const [branches,setBranches]=useState(null), [forkMessage,setForkMessage]=useState(null);
  const [resultPanel,setResultPanel]=useState(null);
  const quoteRef=useRef(null), previewTrigger=useRef(null);
  const editorGuard=useRef(null);
  const nerGuard=useRef(null);
  const allowCloseEditor=()=>!editorGuard.current||editorGuard.current();
  function openPreview(result){
    if(!allowCloseEditor())return;
    previewTrigger.current=document.activeElement;
    setResultPanel(result);
  }
  function closePreview(){
    setResultPanel(null);
    previewTrigger.current?.focus({preventScroll:true});
  }
  useEffect(()=>{if(page!=='chat')setResultPanel(null);},[page]);
  const {filesByAnswer, movedToAnswer} = useMemo(() => answerArtifacts(messages), [messages]);
  const [activity, setActivity] = useState({steps:[]}), [activityOutcome, setActivityOutcome] = useState('');
  const resetActivity = (steps=[]) => setActivity({steps});
  const [input, setInput] = useState(''), [error, setError] = useState('');
  const [temporary,setTemporary]=useState(false);
  const [autoEnabled,setAutoEnabled] = useState(false);
  const [autoPolicy,setAutoPolicy] = useState({priority:'balanced',trusted_only:false,failover:true});
  const [privateChoice, setPrivateMode] = useState(false);
  const [localChoice, setLocalChoice] = useState(false);
  const policy = workspace.model_policy?.projects?.[project?.id] || workspace.model_policy;
  const requiredMode = policy?.mode || 'normal';
  const requiredPrivacy = requiredMode !== 'normal';
  const privateMode = requiredPrivacy || privateChoice;
  const owner = historyOwner(workspace);
  const [historyOpen, setHistoryOpen] = useState(false);
  const [unlocked, setUnlocked] = useState(null);
  const vault = owner && owner === unlocked?.owner ? unlocked.vault : null;
  const privateThread = useRef(null);
  const lastPrivateTurn = useRef(null);
  const openingHistory = useRef(null);
  const hasPrivate = messages.some(m => m.private && m.role === 'assistant');
  const localOnly = requiredMode === 'local' || (!requiredPrivacy && privateMode && localChoice);
  // Neither live nor restored private files may enter a normal chat request.
  const pinned = useMemo(()=>privateSelection(privateFiles), [privateFiles, project?.id, requiredMode, localOnly]);
  useEffect(()=>{if(!privateMode && privateFiles.length)setPrivateFiles([]);},[privateMode,privateFiles]);
  const chatCandidates = (workspace.auto_models || []).filter(row =>
    (!policy?.models || policy.models.includes(row.model)) && (!localOnly || (row.local && row.trusted)));
  const hasLocal = chatCandidates.some(row=>row.local && row.trusted);
  const projectQuery = project?.id ? '?project_id='+project.id : '';
  const budget = useTokenBudget(api, privateMode ? null : project, busy, page === 'chat' && !temporary);
  const context = useMemo(() => privateMode || busy ? 0 : contextTokens(messages, project?.instructions) +
    (clientDraft?.context ? contextTokens([{role:'user',text:draftMessage('',clientDraft)}]) : 0),
    [messages, privateMode, busy, project, clientDraft]);
  const [continuations,markSeen,stopContinuation]=useContinuations(api,!temporary&&!privateMode,busy);
  const [reconnecting,setReconnecting]=useState(false);
  const [canDetach,setCanDetach]=useState(false);
  // The live line owns the current action. Keep completed results, errors,
  // confirmations and file indices in the original message sequence.
  const showActivity=busy&&(activity.steps.length>0||canDetach);
  const currentTool=showActivity?messages.findLast(m=>m.role==='tool'&&m.status==='running'):null;
  const [privacyConnection, setPrivacyConnection] = useState();
  const privacyModel = localOnly ? (hasLocal ? 'Локальная модель' : null) :
    requiredPrivacy && (!chatCandidates.length || privacyConnection?.localModel) ? null : privacyConnection === undefined ? undefined : privacyConnection?.model || privacyConnection?.localModel || null;
  useEffect(() => {
    if (!privateMode || page !== 'chat') return;
    const controller = new AbortController();
    setPrivacyConnection(undefined);
    if(localOnly) return;
    api('/privacy/model'+projectQuery, {signal: controller.signal, cache: 'no-store'})
      .then(data => {if (!controller.signal.aborted) setPrivacyConnection(data);})
      .catch(error => {if (!controller.signal.aborted) {setPrivacyConnection(null); reportError(error);}});
    return () => controller.abort();
  }, [page, privateMode, localOnly, projectQuery]);
  function loadDraftFiles(files, policy = workspace.model_policy) {
    if ((policy?.mode || 'normal') !== 'normal') setPrivateFiles(files);
    else setTrialFiles(files);
  }
  function togglePrivacy(enabled, documents) {
    if (requiredPrivacy) return;
    if (busy || courtRequest) return;
    if (enabled && clientDraft?.context) {
      reportError(Error('Уберите письмо или код из задания перед включением приватного режима.'));
      return;
    }
    if (!enabled && hasPrivate && !vault &&
        !confirm('Закрыть приватную переписку без сохранения? Чтобы вернуться к ней позже, сначала включите историю.')) return;
    if (!enabled && (documents.length||input.trim()) && !window.confirm(documents.length?
      'Перейти в обычный чат? Файлы открепятся. Текст в поле ввода останется и будет отправлен без обезличивания.':
      'Оставить этот текст в обычном чате? При отправке он не будет обезличен.')) return;
    if(!allowCloseEditor())return;
    setError('');
    setResultPanel(null);
    pauseQueues();
    cancelOpening();
    setPrivateMode(enabled);
    if (!enabled) {
      setLocalChoice(false);
      resetPrivateThread();
      setMessages(rows => rows.filter(m => !m.private));
    }
    setPrivateFiles(enabled ? documents : []);
    setTrialFiles([]);
    if (enabled) setClientDraft(null);
    setPrivacyConnection(undefined);
    resetActivity();
    messageField.current?.focus();
    return true;
  }
  const [courtRequest, setCourtRequest] = useState(null);
  const courtUpload = useRef(null);
  const legalAgent = chatMode && workspace.legal_agents?.includes(connected);
  const messageField = useRef(null);
  const chatDropArea = useRef(null);
  const [guideDraft, setGuideDraft] = useState(null);
  const [toast, setToast] = useState(''), [agentDraft, setAgentDraft] = useState(null), [skillDraft, setSkillDraft] = useState(null);
  const [skillTab, setSkillTab] = useState('python'), [testInput, setTestInput] = useState('{"messages": [{"subject": "Счёт на оплату", "body": "Оплатить до пятницы"}]}'), [testOutput, setTestOutput] = useState(null), [saving, setSaving] = useState(false);
  const [approvalRevision, setApprovalRevision] = useState(0), [runStarted, setRunStarted] = useState(null);
  const [desktopMenu, setDesktopMenu] = useState(savedNavigationMode);
  const [mobileMenu, setMobileMenu] = useState('closed');
  const [mobile, setMobile] = useState(() => matchMedia(mobileViewport).matches);
  const [chatMenu, setChatMenu] = useState(() => savedNavigationMode(chatNavigationKey, 'closed'));
  const [focusDraft,setFocusDraft] = useState(openingDraft);
  const menuMode = mobile ? mobileMenu : page === 'chat' ? (focusDraft ? 'closed' : chatMenu) : desktopMenu;
  const setMenuMode = mobile ? setMobileMenu : page === 'chat' ? setChatMenu : setDesktopMenu;
  useEffect(() => {try {localStorage.setItem(chatNavigationKey, chatMenu);} catch {}}, [chatMenu]);
  const menuOpen = menuMode !== 'closed';
  const [composerRevision, setComposerRevision] = useState(0);
  const [sidebarGroups, setSidebarGroups] = useState(() => {
    try {
      const value = JSON.parse(localStorage.getItem('aiagent-sidebar-groups') || '{}');
      return {agents: value.agents !== false, dialogs: value.dialogs !== false, management: value.management === true, work: value.work === true};
    } catch {
      return {agents: true, dialogs: true, management: false};
    }
  });
  useEffect(() => {
    const query = matchMedia(mobileViewport);
    const update = () => setMobile(query.matches);
    query.addEventListener('change', update);
    update();
    return () => query.removeEventListener('change', update);
  }, []);
  useEffect(() => {try {localStorage.setItem(navigationKey, desktopMenu);} catch {}}, [desktopMenu]);
  useEffect(() => {try {localStorage.setItem('aiagent-sidebar-groups', JSON.stringify(sidebarGroups));} catch {}}, [sidebarGroups]);
  useEffect(() => {
    if (!mobile || !menuOpen) return;
    const close = event => {if (event.key === 'Escape') setMobileMenu('closed');};
    document.addEventListener('keydown', close);
    return () => document.removeEventListener('keydown', close);
  }, [mobile, menuOpen]);
  const toggleSidebarGroup = (key, value) => setSidebarGroups(groups => {
    const next = value ?? !groups[key];
    return groups[key] === next ? groups : {...groups, [key]: next};
  });
  const toggleMenu = () => {
    if (page === 'chat') setFocusDraft(false);
    setMenuMode(menuMode === 'closed' ? 'rail' : 'closed');
  };
  const resizeMenu = () => setMenuMode(current => current === 'expanded' ? 'rail' : 'expanded');
  const dialogLoad=useRef(0);
  const sessionRequest = useRef(null);
  const [openingSession, setOpeningSession] = useState(false);
  useEffect(() => () => sessionRequest.current?.abort(), []);
  function cancelOpening() {
    sessionRequest.current?.abort();
    sessionRequest.current = null;
    setOpeningSession(false);
  }
  const activeRun = useRef(null), form = useRef(null);
  const [stopping, setStopping] = useState(false);
  const usableModels=workspace.models.filter(m=>workspace.providers?.some(p=>p.name===m.split(':')[0]&&p.configured));
  const chatModels = usableModels.filter(ref => (!policy?.models || policy.models.includes(ref)) &&
    (!localOnly || chatCandidates.some(item=>item.model===ref)));
  const plainModel = (chatModels.includes(chatModel) ? chatModel : null) ||
    chatModels.find(m=>!m.startsWith('demo:')) || chatModels[0] || 'demo:office';
  const usingDeveloper = !!developer && chatMode && connected === developer.name;
  const resolvedAgent = chatMode ? ((usingDeveloper && developer) || workspace.agents.find(a=>a.name===connected)||{name:'plain_chat',model:plainModel,skills:[]}) : workspace.agents.find(a => a.name === agentName);

  const agent=resolvedAgent?.name.startsWith('shared_')?{...resolvedAgent,model:plainModel}:resolvedAgent;
  const folderKey = folderIds.join(',');
  const folderPicker = {
    folders:project ? folders.filter(row=>project.folders.includes(row.id)) : folders,
    selected:folderIds, project:!!project, disabled:busy || foldersBusy,
    onChange:changeFolders, onManage:()=>{
      if(quoteRef.current?.hasDraft() && !confirm('При переходе вложения и выбранные инструменты будут сброшены. Продолжить?'))return;
      navigate(project?'projects':'folders');
    },
  };
  useEffect(() => {
    setSkippedRules(current => current.length ? [] : current);
  }, [session, project?.id, agent?.name, folderKey, privateMode, memoryEnabled]);
  const ruleControls = privateMode || busy ? null : {
    skipped: skippedRules,
    toggle: id => setSkippedRules(ids => ids.includes(id) ? ids.filter(key => key !== id) : [...ids, id]),
    applies: row => memoryEnabled && (row.scope === 'personal' ||
      (row.scope === 'project' && row.target === project?.id) ||
      (row.scope === 'agent' && row.target === agent?.name) ||
      (row.scope === 'folder' && chatMode && folderIds.includes(row.target))),
  };
  const autoAvailable=privateMode||(chatMode&&!usingDeveloper);
  const routing=autoAvailable&&autoEnabled ? {...autoPolicy,trusted_only:privateMode||autoPolicy.trusted_only} : null;
  const candidates=chatCandidates.filter(item=>!item.paused);
  const effortFor=(model,route)=>reasoningControl({workspace,model,routing:route,candidates,selection:thinking});
  const effort=(chatMode||privateMode) ? reasoningMenu({
    workspace,model:privateMode?plainModel:agent?.model,routing,candidates:chatCandidates,selection:thinking,
    models:chatModels,changeModel:setChatModel,pinned:!privateMode && !!connected && !connected.startsWith('shared_'),
  }) : null;
  const [queues,dispatchQueue]=React.useReducer(updateQueues,{});
  const [clarifying,setClarifying]=useState(false);
  const queueKey=session && JSON.stringify([chatMode?'conversation':agentName,session]);
  const outbox=queues[queueKey] || emptyQueue;
  const changeQueue=action=>dispatchQueue({...action,key:queueKey});
  const pauseQueues=()=>dispatchQueue({type:'pause'});
  const hasDrafts=Object.keys(queues).length>0;
  useEffect(()=>{
    if(!hasDrafts)return;
    const warn=event=>{event.preventDefault();event.returnValue='';};
    window.addEventListener('beforeunload',warn);
    return ()=>window.removeEventListener('beforeunload',warn);
  },[hasDrafts]);
  const next=nextMessage(outbox);
  useEffect(()=>{
    if(!next||busy||activeRun.current||privateMode||page!=='chat'||!agent||courtRequest||budget.pending||
      webBusy||memoryBusy||contextBusy||knowledgeBusy||foldersBusy)return;
    if(budget.blocked){pauseQueues();return;}
    if(legalAgent&&legalChatRequest(next.text)?.url){
      pauseQueues();
      reportError(Error('Для КАД нужен браузер. Отправьте ссылку отдельно из поля ввода.'));
      return;
    }
    void send(next.text,{queuedId:next.id});
  },[next,busy,privateMode,page,agent,courtRequest,webBusy,memoryBusy,contextBusy,knowledgeBusy,foldersBusy,budget.pending,budget.blocked]);
  function enqueue(text){
    const run=activeRun.current;
    if(!queueKey||!run?.id||run.private||run.stopRequested||run.note||run.detached)return;
    changeQueue({type:'add',id:crypto.randomUUID(),text,routing});
    setInput('');
    messageField.current?.focus();
  }
  async function clarify(text){
    const run=activeRun.current;
    if(!run?.canClarify||run.stopRequested||run.detached||run.note)return;
    run.note=text;
    setClarifying(true);
    try{
      await api('/chat/runs/'+run.id+'/clarify',post({text}));
    }catch(error){
      if(activeRun.current!==run||!run.note)return;
      run.note=null;
      setClarifying(false);
      reportError(error);
    }
  }
  function confirmNote(run,event){
    if(run.note!==event.text)return;
    run.note=null;
    setClarifying(false);
    setInput('');
  }
  function finishQueueTurn(run){
    if(!run.completed||run.stopRequested||run.detached||run.note)pauseQueues();
    if(run.note&&!run.detached)notify('Проверьте историю. Получение уточнения не подтверждено.');
    setClarifying(false);
  }
  function showPrompts(request={}){
    if(busy)return;
    if(page!=='chat')navigate('chat');
    setPrompts(request);
  }
  function insertPrompt(text){
    setInput(previous=>prompts.replace||!previous.trim()?text:previous+'\n\n'+text);
    setPrompts(null);
    requestAnimationFrame(()=>messageField.current?.focus());
  }
  function startProject(row){
    if(!newChat())return;
    setProject(row);setConnected(row.agent||'');setFolderIds(row.folders);
  }
  function updateProject(id,row){
    if(!id||project?.id!==id)return;
    if(!row)setPrivateFiles([]);
    setProject(row);
    setFolderIds(old=>old.filter(key=>row?.folders.includes(key)));
    if(!session)setConnected(row?.agent||'');
  }
  async function refresh() {
    const data = await api('/workspace');
    agentTitles = Object.fromEntries((data.shared_agents || []).map(row => [row.id, row.original_name.replaceAll('_', ' ')]));
    for (const agent of data.agents) {
      if (agent.title) agentTitles[agent.name] = agent.title;
    }
    setWorkspace(data);
    return data;
  }
  const reportError = e => setError(e.message || String(e));
  const notify = text => {setToast(text); setTimeout(() => setToast(''), 3500);};
  useEffect(() => {
    // App only mounts after authentication. Keep the fragment through login.
    const id = draftId(location);
    if (id) history.replaceState(history.state, '', location.pathname);
    async function initialize() {
      const data = await refresh();
      if (!id) return;
      const draft = await api('/chat/drafts/claim',post({draft_id:id}));
      if (!draft.developer_template && !data.agents.some(item => item.name === draft.agent)) {
        throw Error('Агент недоступен. Подготовьте задание заново.');
      }
      clearChat();
      setFocusDraft(true);
      if (draft.developer_template) {
        setDeveloper({name:draft.agent, model:draft.model, skills:[], display_name:display(draft.agent)});
      }
      setClientDraft({source:draft.source, context:draft.context});
      setConnected(draft.agent);
      if (draft.agent.startsWith('shared_')) setChatModel(draft.model);
      loadDraftFiles(draft.files, data.model_policy);
      setChatConnections([]);
      setMemoryEnabled(false);
      setInput(draft.message);
    }
    initialize().catch(reportError).finally(() => setOpeningDraft(false));
    const receive = () => {
      if (!draftId(location)) return;
      if (!activeRun.current && window.confirm('Открыть подготовленное задание? Несохранённый текст в этой вкладке будет потерян.')) {
        location.reload();
      } else {
        history.replaceState(history.state, '', location.pathname);
        notify('Чтобы открыть задание, перейдите по ссылке в новой вкладке.');
      }
    };
    window.addEventListener('hashchange', receive);
    return () => window.removeEventListener('hashchange', receive);
  }, []);
  function navigate(value, preset = null) {
    if (activeRun.current?.private && value !== 'chat') return;
    if (busy && value !== 'operations' && value !== 'chat') return;
    if(value!=='model-center' && nerGuard.current && !nerGuard.current())return;
    if(value!=='chat'&&!allowCloseEditor())return;
    setAutomationPreset(preset);
    setPage(value);
    if (value !== 'chat') {cancelOpening();pauseQueues();setSettingsSection(null); finishCourtRequest();}
    setMobileMenu('closed');
    if (!busy) setError('');
  }
  function newChat() {
    if (busy || !allowCloseEditor()) return false;
    clearChat();
    return true;
  }
  function resetClientDraft() {
    resetPrivateThread();
    setPrivateFiles([]);
    setClientDraft(null);
    setDeveloper(null);
    setFocusDraft(false);
  }
  function clearChat() {
    cancelOpening();
    resetClientDraft();
    pauseQueues();
    setResultPanel(null);
    finishCourtRequest();
    setTrialFiles([]);
    dialogLoad.current++;
    setPrivateMode(false);
    setComposerRevision(current => current + 1);
    setChatMode(true);
    setConnected('');
    setChatConnections(null);
    setWebEnabled(false);
    setSkippedRules([]);
    setMemoryEnabled(true);
    setAttachedContext(null);
    setSelectedKnowledge([]);
    setFolderIds([]);
    resetActivity();
    setBranches(null);setForkMessage(null);setSession(null);setProject(null);setThinking(null);
    setOpenedArchived(false);
    setSettingsSection(null);
    setMessages([]);
    setInput('');
    navigate('chat');
  }
  async function chooseAgent(name) {
    if (busy) return false;
    finishCourtRequest();
    const revision = ++dialogLoad.current;
    try {
      if (!chatMode && session) {
        const result = await api('/conversations/import', post({agent: agentName, session_id: session}));
        const history=await api('/conversations/'+result.session_id);
        if (revision !== dialogLoad.current || activeRun.current) return false;
        setMessages(historyMessages(history,true,result));
        setBranches(null);setSession(result.session_id);
      }
      setChatMode(true);
      setConnected(name);
      navigate('chat');
      return true;
    } catch (error) {
      if (revision === dialogLoad.current) reportError(error);
      return false;
    }
  }
  function historyMessages(history,shared,item) {
    return history.flatMap(m => m.role === 'user' ? [{role: 'user', messageId:m._message_id, text: Array.isArray(m.content) ? m.content.filter(p=>p.type==='text').map(p=>p.text).join('\n') : m.content, images: Array.isArray(m.content) ? m.content.filter(p=>p.type==='image_url').map(p=>p.image_url.url) : [], team: m._team_steps}] : m.role === 'assistant' && m.content ? [{role:'assistant',text:m.content,speaker:m._speaker||(!shared?item.agent:'plain_chat'), messageId:m._message_id, rating:m._feedback, routing:m._routing, artifactKind:m._artifact_kind, wordReport:m._word_report, wordLayout:m._word_layout, wordGuideTitle:m._word_guide_title, mcpSelection:m._mcp_selection, memoryRules:m._memory_rules, memorySources:m._memory_rule_sources, files:m._files}] : m.role === 'tool' ? [{role: 'tool', skill: m.name, tool_title: m._tool_title, status: JSON.parse(m.content).cancelled ? 'cancelled' : JSON.parse(m.content).error ? 'error' : 'ok', output: JSON.parse(m.content)}] : []);
  }
  function detachRun(){
    const run=activeRun.current;
    if(!run?.id||run.private||run.stopRequested)return;
    if(input.trim()&&!window.confirm('В поле ввода есть черновик. Очистить его и перейти в новый диалог?'))return;
    if(!allowCloseEditor())return;
    run.detached=true;
    run.controller.abort();
    clearChat();
    notify('Задание выполняется в фоне');
  }
  async function followExisting(item,path,shared){
    const run={id:item.run_id,canClarify:item.can_clarify,controller:new AbortController()};
    activeRun.current=run;
    setBusy(true);setRunStarted(item.started);setCanDetach(!item.done);
    setActivity(nextActivity({steps:[]},{type:'snapshot',phase:item.phase,detail:item.detail}));
    setActivityOutcome('');
    const onEvent=event=>{
      run.routing=routeFromEvent(run.routing,event);
      setActivity(previous=>nextActivity(previous,event));
      if(event.type==='confirmation'||event.type==='confirmation_result')setApprovalRevision(v=>v+1);
      if(event.type==='done')run.completed=!event.partial_detail;
      if(event.type==='clarification'){
        confirmNote(run,event);
        setMessages(rows=>[...rows.filter(m=>!m.preview),
          {role:'user',text:'Уточнение к текущему заданию: '+event.text,id:event.message_id,messageId:event.message_id}]);
      }
      if(event.type==='cancelled')setActivityOutcome('stopped');
      if(event.type==='error'){setActivityOutcome('error');reportError(Error(event.error));}
      const team=event.team||event.members;
      if(team)setMessages(rows=>{
        const i=rows.findLastIndex(m=>m.role==='user');
        return rows.map((m,j)=>j===i?{...m,team,teamRun:run.id}:m);
      });
      if(['delta','snapshot','skill_result'].includes(event.type))setMessages(rows=>{
        const prior=rows.at(-1)?.preview?rows.at(-1).text:'';
        const text=(event.type==='delta'?prior:'')+(event.text||'');
        const base=rows.at(-1)?.preview?rows.slice(0,-1):rows;
        return text?[...base,{preview:true,role:'assistant',speaker:item.agent,text,routing:run.routing}]:base;
      });
    };
    try{
      await readPollingEvents(run.id,onEvent,run.controller.signal,{after:-1,onReconnect:setReconnecting});
      const history=await api(path,{signal:run.controller.signal});
      if(!run.detached)setMessages(historyMessages(history,shared,item));
      await markSeen(run.id);
    }catch(error){
      run.completed=false;
      if(!run.detached){setActivityOutcome('error');reportError(error);}
    }finally{
      finishQueueTurn(run);
      run.controller.abort();activeRun.current=null;
      setBusy(false);setStopping(false);setReconnecting(false);setCanDetach(false);
      setApprovalRevision(v=>v+1);
    }
  }
  async function openSession(item) {
    if (busy||activeRun.current||!allowCloseEditor()) return;
    pauseQueues();
    finishCourtRequest();
    const revision=++dialogLoad.current;
    sessionRequest.current?.abort();
    const controller = new AbortController();
    sessionRequest.current = controller;
    setOpeningSession(true);
    const options = {signal:controller.signal, priority:'high', cache:'no-store'};
    try {
      const shared=item.scope==='conversation';
      const path=shared?'/conversations/'+item.id:'/sessions/'+item.agent+'/'+item.id;
      const [history,settings,available]=await Promise.all([
        api(path,options),api(path+(shared?'/settings':'/memory'),options),
        api('/chat/continuations',options).catch(()=>continuations)
      ]);
      if(controller.signal.aborted || revision!==dialogLoad.current || activeRun.current)return;
      const existing=available.find(row=>row.scope===item.scope&&row.id===item.id&&(shared||row.agent===item.agent));
      const last=history.findLast(m=>m.role==='user');
      resetClientDraft();
      setResultPanel(null);setTrialFiles([]);setPrivateMode(false);setComposerRevision(current=>current+1);
      setInput('');setChatMode(shared);setProject(settings.project||null);setThinking(null);
      setConnected(settings.project?.current_agent||(shared&&existing&&existing.agent!=='plain_chat'?existing.agent:''));
      setWebEnabled(shared?settings.web_enabled:last?._web_enabled??false);
      setMemoryEnabled(settings.memory_enabled??true);setAttachedContext(settings.context||null);
      setFolderIds(settings.smart_folders||[]);resetActivity();
      setSelectedKnowledge(shared?(settings.knowledge_collections||[]):last?._knowledge_collections||[]);
      setChatConnections(last?._connections??(settings.branches?.parent?[]:null));
      if(!shared)setAgentName(item.agent);
      setBranches(settings.branches||null);setForkMessage(null);
      setMessages(historyMessages(history,shared,item));setSession(item.id);
      setOpenedArchived(!!item.archived_at);setSettingsSection(null);navigate('chat');
      sessionRequest.current = null;
      setOpeningSession(false);
      if(existing?.done){
        if(existing.outcome==='interrupted')setError('Запуск прерван. Проверьте уже выполненные действия в истории.');
        else if(existing.outcome==='error')setError('Задание завершилось с ошибкой. Подробности в разделе «Запуски».');
        else if(existing.outcome==='cancelled')setActivityOutcome('stopped');
        await markSeen(existing.run_id);
      }else if(existing)await followExisting(existing,path,shared);
    } catch (e) {
      if (!controller.signal.aborted && revision === dialogLoad.current) reportError(e);
    } finally {
      if (sessionRequest.current === controller) cancelOpening();
    }
  }
  async function changeWeb(enabled) {
    setWebEnabled(enabled);
    if (!session || !chatMode) return;
    const revision = dialogLoad.current;
    setWebBusy(true);
    try {await api(`/conversations/${session}/settings`,put({web_enabled:enabled}));}
    catch(e){if(revision===dialogLoad.current){setWebEnabled(!enabled);reportError(e)}}finally{setWebBusy(false)}
  }
  async function attachHistory(item) {
    setSessions(current => [item, ...current.filter(row => row.id !== item.id)]);
    await openSession(item);
  }
  async function detachHistory() {
    const revision = dialogLoad.current;
    setContextBusy(true);
    try {
      await api('/conversations/' + encodeURIComponent(session) + '/context', {method: 'DELETE'});
      if (revision === dialogLoad.current) setAttachedContext(null);
    } catch (error) {
      if (revision === dialogLoad.current) reportError(error);
    } finally {setContextBusy(false);}
  }
  async function changeMemory(enabled) {
    setMemoryEnabled(enabled);
    if (!session) return;
    const revision = dialogLoad.current;
    setMemoryBusy(true);
    const path = chatMode ? `/conversations/${session}/settings` :
      `/sessions/${encodeURIComponent(agentName)}/${encodeURIComponent(session)}/memory`;
    try {await api(path, put({memory_enabled: enabled}));}
    catch (error) {if (revision === dialogLoad.current) {setMemoryEnabled(!enabled); reportError(error);}}
    finally {setMemoryBusy(false);}
  }
  async function changeKnowledge(ids){
    const previous=selectedKnowledge,revision=dialogLoad.current;
    setSelectedKnowledge(ids);setKnowledgeBusy(true);
    try{if(session&&chatMode)await api(`/conversations/${session}/settings`,put({knowledge_collections:ids}));return true}
    catch(e){if(revision===dialogLoad.current){setSelectedKnowledge(previous);reportError(e)}return false}
    finally{setKnowledgeBusy(false)}
  }
  async function connectKnowledge(ids){await loadKnowledge();if(await changeKnowledge(ids))navigate('chat')}
  async function changeFolders(ids) {
    if (busy || foldersBusy) return false;
    if(project&&ids.some(id=>!project.folders.includes(id))) {
      reportError(Error('Добавьте папку в настройках проекта.'));return false;
    }
    setFoldersBusy(true);
    const revision = dialogLoad.current;
    try {
      let target = session;
      if (target && !chatMode) target = (await api('/conversations/import', post({agent: agentName, session_id: target}))).session_id;
      const imported=target&&!chatMode?await api('/conversations/'+target):null;
      if (target) await api(`/conversations/${target}/settings`, put({smart_folders: ids}));
      if (revision !== dialogLoad.current) return false;
      if (!chatMode) {
        if(imported)setMessages(historyMessages(imported,true,{id:target}));
        setChatMode(true);setConnected(agentName);setBranches(null);setSession(target);
      }
      setFolderIds(ids);
      return true;
    } catch (error) {if (revision === dialogLoad.current) reportError(error); return false;}
    finally {setFoldersBusy(false);}
  }
  async function attachFolder(id) {
    if (folderIds.includes(id)) {navigate('chat'); return;}
    if (folderIds.length >= 10) throw new Error('В одном диалоге можно подключить до 10 папок.');
    if (await changeFolders([...folderIds, id])) navigate('chat');
  }
  async function trialAgent(item) {
    if (busy || (input.trim() && !window.confirm('Открыть новый диалог для проверки? Текущий черновик будет очищен.'))) return;
    const draft = item.template_id ? await api('/agents/' + item.name + '/trial', post({})) : {files:[],message:''};
    setCatalogOpen(false);
    newChat();
    setConnected(item.name);
    setChatConnections([]);
    setMemoryEnabled(false);
    loadDraftFiles(draft.files);
    setInput(draft.message);
  }

  async function configureAgentRun(item, template) {
    try {
      const details = template || (await api('/agent-templates')).find(row => row.id === item.template_id);
      await loadFolders();
      setCatalogOpen(false);
      setAutomation({agent: item, template: details});
    } catch (error) {
      reportError(error);
    }
  }

  function goToRule(kind, folder = '') {
    setAutomation(null);
    navigate(kind === 'folder' ? 'folders' : 'schedules', {...automation, kind, folder});
  }

  async function editAgent(item = null, fromFile = false) {
    if (busy) return;
    try {
      const history=item?await api('/agents/'+item.name+'/versions'):null;
      setAgentDraft({item:history?.definition, history, fromFile});
      navigate('agents');
    }catch(e){reportError(e);}
  }
  async function editGuide(name) {
    try {
      const history=name?await api('/guides/'+name+'/versions'):null;
      setGuideDraft({item:history?.definition,history});
    } catch (e) {reportError(e);}
  }
  async function editSkill(name) {
    if (busy) return;
    if (workspace.builtin_skills?.includes(name)) {
      const source = exchangeTools[name]?.source;
      navigate('connections', source ? {kind:'exchange', source} : null);
      return;
    }
    try {setSkillDraft(name ? await api('/skills/' + name) : {name: '', metadata: '---\nname: new_skill\ndescription: Описание навыка\nversion: 0.1.0\ninputs:\n  text: str\noutputs:\n  result: str\npermissions:\n  filesystem: []\n  network: []\n  subprocess: false\n---\n', code: 'def run(input: dict) -> dict:\n    return {"result": input["text"].upper()}\n'}); setTestOutput(null); if (!name) setTestInput('{"text": "Привет, мир"}'); setSkillTab('python'); navigate('skills');} catch(e) {reportError(e);}
  }
  function changeMetadata(patch) {
    try {const data = metadataObject(skillDraft.metadata); const body = skillDraft.metadata.match(/^---\s*\n[\s\S]*?\n---([\s\S]*)$/)?.[1] || '\n'; setSkillDraft({...skillDraft, metadata: '---\n' + stringifyYaml({...data, ...patch}) + '---' + body});} catch(e) {reportError(e);}
  }
  let metadata = {};
  if (skillDraft) {try {metadata = metadataObject(skillDraft.metadata);} catch {}}
  async function saveSkill() {
    setSaving(true); setError('');
    try {await api('/skills/' + skillDraft.name, put(skillDraft)); await refresh(); notify('Навык сохранён и зарегистрирован');} catch(e) {reportError(e);} finally {setSaving(false);}
  }
  async function testSkill() {
    setSaving(true); setError(''); setTestOutput(null);
    try {
      const payload = {...skillDraft, input: JSON.parse(testInput), confirmed: false};
      try {setTestOutput(await api('/skills/test', post(payload)));}
      catch (error) {
        if (!error.permissions) throw error;
        if (!window.confirm('Разрешить тесту доступ?\n' + pretty(error.permissions))) {
          setTestOutput({status: 'denied'});
          return;
        }
        setTestOutput(await api('/skills/test', post({...payload, confirmed:true})));
      }
    } catch(e) {reportError(e);} finally {setSaving(false);}
  }
  function answerPath(messageId) {
    const root = chatMode ? '/conversations/' : '/sessions/' + encodeURIComponent(agentName) + '/';
    return root + encodeURIComponent(session) + '/messages/' + messageId;
  }
  async function rateAnswer(messageId, rating) {
    const revision = dialogLoad.current;
    const result = await api(answerPath(messageId) + '/feedback', put({rating}));
    if (revision === dialogLoad.current) {
      setMessages(current => current.map(message => message.messageId === messageId ? {...message, rating: result.rating} : message));
    }
  }
  function markDecision(id, approved, expired = false, repair = false) {
    setMessages(current => current.map(m => m.id === id ? {...m, decision: expired ? 'expired' : approved ? 'approved' : repair ? 'repair' : 'denied'} : m));
    setApprovalRevision(value => value + 1);
  }
  async function runQuickAction(action) {
    if(action.prompt.includes('{{')) {
      if(action.agent&&!await chooseAgent(action.agent))return;
      showPrompts({action:{title:action.title,text:action.prompt}});
      return;
    }
    if (action.mode === 'draft') {
      if (action.agent) {
        if (!workspace.agents.some(item => item.name === action.agent)) {
          reportError(new Error('Агент для этого действия недоступен. Выберите другого в настройках действия.'));
          return;
        }
        if (!await chooseAgent(action.agent)) return;
      }
      setInput(current => {
        if (current === action.prompt || current.startsWith(action.prompt + '\n\n')) return current;
        return current.trim() ? action.prompt + '\n\n' + current : action.prompt;
      });
      messageField.current?.focus();
      return;
    }
    if (action.mode !== 'inbox') return send(action.prompt);
    const inboxSources = workspace.chat_connections?.filter(source => source.inbox && source.enabled) || [];
    if (!inboxSources.length) {
      navigate('connections');
      notify('Подключите почту, чтобы разобрать входящие');
      return;
    }
    if (chatConnections && !inboxSources.some(source => chatConnections.includes(source.id))) {
      reportError(new Error('Включите почту в настройках подключений диалога.'));
      return;
    }
    setConnected('');
    setChatMode(true);
    return send(action.prompt, {quickAction:'inbox'});
  }
  function reuseAnswer(message, kind) {
    const speaker = workspace.agents.find(item => item.name === message.speaker)?.name;
    const model = message.routing?.model || (speaker && !speaker.startsWith('shared_') ? workspace.agents.find(item => item.name === speaker).model : plainModel);
    setReuseDraft({kind, speaker, source: {
      model, session_id: session, message_id: message.messageId, agent: chatMode ? null : agentName,
    }});
  }
  function finishCourtRequest(restoreInput = false) {
    courtUpload.current?.abort();
    courtUpload.current = null;
    if (restoreInput && courtRequest) setInput(courtRequest.text);
    setCourtRequest(null);
  }
  async function readCourtAct({file, url, text, pages}) {
    const request = new AbortController();
    courtUpload.current = request;
    try {
      const source = file ? {uploaded_copy: {file_id: (await uploadOfficeFile(file, request.signal)).id, url}} :
        {browser_text: {text, url, pages}};
      if (request.signal.aborted) return;
      finishCourtRequest();
      await send(courtRequest.text, {legalPractice:{
        query: courtRequest.query, quote: courtRequest.quote, ...source, specific_act: true,
      }});
    } catch (error) {
      if (!request.signal.aborted) {finishCourtRequest(true); reportError(error);}
    }
  }
  async function requestStop(run) {
    try {
      await api('/chat/runs/'+run.id+'/cancel', post({}));
    } catch (error) {
      if (activeRun.current !== run || error.status === 404) return;
      error.message += ' Отмена не подтверждена. Проверьте статус задания.';
      run.stopRequested = false;
      setStopping(false);
      reportError(error);
    }
  }
  async function stopHelper(id,name){
    if(!id||id!==activeRun.current?.id)return;
    try{
      await api('/chat/runs/'+id+'/helpers/'+encodeURIComponent(name)+'/cancel',post({}));
    }catch(error){if(activeRun.current?.id===id)reportError(error);}
  }
  function stopChat() {
    if (courtRequest) {finishCourtRequest(true); return;}
    const run = activeRun.current;
    if (!run || run.stopRequested) return;
    pauseQueues();
    run.stopRequested = true;
    setStopping(true);
    if (run.private || run.uploading) run.controller.abort();
    if (run.id) void requestStop(run);
  }
  function resetPrivateThread() {
    openingHistory.current?.abort();
    openingHistory.current = null;
    lastPrivateTurn.current = null;
    privateThread.current = null;
  }
  function clearPrivate() {
    resetPrivateThread();
    setMessages(rows => rows.filter(m => !m.private));
    if (privateMode || hasPrivate) {
      setResultPanel(null);
      setInput('');
      setPrivateFiles([]);
      setComposerRevision(n => n + 1);
      resetActivity();
      setActivityOutcome('');
    }
  }
  function lockHistory() {
    unlocked?.vault.lock();
    setUnlocked(null);
    setHistoryOpen(false);
    clearPrivate();
  }
  useEffect(() => {
    if (unlocked && unlocked.owner !== owner) lockHistory();
    const hide = () => {
      if (activeRun.current?.private) activeRun.current.controller.abort();
      lockHistory();
    };
    window.addEventListener('pagehide', hide);
    return () => {
      window.removeEventListener('pagehide', hide);
    };
  }, [owner, unlocked, privateMode, hasPrivate]);
  useEffect(() => () => {
    openingHistory.current?.abort();
    unlocked?.vault.lock();
  }, [unlocked]);
  useEffect(() => {
    if (!privateMode && hasPrivate) clearPrivate();
  }, [privateMode, hasPrivate]);

  async function saveHistory(store, rows) {
    const current = privateThread.current;
    const snapshot = lastPrivateTurn.current;
    try {
      const files = snapshot?.files.slice() || [];
      const turns = await packPrivate(rows, files);
      if (!turns.length || !snapshot || snapshot !== lastPrivateTurn.current || current !== privateThread.current) return;
      // Use the last completed request, even if the user has since changed the draft.
      const {id, version} = await store.save({
        ...(current || {id:crypto.randomUUID(), version:0}), messages:turns, files,
      });
      if (current === privateThread.current && snapshot === lastPrivateTurn.current) {
        privateThread.current = {id, version};
        snapshot.saved = true;
      }
    } catch (failure) {
      if (current !== privateThread.current || snapshot !== lastPrivateTurn.current) return;
      // Saving is independent from generating the answer. Preserve it on failure.
      const reason = typeof failure.code === 'string' ? failure.message : 'Проверьте место в браузере и доступность исходных файлов.';
      setError('Не удалось обновить приватную историю. ' + reason);
      if (failure.code === 'stale') {
        privateThread.current = null;
        store.lock();
        setUnlocked(null);
        return false;
      }
    }
  }
  async function unlockHistory(store, created) {
    if (activeRun.current) {store.lock(); return;}
    const snapshot = lastPrivateTurn.current;
    if (hasPrivate && (await saveHistory(store, messages) === false || snapshot !== lastPrivateTurn.current)) {
      store.lock();
      return;
    }
    setUnlocked({owner, vault:store});
    if (created) setHistoryOpen(false);
  }
  async function openPrivate(row) {
    if (!vault || activeRun.current || busy) return;
    if (row.id === privateThread.current?.id && row.version === privateThread.current.version &&
        lastPrivateTurn.current?.saved && lastPrivateTurn.current.selection === privateFiles) {
      setHistoryOpen(false);
      return;
    }
    if (!allowCloseEditor() || ((input.trim() || privateFiles.length || quoteRef.current?.hasDraft()) &&
        !confirm('Открыть приватный диалог? Текущий черновик и вложения будут сброшены.'))) return;
    const wasLocal = row.messages.at(-2)?.localOnly === true;
    if (wasLocal && requiredPrivacy && requiredMode !== 'local' &&
        !confirm('Этот диалог использовал режим «Только локально». Текущая политика требует обезличивания. При следующем вопросе исходный текст получит модель обезличивания. Открыть диалог?')) return;
    const revision = ++dialogLoad.current;
    const controller = new AbortController();
    openingHistory.current = controller;
    let files, selection, restored;
    try {
      const stored = await vault.loadFiles(row.id, row.version);
      restored = unpackPrivate(row.messages,stored);
      const outputs = new Set(row.messages.map(item=>item.review?.index));
      files = stored.filter((_,index)=>!outputs.has(index));
      selection = await restorePrivateAttachments(files, controller.signal);
    } finally {
      if (openingHistory.current === controller) openingHistory.current = null;
    }
    if (controller.signal.aborted || revision !== dialogLoad.current || activeRun.current) return;
    // Only replace the visible chat after every attachment has authenticated.
    clearChat();
    // Keep the active project's privacy policy, but never attach its context.
    setProject(project);
    setPrivateMode(true);
    setLocalChoice(localOnly || wasLocal);
    setPrivateFiles(selection);
    lastPrivateTurn.current = {files, selection, saved:true};
    privateThread.current = {id:row.id, version:row.version};
    setMessages(restored);
    setHistoryOpen(false);
  }
  const pendingReview = privateMode && !busy && privacyModel && !budget.blocked &&
    reviewFromAnswer(messages,privateFiles,lastPrivateTurn.current?.selection,localOnly);
  async function sendPrivate(task, {reviewMode, reviewContext} = {}) {
    if (!privacyModel || busy || activeRun.current || budget.blocked) return false;
    cancelOpening();
    const run = {private: true, controller: new AbortController()};
    activeRun.current = run;
    const id = crypto.randomUUID();
    setBusy(true);
    setError('');
    setActivityOutcome('');
    setRunStarted(Date.now());
    resetActivity();
    const question = {id, role:'user', private:true, privateQuestion:task, localOnly,
      text: task + (privateFiles.length ? '\n\n' + privateFiles.map(file => file.name).join(', ') : '')};
    setMessages(current => [...current, question]);
    try {
      const result = await privateChat({usePublishedNer:true,
        api, run, task, reasoning:effort?.request, routing, localOnly, projectId:project?.id, pinned, model: plainModel,
        reviewMode, context:reviewContext,
        previousDeck: lastPrivateTurn.current?.selection === privateFiles && messages.at(-1)?.private &&
          messages.at(-2)?.localOnly === localOnly ? messages.at(-1).deck : undefined,
        connection: privacyConnection, onConnectionChange: setPrivacyConnection,
        onRoute: receipt => {
          run.routing=receipt;
          setActivity(previous=>({...nextActivity(previous,{type:'snapshot',routing:receipt})}));
        },
        stage: label => setActivity(({steps}) => ({steps:[...steps.filter(step => step[0] !== label[0]), label]})),
      });
      run.controller.signal.throwIfAborted();
      const answer = {id:crypto.randomUUID(), role:'assistant', private:true, speaker:result.routing?.model || plainModel, ...result};
      setMessages(current => [...current, answer]);
      if (!reviewContext) setInput('');
      lastPrivateTurn.current = {files:pinned.originals(), selection:privateFiles, saved:false};
      if (vault && !temporary) {
        if (privateFiles.length) setActivity(({steps}) => ({steps:[...steps, 'Сохраняю файлы в зашифрованной истории']}));
        await saveHistory(vault, [...messages, question, answer]);
      }
      return true;
    } catch (error) {
      setMessages(current => current.filter(message => message.id !== id));
      if (run.controller.signal.aborted) setActivityOutcome('stopped');
      else {setActivityOutcome('error'); reportError(error);}
      return false;
    } finally {
      activeRun.current = null;
      setBusy(false);
      setStopping(false);
    }
  }
  async function send(text = input, {images=[], currentWeb=webEnabled, files=[], wordReport=false,
    quickAction=null, team=null, legalPractice=null, queuedId=null, selectedGuides=[], artifactKind=null, editor=false} = {}) {
    if (privateMode || files.some(file => file.local)) return false;
    if (!text.trim() || busy || activeRun.current || memoryBusy || contextBusy || !agent) return false;
    if (budget.blocked) {
      reportError(Error('Бюджет исчерпан. Под полем ввода можно проверить остаток токенов и долларов.'));
      return false;
    }
    cancelOpening();
    const turnRoute=queuedId ? outbox.items.find(item=>item.id===queuedId)?.routing : routing;
    if (!turnRoute && !quickAction && policy?.models && !policy.models.includes(agent.model)) {
      reportError(Error('Модель этого диалога больше не доступна. Выберите другую модель или смените агента.'));
      return false;
    }
    const imported = !editor && !queuedId && !legalPractice && !quickAction && clientDraft;
    const task = text;
    if (imported) {
      text = draftMessage(task, imported);
      if (text.length > 100000) {
        reportError(Error('Сократите задание и материалы до 100 000 символов.'));
        return false;
      }
    }
    if (!editor && !artifactKind && !imported && !legalPractice && legalAgent && !images.length && !files.length && !quickAction && !team) {
      const request = legalChatRequest(text);
      if (request && selectedGuides.length) {
        reportError(Error('Подбор судебной практики выполняется отдельно. Уберите разовые навыки, чтобы запустить поиск.'));
        return false;
      }
      if (request?.url) {
        setInput('');
        setError('');
        setCourtRequest(request);
        return;
      }
      if (request) {
        if(!queuedId)setInput('');
        legalPractice = request;
      }
    }
    if (!editor && !legalPractice && !queuedId) setInput('');
    setBusy(true); setRunStarted(Date.now()); resetActivity(team ? [] : ['thinking']); setActivityOutcome(''); setError(''); setPage('chat');
    const replyId = crypto.randomUUID();
    const turnId = crypto.randomUUID();
    const speaker = quickAction ? 'plain_chat' : agent.name;
    setMessages(current => [...current, {role: 'user', id: turnId,
      text: text+(files.length?'\n\nФайлы: '+files.map(f=>f.name).join(', '):''), images:images.filter(image=>!image.pending).map(imagePreviewUrl)}, {role:'assistant',text:'',id:replyId,loading:true,speaker}]);
    const run = {id: null, queuedId, stopRequested: false, controller: new AbortController()};
    activeRun.current = run;
    let activeReply = replyId, accepted = false, savedTurn = false, terminalError = null;
    const markStopped = () => {
      setActivityOutcome('stopped');
      setMessages(current => current.map(message => {
        if (message.role === 'tool' && message.status === 'running') return {...message, status:'cancelled'};
        if (message.id === turnId && message.team) return {...message, team:stopTeamSteps(message.team)};
        return message;
      }));
      notify('Запуск остановлен');
    };
    const update = event => {
      const currentReply = activeReply;
      const receipt=routeFromEvent(run.routing,event);
      if (receipt && receipt!==run.routing) {
        run.routing=receipt;
        setMessages(rows=>rows.map(m=>m.id===currentReply?{...m,routing:receipt}:m));
      }
      if(editor&&event.type==='done'&&!event.partial_detail)run.editorText=event.content;
      setActivity(previous=>nextActivity(previous,event));
      if(event.type==='done')run.completed=!event.partial_detail;
      if(event.type==='clarification'){
        confirmNote(run,event);
        setMessages(rows=>[...rows.filter(m=>m.id!==currentReply),
          {role:'user',text:'Уточнение к текущему заданию: '+event.text,id:event.message_id,messageId:event.message_id},
          {role:'assistant',id:currentReply,text:'',speaker,loading:true,routing:run.routing}]);
      }
      if(event.type==='snapshot'){
        setMessages(rows=>rows.map(m=>m.id===currentReply?{...m,text:event.text,loading:!event.text}:m));
      }
      if(event.type==='team_progress') {
        setMessages(current => current.map(message => message.id === turnId ? {...message, team: event.members,teamRun:run.id} : message));
      }
      if(event.type==='confirmation') {
        setApprovalRevision(value => value + 1);
      }
      if(event.type==='confirmation_result') {
        markDecision(event.id, event.approved, event.expired, event.repair);
      }
      if (event.type === 'session') {savedTurn = true;setSession(event.session_id);
        if(event.user_message_id)setMessages(rows=>rows.map(m=>m.id===turnId?{...m,messageId:event.user_message_id}:m));
        if(event.knowledge_collections)setSelectedKnowledge(event.knowledge_collections);if(event.smart_folders)setFolderIds(event.smart_folders);if(typeof event.web_enabled==='boolean')setWebEnabled(event.web_enabled);}
      if (event.type === 'cancelled') {if (!savedTurn) accepted = false; markStopped();}
      if (event.type === 'done') setMessages(current => current.map(m => m.id === currentReply ? {...m, text: event.content || m.text, loading: false, messageId: event.message_id, routing:receipt||m.routing, artifactKind:event.artifact_kind, wordReport: event.word_report, wordLayout:event.word_layout, wordGuideTitle:event.word_guide_title, mcpSelection: event.mcp_selection, memoryRules: event.memory_rules, memorySources: event.memory_rule_sources, files: event.files} : m));
      if (event.type === 'delta') setMessages(current => current.map(m => m.id === currentReply ? {...m, text: m.text + event.text, loading: false} : m));
      if (event.type === 'confirmation' || event.type === 'skill_start') {
        const keepReply = event.type === 'confirmation' && event.skill === 'contract_team';
        setMessages(current => [...current.filter(m => keepReply || m.id !== currentReply || m.text),
          {role: event.type === 'confirmation' ? 'confirmation' : 'tool', ...event, status: 'running'}]);
      }
      if (event.type === 'skill_result') {
        const nextReply = crypto.randomUUID(); activeReply = nextReply;
        setMessages(current => {
          const index = current.findLastIndex(m => m.role === 'tool' && m.skill === event.skill && m.status === 'running');
          const next = current.filter(m => m.text !== '' || m.role !== 'assistant');
          if (index >= 0) {const target = current[index]; const j = next.indexOf(target); next[j] = {...target, ...event};} else next.push({role: 'tool', ...event});
          return [...next, {role:'assistant',text:'',id:nextReply,loading:true,speaker,routing:run.routing}];
        });
      }
      if (event.type === 'error') {
        if (event.code === 'active_run') accepted = false;
        terminalError = new Error(event.error);
      }
    };
    try {
      const attachments = [...files,...images];
      if (attachments.some(file=>file.pending)) {
        run.uploading = true;
        const prepared = await publishDocuments(attachments,team,run.controller.signal,(i,n)=>resetActivity(['Готовлю вложения · '+i+' из '+n]));
        run.controller.signal.throwIfAborted();
        run.uploading = false;
        files = prepared.files;
        images = prepared.images;
        if (images.length) setMessages(rows=>rows.map(m=>m.id===turnId?{...m,images:images.map(imagePreviewUrl)}:m));
        team = prepared.team;
        resetActivity(team?[]:['thinking']);
      }
      // Inbox actions use the plain chat model even when an agent was selected.
      const reasoning = !legalPractice && (chatMode || quickAction)
        ? effortFor(quickAction ? plainModel : agent.model, turnRoute)?.request ?? null : null;
      const {job, stream} = await startChat({agent:quickAction?null:chatMode?(connected||null):agentName, conversation:chatMode||!!quickAction,
        project_id:project?.id,project_revision:project?.revision,reasoning,
        ...(turnRoute&&!legalPractice ? {routing:turnRoute} : {}),
        developer_template:usingDeveloper && !quickAction,
        selected_guides:selectedGuides.map(g=>g.name),
        selected_guide_hashes:Object.fromEntries(selectedGuides.map(g=>[g.name,g.instruction_hash])),
        connections:chatConnections, model:usingDeveloper && !quickAction ? developer.model : plainModel, message:text, session_id:quickAction&&!chatMode?null:session, photo_ids:images.map(image=>image.id), files:files.map(f=>f.id), word_report:wordReport, web_enabled: currentWeb, knowledge_collections:selectedKnowledge, smart_folders:folderIds, memory_enabled:memoryEnabled, excluded_rules:memoryEnabled?skippedRules:[], editor_rewrite:editor, artifact_kind:artifactKind, contract_team:team, quick_action:quickAction, legal_practice:legalPractice, garant_browser:true, transport:'poll'}, run.controller.signal);
      const acceptTurn = () => {
        accepted = true;
        if (skippedRules.length) setSkippedRules([]);
        if (queuedId) changeQueue({type:'remove',id:queuedId});
      };
      if (job) {
        acceptTurn();
        const {run_id, session_id, can_clarify, routing:chosen} = job;
        if(chosen){
          run.routing=chosen;
          setMessages(rows=>rows.map(m=>m.id===replyId ? {...m,routing:chosen} : m));
        }
        run.canClarify=can_clarify;
        if (session_id) setSession(session_id);
        run.id = run_id;
        if (run.stopRequested) void requestStop(run);
        setCanDetach(!editor);
        const gap=await readPollingEvents(run_id, update, run.controller.signal,{after:0,onReconnect:setReconnecting});
        if(gap&&!run.detached){
          const shared=chatMode||!!quickAction;
          const path=shared?'/conversations/'+session_id:'/sessions/'+agentName+'/'+session_id;
          const history=await api(path,{signal:run.controller.signal});
          if(!run.detached)setMessages(historyMessages(history,shared,{agent:agentName}));
        }
        await markSeen(run_id);
      }else {
        let first = true;
        await readEvents(stream, event => {
          if (first) {first = false; acceptTurn();}
          update(event);
        });
      }
      if(terminalError)throw terminalError;
    } catch(e) {run.completed=false;if(run.detached)return true;if (e.name !== 'AbortError') {setActivityOutcome('error'); reportError(e);} else markStopped();}
    finally {
      finishQueueTurn(run);
      setReconnecting(false);setCanDetach(false);run.controller.abort(); activeRun.current = null; setBusy(false); setStopping(false); setApprovalRevision(value => value + 1); setMessages(current => current.filter(m => !(m.role === 'assistant' && !m.text)).map(m => m.role === 'confirmation' && !m.decision ? {...m, decision: 'expired'} : m));}
    if (!accepted) {
      if(!queuedId&&!editor)setInput(current => current || task);
      setMessages(current => current.filter(message => ![turnId, replyId].includes(message.id)));
    }
    if(editor)return run.editorText;
    if (accepted && !queuedId && !legalPractice) {
      setTrialFiles([]);
      if (imported) setClientDraft(null);
    }
    return accepted;
  }
  const nav = [
    {id: 'chat', icon: MessageSquare, text: 'Диалог', group: 'work'},
    {id: 'files', icon: Files, text: 'Мои файлы', group: 'work'},
    {id: 'projects', icon: FolderKanban, text: 'Проекты', group: 'work'},
    {id: 'prompts', icon: Library, text: 'Промпты', group: 'work'},
    {id: 'agents', icon: Workflow, text: 'Агенты', group: 'work'},
    {id: 'knowledge', icon: BookOpen, text: 'Знания', group: 'work'},
    {id: 'folders', icon: FolderOpen, text: 'Умные папки', group: 'work'},
    {id: 'schedules', icon: History, text: 'Расписание', group: 'work'},
    {id: 'operations', icon: BarChart3, text: 'Запуски', group: 'work'},
    {id: 'connections', icon: Settings2, text: 'Подключения', group: 'management'},
    {id: 'notifications', icon: Mail, text: 'Уведомления', group: 'management'},
    {id: 'skills', icon: Code2, text: 'Навыки', group: 'management'},
    ...(workspace.current_user?.admin ? [{id:'model-center',icon:ModelIcon,text:'Центр моделей',group:'management'}, {id: 'users', icon: UsersRound, text: 'Пользователи', group: 'management'}] : []),
    {id: 'audit', icon: Activity, text: 'Аудит', group: 'management'},
  ];
  function selectPage(id) {
    if(id==='prompts'){setMobileMenu('closed');showPrompts();return;}
    if (id === 'agents') setAgentDraft(null);
    if (id === 'skills') {setSkillDraft(null);setGuideDraft(null);}
    navigate(id);
  }
  async function archiveConversation(item, archived) {
    await api('/dialog-history/archive', put({session_id: item.id, agent: item.scope === 'agent' ? item.agent : null, archived}));
    if (item.id === session) setOpenedArchived(archived);
    await recent.reload();
    notify(archived ? 'Диалог перемещён в архив' : 'Диалог возвращён из архива');
  }
  const toggleCurrentArchive = () => archiveConversation({id: session, scope: chatMode ? 'conversation' : 'agent', agent: agentName}, !openedArchived).catch(reportError);
  const freshChat = messages.length === 0 && !busy && !courtRequest;
  const artifactSession=page==='chat'&&chatMode&&!privateMode?session:null;
  const artifacts=useChatArtifacts(api,artifactSession,messages,reportError);
  const openArtifact=artifact=>openPreview({artifact});
  const documentDraft=artifactSession&&answerDocument(resultPanel?.message);
  const canFork=session&&!busy&&!courtRequest&&!privateMode&&!contextBusy&&!webBusy&&!knowledgeBusy&&!memoryBusy&&!foldersBusy;
  function branchAction(action){
    if(!canFork||activeRun.current)return;
    if(input.trim()||quoteRef.current?.hasDraft()){
      reportError(Error('В поле ввода есть черновик. Отправьте или уберите его перед переходом в другую ветку.'));
      return;
    }
    action();
  }
  const forksByMessage=useMemo(()=>{
    const map=new Map();
    for(const child of branches?.children||[]){
      if(!map.has(child.anchor))map.set(child.anchor,[]);
      map.get(child.anchor).push(child);
    }
    return map;
  },[branches]);
  function forkOrigin(message){
    if(privateMode||message.private||!branches||!message.messageId)return null;
    const children=forksByMessage.get(message.messageId);
    const follow=item=>branchAction(()=>openSession({...item,scope:'conversation'}));
    return <>
      {branches.parent?.boundary===message.messageId&&<span className="fork-origin"><GitBranch size={13}/>Начало ветки</span>}
      {children?.length===1?<button type="button" className="fork-origin fork-shortcut" disabled={!canFork}
        title={'Открыть ветку · '+children[0].title} onClick={()=>follow(children[0])}>
        <GitBranch size={13}/><span>{children[0].title}</span></button>:
        children?.length>1&&<select className="fork-origin fork-shortcut" aria-label="Ветки от этого сообщения"
          value="" disabled={!canFork} onChange={event=>follow(children[Number(event.target.value)])}>
          <option value="" disabled>Ветки · {children.length}</option>
          {children.map((item,i)=><option key={item.id} value={i}>{item.title}</option>)}
        </select>}
    </>;
  }
  const dialogTitle = sessions.find(item => item.id === session)?.title ||
    messages.find(message => message.role === 'user' && !message.private)?.text.split('\n')[0];
  const pinnedModels = routing ? null : policy?.models;
  const chatAgents = useMemo(() => {
    // Shared agents take the chat model. A personal agent uses its own model in manual mode.
    const shared = new Map((workspace.shared_agents || []).map(row=>[row.id,row.original_name]));
    return workspace.agents.filter(item => !pinnedModels || (pinnedModels.length &&
      (item.name.startsWith('shared_') || pinnedModels.includes(item.model))))
      .map(item => ({...item, display_name:display(item.name), alias:shared.get(item.name)}));
  }, [workspace.agents, workspace.shared_agents, pinnedModels]);
  const availableAgents = useMemo(() => developer && (!policy?.models || policy.models.includes(developer.model))
    ? [developer, ...chatAgents.filter(item => item.name !== developer.name)] : chatAgents, [developer,chatAgents,policy?.models]);
  const accountMenu = renderAccountMenu(() => selectPage('users'), busy);
  const chatAgentName = chatMode ? connected : agentName;
  const exchangeAccess = chatAgentName ? workspace.exchange_access?.[chatAgentName] || [] : null;
  const teamAgents = useMemo(() => chatAgents.filter(item => !item.model.startsWith('demo:')), [chatAgents]);

  if (openingDraft) return <div role="status" className="draft-loading">Открываем задание…</div>;
  return <div className="app-shell workspace-shell">
    {openingSession && <div className="history-opening">
      <HistoryProgress onCancel={cancelOpening}>Открываю диалог…</HistoryProgress>
    </div>}
    <WorkspaceSidebar mode={menuMode} mobile={mobile} groups={sidebarGroups} onToggleGroup={toggleSidebarGroup}
      navigation={nav} page={page} busy={busy} onNavigate={selectPage} onResize={resizeMenu} onClose={() => setMenuMode('closed')}
      agents={chatAgents.map(item => ({name: item.name, label: item.display_name, icon: Bot}))} activeAgent={chatMode ? connected : agentName}
      onSelectAgent={chooseAgent} onAddAgent={() => editAgent()} sessions={sessions} recent={recent} session={session} onOpenSession={openSession} onNewChat={newChat}
      onSearch={() => {setMobileMenu('closed'); setHistorySearch(true);}} onArchive={() => {setMobileMenu('closed'); setArchiveOpen(true);}}/>
    {historyOpen && owner && !temporary && !busy && page === 'chat' &&
      <PrivateHistory api={api} owner={owner} vault={vault} currentId={privateThread.current?.id}
        onUnlock={unlockHistory} onLock={lockHistory} onOpen={openPrivate} hasCurrent={hasPrivate}
        onDelete={id => {if (!id || id === privateThread.current?.id) clearPrivate();}}
        onClose={() => setHistoryOpen(false)}/>}
    {temporary&&<TemporaryChat api={api} initialRouting={routing} initialModel={plainModel} initialPrivate={privateMode}
      workspace={workspace} candidates={chatCandidates}
      models={chatModels} localOnly={localOnly} requiredPrivacy={requiredPrivacy} projectId={project?.id}
      onClose={()=>setTemporary(false)}/>}
    <main ref={chatDropArea} className={page === 'chat' ? 'chat-workspace' : ''}>
      {page !== 'chat' && <header className="topbar workspace-topbar floating-tile">
        <div className="breadcrumb"><NavigationToggle open={menuOpen} onToggle={toggleMenu}/><strong>{page === 'releases' ? 'Проверка подготовки релиза' : nav.find(item => item.id === page)?.text}</strong></div>
        <div className="topbar-right"><ThemeToggle/>{accountMenu}</div>
      </header>}
      {error && <div role="alert" className="error-banner"><span>{error}</span><button onClick={() => setError('')} aria-label="Закрыть ошибку"><X size={16}/></button></div>}
      {Object.keys(workspace.errors).length > 0 && <div className="error-banner">Ошибки регистрации: {Object.keys(workspace.errors).join(', ')}. Проверьте файлы в рабочем каталоге.</div>}
      <PendingApprovals api={api} revision={approvalRevision} onDecision={markDecision} reportError={reportError}/>
      {prompts&&<PromptLibrary api={api} request={prompts} privateMode={privateMode} onClose={()=>setPrompts(null)} onInsert={insertPrompt}/>}
      {page==='files'&&<div className="workspace-page catalog-scroll" role="region" aria-label="Мои файлы" tabIndex={0}>
        <FileLibrary api={api} display={display} notify={notify} initialProject={automationPreset?.fileProject}
        onOpen={item=>{if(!input.trim()||confirm('Заменить текущий черновик и открыть диалог?'))openSession(item);}}
        onAttach={files=>{
          if(privateMode&&files.some(f=>!privateCompatible(f)))throw Error('Для приватного чата выберите ' + PRIVATE_FILE_HINT + '.');
          if(input.trim()&&!confirm('Заменить текущий черновик новым диалогом с файлом?'))return;
          clearChat();setPrivateMode(privateMode);
          if(privateMode)setPrivateFiles(files);else setTrialFiles(files);
          requestAnimationFrame(()=>messageField.current?.focus());
        }}/>
      </div>}
      {page==='chat'&&filePicker&&<FileLibrary picker privateMode={privateMode} api={api} display={display} onClose={()=>setFilePicker(false)}
        onAttach={files=>{
          if(!quoteRef.current)throw Error('Откройте диалог заново.');
          quoteRef.current.attachLibrary(files);setFilePicker(false);requestAnimationFrame(()=>messageField.current?.focus());
        }}/>}
      {page==='projects'&&<div className="workspace-page catalog-scroll" role="region" aria-label="Проекты" tabIndex={0}>
        <Projects api={api} agents={chatAgents} folders={folders} reportError={reportError} onStart={startProject}
        onUpdate={updateProject} onOpen={openSession} onFiles={row=>navigate('files',{fileProject:{id:row.id,title:row.title}})} onFolders={()=>navigate('folders')}/>
      </div>}
      {page === 'knowledge' && <Knowledge api={api} notify={notify} reportError={reportError} onConnect={connectKnowledge}/>}
      {page === 'folders' && <SmartFolders api={api} folders={folders} reload={loadFolders} reportError={reportError}
        onConnect={attachFolder} selected={folderIds} agents={workspace.agents} models={usableModels.filter(model => !model.startsWith('demo:'))}
        questionModels={chatModels.filter(ref => !ref.startsWith('demo:') &&
          (!privateMode || chatCandidates.some(item=>item.model===ref && item.local && item.trusted)))}
        defaultModel={plainModel} localOnly={privateMode}
        onRuns={() => navigate('operations')} onKnowledge={() => navigate('knowledge')} notify={notify} display={display}
        preset={automationPreset?.kind === 'folder' ? automationPreset : null}/>}
      {page === 'notifications' && <EmailNotifications api={api} admin={!!workspace.current_user?.admin} reportError={reportError} notify={notify}/>}
      {page === 'releases' && workspace.current_user?.admin && <Releases api={api} onConnections={() => navigate('connections')}/>}
      {page === 'model-center' && workspace.current_user?.admin && <ModelCenter api={api} nerGuard={nerGuard} onChange={refresh} onConnections={()=>navigate('connections')}/>}
      {page === 'users' && workspace.current_user?.admin && <div className="workspace-page accounts-page"><UserManagement api={api} currentUser={workspace.current_user} notify={notify} reportError={reportError} refresh={refresh}/></div>}
      {page === 'connections' && <Connections exchangeSetup={automationPreset?.kind==='exchange'?automationPreset.source:null} privacySetup={automationPreset?.kind === 'privacy'} api={api} currentUser={workspace.current_user} refresh={refresh} notify={notify} reportError={reportError} onTestRelease={() => navigate('releases')}/>}
      {page === 'chat' && <>
        <ChatToolbar auto={autoAvailable?{policy:routing,setPolicy:setAutoPolicy,setEnabled:setAutoEnabled,candidates,reasoning:effort?.request}:null} artifacts={<ArtifactsButton items={artifacts.items} open={openArtifact} active={!!resultPanel?.artifact}/>}
          onTemporary={()=>setTemporary(true)} reasoningModels={workspace.reasoning_options ? Object.keys(workspace.reasoning_options) : workspace.reasoning_models||[]}
          privateMode={privateMode} project={project} onProject={()=>navigate('projects')} onNewProjectChat={()=>startProject(project)}
          onPrivateHistory={owner ? () => setHistoryOpen(true) : null} historyEnabled={!!vault}
          models={chatModels} model={plainModel} setModel={setChatModel}
          agents={availableAgents} connected={chatAgentName} onAgent={chooseAgent} busy={busy} legacy={!chatMode}
          exchangeAccess={exchangeAccess}
          sources={workspace.chat_connections || []} selectedSources={chatConnections} onSources={setChatConnections}
          onSettings={source => navigate('connections',source ? {kind:'exchange', source} : null)}
          memoryEnabled={memoryEnabled} memoryBusy={memoryBusy} onMemoryChange={changeMemory} onManageMemory={() => setReuseDraft({kind: 'manage'})}
          knowledgePicker={<><KnowledgeSelector collections={knowledgeCollections} selected={selectedKnowledge} onChange={changeKnowledge}
            onManage={() => navigate('knowledge')} busy={busy || knowledgeBusy}/><FolderSelector {...folderPicker}/></>}
          menuOpen={menuOpen} onToggleMenu={toggleMenu} onNewChat={newChat} onOpenSession={openSession} onSearchHistory={() => setHistorySearch(true)}
          sessions={sessions} recent={recent} session={session} title={dialogTitle} accountMenu={accountMenu}
          settingsSection={settingsSection} onOpenSettings={setSettingsSection} onCloseSettings={() => setSettingsSection(null)}
          archived={openedArchived} onToggleArchive={toggleCurrentArchive} onOpenArchive={() => setArchiveOpen(true)}
          onLegalPractice={!clientDraft && !privateMode && legalAgent && !courtRequest ? draft =>
            send('Подобрать судебную практику\n\n' + draft.query, {legalPractice:draft}) : null}/>
        {!clientDraft&&!privateMode&&!temporary&&<Continuations rows={continuations} sessions={sessions}
          busy={busy} currentSession={session} onStop={stopContinuation} onSeen={markSeen} onOpen={item=>{
            if((input.trim()||quoteRef.current?.hasDraft())&&!confirm('Заменить текущий черновик и открыть диалог?'))return;
            openSession(item);
          }}/>}
        {!privateMode&&session&&branches&&<BranchBar key={session} links={branches} agent={chatMode?null:agentName} title={dialogTitle} session={session}
          api={api} disabled={!canFork} onOpen={item=>branchAction(()=>openSession(item))}/>}
        {canFork&&forkMessage&&<ForkDialog message={forkMessage} session={session} agent={chatMode?null:agentName}
          title={dialogTitle} create={body=>api('/dialog-history/fork',post(body))} onClose={()=>setForkMessage(null)}
          onCreated={async item=>{await attachHistory(item);requestAnimationFrame(()=>messageField.current?.focus());}}/>}
        <div className={'chat-split'+(resultPanel?' has-result':'')}>
        <div className={freshChat ? 'chat-stage chat-stage-empty' : 'chat-stage'}>
        <ChatScroll session={session} empty={freshChat}>
          {courtRequest && <KadChrome request={courtRequest} busy={busy} onFile={readCourtAct} onCancel={() => finishCourtRequest(true)}/>}
          {!privateMode && attachedContext && <details className="floating-tile rounded-xl border p-3 mx-auto my-2 max-w-3xl">
            <summary>Подключённый контекст · {attachedContext.source.title}</summary>
            <div className="mt-2"><Markdown text={attachedContext.summary}/></div>
            <div className="button-row mt-2">
              <button type="button" className="button secondary" disabled={busy || contextBusy} onClick={() =>
                openSession({...attachedContext.source, id: attachedContext.source.session_id})}>Открыть исходный диалог</button>
              <button type="button" className="button secondary" disabled={busy || contextBusy} onClick={detachHistory}>Отключить контекст</button>
            </div>
          </details>}
          {!messages.length && clientDraft ? <ClientDraft draft={clientDraft} agent={display(agent?.name)}
            onEdit={context => setClientDraft(current => ({...current, context}))}/> :
            !messages.length ? <div className="welcome chat-welcome"><img className="chat-brand-icon" src="/static/favicon.svg?v=20261209-workspace" alt=""/><h2>{privateMode ? 'Приватный запрос' : project?.title || 'Чем помочь?'}</h2></div> : <div className="messages">{messages.map((m, i) =>
            showActivity&&(m===currentTool||(m.role==='assistant'&&m.loading&&!m.text&&!m.routing&&!filesByAnswer.has(i)))?null:
            m.role === 'user' ? <div className="message user-message" key={m.id || i}><div className="message-label">{canFork&&m.messageId&&!m.private&&<button type="button" className="fork-user" title="Создать ветку от сообщения" aria-label="Создать ветку от сообщения" onClick={()=>branchAction(()=>setForkMessage(m))}><GitBranch size={15}/></button>}Вы{m.private && ' · Приватно'}{forkOrigin(m)}</div><div className="user-bubble">{!!m.images?.length&&<div className="message-photos">{m.images.map((url,j)=><img key={j} src={url} alt={`Фото ${j+1}`}/>)}</div>}<UserMessage text={m.text}/></div><ContractTeam members={m.team} displayAgent={display} onStop={m.teamRun&&m.teamRun===activeRun.current?.id&&!stopping?name=>stopHelper(m.teamRun,name):null}/></div> : m.role === 'assistant' ? <div className="message assistant-message" key={m.id || i}><div className="message-label"><span className="tiny-bot"><Bot size={14}/></span>{m.private ? (m.routing?'Приватно':'Приватно · ' + m.speaker) : display(m.speaker||agent?.name)}{m.routing&&<RouteReceipt route={m.routing}/>}{forkOrigin(m)}</div><div className="answer">{m.loading ? (!showActivity && <span className="thinking"><span/><span/><span/></span>) :
  artifacts.compact.has(m.messageId)?<details className="art-original"><summary>Исходный ответ</summary><Markdown text={m.text}/></details>:
    <Markdown text={m.text} sourceUrls={m.private?new Set():undefined} files={filesByAnswer.get(i)} compactArtifacts={artifacts.byMessage.has(m.messageId)}/>}
{artifacts.byMessage.has(m.messageId)&&<ArtifactButtons items={artifacts.byMessage.get(m.messageId)} onOpen={openArtifact}/>}
{filesByAnswer.has(i) && <ArtifactLinks onPreview={openPreview} files={filesByAnswer.get(i)}/>}
{m.mcpSelection?.available > 0 && <details className="mcp-receipt">
  <summary>Инструменты MCP · подобрано {m.mcpSelection.selected.length} из {m.mcpSelection.available}</summary>
  {m.mcpSelection.selected.length ? <><span>Модели переданы описания</span><ul>
    {m.mcpSelection.selected.map((title,j)=><li key={j}>{title}</li>)}
  </ul></> : <span>По запросу подходящих инструментов не найдено</span>}
</details>}
{m.memoryRules?.length > 0 && <AppliedRules message={m} memory={ruleControls} onEdit={editId=>setReuseDraft({kind:'manage',editId})}/>}
{m.private && <PrivateAnswer api={api}
  createReview={pendingReview && i===messages.length-1 ? () => sendPrivate(pendingReview.task,{reviewMode:true,reviewContext:pendingReview.context}) : undefined}
  review={m.review} deck={m.deck} onPreview={()=>openPreview({message:m})} result={m.text} restoration={m.restoration} unusedValues={m.unusedValues} notify={notify} reportError={reportError}/>}
{m.messageId && session && m.text && <AnswerActions onFork={canFork?()=>branchAction(()=>setForkMessage(m)):null} onPreview={()=>openPreview({message:m,files:filesByAnswer.get(i),url:'/api'+answerPath(m.messageId)})} wordUrl={'/api'+answerPath(m.messageId)+'/word'} pdfUrl={'/api'+answerPath(m.messageId)+'/pdf'} wordReport={m.wordReport} wordLayout={m.wordLayout} wordGuideTitle={m.wordGuideTitle} text={m.text} rating={m.rating} onRate={rating => rateAnswer(m.messageId, rating)} onReuse={kind => reuseAnswer(m, kind)} notify={notify} reportError={reportError}/>}</div></div> : m.role === 'confirmation' ? <div className="approval confirmation-history" key={m.id}><div className="approval-title"><ShieldCheck size={18}/>{m.tool_title || skillLabel(m.skill)}</div><span className="decision">{m.decision === 'approved' ? (m.exchange_scope ? 'Выбранные действия разрешены до конца задания' : 'Действие разрешено') : m.decision === 'denied' ? (m.exchange_scope ? 'Доступ к Exchange отклонён для этого задания' : 'Действие отклонено') : m.decision === 'repair' ? 'Возвращено агенту на исправление' : m.decision === 'expired' ? 'Подтверждение завершено' : 'Ожидает решения в панели подтверждений'}</span></div> : <div key={m.id || i}>
{m.output?.mail_batch===true&&isMailReader(m.skill)?<MailBatchResult message={m}/>:
 m.skill==='office_redline'?<WordReviewResult message={m}/>:
 exchangeTools[m.skill]?.write && m.output?.saved === true ? <ExchangeResult output={m.output}/> : <details className={'tool-event ' + m.status}><summary><SkillIcon skill={m.skill} active={m.status==='running'}/><strong>{m.tool_title || skillLabel(m.skill)}</strong><span>{m.status === 'running' ? 'Выполняется' : m.status === 'ok' ? 'Готово' : m.status === 'denied' ? 'Отклонено' : m.status === 'cancelled' ? 'Остановлено' : m.output?.repair_requested ? 'На исправлении' : 'Ошибка'}</span><ChevronDown size={13}/></summary>{m.skill==='delegate_tasks'&&m.output?.reports?<div className="helper-reports">{Object.entries(m.output.reports).map(([name,result])=><div key={name}><strong>{display(name)}</strong><p>{result.report||result.error}</p>{result.partial&&<small>{result.partial}</small>}</div>)}</div>:<pre>{pretty(m.output || m.input)}</pre>}</details>}
{!movedToAnswer.has(i) && <ArtifactLinks onPreview={openPreview} output={m.output}/>}</div>)}
          {showActivity && activeRun.current?.routing && messages.at(-1)?.role!=='assistant' &&
            <RouteReceipt route={activeRun.current.routing}/>}
          </div>}
        </ChatScroll>
        <SkillActivity tool={currentTool} steps={activity.steps} wordGuideTitle={activity.wordGuideTitle}
          started={runStarted} active={busy} outcome={activityOutcome} stopping={stopping}
          reconnecting={reconnecting} onDetach={canDetach && !privateMode ? detachRun : null}/>
        {!privateMode&&<MessageQueue queue={outbox} dispatch={changeQueue} sending={activeRun.current?.queuedId}/>}
        {ruleControls && skippedRules.length > 0 && <div className="memory-notice" role="status">
          <button type="button" onClick={()=>setReuseDraft({kind:'manage'})}>Пропустить в следующем запросе · {skippedRules.length}</button>
          <button type="button" onClick={()=>setSkippedRules([])}>Отменить</button>
        </div>}
        <Composer temporary={temporary} routing={routing} switchedTo={activeRun.current?.routing?.switches?.length ? activeRun.current.routing.model : null}
          folderPicker={!privateMode && !clientDraft ? folderPicker : undefined}
          allowArtifacts={chatMode&&!privateMode} budget={budget} context={context} showFiles={()=>setFilePicker(true)} enqueue={canDetach&&!privateMode&&!courtRequest&&!stopping&&queueKey?enqueue:null}
          clarify={activeRun.current?.canClarify?clarify:null} clarifying={clarifying} quoteRef={quoteRef} showPrompts={showPrompts}
          effort={effort} setThinking={setThinking} key={composerRevision+'-'+requiredMode} privateMode={privateMode} onPrivacy={togglePrivacy}
          requiredPrivacy={requiredPrivacy} localOnly={localOnly} setLocal={setLocalChoice}
          policyEmpty={policy?.models?.length===0 || (localOnly&&!hasLocal)} privacyModel={privacyModel} privacyConnection={privacyConnection}
          onSetupPrivacy={workspace.current_user?.admin ? () => navigate('connections', {kind:'privacy'}) : null} onChooseModel={() => setSettingsSection('assistant')} initialFiles={trialFiles}
          privateFiles={privateFiles} setPrivateFiles={setPrivateFiles}
          filesSaved={!!vault && lastPrivateTurn.current?.saved && lastPrivateTurn.current.selection === privateFiles}
          onRemoveInitial={id => setTrialFiles(previous => previous.filter(file => file.id !== id))}
          web={webEnabled} setWeb={changeWeb} webBusy={webBusy||knowledgeBusy||foldersBusy||memoryBusy||contextBusy}
          input={input} setInput={setInput} messageField={messageField} dropArea={chatDropArea}
          busy={busy || !!courtRequest} agent={privateMode ? {name:'privacy',model:plainModel} : agent}
          availableAgents={availableAgents} onAgent={chooseAgent} plainModel={plainModel}
          exchange={{sources:workspace.chat_connections, selected:chatMode?chatConnections:null,
            agentTools:exchangeAccess,
            open:()=>setSettingsSection('sources')}}
          api={api} guides={[...(workspace.guides||[]),...(workspace.starter_guides||[])]}
          allowTeam={!privateMode && chatMode && !usingDeveloper} agents={teamAgents}
          send={privateMode ? sendPrivate : send} stop={stopChat} stopping={stopping} reportError={reportError}/>
        {freshChat && !privateMode && !clientDraft && <QuickActions api={api} agents={chatAgents} onRun={runQuickAction} disabled={busy || !agent} reportError={reportError}/>}
        </div>
        {resultPanel?.artifact ? <ArtifactPanel key={resultPanel.artifact.key} api={api} library={artifacts}
          initial={resultPanel.artifact} open={openArtifact} onClose={closePreview} busy={busy} onStop={stopChat}
          editorGuard={editorGuard} notify={notify}
          onRewrite={!temporary&&artifactSession&&!openedArchived&&!clientDraft&&!courtRequest?
            (text,kind)=>send(text,{editor:true,artifactKind:kind}):undefined}/>
          :resultPanel&&<ResultPanel onArtifact={documentDraft?()=>openArtifact(documentDraft):null} key={resultPanel.file?.id||resultPanel.message.id||resultPanel.url}
          result={resultPanel} api={api} onClose={closePreview} busy={busy} privateMode={privateMode}
          editorGuard={editorGuard}
          onRewrite={!temporary&&!privateMode&&!openedArchived&&!clientDraft?text=>send(text,{editor:true}):undefined}
          notify={notify} reportError={reportError} onQuote={(text,file,page)=>{
            if(!allowCloseEditor())return false;
            if(!quoteRef.current?.insert(text,file&&{...file,url:artifactUrl(file)},page))return false;
            setResultPanel(null);
            return true;
          }}/>}
        </div>
      </>}
      {page === 'schedules' && <Schedules api={api} agents={workspace.agents} models={usableModels} defaultModel={plainModel} display={display}
        preset={automationPreset?.kind === 'schedule' ? automationPreset : null} reportError={reportError} notify={notify} openResult={(name,id,shared=false,model)=>{if(model)setChatModel(model);return openSession({id, agent:name, scope:shared?'conversation':'agent'});}}/>}

      {page === 'agents' && <div className="workspace-page">{agentDraft ?
        <AgentStudio api={api} workspace={workspace} history={agentDraft.history} initial={agentDraft.item} fromFile={agentDraft.fromFile} model={plainModel} refresh={refresh}
          onBack={()=>setAgentDraft(null)} onSave={item=>{setAgentName(item.name);setAgentDraft(null);notify('Агент проверен и сохранён');}}/> :
        <><div className="page-heading"><div><div className="eyebrow">ВАША КОМАНДА</div><h1>Агенты</h1><p>Настройте помощника в форме или загрузите Markdown.</p></div>
          <AgentCreator onCreate={editAgent} onCatalog={()=>setCatalogOpen(true)}/></div>
        <h2>Личные агенты</h2><div className="entity-grid">{workspace.agents.filter(a=>!a.name.startsWith('shared_')).map(a => <div className="personal-agent-tile" key={a.name}><button className="entity-card" onClick={() => editAgent(a)}><span className="agent-avatar"><Bot size={22}/></span><h2>{display(a.name)}</h2><p>{a.instructions}</p><div className="card-meta"><code>{a.model}</code><span>Навыки · {a.skills.length+(a.guides?.length||0)}</span></div><div className="card-footer">Настроить агента<ArrowRight size={15}/></div></button>
        <div className="button-row">
          <button type="button" className="button secondary" disabled={busy} onClick={() => trialAgent(a).catch(reportError)}>{a.template_id?'Пробный запуск':'Проверить в чате'}</button>
          {a.template_id && <button type="button" className="button secondary" onClick={() => configureAgentRun(a)}>Настроить запуск</button>}
        </div></div>)}</div><SharedAgents admin={Boolean(workspace.current_user?.admin)} api={api} refresh={refresh} notify={notify} reportError={reportError} agents={workspace.agents.filter(a=>!a.name.startsWith('shared_'))} onUse={chooseAgent}/></>}</div>}
      {page === 'skills' && <div className="workspace-page">{guideDraft ?
        <AgentStudio guide api={api} workspace={workspace} history={guideDraft.history} initial={guideDraft.item} refresh={refresh}
          onBack={()=>setGuideDraft(null)} onSave={()=>{setGuideDraft(null);notify('Навык сохранён. Подключите его в конструкторе агента.');}}/> :
        <><div className="page-heading"><div><div className="eyebrow">БИБЛИОТЕКА</div><h1>{skillDraft ? 'Редактор Python' : 'Навыки'}</h1>
          <p>Инструкции Markdown и инструменты для агентов.</p></div>
          {skillDraft ? <button className="button secondary" onClick={()=>setSkillDraft(null)}>К списку навыков</button> :
          <div className="button-row"><button className="button secondary" onClick={()=>editSkill()}><Code2 size={16}/>Python-модуль</button>
            <button className="button primary" onClick={()=>editGuide()}><Plus size={16}/>Новый навык</button></div>}</div>
          {!skillDraft && <><GuideCards api={api} workspace={workspace} editGuide={editGuide} reportError={reportError}/><h2>Инструменты</h2></>}
          {skillDraft ? <><div className="editor-topline"><label>Имя навыка<input value={skillDraft.name} placeholder="new_skill" onChange={e => setSkillDraft({...skillDraft, name: e.target.value})}/></label><button className="button primary" disabled={saving || !skillDraft.name} onClick={saveSkill}><Check size={15}/>Сохранить навык</button></div><div className="editor-grid"><section className="editor-panel"><div className="editor-tabs"><button className={skillTab === 'python' ? 'active' : ''} onClick={() => setSkillTab('python')}><Code2 size={14}/>skill.py</button><button className={skillTab === 'metadata' ? 'active' : ''} onClick={() => setSkillTab('metadata')}><FileText size={14}/>SKILL.md</button><span>Python 3.11+</span></div>{skillTab === 'metadata' && <div className="metadata-form"><div className="metadata-form-row"><label>Имя в SKILL.md<input value={metadata.name || ''} onChange={e => changeMetadata({name: e.target.value})}/></label><label>Версия<input value={metadata.version || ''} onChange={e => changeMetadata({version: e.target.value})}/></label></div><label>Описание<textarea rows={2} value={metadata.description || ''} onChange={e => changeMetadata({description: e.target.value})}/></label><label>Разрешённые пути · через запятую<input value={(Array.isArray(metadata.permissions?.filesystem) ? metadata.permissions.filesystem : []).join(', ')} onChange={e => changeMetadata({permissions: {...metadata.permissions, filesystem: e.target.value.split(',').map(v => v.trim()).filter(Boolean)}})}/></label><label>Сетевые адреса · host:port<input value={(Array.isArray(metadata.permissions?.network) ? metadata.permissions.network : []).join(', ')} onChange={e => changeMetadata({permissions: {...metadata.permissions, network: e.target.value.split(',').map(v => v.trim()).filter(Boolean)}})}/></label><div className="metadata-form-row"><label className="checkbox-label"><input type="checkbox" checked={!!metadata.irreversible} onChange={e => changeMetadata({irreversible: e.target.checked})}/>Необратимое действие</label><label className="checkbox-label"><input type="checkbox" checked={!!metadata.permissions?.subprocess} onChange={e => changeMetadata({permissions: {...metadata.permissions, subprocess: e.target.checked}})}/>Подпроцессы</label></div></div>}<CodeEditor key={skillTab} value={skillTab === 'python' ? skillDraft.code : skillDraft.metadata} language={skillTab} onChange={v => setSkillDraft(d => ({...d, [skillTab === 'python' ? 'code' : 'metadata']: v}))}/></section><section className="panel test-panel"><div className="panel-heading"><Terminal size={17}/><h2>Проверка в песочнице</h2></div><label>Входные данные · JSON<textarea rows={8} className="mono" value={testInput} onChange={e => setTestInput(e.target.value)}/></label><button className="button secondary full" disabled={saving} onClick={testSkill}>{saving ? <Loader2 size={16} className="spin"/> : <ArrowRight size={16}/>}Запустить проверку</button><h3>Результат</h3><pre className="test-output">{testOutput ? pretty(testOutput) : 'Запустите навык с тестовыми данными.\nЗдесь появится результат выполнения.'}</pre></section></div></> : <div className="entity-grid">{workspace.skills.map(s => <button key={s.name} className="entity-card" onClick={() => editSkill(s.name)}><span className="skill-card-icon"><Code2 size={22}/></span><h2>{exchangeTools[s.name]?.title || s.name}</h2><p>{s.description}</p><div className="card-meta"><code>v{s.version}</code><span><ShieldCheck size={13}/>{s.irreversible ? 'Подтверждение' : 'Изолирован'}</span></div><div className="card-footer">{exchangeTools[s.name]?'Настроить Exchange':'Открыть редактор'}<ArrowRight size={15}/></div></button>)}</div>}</>}</div>}
      {page === 'audit' && <Audit api={api} isAdmin={!!workspace.current_user?.admin} workspace={workspace} reportError={reportError}/>}
      {page === 'operations' && <Operations api={api} isAdmin={!!workspace.current_user?.admin} busy={busy} onOpen={openSession} display={display}/>}
    </main>{catalogOpen && <TemplateCatalog api={api} models={usableModels.filter(model => !model.startsWith('demo:'))}
      model={plainModel} onClose={() => setCatalogOpen(false)} onInstalled={refresh} onTrial={trialAgent}
      onConfigure={configureAgentRun} canConfigureModels={!workspace.current_user || !!workspace.current_user.admin}
      onConnections={() => {setCatalogOpen(false); navigate('connections');}}/>}
    {automation && <TemplateAutomation {...automation} folders={folders} onClose={() => setAutomation(null)}
      onSchedule={() => goToRule('schedule')} onFolder={folder => goToRule('folder', folder)}/>}
    {reuseDraft && <ReuseDialog api={api} memory={ruleControls} request={reuseDraft} agents={chatAgents} folders={folders}
      onClose={() => setReuseDraft(null)} notify={notify}/>}
    {archiveOpen && <ChatArchive api={api} onClose={() => setArchiveOpen(false)} onOpen={openSession}
      onRestore={item => archiveConversation(item, false)}/>}
    {historySearch && <DialogHistory api={api} recent={recent} sessions={sessions} model={plainModel} onOpen={openSession} onAttach={attachHistory}
      onClose={() => setHistorySearch(false)} onKnowledge={() => {setHistorySearch(false); navigate('knowledge');}}/>}
    {toast && <div className="toast" role="status"><CheckCircle2 size={17}/>{toast}</div>}
  </div>;
}

const query = new URLSearchParams(location.search);
const sourceFile = query.get('source') || '';
const sourceIndex = query.get('fragment') || '';
const sourceEnd = query.get('end') || '';
const sourceLink = /^[a-f0-9]{32}$/.test(sourceFile) && /^[1-9][0-9]{0,4}$/.test(sourceIndex);
createRoot(document.getElementById('root')).render(<Login>{accountMenu => sourceLink
  ? <SourceFragment file={sourceFile} index={sourceIndex} end={/^[1-9][0-9]{0,4}$/.test(sourceEnd) ? sourceEnd : ''}/>
  : <App renderAccountMenu={accountMenu}/>}</Login>);
