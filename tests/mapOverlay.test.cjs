const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const graphology = require('../omf/static/geoJsonMap/v3/lib/graphology.js')
const Papa = require('../omf/static/geoJsonMap/v3/lib/papaparse.js')
const chroma = require('../omf/static/geoJsonMap/v3/lib/chroma.js')

// A result overlay (Edit > Color circuit, or the coloring a result map opens with) and undo, redo and Add new objects. Load the editor modules the
// way the standalone HTML map does: as plain scripts without import and export lines.
const source = ['switchState', 'feature', 'featureGraph', 'editHistory', 'featureController', 'clusterControl', 'colorModal'].map(file =>
    fs.readFileSync(path.join(__dirname, '../omf/static/geoJsonMap/v3', file + '.js'), 'utf8')
        .replace(/^(import|export) .*$/gm, '')).join('\n')

// The color modal's panel, buttons, select box and legend, and the document they go in, are not what these tests check. One stub stands in for
// all of them: every property and call gives another stub, a value set on it is kept, and it iterates as empty.
function stub() {
    const values = {}
    return new Proxy(function () {}, {
        get(target, key) {
            if (key in values) return values[key]
            if (key === Symbol.toPrimitive) return () => 0
            if (key === Symbol.iterator) return function* () {}
            if (key === 'then') return undefined
            return (values[key] = stub())
        },
        set(target, key, value) { values[key] = value; return true },
        apply: () => stub(),
        construct: () => stub(),
    })
}

// A drawn feature's Leaflet path: its style options, its tooltip, and how many times it was restyled.
class Path {
    constructor(options) { this.options = options; this.restyled = 0 }
    setStyle(style) { Object.assign(this.options, style); this.restyled++ }
    bindTooltip(content, options) { this.tooltip = { content, options } }
    unbindTooltip() { delete this.tooltip }
    getTooltip() { return this.tooltip && { options: this.tooltip.options, getContent: () => this.tooltip.content } }
}

function group() {
    const layers = new Set()
    return {
        options: { iconCreateFunction: cluster => ({ countIcon: cluster.getChildCount() }) },
        refreshed: [],
        addLayer(layer) { layers.add(layer) },
        addLayers(list) { list.forEach(layer => layers.add(layer)) },
        removeLayer(layer) { layers.delete(layer) },
        clearLayers() { layers.clear() },
        getLayers() { return [...layers] },
        refreshClusters(list) { this.refreshed.push(list) },
    }
}

// LeafletLayer draws each feature with the editor's default colors: gray nodes, blue loads and black lines.
class LeafletLayer {
    static map = stub()
    static clusterControl = null
    static nodeLayers = group()
    static nodeClusterLayers = group()
    constructor(observable) {
        const object = observable.hasProperty('object') ? observable.getProperty('object') : ''
        this.path = new Path(observable.isNode() ? { fillColor: object === 'load' ? 'blue' : 'gray' } : { color: 'black' })
        this.group = { _layers: { 1: this.path }, bringToBack() {} }
        observable.registerObserver(this)
    }
    getLayer() { return this.group }
    handleDeletedObservable(observable) {
        observable.removeObserver(this)
        LeafletLayer.nodeLayers.removeLayer(this.group)
        LeafletLayer.nodeClusterLayers.removeLayer(this.group)
    }
    handleUpdatedCoordinates() {}
    handleUpdatedProperty() {}
    static createAndGroupLayer(observable) {
        const ll = new LeafletLayer(observable)
        if (observable.isNode()) {
            (LeafletLayer.clusterControl?.isClustering() ? LeafletLayer.nodeClusterLayers : LeafletLayer.nodeLayers).addLayer(ll.getLayer())
        }
    }
}

const L = {
    Control: { extend: proto => { function Control(...args) { this.initialize(...args) } Object.assign(Control.prototype, proto); return Control } },
    DomUtil: { create: () => stub() },
    DomEvent: { disableClickPropagation() {} },
    setOptions: (object, options) => { object.options = { ...object.options, ...options } },
    Draggable: stub(),
}
const context = { graphology, queueMicrotask, LeafletLayer, L, Papa, chroma, document: stub(), Option: stub(), PropTable: stub(),
    IconLabelButton: stub(), LoadingSpan: stub(), console: { log() {} } }
const { Feature, FeatureGraph, FeatureController, ClusterControlClass, ColorModal } = vm.runInNewContext(
    source + '\n({ Feature, FeatureGraph, FeatureController, ClusterControlClass, ColorModal })', context)
// The editor checks "instanceof Array", so arrays it receives must come from its own context, as they do in the browser.
const list = (...items) => vm.runInContext('Array', context).of(...items)
context.structuredClone = vm.runInContext('value => JSON.parse(JSON.stringify(value))', context)

function feature(treeKey, props, coordinates) {
    const type = props.from ? 'LineString' : 'Point'
    return new Feature(context.structuredClone({
        type: 'Feature',
        geometry: { type, coordinates: coordinates ?? (props.from ? [[0, 0], [1, 1]] : [1, 1]) },
        properties: { treeKey, treeProps: props }
    }))
}

// Readings for three nodes and one line. n2 and l2 are not in the file. n4 is a node that Add new objects will add.
const CSV = 'bus,voltage pu\nn1,1.02\nn3,0.95\nn4,0.99\nl1,0.5\n'

// A small drawn circuit: n1 - l1 - n2 - l2 - n3, and a load that is a child of n2. The color modal opens with the attachments given, as it does
// in the editor and on a result map.
function circuit(coloringFiles) {
    const graph = new FeatureGraph()
    for (const f of [feature('1', { object: 'node', name: 'n1' }, [0, 0]), feature('2', { object: 'node', name: 'n2' }, [1, 0]),
        feature('3', { object: 'node', name: 'n3' }, [2, 0]), feature('4', { object: 'load', name: 'load2', parent: 'n2' }, [1, 1]),
        new Feature(context.structuredClone({ type: 'Feature', geometry: { type: 'Point', coordinates: [null, null] },
            properties: { treeKey: 'omd', attachments: coloringFiles ? { coloringFiles } : {}, syntax: 'GLM' } })),
        feature('5', { object: 'overhead_line', name: 'l1', from: 'n1', to: 'n2' }),
        feature('6', { object: 'underground_line', name: 'l2', from: 'n2', to: 'n3' })]) {
        graph.insertObservable(f)
    }
    graph.insertObservable(graph.getParentChildLineFeature('2', '4'))
    const controller = new FeatureController(graph)
    LeafletLayer.nodeLayers = group()
    LeafletLayer.nodeClusterLayers = group()
    LeafletLayer.clusterControl = new ClusterControlClass(controller)
    graph.getObservables().forEach(f => { if (!f.isConfigurationObject()) LeafletLayer.createAndGroupLayer(f, controller) })
    const colorModal = new ColorModal(list(graph.getObservable('omd')), controller)
    return { controller, graph, colorModal }
}

const byName = (graph, name) => graph.getObservables(f => f.hasProperty('name') && f.getProperty('name') === name)[0]
const pathOf = f => f.getObservers().find(o => o instanceof LeafletLayer).path
// What a feature looks like on the map: its color, its own color kept for Reset colors, and its tooltip text.
function look(graph, name) {
    const p = pathOf(byName(graph, name))
    const color = byName(graph, name).isNode() ? p.options.fillColor : p.options.color
    const own = byName(graph, name).isNode() ? p.options.originalFillColor : p.options.originalColor
    return { color, own, tooltip: p.getTooltip()?.getContent().textContent ?? null }
}
const colorOnLoad = { 'voltage.csv': { csv: CSV, colorOnLoadColumnIndex: '1' } }

test('undo of a delete puts nodes and lines back with the result overlay color and reading', () => {
    const { controller, graph } = circuit(colorOnLoad)
    const names = ['n1', 'n2', 'n3', 'load2', 'l1', 'l2']
    const before = Object.fromEntries(names.map(n => [n, look(graph, n)]))
    assert.match(before.n1.color, /^#[0-9a-f]{6}$/)
    assert.equal(before.n1.tooltip, 'n1 · voltage pu = 1.02')
    assert.match(before.l1.color, /^#[0-9a-f]{6}$/)
    assert.equal(before.l1.tooltip, 'l1 · voltage pu = 0.5')
    assert.deepEqual([before.n2, before.load2, before.l2], [{ color: 'gray', own: 'gray', tooltip: null },
        { color: 'gray', own: 'blue', tooltip: null }, { color: 'gray', own: 'black', tooltip: null }])
    // Deleting n1 also deletes l1, and deleting l2 leaves its nodes. Each undo draws new layers for the features it puts back.
    for (const [name, gone] of [['n1', ['n1', 'l1']], ['n3', ['n3', 'l2']], ['l1', ['l1']], ['n2', ['n2', 'load2', 'l1', 'l2']]]) {
        const old = gone.map(n => pathOf(byName(graph, n)))
        controller.deleteObservables(list(byName(graph, name)))
        assert.ok(gone.every(n => byName(graph, n) === undefined), `deleting ${name} removes ${gone}`)
        controller.history.undo()
        for (const n of gone) {
            assert.notEqual(pathOf(byName(graph, n)), old[gone.indexOf(n)], `${n} is drawn again`)
            assert.deepEqual(look(graph, n), before[n], `${n} after deleting ${name} and undoing`)
        }
        assert.deepEqual(Object.fromEntries(names.map(n => [n, look(graph, n)])), before)
    }
    // The dotted line to the load is put back gray, as the overlay draws it.
    const dotted = graph.getObservables(f => f.isParentChildLine())[0]
    assert.equal(pathOf(dotted).options.color, 'gray')
})

test('redo of an add, and Add new objects, draw the new node with the result overlay', () => {
    const { controller, graph } = circuit(colorOnLoad)
    const n4 = feature('component:1', { object: 'node', name: 'n4' }, [3, 0])
    const n5 = feature('component:2', { object: 'load', name: 'n5' }, [4, 0])
    controller.addObservables(list(n4, n5))
    const added = { n4: look(graph, 'n4'), n5: look(graph, 'n5') }
    assert.match(added.n4.color, /^#[0-9a-f]{6}$/)
    assert.equal(added.n4.tooltip, 'n4 · voltage pu = 0.99')
    // A new load that the result file does not name is gray, like every other feature that is not in the file, and Reset colors gives it blue.
    assert.deepEqual(added.n5, { color: 'gray', own: 'blue', tooltip: null })
    controller.history.undo()
    assert.equal(byName(graph, 'n4'), undefined)
    controller.history.redo()
    assert.deepEqual({ n4: look(graph, 'n4'), n5: look(graph, 'n5') }, added)
})

test('only the features that undo puts back are painted, not the whole map on every edit', () => {
    const { controller, graph } = circuit(colorOnLoad)
    const all = () => graph.getObservables(f => !f.isConfigurationObject()).map(f => [f.getProperty('name'), pathOf(f).restyled])
    const counts = () => Object.fromEntries(all())
    const start = counts()
    controller.setProperty(list(byName(graph, 'n3')), 'nominal_voltage', '7200')
    controller.setCoordinates(list(byName(graph, 'n3')), list(2.5, 0))
    assert.deepEqual(counts(), start, 'editing a property or moving a node restyles nothing')
    controller.deleteObservables(list(byName(graph, 'n1')))
    controller.history.undo()
    const after = counts()
    for (const [name, restyled] of Object.entries(after)) {
        assert.equal(restyled, ['n1', 'l1'].includes(name) ? 1 : start[name], name)
    }
})

test('a restored node redraws only the cluster icons that hold it', () => {
    const { controller, graph } = circuit(colorOnLoad)
    LeafletLayer.clusterControl.setClustering(true)
    LeafletLayer.nodeClusterLayers.refreshed = []
    controller.deleteObservables(list(byName(graph, 'l2')))
    controller.deleteObservables(list(byName(graph, 'n1')))
    controller.history.undo()
    // The undo put back n1 and the line l1. Only n1 is in a cluster. The cluster group takes each node's LeafletLayer group apart and keeps its
    // circle marker, so the icons to redraw are found from the marker.
    assert.equal(LeafletLayer.nodeClusterLayers.refreshed.length, 1)
    assert.deepEqual([...LeafletLayer.nodeClusterLayers.refreshed[0]], [pathOf(byName(graph, 'n1'))])
    assert.ok(LeafletLayer.nodeClusterLayers.getLayers().includes(byName(graph, 'n1').getObservers().find(o => o instanceof LeafletLayer).getLayer()))
    controller.history.undo()
    assert.equal(LeafletLayer.nodeClusterLayers.refreshed.length, 1, 'putting back a line redraws no cluster icon')
    assert.equal(look(graph, 'l2').color, 'gray')
})

test('with no overlay selected, features that undo puts back keep the editor colors', () => {
    for (const coloringFiles of [undefined, { 'voltage.csv': { csv: CSV } }]) {
        const { controller, graph } = circuit(coloringFiles)
        controller.deleteObservables(list(byName(graph, 'n2')))
        controller.history.undo()
        for (const [name, color] of [['n1', 'gray'], ['n2', 'gray'], ['load2', 'blue'], ['l1', 'black'], ['l2', 'black']]) {
            assert.deepEqual(look(graph, name), { color, own: undefined, tooltip: null }, name)
        }
    }
})
