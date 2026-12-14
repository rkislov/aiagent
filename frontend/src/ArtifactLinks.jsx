import React from 'react';
import {Download} from 'lucide-react';
import {artifactUrl} from './chat-artifacts';

export default function ArtifactLinks({output, files}) {
  const artifacts = (files || [output?.file]).filter(artifactUrl);
  if (!artifacts.length) return null;
  return <div className="artifact-result" aria-label={files ? 'Подготовленные файлы' : undefined}>
    {files && <strong>Подготовленные файлы</strong>}
    {artifacts.map(file => {
      const url = artifactUrl(file);
      return <React.Fragment key={file.id}>
        {!files && file.extension === 'png' && <img src={url} alt="Сгенерированное изображение"/>}
        <a className="button secondary max-w-full" href={url} download={file.name}>
          <Download size={16} className="shrink-0"/>Скачать {file.name}
        </a>
        {['docx', 'xlsx', 'pptx'].includes(file.extension) &&
          <a className="button secondary" href={'/api/files/' + file.id + '/pdf'} download>Скачать в PDF</a>}
      </React.Fragment>;
    })}
  </div>;
}
