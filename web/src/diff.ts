export type Side = { n: number; text: string } | null
export type Row = { left: Side; right: Side; same: boolean }
export type FileDiff = { path: string; added: number; removed: number; hunks: Row[][] }

/** Reads a git diff into rows that pair the old lines with the new ones. */
export function parseDiff(diff: string): FileDiff[] {
  const files: FileDiff[] = []
  let file: FileDiff | undefined, rows: Row[] | undefined
  let l = 0, r = 0, left = 0, right = 0
  let gone: Side[] = [], fresh: Side[] = []
  const flush = () => {
    for (let i = 0; i < Math.max(gone.length, fresh.length); i++) rows!.push({ left: gone[i] ?? null, right: fresh[i] ?? null, same: false })
    gone = []; fresh = []
  }
  for (const line of diff.split('\n')) {
    // Inside a hunk, count lines, so that code which looks like a diff header is still read as code.
    if (rows && (left > 0 || right > 0)) {
      const text = line.slice(1)
      if (line[0] === '-') { gone.push({ n: l++, text }); left--; file!.removed++ }
      else if (line[0] === '+') { fresh.push({ n: r++, text }); right--; file!.added++ }
      else if (line[0] !== '\\') { flush(); rows.push({ left: { n: l++, text }, right: { n: r++, text }, same: true }); left--; right-- }
      if (left <= 0 && right <= 0) flush()
      continue
    }
    const hunk = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/.exec(line)
    if (hunk) {
      if (!file) file = open(files, '')
      l = +hunk[1]; r = +hunk[3]; left = +(hunk[2] ?? 1); right = +(hunk[4] ?? 1)
      file.hunks.push(rows = [])
    } else if (line.startsWith('diff --git ')) {
      file = open(files, line.split(' b/').at(-1)!)
    } else if (line.startsWith('+++ b/') || (line.startsWith('--- a/') && !file)) {
      const path = line.slice(6)
      if (!file || (file.hunks.length && file.path !== path)) file = open(files, path)
      file.path = path
    }
  }
  return files
}

function open(files: FileDiff[], path: string): FileDiff {
  const f = { path, added: 0, removed: 0, hunks: [] }
  files.push(f)
  return f
}
