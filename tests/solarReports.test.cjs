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
	const allOutputData = {ROI: .2, IRR: .1, NPV: -.3406411, lifeEnergySales: 0,
		netCashFlow: [-100, 230, -132], lifeGenerationDollars: [0, 0, 0]}
	function render(outputs) {
		const cells = {}
		vm.runInNewContext(script, {allInputData: {lifeSpan: 2}, allOutputData: outputs,
			gebi: id => cells[id] ??= {}, delimitNumbers: String})
		return cells
	}
	assert.equal(render(allOutputData).NPV.textContent, '-$0.34')
	assert.equal(render(allOutputData).ROI.textContent, '20.00%')
	assert.equal(render(allOutputData).IRR.textContent, '10.00%')
	assert.equal(render({...allOutputData, IRR: null, irrRates: []}).IRR.textContent, 'N/A')
	assert.equal(render({...allOutputData, irrRates: [.1, .2]}).IRR.textContent, 'Multiple rates (10.00%, 20.00%)')
})

test('utility diagram shows production expense and reverses net exports independently of bills', () => {
	const script = reportScript('solarCashflow', 'avgSolarBill')
	const Solar = {patCapital: 1, losses: 1000, totalKWhPurchased: -4000, costPurchasedPower: -320,
		powerProExpense: 45000, otherElecRevenue: 3000, solarResSold: -6000, solarResRev: 5, resNonSolarKWhSold: 0,
		resNonSolarRev: 0, nonResKWhSold: 1000, nonResRev: 80, annualSolarGen: 9500, costSolarGen: 855}
	const fields = {}
	const gebi = id => fields[id] ??= {style: {markerEnd: id.includes('Cash') ? 'green' : 'orange'}}
	vm.runInNewContext(script, {allOutputData: {Solar, BAU: {nonPowerCosts: 1, costofService: .1}},
		gebi, delimitNumbers: String})
	assert.equal(gebi('productionCashLabel').textContent, '$45000')
	assert.equal(gebi('otherRevenueCashLabel').textContent, '$3000')
	assert.equal(gebi('commConCashLabel').textContent, '$80')
	assert.equal(gebi('gtEnergyLink').style.markerStart, 'orange')
	assert.equal(gebi('gtCashLink').style.markerStart, 'green')
	assert.equal(gebi('solarConEnergyLink').style.markerStart, 'orange')
	assert.equal(gebi('solarConEnergyLink').style.markerEnd, 'none')
	assert.equal(gebi('solarConCashLink').style.markerEnd, 'green')
	assert.equal(gebi('nonSolarConEnergyLink').style.display, 'none')
})
