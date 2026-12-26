// Same limit as the API (MAX_UPLOAD_MB); the API checks the content as well.
const MAX_MB = 10

export function checkFiles(files: File[], types: string[]) {
  const good: File[] = []
  const bad: string[] = []
  for (const f of files) {
    if (!types.some((t) => f.name.toLowerCase().endsWith(t))) bad.push(`${f.name}: use ${types.join(', ')}.`)
    else if (f.size === 0) bad.push(`${f.name} is empty.`)
    else if (f.size > MAX_MB * 1024 * 1024) bad.push(`${f.name} is over ${MAX_MB} MB.`)
    else good.push(f)
  }
  return { good, bad }
}
