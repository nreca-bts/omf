// Browser check of the GIS feeder editor's undo history, switch-aware trace, node clustering and result overlays, run against a live OMF server.
//
// Usage: start the web server (python omf/web.py serves http://127.0.0.1:5001), then run
//     node tests/manual_editor_browser.cjs [base URL]
// A server on another port must list that origin in web.ALLOWED_ORIGINS, or it refuses the script's POSTs.
// It needs the Playwright package with its Chromium browser and the test/test account. It is not part of "node --test", because it needs a
// server. It creates its own studies from public feeders, runs voltageDrop on one of them, and deletes them at the end.
//
// Every edit goes through the editor's own controls: popups, buttons, keyboard shortcuts and mouse drags. To find objects and read the circuit,
// the script serves the editor's main.js with one added line that puts the controller on window.__omf. It fails on any console error, page
// error, dialog or failed request to the OMF server.
const { chromium, request } = require('playwright')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')

const BASE = (process.argv[2] || 'http://127.0.0.1:5001').replace(/\/$/, '')
const MAIN_JS = fs.readFileSync(path.join(__dirname, '../omf/static/geoJsonMap/v3/main.js'), 'utf8')
const stamp = Date.now().toString(36)
const studies = { gld: 'editorCheckGld' + stamp, dss: 'editorCheckDss' + stamp, dss2: 'editorCheckDssCmd' + stamp, big: 'editorCheckBig' + stamp,
    result: 'editorCheckResult' + stamp }

function log(...args) { console.log('-', ...args) }

async function login() {
    const api = await request.newContext({ baseURL: BASE, extraHTTPHeaders: { Origin: BASE } })
    await api.get('/login_page')
    const token = async () => (await api.storageState()).cookies.find(c => c.name === '_csrf_token')?.value
    const response = await api.post('/login', { form: { username: 'test', password: 'test', _csrf_token: await token() }, maxRedirects: 0 })
    assert.ok([200, 302].includes(response.status()), 'login')
    const post = async (url) => {
        const r = await api.post(url, { headers: { 'X-CSRFToken': await token() }, form: { _csrf_token: await token() }, maxRedirects: 0 })
        assert.ok(r.status() < 400, `${url} returned ${r.status()}`)
    }
    return { api, post }
}

async function createStudies({ post }) {
    await post(`/newModel/voltageDrop/${studies.gld}`)
    for (const [study, feeder] of [[studies.dss, 'iowa240_in_Florida'], [studies.dss2, 'iowa240c2_working_coords.clean'],
        [studies.big, 'greensboro_NC_rural'], [studies.result, 'OMF_Norfork1_Calibrated']]) {
        await post(`/newModel/voltageDrop/${study}`)
        await post(`/loadFeeder/${encodeURIComponent(feeder)}/publicFeeders/${study}/1/public/test`)
    }
}

async function newPage(context, study, errors) {
    const page = await context.newPage()
    page.on('pageerror', e => errors.push(`${study}: page error: ${e.message}`))
    page.on('console', m => { if (m.type() === 'error') errors.push(`${study}: console error: ${m.text()}`) })
    // Leaflet cancels the map tiles it no longer needs while zooming. Only requests to the OMF server must succeed.
    page.on('requestfailed', r => { if (r.url().startsWith(BASE)) errors.push(`${study}: request failed: ${r.url()} ${r.failure().errorText}`) })
    page.on('dialog', d => { errors.push(`${study}: dialog: ${d.message()}`); d.dismiss() })
    return page
}

async function openEditor(context, study, errors) {
    const page = await newPage(context, study, errors)
    await page.goto(`${BASE}/displayMap/test/${study}/1`)
    // The editor saves the feeder as soon as it opens, then hides the loading box.
    await page.waitForFunction(() => window.__omf && !document.getElementById('modalInsert')?.classList.contains('visible'), null,
        { timeout: 300000 })
    return page
}

const circuit = page => page.evaluate(() => JSON.stringify(window.__omf.controller.observableGraph.getObservableExportData()))

// Center the map on a feature at zoom 19 and return its position on the screen.
async function pointOf(page, key, zoom = 19) {
    return page.evaluate(([key, zoom]) => {
        const { controller, LeafletLayer } = window.__omf
        const map = LeafletLayer.map
        const feature = controller.observableGraph.getObservable(key)
        const c = feature.getCoordinates()
        const [lon, lat] = feature.isLine() ? [(c[0][0] + c[1][0]) / 2, (c[0][1] + c[1][1]) / 2] : c
        map.closePopup()
        map.setView([lat, lon], zoom, { animate: false })
        const p = map.latLngToContainerPoint([lat, lon])
        const r = map.getContainer().getBoundingClientRect()
        return { x: r.left + p.x, y: r.top + p.y }
    }, [key, zoom])
}

// Click a feature and wait for its popup. The script only clicks nodes and lines that nothing else is drawn on top of.
async function openPopup(page, key) {
    const { x, y } = await pointOf(page, key)
    await page.mouse.click(x, y)
    const name = await page.evaluate(k => window.__omf.controller.observableGraph.getObservable(k).getProperty('name'), key)
    // A closed popup fades out for 200 ms and stays in the page until then. Wait until only the new one is left, so the script's clicks reach it.
    await page.waitForFunction(name => document.querySelectorAll('.leaflet-popup').length === 1 &&
        [...document.querySelectorAll('.leaflet-popup-content input')].some(i => i.value === name), name)
}

async function setPopupValue(page, property, value) {
    const input = page.locator(`.leaflet-popup-content tr:has(span[data-property-key="${property}"]) input`)
    await input.fill(value)
    await input.press('Enter')
}

// Nodes and lines that can be clicked: away from every other node, so the click reaches them.
async function pickFeatures(page) {
    return page.evaluate(() => {
        const graph = window.__omf.controller.observableGraph
        const nodes = graph.getObservables(f => f.isNode())
        const lonLat = f => f.getCoordinates()
        // About 4 m: a node's circle at zoom 19 covers no other node.
        const clear = ([x, y], self) => nodes.every(o => o === self || Math.hypot(lonLat(o)[0] - x, lonLat(o)[1] - y) > 0.00004)
        const alone = f => clear(lonLat(f), f)
        const middle = f => { const [[x1, y1], [x2, y2]] = f.getCoordinates(); return [(x1 + x2) / 2, (y1 + y2) / 2] }
        const plain = nodes.filter(f => f.getProperty('object') === 'node' && !f.isChild() && alone(f))
        const numeric = plain.filter(f => f.hasProperty('nominal_voltage') && Number.isFinite(Number(f.getProperty('nominal_voltage'))))
        const key = f => f.getProperty('treeKey', 'meta')
        const used = new Set()
        const take = (list, test = () => true) => { const f = list.find(f => !used.has(key(f)) && test(f)); used.add(key(f)); return key(f) }
        // A closed switch, or else a fuse, with something behind it, and the line that feeds it. Switching devices sit among many nodes, so the
        // script clicks the middle of each line, where no node is drawn.
        const type = f => String(f.getProperty('object')).split(':')[0]
        const switches = graph.getObservables(f => f.isLine() && ['switch', 'fuse'].includes(type(f)) &&
            String(f.hasProperty('status') ? f.getProperty('status') : '').toUpperCase() !== 'OPEN')
            .sort((a, b) => (type(a) === 'switch' ? 0 : 1) - (type(b) === 'switch' ? 0 : 1))
        // The nearest line upstream of the device. A trace visits features nearest first.
        const feeding = s => [...graph.trace(s, 'upstream')].find(u => u.isLine() && !u.isParentChildLine() && u !== s && clear(middle(u)))
        const sw = switches.find(s => clear(middle(s)) && graph.trace(s, 'downstream').size > 3 && feeding(s))
        return {
            move: take(plain), edit: take(numeric), remove: take(plain), bulk: [take(numeric), take(numeric)],
            switch: key(sw), switchFeeder: key(feeding(sw)), nodeCount: nodes.length,
        }
    })
}

async function undoRedoAndSave(page, api, study) {
    const feederFile = `/downloadModelData/test/${study}/${encodeURIComponent('Olin Barre Geo.omd')}`
    const savedBefore = await (await api.get(feederFile)).text()
    const picks = await pickFeatures(page)
    const states = [await circuit(page)]
    const changed = async (what) => {
        const now = await circuit(page)
        assert.notEqual(now, states.at(-1), `${what} changed the circuit`)
        states.push(now)
        log(what, '- undo button title:', await page.getAttribute('.undoControlButton[aria-label="Undo"]', 'title'))
    }
    // 1) Add a node from Edit > Add new objects.
    await page.click('#editMenu > button')
    await page.getByText('Add new objects', { exact: true }).click()
    await page.locator('span.label:visible').filter({ hasText: /^Nodes: \d+$/ }).click()
    const component = page.locator('.featureDropdownDiv > button').filter({ has: page.locator('span.label > div > div:first-child', { hasText: /^node$/ }) }).first()
    await component.click()
    await page.locator('.featureDropdownDiv .contentdiv.-expanded').getByText('Add a node').click()
    const addAt = await pointOf(page, picks.move, 17)
    await page.mouse.click(addAt.x + 120, addAt.y + 90)
    await changed('add a node')
    // 2) Drag a node.
    const from = await pointOf(page, picks.move)
    await page.mouse.move(from.x, from.y)
    await page.mouse.down()
    await page.mouse.move(from.x + 40, from.y + 30, { steps: 10 })
    await page.mouse.up()
    await changed('drag a node')
    // 3) Edit a property in a popup.
    await openPopup(page, picks.edit)
    await setPopupValue(page, 'nominal_voltage', '7300')
    await page.keyboard.press('Escape')
    await changed('edit a property')
    // 4) Delete a node with the popup's trash can.
    await openPopup(page, picks.remove)
    await page.click('.leaflet-popup-content button[title="Delete object"]')
    await changed('delete a node')
    // 5) Bulk edit two nodes selected with "± Select".
    for (const key of picks.bulk) {
        await openPopup(page, key)
        await page.click('.leaflet-popup-content button:has-text("± Select")')
    }
    await page.selectOption('#multiselectInsert select', 'nominal_voltage')
    await page.fill('#multiselectInsert input[type="number"]', '12470')
    await page.click('#multiselectInsert button:has-text("Apply to 2")')
    await changed('bulk edit 2 nodes')
    // Undo all five with the keyboard and the button, checking each step.
    await page.evaluate(() => document.activeElement?.blur())
    for (let i = 4; i >= 0; i--) {
        if (i % 2) await page.keyboard.press('Control+z')
        else await page.click('.undoControlButton[aria-label="Undo"]')
        assert.equal(await circuit(page), states[i], `undo to state ${i}`)
    }
    assert.equal(await page.isDisabled('.undoControlButton[aria-label="Undo"]'), true)
    // Save, then fetch the saved feeder: it must equal the feeder as saved when the editor opened.
    await page.evaluate(() => document.getElementById('saveDiv').click())
    await page.waitForFunction(() => !document.getElementById('modalInsert').classList.contains('visible'))
    const savedAfter = await (await api.get(feederFile)).text()
    assert.deepEqual(JSON.parse(savedAfter), JSON.parse(savedBefore), 'the saved circuit after undo equals the original')
    assert.equal(savedAfter, savedBefore, 'the saved file is byte for byte the original')
    log('after five undos and File > Save, the server copy equals the original')
    // Redo all five with each shortcut and the button.
    const redo = ['Control+Shift+z', 'Control+y', null, 'Control+Shift+z', null]
    for (let i = 1; i <= 5; i++) {
        if (redo[i - 1]) await page.keyboard.press(redo[i - 1])
        else await page.click('.undoControlButton[aria-label="Redo"]')
        assert.equal(await circuit(page), states[i], `redo to state ${i}`)
    }
    assert.equal(await page.isDisabled('.undoControlButton[aria-label="Redo"]'), true)
    log('redo restored all five edits')
    return picks
}

// Open an item of the editor's Edit menu, and close the modal that an item opens by clicking outside it.
async function editMenu(page, item) {
    if (!(await page.locator('#editMenu > :last-child.-expanded').count())) await page.click('#editMenu > button')
    await page.getByText(item, { exact: true }).click()
}
const closeModal = page => page.locator('#modalInsert').click({ position: { x: 5, y: 5 } })

async function selectionText(page) {
    return page.evaluate(() => [...document.querySelectorAll('#multiselectInsert > *')].map(e => e.textContent).join(' | '))
}

async function traceGridlabd(page, picks) {
    const name = await page.evaluate(k => window.__omf.controller.observableGraph.getObservable(k).getProperty('name'), picks.switch)
    await openPopup(page, picks.switch)
    await setPopupValue(page, 'status', 'OPEN')
    await page.keyboard.press('Escape')
    const expected = await page.evaluate(([from]) => {
        const graph = window.__omf.controller.observableGraph
        const start = graph.getObservable(from)
        const count = set => [...set].filter(f => !f.isParentChildLine()).length
        return { stop: count(graph.trace(start, 'downstream', { respectSwitches: true })), through: count(graph.trace(start, 'downstream')) }
    }, [picks.switchFeeder])
    assert.ok(expected.through > expected.stop, 'the open switch has equipment behind it')
    await openPopup(page, picks.switchFeeder)
    assert.equal(await page.isChecked('.leaflet-popup-content .circuitTraceOption input'), true, 'Stop at open devices is on by default')
    await page.click('.leaflet-popup-content button:has-text("Downstream")')
    let text = await selectionText(page)
    assert.ok(text.includes(`Stopped at 1 open device (red): ${name}`), text)
    const counted = t => t.match(/(\d+) nodes?, (\d+) lines?/).slice(1).map(Number).reduce((a, b) => a + b)
    assert.equal(counted(text), expected.stop)
    log(`downstream trace stops at open switch ${name}: ${expected.stop} objects instead of ${expected.through}`)
    await openPopup(page, picks.switchFeeder)
    await page.uncheck('.leaflet-popup-content .circuitTraceOption input')
    await page.click('.leaflet-popup-content button:has-text("Downstream")')
    text = await selectionText(page)
    assert.ok(text.includes('Follows line direction through open switches.'), text)
    assert.equal(counted(text), expected.through)
    await openPopup(page, picks.switchFeeder)
    await page.check('.leaflet-popup-content .circuitTraceOption input')
    await page.keyboard.press('Escape')
    await page.click('#multiselectInsert button:has-text("Clear")')
    await page.evaluate(() => document.activeElement?.blur())
    await page.keyboard.press('Control+z')
    assert.equal(await page.evaluate(k => window.__omf.controller.observableGraph.getObservable(k).getProperty('status'), picks.switch), 'CLOSED')
}

async function clustering(page, picks) {
    const counts = () => page.evaluate(() => {
        const { LeafletLayer } = window.__omf
        return { plain: LeafletLayer.nodeLayers.getLayers().length, clustered: LeafletLayer.nodeClusterLayers.getLayers().length }
    })
    assert.equal(await page.getAttribute('.clusterControlButton', 'aria-pressed'), 'false', 'a 1,010-node feeder opens without clustering')
    await page.click('.clusterControlButton')
    assert.equal(await page.getAttribute('.clusterControlButton', 'aria-pressed'), 'true')
    let c = await counts()
    assert.equal(c.plain, 0)
    assert.ok(c.clustered >= picks.nodeCount - 1, JSON.stringify(c))
    await page.click('.leaflet-customControlDiv[title*="focus button"]')
    await page.waitForSelector('.marker-cluster')
    log(`clustering on: ${await page.locator('.marker-cluster').count()} clusters at the full-circuit zoom`)
    // A clustered node can still be found, opened and edited: search for it and use the pin, which zooms in and opens its popup. Take a plain
    // node that is hidden in a cluster once the zoom animation ends, and that no other node is drawn near at the editing zoom.
    picks.cluster = await (await page.waitForFunction(() => {
        const { controller, LeafletLayer } = window.__omf
        const nodes = controller.observableGraph.getObservables(f => f.isNode())
        const marker = f => Object.values(f.getObservers().find(o => o instanceof LeafletLayer).getLayer()._layers)[0]
        const clear = f => { const [x, y] = f.getCoordinates(); return nodes.every(o => o === f || Math.hypot(o.getCoordinates()[0] - x, o.getCoordinates()[1] - y) > 0.00004) }
        const found = nodes.find(f => f.getProperty('object') === 'node' && !f.isChild() && !LeafletLayer.map.hasLayer(marker(f)) && clear(f))
        return found?.getProperty('treeKey', 'meta')
    })).jsonValue()
    const name = await page.evaluate(k => window.__omf.controller.observableGraph.getObservable(k).getProperty('name'), picks.cluster)
    const onMap = () => page.evaluate(k => {
        const { controller, LeafletLayer } = window.__omf
        const group = controller.observableGraph.getObservable(k).getObservers().find(o => o instanceof LeafletLayer).getLayer()
        return LeafletLayer.map.hasLayer(Object.values(group._layers)[0])
    }, picks.cluster)
    assert.equal(await onMap(), false, 'the node is inside a cluster')
    await page.click('#editMenu > button')
    await page.getByText('Search objects...', { exact: true }).click()
    // The Search Objects tab: one criterion, name = <name>.
    const criterion = page.locator('tr:has(input.searchModalValueInput)')
    await criterion.locator('select[data-role="keySelect"]').selectOption('name')
    await criterion.locator('select[data-role="operatorSelect"]').selectOption('=')
    await criterion.locator('input.searchModalValueInput').fill(name)
    await page.locator('.searchModal:has(input.searchModalValueInput) button[title="Search objects"]').click()
    await page.locator('span.label:visible').filter({ hasText: /^Nodes: 1$/ }).click()
    await page.locator('.featureDropdownDiv > button').filter({ hasText: name }).first().click()
    await page.locator('.featureDropdownDiv .contentdiv.-expanded button[title="Zoom to object"]').first().click()
    await page.waitForFunction(name => [...document.querySelectorAll('.leaflet-popup-content input')].some(i => i.value === name), name)
    assert.equal(await onMap(), true)
    log('the search pin opened the popup of a node that was inside a cluster')
    // Trace while clustered, drag a node while clustered, and undo the drag.
    await page.click('.leaflet-popup-content button:has-text("Downstream")')
    assert.ok((await selectionText(page)).includes('Downstream from'))
    await page.click('#multiselectInsert button:has-text("Clear")')
    const before = await circuit(page)
    const from = await pointOf(page, picks.cluster)
    await page.mouse.move(from.x, from.y)
    await page.mouse.down()
    await page.mouse.move(from.x + 30, from.y - 20, { steps: 8 })
    await page.mouse.up()
    assert.notEqual(await circuit(page), before, 'a clustered node can be dragged at the editing zoom')
    await page.evaluate(() => document.activeElement?.blur())
    await page.keyboard.press('Control+z')
    assert.equal(await circuit(page), before)
    // Delete the node while clustered, toggle twice, and check that its marker never comes back (the 2024 defect).
    await page.evaluate(k => {
        const { controller, LeafletLayer } = window.__omf
        const group = controller.observableGraph.getObservable(k).getObservers().find(o => o instanceof LeafletLayer).getLayer()
        window.__deletedMarker = Object.values(group._layers)[0]
    }, picks.cluster)
    await openPopup(page, picks.cluster)
    await page.click('.leaflet-popup-content button[title="Delete object"]')
    await page.click('.clusterControlButton')
    await page.click('.clusterControlButton')
    await page.click('.clusterControlButton')
    assert.equal(await page.evaluate(() => window.__omf.LeafletLayer.map.hasLayer(window.__deletedMarker)), false)
    c = await counts()
    assert.equal(await page.getAttribute('.clusterControlButton', 'aria-pressed'), 'false')
    assert.equal(c.clustered, 0)
    assert.equal(c.plain, await page.evaluate(() => window.__omf.controller.observableGraph.getObservables(f => f.isNode()).length))
    log('a node deleted while clustered stays deleted after toggling clustering off and on')
    // Undo brings it back with clustering off.
    await page.evaluate(() => document.activeElement?.blur())
    await page.keyboard.press('Control+z')
    assert.equal(await page.evaluate(k => window.__omf.controller.observableGraph.hasObservable(k), picks.cluster), true)
}

// Multiselect, bulk edit, search highlights, a result overlay and a GeoJSON layer while nodes are clustered, and the undo shortcut after a
// check box.
async function clusteredOverlays(page) {
    const toggle = () => page.click('.clusterControlButton')
    await page.evaluate(() => { window.__omf.LeafletLayer.map.closePopup() })
    await toggle()
    assert.equal(await page.getAttribute('.clusterControlButton', 'aria-pressed'), 'true')
    await page.click('.leaflet-customControlDiv[title*="focus button"]')
    await page.waitForSelector('.marker-cluster')
    // Select every plain node through the Search Objects tab while they are clustered, then bulk edit and undo. The menu item closes the side
    // panel when it is already open on that tab.
    if (!(await page.locator('nav.js-nav--sideNav.open').count())) await editMenu(page, 'Search objects...')
    const criterion = page.locator('tr:has(input.searchModalValueInput)').first()
    await criterion.locator('select[data-role="keySelect"]').selectOption('object')
    await criterion.locator('select[data-role="operatorSelect"]').selectOption('=')
    await criterion.locator('input.searchModalValueInput').fill('node')
    await page.locator('.searchModal:has(input.searchModalValueInput) button:has-text("Select results")').first().click()
    const nodes = await page.evaluate(() => window.__omf.controller.observableGraph.getObservables(f => f.isNode() && f.getProperty('object') === 'node').length)
    assert.ok((await selectionText(page)).includes(`${nodes} nodes, 0 lines`), await selectionText(page))
    const circles = await page.evaluate(() => { let n = 0; window.__omf.LeafletLayer.map.eachLayer(l => { if (l instanceof L.CircleMarker && l.options.interactive === false) n++ }); return n })
    assert.equal(circles, nodes, 'the selection is drawn over the clusters')
    const before = await circuit(page)
    await page.selectOption('#multiselectInsert select', 'nominal_voltage')
    await page.fill('#multiselectInsert input[type="number"]', '7777')
    await page.click(`#multiselectInsert button:has-text("Apply to ${nodes}")`)
    assert.equal(await page.evaluate(() => window.__omf.controller.observableGraph.getObservables(f => f.isNode() && f.getProperty('object') === 'node')
        .every(f => f.getProperty('nominal_voltage') === '7777')), true)
    await page.evaluate(() => document.activeElement?.blur())
    await page.keyboard.press('Control+z')
    assert.equal(await circuit(page), before)
    log(`while clustered: selected ${nodes} nodes from search, bulk edited them and undid it`)
    // Search highlights on and off.
    await page.check('input[name="circuitDisplay"][value="displaySearch"]')
    await page.check('input[name="circuitDisplay"][value="displayCircuit"]')
    await page.click('#multiselectInsert button:has-text("Clear")')
    // A result overlay from Edit > Color circuit..., kept when clustering is turned off and on.
    const names = await page.evaluate(() => window.__omf.controller.observableGraph.getObservables(f => f.isNode() && f.getProperty('object') === 'node')
        .slice(0, 50).map(f => f.getProperty('name')))
    await editMenu(page, 'Color circuit...')
    await page.setInputFiles('#colorInput', { name: 'reviewColors.csv', mimeType: 'text/csv',
        buffer: Buffer.from('name,value\n' + names.map((n, i) => `${n},${i}`).join('\n') + '\n') })
    const row = page.locator('#colorModal tr:has-text("reviewColors.csv")')
    await row.locator('select').selectOption({ label: 'value (column 1)' })
    await row.locator('button:has-text("Color")').click()
    await closeModal(page)
    const fill = () => page.evaluate(n => {
        const { controller, LeafletLayer } = window.__omf
        const f = controller.observableGraph.getObservables(o => o.isNode() && o.getProperty('name') === n)[0]
        return Object.values(f.getObservers().find(o => o instanceof LeafletLayer).getLayer()._layers)[0].options.fillColor
    }, names[25])
    const colored = await fill()
    assert.ok(colored.startsWith('#'), colored)
    await toggle()
    await toggle()
    assert.equal(await fill(), colored)
    log('while clustered: the result overlay colors nodes, and keeps them through two toggles')
    // A GeoJSON layer from Edit > Add GeoJSON data..., still drawn after two toggles.
    const center = await page.evaluate(() => { const c = window.__omf.LeafletLayer.map.getCenter(); return [c.lng, c.lat] })
    await editMenu(page, 'Add GeoJSON data...')
    await page.setInputFiles('#geojsonInput', { name: 'reviewLayer.geojson', mimeType: 'application/geo+json', buffer: Buffer.from(JSON.stringify({
        type: 'FeatureCollection', features: [{ type: 'Feature', geometry: { type: 'Point', coordinates: center }, properties: { name: 'reviewPoint' } }] })) })
    const drawn = () => page.evaluate(() => { let n = 0; window.__omf.LeafletLayer.map.eachLayer(l => { if (l.feature?.properties?.name === 'reviewPoint') n++ }); return n > 0 })
    await page.waitForFunction(() => { let n = 0; window.__omf.LeafletLayer.map.eachLayer(l => { if (l.feature?.properties?.name === 'reviewPoint') n++ }); return n > 0 })
    await closeModal(page)
    await toggle()
    await toggle()
    assert.equal(await drawn(), true)
    log('while clustered: a GeoJSON layer stays on the map through two toggles')
    // Ctrl+Z works right after clicking a check box, which has no typing to undo.
    const key = await page.evaluate(() => window.__omf.controller.observableGraph.getObservables(f => f.isNode() && f.getProperty('object') === 'node')[0]
        .getProperty('treeKey', 'meta'))
    const unchanged = await circuit(page)
    await page.evaluate(k => { window.__omf.controller.setProperty([window.__omf.controller.observableGraph.getObservable(k)], 'nominal_voltage', '1234') }, key)
    await page.check('input[name="circuitDisplay"][value="displaySearch"]')
    await page.check('input[name="circuitDisplay"][value="displayCircuit"]')
    await page.keyboard.press('Control+z')
    assert.equal(await circuit(page), unchanged, 'Ctrl+Z after clicking a radio button')
    log('Ctrl+Z undoes right after clicking a radio button')
    await toggle()
}

// What a node or line looks like on the map: its color, and the reading in its result tooltip.
const overlayLook = (page, key) => page.evaluate(k => {
    const { controller, LeafletLayer } = window.__omf
    const feature = controller.observableGraph.getObservable(k)
    const path = Object.values(feature.getObservers().find(o => o instanceof LeafletLayer).getLayer()._layers)[0]
    return { color: feature.isNode() ? path.options.fillColor : path.options.color, reading: path.getTooltip()?.getContent()?.textContent ?? null }
}, key)

// With a result overlay on, delete a node and then a line from their popups and undo each with Ctrl+Z. Undo draws new layers for the features it
// puts back, and they must come back in their overlay colors with their readings, not in the editor's own colors.
async function overlayUndo(page) {
    const picks = await page.evaluate(() => {
        const graph = window.__omf.controller.observableGraph
        const nodes = graph.getObservables(f => f.isNode())
        const clear = ([x, y], self) => nodes.every(o => o === self || Math.hypot(o.getCoordinates()[0] - x, o.getCoordinates()[1] - y) > 0.00004)
        const middle = f => { const [[x1, y1], [x2, y2]] = f.getCoordinates(); return [(x1 + x2) / 2, (y1 + y2) / 2] }
        const name = f => f.getProperty('name')
        const key = f => f.getProperty('treeKey', 'meta')
        const plain = nodes.filter(f => f.getProperty('object') === 'node' && !f.isChild())
        const node = plain.find(f => clear(f.getCoordinates(), f))
        const line = graph.getObservables(f => f.isLine() && ['overhead_line', 'underground_line'].includes(f.getProperty('object')) &&
            ![f.getProperty('from'), f.getProperty('to')].includes(name(node)) && clear(middle(f)))[0]
        return { node: key(node), line: key(line), names: [name(node), name(line), ...plain.filter(f => f !== node).slice(0, 3).map(name)] }
    })
    await editMenu(page, 'Color circuit...')
    await page.setInputFiles('#colorInput', { name: 'reviewUndo.csv', mimeType: 'text/csv',
        buffer: Buffer.from('name,reading\n' + picks.names.map((n, i) => `${n},${i + 1}`).join('\n') + '\n') })
    // The modal lists one row per color file. reviewColors.csv from the check before is listed too.
    const row = page.locator('#colorModal .fileListTable tr', { hasText: 'reviewUndo.csv' })
    await row.locator('select').selectOption({ label: 'reading (column 1)' })
    await row.locator('button:has-text("Color")').click()
    await closeModal(page)
    for (const [what, key] of [['node', picks.node], ['line', picks.line]]) {
        const before = await overlayLook(page, key)
        assert.match(before.color, /^#[0-9a-f]{6}$/, `the ${what} has an overlay color`)
        assert.ok(before.reading.includes(' · reading = '), before.reading)
        await openPopup(page, key)
        await page.click('.leaflet-popup-content button[title="Delete object"]')
        assert.equal(await page.evaluate(k => window.__omf.controller.observableGraph.hasObservable(k), key), false, `the ${what} is deleted`)
        await page.evaluate(() => document.activeElement?.blur())
        await page.keyboard.press('Control+z')
        assert.deepEqual(await overlayLook(page, key), before, `the ${what} put back by undo keeps its overlay color and reading`)
        log(`with a result overlay on, a ${what} deleted and put back by undo keeps its overlay color ${before.color} and its reading`)
    }
    await page.selectOption('label.resultOverlay select', '')
}

// A model's result map of a feeder with more than 5,000 nodes: run voltageDrop on OMF_Norfork1_Calibrated from the model page and open its voltage
// map. The map opens colored by voltage, so it must open with grouping off and every node drawn in its result color. When grouping is turned on
// while the overlay is on, the clusters must not use the plugin's green, yellow and orange count colors next to the result legend.
async function largeResultMap(context, errors) {
    const page = await newPage(context, studies.result, errors)
    await page.goto(`${BASE}/model/test/${studies.result}`)
    await page.click('#runButton')
    // The model page reloads every 5 seconds until the run ends.
    await page.waitForSelector('#voltageMap iframe', { timeout: 600000 })
    const frame = await (await page.$('#voltageMap iframe')).contentFrame()
    await frame.waitForFunction(() => typeof LeafletLayer !== 'undefined' && LeafletLayer.clusterControl &&
        document.getElementById('legendInsert')?.childElementCount > 0, null, { timeout: 300000 })
    const state = await frame.evaluate(() => {
        let drawn = 0, colored = 0
        for (const group of LeafletLayer.nodeLayers.getLayers()) {
            const marker = Object.values(group._layers)[0]
            if (marker._map) drawn++
            if (/^#[0-9a-f]{6}$/.test(marker.options.fillColor)) colored++
        }
        return { clustering: LeafletLayer.clusterControl.isClustering(), nodes: LeafletLayer.nodeLayers.getLayers().length,
            inClusters: LeafletLayer.nodeClusterLayers.getLayers().length, drawn, colored, clusters: document.querySelectorAll('.marker-cluster').length,
            overlay: document.querySelector('label.resultOverlay select').value }
    })
    assert.ok(state.nodes > 5000, JSON.stringify(state))
    assert.equal(state.clustering, false, 'a result map opens with grouping off')
    assert.equal(await frame.getAttribute('.clusterControlButton', 'aria-pressed'), 'false')
    assert.equal(state.overlay, JSON.stringify(['voltageDropNodes.csv', 1]))
    assert.deepEqual([state.inClusters, state.clusters, state.drawn], [0, 0, state.nodes], JSON.stringify(state))
    assert.ok(state.colored >= 0.95 * state.nodes, JSON.stringify(state))
    log(`the voltageDrop result map of a feeder with ${state.nodes} nodes opens with grouping off: all ${state.drawn} nodes drawn, ${state.colored} in voltage colors`)
    const clusterClasses = () => frame.evaluate(() => [...document.querySelectorAll('.marker-cluster')].map(e => e.className))
    const countColors = c => /marker-cluster-(small|medium|large)/.test(c)
    await frame.click('.clusterControlButton')
    await frame.waitForSelector('.marker-cluster')
    let classes = await clusterClasses()
    assert.ok(classes.every(c => c.includes('marker-cluster-result') && !countColors(c)), classes.join())
    await frame.selectOption('label.resultOverlay select', '')
    classes = await clusterClasses()
    assert.ok(classes.length > 0 && classes.every(countColors), 'with the overlay off, clusters show their count colors again')
    await frame.selectOption('label.resultOverlay select', JSON.stringify(['voltageDropNodes.csv', 1]))
    classes = await clusterClasses()
    assert.ok(classes.length > 0 && classes.every(c => c.includes('marker-cluster-result') && !countColors(c)), classes.join())
    log(`grouping turned on with the voltage overlay: ${classes.length} clusters, ${classes.filter(c => c.includes('-mixed')).length} of them mixed, none in count colors`)
    await frame.click('.clusterControlButton')
    assert.equal(await frame.evaluate(() => LeafletLayer.clusterControl.isClustering()), false)
    await page.close()
}

// The iowa240c2 public feeder disables its three feeder breakers with "line.<name>.enabled=n" commands.
async function traceOpendssCommands(page) {
    const key = await page.evaluate(() => window.__omf.controller.observableGraph.getObservables(f => f.isNode() && f.getProperty('name') === 'bus1')[0]
        .getProperty('treeKey', 'meta'))
    await openPopup(page, key)
    await page.click('.leaflet-popup-content button:has-text("Downstream")')
    const text = await selectionText(page)
    assert.ok(/Stopped at 3 open devices \(red\): (cb_[123]01(, )?){3}/.test(text), text)
    log('OpenDSS: the downstream trace from bus1 stops at the three breakers that commands disable')
}

async function traceOpendss(page) {
    const keys = await page.evaluate(() => {
        const graph = window.__omf.controller.observableGraph
        const tie = graph.getObservables(f => f.isLine() && f.getProperty('name') === 'cb_102')[0]
        return { from: graph.getKey(tie.getProperty('from'), tie.getProperty('treeKey', 'meta')) }
    })
    await openPopup(page, keys.from)
    await page.click('.leaflet-popup-content button:has-text("Downstream")')
    const text = await selectionText(page)
    assert.ok(/Stopped at \d+ open devices? \(red\): .*cb_102/.test(text), text)
    log('OpenDSS: the downstream trace stops at the disabled tie switch cb_102')
}

;(async () => {
    const { api, post } = await login()
    const browser = await chromium.launch()
    const errors = []
    try {
        await createStudies({ post })
        const context = await browser.newContext({ viewport: { width: 1400, height: 900 }, storageState: await api.storageState() })
        await context.route('**/static/geoJsonMap/v3/main.js', route => route.fulfill({ contentType: 'text/javascript',
            body: MAIN_JS.replace('const controller = new FeatureController(featureGraph);',
                'const controller = new FeatureController(featureGraph); window.__omf = {controller, LeafletLayer};') }))
        let page = await openEditor(context, studies.gld, errors)
        const picks = await undoRedoAndSave(page, api, studies.gld)
        await traceGridlabd(page, picks)
        await clustering(page, picks)
        await clusteredOverlays(page)
        await overlayUndo(page)
        await page.close()
        page = await openEditor(context, studies.dss, errors)
        await traceOpendss(page)
        await page.close()
        page = await openEditor(context, studies.dss2, errors)
        await traceOpendssCommands(page)
        await page.close()
        page = await openEditor(context, studies.big, errors)
        assert.equal(await page.getAttribute('.clusterControlButton', 'aria-pressed'), 'true', 'greensboro_NC_rural opens clustered')
        await page.waitForSelector('.marker-cluster')
        log('a 24,000-node feeder opens with clustering on')
        await page.close()
        await largeResultMap(context, errors)
        assert.deepEqual(errors, [], 'no console errors')
        console.log('PASS: editor browser check')
    } finally {
        await browser.close()
        for (const study of Object.values(studies)) {
            await post(`/delete/Model/test/${study}`).catch(e => console.error('could not delete', study, e.message))
        }
        await api.dispose()
    }
})().catch(e => { console.error('FAIL:', e); process.exitCode = 1 })
