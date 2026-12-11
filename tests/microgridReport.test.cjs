const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

test('microgrid tables distinguish a zero return from an unrecovered project', () => {
	const html = fs.readFileSync(path.join(__dirname, '../omf/models/microgridDesign.html'), 'utf8')
	const script = html.match(/<script type="text\/javascript">([\s\S]*?)<\/script>/)[1]
	const allOutputData = {irr1: .1, irr2: 0, irr3: null, paybackYears1: null, paybackYears2: 0,
		reductionElectricBillFraction1: null, netYearOneBill1: 845}
	const cells = Object.keys(allOutputData).map(id => ({id}))
	const context = {allOutputData, document: {getElementsByTagName: () => cells},
		window: {}, $: () => ({on() {}})}
	vm.runInNewContext(script + '\npopulateTables()', context)
	assert.deepEqual(cells.map(cell => cell.innerHTML), ['10', '0', 'N/A', 'No payback', '0', 'N/A', '845'])
})
