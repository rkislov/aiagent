import React from 'react';
import {SkillIcon,skillLabel} from './SkillActivity';
import {wordReviewResult} from './word-review-result';

export default React.memo(function WordReviewResult({message}) {
  const {title,note,count,skipped,unchanged}=wordReviewResult(message);
  const label=message.tool_title || skillLabel('office_redline');
  return <section className="word-review-result" aria-label={label}>
    <div className="word-review-summary">
      <SkillIcon skill="office_redline" active={message.status==='running'}/>
      <strong>{label}</strong>
      <span>{count || title}</span>
    </div>
    {count&&<p>{title}</p>}
    {note&&<p>{note}</p>}
    {skipped?.length>0&&<details open>
      <summary>Пропущено · {skipped.length}</summary>
      <ul>{skipped.map(issue=><li key={issue.number}>
        <b>Правка №{issue.number}</b> · {issue.reason}
      </li>)}</ul>
    </details>}
    {unchanged?.length>0&&<details>
      <summary>Без изменений · {unchanged.length}</summary>
      <p>Исходный и предложенный текст совпадают в правках № {unchanged.join(', ')}.</p>
    </details>}
  </section>;
});
