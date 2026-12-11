const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

function reportScript(model, contains) {
	const html = fs.readFileSync(path.join(__dirname, '../omf/models', model + '.html'), 'utf8')
	return Array.from(html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g), match => match[1])
		.find(script => script.includes(contains))
}

test('owner cash flow labels returns and shows multiple IRRs without losing saved results', () => {
	const script = reportScript('solarFinancial', 'function formatReturn')
	const allOutputData = {ROI: .2, IRR: .1, NPV: -5, lifeEnergySales: 0,
		netCashFlow: [-100, 230, -132], lifeGenerationDollars: [0, 0, 0]}
	function render(outputs) {
		const cells = {}
		vm.runInNewContext(script, {allInputData: {lifeSpan: 2}, allOutputData: outputs,
			gebi: id => cells[id] ??= {}, delimitNumbers: String})
		return cells
	}
	assert.equal(render(allOutputData).ROI.textContent, '20.00%')
	assert.equal(render(allOutputData).IRR.textContent, '10.00%')
	assert.equal(render({...allOutputData, IRR: null, irrRates: []}).IRR.textContent, 'N/A')
	assert.equal(render({...allOutputData, irrRates: [.1, .2]}).IRR.textContent, 'Multiple rates (10.00%, 20.00%)')
})
