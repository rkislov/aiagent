import React from 'react';
import {wordReviewGroups} from '../../superagent/web/static/word-preflight.mjs';

export default function WordReview({review}) {
  return <div className="word-preflight">
    <strong className="word-preflight-file">{review.name}</strong>
    {wordReviewGroups(review).map(group => group.checks.length > 0 && <details
      className="word-preflight-group" key={group.status} open={group.status === 'invalid' ? true : undefined}>
      <summary>{group.title} · {group.checks.length}</summary>
      <ol>
        {group.checks.map(check => {
          const edit = review.edits[check.number - 1];
          return <li key={check.number}>
            <details className="word-preflight-edit" open={check.reason ? true : undefined}>
              <summary>Правка №{check.number}{typeof edit?.path === 'string' && edit.path && ' · ' + edit.path}</summary>
              {check.reason && <p className="word-preflight-issue">{check.reason}</p>}
              {check.matched_old && <p>Исходный фрагмент уточнён по документу.</p>}
              {typeof (check.matched_old ?? edit?.old) === 'string' && <p><del>{check.matched_old ?? edit.old}</del></p>}
              {typeof edit?.new === 'string' && edit.new && <p><ins>{edit.new}</ins></p>}
              {typeof edit?.comment === 'string' && edit.comment && <p>{edit.comment}</p>}
            </details>
          </li>;
        })}
      </ol>
    </details>)}
  </div>;
}
