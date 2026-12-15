const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

const source = fs.readFileSync(path.join(__dirname, '../omf/static/geoJsonMap/v3/modalFeatures.js'), 'utf8')
    .replace(/^(import|export) .*$/gm, '')

function getArchive(fetch) {
    const read = vm.runInNewContext(source + '\n_fetchFeederArchive', {
        fetch, FormData, document: { cookie: 'abc=1; _csrf_token=token' },
        gThisOwner: 'co-op', gThisModelName: 'Plan 1', gThisFeederName: 'A & B'
    })
    const live = { type: 'FeatureCollection', features: [{ properties: { length: '175' } }] }
    return read({ observableGraph: { getObservableExportData: () => live } })
}

test('map archive sends the live feeder, encoded path and CSRF token', async () => {
    const zip = await getArchive((url, options) => {
        assert.equal(url, '/exportFeeder/co-op/Plan%201/A%20%26%20B')
        assert.equal(options.method, 'POST')
        assert.equal(options.headers['X-CSRFToken'], 'token')
        assert.equal(JSON.parse(options.body.get('feederObjectJson')).features[0].properties.length, '175')
        return new Response('zip', { headers: { 'Content-Type': 'application/zip' } })
    })
    assert.equal(await zip.text(), 'zip')
})

test('map archive reports conversion errors and never downloads a sign-in page', async () => {
    await assert.rejects(getArchive(() => new Response('Invalid feeder', { status: 400 })), /Invalid feeder/)
    await assert.rejects(getArchive(() => new Response('<html>', { headers: { 'Content-Type': 'text/html' } })), /could not export/)
    await assert.rejects(getArchive(() => ({ redirected: true, headers: new Headers() })), /signed in/)
})
