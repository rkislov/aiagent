import test from 'node:test';
import assert from 'node:assert/strict';
import {privateChat, validatePrivateFiles} from './private-chat.js';

function setup(entities = []) {
  const calls = [], steps = [];
  const local = {name: 'mask:8b', details: {format: 'gguf'}};
  const args = {
    task: 'Ответ для ivan@example.org', files: [], model: 'openai:test',
    run: {controller: new AbortController()}, stage: label => steps.push(label),
    async request(address, path, options) {
      assert.equal(options.local, true);
      assert.equal(address, 'http://127.0.0.1:11434');
      if (path === '/api/tags') return {models: [local]};
      if (path === '/api/show') return local;
      assert.equal(path, '/api/chat');
      assert.equal(options.body.model, local.name);
      return {done: true, message: {content: JSON.stringify({entities})}};
    },
    async api(path, options) {
      if (path === '/privacy/model') return {localAddress: 'http://127.0.0.1:11434', localModel: local.name};
      calls.push({path, ...JSON.parse(options.body)});
      return {run_id: 'job'};
    },
    async poll(id, event) {
      assert.equal(id, 'job');
      event({type: 'done', content: calls[0].message});
    },
  };
  return {args, calls, steps};
}

test('masks private chat and files before the only outgoing POST, restores locally', async () => {
  const {args, calls, steps} = setup();
  args.files = [new File(['Иванов Иван Иванович, ИНН 1234567890, СТО АА-78.'], 'secret.txt')];
  const result = await privateChat(args);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].path, '/privacy/runs');
  assert.equal(calls[0].model, 'openai:test');
  assert.doesNotMatch(JSON.stringify(calls), /secret|ivan@|Иванов|1234567890|АА-78/);
  assert.match(result.text, /ivan@example.org/);
  assert.match(result.text, /Иванов Иван Иванович, ИНН 1234567890, СТО АА-78/);
  assert.deepEqual([...new Set(steps.map(label => label[0]))], ['1','2','3']);
});
test('text alone works and local detections are restored', async () => {
  const {args, calls} = setup([{kind:'PRIVATE', value:'Пример'}]);
  args.task = 'Расскажи о Пример';
  assert.match((await privateChat(args)).text, /Расскажи о Пример/);
  assert.doesNotMatch(calls[0].message, /Пример|Документ/);
});
test('missing connection, local model errors or imprecise annotations never start analysis', async () => {
  for (const reason of ['missing','network','unknown']) {
    const {args, calls} = setup([{kind:'PERSON', value:'Чужое имя'}]);
    if (reason === 'missing') args.api = async () => ({localModel:null});
    if (reason === 'network') args.request = async () => {throw Error('offline');};
    await assert.rejects(privateChat(args), /не выбрана|offline|сопоставить/);
    assert.deepEqual(calls, []);
  }
});
test('invalid file types and server references cannot pass as local attachments', () => {
  for (const file of [new File(['text'], '1.pdf'), {id:'upload',name:'file.txt'}, undefined])
    assert.throws(() => validatePrivateFiles([file]), /TXT/);
});
test('stop while redacting or waiting for the run ID prevents further processing', async () => {
  const {args, calls} = setup();
  args.stage = label => {if(label.startsWith('1/3')) args.run.controller.abort();};
  await assert.rejects(privateChat(args), {name:'AbortError'});
  assert.equal(calls.length, 0);
  const next = setup();
  const api = next.args.api;
  next.args.api = async (path, opts) => {
    if (path === '/privacy/runs') next.args.run.controller.abort();
    return api(path, opts);
  };
  await assert.rejects(privateChat(next.args), {name:'AbortError'});
  assert.deepEqual(next.calls.map(call=>call.path), ['/privacy/runs','/chat/runs/job/cancel']);
});
test('unknown tokens do not get replaced with arbitrary private values', async () => {
  const {args} = setup();
  args.poll = async (_, event) => event({type:'done', content:'[[AIA-111111111111-EMAIL-5]]'});
  await assert.rejects(privateChat(args), /неизвестную метку/);
});

test('a changed redaction endpoint requires a new send before any document is read', async () => {
  const {args, calls} = setup();
  args.connection = {localAddress:'http://127.0.0.1:1234', localModel:'other'};
  args.onConnectionChange = value => {args.connection = value;};
  args.request = () => assert.fail('Unexpected local request');
  await assert.rejects(privateChat(args), /изменились/);
  assert.equal(args.connection.localModel, 'mask:8b');
  assert.deepEqual(calls, []);
});

test('trusted API receives only residual text, analysis gets masked text and browser restores it', async () => {
  const {args, calls} = setup();
  const provider = {model:'redactor', connection:'a'.repeat(64), origin:'https://corp.example'};
  const api = args.api, blocks = [];
  args.connection = provider;
  args.request = () => assert.fail('Unexpected Ollama access');
  args.files = [new File(['Проект Маяк'], 'secret-filename.txt')];
  args.api = async (path, opts) => {
    if (path === '/privacy/model') return provider;
    if (path !== '/privacy/redact') return api(path, opts);
    const block = JSON.parse(opts.body);
    assert.deepEqual(Object.keys(block), ['connection','text']);
    assert.equal(block.connection, provider.connection);
    assert.equal(opts.signal, args.run.controller.signal);
    blocks.push(block.text);
    return {entities: block.text.includes('Маяк') ? [{kind:'PRIVATE',value:'Маяк'}] : []};
  };
  const result = await privateChat(args);
  assert.deepEqual(blocks.map(text=>text.trim()),['Ответ для','Проект Маяк']);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].model,'openai:test');
  assert.doesNotMatch(calls[0].message,/ivan@|Маяк|secret-filename/);
  assert.match(result.text,/Проект Маяк/);
  assert.match(result.text,/ivan@example.org/);
});

test('mask contact details, postal addresses and authority documents before model annotation', async () => {
  const {args, calls} = setup();
  const source = [
    'Иванов Иван Иванович действует на основании доверенности № 456 от 01.02.2025.',
    '100123, г. Город,\nул. Примерная, д.12',
    'ул. Примерная, д. 12, Город, Россия, 100123',
    'КПП 123456789', 'р/с 12345678901234567890', 'Контакт test@some-host.example',
    'Остальной текст договора.',
  ].join('\n');
  args.files = [new File([source], 'document.txt')];
  const request = args.request, blocks = [];
  args.request = async (addr, path, options) => {
    if (path === '/api/chat') blocks.push(options.body.messages.at(-1).content);
    return request(addr, path, options);
  };
  const result = await privateChat(args);
  for (const text of [blocks.join('\n'), calls[0].message]) {
    assert.doesNotMatch(text, /Иванов|456 от|100123|Примерная|123456789|@/);
    assert.match(text, /Остальной текст договора/);
  }
  assert.ok(result.text.endsWith(source));
});

test('server endpoint changes and redactor failures stop before analysis', async () => {
  const {args} = setup();
  args.connection = {connection:'old',model:'redactor'};
  args.onConnectionChange = value => {args.connection = value;};
  const calls = [];
  args.api = async path => {
    if (path === '/privacy/model') return {connection:'new',model:'redactor'};
    calls.push(path);
    throw Error('private API offline');
  };
  await assert.rejects(privateChat(args), /изменились/);
  assert.deepEqual(calls, []);
  await assert.rejects(privateChat(args), /private API offline/);
  assert.deepEqual(calls, ['/privacy/redact']);
});

test('temporary mode masks prior turns, current request and document without starting a saved run', async () => {
  const {args,calls}=setup();
  let outgoing;
  const result=await privateChat({...args,
    context:'Вопрос\nОбратитесь по адресу first@example.org\nОтвет\nПонял',
    files:[new File(['Контакт second@example.org'], 'personal.txt')],
    analyze:async message=>{outgoing=message;return message;},
  });
  assert.equal(calls.length,0);
  assert.doesNotMatch(outgoing,/example\.org|personal\.txt/);
  for(const name of ['first','second','ivan'])assert.ok(result.text.includes(name+'@example.org'));
});

test('auto routing receives the masked request alone and returns the selected model', async () => {
  const {args,calls}=setup();
  const routing={priority:'cost',trusted_only:true};
  const receipt={...routing,model:'secure:analysis'};
  const api=args.api;
  args.api=async(path,options)=>{
    const result=await api(path,options);
    return path==='/privacy/runs'?{...result,routing:receipt}:result;
  };
  const result=await privateChat({...args,model:'demo:office',routing});
  assert.equal(calls.length,1);
  assert.deepEqual(calls[0].routing,routing);
  assert.equal(calls[0].path,'/privacy/runs');
  assert.doesNotMatch(JSON.stringify(calls),/ivan@example/);
  assert.match(result.text,/ivan@example/);
  assert.deepEqual(result.routing,receipt);
});

test('failover of masked analysis updates the receipt without repeating redaction or resubmitting text',async()=>{
  const {args,calls}=setup();
  const routing={priority:'speed',trusted_only:true,failover:true};
  const first={...routing,model:'secure:one',fallback_count:1,switches:[]};
  const last={...first,model:'secure:two',fallback_count:0,
    switches:[{from:first.model,to:'secure:two',reason:'Ошибка связи'}]};
  const api=args.api;
  const observed=[];
  args.api=async(path,options)=>{
    const data=await api(path,options);
    return path==='/privacy/runs'?{...data,routing:first}:data;
  };
  args.poll=async(id,event)=>{
    event({type:'model_switch',routing:last});
    event({type:'snapshot',routing:first});
    event({type:'done',content:calls[0].message});
  };
  const result=await privateChat({...args,routing,onRoute:receipt=>observed.push(receipt.model)});
  assert.equal(calls.length,1);
  assert.deepEqual(calls[0].routing,routing);
  assert.doesNotMatch(JSON.stringify(calls),/ivan@example/);
  assert.match(result.text,/ivan@example/);
  assert.deepEqual(result.routing,last);
  assert.deepEqual(observed,[first.model,last.model]);
});

test('a final routing receipt alone can announce the switch in masked chat',async()=>{
  const {args,calls}=setup();
  const receipt={model:'secure:second',switches:[{from:'secure:first',to:'secure:second',reason:'Сбой'}]};
  args.poll=async(id,event)=>event({type:'done',content:calls[0].message,routing:receipt});
  const result=await privateChat({...args,routing:{priority:'balanced',trusted_only:true,failover:true}});
  assert.deepEqual(result.routing,receipt);
  assert.equal(calls.length,1);
});

test('local-only mode keeps redaction in browser and binds the analysis to the project', async () => {
  const {args, calls} = setup();
  const projectId = 'a'.repeat(32);
  args.request = () => assert.fail('Unexpected connection to the redactor');
  const result = await privateChat({...args, localOnly:true, model:'office:qwen3:8b', projectId});
  assert.equal(calls.length, 1);
  assert.equal(calls[0].path, '/privacy/runs');
  assert.equal(calls[0].project_id, projectId);
  assert.equal(calls[0].local_only, true);
  assert.doesNotMatch(calls[0].message, /ivan@/);
  assert.match(result.text, /ivan@example.org/);
});
