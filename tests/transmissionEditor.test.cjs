const { test } = require('node:test')
const assert = require('node:assert/strict')
const fs = require('node:fs')
const path = require('node:path')
const vm = require('node:vm')

test('network rename refreshes the editor with the stored name only after success', () => {
	const html = fs.readFileSync(path.join(__dirname, '../omf/templates/transEdit.html'), 'utf8')
	const script = html.slice(html.indexOf('function checkNetworkName('), html.indexOf('function anonymize()'))
		.replaceAll('{{ networkNum }}', '1').replaceAll('{{ csrf_token() }}', 'token')
	const requests = []
	let reloads = 0
	const context = {
		owner: 'owner', modelName: 'tx', lastNetworkName: 'case9', unsavedChanges: false,
		gebi: () => ({click() {}}), alert() {},
		window: {location: {reload() { reloads++ }}},
		$: {ajax(options) {
			const request = {...options, done(cb) { this.success = cb; return this }, fail(cb) { this.error = cb; return this }}
			requests.push(request)
			return request
		}}
	}
	vm.runInNewContext(script + '\ncheckNetworkName("new name")', context)
	requests[0].success({exists: false})
	assert.equal(requests[1].type, 'POST')
	assert.equal(requests[1].url, '/renameNetwork/owner/tx/case9/new%20name/1')
	assert.equal(context.lastNetworkName, 'case9')
	requests[1].success('Failure')
	assert.equal(reloads, 0)
	requests[1].success('Success')
	assert.equal(reloads, 1)
})
