import {deriveKey} from './private-history-store.js';
import {readExamples} from './ner-model.js';

const encoder=new TextEncoder();
const random=n=>crypto.getRandomValues(new Uint8Array(n));
const from64=value=>Uint8Array.from(atob(value),c=>c.charCodeAt(0));
function to64(bytes){
  let s='';
  for(let i=0;i<bytes.length;i+=16384)s+=String.fromCharCode(...bytes.subarray(i,i+16384));
  return btoa(s);
}
function params(owner,revision,iv){
  const additionalData=encoder.encode(JSON.stringify(['aiagent-ner',1,owner,revision]));
  return {name:'AES-GCM',iv,additionalData};
}
export async function createVault(password){
  if(password.trim().length<12)throw Error('Для набора нужна отдельная фраза не короче 12 символов.');
  const salt=random(16);
  return {key:await deriveKey(password,salt),salt:to64(salt)};
}
export async function sealVault({key,salt},{owner,revision:previous},rows,index){
  const revision=crypto.randomUUID().replaceAll('-','');
  const iv=random(12);
  const bytes=encoder.encode(JSON.stringify({version:1,rows,index}));
  try{
    if(bytes.length+16>16*1024*1024)throw Error('Набор превышает 16 МиБ. Сохраните проверенные примеры в JSONL и уменьшите набор.');
    const data=await crypto.subtle.encrypt(params(owner,revision,iv),key,bytes);
    return {owner,salt,previous,revision,iv:to64(iv),ciphertext:to64(new Uint8Array(data))};
  }finally{bytes.fill(0);}
}
export async function openVault(password,{salt,owner,revision,iv,ciphertext}){
  let bytes;
  try{
    const key=await deriveKey(password,from64(salt));
    bytes=new Uint8Array(await crypto.subtle.decrypt(params(owner,revision,from64(iv)),key,from64(ciphertext)));
    const data=JSON.parse(new TextDecoder('utf-8',{fatal:true}).decode(bytes));
    if(data.version!==1 || !Array.isArray(data.rows) || !Number.isSafeInteger(data.index) ||
       data.index<0 || data.index>=Math.max(1,data.rows.length))throw Error();
    const rows=data.rows.map(({name,part,source,reviewed,text,test,entities})=>{
      if(typeof name!=='string'|| !Number.isSafeInteger(part) || part<1 || typeof source!=='string' ||
          !/^\d+-(train|check)$/.test(source) || typeof reviewed!=='boolean')throw Error();
      const [row]=readExamples(JSON.stringify({text,test,entities}));
      return {...row,name,part,source,reviewed};
    });
    return {session:{key,salt},rows,index:data.index};
  }catch{throw Error('Не удалось открыть набор. Проверьте парольную фразу и целостность данных.');}
  finally{bytes?.fill(0);}
}
