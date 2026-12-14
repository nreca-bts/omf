const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')
const graphology = require('../omf/static/geoJsonMap/v3/lib/graphology.js')

// Load the editor modules the way the standalone HTML map does: as plain scripts without import and export lines.
const source = ['switchState', 'feature', 'featureGraph', 'editHistory', 'featureController', 'multiselectControl'].map(file =>
    fs.readFileSync(path.join(__dirname, '../omf/static/geoJsonMap/v3', file + '.js'), 'utf8')
        .replace(/^(import|export) .*$/gm, '')).join('\n')
// The controller draws each inserted feature. Count the calls instead of drawing.
class LeafletLayer {
    static drawn = []
    static createAndGroupLayer(feature) { LeafletLayer.drawn.push(feature.getProperty('treeKey', 'meta')) }
}
const context = { graphology, queueMicrotask, LeafletLayer }
const { Feature, FeatureGraph, FeatureController, MultiselectControl, EditHistory } = vm.runInNewContext(
    source + '\n({ Feature, FeatureGraph, FeatureController, MultiselectControl, EditHistory })', context)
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

// A small circuit with every kind of feature the editor holds: nodes, lines, a child of a node and a child of a line (each with a parent-child
// line), a configuration object, an OpenDSS command and the omd metadata feature.
function circuit() {
    const graph = new FeatureGraph()
    const nodes = [
        feature('1', { object: 'node', name: 'n1', phases: 'ABCN' }, [0, 0]),
        feature('2', { object: 'node', name: 'n2', phases: 'ABCN' }, [1, 0]),
        feature('3', { object: 'node', name: 'n3', phases: 'ABCN' }, [2, 0]),
        feature('4', { object: 'load', name: 'load1', parent: 'n3', kw: '5.0' }, [2, 1]),
        feature('5', { object: 'recorder', parent: 'l1', property: 'power_in', file: 'out.csv' }, [0.5, 0.5]),
        feature('6', { object: 'line_configuration', name: 'cfg', conductor_A: 'c1' }, [null, null]),
        feature('7', { object: '!CMD', name: 'open', '!TARGET': 'line.l2', term: '1' }, [null, null]),
        new Feature(context.structuredClone({ type: 'Feature', geometry: { type: 'Point', coordinates: [null, null] },
            properties: { treeKey: 'omd', attachments: {}, syntax: 'GLM' } })),
    ]
    const lines = [
        feature('8', { object: 'overhead_line', name: 'l1', from: 'n1', to: 'n2', length: '100', configuration: 'cfg' }),
        feature('9', { object: 'switch', name: 'l2', from: 'n2', to: 'n3', status: 'CLOSED', phases: 'ABCN' }),
    ]
    nodes.forEach(f => graph.insertObservable(f))
    lines.forEach(f => graph.insertObservable(f))
    for (const child of [...nodes, ...lines].filter(f => f.isChild())) {
        const childKey = child.getProperty('treeKey', 'meta')
        graph.insertObservable(graph.getParentChildLineFeature(graph.getKey(child.getProperty('parent'), childKey), childKey))
    }
    return new FeatureController(graph)
}

// Everything undo must restore: the export the server saves, in order, and every feature (parent-child lines too) with its connections in the
// graph. Parent-child lines are not saved, and the graph lists their text keys in insertion order, so features are compared by key.
function state(controller) {
    const graph = controller.observableGraph
    return JSON.stringify({
        saved: graph.getObservableExportData(),
        features: [...graph.getObservables()].map(f => f.getProperty('treeKey', 'meta')).sort()
            .map(key => [key, graph.getObservable(key).getSnapshot(), graph.getConnectedKeys(key)])
    })
}

const get = (controller, name) => controller.observableGraph.getObservables(f => f.hasProperty('name') && f.getProperty('name') === name)[0]

test('every kind of edit undoes and redoes exactly, in order, with IDs, names and connections', () => {
    const controller = circuit()
    const history = controller.history
    const states = [state(controller)]
    const edits = [
        // Add a node, and a child that gets a parent-child line.
        () => controller.addObservables([feature('component:1', { object: 'node', name: 'n4', phases: 'AN' }, [3, 0])]),
        () => controller.addObservables([feature('component:2', { object: 'load', name: 'load1', parent: 'n4', kw: '1' }, [3, 1])]),
        // Add a line, then connect it somewhere else and back (connect and disconnect are edits of from and to).
        () => controller.addObservables([feature('component:3', { object: 'overhead_line', name: 'l3', from: 'n3', to: 'n4' })]),
        () => controller.setProperty(list(get(controller, 'l3')), 'from', 'n2'),
        // Move a node: its lines and parent-child lines follow.
        () => controller.setCoordinates(list(get(controller, 'n2')), list(1.5, 0.25)),
        // Rename a node: lines and children that name it follow.
        () => controller.setProperty(list(get(controller, 'n3')), 'name', 'n3renamed'),
        // Give a child another parent.
        () => controller.setProperty(list(get(controller, 'load1')), 'parent', 'n2'),
        // Edit, add and delete properties.
        () => controller.setProperty(list(get(controller, 'l2')), 'status', 'OPEN'),
        () => controller.setProperty(list(get(controller, 'l1')), 'newProp', ''),
        () => controller.deleteProperty(list(get(controller, 'l1')), 'configuration'),
        // Bulk edit with a number and a string.
        () => history.transact('Edit kw of 2 objects', () => {
            controller.setProperty(list(get(controller, 'load1')), 'kw', '7')
            controller.setProperty(list(get(controller, 'load1_11')), 'kw', 7)
        }),
        // Delete a configuration object and the OpenDSS command.
        () => controller.deleteObservables(list(get(controller, 'cfg'))),
        () => controller.deleteObservables(controller.observableGraph.getObservables(f => f.hasProperty('object') && f.getProperty('object') === '!CMD')),
        // Delete a node: its lines go too, and so does the recorder on line l1 with its parent-child line.
        () => controller.deleteObservables(list(get(controller, 'n2'))),
    ]
    for (const edit of edits) {
        edit()
        const next = state(controller)
        assert.notEqual(next, states.at(-1), 'every edit changes the circuit')
        states.push(next)
    }
    assert.equal(history.size, edits.length)
    for (let i = states.length - 2; i >= 0; i--) {
        assert.equal(history.undo(), true)
        assert.equal(state(controller), states[i], `undo back to state ${i}`)
    }
    assert.equal(history.undo(), false)
    for (let i = 1; i < states.length; i++) {
        assert.equal(history.redo(), true)
        assert.equal(state(controller), states[i], `redo to state ${i}`)
    }
    assert.equal(history.redo(), false)
})

test('the added child got a unique name and the bulk edit touched both loads', () => {
    // Guards the scenario above: the second load is called load1_11 because load1 already exists.
    const controller = circuit()
    controller.addObservables([feature('component:1', { object: 'node', name: 'n4', phases: 'AN' }, [3, 0])])
    controller.addObservables([feature('component:2', { object: 'load', name: 'load1', parent: 'n4', kw: '1' }, [3, 1])])
    assert.ok(get(controller, 'load1_11'))
    assert.equal(controller.observableGraph.getObservables(f => f.isParentChildLine()).length, 3)
})

test('undo restores a deleted feature with its key, command name and connections, and the circuit stays consistent', () => {
    const controller = circuit()
    const graph = controller.observableGraph
    const original = state(controller)
    controller.deleteObservables(list(get(controller, 'n2')))
    assert.equal(graph.hasObservable('8'), false)
    assert.equal(graph.hasObservable('5'), false, 'the recorder on line l1 goes with it')
    controller.history.undo()
    assert.equal(state(controller), original)
    const command = graph.getObservables(f => f.hasProperty('object') && f.getProperty('object') === '!CMD')[0]
    assert.equal(command.getProperty('CMD_command'), 'open')
    assert.equal(command.getObservableExportData().properties.treeProps.name, 'open')
    // The restored features are fully wired: deleting the node again removes the same features, and a trace crosses the restored lines.
    assert.deepEqual(new Set([...graph.trace(get(controller, 'n1'), 'downstream')].map(f => f.getProperty('treeKey', 'meta'))),
        new Set(['1', '8', '2', '9', '3', '4', 'parentChild:1', 'parentChild:2', '5']))
    controller.deleteObservables(list(get(controller, 'n2')))
    assert.deepEqual([...graph.getObservables()].map(f => f.getProperty('treeKey', 'meta')).sort(),
        ['1', '3', '4', '6', '7', 'omd', 'parentChild:1'].sort())
    // Deleted features were redrawn when undo put them back.
    assert.ok(['2', '5', '8', '9'].every(key => LeafletLayer.drawn.includes(key)))
})

test('editing a line connection does not leave the line behind when its node is deleted', () => {
    // Setting a line's coordinates used to leave it marked as visited, so deleting its node skipped it and left a line pointing at nothing.
    const controller = circuit()
    const graph = controller.observableGraph
    controller.setProperty(list(get(controller, 'l2')), 'to', 'n1')
    controller.deleteObservables(list(get(controller, 'n1')))
    assert.equal(graph.hasObservable('9'), false)
    assert.equal(graph.hasObservable('8'), false)
})

test('redo puts back a child of a line moved to another line, when that line moves its dotted line again', () => {
    // The recorder hangs from line l1. Moving it to line l2 draws its dotted line from the middle of l2, and l2 then redraws itself between its
    // nodes, because its stored coordinates do not match them. Redo used to set the dotted line before l2, and l2 then moved it.
    const controller = circuit()
    const recorder = controller.observableGraph.getObservable('5')
    const before = state(controller)
    controller.setProperty(list(recorder), 'parent', 'l2')
    const after = state(controller)
    controller.history.undo()
    assert.equal(state(controller), before)
    assert.equal(controller.history.redo(), true)
    assert.equal(state(controller), after)
    assert.equal(controller.history.canUndo, true, 'the history is kept')
})

test('a new edit clears redo, and the history keeps the newest 100 steps', () => {
    const controller = circuit()
    const history = controller.history
    const node = get(controller, 'n1')
    controller.setProperty(list(node), 'phases', 'AN')
    history.undo()
    assert.equal(history.canRedo, true)
    controller.setProperty(list(node), 'phases', 'BN')
    assert.equal(history.canRedo, false)
    for (let i = 0; i < 105; i++) controller.setProperty(list(node), 'phases', 'A' + i)
    assert.equal(history.size, 100)
    for (let i = 0; i < 100; i++) assert.equal(history.undo(), true)
    assert.equal(history.undo(), false)
    // The oldest five steps and the BN step before them were dropped, so undo stops at A4.
    assert.equal(node.getProperty('phases'), 'A4')
})

test('the history drops old steps once it holds too many feature copies', () => {
    const graph = circuit().observableGraph
    const history = new EditHistory(graph, { maxChanges: 3 })
    const node = graph.getObservable('1')
    for (const [i, key] of ['2', '3', '4'].entries()) history.transact('edit', () => graph.getObservable(key).setProperty('x', i))
    assert.equal(history.size, 3)
    history.transact('edit', () => node.setProperty('x', 9))
    assert.equal(history.size, 3)
})

test('a drag is one step, and a change made outside a step becomes its own step', async () => {
    const controller = circuit()
    const history = controller.history
    const node = get(controller, 'n2')
    const before = state(controller)
    history.beginGesture('Move n2')
    for (let i = 1; i <= 5; i++) controller.setCoordinates(list(node), list(1 + i / 10, i / 10))
    assert.equal(history.undo(), false, 'no undo in the middle of a drag')
    history.endGesture()
    assert.equal(history.size, 1)
    assert.equal(history.undoLabel, 'Move n2')
    history.undo()
    assert.equal(state(controller), before)
    // A click on a marker without moving it records nothing.
    history.beginGesture('Move n2')
    history.endGesture()
    assert.equal(history.canUndo, false)
    node.setProperty('phases', 'AN')
    node.setProperty('kv', '7.2')
    await Promise.resolve()
    assert.equal(history.size, 1)
    history.undo()
    assert.equal(state(controller), before)
})

test('the omd feature and features that are not in the graph are not recorded', async () => {
    const controller = circuit()
    const graph = controller.observableGraph
    graph.getObservable('omd').setProperty('syntax', 'DSS', 'meta')
    const component = feature('component:9', { object: 'node', name: 'new' })
    controller.setProperty(list(component), 'name', 'renamed')
    await Promise.resolve()
    assert.equal(controller.history.canUndo, false)
})

test('a bulk edit in the selection panel is one undo step that restores distinct values and types', () => {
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
    const a = feature('1', { object: 'load', name: 'load A', kw: '3.00' })
    const b = feature('2', { object: 'load', name: 'load B', kw: 0 })
    graph.insertObservable(a)
    graph.insertObservable(b)
    const controller = new FeatureController(graph)
    const control = new MultiselectControl(controller, { closePopup() {} })
    control.select([a, b])
    const input = panel.children.find(item => item.tag === 'input')
    Object.assign(input, { value: '4.5', valueAsNumber: 4.5 })
    panel.children.find(item => item.textContent === 'Apply to 2').click()
    const values = () => [a.getProperty('kw'), b.getProperty('kw')]
    assert.deepEqual(values(), ['4.5', 4.5])
    assert.equal(controller.history.size, 1)
    assert.equal(controller.history.undoLabel, 'Edit kw of 2 objects')
    controller.history.undo()
    assert.deepEqual(values(), ['3.00', 0])
    controller.history.redo()
    assert.deepEqual(values(), ['4.5', 4.5])
})

test('undoing a large bulk edit redraws the selection panel once, not once per object', () => {
    let panel
    let redraws = 0
    const element = tag => ({
        tag, children: [], setAttribute() {}, reportValidity: () => true,
        addEventListener(event, action) { this[event] = action },
        append(...items) { this.children.push(...items) },
        replaceChildren() { this.children = []; if (this === panel) redraws++ },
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
    const loads = Array.from({ length: 300 }, (_, i) => feature(String(i + 1), { object: 'load', name: 'load' + i, kw: String(i) }))
    loads.forEach(f => graph.insertObservable(f))
    const controller = new FeatureController(graph)
    const control = new MultiselectControl(controller, { closePopup() {} })
    control.select(loads)
    Object.assign(panel.children.find(item => item.tag === 'input'), { value: '9', valueAsNumber: 9 })
    panel.children.find(item => item.textContent === 'Apply to 300').click()
    assert.ok(loads.every(f => f.getProperty('kw') === '9'))
    redraws = 0
    controller.history.undo()
    assert.ok(loads.every((f, i) => f.getProperty('kw') === String(i)))
    assert.equal(redraws, 1)
    // The panel is drawn again with the restored selection and its Apply button.
    assert.ok(panel.children.some(item => item.textContent === 'Apply to 300'))
    redraws = 0
    controller.history.redo()
    assert.equal(redraws, 1)
    // An edit outside undo and redo still redraws at once.
    redraws = 0
    controller.setProperty(list(loads[0]), 'kw', '1')
    assert.equal(redraws, 1)
})
