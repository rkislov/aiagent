import test from 'node:test';
import assert from 'node:assert/strict';
import {offerGitWeb} from './git-repository.js';
import {activityPhase, activityText, currentSite, phaseLabel} from './chat-activity.js';

const guide = {name:'starter:git-repository'};
const draft = {input:'Посмотри https://github.com/company/project',selectedGuides:[]};

test('the composer offers web access for explicit repository links and the selected Git guide',()=>{
  for (const input of [
    draft.input, '[Проект](https://gitlab.com/group/subgroup/name/-/blob/main/README.md)',
    'Изучи «https://GitHub.com/demo-org/repo.git»', 'https://github.com/user/repo/tree/develop',
  ]) assert.equal(offerGitWeb({...draft,input}),true,input);
  assert.equal(offerGitWeb({input:'',selectedGuides:[guide]}),true);
  for (const input of [
    'Проверь Git и GitHub', 'github.com/user/project', 'https://github.com/user',
    'http://gitlab.com/org/repo', 'https://gitlab.com.fake.org/group/repo',
    'https://github.com@other.org/org/repo', 'https://other.org/?link=https://github.com/user/project',
  ]) assert.equal(offerGitWeb({input,selectedGuides:[{name:'git-repository'}]}),false,input);
});

test('the suggestion disappears for an active web connection, private and temporary chats and pending sends',()=>{
  for (const flag of ['web','privateMode','temporary','busy']) {
    assert.equal(offerGitWeb({...draft,selectedGuides:[guide],[flag]:true}),false,flag);
  }
});

test('the Git indicator names the action without showing code, ref or URL parameters',()=>{
  const tool={type:'skill_start',skill:'git_repository',input:{
    url:'https://gitlab.com/group/private?key=hidden',ref:'hidden',path:'hidden',
  }};
  const phase=activityPhase(tool);
  assert.equal(phaseLabel(phase),'Читаю Git-репозиторий');
  assert.equal(currentSite(tool),'gitlab.com');
  for (const [action,pattern] of Object.entries({
    overview:/репозиторий/,tree:/структуру/,file:/файл/,commits:/коммитов/,diff:/изменения/,
  })) {
    tool.input.action=action;
    const text=activityText({active:true,tool},phase);
    assert.match(text,pattern);
    assert.doesNotMatch(text,/hidden|private/);
  }
  assert.equal(activityText({active:true,tool,reconnecting:true},phase),'Восстанавливаю связь');
  tool.input.action='constructor';
  assert.equal(activityText({active:true,tool},phase),phaseLabel(phase));
});
