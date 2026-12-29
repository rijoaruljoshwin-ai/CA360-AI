/** Labels for both canonical backend statuses and the generic Part B statuses.
 * Keep unknown values visible for human review without guessing their meaning.
 */
const LABELS: ReadonlyMap<string, string> = new Map([
  ['VALUE_MISMATCH', 'Value mismatch'],
  ['MISSING_IN_2B', 'Missing in GSTR-2B'],
  ['MISSING_IN_BOOKS', 'Missing in purchase register'],
  ['INVALID_RECORD', 'Invalid record'],
  ['DUPLICATE_IN_BOOKS', 'Duplicate in books'],
  ['DUPLICATE_IN_2B', 'Duplicate in GSTR-2B'],
  ['AMBIGUOUS_MATCH', 'Ambiguous match'],
  ['DUPLICATE', 'Duplicate'],
  ['MATCHED', 'Matched'],
])

export function getStatusMeta(status: string): {label: string; isKnown: boolean} {
  const known = LABELS.get(status)
  return known === undefined
    ? {label: `Unknown status (${status || 'UNSPECIFIED'})`, isKnown: false}
    : {label: known, isKnown: true}
}
