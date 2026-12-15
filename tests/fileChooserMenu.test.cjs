const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

// Just enough of the DOM for the file chooser's File menu (omf/templates/fileChooser.html).
class Node {
	constructor(tag, attributes = {}, children = []) {
		this.tagName = tag.toUpperCase()
		this.attributes = {...attributes}
		this.id = attributes.id || ''
		this.classes = new Set((attributes.class || '').split(' ').filter(Boolean))
		this.dataset = {}
		this.hidden = false
		this.disabled = false
		this.parent = null
		this.children = []
		this.listeners = {}
		children.forEach(child => this.append(child))
	}
	append(child) {
		child.parent = this
		this.children.push(child)
	}
	get classList() {
		return {add: name => this.classes.add(name), contains: name => this.classes.has(name)}
	}
	getAttribute(name) {
		return name in this.attributes ? this.attributes[name] : null
	}
	setAttribute(name, value) {
		this.attributes[name] = String(value)
	}
	removeAttribute(name) {
		delete this.attributes[name]
	}
	addEventListener(type, listener) {
		(this.listeners[type] = this.listeners[type] || []).push(listener)
	}
	contains(node) {
		for (; node; node = node.parent) if (node === this) return true
		return false
	}
	matches(selector) {
		if (selector.startsWith('.')) return this.classes.has(selector.slice(1))
		const id = /^\[id="(.*)"\]$/.exec(selector)
		if (id) return this.id === id[1]
		if (/^[a-z]+$/.test(selector)) return this.tagName === selector.toUpperCase()
		throw new SyntaxError('Unsupported selector ' + selector)
	}
	closest(selector) {
		for (let node = this; node && node.tagName; node = node.parent) if (node.matches(selector)) return node
		return null
	}
	descendants() {
		return this.children.flatMap(child => [child, ...child.descendants()])
	}
	querySelector(selector) {
		return this.descendants().find(node => node.matches(selector)) || null
	}
	querySelectorAll(selector) {
		return this.descendants().filter(node => node.matches(selector))
	}
	focus() {
		page.focused = this
	}
	click() {
		this.clicks = (this.clicks || 0) + 1
	}
}

function dispatch(target, type, event = {}) {
	event = {type, target, ...event}
	for (let node = target; node; node = node.parent) (node.listeners[type] || []).forEach(listener => listener(event))
	;(page.document.listeners[type] || []).forEach(listener => listener(event))
}

function chooser(popover) {
	const action = name => {
		const button = new Node('button', {type: 'button'})
		button.dataset.action = name
		return button
	}
	const menu = new Node('div', {class: 'omfFileChooserActions', id: 'loadFile-actions', popover: ''},
		['browse', 'view', 'edit', 'clear'].map(action))
	if (popover) {
		// The browser keeps the popover state and runs beforetoggle.
		menu.open = false
		menu.showPopover = () => { dispatch(menu, 'beforetoggle', {newState: 'open'}); menu.open = true }
		menu.hidePopover = () => { menu.open = false }
		const matches = menu.matches.bind(menu)
		menu.matches = selector => selector === ':popover-open' ? menu.open : matches(selector)
	}
	const root = new Node('div', {'class': 'omfFileChooser', 'data-file-input-id': 'loadFile',
		'data-name-id': 'fileName', 'data-data-file-name-id': 'loadDataFileName'}, [
		new Node('input', {id: 'loadFile', type: 'file'}),
		new Node('button', {class: 'omfFileChooserToggle', popovertarget: 'loadFile-actions'}),
		menu,
		new Node('input', {id: 'fileName'}),
		new Node('input', {id: 'loadDataFileName'}),
	])
	const outside = new Node('button')
	const body = new Node('body', {}, [root, outside])
	page.document.choosers = [root]
	page.document.listeners = {}
	// omf.js prepares the choosers when the page has loaded.
	page.document.loaded()
	return {root, menu, outside, body, toggle: root.querySelector('.omfFileChooserToggle'),
		fileInput: root.querySelector('[id="loadFile"]'), button: name => menu.children.find(b => b.dataset.action === name)}
}

const page = vm.createContext({
	atob,
	document: {
		readyState: 'loading',
		listeners: {},
		choosers: [],
		addEventListener(type, listener) {
			if (type === 'DOMContentLoaded') return (this.loaded = listener)
			;(this.listeners[type] = this.listeners[type] || []).push(listener)
		},
		querySelectorAll(selector) {
			return selector === '.omfFileChooser' ? this.choosers : []
		},
		getElementById() {
			return null
		},
	},
})
vm.runInContext(fs.readFileSync(path.join(__dirname, '../omf/static/js/omf.js'), 'utf8'), page)

test('without the Popover API the script shows and hides the File menu', () => {
	const {root, menu, toggle, fileInput, button, outside} = chooser(false)
	assert.equal(menu.hidden, true)
	assert.ok(root.classList.contains('omfFileChooserNoPopover'))
	assert.equal(toggle.getAttribute('aria-expanded'), 'false')
	assert.equal(toggle.getAttribute('aria-controls'), 'loadFile-actions')
	// Only the script opens the menu, even in a browser that acts on the popover attributes.
	assert.equal(toggle.getAttribute('popovertarget'), null)
	assert.equal(menu.getAttribute('popover'), null)
	// Open, then choose an action: the menu closes and the action runs.
	dispatch(toggle, 'click')
	assert.equal(menu.hidden, false)
	assert.equal(toggle.getAttribute('aria-expanded'), 'true')
	dispatch(button('browse'), 'click')
	assert.equal(menu.hidden, true)
	assert.equal(fileInput.clicks, 1)
	// The toggle closes an open menu.
	dispatch(toggle, 'click')
	dispatch(toggle, 'click')
	assert.equal(menu.hidden, true)
	// Outside clicks, Escape and tabbing away close it too.
	dispatch(toggle, 'click')
	dispatch(menu, 'click')
	assert.equal(menu.hidden, false)
	dispatch(outside, 'click')
	assert.equal(menu.hidden, true)
	dispatch(toggle, 'click')
	dispatch(button('view'), 'keydown', {key: 'Escape'})
	assert.equal(menu.hidden, true)
	assert.equal(page.focused, toggle)
	assert.equal(toggle.getAttribute('aria-expanded'), 'false')
	dispatch(toggle, 'click')
	dispatch(button('view'), 'focusout', {relatedTarget: outside})
	assert.equal(menu.hidden, true)
})

test('without the Popover API a disabled upload leaves only View available', () => {
	const {menu, toggle, fileInput} = chooser(false)
	fileInput.disabled = true
	dispatch(toggle, 'click')
	assert.deepEqual(menu.children.map(b => [b.dataset.action, b.disabled]),
		[['browse', true], ['view', false], ['edit', true], ['clear', true]])
	fileInput.disabled = false
	dispatch(toggle, 'click')
	dispatch(toggle, 'click')
	assert.deepEqual(menu.children.map(b => b.disabled), [false, false, false, false])
})

test('with the Popover API the browser keeps showing the menu', () => {
	const {root, menu, toggle, fileInput, button, outside} = chooser(true)
	assert.equal(menu.hidden, false)
	assert.ok(!root.classList.contains('omfFileChooserNoPopover'))
	assert.equal(toggle.getAttribute('aria-expanded'), null)
	assert.equal(toggle.getAttribute('popovertarget'), 'loadFile-actions')
	assert.equal(menu.getAttribute('popover'), '')
	assert.deepEqual(page.document.listeners, {})
	fileInput.disabled = true
	menu.showPopover()
	assert.deepEqual(menu.children.map(b => b.disabled), [true, false, true, true])
	fileInput.disabled = false
	menu.showPopover()
	dispatch(button('browse'), 'click')
	assert.equal(menu.open, false)
	assert.equal(fileInput.clicks, 1)
	menu.showPopover()
	dispatch(button('view'), 'focusout', {relatedTarget: outside})
	assert.equal(menu.open, false)
	assert.equal(menu.hidden, false)
})
