export function appendDictation(text, speech) {
  const phrase = speech.trim();
  if (!phrase) return text;
  const separator = !text || /\s$/.test(text) || /^[,.;:!?…]/.test(phrase) ? '' : ' ';
  return text + separator + phrase;
}

const errors = {
  'not-allowed': 'Разрешите сайту доступ к микрофону.',
  'service-not-allowed': 'Браузер заблокировал сервис распознавания речи.',
  'audio-capture': 'Браузер не смог открыть микрофон. Проверьте устройство.',
  'no-speech': 'Речь не распознана. Включите микрофон и попробуйте ещё раз.',
  network: 'Сервис распознавания речи недоступен. Проверьте подключение к интернету.',
  'language-not-supported': 'Этот браузер не поддерживает распознавание русской речи.',
};

export function createDictation(Recognition, {onState, onTranscript, onError}) {
  const recognition = new Recognition();
  recognition.lang = 'ru-RU';
  recognition.continuous = true;
  recognition.interimResults = true;
  let state = 'idle';
  let finalized = 0;
  let preview = '';

  function changeState(next) {
    state = next;
    onState(next);
  }

  function detach() {
    recognition.onaudiostart = recognition.onresult = recognition.onerror = recognition.onend = null;
  }

  function finish(keepPreview) {
    detach();
    onTranscript(keepPreview ? preview : '', '');
    changeState('idle');
  }

  recognition.onaudiostart = () => {
    if (state === 'starting') changeState('listening');
  };
  recognition.onresult = ({results}) => {
    if (state === 'starting') changeState('listening');
    let completed = '';
    preview = '';
    for (let index = finalized; index < results.length; index += 1) {
      const {isFinal, 0: {transcript}} = results[index];
      if (isFinal) {
        completed = appendDictation(completed, transcript);
        finalized = index + 1;
      } else {
        preview = appendDictation(preview, transcript);
      }
    }
    onTranscript(completed, preview);
  };
  recognition.onerror = ({error}) => {
    finish(false);
    if (error !== 'aborted') onError(new Error(errors[error] || 'Не удалось распознать речь.'));
  };
  recognition.onend = () => finish(true);

  return {
    start() {
      changeState('starting');
      try { recognition.start(); }
      catch (error) {
        finish(false);
        onError(error);
      }
    },
    stop() {
      if (state === 'idle' || state === 'stopping') return;
      changeState('stopping');
      try { recognition.stop(); }
      catch { finish(true); }
    },
    dispose() {
      detach();
      if (state !== 'idle') recognition.abort();
      state = 'idle';
    },
  };
}
