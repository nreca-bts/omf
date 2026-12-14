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
const context = { graphology, structuredClone, queueMicrotask }
const { Feature, FeatureGraph, FeatureController, MultiselectControl, isOpenGridlabdDevice, getOpenDssElements, isOpenDssLine } =
    vm.runInNewContext(source + '\n({ Feature, FeatureGraph, FeatureController, MultiselectControl, isOpenGridlabdDevice, ' +
        'getOpenDssElements, isOpenDssLine })', context)

function add(graph, treeKey, name, props = {}) {
    const feature = new Feature({
        type: 'Feature',
        geometry: props.from ? { type: 'LineString', coordinates: [[0, 0], [1, 1]] } :
            (props.object?.startsWith('!') || props.object === 'swtcontrol' ? { type: 'Point', coordinates: [null, null] } :
                { type: 'Point', coordinates: [1, 1] }),
        properties: { treeKey, treeProps: { name, object: props.from ? 'line' : 'node', ...props } }
    })
    graph.insertObservable(feature)
    return feature
}

const names = features => new Set([...features].map(f => f.getProperty('name')))

test('GridLAB-D devices are open when gldToDss._isOpen says so, which GridLAB-D 4.0 confirms', () => {
    // Each case was run through GridLAB-D 4.0 with a constant-impedance load behind the device. "open" means the load had no voltage on any phase.
    const cases = [
        [{ object: 'switch', phases: 'ABCN', status: 'OPEN' }, true],
        [{ object: 'switch', phases: 'ABCN', status: 'CLOSED' }, false],
        [{ object: 'switch', phases: 'ABCN', phase_A_state: 'OPEN', operating_mode: 'BANKED' }, false],
        [{ object: 'switch', phases: 'ABCN', phase_A_state: 'OPEN', phase_B_state: 'OPEN', operating_mode: 'BANKED' }, true],
        [{ object: 'switch', phases: 'ABCN', phase_A_state: 'OPEN', phase_B_state: 'OPEN' }, true],
        [{ object: 'switch', phases: 'ABCN', phase_A_state: 'OPEN', operating_mode: 'INDIVIDUAL' }, false],
        [{ object: 'switch', phases: 'ABCN', phase_A_state: 'OPEN', phase_B_state: 'OPEN', phase_C_state: 'OPEN',
            operating_mode: 'INDIVIDUAL' }, true],
        [{ object: 'fuse', phases: 'ABCN', phase_A_status: 'BLOWN', phase_B_status: 'BLOWN', phase_C_status: 'BLOWN' }, true],
        [{ object: 'fuse', phases: 'ABCN', phase_A_status: 'BLOWN' }, false],
        [{ object: 'fuse', phases: 'ABCN', status: 'OPEN' }, true],
        [{ object: 'recloser', phases: 'ABCN', phase_A_state: 'OPEN', phase_B_state: 'OPEN' }, true],
        [{ object: 'recloser', phases: 'ABCN', phase_A_state: 'OPEN' }, false],
        [{ object: 'sectionalizer', phases: 'ABCN', status: 'OPEN' }, true],
        [{ object: 'sectionalizer', phases: 'ABCN', phase_A_state: 'OPEN', phase_B_state: 'OPEN' }, true],
    ]
    for (const [props, open] of cases) {
        assert.equal(isOpenGridlabdDevice(props), open, JSON.stringify(props))
    }
    // Some feeders write the class with an ID. Single-phase devices are open when their one phase is open. Other links are not switching devices.
    assert.equal(isOpenGridlabdDevice({ object: 'fuse:4339', phases: 'AN', status: 'open' }), true)
    assert.equal(isOpenGridlabdDevice({ object: 'switch', phases: 'CN', phase_C_state: 'OPEN' }), true)
    assert.equal(isOpenGridlabdDevice({ object: 'switch', phases: 'CN', phase_A_state: 'OPEN' }), false)
    assert.equal(isOpenGridlabdDevice({ object: 'overhead_line', phases: 'ABCN', status: 'OPEN' }), false)
    assert.equal(isOpenGridlabdDevice({ object: 'switch' }), false)
})

test('OpenDSS enabled flags, open and close commands and switch controls follow OpenDSS', () => {
    // Each rule was checked with OpenDSSDirect.py 0.9.4 on a source, a switch line and a load.
    for (const [enabled, open] of [['n', true], ['no', true], ['false', true], ['0', true], ['y', false], ['Yes', false], ['true', false]]) {
        // Without the circuit's command list, only the line's own setting is read.
        assert.equal(isOpenDssLine({ object: 'line', name: 'sw', enabled }), open, enabled)
    }
    const run = objects => {
        const graph = new FeatureGraph()
        objects.forEach((props, i) => add(graph, String(i + 1), props.name, props))
        return getOpenDssElements(graph.getObservables())
    }
    const cmd = (name, target, extra = {}) => ({ object: '!CMD', name, '!TARGET': target, term: '1', ...extra })
    assert.deepEqual([...run([cmd('open', 'Line.SW')])], ['line.sw'])
    assert.deepEqual([...run([cmd('open', 'line.sw'), cmd('close', 'line.sw')])], [])
    // Opening one conductor leaves the others connected.
    assert.deepEqual([...run([cmd('open', 'line.sw', { cond: '1' })])], [])
    assert.deepEqual([...run([cmd('open', 'line.sw', { cond: '0' })])], ['line.sw'])
    const control = (props) => ({ object: 'swtcontrol', name: 'ctl', switchedobj: 'line.sw', switchedterm: '1', ...props })
    assert.deepEqual([...run([control({ state: 'open' })])], ['line.sw'])
    assert.deepEqual([...run([control({ state: 'c' })])], [])
    assert.deepEqual([...run([control({ normal: 'open' })])], ['line.sw'])
    assert.deepEqual([...run([control({ action: 'o' })])], ['line.sw'])
    assert.deepEqual([...run([control({ normal: 'open', state: 'closed' })])], [])
    // A normally-open control holds the switch open after a later close command, but a later state closes it.
    assert.deepEqual([...run([control({ normal: 'open' }), cmd('close', 'line.sw')])], ['line.sw'])
    assert.deepEqual([...run([control({ state: 'open' }), cmd('close', 'line.sw')])], [])
    assert.deepEqual([...run([cmd('open', 'line.sw'), control({ state: 'closed' })])], [])
    assert.deepEqual([...run([cmd('open', 'line.sw'), control({ normal: 'closed' })])], ['line.sw'])
    assert.equal(isOpenDssLine({ object: 'line', name: 'SW' }, new Set(['line.sw'])), true)
    assert.equal(isOpenDssLine({ object: 'line', name: 'other' }, new Set(['line.sw'])), false)
})

test('OpenDSS disable, enable and edit commands and the element.property= form set whether an element is in service', () => {
    // Each rule was checked with OpenDSSDirect.py 0.9.4 on a source, a switch line and a load: the load had no voltage exactly when the switch
    // line is listed here.
    const run = objects => {
        const graph = new FeatureGraph()
        objects.forEach((props, i) => add(graph, String(i + 1), props.name, props))
        return [...getOpenDssElements(graph.getObservables())].sort()
    }
    const line = (extra = {}) => ({ object: 'line', name: 'sw', switch: 'yes', ...extra })
    const cmd = (name, extra = {}) => ({ object: '!CMD', name, ...extra })
    assert.deepEqual(run([line({ enabled: 'n' })]), ['line.sw'])
    assert.deepEqual(run([line(), cmd('disable', { '!TARGET': 'line.sw' })]), ['line.sw'])
    assert.deepEqual(run([line(), cmd('disable', { '!TARGET': 'line.sw' }), cmd('enable', { '!TARGET': 'line.sw' })]), [])
    assert.deepEqual(run([line({ enabled: 'n' }), cmd('enable', { '!TARGET': 'line.sw' })]), [])
    assert.deepEqual(run([line(), cmd('edit', { '!TARGET': 'line.sw', enabled: 'no' })]), ['line.sw'])
    assert.deepEqual(run([line({ enabled: 'false' }), cmd('edit', { '!TARGET': 'line.sw', enabled: 'yes' })]), [])
    assert.deepEqual(run([line(), cmd('Line.SW.Enabled=No')]), ['line.sw'])
    assert.deepEqual(run([line(), cmd('line.sw.enabled=n'), cmd('line.sw.enabled=y')]), [])
    // Enabling an element does not close a terminal that a command opened.
    assert.deepEqual(run([line(), cmd('open', { '!TARGET': 'line.sw', term: '1' }), cmd('disable', { '!TARGET': 'line.sw' }),
        cmd('enable', { '!TARGET': 'line.sw' })]), ['line.sw'])
    // A later edit of a switch control's state works like an open or close command.
    const control = { object: 'swtcontrol', name: 'ctl', switchedobj: 'line.sw', switchedterm: '1', state: 'closed' }
    assert.deepEqual(run([line(), control, cmd('edit', { '!TARGET': 'swtcontrol.ctl', state: 'open' })]), ['line.sw'])
    assert.deepEqual(run([line(), control, cmd('swtcontrol.ctl.state=open')]), ['line.sw'])
    assert.deepEqual(run([line(), { ...control, state: 'open' }, cmd('swtcontrol.ctl.state=c')]), [])
    // Commands that do not set these properties change nothing.
    assert.deepEqual(run([line(), cmd('edit', { '!TARGET': 'line.sw', length: '2' }), cmd('set', { voltagebases: '[12.47]' }), cmd('solve')]), [])
})

test('the iowa240c2 public feeders disable five more circuit breakers with element.enabled= commands', () => {
    for (const file of ['iowa240c2_working_coords.clean.omd', 'iowa240c2_workingOnm.clean.dss.omd']) {
        const omd = JSON.parse(fs.readFileSync(path.join(__dirname, '../omf/static/publicFeeders', file), 'utf8'))
        const graph = new FeatureGraph()
        Object.entries(omd.tree).forEach(([key, props]) => graph.insertObservable(new Feature({ type: 'Feature',
            geometry: { type: 'Point', coordinates: [null, null] }, properties: { treeKey: key, treeProps: props } })))
        const open = getOpenDssElements(graph.getObservables())
        const lines = Object.values(omd.tree).filter(props => props.from && isOpenDssLine(props, open)).map(props => props.name).sort()
        assert.deepEqual(lines, ['cb_101', 'cb_102', 'cb_201', 'cb_202', 'cb_204', 'cb_301', 'cb_302', 'cb_303'], file)
        // Their own settings disable only the three tie switches. The commands also disable the three feeder breakers and two others.
        assert.deepEqual(Object.values(omd.tree).filter(props => props.from && isOpenDssLine(props)).map(props => props.name).sort(),
            ['cb_102', 'cb_204', 'cb_303'], file)
    }
})

test('the iowa240 public feeder has exactly its three disabled tie switches open', () => {
    const omd = JSON.parse(fs.readFileSync(path.join(__dirname, '../omf/static/publicFeeders/iowa240_in_Florida.omd'), 'utf8'))
    const open = Object.values(omd.tree).filter(props => isOpenDssLine(props) || isOpenGridlabdDevice(props))
    assert.deepEqual(open.map(props => props.name).sort(), ['cb_102', 'cb_204', 'cb_303'])
})

function feeder() {
    // source -> line1 -> mid -> sw -> end, with a load under end, and a tie from mid to far
    const graph = new FeatureGraph()
    const f = {}
    for (const name of ['source', 'mid', 'end', 'far']) f[name] = add(graph, String(Object.keys(f).length + 1), name)
    f.load = add(graph, '5', 'load', { object: 'load', parent: 'end' })
    f.line1 = add(graph, '6', 'line1', { from: 'source', to: 'mid' })
    f.sw = add(graph, '7', 'sw', { from: 'mid', to: 'end', object: 'switch', phases: 'ABCN', status: 'OPEN' })
    f.tie = add(graph, '8', 'tie', { from: 'end', to: 'far', object: 'line', enabled: 'n' })
    f.link = graph.getParentChildLineFeature('3', '5')
    graph.insertObservable(f.link)
    return [graph, f]
}

test('a switch-aware trace includes an open device but does not cross it', () => {
    const [graph, f] = feeder()
    // The structural trace, which stays the default of FeatureGraph.trace, goes through both open devices.
    assert.deepEqual(names(graph.trace(f.source, 'downstream')),
        new Set(['source', 'line1', 'mid', 'sw', 'end', 'load', f.link.getProperty('name'), 'tie', 'far']))
    const stoppedAt = new Set()
    assert.deepEqual(names(graph.trace(f.source, 'downstream', { respectSwitches: true, stoppedAt })), new Set(['source', 'line1', 'mid', 'sw']))
    assert.deepEqual(names(stoppedAt), new Set(['sw']))
    stoppedAt.clear()
    assert.deepEqual(names(graph.trace(f.load, 'upstream', { respectSwitches: true, stoppedAt })),
        new Set(['load', f.link.getProperty('name'), 'end', 'sw']))
    assert.deepEqual(names(stoppedAt), new Set(['sw']))
    // Starting on an open device stops at once.
    assert.deepEqual(names(graph.trace(f.sw, 'downstream', { respectSwitches: true })), new Set(['sw']))
    // Closing the switch lets the trace through until the disabled OpenDSS tie.
    f.sw.setProperty('status', 'CLOSED')
    stoppedAt.clear()
    assert.deepEqual(names(graph.trace(f.source, 'downstream', { respectSwitches: true, stoppedAt })),
        new Set(['source', 'line1', 'mid', 'sw', 'end', 'load', f.link.getProperty('name'), 'tie']))
    assert.deepEqual(names(stoppedAt), new Set(['tie']))
    // A second, closed path still reaches the node behind an open device.
    f.sw.setProperty('status', 'OPEN')
    add(graph, '9', 'bypass', { from: 'mid', to: 'end' })
    assert.ok(names(graph.trace(f.source, 'downstream', { respectSwitches: true })).has('load'))
})

test('a switch-aware trace works with the feeder metadata feature in the graph', () => {
    // Every editor graph holds the "omd" feature, which has no treeProps. A browser run found that the first version of the trace failed on it.
    const [graph, f] = feeder()
    graph.insertObservable(new Feature({ type: 'Feature', geometry: { type: 'Point', coordinates: [null, null] },
        properties: { treeKey: 'omd', attachments: {}, syntax: 'GLM' } }))
    assert.deepEqual(names(graph.trace(f.source, 'downstream', { respectSwitches: true })), new Set(['source', 'line1', 'mid', 'sw']))
})

test('a switch-aware trace stops at a line that an OpenDSS command opens', () => {
    const [graph, f] = feeder()
    f.sw.setProperty('status', 'CLOSED')
    f.tie.setProperty('enabled', 'y')
    assert.ok(names(graph.trace(f.source, 'downstream', { respectSwitches: true })).has('far'))
    add(graph, '9', 'open', { object: '!CMD', '!TARGET': 'line.tie', term: '1' })
    const reached = names(graph.trace(f.source, 'downstream', { respectSwitches: true }))
    assert.ok(reached.has('tie') && !reached.has('far'))
})

test('the selection panel traces with the option on by default and can turn it off', () => {
    let panel
    const element = tag => ({
        tag, children: [], setAttribute() {}, checked: false,
        addEventListener(event, action) { this[event] = action },
        append(...items) { this.children.push(...items) },
        replaceChildren() { this.children = [] },
    })
    context.document = { createElement: element }
    const overlay = { lines: [], clearLayers() { this.lines = [] } }
    context.L = {
        control: () => ({ addTo() { panel = this.onAdd() } }),
        featureGroup: () => ({ addTo: () => overlay }),
        circleMarker: () => ({ addTo() {} }),
        polyline: (coords, style) => ({ addTo() { overlay.lines.push(style) } }),
        GeoJSON: { coordsToLatLng: coords => coords, coordsToLatLngs: coords => coords },
        DomEvent: { disableClickPropagation() {}, disableScrollPropagation() {} }
    }
    const [graph, f] = feeder()
    const control = new MultiselectControl(new FeatureController(graph), { closePopup() {} })
    assert.equal(control.respectSwitches, true)
    const actions = control.actionsFor(f.source)
    const [buttons, option] = actions.children
    const checkbox = option.children[0]
    assert.equal(checkbox.checked, true)
    buttons.children.find(button => button.textContent === 'Downstream').click()
    const note = panel.children.find(item => item.className === 'circuitTraceNote')
    assert.equal(note.textContent, 'Stopped at 1 open device (red): sw')
    assert.deepEqual(overlay.lines.map(style => style.color), ['#00baff', '#d7263d'])
    checkbox.checked = false
    checkbox.change()
    assert.equal(control.respectSwitches, false)
    buttons.children.find(button => button.textContent === 'Downstream').click()
    assert.equal(panel.children.find(item => item.className === 'circuitTraceNote').textContent,
        'Follows line direction through open switches.')
    assert.equal(overlay.lines.length, 4)
    assert.ok(overlay.lines.every(style => style.color === '#00baff'))
})
