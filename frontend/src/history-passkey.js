import {startAuthentication} from '@simplewebauthn/browser';

const unsupported = 'Этот браузер или ключ не поддерживает шифрование истории через Passkey (PRF). Используйте парольную фразу.';

export async function historyKey(api, owner, salt, credentialId, authenticate=startAuthentication) {
  const action = credentialId ? 'unlock' : 'enable';
  const post = (step, data) => api('/passkeys/history/'+step,{
    method:'POST', cache:'no-store', redirect:'error', body:JSON.stringify({action,...data}),
  });
  const options = await post('options');
  const allowCredentials = options.allowCredentials?.filter(key=>!credentialId || key.id===credentialId);
  if (!allowCredentials?.length) throw Error('Ключ истории недоступен. Войдите по фразе и подключите ключ заново.');
  let proof;
  try {
    proof = await authenticate({optionsJSON:{...options,allowCredentials,userVerification:'required',
      extensions:{prf:{eval:{first:salt}}}}});
  } catch (error) {
    if (['NotAllowedError','AbortError'].includes(error.name)) throw Error('Проверка отменена или истекло время ожидания. Повторите попытку или введите фразу.');
    throw Error(unsupported);
  }
  const first = proof.clientExtensionResults?.prf?.results?.first;
  if (!first || first.byteLength!==32) throw Error(unsupported);
  const bytes = ArrayBuffer.isView(first)
    ? new Uint8Array(first.buffer,first.byteOffset,first.byteLength) : new Uint8Array(first);
  try {
    // Whitelist the assertion fields. Client extension results must stay on the device.
    const {id,rawId,type,response} = proof;
    if (!allowCredentials.some(c=>c.id===rawId) || id!==rawId) throw Error('Выберите ключ этой истории.');
    const {clientDataJSON,authenticatorData,signature,userHandle} = response;
    const verified = await post('verify',{credential:{id,rawId,type,response:{
      clientDataJSON,authenticatorData,signature,userHandle,
    }}});
    if (!verified.user || owner!=='user-'+verified.user) throw Error('Учётная запись изменилась. Обновите страницу.');
    const key = await crypto.subtle.importKey('raw',bytes,'AES-GCM',false,[credentialId?'unwrapKey':'wrapKey']);
    return {id,key};
  } finally {
    bytes.fill(0);
  }
}
