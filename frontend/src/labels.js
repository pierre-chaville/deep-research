// Display labels and formatting shared by the views. Values come from the backend's closed
// vocabularies (gene_research/models.py, gene_research/agents/records.py); unknown values are shown as is.

export const humanize = (value) => (typeof value === 'string' ? value.replaceAll('_', ' ') : value)

export const publicationLabels = {
  journal_article: 'Journal record',
  preprint: 'Preprint, not peer reviewed',
  registry: 'Registry record',
}

export const basisLabels = {
  human: 'Human',
  animal: 'Animal',
  cell: 'Cell-based',
  computational: 'Computational',
  mixed: 'Mixed evidence',
}

export const verdictLabels = {
  supported: 'Supported',
  contradicted: 'Contradicted',
  failed_replication: 'Failed replication',
  replicated: 'Replicated',
  no_replication_found: 'No replication found',
  methodological_concern: 'Methodological concern',
  translational_gap: 'Translational gap',
}

// Verdicts that question a claim get the amber treatment.
export const cautionVerdicts = new Set([
  'contradicted', 'failed_replication', 'no_replication_found', 'methodological_concern', 'translational_gap',
])

export const statusLabels = {
  finished: 'Finished',
  active: 'In progress',
  unfinished: 'Not finished',
}

export function identifierUrl(identifier) {
  if (typeof identifier !== 'string') return null
  const [scheme, ...rest] = identifier.split(':')
  const value = rest.join(':')
  if (/^NCT\d{8}$/.test(identifier)) return `https://clinicaltrials.gov/study/${identifier}`
  switch (scheme.toUpperCase()) {
    case 'PMID': return `https://pubmed.ncbi.nlm.nih.gov/${encodeURIComponent(value)}/`
    case 'DOI': return `https://doi.org/${value}`
    case 'PMCID': return `https://pmc.ncbi.nlm.nih.gov/articles/${encodeURIComponent(value)}/`
    case 'OPENALEX': return `https://openalex.org/${encodeURIComponent(value)}`
    case 'EU-CT': return `https://euclinicaltrials.eu/search-for-clinical-trials/?lang=en&EUCT=${encodeURIComponent(value)}`
    default: return null
  }
}

export function formatDate(value) {
  if (!value) return null
  const date = typeof value === 'number' ? new Date(value * 1000) : new Date(value)
  if (Number.isNaN(date.getTime())) return String(value)
  return date.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' })
}

export function formatDuration(seconds) {
  if (seconds == null || Number.isNaN(seconds)) return null
  if (seconds < 60) return `${Math.round(seconds)} s`
  const minutes = Math.floor(seconds / 60)
  return `${minutes} min ${Math.round(seconds % 60)} s`
}

export const formatCost = (value) => (value == null ? null : `$${Number(value).toFixed(value < 1 ? 4 : 2)}`)

export const percent = (fraction) => (fraction == null ? null : `${Math.round(fraction * 100)} %`)

export const dimensionLabels = {
  modality: 'Modality',
  endpoint_domain: 'Endpoint domain',
  study_design: 'Study design',
  evidence_basis: 'Evidence basis',
  publication_status: 'Publication status',
  age_group: 'Age group',
}

// A value of one of the vocabularies above, for display.
export function vocabularyLabel(dimension, value) {
  if (value == null) return null
  if (dimension === 'publication_status') return publicationLabels[value] ?? humanize(value)
  if (dimension === 'evidence_basis') return basisLabels[value] ?? humanize(value)
  return humanize(value)
}

// Weekly watch (gene_research/watch/): week, source and materiality event statuses.
export const weekStatusLabels = {
  finished: 'Finished',
  failed: 'A step failed',
  unfinished: 'Not finished',
}

export const sourceStatusLabels = {
  ok: 'ok',
  failed: 'failed',
  skipped: 'skipped',
  'not run': 'not run',
}

export const eventStatusLabels = {
  pending: 'Pending',
  escalated: 'Escalated to a research run',
  escalation_failed: 'Research run ended without an accepted report',
  skipped_budget: 'Not escalated: weekly budget reached',
  skipped_disabled: 'Not escalated: escalation disabled',
}

export const relationLabels = {
  challenges: 'Challenges (contradiction candidate)',
  reinforces: 'Reinforces',
  extends: 'Extends (no stored finding with the same key)',
  related: 'Related (significance not stated on one side, so not comparable)',
}
