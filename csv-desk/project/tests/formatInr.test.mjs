import {test} from 'node:test'
import assert from 'node:assert/strict'
import {formatInr} from '../src/components/gst/formatInr.ts'
test('Indian digit grouping and exact large amounts',()=>{
  assert.equal(formatInr('23000.00'),'₹23,000.00')
  assert.equal(formatInr('123456789012345678901.09'),'₹12,34,56,78,90,12,34,56,78,901.09')
  assert.equal(formatInr('-5000.25'),'−₹5,000.25')
  assert.equal(formatInr('0.00'),'₹0.00')
  assert.equal(formatInr(null),'Unavailable')
})

test('unavailable and malformed amounts are not rendered as money',()=>{
  for(const v of [undefined,null,'','not available','100','1.2','1,000.00',' 1.00 ',0,NaN]) {
    assert.equal(formatInr(v),'Unavailable')
  }
})

test('normalizes negative zero without changing nonzero paise',()=>{
  assert.equal(formatInr('-0.00'),'₹0.00')
  assert.equal(formatInr('-000.00'),'₹0.00')
  assert.equal(formatInr('-000.01'),'−₹0.01')
  assert.equal(formatInr('00000123456.01'),'₹1,23,456.01')
})

test('fixed decimal formatting at integer-paise and storage boundaries',()=>{
  assert.equal(formatInr('90071992547409.93'),'₹9,00,71,99,25,47,409.93')
  assert.equal(formatInr('92233720368547758.07'),'₹92,23,37,20,36,85,47,758.07')
  assert.equal(formatInr('-92233720368547758.08'),'−₹92,23,37,20,36,85,47,758.08')
  assert.equal(formatInr('0.01'),'₹0.01')
  assert.equal(formatInr('-0.01'),'−₹0.01')
  for(const amount of ['1e10','Infinity','NaN','1.000','+1.00','0.01\n']) {
    assert.equal(formatInr(amount),'Unavailable')
  }
})
