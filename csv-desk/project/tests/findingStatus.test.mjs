import {test} from 'node:test'
import assert from 'node:assert/strict'
import {getStatusMeta} from '../src/components/gst/findingStatus.ts'

test('recognizes all current engine and generic Part B statuses',()=>{
  const expected={
    MATCHED:'Matched', VALUE_MISMATCH:'Value mismatch', MISSING_IN_2B:'Missing in GSTR-2B',
    MISSING_IN_BOOKS:'Missing in purchase register', DUPLICATE:'Duplicate',
    DUPLICATE_IN_BOOKS:'Duplicate in books', DUPLICATE_IN_2B:'Duplicate in GSTR-2B',
    AMBIGUOUS_MATCH:'Ambiguous match', INVALID_RECORD:'Invalid record'
  }
  for(const [status,label] of Object.entries(expected)) {
    assert.deepEqual(getStatusMeta(status),{label,isKnown:true})
  }
})

test('preserves unknown status and rejects inherited object keys',()=>{
  for(const status of ['MANUAL_HOLD','constructor','__proto__','toString']) {
    assert.deepEqual(getStatusMeta(status),{label:`Unknown status (${status})`,isKnown:false})
  }
  assert.deepEqual(getStatusMeta(''),{label:'Unknown status (UNSPECIFIED)',isKnown:false})
})
