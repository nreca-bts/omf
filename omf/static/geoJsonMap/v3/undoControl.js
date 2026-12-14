export { createUndoControl, isTextEntryTarget };

/**
 * @param {EventTarget} target
 * @returns {boolean} whether keyboard shortcuts on this element belong to the browser, as in a text box, so the editor must not take them. Check
 *  boxes, radio buttons, buttons and drop-down lists have no typing to undo, so the editor's shortcuts work there
 */
function isTextEntryTarget(target) {
    if (!target) {
        return false;
    }
    if (target.isContentEditable || target.tagName === 'TEXTAREA') {
        return true;
    }
    const textTypes = ['text', 'search', 'number', 'email', 'url', 'tel', 'password', 'date', 'datetime-local', 'month', 'time', 'week'];
    return target.tagName === 'INPUT' && textTypes.includes(String(target.type || 'text').toLowerCase());
}

/**
 * - Add Undo and Redo buttons to the map and the keyboard shortcuts Ctrl+Z (Cmd+Z on a Mac) for undo, and Ctrl+Shift+Z, Cmd+Shift+Z or Ctrl+Y for
 *   redo. The shortcuts are left to the browser while the cursor is in a text box, where they undo typing
 * @param {FeatureController} controller - its history is the EditHistory to drive
 * @param {Object} map - the Leaflet map
 * @returns {Object} the buttons, for tests
 */
function createUndoControl(controller, map) {
    const history = controller.history;
    const div = L.DomUtil.create('div', 'leaflet-bar undoControl');
    div.setAttribute('role', 'group');
    div.setAttribute('aria-label', 'Edit history');
    const run = (action) => {
        try {
            action();
        } catch (e) {
            console.error(e);
            alert('The edit could not be undone or redone, so the undo history was cleared. ' + e.message);
        }
    };
    const makeButton = (label, symbol, action) => {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'undoControlButton';
        button.textContent = symbol;
        button.setAttribute('aria-label', label);
        button.addEventListener('click', () => run(action));
        div.append(button);
        return button;
    };
    const undo = makeButton('Undo', '↶', () => history.undo());
    const redo = makeButton('Redo', '↷', () => history.redo());
    const update = () => {
        undo.disabled = !history.canUndo;
        redo.disabled = !history.canRedo;
        // - Labels name objects from the feeder, so they only ever go into attributes and textContent
        undo.title = history.canUndo ? `Undo: ${history.undoLabel} (Ctrl+Z)` : 'Nothing to undo';
        redo.title = history.canRedo ? `Redo: ${history.redoLabel} (Ctrl+Shift+Z or Ctrl+Y)` : 'Nothing to redo';
    };
    history.subscribe(update);
    update();
    const control = L.control({position: 'topleft'});
    control.onAdd = () => div;
    control.addTo(map);
    L.DomEvent.disableClickPropagation(div);
    // - Use the capture phase, because some panels stop keydown events from reaching the document
    document.addEventListener('keydown', (event) => {
        if (!(event.ctrlKey || event.metaKey) || event.altKey || isTextEntryTarget(event.target)) {
            return;
        }
        const key = event.key.toLowerCase();
        if (key === 'z' && !event.shiftKey) {
            run(() => history.undo());
        } else if ((key === 'z' && event.shiftKey) || (key === 'y' && event.ctrlKey && !event.shiftKey)) {
            run(() => history.redo());
        } else {
            return;
        }
        event.preventDefault();
        event.stopPropagation();
    }, true);
    // - A drag ends wherever the mouse button comes up, even off the marker or outside the map
    document.addEventListener('mouseup', () => history.endGesture(), true);
    window.addEventListener('blur', () => history.endGesture());
    return {undo, redo};
}
