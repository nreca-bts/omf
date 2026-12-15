const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const graphology = require('../omf/static/geoJsonMap/v3/lib/graphology.js')

// Load the editor in the same order as the standalone HTML map.
const source = ['switchState', 'feature', 'featureGraph', 'editHistory', 'featureController', 'multiselectControl'].map(file =>
    fs.readFileSync(path.join(__dirname, '../omf/static/geoJsonMap/v3', file + '.js'), 'utf8')
        .replace(/^(import|export) .*$/gm, '')).join('\n')
const context = { graphology, structuredClone, queueMicrotask }
const { Feature, FeatureGraph, FeatureController, MultiselectControl, commonNumericFields } = vm.runInNewContext(
    source + '\n({ Feature, FeatureGraph, FeatureController, MultiselectControl, commonNumericFields })', context)

function add(graph, treeKey, name, props = {}) {
    const feature = new Feature({
        type: 'Feature',
        geometry: props.from ? { type: 'LineString', coordinates: [[0, 0], [1, 1]] } :
            { type: 'Point', coordinates: [1, 1] },
        properties: { treeKey, treeProps: { name, object: props.from ? 'line' : 'node', ...props } }
    })
    graph.insertObservable(feature)
    return feature
}

test('trace respects from/to and parent direction, including open switches and branch points', () => {
    const graph = new FeatureGraph()
    const source = add(graph, '1', 'source')
    const mid = add(graph, '2', 'mid')
    const load = add(graph, '3', 'load', { object: 'load', parent: 'mid' })
    const end = add(graph, '4', 'end')
    const incoming = add(graph, '5', 'incoming', { from: 'source', to: 'mid' })
    const outgoing = add(graph, '6', 'outgoing', { from: 'mid', to: 'end', object: 'switch', status: 'OPEN' })
    const link = graph.getParentChildLineFeature('2', '3')
    graph.insertObservable(link)
    assert.deepEqual([...graph.trace(outgoing, 'downstream')], [outgoing, end])
    assert.deepEqual([...graph.trace(load, 'upstream')], [load, link, mid, incoming, source])
    assert.deepEqual(new Set(graph.trace(mid, 'downstream')), new Set([mid, load, end, outgoing, link]))
    outgoing.setProperty('from', 'source')
    assert.deepEqual([...graph.trace(mid, 'downstream')], [mid, link, load])
})

test('parallel paths and loops visit each feature once without crossing disconnected islands', () => {
    const graph = new FeatureGraph()
    const a = add(graph, '1', 'a')
    const b = add(graph, '2', 'b')
    add(graph, '3', 'island')
    const left = add(graph, '4', 'left', { from: 'a', to: 'b' })
    const right = add(graph, '5', 'right', { from: 'a', to: 'b' })
    const back = add(graph, '6', 'back', { from: 'b', to: 'a' })
    for (const direction of ['upstream', 'downstream']) {
        assert.deepEqual(new Set(graph.trace(a, direction)), new Set([a, b, left, right, back]))
    }
})

test('batch edits exclude names, mixed equipment, mixed units, missing fields and expressions', () => {
    const graph = new FeatureGraph()
    const a = add(graph, '1', '11', { kW: '1e2', units: 'm', kvar: '3', phases: '3' })
    const b = add(graph, '2', '12', { kW: 0, units: 'm', phases: '3' })
    assert.deepEqual([...commonNumericFields([a, b])], ['kW'])
    for (const props of [{ object: 'load' }, { units: 'ft' }, { kW: '' }, { kW: '3 kW' }, { kW: '2*rate' }]) {
        const other = add(new FeatureGraph(), '3', '13', { kW: 12, units: 'm', ...props })
        assert.deepEqual([...commonNumericFields([a, other])], [])
    }
})

test('bulk edit restores distinct values and types through the undo history, and another edit clears redo', async () => {
    // Only stub the map surface and form controls. Use the actual graph and controller notifications.
    let panel
    const element = tag => ({
        tag, children: [], setAttribute() {}, reportValidity: () => true,
        addEventListener(event, action) { this[event] = action },
        append(...items) { this.children.push(...items) },
        replaceChildren() { this.children = [] },
        add(option) { this.value ??= option.value }
    })
    context.document = { createElement: element }
    context.Option = class { constructor(value) { this.value = value } }
    context.L = {
        control: () => ({ addTo() { panel = this.onAdd() } }),
        featureGroup: () => ({ addTo: () => ({ clearLayers() {} }) }),
        circleMarker: () => ({ addTo() {} }),
        GeoJSON: { coordsToLatLng: coords => coords },
        DomEvent: { disableClickPropagation() {}, disableScrollPropagation() {} }
    }
    const graph = new FeatureGraph()
    const a = add(graph, '1', 'load A', { kw: '3.00' })
    const b = add(graph, '2', 'load B', { kw: 0 })
    const controller = new FeatureController(graph)
    const control = new MultiselectControl(controller, { closePopup() {} })
    control.select([a, b])
    const button = label => panel.children.find(item => item.textContent === label)
    const values = () => [a.getProperty('kw'), b.getProperty('kw')]
    const input = panel.children.find(item => item.tag === 'input')
    Object.assign(input, { value: '4.5', valueAsNumber: 4.5 })
    button('Apply to 2').click()
    assert.deepEqual(values(), ['4.5', 4.5])
    // The panel no longer has its own one-step Undo button: the bulk edit is one step of the editor's undo history.
    assert.equal(button('Undo kw'), undefined)
    controller.history.undo()
    assert.deepEqual(values(), ['3.00', 0])
    controller.history.redo()
    assert.deepEqual(values(), ['4.5', 4.5])
    controller.history.undo()
    a.setProperty('kw', '9')
    await Promise.resolve()
    assert.equal(controller.history.canRedo, false)
    assert.equal(controller.history.undoLabel, 'Edit')
    a.setProperty('name', 'renamed')
    assert.equal(panel.children.length, 0)
})
