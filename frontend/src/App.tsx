import { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  AlertTriangle,
  CheckCircle2,
  Download,
  FileSearch,
  Play,
  RefreshCw,
  Settings,
  Sparkles,
  Sun,
  Moon,
  X,
} from 'lucide-react';
import {
  createEnrichmentPreview,
  createResearchJob,
  fetchEnrichmentJob,
  fetchEntityEvidence,
  fetchEntityScore,
  fetchHealthStatus,
  fetchRecentResearchJobs,
  fetchResearchJob,
  fetchResearchResults,
  getApiBaseUrl,
  getCsvExportUrl,
  runEnrichmentJob,
} from './services/api';
import type {
  CompanyResultItem,
  EnrichmentJobResponse,
  EntityEvidenceResponse,
  EntityScoreResponse,
  HealthStatus,
  ResearchJobResponse,
  ResearchJobSummary,
  ResearchResultsResponse,
} from './types/api';

const DEFAULT_PROMPT =
  'Find B2B SaaS companies in India with 100-1000 employees and identify their CEOs or founders.';

function statusBadgeClass(status: string): string {
  if (status === 'completed' || status === 'verified' || status === 'healthy') return 'badge badge-ok';
  if (status === 'partial' || status === 'stale' || status === 'clarification_required' || status === 'preview')
    return 'badge badge-warn';
  if (status === 'failed' || status === 'unsupported' || status === 'conflicting') return 'badge badge-err';
  if (status === 'running' || status === 'queued') return 'badge badge-info';
  return 'badge badge-muted';
}

export function App() {
  const [theme, setTheme] = useState<'light' | 'dark'>(() =>
    localStorage.getItem('outmate-theme') === 'dark' ? 'dark' : 'light'
  );
  const [health, setHealth] = useState<HealthStatus | null>(null);
  const [healthError, setHealthError] = useState('');
  const [showSettings, setShowSettings] = useState(false);
  const [dataProvider, setDataProvider] = useState<'demo' | 'live'>('demo');

  const [prompt, setPrompt] = useState(DEFAULT_PROMPT);
  const [maxCompanies, setMaxCompanies] = useState(15);
  const [submitting, setSubmitting] = useState(false);
  const [submitError, setSubmitError] = useState('');

  const [activeJob, setActiveJob] = useState<ResearchJobResponse | null>(null);
  const [recentJobs, setRecentJobs] = useState<ResearchJobSummary[]>([]);

  const [results, setResults] = useState<ResearchResultsResponse | null>(null);
  const [loadingResults, setLoadingResults] = useState(false);
  const [search, setSearch] = useState('');
  const [countryFilter, setCountryFilter] = useState('');
  const [evidenceFilter, setEvidenceFilter] = useState('');
  const [sortBy, setSortBy] = useState<'score' | 'name' | 'evidence_count'>('score');
  const [page, setPage] = useState(1);

  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [enrichmentOp, setEnrichmentOp] = useState('find_decision_maker');
  const [enrichmentJob, setEnrichmentJob] = useState<EnrichmentJobResponse | null>(null);
  const [enrichmentBusy, setEnrichmentBusy] = useState(false);
  const [enrichmentError, setEnrichmentError] = useState('');

  const [inspectedCompany, setInspectedCompany] = useState<CompanyResultItem | null>(null);
  const [drawerTab, setDrawerTab] = useState<'evidence' | 'score'>('evidence');
  const [evidenceData, setEvidenceData] = useState<EntityEvidenceResponse | null>(null);
  const [scoreData, setScoreData] = useState<EntityScoreResponse | null>(null);
  const [drawerLoading, setDrawerLoading] = useState(false);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem('outmate-theme', theme);
  }, [theme]);

  const loadHealth = useCallback(async () => {
    try {
      const data = await fetchHealthStatus();
      setHealth(data);
      setDataProvider(data.data_provider);
      setHealthError('');
    } catch (err) {
      setHealthError(err instanceof Error ? err.message : 'Backend unreachable');
    }
  }, []);

  const loadRecentJobs = useCallback(async () => {
    try {
      const list = await fetchRecentResearchJobs(1, 8);
      setRecentJobs(list.items);
    } catch {
      // Handled via health banner if offline
    }
  }, []);

  useEffect(() => {
    void loadHealth();
    void loadRecentJobs();
  }, [loadHealth, loadRecentJobs]);

  const loadResults = useCallback(
    async (jobId: string, targetPage = page) => {
      setLoadingResults(true);
      try {
        const res = await fetchResearchResults(jobId, {
          page: targetPage,
          pageSize: 8,
          search,
          country: countryFilter,
          evidenceStatus: evidenceFilter,
          sortBy,
          sortOrder: sortBy === 'name' ? 'asc' : 'desc',
        });
        setResults(res);
      } finally {
        setLoadingResults(false);
      }
    },
    [page, search, countryFilter, evidenceFilter, sortBy]
  );

  useEffect(() => {
    if (activeJob && (activeJob.status === 'completed' || activeJob.status === 'partial')) {
      void loadResults(activeJob.id, page);
    } else {
      setResults(null);
    }
  }, [activeJob, page, loadResults]);

  const handleSubmitResearch = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!prompt.trim()) return;
    setSubmitting(true);
    setSubmitError('');
    setSelectedIds([]);
    setEnrichmentJob(null);
    try {
      const job = await createResearchJob(prompt, maxCompanies, dataProvider);
      setActiveJob(job);
      setPage(1);
      await loadRecentJobs();
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : 'Failed to submit research request');
    } finally {
      setSubmitting(false);
    }
  };

  const handleSelectRun = async (jobId: string) => {
    setSubmitError('');
    setSelectedIds([]);
    setEnrichmentJob(null);
    try {
      const job = await fetchResearchJob(jobId);
      setActiveJob(job);
      setPage(1);
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : 'Unable to load job');
    }
  };

  const openInspector = async (company: CompanyResultItem) => {
    setInspectedCompany(company);
    setDrawerTab('evidence');
    setDrawerLoading(true);
    try {
      const [ev, sc] = await Promise.all([
        fetchEntityEvidence(company.id),
        fetchEntityScore(company.id),
      ]);
      setEvidenceData(ev);
      setScoreData(sc);
    } finally {
      setDrawerLoading(false);
    }
  };

  const toggleRow = (id: string) => {
    setSelectedIds((prev) => (prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]));
  };

  const handlePreviewEnrichment = async () => {
    if (selectedIds.length === 0) return;
    setEnrichmentBusy(true);
    setEnrichmentError('');
    try {
      const preview = await createEnrichmentPreview(enrichmentOp, selectedIds, activeJob?.id);
      setEnrichmentJob(preview);
    } catch (err) {
      setEnrichmentError(err instanceof Error ? err.message : 'Failed to preview enrichment');
    } finally {
      setEnrichmentBusy(false);
    }
  };

  const handleRunOrRetryEnrichment = async (retryFailedOnly: boolean) => {
    if (!enrichmentJob) return;
    setEnrichmentBusy(true);
    setEnrichmentError('');
    try {
      await runEnrichmentJob(enrichmentJob.id, retryFailedOnly);
      const updated = await fetchEnrichmentJob(enrichmentJob.id);
      setEnrichmentJob(updated);
    } catch (err) {
      setEnrichmentError(err instanceof Error ? err.message : 'Enrichment execution failed');
    } finally {
      setEnrichmentBusy(false);
    }
  };

  // Poll enrichment job while queued or running
  useEffect(() => {
    if (!enrichmentJob || !['queued', 'running'].includes(enrichmentJob.status)) {
      return;
    }
    const timer = window.setInterval(() => {
      void fetchEnrichmentJob(enrichmentJob.id).then(setEnrichmentJob);
    }, 1000);
    return () => window.clearInterval(timer);
  }, [enrichmentJob]);

  return (
    <div className="app-shell">
      <header className="topbar">
        <div>
          <p className="brand-eyebrow">OUTMATE · GTM INTELLIGENCE</p>
          <h1 className="brand-title">GTM Intelligence Research &amp; Enrichment Platform</h1>
        </div>

        <div className="topbar-actions">
          <button
            type="button"
            className="btn theme-toggle"
            onClick={() => setTheme((current) => current === 'light' ? 'dark' : 'light')}
            aria-label={`Switch to ${theme === 'light' ? 'dark' : 'light'} mode`}
            title={`Switch to ${theme === 'light' ? 'dark' : 'light'} mode`}
          >
            {theme === 'light' ? <Moon size={15} /> : <Sun size={15} />}
            <span>{theme === 'light' ? 'Dark mode' : 'Light mode'}</span>
          </button>
          {health ? (
            <>
            <span className={`badge ${health.llm_last_test_succeeded ? 'badge-ok' : 'badge-warn'}`}>
              <Sparkles size={13} />
              {health.llm_provider === 'demo-fallback'
                ? 'Deterministic fallback'
                : health.llm_last_test_succeeded
                  ? `${health.llm_provider} tested`
                  : health.llm_initialized
                    ? `${health.llm_provider} ready · untested`
                    : health.llm_configured
                      ? `${health.llm_provider} configured · unavailable`
                      : 'LLM not configured'}
            </span>
            <span className={`badge ${health.tavily_last_test_succeeded ? 'badge-info' : 'badge-muted'}`}>
              <CheckCircle2 size={13} />
              {health.data_provider === 'demo'
                ? 'Demo data selected'
                : health.tavily_last_test_succeeded
                  ? 'Live data · Tavily tested'
                  : health.tavily_initialized
                    ? 'Tavily ready · untested'
                    : health.tavily_configured
                      ? 'Tavily configured · untested'
                      : 'Tavily key required'}
            </span>
            </>
          ) : (
            <span className="badge badge-err">
              <AlertTriangle size={13} />
              {healthError || 'Checking API...'}
            </span>
          )}
          <button
            type="button"
            className="btn"
            onClick={() => setShowSettings((s) => !s)}
          >
            <Settings size={14} />
            Health &amp; Config
          </button>
        </div>
      </header>

      {showSettings && (
        <section className="panel" style={{ marginTop: '1rem' }} aria-label="Runtime configuration">
          <div className="panel-title">
            <span>Backend Runtime &amp; Provider Configuration</span>
            <button type="button" className="btn" onClick={() => void loadHealth()}>
              <RefreshCw size={13} /> Refresh
            </button>
          </div>
          {health ? (
            <div className="kv-grid">
              <div className="kv-box">
                <div className="kv-k">API Endpoint</div>
                <div className="kv-v">{getApiBaseUrl()}</div>
              </div>
              <div className="kv-box">
                <div className="kv-k">Environment</div>
                <div className="kv-v">{health.environment} (v{health.version})</div>
              </div>
              <div className="kv-box">
                <div className="kv-k">Data Provider</div>
                <div className="kv-v">
                  Default: {health.data_provider === 'live' ? 'Live · Tavily' : 'Demo Corpus'} · Tavily key: {health.tavily_configured ? 'configured' : 'not configured'} · Client: {health.tavily_initialized ? 'initialized' : 'not initialized'} · Last request: {health.tavily_tested ? health.tavily_last_test_succeeded ? 'succeeded' : `failed (${health.tavily_last_error_category ?? 'provider error'})` : 'not tested'}
                </div>
              </div>
              <div className="kv-box">
                <div className="kv-k">Planner Provider</div>
                <div className="kv-v">
                  {health.llm_provider} · configured: {health.llm_configured ? 'yes' : 'no'} · client: {health.llm_initialized ? 'initialized' : 'not initialized'} · Last request: {health.llm_tested ? health.llm_last_test_succeeded ? 'succeeded' : `failed (${health.llm_last_error_category ?? 'provider error'})` : 'not tested'}
                </div>
              </div>
              <div className="kv-box">
                <div className="kv-k">Database</div>
                <div className="kv-v">
                  {health.database_dialect} · {health.database_reachable ? 'reachable' : 'offline'} (
                  {health.demo_companies_count ?? 0} demo companies)
                </div>
              </div>
            </div>
          ) : (
            <div className="alert alert-err">{healthError || 'Unable to load health status.'}</div>
          )}
        </section>
      )}

      <div className="layout-grid">
        {/* Left column: Research Composer + Recent Runs */}
        <aside>
          <section className="panel">
            <h2 className="panel-title">Research Request</h2>
            <form onSubmit={handleSubmitResearch}>
              <textarea
                className="textarea"
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                placeholder="Describe target B2B accounts, geography, size, and decision-maker roles..."
                aria-label="Research prompt"
              />
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: '0.5rem', gap: '0.5rem', flexWrap: 'wrap' }}>
                <label style={{ fontSize: '0.78rem', color: '#475569' }}>
                  Max companies:{' '}
                  <input
                    type="number"
                    className="input"
                    style={{ width: '64px' }}
                    min={1}
                    max={25}
                    value={maxCompanies}
                    onChange={(e) => setMaxCompanies(Number(e.target.value) || 15)}
                  />
                </label>
                <label style={{ fontSize: '0.78rem', color: '#475569' }}>
                  Data Source:{' '}
                  <select
                    className="select"
                    value={dataProvider}
                    onChange={(e) => setDataProvider(e.target.value as 'demo' | 'live')}
                    aria-label="Data source"
                  >
                    <option value="demo">Demo Data</option>
                    <option value="live">Live Data (Tavily)</option>
                  </select>
                </label>
                <button type="submit" className="btn btn-primary" disabled={submitting || !prompt.trim() || (dataProvider === 'live' && health?.tavily_configured === false)}>
                  <Sparkles size={14} />
                  {submitting ? 'Running...' : 'Run Research'}
                </button>
              </div>
            </form>

            {dataProvider === 'live' && health?.tavily_configured === false && (
              <div className="alert alert-warn" style={{ marginTop: '0.6rem' }}>
                Live mode requires <code>TAVILY_API_KEY</code>. Configure it in the backend <code>.env</code> and restart the server.
              </div>
            )}

            {submitError && <div className="alert alert-err">{submitError}</div>}
          </section>

          <section className="panel">
            <h2 className="panel-title">
              <span>Recent Runs</span>
              <button type="button" className="btn" onClick={() => void loadRecentJobs()}>
                <RefreshCw size={12} />
              </button>
            </h2>
            {recentJobs.length === 0 ? (
              <p className="muted" style={{ fontSize: '0.8rem', margin: 0 }}>
                No research runs yet. Submit a prompt above.
              </p>
            ) : (
              recentJobs.map((j) => (
                <button
                  key={j.id}
                  type="button"
                  className={`run-item ${activeJob?.id === j.id ? 'active' : ''}`}
                  onClick={() => void handleSelectRun(j.id)}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: '0.4rem' }}>
                    <span className={statusBadgeClass(j.status)}>{j.status}</span>
                    <span className="muted">{j.result_count} results</span>
                  </div>
                  <div style={{ marginTop: '0.3rem', color: '#1e293b' }}>
                    {j.prompt_text.slice(0, 82)}
                    {j.prompt_text.length > 82 ? '…' : ''}
                  </div>
                </button>
              ))
            )}
          </section>
        </aside>

        {/* Right column: Plan Preview, Results Table, Enrichment */}
        <section>
          {!activeJob && (
            <div className="panel">
              <h2 className="panel-title">Workspace Ready</h2>
              <p className="muted" style={{ fontSize: '0.86rem', margin: 0 }}>
                Submit a natural-language research prompt or select a recent run to inspect the structured
                plan, normalized company records, traceable evidence, deterministic ICP scores, and
                asynchronous enrichment.
              </p>
            </div>
          )}

          {activeJob && (
            <>
              {/* Plan & Execution Summary */}
              <div className="panel">
                <div className="panel-title">
                  <span>
                    Job <code>{activeJob.id}</code>
                  </span>
                  <div style={{ display: 'flex', gap: '0.4rem', alignItems: 'center' }}>
                    {activeJob.is_demo ? (
                      <span className="badge badge-info">DEMO CORPUS</span>
                    ) : (
                      <span className="badge badge-warn">LIVE · TAVILY</span>
                    )}
                    <span className={statusBadgeClass(activeJob.status)}>{activeJob.status}</span>
                  </div>
                </div>

                {activeJob.summary_text && (
                  <p style={{ margin: '0 0 0.6rem', fontSize: '0.85rem' }}>{activeJob.summary_text}</p>
                )}

                {activeJob.status === 'clarification_required' && (
                  <div className="alert alert-warn">
                    <strong>Clarification required:</strong>
                    <ul style={{ margin: '0.4rem 0 0 1.1rem', padding: 0 }}>
                      {activeJob.clarification_questions.map((q) => (
                        <li key={q}>{q}</li>
                      ))}
                    </ul>
                  </div>
                )}

                {activeJob.status === 'unsupported' && (
                  <div className="alert alert-err">
                    <strong>Unsupported request:</strong> {activeJob.error_message}
                  </div>
                )}

                {activeJob.plan && activeJob.plan.status === 'ready' && (
                  <div className="kv-grid" style={{ marginTop: '0.6rem' }}>
                    <div className="kv-box">
                      <div className="kv-k">Planner Mode</div>
                      <div className="kv-v">{activeJob.plan.planner_mode}</div>
                    </div>
                    <div className="kv-box">
                      <div className="kv-k">Filters</div>
                      <div className="kv-v">
                        {activeJob.plan.filters.geography.join(', ') || 'Any Geo'} ·{' '}
                        {activeJob.plan.filters.industries.join(', ') || 'Any Industry'}
                        {activeJob.plan.filters.employee_min
                          ? ` · ${activeJob.plan.filters.employee_min}-${activeJob.plan.filters.employee_max}`
                          : ''}
                      </div>
                    </div>
                    <div className="kv-box">
                      <div className="kv-k">Allowlisted Operations</div>
                      <div className="kv-v">{activeJob.plan.operations.join(' → ')}</div>
                    </div>
                    <div className="kv-box">
                      <div className="kv-k">Usage Estimate</div>
                      <div className="kv-v">
                        {activeJob.actual_units} / {activeJob.estimated_units} {activeJob.usage_label}
                      </div>
                    </div>
                  </div>
                )}
              </div>

              {/* Results Table */}
              {(activeJob.status === 'completed' || activeJob.status === 'partial') && (
                <div className="panel">
                  <div className="panel-title">
                    <span>Intelligence Results ({results?.total_items ?? 0})</span>
                    {results && results.total_items > 0 && (
                      <a
                        className="btn"
                        href={getCsvExportUrl(activeJob.id)}
                        download={`outmate-research-${activeJob.id}.csv`}
                      >
                        <Download size={14} /> Export CSV
                      </a>
                    )}
                  </div>

                  <div className="toolbar">
                    <input
                      className="input"
                      placeholder="Search name, domain, contact..."
                      value={search}
                      onChange={(e) => {
                        setSearch(e.target.value);
                        setPage(1);
                      }}
                    />
                    <select
                      className="select"
                      value={countryFilter}
                      onChange={(e) => {
                        setCountryFilter(e.target.value);
                        setPage(1);
                      }}
                    >
                      <option value="">All Countries</option>
                      <option value="India">India</option>
                      <option value="United States">United States</option>
                      <option value="United Kingdom">United Kingdom</option>
                      <option value="Germany">Germany</option>
                      <option value="Singapore">Singapore</option>
                    </select>
                    <select
                      className="select"
                      value={evidenceFilter}
                      onChange={(e) => {
                        setEvidenceFilter(e.target.value);
                        setPage(1);
                      }}
                    >
                      <option value="">All Evidence</option>
                      <option value="verified">Verified</option>
                      <option value="observed">Observed / Live</option>
                      <option value="conflicting">Conflicting</option>
                      <option value="stale">Stale</option>
                      <option value="partial">Partial / Missing</option>
                    </select>
                    <select
                      className="select"
                      value={sortBy}
                      onChange={(e) => setSortBy(e.target.value as 'score' | 'name' | 'evidence_count')}
                    >
                      <option value="score">Sort: ICP Score</option>
                      <option value="name">Sort: Name</option>
                      <option value="evidence_count">Sort: Evidence Count</option>
                    </select>
                  </div>

                  {loadingResults ? (
                    <div className="alert alert-info">Loading results...</div>
                  ) : !results || results.items.length === 0 ? (
                    <div className="alert alert-warn">
                      No matching records found. Try broadening your filters or prompt.
                    </div>
                  ) : (
                    <>
                      <div className="table-wrap">
                        <table>
                          <thead>
                            <tr>
                              <th></th>
                              <th>Company</th>
                              <th>Location</th>
                              <th>Employees</th>
                              <th>Industry</th>
                              <th>Contact</th>
                              <th>ICP Score</th>
                              <th>Evidence</th>
                              <th>Inspect</th>
                            </tr>
                          </thead>
                          <tbody>
                            {results.items.map((row) => (
                              <tr key={row.id}>
                                <td>
                                  <input
                                    type="checkbox"
                                    aria-label={`Select ${row.name}`}
                                    checked={selectedIds.includes(row.id)}
                                    onChange={() => toggleRow(row.id)}
                                  />
                                </td>
                                <td>
                                  <strong>{row.name}</strong>
                                  <div className="muted" style={{ fontSize: '0.75rem' }}>
                                    {row.domain}
                                  </div>
                                </td>
                                <td>{row.location}</td>
                                <td>
                                  {row.employee_range === 'Not available' ? (
                                    <span className="muted">Not available</span>
                                  ) : (
                                    row.employee_range
                                  )}
                                </td>
                                <td>{row.industry}</td>
                                <td>{row.relevant_contact}</td>
                                <td>
                                  <strong>{row.icp_score ?? 'N/A'}</strong>/100
                                </td>
                                <td>
                                  <span className={statusBadgeClass(row.evidence_status)}>
                                    {row.evidence_status} ({row.evidence_count})
                                  </span>
                                </td>
                                <td>
                                  <button
                                    type="button"
                                    className="btn"
                                    onClick={() => void openInspector(row)}
                                  >
                                    <FileSearch size={13} /> Inspect
                                  </button>
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>

                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: '0.75rem', fontSize: '0.8rem' }}>
                        <span className="muted">
                          Page {results.page} of {results.total_pages} ({results.total_items} total)
                        </span>
                        <div style={{ display: 'flex', gap: '0.4rem' }}>
                          <button
                            type="button"
                            className="btn"
                            disabled={results.page <= 1}
                            onClick={() => setPage((p) => Math.max(1, p - 1))}
                          >
                            Previous
                          </button>
                          <button
                            type="button"
                            className="btn"
                            disabled={results.page >= results.total_pages}
                            onClick={() => setPage((p) => p + 1)}
                          >
                            Next
                          </button>
                        </div>
                      </div>
                    </>
                  )}
                </div>
              )}

              {/* Async Enrichment Panel */}
              {results && results.items.length > 0 && (
                <div className="panel">
                  <h2 className="panel-title">
                    <span>Asynchronous Enrichment</span>
                    <span className="muted" style={{ fontSize: '0.78rem' }}>
                      {selectedIds.length} row(s) selected
                    </span>
                  </h2>

                  <div className="toolbar">
                    <select
                      className="select"
                      value={enrichmentOp}
                      onChange={(e) => setEnrichmentOp(e.target.value)}
                    >
                      <option value="find_decision_maker">Find CEO / Decision-Maker</option>
                      <option value="verify_company_profile">Verify Company Profile &amp; Headcount</option>
                    </select>
                    <button
                      type="button"
                      className="btn"
                      disabled={selectedIds.length === 0 || enrichmentBusy}
                      onClick={() => void handlePreviewEnrichment()}
                    >
                      <Activity size={13} /> Preview Cost &amp; Plan
                    </button>

                    {enrichmentJob && enrichmentJob.status === 'preview' && (
                      <button
                        type="button"
                        className="btn btn-primary"
                        disabled={enrichmentBusy}
                        onClick={() => void handleRunOrRetryEnrichment(false)}
                      >
                        <Play size={13} /> Confirm &amp; Run ({enrichmentJob.estimated_usage_units}{' '}
                        {enrichmentJob.usage_label})
                      </button>
                    )}

                    {enrichmentJob && enrichmentJob.failed_units > 0 && (
                      <button
                        type="button"
                        className="btn btn-primary"
                        disabled={enrichmentBusy}
                        onClick={() => void handleRunOrRetryEnrichment(true)}
                      >
                        <RefreshCw size={13} /> Retry Failed Units ({enrichmentJob.failed_units})
                      </button>
                    )}
                  </div>

                  {enrichmentError && <div className="alert alert-err">{enrichmentError}</div>}

                  {enrichmentJob && (
                    <div style={{ marginTop: '0.6rem' }}>
                      <div style={{ display: 'flex', gap: '0.6rem', alignItems: 'center', marginBottom: '0.6rem', fontSize: '0.82rem' }}>
                        <span className={statusBadgeClass(enrichmentJob.status)}>{enrichmentJob.status}</span>
                        <span>
                          Completed: {enrichmentJob.completed_units}/{enrichmentJob.total_units} · Failed:{' '}
                          {enrichmentJob.failed_units}
                        </span>
                      </div>
                      <div className="table-wrap">
                        <table>
                          <thead>
                            <tr>
                              <th>Company</th>
                              <th>Status</th>
                              <th>Attempts</th>
                              <th>Output / Error</th>
                            </tr>
                          </thead>
                          <tbody>
                            {enrichmentJob.units.map((u) => (
                              <tr key={u.id}>
                                <td>{u.company_name}</td>
                                <td>
                                  <span className={statusBadgeClass(u.status)}>{u.status}</span>
                                </td>
                                <td>{u.attempt_count}</td>
                                <td>
                                  {u.error_message ? (
                                    <span style={{ color: '#991b1b' }}>{u.error_message}</span>
                                  ) : (
                                    u.result_summary || 'Queued'
                                  )}
                                </td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </>
          )}
        </section>
      </div>

      {/* Company Detail / Evidence & Score Drawer */}
      {inspectedCompany && (
        <div className="drawer-backdrop" onClick={() => setInspectedCompany(null)}>
          <div className="drawer-panel" onClick={(e) => e.stopPropagation()}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
              <div>
                <h2 style={{ margin: 0, fontSize: '1.05rem' }}>{inspectedCompany.name}</h2>
                <p className="muted" style={{ margin: '0.2rem 0 0', fontSize: '0.8rem' }}>
                  {inspectedCompany.domain} · {inspectedCompany.location}
                </p>
              </div>
              <button type="button" className="btn" onClick={() => setInspectedCompany(null)}>
                <X size={14} /> Close
              </button>
            </div>

            <div className="tabs">
              <button
                type="button"
                className={`tab-btn ${drawerTab === 'evidence' ? 'active' : ''}`}
                onClick={() => setDrawerTab('evidence')}
              >
                Evidence &amp; Provenance ({evidenceData?.evidence.length ?? 0})
              </button>
              <button
                type="button"
                className={`tab-btn ${drawerTab === 'score' ? 'active' : ''}`}
                onClick={() => setDrawerTab('score')}
              >
                ICP Score &amp; Signals ({scoreData?.total_score ?? '—'}/100)
              </button>
            </div>

            {drawerLoading && <div className="alert alert-info">Loading provenance...</div>}

            {!drawerLoading && drawerTab === 'evidence' && evidenceData && (
              <div>
                <p style={{ fontSize: '0.83rem', marginTop: 0 }}>{evidenceData.grounded_summary}</p>

                {evidenceData.has_conflicts && (
                  <div className="alert alert-err">
                    <strong>Conflicting observations preserved:</strong>{' '}
                    {evidenceData.conflicts.map((c) => c.claim_field).join(', ')}
                  </div>
                )}
                {evidenceData.has_stale_evidence && (
                  <div className="alert alert-warn">
                    <strong>Stale evidence flagged:</strong> {evidenceData.stale_evidence_ids.length}{' '}
                    record(s) older than 180 days.
                  </div>
                )}
                {evidenceData.missing_claims.length > 0 && (
                  <div className="alert alert-warn">
                    <strong>Missing / Insufficient claims:</strong>{' '}
                    {evidenceData.missing_claims.join(', ')}
                  </div>
                )}

                <h3 style={{ fontSize: '0.85rem', marginTop: '1rem' }}>
                  Observed Facts ({evidenceData.observed_facts.length})
                </h3>
                {evidenceData.observed_facts.map((ev) => (
                  <div key={ev.id} className="evidence-card">
                    <div style={{ display: 'flex', justifyContent: 'space-between', gap: '0.4rem' }}>
                      <strong>{ev.claim_field}</strong>
                      <span className={statusBadgeClass(ev.status)}>{ev.status}</span>
                    </div>
                    <div style={{ marginTop: '0.25rem' }}>{ev.observed_value}</div>
                    <div className="muted" style={{ fontSize: '0.75rem', marginTop: '0.25rem' }}>
                      Source: <code>{ev.source_url_or_id}</code> ({ev.source_name}) · Retrieved:{' '}
                      {ev.retrieved_at.slice(0, 10)}
                    </div>
                  </div>
                ))}

                <h3 style={{ fontSize: '0.85rem', marginTop: '1rem' }}>
                  Derived Observations ({evidenceData.derived_observations.length})
                </h3>
                {evidenceData.derived_observations.length === 0 ? (
                  <p className="muted" style={{ fontSize: '0.8rem' }}>No derived observations.</p>
                ) : (
                  evidenceData.derived_observations.map((ev) => (
                    <div key={ev.id} className="evidence-card">
                      <strong>{ev.claim_field}</strong>: {ev.observed_value}
                      <div className="muted" style={{ fontSize: '0.75rem' }}>
                        <code>{ev.source_url_or_id}</code>
                      </div>
                    </div>
                  ))
                )}
              </div>
            )}

            {!drawerLoading && drawerTab === 'score' && scoreData && (
              <div>
                <div className="kv-grid" style={{ marginBottom: '0.9rem' }}>
                  <div className="kv-box">
                    <div className="kv-k">Total ICP Score</div>
                    <div className="kv-v">
                      {scoreData.total_score} / {scoreData.max_possible_score}
                    </div>
                  </div>
                  <div className="kv-box">
                    <div className="kv-k">Formula Version</div>
                    <div className="kv-v">
                      {scoreData.formula_version} ({scoreData.is_derived ? 'Derived' : 'Observed'})
                    </div>
                  </div>
                </div>

                <p className="muted" style={{ fontSize: '0.78rem' }}>
                  {scoreData.missing_input_policy}
                </p>

                {scoreData.factors.map((f) => (
                  <div key={f.factor} className="evidence-card">
                    <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                      <strong>{f.label}</strong>
                      <span>
                        <strong>{f.awarded_points}</strong> / {f.max_points} pts
                      </span>
                    </div>
                    <div className="muted" style={{ fontSize: '0.78rem', marginTop: '0.25rem' }}>
                      {f.rationale}
                    </div>
                  </div>
                ))}

                <h3 style={{ fontSize: '0.85rem', marginTop: '1rem' }}>
                  Signals ({scoreData.signals.length})
                </h3>
                {scoreData.signals.map((s) => (
                  <div key={s.id} className="evidence-card">
                    <div style={{ display: 'flex', justifyContent: 'space-between' }}>
                      <strong>{s.signal_type}</strong>
                      <span className={statusBadgeClass(s.polarity === 'positive' ? 'completed' : s.polarity === 'negative' ? 'failed' : 'partial')}>
                        {s.polarity}
                      </span>
                    </div>
                    <div style={{ marginTop: '0.2rem' }}>{s.summary}</div>
                    <div className="muted" style={{ fontSize: '0.74rem', marginTop: '0.2rem' }}>
                      Strength: {s.strength} · Reliability: {s.source_reliability} · Age:{' '}
                      {s.freshness_days}d
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export default App;
