// How evaluation checks and metrics (gene_research/evaluation.py) are described and compared.
import { formatCost, percent } from '../../labels.js'

const rate = (value) => (value == null ? 'not applicable' : percent(value))

// Each check: its wording given a threshold, and the measured value it was compared with.
export function describeCheck(key, expected, metrics) {
  const threshold = expected?.[key]
  if (key.startsWith('report_mentions:')) {
    return { label: `The report body mentions “${key.slice('report_mentions:'.length)}”`, actual: null }
  }
  const known = {
    min_ledger_entries: { label: `At least ${threshold ?? '?'} evidence ledger ${threshold === 1 ? 'entry' : 'entries'}`, actual: metrics.ledger_entries },
    min_adversarial_checks: { label: `At least ${threshold ?? '?'} critic ${threshold === 1 ? 'check' : 'checks'}`, actual: metrics.adversarial_checks },
    max_fabrication_rate: { label: `Fabrication rate at most ${threshold == null ? '?' : percent(threshold)}`, actual: rate(metrics.fabrication_rate) },
    min_citation_traceability: { label: `Citation traceability at least ${threshold == null ? '?' : percent(threshold)}`, actual: rate(metrics.citation_traceability) },
    max_cost_usd: { label: `Cost at most ${threshold == null ? '?' : formatCost(threshold)}`, actual: formatCost(metrics.cost_usd) ?? 'not recorded' },
    requires_checked_report: { label: 'The final report was checked and accepted', actual: metrics.report_accepted ? 'accepted' : 'not accepted' },
  }
  return known[key] ?? { label: key, actual: null }
}

// Metrics shown in the results table; `better` says which direction is an improvement.
export const tableMetrics = [
  { key: 'citation_traceability', label: 'Citation traceability', format: rate, better: 'higher' },
  { key: 'quote_match_rate', label: 'Quotes re-verified', format: rate, better: 'higher' },
  { key: 'fabrication_rate', label: 'Fabrication', format: rate, better: 'lower' },
  { key: 'coverage_rate', label: 'Sub-question coverage', format: rate, better: 'higher' },
  { key: 'label_completeness', label: 'Label completeness', format: rate, better: 'higher' },
  { key: 'cost_usd', label: 'Cost', format: (value) => formatCost(value) ?? 'not recorded', better: null },
]

// "better", "worse" or null compared with the previous score of the same scenario.
export function trend(metric, current, previous) {
  if (!metric.better || previous == null) return null
  const now = current.metrics[metric.key]
  const before = previous.metrics[metric.key]
  if (now == null || before == null || now === before) return null
  return (now > before) === (metric.better === 'higher') ? 'better' : 'worse'
}

// The UTC start time encoded in a run ID (20261223T211747Z-d442e1).
export function runStarted(runId) {
  const match = /^(\d{4})(\d{2})(\d{2})T(\d{2})(\d{2})(\d{2})Z/.exec(runId)
  return match ? `${match[1]}-${match[2]}-${match[3]}T${match[4]}:${match[5]}:${match[6]}Z` : null
}

// Coverage per sub-question: "covered", "evidence_gap", or a description of what is missing.
export const coverageLabels = {
  covered: 'covered',
  evidence_gap: 'searched; evidence gap recorded',
}
export const isCovered = (value) => value === 'covered' || value === 'evidence_gap'
