import React, {useEffect, useState} from 'react';
import {Check, ShieldCheck} from 'lucide-react';
import ApprovalDetails, {approvalTitle} from './ApprovalDetails';
import WordReview from './WordReview';
import GarantChrome from './GarantChrome';
import {wordApprovalLabel} from '../../superagent/web/static/word-preflight.mjs';

export default function PendingApprovals({api, revision, onDecision, reportError}) {
  const [rows, setRows] = useState([]);
  const [submitting, setSubmitting] = useState('');

  useEffect(() => {
    const controller = new AbortController();
    let timer;
    async function load() {
      try {
        const approvals = await api('/confirmations', {signal: controller.signal, cache: 'no-store'});
        if (!controller.signal.aborted) setRows(approvals);
      } catch {
        // An interrupted background request can be retried on the next refresh.
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(load, 2000);
      }
    }
    load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [api, revision]);

  async function decide(id, approved, repair = false) {
    setSubmitting(id);
    try {
      await api('/confirmations/' + id, {method: 'POST', body: JSON.stringify({approved, repair})});
      setRows(current => current.filter(row => row.id !== id));
      onDecision(id, approved, false, repair);
    } catch (error) {
      reportError(error);
    } finally {
      setSubmitting('');
    }
  }

  if (!rows.length) return null;
  return <section className="pending-approvals" aria-label="Ожидающие подтверждения">
    <div className="approval-title" role="status"><ShieldCheck size={18}/>Требуется ваше подтверждение{rows.length > 1 ? ' · ' + rows.length : ''}</div>
    {rows.map(row => <article key={row.id} className="pending-approval">
      <strong>{approvalTitle(row)}</strong>
      {row.word_review ? <WordReview review={row.word_review}/> : <ApprovalDetails row={row}/>}
      {row.garant_browser && <GarantChrome api={api} request={row.garant_browser}
        label={row.garant_browser.action === 'search' ? 'Найти в ГАРАНТе через Chrome' : 'Прочитать в ГАРАНТе через Chrome'}
        onResult={async result => {
          await api('/confirmations/' + row.id + '/garant', {method: 'POST', body: JSON.stringify(result)});
          setRows(current => current.filter(item => item.id !== row.id));
          onDecision(row.id, true);
        }}/>}
      <div className="button-row">
        {!row.garant_browser && <button className="button primary" disabled={!!submitting} onClick={() => decide(row.id, true)}><Check size={15}/>{row.word_review ? wordApprovalLabel(row.word_review) : 'Разрешить действие'}</button>}
        {row.word_review?.checks.some(check => check.status === 'invalid') && <button className="button secondary" disabled={!!submitting} onClick={() => decide(row.id, false, true)}>Вернуть агенту на исправление</button>}
        <button className="button secondary" disabled={!!submitting} onClick={() => decide(row.id, false)}>Отклонить</button>
      </div>
    </article>)}
  </section>;
}
