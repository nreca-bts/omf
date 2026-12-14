const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

const page = vm.createContext({atob, document: {readyState: 'loading', addEventListener() {}}})
vm.runInContext(fs.readFileSync(path.join(__dirname, '../omf/static/js/omf.js'), 'utf8'), page)

test('saved Plotly.py vectors recover negative values and leave gaps for NaN', () => {
	const trace = {type: 'scatter', x: {dtype: 'i2', bdata: '9v8AAH8A'},
		y: {dtype: 'f8', bdata: 'AAAAAAAA9D8AAAAAAAD4fwAAAAAAAAzA'}}
	const saved = JSON.stringify({data: [trace], layout: {title: 'Saved chart'}})
	const figure = page.parsePlotlyFigure(saved)
	assert.deepEqual([...figure.data[0].x], [-10, 0, 127])
	assert.deepEqual([...figure.data[0].y], [1.25, null, -3.5])
	assert.equal(figure.layout.title, 'Saved chart')
})

test('plain traces, nested matrices and unsupported or damaged vectors pass through', () => {
	const traces = [{type: 'bar', x: ['A', 'B'], y: [3, 4]}]
	const figure = {data: [...traces, {x: {dtype: 'i2', bdata: 'AAAAAA==', shape: '1, 2'},
		y: {dtype: 'f8', bdata: 'AA=='}}, {x: {dtype: 'unsupported', bdata: 'AA=='}}]}
	for (const value of [traces, figure, null]) {
		const saved = JSON.stringify(value)
		assert.equal(JSON.stringify(page.parsePlotlyFigure(saved)), saved)
	}
})
