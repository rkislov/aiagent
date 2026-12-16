import assert from 'node:assert/strict';
import test from 'node:test';
import {ARTIFACT_MAX,detectArtifacts,numeric,parseChart,parseTable,safeCSV,slidePages,stripOuterFence,tableRows} from './artifact-content.js';

const sample = 'Город | Доход, ₽\n:-- | --:\nМосква | 9\nКазань | 101';
const chart = {title:'План',type:'bar',labels:['Янв','Фев'],values:[20,-5]};
const fence = (lang,text) => '```'+lang+'\n'+text+'\n```';

test('extracts artifacts in source order, preserving whitespace and ignoring nested tables in source blocks',()=>{
  const text = [
    'Сводка', sample, '', fence('python','  '+sample), fence('html','<p>Да</p>'),
    fence('chart',JSON.stringify(chart)),fence('slides','# Слайд 1\n---\n# Слайд 2'),
    '~~~md\n# Решение\n~~~',fence('table',sample),'```csv\nfirst,second\n',
  ].join('\r\n');
  const results=detectArtifacts(text);
  assert.deepEqual(results.map(x=>x.kind),['table','code','html','chart','presentation','markdown','table']);
  assert.equal(results[0].content,sample);
  assert.equal(results[1].content,'  '+sample);
  assert.equal(results[3].title,'План');
  assert.equal(results[4].title,'Слайд 1');
  assert.equal(results[5].title,'Решение');
  assert.deepEqual(detectArtifacts(fence('md','a'.repeat(ARTIFACT_MAX+1))),[]);
  assert.deepEqual(detectArtifacts('Простое сообщение'),[]);
});

test('strip only complete outer fences around a single answer',()=>{
  const html='<p>Тест!</p>';
  assert.equal(stripOuterFence(' '+fence('html',html)+'\n'),html);
  assert.equal(stripOuterFence(fence('code','  with indent\n')),'  with indent\n');
  const two=fence('html',html)+'\n'+fence('chart','{}');
  assert.equal(stripOuterFence(two),two);
  assert.equal(stripOuterFence('    def test():'),'    def test():');
  assert.equal(stripOuterFence('~~~\n'+two+'\n~~~'),two);
});

test('slide boundaries skip embedded code and empty slides',()=>{
  const code=fence('yaml','---\nkey: v');
  assert.deepEqual(slidePages('---\n# Title\r\n---\n---\n# Code\n'+code+'\n---'),['# Title','# Code\n'+code]);
  assert.throws(()=>slidePages('---'));
});

test('tables support Markdown escapes and quoted or multi-line CSV, and retain empty TSV cells',()=>{
  assert.deepEqual(parseTable('| A | B |\n| :-- | ---: |\n| X \\| Y | 0 |'),
    {header:['A','B'],rows:[['X | Y','0']]});
  assert.deepEqual(parseTable('\ufeff"Name; range",Count\r\n"One, ""two""\nthree",10'),
    {header:['Name; range','Count'],rows:[['One, "two"\nthree','10']]});
  assert.deepEqual(parseTable('A;B\nТест;10,2').rows,[['Тест','10,2']]);
  assert.deepEqual(parseTable('A\tB\nX\t').rows,[['X','']]);
  assert.throws(()=>parseTable('x,y\none'),/ячеек/);
  assert.throws(()=>parseTable('x,y\none,"two'),/кавычка/);
  assert.throws(()=>parseTable('x,y\n'+'one,two\n'.repeat(2001)),/2 000/);
});

test('search and sorting handle Russian labels and numbers without mutating originals',()=>{
  const {rows}=parseTable(sample);
  assert.deepEqual(tableRows(rows,' каЗа ',null),[['Казань','101']]);
  assert.deepEqual(tableRows(rows,'',{column:1,dir:-1}),[['Казань','101'],['Москва','9']]);
  assert.equal(rows[0][0],'Москва');
  assert.equal(numeric('**-10\u202f321,50 ₽**'),-10321.5);
  assert.equal(numeric('+9.2%'),9.2);
  assert.equal(numeric('1 2'),null);
  assert.equal(numeric(''),null);
});

test('CSV export quotes delimiters and formula-like fields, including invisible prefixes',()=>{
  const values=['=2+2','+SUM(A1)','-test','@x','\t=calc','\u200b＝1','x";=1','-0,5'];
  const output=safeCSV([['A','B','C','D','E','F','G','H'],values]);
  assert.ok(output.startsWith('\ufeff'));
  assert.deepEqual(parseTable(output).rows[0],values.map((v,i)=>i<6?"'"+v:v));
});

test('chart validates the series and rejects invalid points without losing editable source',()=>{
  assert.deepEqual(parseChart(JSON.stringify(chart)),chart);
  assert.equal(detectArtifacts(fence('json',JSON.stringify(chart)))[0].kind,'chart');
  assert.equal(detectArtifacts(fence('json','{"a":1}'))[0].kind,'code');
  assert.equal(detectArtifacts(fence('chart','{'))[0].kind,'chart');
  for(const invalid of [{type:'pie'},{type:'unknown'},{labels:['A']},{values:[null,3]},{labels:['A',{}]},
    {title:[]},{labels:Array(101).fill('X'),values:Array(101).fill(1)}]) {
    assert.throws(()=>parseChart(JSON.stringify({...chart,...invalid})));
  }
});
