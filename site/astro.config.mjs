// @ts-check
import { defineConfig } from 'astro/config';
import { loadEnv } from 'vite';
import starlight from '@astrojs/starlight';
import mdx from '@astrojs/mdx';
import tailwindcss from '@tailwindcss/vite';
import { satteri } from '@astrojs/markdown-satteri';
import { docLinks } from './scripts/doc-links.mjs';
import { analyticsTags, volentiLoader, volentiSnippet } from './src/lib/volenti.mjs';

const env = loadEnv(process.env.NODE_ENV ?? '', process.cwd(), 'PUBLIC_');
const ga4Id = env.PUBLIC_GA4_ID || process.env.PUBLIC_GA4_ID;

/** @type {import('@astrojs/starlight/types').HeadConfig} */
const analyticsHead = ga4Id
  ? [
      // Volenti asks for consent, and Google Analytics runs only once the
      // visitor allows Statistics, as on the landing pages (Analytics.astro).
      { tag: 'script', content: volentiSnippet },
      { tag: 'script', attrs: { src: volentiLoader, async: true } },
      ...analyticsTags(ga4Id).map((attrs) => ({ tag: 'script', attrs })),
      // Visitor actions as events; the same script runs on the landing pages.
      { tag: 'script', attrs: { type: 'module', src: '/scripts/events.js' } },
    ]
  : [];

// Fenced ```mermaid blocks become <pre class="mermaid"> before Expressive Code
// highlights code, so the page script can hand Mermaid the untouched source.
const mermaidFences = {
  name: 'mermaid-fences',
  code(node) {
    if (node.lang !== 'mermaid') return;
    return {
      type: 'paragraph',
      data: { hName: 'pre', hProperties: { className: ['mermaid'] } },
      children: [{ type: 'text', value: node.value }],
    };
  },
};

// Render those blocks as live diagrams on Starlight docs pages, in the current
// theme's palette, each in a viewer with zoom, pan and full screen.
/** @type {import('@astrojs/starlight/types').HeadConfig} */
const mermaidHead = [
  { tag: 'script', attrs: { type: 'module', src: '/scripts/mermaid.js' } },
];

// Links to a heading land on it after the web fonts arrive (as on the landing pages).
/** @type {import('@astrojs/starlight/types').HeadConfig} */
const anchorHead = [{ tag: 'script', attrs: { src: '/scripts/anchors.js' } }];

// Same faces as the landing pages; Starlight's theme already names them.
/** @type {import('@astrojs/starlight/types').HeadConfig} */
const fontHead = [
  { tag: 'link', attrs: { rel: 'preconnect', href: 'https://fonts.googleapis.com' } },
  { tag: 'link', attrs: { rel: 'preconnect', href: 'https://fonts.gstatic.com', crossorigin: true } },
  {
    tag: 'link',
    attrs: {
      rel: 'stylesheet',
      href: 'https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@400;500;600&display=swap',
    },
  },
];

// https://astro.build/config
export default defineConfig({
  site: 'https://istaryo.com',
  // The ADR index is docs/adr/README.md, so GitHub shows it in the folder.
  redirects: { '/adr': '/adr/readme/', '/ui-ux-review': '/dashboard/' },
  // Templates are written with HTML whitespace semantics; Astro 7's default
  // JSX rules would drop the spaces between inline elements and text.
  compressHTML: true,
  markdown: {
    processor: satteri({ mdastPlugins: [mermaidFences, docLinks] }),
  },
  vite: {
    plugins: [tailwindcss()],
  },
  integrations: [
    starlight({
      title: 'Istaryo',
      description: 'The independent intelligence platform. Persistent MCP memory for Claude Code, Cursor, Copilot, Codex and Cline — shared across tools, machines and teammates. Local retrieval and end-to-end encrypted workspace sync.',
      logo: { light: './public/logo-lockup.svg', dark: './public/logo-lockup-dark.svg', replacesTitle: true },
      social: [
        { icon: 'github', label: 'GitHub', href: 'https://github.com/alexandruleca/istaryo' },
      ],
      // The consent snippet first, before every other script, as Volenti asks.
      head: [...analyticsHead, ...anchorHead, ...fontHead, ...mermaidHead],
      customCss: ['./src/styles/starlight.css'],
      sidebar: [
        {
          label: 'Start',
          items: [
            { label: 'Installation', slug: 'installation' },
            { label: 'Dashboard', slug: 'dashboard' },
          ],
        },
        {
          label: 'Istaryo Imprint',
          items: [
            { label: 'Notes', slug: 'notes' },
            { label: 'Browser extension (preview)', slug: 'browser-extension' },
            { label: 'MCP tools', slug: 'mcp' },
            { label: 'Indexing and retrieval', slug: 'indexing-retrieval' },
            { label: 'Chunking', slug: 'chunking' },
            { label: 'Source memory', slug: 'source-memory' },
            { label: 'Tagging', slug: 'tagging' },
            { label: 'Embeddings', slug: 'embeddings' },
            { label: 'Audio ingestion', slug: 'audio-ingestion' },
          ],
        },
        {
          label: 'Istaryo Echo',
          items: [
            { label: 'Echo voice companion', slug: 'live-voice' },
          ],
        },
        {
          label: 'Istaryo Forge',
          items: [
            {
              label: 'Agents',
              items: [
                { label: 'Live', slug: 'agents/live' },
                { label: 'Needs you', slug: 'agents/needs-you' },
                { label: 'Board', slug: 'agents/board' },
                { label: 'Features', slug: 'agents/features' },
                { label: 'History', slug: 'agents/history' },
                { label: 'Mend', slug: 'agents/mend' },
                { label: 'Hosted Cursor sessions', slug: 'agents/hosted-cursor' },
              ],
            },
            { label: 'Skills and personas', slug: 'skills' },
            { label: 'The Board', slug: 'tasks' },
            {
              label: 'Dispatcher',
              items: [
                { label: 'Roles', slug: 'dispatcher/roles' },
                { label: 'Projects, folders and clones', slug: 'dispatcher/projects' },
                { label: 'Clients and sandboxes', slug: 'dispatcher/clients' },
                { label: 'Branches, base merges and worktrees', slug: 'dispatcher/worktrees' },
                { label: 'Pushing, Land and Blockers landing', slug: 'dispatcher/landing' },
                { label: 'Claims, stopping, failures and limits', slug: 'dispatcher/sessions' },
                { label: 'Refine', slug: 'dispatcher/refine' },
              ],
            },
          ],
        },
        {
          label: 'Istaryo Mesh',
          items: [
            { label: 'Artifacts and Public links', slug: 'artifacts' },
            { label: 'Sync', slug: 'sync' },
            { label: 'Public link channels', slug: 'public-link-channels' },
            { label: 'Devices', slug: 'devices' },
          ],
        },
        {
          label: 'Istaryo Core',
          items: [
            { label: 'HTTP API', slug: 'api' },
            { label: 'Workspaces', slug: 'workspaces' },
            { label: 'Queue', slug: 'queue' },
            { label: 'Secret redaction', slug: 'redaction' },
            { label: 'Local model selection', slug: 'local-model-selection' },
            { label: 'Local helper models', slug: 'local-models' },
            { label: 'Integrations', slug: 'integrations' },
            { label: 'Configuration', slug: 'configuration' },
            { label: 'Docker', slug: 'docker' },
            { label: 'Building from source', slug: 'building' },
            { label: 'Threat model', slug: 'threat-model' },
            { label: 'Security scanning', slug: 'security-scanning' },
            { label: 'CI runners', slug: 'ci-runners' },
          ],
        },
        {
          label: 'Architecture',
          items: [
            { label: 'Overview', slug: 'architecture' },
          ],
        },
        {
          label: 'Engineering',
          items: [
            { label: 'Documentation index', slug: 'readme' },
            { label: 'Benchmarks', slug: 'docs/benchmarks' },
            { label: 'Context budgets', slug: 'context-budgets' },
            { label: 'Platform validation', slug: 'platform-validation' },
            { label: 'Architecture decisions', slug: 'adr/readme' },
          ],
        },
        {
          label: 'Evaluation',
          items: [
            { label: 'Production-readiness scorecard', slug: 'evaluation/scorecard' },
            { label: 'Memory lifecycle', slug: 'evaluation/memory-lifecycle' },
            { label: 'Agent pilot', slug: 'evaluation/agent-pilot' },
            { label: 'Reliability under faults', slug: 'evaluation/reliability' },
            { label: 'Engineering baseline', slug: 'evaluation/baseline' },
            { label: 'Evaluation log', slug: 'evaluation/log' },
          ],
        },
        {
          label: 'Research and experiments',
          items: [
            { label: 'Voice and avatar feasibility', slug: 'voice-avatar-feasibility' },
            { label: 'LFM2.5-Audio experiment', slug: 'lfm-audio-prototype' },
          ],
        },
      ],
      components: {
        Header: './src/components/DocsHeader.astro',
        Footer: './src/components/DocsFooter.astro',
        ThemeProvider: './src/components/ThemeProvider.astro',
        ThemeSelect: './src/components/ThemeSelect.astro',
      },
      pagination: true,
      lastUpdated: true,
      disable404Route: true,
    }),
    mdx(),
  ],
});
