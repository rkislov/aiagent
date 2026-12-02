const {setTimeout: delay} = require('node:timers/promises');

const CODE_LIMIT = 60_000;

function serverOrigin(value) {
    const url = new URL(value.trim());
    const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
    if ((url.protocol !== 'https:' && !(url.protocol === 'http:' && loopback))
            || url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
        throw new Error('Укажите HTTPS-адрес сервера без пути или HTTP-адрес localhost.');
    }
    return url.origin;
}

function parseProposal(text) {
    const fenced = /^\s*```(?:json)?[ \t]*\r?\n([\s\S]*?)\r?\n```\s*$/i.exec(text);
    try {
        const proposal = JSON.parse(fenced ? fenced[1] : text);
        if (typeof proposal?.summary === 'string'
                && (proposal.replacement === null || (typeof proposal.replacement === 'string'
                    && proposal.replacement.length <= CODE_LIMIT && !proposal.replacement.includes('\0')))) {
            return proposal;
        }
    } catch {
        return null;
    }
    return null;
}

function replacementText(replacement, eol) {
    return replacement.replace(/\r\n|\r|\n/g, eol);
}

function matchesSnapshot(document, snapshot) {
    return !document.isClosed && document.uri.toString() === snapshot.uri
        && document.version === snapshot.version && document.getText() === snapshot.text;
}

function createClient({origin, token}, fetchImpl = fetch) {
    const base = serverOrigin(origin) + '/api/v1/vscode';

    async function request(path, body, signal) {
        const timeout = AbortSignal.timeout(15_000);
        let response;
        try {
            response = await fetchImpl(base + path, {
                method: body === undefined ? 'GET' : 'POST',
                headers: {Authorization: 'Bearer ' + token, 'Content-Type': 'application/json'},
                redirect: 'error',
                body: body === undefined ? undefined : JSON.stringify(body),
                signal: signal ? AbortSignal.any([signal, timeout]) : timeout,
            });
        } catch (error) {
            if (signal?.aborted) throw error;
            throw new Error('Сервер aiagent недоступен. Проверьте адрес и подключение.');
        }
        if (response.status === 401 || response.status === 403) {
            throw new Error('Подключите действующий токен VS Code из профиля aiagent.');
        }
        const value = await response.json().catch(() => null);
        if (!response.ok || value === null) {
            throw new Error(typeof value?.detail === 'string' ? value.detail : 'Ошибка API aiagent (HTTP ' + response.status + ').');
        }
        return value;
    }

    return {
        async agents() {
            const result = await request('/agents');
            if (!Array.isArray(result.agents)) throw new Error('Сервер вернул неверный список агентов.');
            return result.agents;
        },
        async run(payload, signal, report) {
            signal.throwIfAborted();
            const {run_id: id} = await request('/runs', payload);
            if (!/^[a-f0-9]{32}$/.test(id)) throw new Error('Сервер не вернул идентификатор запроса.');
            const path = '/runs/' + id;
            let answer;
            let receiving = false;
            try {
                while (true) {
                    signal.throwIfAborted();
                    const batch = await request(path, undefined, signal);
                    for (const event of batch.events) {
                        if (event.type === 'error') throw new Error(event.error || 'Ошибка при выполнении запроса.');
                        if (event.type === 'delta' && !receiving) {
                            receiving = true;
                            report('Получаю ответ…');
                        }
                        if (event.type === 'done') answer = event.content;
                    }
                    if (batch.done) break;
                    await delay(400, undefined, {signal});
                }
            } catch (error) {
                void request(path + '/cancel', {}).catch(() => {});
                throw error;
            }
            if (typeof answer !== 'string' || !answer.trim()) throw new Error('Агент не вернул ответ.');
            return answer;
        },
    };
}

module.exports = {CODE_LIMIT, createClient, matchesSnapshot, parseProposal, replacementText, serverOrigin};
