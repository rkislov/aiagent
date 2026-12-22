import test from 'node:test';
import assert from 'node:assert/strict';
import {DOMParser} from '@xmldom/xmldom';
import {parseDiagram,layout,drawio,mermaid} from './diagram-format.js';
import {detectArtifacts} from './artifact-content.js';
import {artifactIndex} from './artifact-library.js';

const nodes=[{id:'a',label:'Портал',type:'client'},{id:'b',label:'API'}];
const link={from:'a',to:'b',label:'Создать',evidence:'app.py · create'};
const raw=JSON.stringify({title:'Заявки',nodes,edges:[link]});
const fenced=lang=>'\x60\x60\x60'+lang+'\n'+raw+'\n\x60\x60\x60';

test('recognizes diagram data and keeps private messages out of the server library',()=>{
  for(const lang of ['diagram','json','']) {
    assert.deepEqual(detectArtifacts(fenced(lang)),[{kind:'diagram',title:'Заявки',content:raw}]);
  }
  assert.equal(detectArtifacts(fenced('json').replace('"b"','null'))[0].kind,'code');
  const message={role:'assistant',messageId:7,text:fenced('diagram')};
  assert.equal(artifactIndex([message],[]).items.length,1);
  assert.equal(artifactIndex([{...message,private:true}],[]).items.length,0);
  assert.equal(artifactIndex([{...message,loading:true}],[]).items.length,0);
});

test('rejects invalid endpoints, unsupported shapes, duplicates and excessive geometry',()=>{
  for(const bad of [{nodes:[]},{nodes:[nodes[0],nodes[0]]},{edges:[{...link,to:'c'}]},
    {edges:[{...link,from:'b'}]},{edges:Array(81).fill(link)},
    {nodes:Array.from({length:41},(_,i)=>({id:'i'+i,label:'x'}))},
    ...[{type:'constructor'},{id:'a" bad'},{x:-1,y:0},{x:0},{label:'a'.repeat(61)}]
      .map(p=>({nodes:[{...nodes[0],...p},nodes[1]]}))]){
    assert.throws(()=>parseDiagram(JSON.stringify({nodes,edges:[link],...bad})));
  }
});

test('cycles terminate, saved coordinates survive, reset is deterministic',()=>{
  const graph=parseDiagram(JSON.stringify({nodes,edges:[link,{from:'b',to:'a'}]}));
  const result=layout(graph);
  assert.ok(result.nodes[1].y>result.nodes[0].y);
  const moved=structuredClone(result);
  moved.nodes[1].x=110;
  assert.deepEqual(layout(parseDiagram(JSON.stringify(moved))),moved);
  assert.deepEqual(layout(moved,true),result);
  assert.equal(result.edges[0].evidence,link.evidence);
});

test('export labels remain text, including XML and Mermaid syntax',()=>{
  const graph=layout(parseDiagram(raw));
  graph.nodes[0].label=graph.edges[0].label='"><img src="u"/> & %%{init}%% |';
  const xml=new DOMParser().parseFromString(drawio(graph),'application/xml');
  assert.equal(xml.getElementsByTagName('img').length,0);
  assert.equal(xml.getElementsByTagName('mxCell')[2].getAttribute('value'),graph.nodes[0].label);
  assert.equal(xml.getElementsByTagName('mxCell')[4].getAttribute('source'),'n-a');
  assert.doesNotMatch(mermaid(graph),/<img|%%/);
});
