import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { createRoot } from 'react-dom/client'
import './style.css'

const levels = ['Low', 'Medium', 'High', 'Critical'] as const
const importanceLevels = ['Low', 'Medium', 'High'] as const
type Level = typeof levels[number]
type Importance = typeof importanceLevels[number] | null
type Driver = {label: string; value: number; points: number; advice: string}
type FileResult = {path: string; language: string; score: number; category: Level; importance: Importance; metrics: Record<string, number | null>; drivers: Driver[]}
type RunSummary = {id: string; name: string; date: string; status: 'running' | 'failed' | 'complete'}
type Result = {sha: string; name: string; date: string; method: string; overall: number | null; files: FileResult[]; skipped: {path: string; reason: string}[]; window: {commits: number; oldest: string | null; newest: string | null; limit: number}}
type Run = RunSummary & {error: string | null; result: Result | null}
const codeMetrics = {loc:'Source lines', complexity:'Cyclomatic complexity', functions:'Functions', classes:'Classes', imports:'Imported names', duplication:'Repeated token windows (%)', bytes:'Size (bytes)'}
const gitMetrics = {commits:'Commits touching file', added:'Lines added', deleted:'Lines deleted', churn:'Total churn', contributors:'Contributors', bugfixes:'Estimated bug-fix commits'}

async function api<T>(path: string, method = 'GET', data?: object): Promise<T> {
  const response = await fetch('/api/runs' + path, {method, ...(data && {body:JSON.stringify(data), headers:{'Content-Type':'application/json'}})})
  if (!response.ok) {
    const detail = (await response.json().catch(() => null))?.detail
    throw new Error(typeof detail === 'string' ? detail : 'The request could not be completed.')
  }
  return response.json()
}
const dateLabel = (date: string) => new Date(date).toLocaleDateString(undefined, {dateStyle:'medium'})
const badge = (level: Level) => <span className={'badge ' + level.toLowerCase()}>{level}</span>

function App() {
  const [theme, setTheme] = useState(() => localStorage.getItem('refact-theme') || 'dark')
  const [url, setUrl] = useState('')
  const [id, setId] = useState(() => new URLSearchParams(location.search).get('run') || '')
  const [run, setRun] = useState<Run | null>(null)
  const [history, setHistory] = useState<RunSummary[]>([])
  const [error, setError] = useState('')
  const [ratingError, setRatingError] = useState('')
  const [busy, setBusy] = useState(false)
  const [saving, setSaving] = useState(false)
  const [query, setQuery] = useState('')
  const [riskFilter, setRiskFilter] = useState('All')
  const [language, setLanguage] = useState('All')
  const [sort, setSort] = useState('score')
  const [selected, setSelected] = useState('')
  const [skipPage, setSkipPage] = useState(0)
  const [view, setView] = useState<'analysis' | 'history'>('analysis')
  const result = run?.result
  const file = result?.files.find(item => item.path === selected)

  useEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem('refact-theme', theme)
  }, [theme])
  useEffect(() => {
    let stopped = false
    let timer: ReturnType<typeof setTimeout>
    const refreshHistory = () => api<RunSummary[]>('').then(items => {
      if (!stopped) setHistory(items)
    }).catch(() => undefined)
    async function refresh() {
      try {
        const next = await api<Run>('/' + id)
        if (stopped) return
        setRun(next)
        setError('')
        if (next.status === 'running') timer = setTimeout(refresh, 1200)
        else void refreshHistory()
      } catch (reason) {
        if (!stopped) setError(String((reason as Error).message))
      }
    }
    void refreshHistory()
    if (id) void refresh()
    return () => { stopped = true; clearTimeout(timer) }
  }, [id])
  useEffect(() => {
    const onBack = () => {
      setRun(null)
      setSelected('')
      setId(new URLSearchParams(location.search).get('run') || '')
      setView('analysis')
    }
    addEventListener('popstate', onBack)
    return () => removeEventListener('popstate', onBack)
  }, [])

  function openRun(next: string) {
    setView('analysis')
    setError('')
    if (next === id) return
    setRun(null)
    setSelected('')
    setSkipPage(0)
    setQuery('')
    setRiskFilter('All')
    setLanguage('All')
    setId(next)
    window.history.pushState(null, '', '?run=' + encodeURIComponent(next))
  }
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    setError('')
    setBusy(true)
    try {
      const next = await api<{id: string}>('', 'POST', {url: url.trim()})
      openRun(next.id)
    } catch (reason) {
      setError((reason as Error).message)
    } finally {
      setBusy(false)
    }
  }
  function openFile(path: string) {
    setSelected(path)
    setRatingError('')
    requestAnimationFrame(() => {
      const heading = document.getElementById('file-detail')
      heading?.focus()
      heading?.scrollIntoView({block:'start'})
    })
  }
  async function rate(importance: Importance) {
    if (!file) return
    setSaving(true)
    setRatingError('')
    try {
      const updated = await api<Run>('/' + id + '/importance', 'PATCH', {path:file.path, importance})
      setRun(current => current?.id === updated.id ? updated : current)
    } catch (reason) {
      setRatingError((reason as Error).message)
    } finally {
      setSaving(false)
    }
  }
  const visible = (result?.files ?? []).filter(item =>
    item.path.toLowerCase().includes(query.toLowerCase()) &&
    (riskFilter === 'All' || item.category === riskFilter) &&
    (language === 'All' || item.language === language))
    .sort((a,b) => sort === 'path' ? a.path.localeCompare(b.path) : sort === 'low' ? a.score-b.score : b.score-a.score)
  return <>
    <header><div className="shell topbar">
      <a className="brand" href="./"><span className="mark" aria-hidden="true">↳</span> RefactAI</a>
      <nav aria-label="Main">
        <button className={view === 'analysis' ? 'active' : ''} onClick={() => setView('analysis')}>Analysis</button>
        <button className={view === 'history' ? 'active' : ''} onClick={() => setView('history')}>History</button>
        <button onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}>{theme === 'dark' ? 'Light' : 'Dark'} theme</button>
      </nav>
    </div></header>
    <main className="shell">
    {view === 'history' ? <section className="panel history">
      <h1>Analysis history</h1>
      {history.length === 0 ? <p className="muted">Saved runs will appear here after you submit a repository.</p> :
        history.map(item => <button className="history-row" key={item.id} onClick={() => openRun(item.id)}>
          <strong>{item.name}</strong><span>{dateLabel(item.date)}</span><span>{item.status}</span>
        </button>)}
    </section> : <>
      <section className="hero">
        <div className="watermark" aria-hidden="true">RefactAI</div>
        <div className="eyebrow">REPOSITORY HEALTH</div>
        <h1>Technical debt analysis</h1>
        <p>Find the Python files that need attention and see what makes them harder to maintain.</p>
        <form onSubmit={submit}>
          <label htmlFor="repository">Public GitHub repository</label>
          <div className="input-row"><input id="repository" type="url" placeholder="https://github.com/owner/repository" value={url} onChange={event => setUrl(event.target.value)} required />
          <button className="primary" disabled={busy || run?.status === 'running'}>{busy ? 'Submitting…' : 'Analyze repository'}</button></div>
        </form>
      </section>
      {error && <p role="alert" className="notice error">{error}</p>}
      {id && !run && !error && <p role="status" className="notice">Loading analysis…</p>}
      {run?.status === 'running' && <p role="status" className="notice"><span className="pulse" /> Analyzing {run.name} and its Git history…</p>}
      {run?.error && <p role="alert" className="notice error">{run.error}</p>}
      {!id && <section className="panel empty"><h2>No analysis selected</h2><p>Submit a repository or reopen a saved run from History.</p></section>}
      {result && <div className="results">
        <section className="panel">
          <div className="section-heading">
            <div><span className="eyebrow">ANALYSIS SNAPSHOT</span><h2>{result.name}</h2></div>
            {run?.status === 'complete' && <a className="secondary" href={'/api/runs/' + id + '/report.pdf'}>Download PDF</a>}
          </div>
          <div className="stats">
            <div><span>Overall debt score</span><strong>{result.overall ?? '—'}</strong><small>{result.method} · out of 100</small></div>
            <div><span>Files analyzed</span><strong>{result.files.length}</strong><small>{result.skipped.length} skipped</small></div>
            <div><span>High / Critical</span><strong>{result.files.filter(item => item.score >= 50).length}</strong><small>files at 50 or above</small></div>
            <div><span>Analyzed {dateLabel(result.date)}</span><strong className="sha" title={result.sha}>{result.sha.slice(0, 12)}</strong><small>{result.window.commits} first-parent commits</small></div>
          </div>
          {result.window.oldest && result.window.newest && <p className="muted scope">History window {dateLabel(result.window.oldest)} – {dateLabel(result.window.newest)} · <code>{result.sha}</code></p>}
        </section>
        {result.files.length > 0 && <>
          <div className="split">
            <section className="panel"><h2>Risk distribution</h2>
              {levels.map(level => {
                const count = result.files.filter(item => item.category === level).length
                return <div className="distribution" key={level}>{badge(level)}<div className="track"><div className={level.toLowerCase()} style={{width: (count/result.files.length*100) + '%'}} /></div><strong>{count}</strong></div>
              })}
            </section>
            <section className="panel"><h2>Top hotspots</h2>
              {result.files.slice(0,5).map(item => <button className="hotspot" key={item.path} onClick={() => openFile(item.path)}>
                <span>{item.path}</span>{badge(item.category)}<strong>{item.score}</strong>
              </button>)}
            </section>
          </div>
          <section className="panel"><h2>File heatmap</h2>
            <div className="heatmap">{result.files.map(item => <button key={item.path} className={item.category.toLowerCase()} onClick={() => openFile(item.path)}
              title={item.path} aria-label={item.path + ', ' + item.category + ' risk, ' + item.score}>{item.category[0]}<span>{item.score}</span></button>)}</div>
            <div className="legend">{levels.map(level => <span key={level}>{badge(level)}</span>)}</div>
          </section>
          <section className="panel"><h2>Files</h2>
            <div className="controls">
              <label>Search paths<input type="search" value={query} placeholder="e.g. src/" onChange={event => setQuery(event.target.value)} /></label>
              <label><span id="risk-label">Risk</span><select aria-labelledby="risk-label" value={riskFilter} onChange={event => setRiskFilter(event.target.value)}>{['All', ...levels].map(level => <option key={level}>{level}</option>)}</select></label>
              <label><span id="language-label">Language</span><select aria-labelledby="language-label" value={language} onChange={event => setLanguage(event.target.value)}>{['All', ...new Set(result.files.map(item => item.language))].map(value => <option key={value}>{value}</option>)}</select></label>
              <label><span id="sort-label">Sort by</span><select aria-labelledby="sort-label" value={sort} onChange={event => setSort(event.target.value)}><option value="score">Highest risk</option><option value="low">Lowest risk</option><option value="path">File path</option></select></label>
            </div>
            <div className="table-wrap"><table><thead><tr><th>File</th><th>Language</th><th>Risk</th><th>Score</th><th>Importance</th></tr></thead>
              <tbody>{visible.map(item => <tr key={item.path}><td><button className="text-button" onClick={() => openFile(item.path)}>{item.path}</button></td><td>{item.language}</td><td>{badge(item.category)}</td><td>{item.score}</td><td>{item.importance || 'Unrated'}</td></tr>)}</tbody>
            </table></div>
            {visible.length === 0 && <p className="muted">No files match the current filters.</p>}
          </section>
          {file && <section className="panel detail" aria-labelledby="file-detail">
            <div className="section-heading"><div><span className="eyebrow">FILE DETAILS</span><h2 id="file-detail" tabIndex={-1}>{file.path}</h2></div>{badge(file.category)}</div>
            <p>Heuristic risk score <strong>{file.score}/100</strong></p>
            <label className="rating"><span id="importance-label">Business importance</span><select aria-labelledby="importance-label" disabled={saving} value={file.importance || ''} onChange={event => void rate((event.target.value || null) as Importance)}>
              <option value="">Unrated</option>{importanceLevels.map(value => <option key={value}>{value}</option>)}
            </select></label>
            {ratingError && <p role="alert">{ratingError}</p>}
            <div className="split metrics">
              {[[ 'Code metrics',codeMetrics], ['Git metrics',gitMetrics]].map(([title, labels]) =>
                <div key={String(title)}><h3>{String(title)}</h3><dl>{Object.entries(labels).map(([key,label]) =>
                  <div key={key}><dt>{label}</dt><dd>{file.metrics[key] ?? 'Unavailable'}</dd></div>)}</dl></div>)}
            </div>
            <h3>Risk drivers and refactoring recommendations</h3>
            <ul className="drivers">{file.drivers.slice(0,5).map(driver => <li key={driver.label}><strong>{driver.label} · {driver.value} · +{driver.points} points</strong><p>{driver.advice}</p></li>)}</ul>
          </section>}
          <section className="panel"><h2>Priority matrix</h2>
            <p className="muted">Files in the higher-risk, higher-importance cells are the first candidates for review. Select a count to open the highest-risk file in that cell.</p>
            <div className="table-wrap"><table><thead><tr><th>Risk</th>{[...importanceLevels, 'Unrated'].map(value => <th key={value}>{value}</th>)}</tr></thead><tbody>
              {[...levels].reverse().map(level => <tr key={level}><th>{badge(level)}</th>{[...importanceLevels, null].map(value => {
                const group = result.files.filter(item => item.category === level && item.importance === value)
                return <td key={value ?? 'Unrated'}>{group.length ? <button className="cell" aria-label={level + ' risk, ' + (value ?? 'unrated') + ' importance, ' + group.length + ' files'} onClick={() => openFile(group[0].path)}>{group.length}</button> : '—'}</td>
              })}</tr>)}
            </tbody></table></div>
          </section>
        </>}
        <details className="panel"><summary>Skipped files ({result.skipped.length})</summary>
          {!result.skipped.length ? <p>No files were skipped.</p> : <>
            <ul className="skipped">{result.skipped.slice(skipPage*50, skipPage*50+50).map((item,index) => <li key={index}><code>{item.path}</code> · {item.reason}</li>)}</ul>
            {result.skipped.length > 50 && <div className="pagination"><button disabled={skipPage === 0} onClick={() => setSkipPage(skipPage-1)}>Previous</button><span>Page {skipPage+1} of {Math.ceil(result.skipped.length/50)}</span><button disabled={(skipPage+1)*50 >= result.skipped.length} onClick={() => setSkipPage(skipPage+1)}>Next</button></div>}
          </>}
        </details>
        <details className="panel"><summary>Scoring method</summary><p>File scores combine measured code and Git signals using capped weighted contributions. The repository score is the mean of all scored files. Low starts at 0, Medium at 25, High at 50, and Critical at 75. Likely bug-fix commits are estimated from commit subjects.</p></details>
      </div>}
    </>}
    </main>
    <footer className="shell">RefactAI <span>·</span> Intelligent Technical Debt Prediction System</footer>
  </>
}

createRoot(document.getElementById('root')!).render(<App />)

