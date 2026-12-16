export const OFFICE_FILE_LIMIT_MIB = 200;
export const OFFICE_FILE_ACCEPT = '.doc,.docx,.dot,.dotx,.rtf,.xls,.xlsx,.xlsb,.xlt,.xltx,.ppt,.pptx,.pps,.ppsx,.pot,.potx,.odt,.ott,.fodt,.ods,.ots,.fods,.odp,.otp,.fodp,.csv,.tsv,.txt,.pdf';
export const IMAGE_FILE_ACCEPT = '.heic,.heif,.jpeg,.jpg,.png,.webp';
export const WORKSPACE_FILE_ACCEPT = OFFICE_FILE_ACCEPT + ',' + IMAGE_FILE_ACCEPT;

const workspaceExtensions = new Set(WORKSPACE_FILE_ACCEPT.split(','));
const imageExtensions = new Set(IMAGE_FILE_ACCEPT.split(','));

export function isImageFile(file) {
  const extension = file.extension || file.name.match(/\.([^.]+)$/)?.[1];
  return !!extension && imageExtensions.has('.' + extension.toLowerCase());
}

export const imagePreviewUrl = file => file.generated ? '/api/images/'+encodeURIComponent(file.id) : '/api/files/' + encodeURIComponent(file.id) + '/preview';

export function validateOfficeFile(file) {
  if (!file?.size || !workspaceExtensions.has(file.name.match(/\.[^.]+$/)?.[0].toLowerCase())) {
    throw new Error('Выберите непустой офисный, текстовый файл, PDF или изображение HEIC, HEIF, JPEG, PNG или WebP.');
  }
  if (file.size > OFFICE_FILE_LIMIT_MIB * 1024 * 1024) {
    throw new Error(`Файл больше ${OFFICE_FILE_LIMIT_MIB} МиБ. Разделите документ или уменьшите размер вложенных изображений.`);
  }
}

export async function uploadOfficeFile(file, signal) {
  validateOfficeFile(file);
  const response = await fetch('/api/files', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/octet-stream',
      'X-Office-Filename': encodeURIComponent(file.name),
    },
    body: file,
    signal,
  });
  if (response.ok) return response.json();
  const data = await response.json().catch(() => null);
  if (typeof data?.detail === 'string') throw new Error(data.detail);
  if (response.status === 413) throw new Error('Сервер отклонил размер файла. Выберите файл меньшего размера.');
  throw new Error(`Не удалось загрузить файл (HTTP ${response.status}).`);
}
