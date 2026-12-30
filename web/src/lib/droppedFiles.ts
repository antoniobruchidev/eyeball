/** Whether files are being dragged, and not a text or a link of the page. */
export function hasFiles(data: DataTransfer | null): boolean {
  return data !== null && [...data.types].includes('Files')
}

/** What was dropped, without the folders: a browser gives those as files that cannot be read. */
export function droppedFiles(data: DataTransfer): { files: File[]; note?: string } {
  const items = [...data.items].filter(item => item.kind === 'file')
  const files = [...data.files].filter((_, i) => !items[i]?.webkitGetAsEntry?.()?.isDirectory)
  return files.length < data.files.length ? { files, note: 'A folder cannot be attached.' } : { files }
}

/** The files to take from what is pasted; none where the text is what is meant: a table or a text from an office
 * program comes with a picture of itself. */
export function pastedFiles(data: DataTransfer): File[] {
  const types = [...data.types]
  return types.includes('text/plain') && types.includes('text/html') ? [] : [...data.files]
}
