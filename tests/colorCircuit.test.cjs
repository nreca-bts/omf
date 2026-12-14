const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const Papa = require('../omf/static/geoJsonMap/v3/lib/papaparse.js')
const chroma = require('../omf/static/geoJsonMap/v3/lib/chroma.js')

// Use the standalone editor's script format (omf.solvers.geo.map_omd).
const source = fs.readFileSync(path.join(__dirname, '../omf/static/geoJsonMap/v3/colorModal.js'), 'utf8')
const ColorFile = vm.runInNewContext(source.replace(/^(import|export) .*$/gm, '') + '\nColorFile', { Papa, chroma })

test('short color CSVs preserve bus names and zero readings through upload and reload', () => {
    for (const newline of ['\n', '\r\n']) {
        const csv = ['bus,kW', '001,0', '002,1.5', ''].join(newline)
        const parsed = ColorFile.parseCsv(csv)
        assert.deepEqual(parsed.errors, [])
        assert.deepEqual(parsed.data, [['bus', 'kW'], ['001', 0], ['002', 1.5]])
        const file = new ColorFile('readings.csv')
        file.createColorMaps(Papa.unparse(parsed.data))
        const readings = file.getColorMaps()[1].getColorMapping()
        assert.equal(readings['001'].value, 0)
        assert.equal(readings['002'].value, 1.5)
        assert.notEqual(readings['001'].color.hex(), readings['002'].color.hex())
    }
})

test('single-column color files still report a delimiter error', () => {
    const parsed = ColorFile.parseCsv('bus\n001\n')
    assert.equal(parsed.errors[0].code, 'UndetectableDelimiter')
})
