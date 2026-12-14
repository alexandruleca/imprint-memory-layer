// Demo data for site-shots.spec.ts, the website's dashboard screenshots: four
// made-up projects (imprint, billing-engine, web-dashboard, infrastructure)
// in the shapes imprint/api.py serves. Nothing here comes from a real store.

const HOUR = 3600;
const DAY = 86400;

// Project colours as build_graph_scope gives them (_project_color in
// imprint/cli_viz.py: md5 of the name over PROJECT_COLORS).
export const PROJECTS: [string, number, string][] = [
  ['imprint', 4812, '#f472b6'],
  ['billing-engine', 2356, '#fbbf24'],
  ['web-dashboard', 1947, '#34d399'],
  ['infrastructure', 873, '#60a5fa'],
];

// Each topic with its memories per project; the overview links a topic to
// the (at most) three projects holding most of it.
const TOPICS: [string, Record<string, number>][] = [
  ['qdrant', { imprint: 1310, infrastructure: 262 }],
  ['embeddings', { imprint: 700, 'web-dashboard': 50 }],
  ['retrieval', { imprint: 640 }],
  ['chunking', { imprint: 560, 'web-dashboard': 30 }],
  ['mcp-tools', { imprint: 520 }],
  ['sync', { imprint: 480, 'web-dashboard': 70 }],
  ['queue', { imprint: 450 }],
  ['workspaces', { imprint: 420, 'web-dashboard': 90 }],
  ['tagging', { imprint: 410 }],
  ['desktop', { imprint: 380 }],
  ['installers', { imprint: 350, infrastructure: 40 }],
  ['hooks', { imprint: 300, 'web-dashboard': 60 }],
  ['react', { 'web-dashboard': 520, imprint: 260 }],
  ['components', { 'web-dashboard': 480 }],
  ['forms', { 'web-dashboard': 300, 'billing-engine': 40 }],
  ['charts', { 'web-dashboard': 260 }],
  ['routing', { 'web-dashboard': 210 }],
  ['a11y', { 'web-dashboard': 210, imprint: 90 }],
  ['i18n', { 'web-dashboard': 180, imprint: 120 }],
  ['testing', { imprint: 400, 'billing-engine': 380, 'web-dashboard': 260 }],
  ['api-design', { 'billing-engine': 300, 'web-dashboard': 140, imprint: 80 }],
  ['caching', { 'web-dashboard': 150, imprint: 120, 'billing-engine': 90 }],
  ['auth', { 'billing-engine': 340, 'web-dashboard': 220, infrastructure: 90 }],
  ['ci', { imprint: 220, infrastructure: 190, 'web-dashboard': 80 }],
  ['docker', { infrastructure: 340, imprint: 180 }],
  ['postgres', { 'billing-engine': 420, infrastructure: 160 }],
  ['security', { infrastructure: 210, 'billing-engine': 160, imprint: 60 }],
  ['payments', { 'billing-engine': 620 }],
  ['invoicing', { 'billing-engine': 330 }],
  ['webhooks', { 'billing-engine': 280 }],
  ['migrations', { 'billing-engine': 260, infrastructure: 70 }],
  ['ledger', { 'billing-engine': 240 }],
  ['idempotency', { 'billing-engine': 210 }],
  ['refunds', { 'billing-engine': 190 }],
  ['rate-limiting', { 'billing-engine': 120, infrastructure: 60 }],
  ['terraform', { infrastructure: 310 }],
  ['monitoring', { infrastructure: 250, 'billing-engine': 90 }],
  ['helm', { infrastructure: 230 }],
  ['backups', { infrastructure: 170, 'billing-engine': 60 }],
  ['secrets', { infrastructure: 140, imprint: 40 }],
];

/** The overview scope (GET /api/graph?scope=root), as build_graph_scope builds it. */
export function overviewGraph() {
  const nodes = [
    ...PROJECTS.map(([name, count, color]) => ({ id: `proj:${name}`, kind: 'project', label: name, count, color })),
    ...TOPICS.map(([name, per]) => ({
      id: `topic:${name}`, kind: 'topic', label: name, color: '#a78bfa',
      count: Object.values(per).reduce((sum, n) => sum + n, 0),
    })),
  ];
  const edges = TOPICS.flatMap(([name, per]) => Object.entries(per).map(([project, weight]) => ({
    id: `relates:proj:${project}->topic:${name}`, source: `proj:${project}`, target: `topic:${name}`, weight, kind: 'relates',
  })));
  return { scope: 'root', center: '', nodes, edges };
}

const chunk = (id: string, label: string, type: string, index: number) => ({
  id, label, type, chunk_index: index, content: label,
  tags: { lang: 'markdown', layer: 'docs', kind: 'source', domain: [], topics: ['qdrant'] },
});

/** GET /api/topic/qdrant: where the topic's memories come from. */
export function qdrantTopic() {
  const source = (path: string, project: string, chunks: number, title = '') => ({
    source: path, project, source_type: title ? 'conversation' : 'file', title,
    chunks: Array.from({ length: chunks }, (_, i) => chunk(`${path}#${i}`, `${title || path} #${i}`, 'finding', i)),
  });
  const sources = [
    source('conversation/5d2e8b41-9c7a-4f13-b0e6-1a7f3c9d2e58', 'imprint', 18, 'Why did we move Qdrant to server mode?'),
    source('imprint/imprint/vectorstore.py', 'imprint', 16),
    source('imprint/imprint/qdrant_runner.py', 'imprint', 12),
    source('imprint/docs/architecture.md', 'imprint', 9),
    source('conversation/a83f2d6c-0b4e-4e91-8c57-6d2b9f1e40a3', 'imprint', 8, 'imprint ingest fails with a Qdrant lock error'),
    source('infrastructure/helm/qdrant/values.yaml', 'infrastructure', 7),
    source('conversation/9b47c1e0-25fd-4a6e-9d3b-7c0e8a51f2d4', 'infrastructure', 6, 'Size the Qdrant volume for the staging cluster'),
    source('imprint/docs/embeddings.md', 'imprint', 5),
    source('infrastructure/terraform/modules/qdrant/main.tf', 'infrastructure', 4),
    source('imprint/tests/test_vectorstore.py', 'imprint', 3),
  ];
  return {
    topic: 'qdrant', project: null, total: 1572,
    projects: [['imprint', 1310], ['infrastructure', 262]], sources, source_count: sources.length,
  };
}

// Search hits as GET /api/search returns them (MemoryNode).
const SEP_10 = Date.UTC(2026, 8, 10, 14, 32) / 1000;
const hit = (i: number, fields: { label: string; source: string; project?: string; type: string; match: string;
  similarity: number; hash: string; mtime: number; content: string; lang?: string }) => ({
  id: `qdrant-hit-${i}`, label: fields.label, content: fields.content, project: fields.project ?? 'imprint',
  source: fields.source, type: fields.type, chunk_index: i, match_type: fields.match, similarity: fields.similarity,
  source_hash: fields.hash, source_mtime: fields.mtime,
  tags: { lang: fields.lang ?? 'markdown', layer: 'docs', kind: 'source', domain: ['db'], topics: ['qdrant'] },
});

export const SEARCH_QUERY = 'why did we move Qdrant to server mode?';

export const SEARCH_HITS = [
  hit(0, {
    label: 'Decision: run Qdrant as an auto-spawned local daemon, not embedded mode.',
    source: 'conversation/5d2e8b41-9c7a-4f13-b0e6-1a7f3c9d2e58', type: 'decision', match: 'hybrid', similarity: 0.812,
    hash: 'b41f0c9e27d36a85', mtime: SEP_10, lang: 'conversation',
    content: 'Decision: run Qdrant as an auto-spawned local daemon, not embedded mode. The daemon listens on 127.0.0.1:6333 and every client talks to it over HTTP.\n'
      + 'Why: embedded mode (path=...) holds an exclusive on-disk lock, so the always-on MCP server, the Stop hook and `imprint ingest` could not open the store at the same time. '
      + 'The second client failed with "Storage folder is already accessed by another instance of Qdrant client".\n'
      + 'Trade-off: a pinned ~50 MB binary in data/qdrant-bin/ plus a ~50 MB resident process. Accepted, because server mode serializes writes internally and serves any number of concurrent readers over HTTP.\n'
      + 'Escape hatch: IMPRINT_QDRANT_NO_SPAWN=1 + IMPRINT_QDRANT_HOST to point at a self-managed or Docker Qdrant.',
  }),
  hit(1, {
    label: 'Embedded Qdrant (the `path=...` mode) is single-writer.', source: 'imprint/docs/architecture.md',
    type: 'architecture', match: 'hybrid', similarity: 0.774, hash: '7d0a3c51e98f2b46', mtime: SEP_10 - 9 * DAY,
    content: '## Concurrency: Auto-Spawned Local Server\n\nEmbedded Qdrant (the `path=...` mode) is single-writer. Only one process can hold the on-disk lock. '
      + 'That breaks the moment your MCP server, your hooks, and an `imprint ingest` all try to write at once. Imprint therefore starts one local Qdrant server and every process talks to it.',
  }),
  hit(2, {
    label: 'def ensure_running() -> tuple[str, int]:', source: 'imprint/imprint/qdrant_runner.py', type: 'pattern',
    match: 'semantic', similarity: 0.741, hash: 'e2c95b17a04d8f63', mtime: SEP_10 - 2 * DAY - 5 * HOUR, lang: 'python',
    content: 'def ensure_running() -> tuple[str, int]:\n    """Serialize first startup across CLI, API and MCP processes."""\n    if is_running():\n        return QDRANT_HOST, QDRANT_PORT\n'
      + '    directory = config.get_data_dir()\n    descriptor = os.open(directory / "qdrant-start.lock", os.O_RDWR | os.O_CREAT)',
  }),
  hit(3, {
    label: 'Bug: `imprint ingest` hit a Qdrant lock error while Claude Code was open.',
    source: 'conversation/a83f2d6c-0b4e-4e91-8c57-6d2b9f1e40a3', type: 'bug', match: 'hybrid', similarity: 0.733,
    hash: '41b8e6f0c2d97a35', mtime: SEP_10 - 12 * DAY, lang: 'conversation',
    content: 'Bug: `imprint ingest` hit a Qdrant lock error while Claude Code was open. Root cause: the MCP server held the embedded store\'s lock for its whole life. '
      + 'Fixed by moving every process to the local Qdrant server; ingest now runs while sessions search.',
  }),
  hit(4, {
    label: 'Int8 scalar quantization keeps the 1024-dim vectors in memory.', source: 'imprint/docs/adr/0063-qdrant-runs-as-a-local-daemon.md',
    type: 'decision', match: 'semantic', similarity: 0.702, hash: '9f3e1a7b5c80d246', mtime: SEP_10 - 9 * DAY,
    content: 'Int8 scalar quantization keeps the 1024-dim vectors in memory while the originals and the payload stay on disk, so a store of a few hundred thousand memories fits a laptop.',
  }),
  hit(5, {
    label: 'Run Qdrant as a StatefulSet with its own volume on staging.', source: 'infrastructure/helm/qdrant/values.yaml',
    project: 'infrastructure', type: 'finding', match: 'hybrid', similarity: 0.688, hash: 'c7a2d4e90b1f5836', mtime: SEP_10 + 20 * DAY, lang: 'yaml',
    content: 'Run Qdrant as a StatefulSet with its own 20 GiB volume on staging: the server mode the dashboard uses locally, so the same client code talks to both.',
  }),
];

/** GET /api/dashboard: the Home page's summary. */
export function dashboardSummary(now: number) {
  const months = ['2026-01', '2026-02', '2026-03', '2026-04', '2026-05', '2026-06', '2026-07', '2026-08', '2026-09', '2026-10', '2026-11', '2026-12'];
  const added = [310, 420, 380, 560, 690, 740, 820, 910, 1180, 1460, 1630, 878];
  return {
    workspace: 'default', total: 9988, project_count: 4, source_count: 1264, topic_count: 40, lang_count: 12,
    domain_count: 18, tag_pending: 0, added_7d: 412,
    projects: PROJECTS.map(([name, count]) => [name, count]),
    topics: [['qdrant', 1572], ['testing', 1040], ['payments', 620], ['retrieval', 640], ['embeddings', 750], ['auth', 650]]
      .sort((a, b) => (b[1] as number) - (a[1] as number)),
    types: [['finding', 4644], ['pattern', 2039], ['decision', 1168], ['architecture', 1150], ['bug', 805], ['milestone', 182]],
    langs: [['python', 2104], ['go', 1688], ['typescript', 1612], ['markdown', 1398], ['yaml', 742], ['sql', 503]],
    domains: [['api', 1824], ['db', 1532], ['ml', 1207], ['ui', 1088], ['auth', 873], ['payments', 812]],
    layers: [['api', 2410], ['ui', 1920], ['data', 1610], ['docs', 1380], ['tests', 1050], ['infra', 820]],
    timeline: months.map((month, i) => ({ month, count: added[i] })),
    recent: [
      { source: 'conversation/7c1e5a90-3f2b-4d8e-a6c1-2b9f0e4d7a13', title: 'Why does the refund webhook retry twice?', project: 'billing-engine', type: 'conversation', timestamp: now - 3 * 60, memories: 12 },
      { source: 'web-dashboard/src/app/invoices/page.tsx', title: '', project: 'web-dashboard', type: 'finding', timestamp: now - 26 * 60, memories: 6 },
      { source: 'infrastructure/terraform/modules/qdrant/main.tf', title: '', project: 'infrastructure', type: 'finding', timestamp: now - 2 * HOUR, memories: 4 },
    ],
    built_at: now, age: 0, stale: false, refreshing: false,
  };
}
