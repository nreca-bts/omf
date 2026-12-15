const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

const omf = path.join(__dirname, '../omf')
const vendor = path.join(omf, 'static/vendor/plotly')
const bundle = 'plotly-2.35.3.min.js'

function pages() {
	const folders = ['models', 'templates', 'static/js'].map(folder => path.join(omf, folder))
	return folders.flatMap(folder => fs.readdirSync(folder).filter(name => /\.(html|js)$/.test(name))
		.map(name => path.join(folder, name)))
}

test('every page that draws Plotly charts loads the vendored 2.35.3 bundle', () => {
	assert.deepEqual(fs.readdirSync(vendor).sort(), ['LICENSE', bundle])
	assert.match(fs.readFileSync(path.join(vendor, bundle), 'utf8').slice(0, 200), /plotly\.js v2\.35\.3\b/)
	assert.match(fs.readFileSync(path.join(vendor, 'LICENSE'), 'utf8'), /^The MIT License/)
	const plotting = pages().filter(file => /\bPlotly\./.test(fs.readFileSync(file, 'utf8')))
	assert.equal(plotting.length, 10, plotting.join('\n'))
	for (const file of plotting) {
		const text = fs.readFileSync(file, 'utf8')
		const scripts = text.match(/<script[^>]*plotly[^>]*>/gi) || []
		assert.deepEqual(scripts, [`<script type="text/javascript" src="{{pathPrefix}}/static/vendor/plotly/${bundle}">`], file)
		// plotly.js 2 dropped Plotly.plot, Plotly.d3 and Plotly.Queue. The old bdata helper is gone too.
		assert.doesNotMatch(text, /Plotly\.(plot|d3|Queue)\b|parsePlotlyFigure/, file)
	}
	for (const file of pages()) {
		assert.doesNotMatch(fs.readFileSync(file, 'utf8'), /cdn\.plot\.ly|plotly-1\.\d/, file)
	}
})

// Older saved studies hold figures written by plotly.py 6 and later with whole-figure JSON, which stores numpy arrays as
// base64 typed arrays. These vectors are fig.to_json() output for int8 [0..4], float64 [1.25, 2.5, NaN, -3.5, 4],
// int16 [-10, 0, 127] and int16 [3, -2, 5]. The string titles are the form older layouts used, which 3.x no longer shows.
const savedFigure = {
	data: [
		{type: 'scatter', x: {dtype: 'i1', bdata: 'AAECAwQ='},
			y: {dtype: 'f8', bdata: 'AAAAAAAA9D8AAAAAAAAEQAAAAAAAAPh/AAAAAAAADMAAAAAAAAAQQA=='}},
		{type: 'bar', x: {dtype: 'i2', bdata: '9v8AAH8A'}, y: {dtype: 'i2', bdata: 'AwD+/wUA'}, xaxis: 'x2', yaxis: 'y2'},
	],
	layout: {title: 'Saved chart', xaxis: {title: 'Hour', domain: [0, 0.45]}, xaxis2: {domain: [0.55, 1]},
		yaxis2: {anchor: 'x2', title: {text: 'Power (kW)'}}},
}

async function launchOrSkip(t) {
	try {
		return await require('playwright').chromium.launch()
	} catch (error) {
		// The CI job installs no browser. The test above still checks every page's script tag there.
		t.skip('Playwright with Chromium is not available: ' + error.message.split('\n')[0])
		return null
	}
}

test('the bundle draws a saved figure with base64 typed arrays and string titles', async t => {
	const browser = await launchOrSkip(t)
	if (!browser) return
	try {
		const page = await browser.newPage()
		const errors = []
		page.on('pageerror', error => errors.push(error.message))
		await page.setContent('<div id="chart" style="width:800px;height:400px"></div>')
		await page.addScriptTag({path: path.join(vendor, bundle)})
		const drawn = await page.evaluate(async figure => {
			const gd = document.getElementById('chart')
			await Plotly.newPlot(gd, JSON.parse(figure))
			const text = selector => [...gd.querySelectorAll(selector)].map(node => node.textContent)
			return {
				version: Plotly.version,
				svg: gd.querySelectorAll('.main-svg').length,
				values: gd._fullData.map(trace => [Array.from(trace.x), Array.from(trace.y, y => Number.isNaN(y) ? 'NaN' : y)]),
				// A line breaks at a missing value, so the five points draw as two runs of two.
				lineRuns: [...gd.querySelectorAll('.scatterlayer path.js-line')].map(line => line.getAttribute('d').split('L').length),
				bars: gd.querySelectorAll('.barlayer .point').length,
				titles: [...text('.gtitle'), ...text('.xtitle'), ...text('.y2title')],
			}
		}, JSON.stringify(savedFigure))
		assert.deepEqual(errors, [])
		assert.equal(drawn.version, '2.35.3')
		assert.ok(drawn.svg > 0)
		assert.deepEqual(drawn.values, [[[0, 1, 2, 3, 4], [1.25, 2.5, 'NaN', -3.5, 4]], [[-10, 0, 127], [3, -2, 5]]])
		assert.deepEqual(drawn.lineRuns, [2, 2])
		assert.equal(drawn.bars, 3)
		assert.deepEqual(drawn.titles, ['Saved chart', 'Hour', 'Power (kW)'])
	} finally {
		await browser.close()
	}
})

test('omf.css keeps each chart as tall as its figure on a page without a doctype', async t => {
	const browser = await launchOrSkip(t)
	if (!browser) return
	try {
		const page = await browser.newPage({viewport: {width: 1000, height: 900}})
		// Content without a doctype renders in quirks mode, like the model pages. There, plotly.js 2's inline
		// height: 100% on .plot-container takes the window's height unless omf.css overrides it.
		await page.setContent('<div id="chart" style="width:800px"></div>')
		await page.addStyleTag({path: path.join(omf, 'static/css/omf.css')})
		await page.addScriptTag({path: path.join(vendor, bundle)})
		const sizes = await page.evaluate(async () => {
			const gd = document.getElementById('chart')
			await Plotly.newPlot(gd, [{y: [1, 3, 2]}], {height: 300})
			return {mode: document.compatMode, chart: Math.round(gd.getBoundingClientRect().height)}
		})
		assert.equal(sizes.mode, 'BackCompat')
		assert.equal(sizes.chart, 300)
	} finally {
		await browser.close()
	}
})
