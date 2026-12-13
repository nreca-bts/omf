const {test} = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

test('stacked VBAT charts retain exports and align hourly power with energy limits', () => {
    const html = fs.readFileSync(path.join(__dirname, '../omf/models/vbatDispatch.html'), 'utf8')
    const charts = {}
    const context = vm.createContext({
        allOutputData: {dispatchDates: [], demand: [-15], demandAdjusted: [-10], gt_demand: [-20],
            VBenergy: [5], VBpower: [5], transformerThreshold: null},
        Highcharts: {Chart: function (options) { charts[options.chart.renderTo] = options }}
    })
    for (const [, script] of html.matchAll(/<script[^>]*>([\s\S]*?)<\/script>/g)) {
        if (script.includes('startUTC')) vm.runInContext(script, context)
    }
    for (const name of ['powerChart', 'demandChart']) {
        const {series, yAxis} = charts[name]
        assert.ok((yAxis.min ?? -Infinity) <= series[0].data[0])
    }
    assert.equal(charts.powerChart.yAxis.plotLines.length, 0)
    const {series, yAxis} = charts.vbatLimits
    assert.match(yAxis.title.text, /kWh/)
    for (const item of series) assert.equal(item.pointPlacement ?? 0, 0)
})
