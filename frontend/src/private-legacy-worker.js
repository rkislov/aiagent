import {LegacyError,legacyText} from './private-legacy.js';

self.onmessage=async ({data:{format,bytes}})=>{
  try {self.postMessage(await legacyText(format,bytes));}
  catch (error) {
    self.postMessage({error:'legacy',detail:error instanceof LegacyError ? error.message : undefined});
  }
};
