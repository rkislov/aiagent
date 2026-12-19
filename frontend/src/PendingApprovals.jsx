import React, {useEffect, useState} from 'react';
import {Check, ShieldCheck} from 'lucide-react';
import ApprovalDetails, {approvalTitle, ExchangeScopeDetails} from './ApprovalDetails';
import {exchangeAccounts, exchangeSelection} from './exchange-tools';
import WordReview from './WordReview';
import GarantChrome from './GarantChrome';
import {approvals, useBackgroundRows} from './background-poll';
import {wordApprovalLabel} from '../../superagent/web/static/word-preflight.mjs';

function ExchangeApproval({row, busy, decide}) {
  const accounts = exchangeAccounts(row.exchange_scope);
  const [selected, setSelected] = useState(() => new Set(exchangeSelection(accounts)));
  const tools = exchangeSelection(accounts, selected);

  function toggle(name) {
    setSelected(current => {
      const next = new Set(current);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }

  return <article className="pending-approval exchange-approval">
    <strong>{approvalTitle(row)}</strong>
    <ExchangeScopeDetails row={row} accounts={accounts} selected={tools} toggle={toggle} busy={busy}/>
    <div className="button-row">
      <button type="button" className="button primary" disabled={busy || !tools.length}
        onClick={() => decide(row.id, {approved:true, exchange_tools:tools})}><Check size={15}/>Разрешить выбранное</button>
      <button type="button" className="button secondary" disabled={busy}
        onClick={() => decide(row.id, {approved:false})}>Отклонить</button>
      {!tools.length && <span role="status" className="muted">Выберите хотя бы одно действие</span>}
    </div>
  </article>;
}

export default function PendingApprovals({api, revision, onDecision, reportError}) {
  const [rows, setRows, refresh] = useBackgroundRows(api, approvals);
  const [submitting, setSubmitting] = useState('');

  useEffect(refresh, [refresh, revision]);

  async function decide(id, decision) {
    setSubmitting(id);
    try {
      await api('/confirmations/' + id, {method: 'POST', body: JSON.stringify(decision)});
      setRows(current => current.filter(row => row.id !== id));
      onDecision(id, decision.approved, false, decision.repair ?? false);
    } catch (error) {
      reportError(error);
    } finally {
      setSubmitting('');
    }
  }

  if (!rows.length) return null;
  return <section className="pending-approvals" aria-label="Ожидающие подтверждения">
    <div className="approval-title" role="status"><ShieldCheck size={18}/>Требуется ваше подтверждение{rows.length > 1 ? ' · ' + rows.length : ''}</div>
    {rows.map(row => row.skill === 'exchange_access'
      ? <ExchangeApproval key={row.id} row={row} busy={!!submitting} decide={decide}/>
      : <article key={row.id} className="pending-approval">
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
        {!row.garant_browser && <button className="button primary" disabled={!!submitting} onClick={() => decide(row.id, {approved:true, repair:false})}><Check size={15}/>{row.word_review ? wordApprovalLabel(row.word_review) : 'Разрешить действие'}</button>}
        {row.word_review?.checks.some(check => check.status === 'invalid') && <button className="button secondary" disabled={!!submitting} onClick={() => decide(row.id, {approved:false, repair:true})}>Вернуть агенту на исправление</button>}
        <button className="button secondary" disabled={!!submitting} onClick={() => decide(row.id, {approved:false, repair:false})}>Отклонить</button>
      </div>
    </article>)}
  </section>;
}
