const stages = {
  reading: 'Чтение записи',
  decoding: 'Декодирование аудио',
  model: 'Загрузка модели',
  speech: 'Распознавание речи',
  upload: 'Загрузка записи',
  preparing: 'Подготовка аудио',
  done: 'Расшифровка готова',
  cancelled: 'Распознавание остановлено',
  error: 'Ошибка распознавания',
};

const reasons = {
  invalid_audio: 'Запись пуста или повреждена.',
  too_long: 'Запись слишком длинная. Разделите её на части.',
  too_large: 'Размер файла превышает лимит.',
  no_speech: 'В записи не удалось распознать речь.',
  model_load: 'Не удалось загрузить модель распознавания.',
  decode: 'Не удалось прочитать аудиоданные. Попробуйте MP3 или WAV.',
  failed: 'Не удалось расшифровать запись.',
  network: 'Прервалась связь с сервером.',
  timeout: 'Истекло время ожидания ответа.',
  unsupported: 'Этот формат записи не поддерживается.',
  unavailable: 'Распознавание временно недоступно.',
  capacity: 'Недостаточно места для временной записи.',
  incomplete: 'Запись передана не полностью.',
  quality: 'Проверьте результат распознавания.',
  busy: 'Сервис занят. Повторите попытку позже.',
  cancelled: 'Распознавание остановлено.',
};

export function transcriptionFilters({audio, ...filters}) {
  if (!audio) return filters;
  return {...filters, agent:'transcription', skill:audio === 'all' ? '' : audio};
}

// Both the account journal and the restricted admin projection use the same fixed labels.
export function transcriptionEvent(row) {
  const stage = row.transcription_stage ?? row.output?.stage ?? row.stage;
  const code = row.transcription_code ?? row.output?.code;
  const location = row.skill === 'audio_local' ? 'На устройстве' : row.skill === 'audio_server' ? 'На сервере' : 'Аудио';
  const step = Object.hasOwn(stages, stage) ? stages[stage] : 'Транскрибация';
  const error = row.status === 'error' ? (Object.hasOwn(reasons, code) ? reasons[code] : reasons.failed) : '';
  return {label:location + ' · ' + step, error};
}
