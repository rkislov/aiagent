export const nativePermission = {permissions: ['nativeMessaging']};
export const supportsNativeReader = os => os === 'mac' || os === 'win';

export async function nativeReader(action, url) {
  try {
    return await chrome.runtime.sendNativeMessage('com.aiagent.kad_reader', {action, url});
  } catch {
    return {status: 'missing'};
  }
}
