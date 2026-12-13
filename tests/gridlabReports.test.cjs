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

test('a single CVR hour has a visible marker and requires no second timestamp', () => {
	let chart
	const context = vm.createContext({
		allOutputData: {timeStamps: ['2011-01-01 00:00:00'], withCVRPower: [900], noCVRPower: [1000]},
		Highcharts: {setOptions() {}, Chart: function (options) { chart = options }}
	})
	vm.runInContext(reportScript('cvrDynamic', 'Highcharts.setOptions'), context)
	vm.runInContext(reportScript('cvrDynamic', 'powerData ='), context)
	assert.equal(chart.plotOptions.series.pointInterval, 3600000)
	for (const series of chart.series)
		assert.equal(series.marker?.enabled ?? chart.plotOptions.line.marker.enabled, true)
})

test('comparison charts preserve different collector start times and support legacy results', () => {
	const context = vm.createContext({
		document: {}, $: () => ({ready() {}}), Highcharts: {setOptions() {}},
		allInputData: {simLengthUnits: 'hours'},
		allOutputData: {timeStamps: ['2011-01-01 01:00:00 PST'],
			feeder_a: {chartStart: '2011-01-01 00:00:00 PST'}, feeder_b: {}}
	})
	vm.runInContext(reportScript('solarEngineering', 'function studyChart'), context)
	const first = context.studyChart('feeder_a').plotOptions.series
	const second = context.studyChart('feeder_b').plotOptions.series
	assert.equal(second.pointStart - first.pointStart, 3600000)
})
