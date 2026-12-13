const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const costs = vm.createContext({})
vm.runInContext(fs.readFileSync(path.join(__dirname, '../omf/static/js/gridlabMultiCosts.js'), 'utf8'), costs)

test('constant 1 kW load costs the same per year for minute, hour and day samples', () => {
	for (const hours of [1/60, 1, 24]) {
		const n = Math.round(24/hours)
		const bill = costs.gridlabMultiBill(Array(n).fill('2026-01-01'), Array(n).fill(1000), hours, 0.1, 15)
		assert.ok(Math.abs(bill.energy - 2.4) < 1e-10)
		assert.equal(bill.capacity, 15)
		assert.ok(Math.abs(bill.annual - (876 + 180)) < 1e-8)
	}
})

test('partial calendar months count once each and exports earn no capacity credit', () => {
	const bill = costs.gridlabMultiBill(['2026-01-31', '2026-02-01', '2026-02-01'], [-1000, 2000, 4000], 1, 0.1, 15)
	assert.deepEqual([...bill.capacitySeries], [0, 30, 30])
	assert.equal(bill.capacity, 60)
	assert.ok(Math.abs(bill.energy - 0.5) < 1e-12)
	assert.ok(Math.abs(bill.annual - 1820) < 1e-8)
})

test('simple payback and cumulative savings follow the selected baseline', () => {
	const base = {capital: 300, annual: 1200}
	const study = {capital: 1300, annual: 1000}
	const result = costs.gridlabMultiSavings(base, study)
	assert.equal(result.payback, 5)
	assert.equal(result.firstYear, -800)
	assert.equal(result.cumulative[0], -1000)
	assert.equal(result.cumulative[5], 0)
	assert.equal(costs.gridlabMultiSavings(study, base).payback, 0)
	assert.equal(costs.gridlabMultiSavings(base, base).payback, 0)
	for (const annual of [1200, 1300])
		assert.equal(costs.gridlabMultiSavings(base, {...study, annual}).payback, null)
})
