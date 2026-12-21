import {RouteLabel} from './AutoRouting';
import {routeTitle} from './route-status';
import {ARTIFACT_NAMES} from './artifact-content';
import {artifactIcons} from './ArtifactIcons';
import {quoteResult} from './chat-artifacts';
import ComposerAttachments from './ComposerAttachments';
import ChatFolderPicker, {ChatFolderChips} from './ChatFolderPicker';
import ComposerTools from './ComposerTools';
import ReasoningMenu from './ReasoningMenu';
import PresentationProfile from './PresentationProfile';
import {isPresentationTask, presentationTask} from './presentation-profiles.js';
import {exchangeHint} from './exchange-tools';
import {offerGitWeb} from './git-repository';
import GuideChips from './GuideChips';
import {maxGuides} from './agent-mention';
import {useAgentPicker} from './AgentPicker';
import TokenBudget from './TokenBudget';
import {estimateTokens} from './token-budget';
import {slashQuery} from './PromptLibrary';
import {AUDIO_ACCEPT, appendTranscript, isAudioFile, recordingRecognizer, releaseRecording, saveTranscript, transcribeQueue} from './audio';
import {AudioResult} from './AudioResult';
import {nextResult, needsReview, draftWithRecording} from './audio-quality';
import {audioSize, audioDuration} from './audio-progress';
import {FilePenLine, FileText, Files, FolderOpen, ListPlus, MessageSquarePlus, AtSign, FileAudio, Download, Palette, TextSelect, GitBranch} from 'lucide-react';
import React,{useState,useRef,useEffect,useLayoutEffect,useCallback} from 'react';
import {ImagePlus,Paperclip,Mic,Globe,X,ArrowUp,Square,ChevronDown,UsersRound,Upload,LockKeyhole,LoaderCircle} from 'lucide-react';
import {IMAGE_FILE_ACCEPT, OFFICE_FILE_ACCEPT, OFFICE_FILE_LIMIT_MIB, PRIVATE_FILE_ACCEPT, PRIVATE_FILE_HINT, PRIVATE_FILE_LIMIT_MIB,
  imagePreviewUrl, isImageFile, libraryIndex, stageFile} from './officeUpload';
import {defaultReviewTask,wantsReview} from './private-word';
import {defaultWordReport, mergeAttachments, privateCompatible, splitAttachments} from './chat-documents';
import {validatePrivateFiles} from './private-chat';
import {appendDictation, createDictation} from './dictation';
import {fitPromptHeight, watchPromptWidth} from '../../superagent/web/static/prompt-height.mjs';

const dictationStatus = {
 starting:'Подключаю микрофон…',
 listening:'Диктовка идёт',
 stopping:'Завершаю распознавание…',
 sending:'Завершаю диктовку и отправляю…',
};

const noFiles = [];
const slideActions = [
 {label:'Обновить дизайн',Icon:Palette,
  task:'Прочитай презентацию и собери отдельную копию PPTX в новом оформлении. Сохрани ключевые выводы, цифры, единицы измерения и источники. Подбери палитру по теме. Используй подходящие иллюстрации из исходника. На каждом слайде раскрой одну мысль, подробности перенеси в заметки.'},
 {label:'Сократить текст',Icon:TextSelect,editsOnly:true,
  task:'Сократи текст на слайдах презентации. Убери повторы и общие фразы, сохрани смысл, факты, оговорки, цифры и источники. Внеси точечные замены с сохранением исходной вёрстки и верни отдельный файл PPTX.'},
];

// Keep unsent photos on the device even if the user switches to private mode
// after picking them. Some browsers cannot preview HEIC before upload.
function PhotoPreview({image}) {
 const canvas=useRef(null);
 const [failed,setFailed]=useState(false);
 useEffect(()=>{
  if(!image.device||!globalThis.createImageBitmap)return;
  const el=canvas.current;
  createImageBitmap(image.device,{resizeWidth:164}).then(bitmap=>{
   try {
    if(canvas.current!==el)return;
    const {width,height}=bitmap, size=Math.min(width,height);
    el.getContext('2d').drawImage(bitmap,(width-size)/2,(height-size)/2,size,size,0,0,164,164);
   }finally{bitmap.close();}
  }).catch(()=>setFailed(true));
 },[image]);
 if(!image.device)return <img loading="lazy" src={imagePreviewUrl(image)} alt={image.name}/>;
 if(failed||!globalThis.createImageBitmap)return <span className="block truncate max-w-32 p-3" title={image.name}>{image.name}</span>;
 return <canvas ref={canvas} role="img" aria-label={image.name} width={164} height={164} style={{width:82,height:82,borderRadius:10}}/>;
}

function AudioProgress({progress, onStop}) {
 const {name,index,total,status,percent,preview,choose,localAllowed,server,size,duration,loaded,speed,eta,cached}=progress;
 const recording=(total>1?`${index+1} из ${total} · `:'')+name;
 const box=useRef(null),follow=useRef(true);
 useLayoutEffect(()=>{
  if(box.current&&follow.current)box.current.scrollTop=box.current.scrollHeight;
 },[preview]);
 if(choose)return <section className="voice-live audio-target" aria-label={status}>
  <FileAudio size={19} aria-hidden="true"/>
  <div><strong>{status}</strong><span title={name}>{recording}</span></div>
  <button type="button" onClick={()=>onStop()} aria-label="Отменить транскрибацию" title="Остановить очередь"><X size={16}/></button>
  <p>{audioSize(size)} · {duration?audioDuration(duration):'Длительность неизвестна'}. Для повтора сервер хранит запись до 15 минут после распознавания. Файлы до 8 МиБ остаются в памяти, крупнее — во временном зашифрованном буфере.</p>
  <footer>
   <button type="button" className="button primary" onClick={()=>choose('base')}>На сервере · Base <small>Быстрее</small></button>
   <button type="button" className="button secondary" onClick={()=>choose('small')}>На сервере · Small</button>
   {localAllowed?<button type="button" className="button secondary" onClick={()=>choose('local')}>На устройстве · Base</button>
    :<span>На устройстве доступны записи до 1 часа и 200 МиБ.</span>}
  </footer>
 </section>;
 const metrics=[];
 if(size&&cached!==size)metrics.push(audioSize(loaded)+' из '+audioSize(size));
 if(cached&&cached!==size)metrics.push('В кэше '+audioSize(cached));
 if(speed)metrics.push(audioSize(speed)+'/с');
 if(eta)metrics.push('Осталось ≈ '+audioDuration(eta));
 return <section className="voice-live audio-progress" data-state="listening" aria-label="Транскрибация">
  <span className="voice-wave" aria-hidden="true"><i/><i/><i/><i/></span>
  <div role="status">
   <strong>{status}{percent!=null&&' '+percent+'%'}</strong>
   <span title={name}>{server?'На сервере':'На устройстве'} · {recording}</span>
  </div>
  <button type="button" onClick={()=>onStop()} aria-label="Отменить транскрибацию"
    title="Остановить очередь и убрать предварительный текст"><X size={15}/>Отменить</button>
  {percent!=null&&<progress value={percent} max={100} aria-label={status}/>}
  {metrics.length>0&&<p className="audio-metrics">{metrics.join(' · ')}</p>}
  {preview&&<>
   <pre ref={box} tabIndex={0} aria-label="Предварительная расшифровка" onScroll={event=>{
    const el=event.currentTarget;
    follow.current=el.scrollHeight-el.scrollTop-el.clientHeight<24;
   }}>{preview}</pre>
   <footer>
    <button type="button" onClick={()=>saveTranscript({name,text:preview,partial:true})}
      aria-label="Скачать текущий текст" title="Скачать текущий текст и продолжить"><Download size={15}/>TXT</button>
    <button type="button" onClick={()=>onStop('keep')}
      title="Остановить очередь и сохранить готовую часть для проверки"><Square size={12}/>Остановить и сохранить</button>
   </footer>
  </>}
 </section>;
}

export default function Composer({api,exchange,routing,switchedTo,allowArtifacts,guides,availableAgents,onAgent,plainModel,budget,context,showFiles,folderPicker,enqueue,clarify,clarifying,quoteRef,showPrompts,effort,setThinking,input,setInput,busy,agent,send,stop,stopping=false,reportError,web,setWeb,messageField,dropArea,webBusy=false,allowTeam=false,agents=[],initialFiles=noFiles,onRemoveInitial,onChooseModel,privateFiles,setPrivateFiles,filesSaved,privateMode,onPrivacy,requiredPrivacy,localOnly,setLocal,policyEmpty,privacyModel,privacyConnection,onSetupPrivacy,temporary}){
 // A new chat remounts this component. Switching agents keeps the current draft.
 const [selectedGuides,setSelectedGuides]=useState([]);
 const exchangeNotice=exchangeHint(selectedGuides,exchange);
 const slideGuide=selectedGuides.some(item=>item.name.startsWith('starter:slides-'));
 useEffect(()=>{if(privateMode)setSelectedGuides([]);},[privateMode]);
 function addGuide(name) {
   const guide=guides.find(item=>item.name===name);
   if(!guide||privateMode||selectedGuides.length>=maxGuides||selectedGuides.some(item=>item.name===name))return false;
   const others=name.startsWith('starter:slides-')
     ?selectedGuides.filter(item=>!item.name.startsWith('starter:slides-')):selectedGuides;
   setSelectedGuides([...others,guide]);
   return true;
 }
 const [images,setImages]=useState(()=>initialFiles.filter(isImageFile));
 const [ordinaryFiles,setOrdinaryFiles]=useState(()=>initialFiles.filter(file=>!isImageFile(file)));
 const files=privateMode?privateFiles:ordinaryFiles;
 const setFiles=privateMode?setPrivateFiles:setOrdinaryFiles;
 const [loading,setLoading]=useState(false);
 const [fileProgress,setFileProgress]=useState('');
 const [dragging,setDragging]=useState(false);
 const [format,setFormat]=useState(null);
 const artifactKind=allowArtifacts&&!privateMode?format:null;
 const FormatIcon=artifactIcons[artifactKind];
 useEffect(()=>{if(!allowArtifacts||privateMode)setFormat(null);},[allowArtifacts,privateMode]);
 const [wordChoice,setWordReport]=useState(null);
 const [reviewChoice,setReviewChoice]=useState(null);
 const canReview=privateMode&&files.length===1&&/\.docx$/i.test(files[0].name);
 useLayoutEffect(()=>setReviewChoice(null),[files,privateMode,localOnly]);
 const hasSlides=files.some(file=>privateMode ? /\.(?:pptx?|ppsx?|potx?|odp|otp|fodp)$/i.test(file.name) : /\.pptx$/i.test(file.name));
 const [profile,setProfile]=useState('auto');
 const [teamEnabled,setTeam]=useState(false),[contractId,setContractId]=useState('');
 const [contractAgent,setContractAgent]=useState(''),[annexAgent,setAnnexAgent]=useState('');
 const [voice,setVoice]=useState('idle'),[preview,setPreview]=useState('');
 const sendAfterVoice=useRef(false);
 const picker=useRef(null),filePicker=useRef(null),recognition=useRef(null),lifetime=useRef(null);
 const audioPicker=useRef(null), audioRun=useRef(null);
 const privateAudio=useRef(privateMode);
 const recordings=useRef(new Set());
 const [audioProgress,setAudioProgress]=useState(null), [transcripts,setTranscripts]=useState([]);
 const audioPending=transcripts.some(needsReview);
 const [showAudioHint,setShowAudioHint]=useState(false);
 useEffect(()=>{setShowAudioHint(false);},[transcripts]);
 const clearRecordings=useCallback(()=>{
  for(const file of recordings.current)releaseRecording(file);
  recordings.current.clear();
 },[]);
 useLayoutEffect(()=>{
  if(privateAudio.current!==privateMode){
   audioRun.current?.abort();
   clearRecordings();
   setTranscripts([]);
   setAudioProgress(null);
  }
  privateAudio.current=privateMode;
 },[privateMode,clearRecordings]);
 const dragDepth=useRef(0),uploading=useRef(false);
 const privateBlocked=policyEmpty||(privateMode&&!privacyModel);
 function togglePrivacy(){
  if(loading||busy||dictating)return;
  const attachments=mergeAttachments(files,images);
  if(!privateMode&&attachments.some(file=>!privateCompatible(file))){
   reportError(Error('Оставьте вложения до '+PRIVATE_FILE_LIMIT_MIB+' МиБ на файл, чтобы включить приватный режим.'));
   return;
  }
  if(audioPending&&!window.confirm('При смене режима закроются карточки аудио. Вставленный в сообщение текст останется. Продолжить?'))return;
  if(onPrivacy(!privateMode,attachments)){
   setTeam(false);
   setOrdinaryFiles([]);
   setImages([]);
  }
 }
 const dictating=voice!=='idle';
 const draft=appendDictation(input,preview);
 const team=allowTeam&&teamEnabled;
 const typed=!!input.trim(), attachments=files.length+images.length;
 const requestedDeck=React.useMemo(()=>isPresentationTask(input),[input]);
 const offerProfile=!busy&&!enqueue&&!temporary&&!team&&!slideGuide&&!artifactKind&&slashQuery(input)===null&&
   (attachments>0||requestedDeck);
 const makeDeck=offerProfile&&profile!=='auto';
 const reviewMode=canReview ? !makeDeck && (reviewChoice ?? (!requestedDeck && wantsReview(input))) : undefined;
 const wordReport=!privateMode&&!makeDeck&&(wordChoice??(!slideGuide&&!requestedDeck&&defaultWordReport(files)));
 // A profile belongs to this draft only, even when private files stay pinned.
 const lastDraft=useRef({});
 useLayoutEffect(()=>{
  const prev=lastDraft.current;
  if(!offerProfile||prev.privateMode!==privateMode||prev.localOnly!==localOnly||
    (prev.typed&&!typed)||(prev.requestedDeck&&!requestedDeck)||prev.attachments>attachments)setProfile('auto');
  lastDraft.current={typed,requestedDeck,attachments,privateMode,localOnly};
 },[offerProfile,typed,requestedDeck,attachments,privateMode,localOnly]);
 const activeAgent=!privateMode&&availableAgents.find(item=>item.name===agent?.name);
 const toolsDisabled=busy||loading||dictating||clarifying;
 const assistant=useAgentPicker({
  guides:privateMode?null:guides,selectedGuides:selectedGuides.map(item=>item.name),onGuide:addGuide,
  field:messageField,agents:availableAgents,current:activeAgent?.name,plainModel,
  disabled:privateMode||toolsDisabled||webBusy,input,setInput,onAgent,
 });
 const locked=toolsDisabled||assistant.pending;
 const [choosingFolders,setChoosingFolders]=useState(false);
 const foldersDisabled=locked||webBusy||folderPicker?.disabled;
 const hasFolders=!!folderPicker?.selected.length;
 useEffect(()=>{if(privateMode||!folderPicker||locked)setChoosingFolders(false);},[privateMode,folderPicker,locked]);
 React.useImperativeHandle(quoteRef,()=>({
  attachLibrary(selected){
    if(loading||busy||dictating)throw Error('Сейчас нельзя добавить файлы в этот запрос.');
    if(privateMode&&selected.some(f=>!privateCompatible(f)))throw Error('Выберите ' + PRIVATE_FILE_HINT + '.');
    const {images:photos,files:documents}=splitAttachments(selected,privateMode);
    if(team&&photos.length)throw Error('Для командной проверки выберите документы без фотографий.');
    setImages(current=>mergeAttachments(current,photos));
    setFiles(current=>mergeAttachments(current,documents));
  },
  hasDraft:()=>!!(loading||dictating||files.length||images.length||transcripts.length||artifactKind||selectedGuides.length),
  insert(text,file,page){
   if(loading||busy||dictating){reportError(Error('Дождитесь завершения текущего действия.'));return false;}
   if(file&&privateMode){reportError(Error('В приватный запрос можно добавить только локальный документ.'));return false;}
   if(file&&!files.some(item=>item.id===file.id)){
     setFiles(current=>mergeAttachments(current,[file]));
     setWordReport(false);
   }
   setInput(current=>quoteResult(current,text,file,page));
   requestAnimationFrame(()=>{messageField.current?.focus();});
   return true;
 }}));
 const contract=files.find(file=>file.id===contractId)||files[0];
 const teamBlocked=team&&(!contract||!!images.length||routing?.trusted_only||(!routing&&agent?.model?.startsWith('demo:')));
 const serverMask=privateMode&&!localOnly&&!!privacyConnection?.connection;
 const withoutFiles=privateMode&&files.length>0;
 const outputDraft=React.useMemo(()=>makeDeck?presentationTask(draft.trim(),profile):draft,[draft,makeDeck,profile]);
 const estimate=busy&&!enqueue?0:estimateTokens({draft:outputDraft,context,serverMask,withoutFiles,files:enqueue?[]:files,
  guides:enqueue||privateMode?[]:selectedGuides,
  photos:enqueue?0:images.length,contract:!enqueue&&team&&contract});
 useEffect(()=>{
  const controller=new AbortController();
  lifetime.current=controller;
  return ()=>{
   controller.abort();
   audioRun.current?.abort();
   clearRecordings();
   sendAfterVoice.current=false;
   recognition.current?.dispose();
   recognition.current=null;
  };
 },[clearRecordings]);
 function cancelDictation(){
  sendAfterVoice.current=false;
  if(!recognition.current)return;
  recognition.current.dispose();
  recognition.current=null;
  setVoice('idle');
  setPreview('');
 }
 useEffect(()=>{if(!allowTeam)setTeam(false);},[allowTeam]);
 useEffect(()=>{if(busy||privateMode||temporary)cancelDictation();},[busy,privateMode,temporary]);
 useEffect(()=>watchPromptWidth(messageField.current),[]);
 useLayoutEffect(()=>{
  const field=messageField.current;
  fitPromptHeight(field);
  if(dictating)field.scrollTop=field.scrollHeight;
 },[dictating,draft]);
 const addDocuments=useCallback(async selected=>{
  if(!selected.length)return;
  const signal=lifetime.current.signal;
  const errors=[],staged=[];
  try {
   if(team&&selected.some(isImageFile))throw Error('Для командной проверки прикрепите документы без фотографий.');
   const index=await libraryIndex(signal).catch(error=>{
    if(!privateMode||signal.aborted)throw error;
    return new Map(); // An offline lookup must never trigger an upload.
   });
   for(const [i,file] of selected.entries()){
    if(signal.aborted||privateMode!==privateAudio.current)return;
    setFileProgress('Проверяю файлы · '+(i+1)+' из '+selected.length);
    try {
     if(privateMode)validatePrivateFiles([file]);
     staged.push(await stageFile(file,index,signal));
    } catch(error){if(signal.aborted)return;errors.push(file.name+' — '+error.message);}
   }
   if(signal.aborted||privateMode!==privateAudio.current)return;
   const {images:photos,files:documents}=splitAttachments(staged,privateMode);
   if(photos.length)setImages(current=>mergeAttachments(current,photos));
   if(documents.length)setFiles(current=>mergeAttachments(current,documents));
   if(errors.length)reportError(Error(errors.join('\n')));
  }catch(error){if(!signal.aborted)reportError(error);}
  finally{if(!signal.aborted)setFileProgress('');}
 },[team,reportError,privateMode]);

 const addAttachments=useCallback(async (selected,audioOnly=false,retry=null)=>{
  if(!selected.length||busy||uploading.current)return;
  const queue=audioOnly?selected:selected.filter(isAudioFile);
  if(queue.length&&dictating){reportError(Error('Сначала завершите диктовку.'));return;}
  if(retry&&privateAudio.current&&retry.target!=='local')return;
  const signal=lifetime.current.signal;
  uploading.current=true;
  setLoading(true);
  const completed=new Set();
  try{
   if(!audioOnly)await addDocuments(selected.filter(file=>!isAudioFile(file)));
   if(!queue.length||signal.aborted||privateMode!==privateAudio.current)return;
   const controller=new AbortController();
   audioRun.current=controller;
   for(const file of queue)recordings.current.add(file);
   const recognize=recordingRecognizer(()=>privateMode||privateAudio.current,retry?.target);
   const errors=await transcribeQueue(queue,controller.signal,setAudioProgress,item=>{
    if(signal.aborted||privateMode!==privateAudio.current)return;
    completed.add(item.file);
    const id=retry?.id||crypto.randomUUID();
    setTranscripts(current=>retry
      ? current.map(row=>row.id===id?nextResult(row,item,id):row)
      : [...current,nextResult(null,item,id)]);
   },recognize);
   if(!signal.aborted&&errors.length&&completed.size<queue.length)reportError(Error(errors.join('\n')));
  }finally{
   for(const file of queue){
    if(!retry&&!completed.has(file)&&recordings.current.delete(file))releaseRecording(file);
   }
   uploading.current=false;
   audioRun.current=null;
   if(!signal.aborted){setLoading(false);setAudioProgress(null);}
  }
 },[busy,dictating,addDocuments,reportError,privateMode]);
 function removeAudio(row){
  if(recordings.current.delete(row.file))releaseRecording(row.file);
  setTranscripts(current=>current.filter(item=>item.id!==row.id));
 }
 function insertAudio(row){
  const addition=draftWithRecording(row);
  if(row.inserted){
   if(!input.includes(row.inserted)||input.indexOf(row.inserted)!==input.lastIndexOf(row.inserted)){
    reportError(Error('Текст в сообщении изменился. Скопируйте нужную часть из расшифровки вручную.'));
    return;
   }
   setInput(input.replace(row.inserted,()=>addition));
  }else{
   setInput(appendTranscript(input,addition));
  }
  setTranscripts(current=>current.map(item=>item.id===row.id?{...row,inserted:addition}:item));
  messageField.current?.focus();
 }
 function choose(event){
  const selected=Array.from(event.target.files||[]);
  event.target.value='';
  void addAttachments(selected,event.target===audioPicker.current);
 }
 const attachCurrent=useRef(addAttachments);
 useLayoutEffect(()=>{attachCurrent.current=addAttachments;},[addAttachments]);
 useEffect(()=>{
  const area=dropArea.current;
  const hasFiles=event=>Array.from(event.dataTransfer?.types||[]).includes('Files');
  const canDrop=!busy&&!loading;
  function reset(){
   dragDepth.current=0;
   setDragging(false);
  }
  function enter(event){
   if(!hasFiles(event))return;
   event.preventDefault();
   if(++dragDepth.current===1&&canDrop)setDragging(true);
  }
  function over(event){
   if(!hasFiles(event))return;
   event.preventDefault();
   event.dataTransfer.dropEffect=canDrop?'copy':'none';
  }
  function leave(){
   if(dragDepth.current&&--dragDepth.current===0)reset();
  }
  function drop(event){
   if(!hasFiles(event))return;
   event.preventDefault();
   reset();
   if(canDrop)void attachCurrent.current(Array.from(event.dataTransfer.files));
  }
  area.addEventListener('dragenter',enter);
  area.addEventListener('dragover',over);
  area.addEventListener('dragleave',leave);
  area.addEventListener('drop',drop);
  return ()=>{
   area.removeEventListener('dragenter',enter);
   area.removeEventListener('dragover',over);
   area.removeEventListener('dragleave',leave);
   area.removeEventListener('drop',drop);
  };
 },[dropArea,busy,loading]);
 function microphone(){
  if(recognition.current){
   recognition.current.stop();
   messageField.current?.focus({preventScroll:true});
   return;
  }
  const Recognition=window.SpeechRecognition||window.webkitSpeechRecognition;
  if(!Recognition){reportError(Error('Голосовой ввод недоступен в этом браузере. Откройте aiagent в Chrome с поддержкой распознавания речи.'));return;}
  try{
   recognition.current=createDictation(Recognition,{
    onState:state=>{setVoice(state);if(state==='idle')recognition.current=null;},
    onTranscript:(text,partial)=>{if(text)setInput(current=>appendDictation(current,text));setPreview(partial);},
    onSend:()=>{sendAfterVoice.current=true;},
    onError:reportError,
   });
   recognition.current.start();
   messageField.current?.focus({preventScroll:true});
  }catch(error){reportError(error);}
 }
 function sendWhileBusy(action){
  if(!action||!input.trim()||clarifying||stopping)return;
  if(input.trim().length>100000){reportError(Error('Разделите сообщение на части до 100 000 символов.'));return;}
  action(input.trim());
 }
 async function submit(e){
  e?.preventDefault();
  if(assistant.pending)return;
  if(audioPending&&!busy){setShowAudioHint(true);return;}
  if(busy){sendWhileBusy(enqueue);return;}
  if(dictating){recognition.current?.stop({send:true});return;}
  const query=slashQuery(input);
  if(query!==null&&!loading){showPrompts({query,replace:true});return;}
  if(budget.blocked||privateBlocked||webBusy||loading||!agent||teamBlocked||(!input.trim()&&!images.length&&!files.length))return;
  const teamPlan=team?{contract_file_id:contract.id,contract_agent:contractAgent||null,annex_agent:annexAgent||null}:null;
  const prompt=makeDeck?outputDraft:input.trim();
  if(prompt.length>100000){
   reportError(Error('В сообщении больше 100 000 символов. Скачайте расшифровку в TXT и прикрепите как документ или отправьте текст по частям.'));
   return;
  }
  const task=prompt||(reviewMode?defaultReviewTask:team?'Проверь договор и сверь приложения.':
    privateMode&&files.length&&files.every(isImageFile)?'Прочитай текст на прикреплённых фотографиях.':
    files.length?'Изучи прикреплённые документы.':'Опиши прикреплённые фотографии.');
  setProfile('auto');
  if(await send(task,{images,currentWeb:web,files,artifactKind,reviewMode,wordReport:!artifactKind&&files.length>0&&wordReport,
    team:teamPlan,selectedGuides:privateMode?[]:selectedGuides})===false){
    // The ordinary sender restores its task on cancellation before acceptance.
    // Keep only the user's original draft, and never replace newly typed text.
    if(makeDeck&&!privateMode)setInput(current=>current===task?input:current);
    return;
  }
  setFormat(null);setReviewChoice(null);setSelectedGuides([]);
  clearRecordings();
  if(!privateMode)setOrdinaryFiles([]);
  setTranscripts([]);setImages([]);setWordReport(null);setContractId('');setTeam(false);
 }
 // Submit from the render containing the final transcript, with the usual
 // budget, attachment and model checks. Never send from a stale speech callback.
 useLayoutEffect(()=>{
  if(voice!=='idle'||!sendAfterVoice.current)return;
  sendAfterVoice.current=false;
  if(busy||privateMode||temporary)return;
  if(!input.trim()&&!images.length&&!files.length){
   reportError(Error('Речь не распознана. Сообщение не отправлено.'));
   return;
  }
  void submit();
 },[voice]);
 return <div className="composer-wrap">{dragging&&!busy&&!loading&&<div className="chat-file-drop" role="status"><Upload size={24} aria-hidden="true"/>Перетащите файлы в диалог</div>}<form className={'composer floating-tile rounded-2xl'+(privateMode?' private-composer':'')+(enqueue?' queue-composer':'')} onSubmit={submit}>
  {(privateMode||policyEmpty)&&<div className="privacy-hint" role="status"><LockKeyhole size={15}/>
    {privateMode&&(requiredPrivacy ? <b>{localOnly?'Только локально':'Обезличивание'} · по политике</b> :
      <select className="privacy-mode" aria-label="Обработка запроса" disabled={locked} value={localOnly?'local':'masked'}
        onChange={e=>setLocal(e.target.value==='local')}>
        <option value="masked">Обезличивание</option><option value="local">Только локально</option>
      </select>)}
    {policyEmpty ? <span>{localOnly?'Нет доверенной модели на сервере aiagent. Внешние вызовы отключены.':'Нет разрешённых моделей. Обратитесь к администратору.'}</span>
      : localOnly ? <span>Маскировка в браузере · анализ на сервере aiagent</span>
      : requiredPrivacy && privacyConnection?.localModel ? <span>Для обязательного обезличивания нужна серверная модель. Обратитесь к администратору.</span>
      : privacyConnection?.connection
      ? <span>Обезличит исходный текст и восстановит данные · {privacyModel} · {privacyConnection.origin}
        {privacyConnection.origin.startsWith('http:') ? ' · HTTP без шифрования' : !privacyConnection.verifyTLS ? ' · проверка сертификата отключена' : ''}</span>
      : privacyModel ? <span>Обезличивание и восстановление · {privacyModel} на этом компьютере</span>
      : privacyModel===undefined ? 'Проверяю подключение…'
      : onSetupPrivacy ? <>Выберите модель обезличивания <button type="button" onClick={onSetupPrivacy}>Подключения → Модели</button></>
      : 'Попросите администратора выбрать модель для приватных процессов.'}
  </div>}
  {!enqueue&&!!files.length&&<div className="document-previews">
   {files.map(file=><span key={file.id}>
    {privateMode&&file.restored?<LockKeyhole size={17} aria-label="Из приватной истории" aria-hidden={false}/>:file.reused?<Files size={17} aria-label="Из библиотеки" aria-hidden={false}/>:isImageFile(file)?<ImagePlus size={17} aria-hidden="true"/>:<FileText size={17} aria-hidden="true"/>}
    {file.pending||privateMode?<span title={file.name}>{file.name}</span>:<a href={file.url} title={file.name}>{file.name}</a>}
    <button disabled={busy||loading} type="button" aria-label={'Убрать '+file.name} onClick={()=>{
      setFiles(current=>current.filter(f=>f.id!==file.id));
      if(initialFiles.some(f=>f.id===file.id))onRemoveInitial?.(file.id);
    }}><X size={14}/></button>
   </span>)}
   {!privateMode&&!artifactKind&&<label className="word-output"><input type="checkbox" checked={wordReport} disabled={locked}
     onChange={event=>{setWordReport(event.target.checked);if(event.target.checked)setProfile('auto');}}/>Ответ в Word</label>}
   {(canReview||(!draft.trim()&&(privateMode||(!artifactKind&&!team&&files.length===1&&hasSlides))))&&
    <div role="group" aria-label="Действия с документами" className="slide-actions">
     {canReview&&
       <button type="button" disabled={locked||dictating} aria-pressed={reviewMode}
        title={reviewMode?'Отключить рецензирование для этого запроса':'Подготовить копию с отслеживанием изменений'}
        onClick={()=>{
          setProfile('auto');
          setReviewChoice(!reviewMode);
          requestAnimationFrame(()=>messageField.current?.focus());
        }}>
         <FilePenLine size={15} aria-hidden="true"/>Правки в Word{reviewMode?' · Вкл':''}</button>}
     {!draft.trim()&&(privateMode ? [{label:hasSlides?'Переоформить PPTX':'Создать PPTX',Icon:Palette,
       task:hasSlides?'Переоформи презентацию в PPTX. Сохрани количество и порядок слайдов, выводы и ключевые показатели.':
         'Собери презентацию PowerPoint по вложениям. Выдели главные выводы и подтверждающие их цифры.'}] :
       slideActions).map(({label,Icon,task,editsOnly})=><button type="button" key={label} disabled={locked||dictating}
       title={task} onClick={()=>{
        setReviewChoice(null);
        if(editsOnly)setProfile('auto');
        if(!privateMode)setWordReport(null);
        setInput(task);
        requestAnimationFrame(()=>messageField.current?.focus());
       }}><Icon size={15} aria-hidden="true"/>{label}</button>)}
    </div>}
   <small className="muted text-xs" role="status">{privateMode?'Файлы':'Документы'} · {files.length}{files.some(f=>!f.pending)&&' · Из библиотеки '+files.filter(f=>!f.pending).length}{privateMode?(filesSaved?' · Зашифровано в истории · Закреплено для следующих вопросов':' · Закреплено для следующих вопросов. Большие документы читаем по частям.'):files.some(f=>f.pending)?' · Новые файлы загрузятся при отправке':''}</small>
   {privateMode&&files.length>1&&<button type="button" className="unpin-files" disabled={busy||loading}
     onClick={()=>setFiles([])}>Открепить все</button>}
  </div>}
  {!enqueue&&team&&<fieldset className="contract-team-settings m-0 px-3 py-2 grid gap-2 rounded-xl" disabled={busy||loading}>
   <legend>Командная проверка договора</legend>
   <label>Основной договор<select value={contract?.id||''} onChange={event=>setContractId(event.target.value)}>
    {!files.length&&<option value="">Прикрепите договор</option>}
    {files.map(file=><option key={file.id} value={file.id}>{file.name}</option>)}
   </select></label>
   {files.length>1&&<p className="muted text-sm m-0">Приложения · {files.filter(file=>file.id!==contract?.id).map(file=>file.name).join(', ')}</p>}
   {files.length===1&&<p className="muted text-sm m-0">Второй агент проверит приложения внутри договора. Отдельные файлы можно прикрепить рядом.</p>}
   <div className="contract-team-selectors grid gap-2">
    <label>Проверка договора<select value={contractAgent} onChange={event=>setContractAgent(event.target.value)}>
     <option value="">Встроенный специалист</option>
     {agents.map(item=><option key={item.name} value={item.name}>{item.display_name}</option>)}
    </select></label>
    <label>Сверка приложений<select value={annexAgent} onChange={event=>setAnnexAgent(event.target.value)}>
     <option value="">Встроенный специалист</option>
     {agents.map(item=><option key={item.name} value={item.name}>{item.display_name}</option>)}
    </select></label>
   </div>
   {images.length>0&&<p className="muted text-sm m-0">Уберите фотографии, чтобы запустить командную проверку.</p>}
   {routing?.trusted_only&&<p className="muted text-sm m-0">При выборе только доверенных моделей доступен один агент.</p>}
   {!routing&&agent?.model?.startsWith('demo:')&&<p className="muted text-sm m-0">Выберите рабочую модель в настройках диалога.</p>}
  </fieldset>}
  {!privateMode&&!enqueue&&!!images.length&&<>
   <div className="photo-count" role="status">Фото · {images.length}{images.some(f=>f.pending)&&' · Загрузка при отправке'}</div>
   <div className="photo-previews">{images.map(image=><div className="photo-preview" key={image.id}><PhotoPreview image={image}/><button type="button" disabled={busy||loading} aria-label={'Убрать '+image.name} onClick={()=>{
    setImages(current=>current.filter(file=>file.id!==image.id));
    if(initialFiles.some(f=>f.id===image.id))onRemoveInitial?.(image.id);
   }}><X size={14}/></button></div>)}</div>
  </>}
  {showAudioHint&&audioPending&&!enqueue&&<p role="status" className="recording-hint">Вставьте расшифровку в чат или уберите запись крестиком.</p>}
  {!enqueue&&!!transcripts.length&&<div className="recording-results">
   {transcripts.map(row=><AudioResult key={row.id} row={row} privateMode={privateMode} disabled={locked}
    remove={()=>removeAudio(row)} insert={()=>insertAudio(row)}
    retry={target=>addAttachments([row.file],true,{id:row.id,target})}
    select={selection=>setTranscripts(current=>current.map(item=>item.id===row.id?{...item,selection}:item))}/>)}
  </div>}
  {!busy&&slashQuery(input)!==null&&<button className="studio-link prompt-hint" type="button" onClick={()=>showPrompts({query:slashQuery(input),replace:true})}>Открыть промпты · Enter</button>}
  {!privateMode&&!locked&&!enqueue&&exchangeNotice&&exchange&&
   <button type="button" className="studio-link prompt-hint" onClick={exchange.open}>{exchangeNotice} · Настройки</button>}
  {offerGitWeb({input,selectedGuides,web,privateMode,temporary,busy:locked||webBusy||enqueue})&&
   <button type="button" className="studio-link prompt-hint" title="Включить веб-доступ в этом диалоге для чтения публичных репозиториев GitHub и GitLab"
     onClick={()=>{setWeb(true);messageField.current?.focus();}}><GitBranch size={15} aria-hidden="true"/>Включить веб для чтения Git</button>}
  {!privateMode&&!enqueue&&(artifactKind||activeAgent||web||team||hasFolders||assistant.pending||(!busy&&!!selectedGuides.length))&&<div className="composer-selections" role="group" aria-label="Выбрано для диалога">
   {artifactKind&&<button type="button" disabled={locked} onClick={()=>setFormat(null)} title="Убрать формат ответа"
     aria-label={'Убрать артефакт · '+ARTIFACT_NAMES[artifactKind]}><FormatIcon size={14}/>{ARTIFACT_NAMES[artifactKind]}<X size={13}/></button>}
   {assistant.pending?<span role="status">Подключаю агента…</span>:activeAgent&&<span className="composer-agent">
    <button type="button" disabled={locked||webBusy} title={activeAgent.display_name+' · Выбрать другого агента'}
      aria-label={'Сменить агента · '+activeAgent.display_name} onClick={assistant.browse}>
      <AtSign size={14}/><strong>{activeAgent.display_name}</strong>
    </button>
    <button type="button" disabled={locked||webBusy} title="Вернуться к обычному чату"
      aria-label="Отключить агента" onClick={()=>assistant.choose('')}><X size={14}/></button>
   </span>}
   {!busy&&!!selectedGuides.length&&<GuideChips api={api} guides={selectedGuides} disabled={locked}
     remove={name=>setSelectedGuides(current=>current.filter(g=>g.name!==name))}/>}
   {hasFolders&&<ChatFolderChips picker={folderPicker} disabled={foldersDisabled} open={()=>setChoosingFolders(true)}/>}
   {web&&<button type="button" disabled={locked||webBusy} aria-label="Выключить веб-поиск" onClick={()=>setWeb(false)}>
    <Globe size={14}/>Веб<X size={13}/></button>}
   {team&&!enqueue&&<button type="button" disabled={locked} aria-label="Выключить командную проверку" onClick={()=>setTeam(false)}>
    <UsersRound size={14}/>Команда<X size={13}/></button>}
  </div>}
  {offerProfile&&<PresentationProfile value={profile} choose={value=>{setReviewChoice(null);setProfile(value);}} disabled={locked}/>}
  {assistant.content}
  <textarea ref={messageField} aria-label="Сообщение агенту" aria-describedby={dictating?'dictation-status':undefined}
   value={draft} autoComplete={privateMode?'off':undefined} spellCheck={privateMode?false:undefined}
   readOnly={assistant.pending||clarifying||dictating||(privateMode&&busy)} {...assistant.editorProps}
   placeholder={reviewMode?"Что исправить в DOCX? Без задания проверю текст и исправлю ошибки.":enqueue?"Напишите следующий запрос…":privateMode?(files.length?"Задайте вопрос по вложениям…":"Приватный запрос · прикрепите документ или фото…"):
    activeAgent?"Напишите сообщение или выберите навык через $…":"Сообщение · @ агент · $ навык"} rows={1}
   onKeyDown={e=>{
    if(e.nativeEvent.isComposing||assistant.keyDown(e))return;
    if(e.key==='Escape'&&makeDeck){e.preventDefault();setProfile('auto');return;}
    if(e.key==='Enter'&&!e.shiftKey){e.preventDefault();submit();}
   }}/>
  {enqueue&&(input.trim()||clarifying)&&<div className="queue-actions">
   {clarifying?<span role="status">Уточнение ожидает следующего шага…</span>:<>
    <button type="submit" disabled={!input.trim()} title="Отправить после успешного ответа · Enter"><ListPlus size={16}/>В очередь</button>
    {clarify&&<button type="button" disabled={!input.trim()} onClick={()=>sendWhileBusy(clarify)}
      title="Дополнить текущую задачу на следующем шаге агента"><MessageSquarePlus size={15}/>Уточнить</button>}
   </>}
  </div>}
  <div className="composer-bottom"><div className="composer-tools"><input hidden ref={picker} type="file" accept={IMAGE_FILE_ACCEPT} multiple onChange={choose}/>
   <input hidden ref={audioPicker} type="file" accept={AUDIO_ACCEPT} multiple onChange={choose}/>
   <input hidden ref={filePicker} type="file" accept={privateMode?PRIVATE_FILE_ACCEPT:OFFICE_FILE_ACCEPT} multiple onChange={choose}/>
   <ComposerAttachments disabled={locked}>
     <button type="button" aria-label="Прикрепить документ" title={privateMode?`Документы, презентации, таблицы и PDF · до ${PRIVATE_FILE_LIMIT_MIB} МиБ`:`Документ, PDF или Markdown · до ${OFFICE_FILE_LIMIT_MIB} МиБ`}
       disabled={busy||loading} onClick={()=>{filePicker.current?.click();}}><Paperclip size={17}/><span>Документ или PDF<small>{privateMode?'Презентации, сканы · до '+PRIVATE_FILE_LIMIT_MIB+' МиБ':'Office, TXT, Markdown'}</small></span></button>
     <button type="button" disabled={busy||loading||dictating} onClick={()=>{showFiles();}}>
       <Files size={17}/>Из библиотеки</button>
     {!privateMode&&folderPicker&&<button type="button" disabled={foldersDisabled} aria-haspopup="dialog"
       onClick={()=>setChoosingFolders(true)}><FolderOpen size={17}/>Умная папка</button>}
     <button type="button" aria-label="Прикрепить фото" title={privateMode?'JPEG, PNG, WebP, HEIC или HEIF · до '+PRIVATE_FILE_LIMIT_MIB+' МиБ':'Прикрепить фотографии'}
       disabled={busy||loading||team} onClick={()=>{picker.current?.click();}}><ImagePlus size={17}/><span>Фотография{privateMode&&<small>Распознавание текста</small>}</span></button>
     <button type="button" aria-label="Аудиофайл" title={privateMode?'Только на устройстве · до 1 часа и 200 МиБ':'На устройстве до 1 часа и 200 МиБ, на сервере до 4 часов'}
       disabled={busy||loading||dictating} onClick={()=>{audioPicker.current?.click();}}>
       <FileAudio size={17}/><span>Аудиофайл<small>{privateMode?'Только на устройстве':'Речь в текст · русский'}</small></span>
     </button>
   </ComposerAttachments>
   <ComposerTools disabled={locked} privateMode={privateMode} allowTeam={allowTeam&&!artifactKind}
     chooseFormat={allowArtifacts&&!privateMode&&!team?kind=>{setFormat(kind);messageField.current?.focus();}:null}
     web={web} webBusy={webBusy} setWeb={setWeb} team={team} setTeam={setTeam}
     activeAgent={activeAgent?.display_name} openAgents={assistant.browse} openGuides={assistant.browseGuides}
     openPrompts={()=>showPrompts(slashQuery(input)===null?{}:{query:slashQuery(input),replace:true})}/>
   <button type="button" className={'composer-tool privacy-toggle'+(privateMode?' active':'')} aria-label="Приватный режим"
     title={requiredPrivacy?'Режим закреплён политикой':privateMode?'Выключить приватный режим':'Обезличить запрос и восстановить данные в ответе'} aria-pressed={privateMode}
     disabled={locked||requiredPrivacy} onClick={togglePrivacy}><LockKeyhole size={17}/><span>{localOnly?'Локально':'Приватно'}</span></button>
   {effort&&<ReasoningMenu control={effort} disabled={locked||dictating} onChange={setThinking} onSettings={onChooseModel}/>}
   {!privateMode&&<button type="button" className={'composer-tool voice-toggle'+(dictating?' recording':'')}
     title={dictating?'Остановить и оставить текст для правки':'Голосовой ввод. Браузер может использовать сервис распознавания речи.'}
     aria-label={dictating?'Остановить диктовку':'Голосовой ввод'} aria-pressed={dictating}
     disabled={busy||assistant.pending||loading||audioPending||voice==='stopping'||voice==='sending'} onClick={microphone}>
     {dictating?<Square size={14} fill="currentColor"/>:<Mic size={18}/>}
   </button>}
  </div><button type="button" className={'composer-model'+(routing?' is-auto':'')} title={routing ? routeTitle(routing) : agent?.model || 'Выбрать модель'} aria-label="Выбрать модель или агента"
    aria-haspopup="dialog" disabled={busy||assistant.pending||dictating} onClick={onChooseModel}>{routing?<RouteLabel policy={routing} switchedTo={switchedTo}/>:<span>{agent?.model || 'Модель'}</span>}<ChevronDown size={14}/></button>
   {busy?<button key="stop" type="button" className="send-button stop-button" aria-label={stopping?'Останавливаю запуск':'Остановить'}
      disabled={stopping} onClick={event=>{event.preventDefault();stop();}}><Square size={15} fill="currentColor"/></button>
    :<button key="send" type="submit" className="send-button" aria-label="Отправить" aria-busy={voice==='sending'}
      aria-describedby={dictating?'dictation-status':undefined}
      title={audioPending?'Вставьте расшифровку в сообщение или уберите запись':dictating?'Завершить диктовку и отправить · Enter':'Отправить · Enter'}
      disabled={assistant.pending||budget.blocked||privateBlocked||voice==='sending'||webBusy||loading||audioPending||teamBlocked||(!dictating&&!input.trim()&&!images.length&&!files.length)||!agent}>
      {voice==='sending'?<LoaderCircle size={20}/>:<ArrowUp size={21} strokeWidth={2.4}/>}
    </button>}
  </div>{dictating&&<div className="voice-live" data-state={voice} role="status" id="dictation-status">
    <span className="voice-wave" aria-hidden="true"><i/><i/><i/><i/></span>
    <strong>{dictationStatus[voice]}</strong>
    {voice==='listening'&&<span>Нажмите стрелку или Enter для отправки, квадрат — для правки.</span>}
  </div>}{audioProgress?<AudioProgress key={audioProgress.index} progress={audioProgress}
    onStop={reason=>audioRun.current?.abort(reason)}/>:loading&&<div role="status">{fileProgress||'Подготовка вложений…'}</div>}
 </form>
 {choosingFolders&&!privateMode&&folderPicker&&<ChatFolderPicker picker={folderPicker} disabled={foldersDisabled}
   close={()=>setChoosingFolders(false)} messageField={messageField}/>}
 <div className="composer-note">
  <TokenBudget budget={budget} estimate={estimate} withoutFiles={withoutFiles} calls={(team&&contract&&!enqueue)||serverMask?3:1} serverMask={serverMask}
    hasFiles={!enqueue&&!!(files.length||images.length)}/>
  <div>{privateMode
    ? files.some(f=>isImageFile(f)||/\.pdf$/i.test(f.name))
      ? 'Распознавание и обезличивание могут ошибаться. Сверьте имена и цифры с оригиналом.'
      : 'Модель не видит переписку. Автоматическая разметка может пропустить данные.'
    : web?'Веб включён · ссылки и текст страниц доступны агенту':'Проверяйте важные результаты. Агент может ошибаться.'}</div>
  {!dictating&&<span>Enter — {enqueue?'в очередь':'отправить'} · Shift + Enter — новая строка</span>}
 </div></div>
}
