import React from 'react';
import {PanelRightOpen, Download, FileText, FileSpreadsheet, Presentation, Image} from 'lucide-react';
import {OFFICE_FILE_ACCEPT} from './officeUpload';
import {artifactUrl} from './chat-artifacts';

const previewExtensions = new Set(OFFICE_FILE_ACCEPT.split(','));

export default function ArtifactLinks({output, files, onPreview}) {
  const artifacts = (files || [output?.file]).filter(artifactUrl);
  if (!artifacts.length) return null;
  return <div className="artifact-result" aria-label={files ? 'Подготовленные файлы' : undefined}>
    {artifacts.length > 1 && <strong>Подготовленные файлы</strong>}
    {artifacts.map(file => {
      const url = artifactUrl(file);
      const Icon = file.extension === 'png' ? Image : file.extension === 'xlsx' ? FileSpreadsheet :
        file.extension === 'pptx' ? Presentation : FileText;
      return <React.Fragment key={file.id}>
        {file.extension === 'png' && <img src={url} alt="Сгенерированное изображение"/>}
        <div className="artifact-card">
          {onPreview&&previewExtensions.has('.'+file.extension)&&
            <button type="button" className="result-open" title="Открыть рядом с чатом" aria-label={'Посмотреть '+file.name}
              onClick={()=>onPreview({file})}><PanelRightOpen size={16}/><span>Просмотр</span></button>}
          <a className="artifact-file" href={url} download={file.name} aria-label={'Скачать ' + file.name} title={file.name}>
            <Icon size={20} aria-hidden="true"/>
            <span>{file.name}<small>Скачать файл</small></span>
            <Download size={16} aria-hidden="true"/>
          </a>
          {['docx', 'xlsx', 'pptx'].includes(file.extension) &&
            <a className="artifact-pdf" href={'/api/files/' + file.id + '/pdf'} download
              title="Скачать в PDF" aria-label={'Скачать в PDF · ' + file.name}>PDF</a>}
        </div>
      </React.Fragment>;
    })}
  </div>;
}
