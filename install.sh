#!/usr/bin/env bash
# Run from a trusted checkout. Do not pipe this script into a shell.
set -euo pipefail
umask 077
cd -P -- "$(dirname -- "$0")"
unset SUPERAGENT_HOME
export PYTHONNOUSERSITE=1
fail() { printf 'Ошибка. %s\n' "$*" >&2; exit 1; }
usage() {
    cat <<'HELP'
bash install.sh                     Установить и запустить локальный сервер на 127.0.0.1:8080
bash install.sh --port 8181         Выбрать другой локальный порт
bash install.sh --server            Установить службу Linux на 127.0.0.1:8081 из ~/aiagent
bash install.sh --server --domain ai.example.org
                                    Также разрешить имя в новом config.yaml (без настройки HTTPS)
bash install.sh --check             Проверить установленную среду и песочницу без запуска сервера
Подробности в docs/installation.md
HELP
}
mode=local
port=''
domain=''
while [[ $# -gt 0 ]]; do
    case "$1" in
        --help|-h) usage; exit 0 ;;
        --server|--check)
            [[ "$mode" == local ]] || fail 'Выберите один режим.'
            mode=${1#--} ;;
        --domain|--port)
            [[ $# -ge 2 && -n "$2" ]] || fail "Укажите значение $1."
            if [[ "$1" == --domain ]]; then domain=$2; else port=$2; fi
            shift ;;
        *) usage; fail "Неизвестный параметр $1" ;;
    esac
    shift
done
[[ -z "$port" || ( "$mode" == local && "$port" =~ ^[1-9][0-9]{0,4}$ && "$port" -ge 1024 && "$port" -le 65535 ) ]] ||
    fail 'Для локального запуска выберите порт от 1024 до 65535.'
[[ -z "$domain" || "$mode" == server ]] || fail '--domain используется с --server.'
[[ $EUID -ne 0 ]] || fail 'Запустите установщик от обычного пользователя без sudo.'
[[ -f pyproject.toml && -f superagent/web/static/app.js ]] || fail 'Нужен полный каталог aiagent.'
system=$(uname -s)
[[ "$system" == Darwin || "$system" == Linux ]] || fail 'Сервер поддерживает Linux и macOS.'
python=.venv/bin/python
if [[ "$mode" == server ]]; then
    [[ "$system" == Linux && "$PWD" == "$HOME/aiagent" ]] ||
        fail 'Для службы нужен Linux и каталог ~/aiagent.'
    unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
    unit="$unit_dir/aiagent.service"
    if [[ -e "$unit" || -L "$unit" ]]; then
        [[ ! -L "$unit" ]] && cmp -s deploy/aiagent-user.service "$unit" ||
            fail 'Обнаружена другая служба aiagent. Сверьте её с deploy/aiagent-user.service.'
    fi
    systemctl --user show-environment >/dev/null || fail 'Нужен сеанс пользователя с systemd. Войдите по SSH под своим логином.'
    if systemctl --user is-active --quiet aiagent.service; then
        fail 'Служба уже запущена. Для обновления сначала сделайте резервную копию и остановите её.'
    fi
    if command -v apt-get >/dev/null; then
        echo 'Устанавливаю системные пакеты, распознавание PDF и офисные конвертеры…'
        sudo apt-get update
        sudo apt-get install -y --no-install-recommends python3 python3-venv python3-dev build-essential \
            ca-certificates bubblewrap libseccomp2 poppler-utils tesseract-ocr tesseract-ocr-rus \
            tesseract-ocr-eng libreoffice-writer libreoffice-calc libreoffice-impress fonts-liberation
    fi
    port=8081
fi

if [[ "$mode" != check ]]; then
    if [[ ! -e .venv ]]; then
        "${PYTHON:-python3}" -c 'import sys; sys.exit(sys.version_info < (3, 11))' ||
            fail 'Установите Python 3.11+ или задайте PYTHON=/путь/к/python3.'
        "${PYTHON:-python3}" -m venv .venv || fail 'Проверьте наличие модуля venv и права на каталог.'
    fi
    [[ -x "$python" ]] || fail 'В .venv нет Python. Проверьте существующее окружение.'
    echo 'Устанавливаю зависимости aiagent в .venv…'
    "$python" -m pip install --disable-pip-version-check -q -e . ||
        fail 'Не удалось установить зависимости. Проверьте версию Python, сеть и вывод pip.'
    "$python" -m deploy.prepare_audio ||
        echo 'Распознавание аудиофайлов недоступно. Для повторной загрузки запустите .venv/bin/python -m deploy.prepare_audio' >&2
    if [[ "${AIAGENT_SERVER_TRANSCRIPTION:-1}" == 1 ]]; then
        echo 'Устанавливаю серверное распознавание аудио…'
        "$python" -m deploy.prepare_transcription ||
            echo 'Серверное распознавание недоступно. Повторите .venv/bin/python -m deploy.prepare_transcription' >&2
    fi
fi
[[ -x "$python" ]] || fail 'Сначала запустите bash install.sh.'
"$python" -m pip check
"$python" -m deploy.prepare "$mode" "$domain" "${port:-8080}"
if [[ "$mode" == check ]]; then
    echo 'Проверка установки пройдена.'
elif [[ "$mode" == server ]]; then
    mkdir -p "$unit_dir"
    if [[ ! -f "$unit" ]]; then install -m 0644 deploy/aiagent-user.service "$unit"; fi
    sudo loginctl enable-linger "$(id -un)"
    systemctl --user daemon-reload
    systemctl --user enable --now aiagent.service
    "$python" -m deploy.prepare health "$domain" "$port" ||
        fail 'Проверьте журнал командой journalctl --user -u aiagent -n 50.'
    echo 'Служба готова на http://127.0.0.1:8081. Подключите HTTPS-прокси по инструкции в docs/installation.md.'
else
    echo "Откройте http://localhost:${port:-8080} в браузере после запуска. Для остановки нажмите Ctrl+C."
    exec "$python" -m superagent serve --port "${port:-8080}"
fi
