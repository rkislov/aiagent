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

export function createDictation(Recognition, {onState, onTranscript, onError, onSend}) {
  const recognition = new Recognition();
  recognition.lang = 'ru-RU';
  recognition.continuous = true;
  recognition.interimResults = true;
  let state = 'idle';
  let finalized = 0;
  let preview = '';
  let stopTimer;

  function changeState(next) {
    state = next;
    onState(next);
  }

  function detach(abort = false) {
    clearTimeout(stopTimer);
    recognition.onaudiostart = recognition.onresult = recognition.onerror = recognition.onend = null;
    if (abort && state !== 'idle') {
      try { recognition.abort(); } catch { /* already stopped */ }
    }
  }

  function finish(success, abort = false) {
    if (state === 'idle') return;
    const sending = state === 'sending';
    detach(abort);
    onTranscript(success || sending ? preview : '', '');
    if (success && sending) onSend?.();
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
    const sending = state === 'sending';
    finish(false);
    if (error !== 'aborted' || sending) {
      const message = errors[error] || 'Не удалось распознать речь.';
      onError(new Error(sending ? message+' Сообщение не отправлено. Проверьте текст.' : message));
    }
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
    stop({send = false} = {}) {
      if (state === 'idle' || state === 'sending') return;
      if (state === 'stopping') {
        if (send) changeState('sending');
        return;
      }
      changeState(send ? 'sending' : 'stopping');
      // Some browsers omit the end event. Release capture and use the visible draft.
      stopTimer = setTimeout(() => finish(true, true), 2500);
      try { recognition.stop(); }
      catch {
        if (state === 'idle') return;
        finish(false, true);
        onError(new Error('Не удалось завершить диктовку. Проверьте текст перед отправкой.'));
      }
    },
    dispose() {
      detach(true);
      state = 'idle';
    },
  };
}
