import { whyFilesHold } from '../../lib/chatDraft'
import type { DraftFile } from '../../lib/chatDraft'
import { sizeLabel } from '../../lib/files'
import type { ChatUploads } from '../../lib/useUploads'
import { visible } from '../../lib/visible'
import { Visible } from './Visible'

/** The files of the message that is being written, and why they hold it back. */
export function DraftFiles({ files, note, uploads, onRemoved }: {
  files: DraftFile[]
  note?: string
  uploads: ChatUploads
  /** Its button is gone, and with it the focus. */
  onRemoved: () => void
}) {
  const why = whyFilesHold(files)
  if (files.length === 0 && !note) return null
  return (
    <div className="chat-files">
      {files.length > 0 && (
        <ul aria-label="Files">
          {files.map(file => (
            <li key={file.key} className={`chat-file is-${file.state}`}>
              <span className="chat-file-name" title={visible(file.name, true)}><Visible text={file.name} oneLine /></span>
              <span className="chat-file-about">{sizeLabel(file.size)}{file.state === 'arriving' && ` · ${file.percent}%`}</span>
              {file.state === 'failed' && uploads.known(file) && (
                <button type="button" className="link-button" aria-label={`Try ${visible(file.name, true)} again`} onClick={() => uploads.again(file)}>
                  Try again
                </button>
              )}
              <button
                type="button" className="chat-file-remove" aria-label={`Remove ${visible(file.name, true)}`}
                onClick={() => { uploads.remove(file); onRemoved() }}
              >×</button>
              {file.state === 'arriving' && <progress max={100} value={file.percent} aria-hidden="true" />}
              {file.problem && <span className="chat-file-problem">{file.problem}</span>}
            </li>
          ))}
        </ul>
      )}
      <p className="chat-about" role="status" aria-label="About the files">{note && <span>{note}</span>} {why && <span>{why}</span>}</p>
    </div>
  )
}

/** The files of a message that is not being written any more. */
export function FileNames({ files }: { files?: { name: string }[] }) {
  if (!files?.length) return null
  return (
    <ul className="chat-file-names" aria-label="Files">
      {files.map((file, i) => <li key={i}><Visible text={file.name} oneLine /></li>)}
    </ul>
  )
}
