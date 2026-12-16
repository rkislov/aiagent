const mib = 1024 ** 2;
const decimal = new Intl.NumberFormat('ru-RU', {maximumFractionDigits: 1});

export function audioSize(bytes) {
  return bytes >= mib ? decimal.format(bytes / mib) + ' МиБ' : decimal.format(bytes / 1024) + ' КиБ';
}

export function audioDuration(seconds) {
  const rounded = Math.ceil(seconds);
  if (rounded < 60) return rounded + ' с';
  if (rounded < 3600) return Math.floor(rounded / 60) + ' мин' + (rounded % 60 ? ' ' + rounded % 60 + ' с' : '');
  return Math.floor(rounded / 3600) + ' ч' + (rounded % 3600 >= 60 ? ' ' + Math.floor(rounded / 60) % 60 + ' мин' : '');
}

// A phase's elapsed time excludes earlier phases such as decoding and model preparation.
export function transferStats(loaded, size, seconds, cached = 0) {
  const bytes = Math.min(loaded, size);
  const speed = seconds >= 0.3 && bytes > cached ? (bytes - cached) / seconds : null;
  return {
    percent: Math.floor(100 * bytes / size), loaded: bytes, size, cached, speed,
    eta: speed && size > bytes ? (size - bytes) / speed : null,
  };
}

export function speechStats(processed, duration, seconds) {
  const ratio = processed / duration;
  if (!Number.isFinite(ratio) || ratio < 0) return {};
  return {
    percent: Math.min(100, Math.floor(100 * ratio)),
    eta: ratio > 0 && ratio < 1 && seconds > 0 ? seconds * (1 - ratio) / ratio : null,
  };
}
