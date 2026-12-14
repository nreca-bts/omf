const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

function renderTable(allOutputData) {
	const html = fs.readFileSync(path.join(__dirname, '../omf/models/microgridDesign.html'), 'utf8')
	const script = html.match(/<script type="text\/javascript">([\s\S]*?)<\/script>/)[1]
	const cells = Object.keys(allOutputData).map(id => ({id}))
	const context = {allOutputData, document: {getElementsByTagName: () => cells},
		window: {}, $: () => ({on() {}})}
	vm.runInNewContext(script + '\npopulateTables()', context)
	return Object.fromEntries(cells.map(cell => [cell.id, cell.innerHTML]))
}

test('microgrid tables distinguish a zero return from an unrecovered project', () => {
	const allOutputData = {irr1: .1, irr2: 0, irr3: null, paybackYears1: null, paybackYears2: 0,
		reductionElectricBillFraction1: null, netYearOneBill1: 845}
	assert.deepEqual(Object.values(renderTable(allOutputData)), ['10', '0', 'N/A', 'No payback', '0', 'N/A', '845'])
})

test('saved microgrid reports use average PV in the annual total for each site', () => {
	const saved = {totalElectricityProduced1: 18000, pvYearOneEnergyProduced1: 10000,
		pvAnnualEnergyProduced1: 9900, windAnnualEnergyProduced1: 8000,
		totalElectricityProduced2: 11000, pvAnnualEnergyProduced2: 0, dieselAnnualEnergyProduced2: 1000,
		totalElectricityProduced3: 12000}
	const cells = renderTable(saved)
	assert.equal(cells.totalElectricityProduced1, (17900).toLocaleString())
	assert.equal(cells.totalElectricityProduced2, (1000).toLocaleString())
	assert.equal(cells.totalElectricityProduced3, (12000).toLocaleString())
	assert.equal(saved.totalElectricityProduced1, 18000)
})
