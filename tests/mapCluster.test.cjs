const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const graphology = require('../omf/static/geoJsonMap/v3/lib/graphology.js')

// Load the editor modules the way the standalone HTML map does: as plain scripts without import and export lines. Leaflet and the map view are
// replaced by small fakes that record which group holds each node's layer group.
const source = ['switchState', 'feature', 'featureGraph', 'editHistory', 'featureController', 'clusterControl'].map(file =>
    fs.readFileSync(path.join(__dirname, '../omf/static/geoJsonMap/v3', file + '.js'), 'utf8')
        .replace(/^(import|export) .*$/gm, '')).join('\n')

function group() {
    const layers = new Set()
    return {
        options: {},
        addLayer(layer) { layers.add(layer) },
        addLayers(list) { list.forEach(layer => layers.add(layer)) },
        removeLayer(layer) { layers.delete(layer) },
        clearLayers() { layers.clear() },
        getLayers() { return [...layers] },
        hasLayer(layer) { return layers.has(layer) },
    }
}

// The parts of LeafletLayer that clustering relies on: each drawn node has one layer group, which is added to and removed from the node groups.
class LeafletLayer {
    static nodeLayers = group()
    static nodeClusterLayers = group()
    static clusterControl = null
    constructor(observable) {
        this.layer = { key: observable.getProperty('treeKey', 'meta'), bringToBack() {} }
        observable.registerObserver(this)
    }
    getLayer() { return this.layer }
    handleDeletedObservable(observable) {
        observable.removeObserver(this)
        LeafletLayer.nodeLayers.removeLayer(this.layer)
        LeafletLayer.nodeClusterLayers.removeLayer(this.layer)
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

const element = () => ({
    children: [], classList: { toggle() {}, add() {} }, attributes: {},
    setAttribute(name, value) { this.attributes[name] = value },
    appendChild(child) { this.children.push(child) },
    replaceChildren(...children) { this.children = children },
    addEventListener(event, action) { this[event] = action },
})
const L = {
    Control: { extend: proto => { function Control(...args) { this.initialize(...args) } Object.assign(Control.prototype, proto); return Control } },
    DomUtil: { create: element },
    DomEvent: { disableClickPropagation() {} },
    setOptions: (object, options) => { object.options = { ...object.options, ...options } },
}
const document = { createElement: element, createElementNS: element }
const context = { graphology, structuredClone, queueMicrotask, LeafletLayer, L, document }
const { Feature, FeatureGraph, FeatureController, ClusterControlClass, clusterByDefault, clusterGroupOptions } = vm.runInNewContext(
    source + '\n({ Feature, FeatureGraph, FeatureController, ClusterControlClass, clusterByDefault, clusterGroupOptions })', context)
const list = (...items) => vm.runInContext('Array', context).of(...items)

function circuit(count) {
    const graph = new FeatureGraph()
    for (let i = 1; i <= count; i++) {
        graph.insertObservable(new Feature({ type: 'Feature', geometry: { type: 'Point', coordinates: [i, 0] },
            properties: { treeKey: String(i), treeProps: { object: 'node', name: 'n' + i } } }))
    }
    graph.insertObservable(new Feature({ type: 'Feature', geometry: { type: 'LineString', coordinates: [[1, 0], [2, 0]] },
        properties: { treeKey: String(count + 1), treeProps: { object: 'overhead_line', name: 'l1', from: 'n1', to: 'n2' } } }))
    const controller = new FeatureController(graph)
    LeafletLayer.nodeLayers = group()
    LeafletLayer.nodeClusterLayers = group()
    const control = new ClusterControlClass(controller)
    LeafletLayer.clusterControl = control
    graph.getObservables().forEach(f => LeafletLayer.createAndGroupLayer(f, controller))
    return { controller, control, graph }
}

const keys = group => group.getLayers().map(layer => layer.key).sort()

test('large feeders start clustered and nodes stop clustering at the editing zoom', () => {
    assert.equal(clusterByDefault(1010), false, 'Olin Barre Geo')
    assert.equal(clusterByDefault(2752), false, 'Olin Beckenham')
    assert.equal(clusterByDefault(5000), false)
    assert.equal(clusterByDefault(5001), true)
    assert.equal(clusterByDefault(24291), true, 'greensboro_NC_rural')
    assert.equal(clusterGroupOptions().disableClusteringAtZoom, 19)
    // The control applies the options to the cluster group before it is added to the map.
    circuit(2)
    assert.equal(LeafletLayer.nodeClusterLayers.options.disableClusteringAtZoom, 19)
})

test('the toggle moves each node layer group, and a node deleted after a toggle never comes back', () => {
    const { controller, control, graph } = circuit(4)
    const button = control._button
    assert.equal(button.attributes['aria-pressed'], 'false')
    assert.deepEqual(keys(LeafletLayer.nodeLayers), ['1', '2', '3', '4'])
    button.click()
    assert.equal(control.isClustering(), true)
    assert.equal(button.attributes['aria-pressed'], 'true')
    assert.deepEqual(keys(LeafletLayer.nodeLayers), [])
    assert.deepEqual(keys(LeafletLayer.nodeClusterLayers), ['1', '2', '3', '4'])
    button.click()
    // The groups that move back are the same objects LeafletLayer created, so deleting a node removes it.
    const groups = graph.getObservables(f => f.isNode()).map(f => f.getObservers().find(o => o instanceof LeafletLayer).getLayer())
    const moved = LeafletLayer.nodeLayers.getLayers().sort((a, b) => a.key - b.key)
    assert.ok(moved.length === 4 && moved.every((layer, i) => layer === groups[i]))
    controller.deleteObservables(list(graph.getObservable('3')))
    button.click()
    button.click()
    assert.deepEqual(keys(LeafletLayer.nodeLayers), ['1', '2', '4'])
    assert.deepEqual(keys(LeafletLayer.nodeClusterLayers), [])
})

test('nodes added or restored by undo while clustering go into the cluster group', () => {
    const { controller, control, graph } = circuit(3)
    control.setClustering(true)
    controller.addObservables([new Feature({ type: 'Feature', geometry: { type: 'Point', coordinates: [9, 9] },
        properties: { treeKey: 'component:1', treeProps: { object: 'node', name: 'new' } } })])
    assert.deepEqual(keys(LeafletLayer.nodeClusterLayers), ['1', '2', '3', '5'])
    controller.deleteObservables(list(graph.getObservable('2')))
    assert.deepEqual(keys(LeafletLayer.nodeClusterLayers), ['1', '3', '5'])
    controller.history.undo()
    assert.deepEqual(keys(LeafletLayer.nodeClusterLayers), ['1', '2', '3', '5'])
    control.setClustering(false)
    assert.deepEqual(keys(LeafletLayer.nodeLayers), ['1', '2', '3', '5'])
})
