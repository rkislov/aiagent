import test from 'node:test';
import assert from 'node:assert/strict';
import {audioQuality, needsReview, draftWithRecording, nextResult} from './audio-quality.js';

test('a transcription with only sound effects has no usable text',()=>{
  for (const text of ['','[Музыка]','(музыка)',' МУЗЫКА... ', '*Играет музыка*',
    '(шум)  [музыка]\n(тишина)', ' [MUSIC] ♪♫ ', '…', ' [неразборчиво] ']) {
    const result = audioQuality(text, 4);
    assert.equal(result.words,0,text);
    assert.equal(result.level,'empty',text);
  }
});

test('keep actual speech around non-speech labels and meaningful punctuation',()=>{
  const text='[Музыка]\nПроверьте (договор) от 12 мая. (аплодисменты)';
  assert.equal(audioQuality(text,8).words,5);
  assert.equal(audioQuality('Нам нужна музыка для ролика.',5).level,'ok');
  assert.equal(audioQuality('Да.',2).level,'ok');
  assert.equal(audioQuality('Да.',null).level,'ok');
});

test('flag sparse or looping output without failing short conversations',()=>{
  for (const text of ['Субтитры к видео '.repeat(5), 'а '.repeat(40), 'Тихо.']) {
    assert.equal(audioQuality(text,100).level,'warning');
  }
  assert.equal(audioQuality('Хорошо, хорошо. Увидимся в девять на вокзале.',12).level,'ok');
});

test('never insert a non-speech tag, and keep the last usable version if a retry fails',()=>{
  const base = {model:'base',text:'[музыка]',name:'one.wav',duration:30};
  let row = nextResult(null,base,'a');
  assert.equal(needsReview(row),true);
  assert.equal(draftWithRecording(row),'');
  assert.equal(row.versions.length,0);
  row = nextResult(row,{...base,model:'small',text:'Срок оплаты в четверг.'},'a');
  assert.equal(row.versions.length,1);
  assert.ok(draftWithRecording(row).includes('Срок оплаты'));
  row.inserted=draftWithRecording(row);
  assert.equal(needsReview(row),false);
  row = nextResult(row,{...base,text:'',expired:true,error:'Повторите загрузку'},'a');
  assert.equal(row.versions.length,1);
  assert.equal(row.expired,true);
  assert.equal(row.inserted,draftWithRecording(row));
  assert.equal(row.versions[0].model,'small');
});

test('retry without reattachment retains the File and requires confirmation to change versions',()=>{
  const file = new File(['mock'],'one.wav');
  const first = {model:'local',text:'Встреча в среду.',file};
  const previous = nextResult(null,first,'x');
  previous.inserted = draftWithRecording(previous);
  const updated = nextResult(previous,{...first,model:'small',text:'Встреча в пятницу.'},'x');
  assert.equal(updated.file,file);
  assert.equal(needsReview(updated),true);
  assert.equal(updated.versions.length,2);
  assert.equal(needsReview({...updated,selection:1}),false);
  assert.ok(draftWithRecording(updated).includes('пятницу'));
  assert.ok(updated.inserted.includes('среду'));
});
