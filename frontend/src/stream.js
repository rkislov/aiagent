export async function readEvents(response, update) {
 if(!response.headers.get('content-type')?.includes('text/event-stream'))throw Error('Сервер вернул неожиданный ответ. Обновите страницу и повторите запрос.');
 const reader=response.body.getReader(),decoder=new TextDecoder();let buffer='',finished=false;
 function frames(final=false){
  if(final&&buffer.trim())buffer+='\n\n';
  let match;while((match=/\r?\n\r?\n/.exec(buffer))){
   const frame=buffer.slice(0,match.index);buffer=buffer.slice(match.index+match[0].length);
   const data=frame.split(/\r?\n/).filter(line=>line.startsWith('data:')).map(line=>line.slice(5).replace(/^ /,'')).join('\n');
   if(data){const event=JSON.parse(data);if(event.type==='done'||event.type==='error')finished=true;update(event);}
  }
 }
 try{while(true){const {done,value}=await reader.read();if(done){buffer+=decoder.decode();frames(true);break;}buffer+=decoder.decode(value,{stream:true});frames();}}
 finally{reader.releaseLock();}
 if(!finished)throw Error('Поток ответа прерван. Откройте диалог из истории или повторите запрос.');
}

function wait(ms,signal){
 return new Promise((resolve,reject)=>{
  const timer=setTimeout(()=>{signal.removeEventListener('abort',abort);resolve()},ms);
  function abort(){clearTimeout(timer);signal.removeEventListener('abort',abort);reject(new DOMException('Stopped','AbortError'))}
  signal.addEventListener('abort',abort,{once:true});
  if(signal.aborted)abort();
 });
}

// Retry only non-destructive reads. A network failure must never resubmit a chat turn.
export async function readPollingEvents(runId,update,signal,{after=null,onReconnect=()=>{}}={}){
 let terminal=false,failures=0,gap=false;
 while(!signal.aborted){
  let data;
  try{
   const url='/api/chat/runs/'+runId+(after===null?'':'?after='+after);
   const response=await fetch(url,{signal,cache:'no-store'});
   if(!response.ok){
    if(response.status===429||response.status>=500)throw Error('Соединение прервано');
    const error=Error('Не удалось получить ответ агента. Откройте диалог из истории.');
    error.status=response.status;throw error;
   }
   data=await response.json();
  }catch(error){
   if(signal.aborted||after===null||error.status)throw error;
   if(++failures>9)throw Error('Связь с сервером потеряна. Откройте диалог после подключения, чтобы проверить результат.');
   onReconnect(true);
   await wait(Math.min(8000,500*2**(failures-1)),signal);
   continue;
  }
  if(failures){failures=0;onReconnect(false);}
  if(after!==null)after=data.cursor??null;
  if(data.gap)gap=true;
  for(const event of data.events){
   if(['done','error','cancelled'].includes(event.type))terminal=true;
   update(event);
  }
  if(data.done){if(!terminal)throw Error('Запуск завершился без ответа. Проверьте историю диалога.');return gap;}
  await wait(300,signal);
 }
 throw new DOMException('Stopped','AbortError');
}
