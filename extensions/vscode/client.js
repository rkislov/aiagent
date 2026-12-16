const {setTimeout: delay} = require('node:timers/promises');

const CODE_LIMIT = 60_000;
const PROJECT_FILE_LIMIT = 12;

function serverOrigin(value) {
    const url = new URL(value.trim());
    const loopback = ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname);
    if ((url.protocol !== 'https:' && !(url.protocol === 'http:' && loopback))
            || url.username || url.password || url.pathname !== '/' || url.search || url.hash) {
        throw new Error('Укажите HTTPS-адрес сервера без пути или HTTP-адрес localhost.');
    }
    return url.origin;
}

function parseAnswer(text) {
    const fenced = /^\s*```(?:json)?[ \t]*\r?\n([\s\S]*?)\r?\n```\s*$/i.exec(text);
    try {
        return JSON.parse(fenced ? fenced[1] : text);
    } catch {
        return null;
    }
}

function isReplacement(text) {
    return typeof text === 'string' && text.length <= CODE_LIMIT && !text.includes('\0');
}

function parseProposal(text) {
    const proposal = parseAnswer(text);
    return typeof proposal?.summary === 'string'
        && (proposal.replacement === null || isReplacement(proposal.replacement)) ? proposal : null;
}

function parseProjectProposal(text, fileIds) {
    const proposal = parseAnswer(text);
    if (typeof proposal?.summary !== 'string' || !Array.isArray(proposal.changes)
            || proposal.changes.length > fileIds.length) return null;
    const available = new Set(fileIds);
    let total = 0;
    for (const change of proposal.changes) {
        if (!available.delete(change?.id) || !isReplacement(change?.replacement)) return null;
        total += change.replacement.length;
    }
    return total <= CODE_LIMIT ? proposal : null;
}

function replacementText(replacement, eol) {
    return replacement.replace(/\r\n|\r|\n/g, eol);
}

function matchesSnapshot(document, snapshot) {
    return !document.isClosed && document.uri.toString() === snapshot.uri
        && document.version === snapshot.version && document.getText() === snapshot.text;
}

function createClient({origin, token}, fetchImpl = fetch) {
    const server = serverOrigin(origin);
    const base = server + '/api/v1/vscode';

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
        async createDraft(payload) {
            const {draft_id: id} = await request('/drafts', payload);
            if (typeof id !== 'string' || !/^[a-f0-9]{32}$/.test(id)) {
                throw new Error('Сервер не вернул корректный идентификатор черновика.');
            }
            return server + '/#draft=' + id;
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

module.exports = {
    CODE_LIMIT, PROJECT_FILE_LIMIT, createClient, matchesSnapshot, parseProjectProposal, parseProposal,
    replacementText, serverOrigin,
};
