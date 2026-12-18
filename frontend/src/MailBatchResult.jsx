import React from 'react';
import {ChevronDown, TriangleAlert} from 'lucide-react';
import {SkillIcon} from './SkillActivity';
import {mailCoverage,mailSources} from './mail-batch';

export default React.memo(function MailBatchResult({message}) {
  const {skill,output}=message;
  const {title,warning,counts}=mailCoverage(output);
  return <details className="mail-batch-result">
    <summary>
      <SkillIcon skill={skill}/>
      <strong>{mailSources[skill]}</strong>
      <span>{title}</span>
      {warning&&<span className="mail-warning"><TriangleAlert size={14} aria-hidden="true"/>{warning}</span>}
      <ChevronDown size={14} aria-hidden="true"/>
    </summary>
    <dl>{counts.map(([label,count])=><div key={label}><dt>{label}</dt><dd>{count}</dd></div>)}</dl>
    {typeof output.notice==='string' && output.notice && <p>{output.notice}</p>}
    {typeof output.report==='string' && output.report && <div className="mail-batch-report" tabIndex={0} role="region"
      aria-label="Сводка по письмам">{output.report}</div>}
  </details>;
});
