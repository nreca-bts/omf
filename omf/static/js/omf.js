function getCsrfToken() {
	// Read the CSRF token from a same-origin cookie set by the server.
	if (typeof window !== 'undefined' && window.CSRF_TOKEN) {
		return window.CSRF_TOKEN
	}
	var cookieName = '_csrf_token='
	var cookies = document.cookie ? document.cookie.split(';') : []
	for (var i = 0; i < cookies.length; i++) {
		var cookie = cookies[i].trim()
		if (cookie.indexOf(cookieName) === 0) {
			return decodeURIComponent(cookie.substring(cookieName.length))
		}
	}
	return ''
}

function ensureFormHasCsrfToken(form) {
	// Ensure normal HTML POST forms submit the CSRF token.
	if (!form || !form.getAttribute) {
		return
	}
	var method = (form.getAttribute('method') || form.method || '').toLowerCase()
	if (method !== 'post') {
		return
	}
	var token = getCsrfToken()
	if (!token) {
		return
	}
	var existingField = form.querySelector("input[name='_csrf_token']")
	if (!existingField) {
		existingField = document.createElement('input')
		existingField.setAttribute('type', 'hidden')
		existingField.setAttribute('name', '_csrf_token')
		form.appendChild(existingField)
	}
	existingField.setAttribute('value', token)
}

function initializeCsrfProtection() {
	// Add CSRF protection to all regular POST forms and jQuery AJAX calls.
	if (typeof document === 'undefined') {
		return
	}
	Array.prototype.forEach.call(document.getElementsByTagName('form'), ensureFormHasCsrfToken)
	if (!window.__omfCsrfFormHookRegistered) {
		document.addEventListener('submit', function(event) {
			ensureFormHasCsrfToken(event.target)
		}, true)
		window.__omfCsrfFormHookRegistered = true
	}
	if (window.jQuery && !window.__omfCsrfAjaxSetup) {
		window.jQuery.ajaxSetup({
			beforeSend: function(xhr, settings) {
				var method = String((settings && (settings.type || settings.method)) || 'GET').toUpperCase()
				if (!/^(GET|HEAD|OPTIONS|TRACE)$/.test(method)) {
					var token = getCsrfToken()
					if (token) {
						xhr.setRequestHeader('X-CSRFToken', token)
					}
				}
			}
		})
		window.__omfCsrfAjaxSetup = true
	}
}

if (document.readyState === 'loading') {
	document.addEventListener('DOMContentLoaded', initializeCsrfProtection)
} else {
	initializeCsrfProtection()
}

function gebi(id) {
	// Shorten a much-used method name:
	return document.getElementById(id)
}

function time(func) {
	// How long does func take to execute?
	var start = +new Date()
	func()
	var end =  +new Date()
	return end - start
}

function round(number,precision) {
	// Simple rounding function used a couple different places.
	return parseFloat(number.toPrecision(precision))
}

function dropPill(thisButton, name) {
	// Drop down a pill menu, used on home, transEdit, etc.
	thisButton.style.color= 'black'
	thisButton.style.background= '#F8F8F8'
	thisButton.style.textAlign = 'left'
	thisButton.nextSibling.nextSibling.style.display = 'inline-block'
	thisButton.innerHTML = name + ' ▴'
	function clickCloseEvent() {
		thisButton.nextSibling.nextSibling.style.display = 'none'
		thisButton.innerHTML = name + ' ▾'
		this.removeEventListener('click', arguments.callee, true)
		thisButton.style.color= 'white'
		thisButton.style.background= 'transparent'
		if (window.event.toElement==thisButton) {event.stopPropagation()}
	}
	document.body.addEventListener('click', clickCloseEvent, true)
}
function clickCloseEvent(labelName, buttonName) {
	// close handler for dropdown menus on home, transEdit, etc. Pages also call it at load, when there is no event.
	var thisButton = document.getElementById(buttonName);
	thisButton.nextSibling.nextSibling.style.display = 'none'
	thisButton.innerHTML = labelName + ' ▾'
	this.removeEventListener('click', arguments.callee, true)
	if (window.event && window.event.toElement==thisButton) {event.stopPropagation()}
}

function delimitNumbers(nStr) {
	// Add commas to numbers and round to a decent length.
	nStr += ''
	x = nStr.split('.')
	x1 = x[0]
	x2 = x.length > 1 ? '.' + x[1] : ''
	rgx = /(\d+)(\d{3})/
	while (rgx.test(x1)) {
		x1 = x1.replace(rgx, '$1' + ',' + '$2')
	}
	return x1 + x2
}

function post_to_url(path, params, method) {
	// helper function for cancelModel, deleteModel, shareModel, duplicateModel, createModelName.
	method = method || 'post' // Set method to post by default, if not specified.
	params = params || {}
	if (String(method).toUpperCase() === 'POST' && !params.hasOwnProperty('_csrf_token')) {
		params._csrf_token = getCsrfToken()
	}
	var form = document.createElement('form')
	form.setAttribute('method', method)
	form.setAttribute('action', path)
	for(var key in params) {
		if(params.hasOwnProperty(key)) {
			var hiddenField = document.createElement('input')
			hiddenField.setAttribute('type', 'hidden')
			hiddenField.setAttribute('name', key)
			hiddenField.setAttribute('value', params[key])
			form.appendChild(hiddenField)
		}
	}
	document.body.appendChild(form)
	form.submit()
}

function cancelModel() {
	// Cancels model execution via the button on each model page.
	params = {user:allInputData.user,
		modelName:allInputData.modelName,
		modelType:allInputData.modelType}
	post_to_url("/cancelModel/", params, "POST")
}

function deleteModel() {
	// Warn before deleting when user hits delete button on model.
	if (confirm("Deleting this model cannot be undone. Continue?")){
		post_to_url("/delete/Model/" + encodeURIComponent(allInputData.user) + "/" + encodeURIComponent(allInputData.modelName), {}, "POST")
	} else {
		return false
	}
}

function shareModel() {
	// Display dialog and handle user inputs for the share model button.
	const viewers = allInputData.viewers == null ? [] : allInputData.viewers;
	const modal = document.createElement("div");
	modal.id = "emailModal";
	const modalContent = document.createElement("div");
	modalContent.id = "emailModalContent";
	modal.append(modalContent);
	// Add title and instructions
	const h = document.createElement("h1");
	h.textContent = "Share";
	modalContent.append(h);
	const p = document.createElement("p");
	p.textContent = "As the model owner, you may view, duplicate, run, share, and delete this model. " + 
		"Users that you choose to share with may only view and duplicate this model.";
	modalContent.append(p);
	const privacyIndicator = document.createElement("p");
	if (viewers.length === 0) {
		privacyIndicator.textContent = "The model is currently private."
	} else {
		privacyIndicator.textContent = "The model is currently shared."
	}
	modalContent.append(privacyIndicator);
	// Create form and table
	const form = document.createElement("form");
	modalContent.append(form);
	const div = document.createElement("div");
	div.classList.add("tableContainer");
	form.append(div);
	
	const table = document.createElement("table");
	div.append(table);
	const tbody = document.createElement("tbody");
	table.append(tbody);
	for (const email of viewers) {
		const row = getEmailRow()
		row.querySelector("input[name='email']").value = email;
		tbody.append(row);
	}
	// Add add button
	const addButton = getAddButton();
	form.append(addButton);
	// Add buttons
	const buttonDiv = document.createElement("div");
	buttonDiv.classList.add("buttonDiv");
	form.append(buttonDiv);
	const submitButton = getSubmitButton();
	buttonDiv.append(submitButton);
	const closeButton = getCloseButton();
	buttonDiv.append(closeButton);
	form.addEventListener("submit", e => {
		e.preventDefault();
		submitButton.disabled = true;
		const formData = new FormData(form);
		formData.set("user", allInputData.user);
		formData.set("modelName", allInputData.modelName);
		$.ajax({
			type: "POST",
			url: "/shareModel",
			data: formData,
			processData: false,
			contentType: false
		}).done(function(data, text, jqXHR) {
			const emails = JSON.parse(jqXHR.responseText);
			allInputData.viewers = emails;
			closeButton.click();
			shareModel();
			alert("Successfully updated your selection of shared users.");
		}).fail(function(jqXHR, textStatus, errorThrown) {
			resetInvalidFlags();
			if (jqXHR.status === 409) {
				alert(jqXHR.responseText);
			} else if (jqXHR.status === 400) {
				try {
					// Blocked emails (self-share, admin) — mark specific inputs
					const invalidEmails = JSON.parse(jqXHR.responseText);
					Array.from(tbody.getElementsByTagName("input")).forEach(input => {
						if (invalidEmails.includes(input.value)) {
							const td = input.parentElement.nextElementSibling;
							td.removeAttribute("style");
						}
					});
				} catch (e) {
					// Generic error (e.g., user not found) — show message
					alert(jqXHR.responseText);
				}
			}

		}).always(function() {
			submitButton.disabled = false;
		});
	});
	document.body.prepend(modal);

	function resetInvalidFlags() {
		Array.from(tbody.querySelectorAll("td[data-isinvalid='true']")).forEach(td => {
			td.style.display = "none";
		});
	}

	function getSubmitButton() {
		const submitButton = document.createElement("button");
		submitButton.type = "submit";
		submitButton.style.marginRight = "14px";
		submitButton.textContent = "Update Sharing";
		return submitButton;
	}

	function getCloseButton() {
		const closeButton = document.createElement("button");
		closeButton.textContent = "Close";
		closeButton.classList.add("deleteButton");
		closeButton.type = "button";
		closeButton.addEventListener("click", function() {
			document.getElementById("emailModal").remove();
		});
		return closeButton;
	}

	function getEmailRow() {
		const row = document.createElement("tr");
		let cell = document.createElement("td");
		row.append(cell);
		const deleteButton = document.createElement("button");
		deleteButton.type = "button";
		deleteButton.classList.add("deleteButton");
		deleteButton.innerHTML = "&#9587;"
		deleteButton.addEventListener("click", function() {
			row.remove();
		});
		cell.append(deleteButton);
		cell = document.createElement("td");
		row.append(cell);
		const input = document.createElement("input");
		input.type = "text";
		input.name = "email";
		input.required = true; // don't let the user submit an empty string as an email
		cell.append(input);
		cell = document.createElement("td");
		cell.textContent = "Invalid username";
		cell.dataset.isinvalid = "true";
		cell.style.display = "none";
		row.append(cell);
		input.addEventListener("change", () => { cell.style.display = "none"; })
		return row;
	}

	function getAddButton() {
		const addButton = document.createElement("button");
		addButton.type = "button";
		addButton.textContent = "Add User";
		addButton.addEventListener("click", function() {
			const emailRow = getEmailRow();
			tbody.prepend(emailRow);
		});
		return addButton;
	}
}

function duplicateModel() {
	// handle user input when user hits the duplicate model button.
	newName = prompt("Create a duplicate with name", allInputData.modelName)
	while (! /^[\w\s]+$/.test(newName)){
		newName = prompt("Public a copy with new name, only letters, digits and underscore are allowed in the model name.\nPlease rename your new model", allInputData.modelName)
	}
	if (newName) {
		$.ajax({url:"/uniqObjName/Model/" + encodeURIComponent(currentUser) + "/" + encodeURIComponent(newName)}).done(function(data) {
			if (data.exists) {
				alert("There is already a model named " + newName)
				duplicateModel()
			} else {
				post_to_url("/duplicateModel/" + encodeURIComponent(allInputData.user) + "/" + encodeURIComponent(allInputData.modelName) + "/", {"newName":newName})
			}
		}).fail(function(jqXHR, textStatus, errorThrown) {
			alert("AJAX request failed to get a successful response from the server.");
		})
	}
}

function showInputs(selector, show) {
	// Show or hide the elements selector matches; while hidden, their inputs still post their values but park required and pattern in data- attributes, so they cannot block a run.
	$(selector).toggle(show).find('input, select, textarea').each(function(i, input) {
		['required', 'pattern'].forEach(function(name) {
			var from = show ? 'data-' + name : name
			if (input.hasAttribute(from)) {
				input.setAttribute(show ? name : 'data-' + name, input.getAttribute(from))
				input.removeAttribute(from)
			}
		})
	})
}

function isFormValid() {
	// Model forms prevent the default submit. Check this form's native constraints
	// so empty optional controls and disabled settings cannot block a run.
	var inputForm = document.forms.namedItem('inputForm') || document.forms[0]
	if (inputForm.reportValidity()) {
		inputForm.submit()
	}
}

function createModelName(modelType, modelName) {
	// get model name before creation and check to make sure it's not a duplicate.
	var username = sessionStorage.getItem('user');
	console.log(username)
	if (typeof(modelName)==='undefined') modelName = '';
	modelName = prompt("Create a model with name", modelName)
	while (! /^[\w\s]+$/.test(modelName)){
		modelName = prompt("Only letters, digits and underscore are allowed in the model name.\nPlease rename your new model")
	}
	if (modelName) {
		$.ajax({
			url:"/uniqObjName/Model/" + encodeURIComponent(username) + "/" + encodeURIComponent(modelName)
		}).done(function(data) {
			if (data.exists) {
				alert("There is already a model named " + modelName)
				createModelName(modelType, modelName)
			} else {
				post_to_url("/newModel/" + encodeURIComponent(modelType) + "/" + encodeURIComponent(modelName))
			}
		}).fail(function(jqXHR, textStatus, errorThrown) {
			alert("AJAX request failed to get a successful response from the server.");
		});
	}
}

function editFeeder(modelName, feederNum) {
	// TODO: remove, replace with just having the button open a new window with the edit feeder route. But... can buttons be forced to open a new window?
	console.log("modelName:",modelName)
	studyUser = allInputData.user
	window.open('/displayMap/' + encodeURIComponent(studyUser) + '/' + encodeURIComponent(modelName) + '/' + feederNum, '_blank');
}

// Shared file chooser for model input pages (macro in omf/templates/fileChooser.html).
// The form posts the chosen file itself, which the server saves in the model folder. The user
// can view, edit or clear the file before Run.
var omfFileChooser = (function() {
	// Larger files can be viewed (the first part only) but not edited in the browser.
	var MAX_VIEW_CHARS = 1000000
	var MAX_EDIT_CHARS = 5000000
	var BINARY_EXTENSIONS = ['h5', 'hdf5', 'keras', 'xlsx', 'xls', 'zip', 'gz', 'tar', 'pkl', 'pickle', 'npy', 'npz', 'mat', 'png', 'jpg', 'jpeg', 'gif', 'pdf', 'docx', 'parquet', 'sqlite', 'db']
	var modal = null
	var pendingRead = null

	function findIn(root, attributeName) {
		// Look up the chooser's own elements inside it, so duplicate ids elsewhere on the page do not matter.
		var id = root.getAttribute(attributeName)
		return root.querySelector('[id="' + id.replace(/(["\\])/g, '\\$1') + '"]')
	}

	function parts(element) {
		var root = element.closest('.omfFileChooser')
		return {
			root: root,
			fileInput: findIn(root, 'data-file-input-id'),
			nameInput: findIn(root, 'data-name-id'),
			dataFileNameInput: findIn(root, 'data-data-file-name-id')
		}
	}

	function displayName(p) {
		if (p.fileInput.files.length) {
			return p.fileInput.files[0].name
		}
		return p.nameInput.value || p.dataFileNameInput.value
	}

	function isBinaryName(name) {
		var match = /\.([A-Za-z0-9]+)$/.exec(name || '')
		return !!match && BINARY_EXTENSIONS.indexOf(match[1].toLowerCase()) !== -1
	}

	function setEdited(p, edited) {
		var badge = p.root.querySelector('.omfFileChooserEdited')
		if (badge) {
			badge.hidden = !edited
		}
	}

	function deleteMarker(p) {
		return p.root.querySelector('input[name="_omfDeleteFile"]')
	}

	function unmarkDelete(p) {
		var marker = deleteMarker(p)
		if (marker) {
			marker.parentNode.removeChild(marker)
		}
	}

	function pageValue(id) {
		var element = document.getElementById(id)
		if (element && element.value) {
			return element.value
		}
		return (typeof allInputData !== 'undefined' && allInputData) ? allInputData[id] : ''
	}

	function storedFileUrl(fileName) {
		return '/downloadModelData/' + encodeURIComponent(pageValue('user')) + '/' + encodeURIComponent(pageValue('modelName')) + '/' + encodeURIComponent(fileName)
	}

	function describe(text) {
		var lines = text ? text.split('\n').length - (text.charAt(text.length - 1) === '\n' ? 1 : 0) : 0
		return lines.toLocaleString() + (lines === 1 ? ' line, ' : ' lines, ') + text.length.toLocaleString() + ' characters.'
	}

	function savedText(p) {
		// A model saved before this input was an upload keeps the file's text in its inputs (under x or xData for
		// xDataFileName) until its next Run writes the stored copy.
		var inputs = typeof allInputData !== 'undefined' && allInputData, id = p.dataFileNameInput.id, x = id.replace(/DataFileName$/, '')
		var saved = inputs && !inputs[id] ? inputs[x] || inputs[x + 'Data'] : null
		return saved && typeof saved === 'object' ? JSON.stringify(saved) : saved
	}

	function loadText(p, callback) {
		// View and Edit share a dialog. Only the latest request may open it, and
		// only while the chooser still points at the file that started the read.
		pendingRead = p
		var selected = p.fileInput.files[0]
		var nameAtStart = p.nameInput.value
		function done(error, text) {
			if (pendingRead !== p) return
			pendingRead = null
			if (p.fileInput.files[0] !== selected || p.nameInput.value !== nameAtStart) return
			callback(error, text)
		}

		// Get the file's text: the newly chosen file, a saved model's text, or else the copy stored with the model.
		var name = displayName(p), saved = savedText(p)
		if (deleteMarker(p)) {
			return done('This file will be deleted when you run the model.')
		}
		if (!p.nameInput.value && !saved) {
			return done('No file has been chosen.')
		}
		if (isBinaryName(name)) {
			return done('"' + name + '" is a binary file, so it cannot be shown as text.')
		}
		if (p.fileInput.files.length) {
			var reader = new FileReader()
			reader.onload = function() { done(null, reader.result) }
			reader.onerror = function() { done('The file could not be read.') }
			reader.readAsText(p.fileInput.files[0])
			return
		}
		if (saved) {
			return done(null, saved)
		}
		fetch(storedFileUrl(p.dataFileNameInput.value), {credentials: 'same-origin'}).then(function(response) {
			// A redirect means a login or permission check answered with a page instead of the file.
			if (!response.ok || response.redirected) {
				throw new Error('HTTP ' + response.status)
			}
			return response.text()
		}).then(function(text) {
			done(null, text)
		}, function() {
			done('The stored copy of this file could not be loaded. If your session has expired, reload the page and try again.')
		})
	}

	function closeModal() {
		if (modal) {
			modal.style.display = 'none'
			modal.querySelector('.omfFileChooserText').value = ''
			modal.returnFocus.focus()
		}
	}

	function requestClose() {
		// Closing without Save keeps the file as it was, so ask first if the text was changed.
		var textArea = modal.querySelector('.omfFileChooserText')
		if (modal.originalText !== null && textArea.value !== modal.originalText && !confirm('Discard your changes to this file?')) {
			return
		}
		closeModal()
	}

	function openModal(p, title, info, text, onSave) {
		if (!modal) {
			modal = document.createElement('div')
			modal.className = 'omfFileChooserModal'
			modal.innerHTML = '<div class="omfFileChooserDialog" role="dialog" aria-modal="true">' +
				'<p class="omfFileChooserTitle"></p>' +
				'<p class="omfFileChooserInfo"></p>' +
				'<textarea class="omfFileChooserText" spellcheck="false" wrap="off"></textarea>' +
				'<div class="omfFileChooserDialogButtons">' +
				'<button type="button" class="omfFileChooserSave">Save</button>' +
				'<button type="button" class="omfFileChooserCancel">Close</button>' +
				'</div></div>'
			document.body.appendChild(modal)
			modal.querySelector('.omfFileChooserCancel').addEventListener('click', requestClose)
			// Close on a click on the backdrop, but not when a text selection merely ends there.
			var pressedOnBackdrop = false
			modal.addEventListener('mousedown', function(event) {
				pressedOnBackdrop = event.target === modal
			})
			modal.addEventListener('click', function(event) {
				if (event.target === modal && pressedOnBackdrop) {
					requestClose()
				}
			})
			document.addEventListener('keydown', function(event) {
				if (event.key === 'Escape' && modal.style.display !== 'none') {
					requestClose()
				}
			})
		}
		modal.returnFocus = p.root.querySelector('.omfFileChooserToggle')
		var textArea = modal.querySelector('.omfFileChooserText')
		var saveButton = modal.querySelector('.omfFileChooserSave')
		modal.querySelector('.omfFileChooserTitle').textContent = title
		modal.querySelector('.omfFileChooserInfo').textContent = info
		textArea.value = text
		textArea.readOnly = !onSave
		// Compare later edits with the text as the box holds it (browsers turn CRLF line breaks into LF).
		modal.originalText = onSave ? textArea.value : null
		saveButton.style.display = onSave ? '' : 'none'
		saveButton.onclick = function() {
			onSave(textArea.value)
			closeModal()
		}
		modal.querySelector('.omfFileChooserCancel').textContent = onSave ? 'Cancel' : 'Close'
		modal.style.display = ''
		textArea.scrollTop = 0
		textArea.focus()
	}

	function choose(fileInput) {
		var p = parts(fileInput)
		var file = fileInput.files[0]
		if (!file) {
			return
		}
		p.nameInput.value = file.name
		setEdited(p, false)
		unmarkDelete(p)
	}

	function view(button) {
		var p = parts(button)
		loadText(p, function(error, text) {
			if (error) {
				return alert(error)
			}
			var info = describe(text)
			if (text.length > MAX_VIEW_CHARS) {
				info += ' Showing the first ' + MAX_VIEW_CHARS.toLocaleString() + ' characters.'
				text = text.slice(0, MAX_VIEW_CHARS)
			}
			openModal(p, displayName(p), info, text, null)
		})
	}

	function save(p, text) {
		// Replace the chosen or stored file with the edited text; it is uploaded on Run.
		var name = displayName(p)
		var transfer = new DataTransfer()
		transfer.items.add(new File([text], name, {type: 'text/plain'}))
		p.fileInput.files = transfer.files
		if (!p.nameInput.value) {
			p.nameInput.value = name
		}
		unmarkDelete(p)
		setEdited(p, true)
	}

	function edit(button) {
		var p = parts(button)
		if (p.fileInput.disabled) {
			return alert('This file input is turned off by another setting on this page.')
		}
		loadText(p, function(error, text) {
			if (error) {
				return alert(error)
			}
			if (text.length > MAX_EDIT_CHARS) {
				return alert('This file is too large to edit in the browser. Edit it on your computer and choose it again.')
			}
			openModal(p, 'Editing ' + displayName(p), describe(text) + ' Save keeps your changes for the next Run.', text, function(newText) {
				save(p, newText)
			})
		})
	}

	function clear(button) {
		var p = parts(button)
		if (p.fileInput.disabled) {
			return alert('This file input is turned off by another setting on this page.')
		}
		if (p.fileInput.files.length) {
			// Discard the file chosen or edited in this browser; the copy stored with the model stays.
			p.fileInput.value = ''
			p.nameInput.value = p.nameInput.defaultValue
			setEdited(p, false)
			return
		}
		if (!p.nameInput.value || deleteMarker(p)) {
			return
		}
		if (!confirm('Delete the stored copy of ' + p.nameInput.value + ' from this model when you next run it? If the model needs this file, choose another one before you run it.')) {
			return
		}
		p.nameInput.value = ''
		// Ask the server to delete the stored copy when the model is run.
		var marker = document.createElement('input')
		marker.type = 'hidden'
		marker.name = '_omfDeleteFile'
		marker.value = p.dataFileNameInput.value
		p.root.appendChild(marker)
	}

	function prepareActions(root) {
		var p = parts(root)
		var toggle = root.querySelector('.omfFileChooserToggle')
		var menu = root.querySelector('.omfFileChooserActions')
		var actions = {browse: function() { p.fileInput.click() }, view: view, edit: edit, clear: clear}
		// Browsers without the Popover API ignore the popover attributes, so this script opens and closes the menu.
		var popover = typeof menu.showPopover === 'function'
		function isOpen() {
			return popover ? menu.matches(':popover-open') : !menu.hidden
		}
		function close() {
			if (!isOpen()) return
			if (popover) {
				menu.hidePopover()
			} else {
				menu.hidden = true
				toggle.setAttribute('aria-expanded', 'false')
			}
		}
		function prepareButtons() {
			// Model settings can disable uploads after page load. Stored files stay viewable.
			menu.querySelectorAll('button').forEach(function(button) {
				button.disabled = p.fileInput.disabled && button.dataset.action !== 'view'
			})
		}
		if (popover) {
			menu.addEventListener('beforetoggle', function(event) {
				if (event.newState === 'open') prepareButtons()
			})
		} else {
			// omf.css places the menu under its button. Drop the popover attributes so that only this script opens it.
			root.classList.add('omfFileChooserNoPopover')
			toggle.removeAttribute('popovertarget')
			menu.removeAttribute('popover')
			menu.hidden = true
			toggle.setAttribute('aria-expanded', 'false')
			toggle.setAttribute('aria-controls', menu.id)
			toggle.addEventListener('click', function() {
				if (isOpen()) return close()
				prepareButtons()
				menu.hidden = false
				toggle.setAttribute('aria-expanded', 'true')
			})
			// Close on outside clicks and Escape, as a popover does.
			document.addEventListener('click', function(event) {
				if (!root.contains(event.target)) close()
			})
			root.addEventListener('keydown', function(event) {
				if (event.key === 'Escape' && isOpen()) {
					close()
					toggle.focus()
				}
			})
		}
		menu.addEventListener('click', function(event) {
			var button = event.target.closest('button')
			if (!button) return
			close()
			actions[button.dataset.action](button)
		})
		// Also close when tabbing away.
		root.addEventListener('focusout', function(event) {
			var next = event.relatedTarget
			if (next && next !== toggle && !menu.contains(next)) close()
		})
	}

	function prepareForms() {
		// Choosers post files, which only multipart forms can carry.
		var choosers = document.querySelectorAll('.omfFileChooser')
		for (var i = 0; i < choosers.length; i++) {
			prepareActions(choosers[i])
			var form = choosers[i].closest('form')
			if (form) {
				form.enctype = 'multipart/form-data'
				form.encoding = 'multipart/form-data'
			}
		}
	}

	if (document.readyState === 'loading') {
		document.addEventListener('DOMContentLoaded', prepareForms)
	} else {
		prepareForms()
	}

	return {choose: choose, view: view, edit: edit, clear: clear}
})()

function parsePlotlyFigure(json) {
	// Older saved figures can contain Plotly.py 6+ binary vectors. Plotly.js 1.50.1
	// needs ordinary x/y arrays, as written by plotlyJson for new runs.
	const figure = JSON.parse(json)
	if (!figure || !Array.isArray(figure.data)) return figure
	const types = {i1: Int8Array, u1: Uint8Array, i2: Int16Array, u2: Uint16Array,
		i4: Int32Array, u4: Uint32Array, f4: Float32Array, f8: Float64Array}
	for (const trace of figure.data) {
		for (const axis of ['x', 'y']) {
			const vector = trace && trace[axis]
			if (!vector || typeof vector.bdata !== 'string' || vector.shape !== undefined ||
				typeof vector.dtype !== 'string' || !Object.prototype.hasOwnProperty.call(types, vector.dtype)) continue
			try {
				const bytes = Uint8Array.from(atob(vector.bdata), c => c.charCodeAt(0))
				const values = new types[vector.dtype](bytes.buffer)
				trace[axis] = Array.from(values, value => Number.isFinite(value) ? value : null)
			} catch {
				// Leave a malformed vector alone so the other traces can still render.
			}
		}
	}
	return figure
}
