const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

// Load the undo buttons and shortcuts the way the standalone HTML map does: as a plain script without import and export lines. Leaflet and the
// page are replaced by small fakes that keep the buttons and the document's event handlers.
const source = fs.readFileSync(path.join(__dirname, '../omf/static/geoJsonMap/v3/undoControl.js'), 'utf8').replace(/^(import|export) .*$/gm, '')

function setup() {
    const handlers = {}
    const element = tag => ({
        tag, children: [], attributes: {}, disabled: false,
        setAttribute(name, value) { this.attributes[name] = value },
        addEventListener(event, action) { this[event] = action },
        append(...items) { this.children.push(...items) },
    })
    const context = {
        L: {
            DomUtil: { create: element },
            control: () => ({ addTo() {} }),
            DomEvent: { disableClickPropagation() {} },
        },
        document: { createElement: element, addEventListener(event, action) { handlers[event] = action } },
        window: { addEventListener() {} },
        console, alert() {},
    }
    const { createUndoControl, isTextEntryTarget } = vm.runInNewContext(source + '\n({ createUndoControl, isTextEntryTarget })', context)
    const calls = []
    const history = {
        canUndo: true, canRedo: true, undoLabel: 'Edit kw of 2 objects', redoLabel: 'Move n1',
        undo() { calls.push('undo') }, redo() { calls.push('redo') }, subscribe() {}, endGesture() {},
    }
    const buttons = createUndoControl({ history }, {})
    const press = (key, target, modifiers = { ctrlKey: true }) => {
        let prevented = false
        handlers.keydown({ key, target, shiftKey: false, altKey: false, metaKey: false, ctrlKey: false, ...modifiers,
            preventDefault() { prevented = true }, stopPropagation() {} })
        return prevented
    }
    return { calls, buttons, press, isTextEntryTarget }
}

test('the shortcuts undo and redo, and stay with the browser only in places where the user types', () => {
    const { calls, press, isTextEntryTarget } = setup()
    const body = { tagName: 'BODY' }
    assert.equal(press('z', body), true)
    assert.equal(press('Z', body, { ctrlKey: true, shiftKey: true }), true)
    assert.equal(press('y', body), true)
    assert.equal(press('z', body, { metaKey: true }), true)
    assert.equal(press('z', body, { metaKey: true, shiftKey: true }), true)
    assert.deepEqual(calls, ['undo', 'redo', 'redo', 'undo', 'redo'])
    // A plain z, or Ctrl+Alt+Z, is not a shortcut.
    assert.equal(press('z', body, {}), false)
    assert.equal(press('z', body, { ctrlKey: true, altKey: true }), false)
    // Text boxes keep their own undo.
    for (const target of [{ tagName: 'INPUT', type: 'text' }, { tagName: 'INPUT', type: 'number' }, { tagName: 'INPUT' },
        { tagName: 'TEXTAREA' }, { tagName: 'DIV', isContentEditable: true }]) {
        assert.equal(isTextEntryTarget(target), true, JSON.stringify(target))
        assert.equal(press('z', target), false, JSON.stringify(target))
    }
    // Check boxes, such as "Stop at open devices", radio buttons, buttons and drop-down lists have no typing to undo, so the editor takes the keys.
    calls.length = 0
    for (const target of [{ tagName: 'INPUT', type: 'checkbox' }, { tagName: 'INPUT', type: 'radio' }, { tagName: 'INPUT', type: 'button' },
        { tagName: 'BUTTON' }, { tagName: 'SELECT' }]) {
        assert.equal(isTextEntryTarget(target), false, JSON.stringify(target))
        assert.equal(press('z', target), true, JSON.stringify(target))
    }
    assert.deepEqual(calls, ['undo', 'undo', 'undo', 'undo', 'undo'])
})

test('the buttons name the step they undo or redo', () => {
    const { calls, buttons } = setup()
    assert.equal(buttons.undo.title, 'Undo: Edit kw of 2 objects (Ctrl+Z)')
    assert.equal(buttons.redo.title, 'Redo: Move n1 (Ctrl+Shift+Z or Ctrl+Y)')
    assert.equal(buttons.undo.textContent, '↶')
    buttons.undo.click()
    buttons.redo.click()
    assert.deepEqual(calls, ['undo', 'redo'])
})
