export { MultiselectControl, commonNumericFields };

// Restrict batch changes to existing, unitless numeric entries in recognized fields.
// In particular, never overwrite IDs, wiring, expressions or numbers with unit suffixes.
function commonNumericFields(features) {
    if (features.length < 2) return [];
    const first = features[0].getProperties('treeProps');
    const editable = ['length', 'kw', 'kvar', 'kva', 'kv', 'normamps', 'emergamps', 'nominal_voltage',
        'rated_power', 'power_rating', 'continuous_rating', 'current_limit'];
    return Object.keys(first).filter(key => editable.includes(key.toLowerCase()) && features.every(feature => {
        const props = feature.getProperties('treeProps');
        const value = props[key];
        return props.object === first.object && props.units === first.units &&
            (typeof value === 'string' || typeof value === 'number') &&
            String(value).trim() !== '' && Number.isFinite(Number(value));
    })).sort();
}

class MultiselectControl {
    #controller;
    #map;
    #panel;
    #overlay;
    #selected = new Set();
    #applying = false;
    #stale = false;
    // - Whether traces stop at open switching devices (see FeatureGraph.trace). On by default, because a trace usually answers "what does this
    //   device feed?" The choice is kept in the viewer's browser
    respectSwitches = true;

    constructor(controller, map) {
        try {
            this.respectSwitches = localStorage.getItem('omfTraceRespectSwitches') !== 'false';
        } catch {
            // - No browser storage: keep the default
        }
        this.#controller = controller;
        this.#map = map;
        this.#overlay = L.featureGroup().addTo(map);
        this.#panel = document.createElement('section');
        this.#panel.id = 'multiselectInsert';
        this.#panel.setAttribute('aria-label', 'Circuit selection');
        const control = L.control({position: 'topright'});
        control.onAdd = () => this.#panel;
        control.addTo(map);
        L.DomEvent.disableClickPropagation(this.#panel);
        L.DomEvent.disableScrollPropagation(this.#panel);
        this.#panel.addEventListener('keydown', event => event.stopPropagation());
        controller.observableGraph.registerObserver(this);
        // - Undo and redo change every feature of a step one by one. Redraw the panel once the step is back, not once per feature: redrawing per
        //   feature made undoing a bulk edit of 18,000 nodes take 40 seconds
        controller.history?.subscribe(() => {
            if (this.#stale) {
                this.#stale = false;
                this.#render();
            }
        });
    }

    #button(label, action) {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = label;
        button.addEventListener('click', action);
        return button;
    }

    actionsFor(feature) {
        const wrapper = document.createElement('div');
        const actions = document.createElement('div');
        actions.className = 'circuitActions';
        const toggle = this.#button('± Select', () => {
            const selected = new Set(this.#selected);
            if (!selected.delete(feature)) selected.add(feature);
            this.select(selected);
        });
        toggle.title = 'Add or remove this object from the selection';
        actions.append(toggle);
        for (const label of ['Upstream', 'Downstream']) {
            const button = this.#button(label, () => this.trace(feature, label.toLowerCase()));
            button.title = 'Trace ' + label.toLowerCase() + ' using line direction';
            actions.append(button);
        }
        const option = document.createElement('label');
        option.className = 'circuitTraceOption';
        option.title = 'When checked, a trace stops at switches, fuses, reclosers and sectionalizers that are open on every phase, and at ' +
            'OpenDSS lines that are disabled or opened by a command or switch control. When unchecked, it follows line direction through them.';
        const checkbox = document.createElement('input');
        checkbox.type = 'checkbox';
        checkbox.checked = this.respectSwitches;
        checkbox.addEventListener('change', () => {
            this.respectSwitches = checkbox.checked;
            try {
                localStorage.setItem('omfTraceRespectSwitches', String(checkbox.checked));
            } catch {
                // - No browser storage: the choice lasts until the page reloads
            }
        });
        option.append(checkbox, ' Stop at open devices');
        wrapper.append(actions, option);
        return wrapper;
    }

    trace(feature, direction) {
        const stopped = new Set();
        const features = this.#controller.observableGraph.trace(feature, direction,
            {respectSwitches: this.respectSwitches, stoppedAt: stopped});
        const label = direction[0].toUpperCase() + direction.slice(1) + ' from ' + feature.getProperty('name');
        this.select(features, label, this.respectSwitches ? stopped : null);
    }

    select(features, trace = '', stopped = null) {
        this.#map.closePopup();
        this.#overlay.clearLayers();
        this.#selected = new Set();
        // Separate, non-interactive paths keep custom colors, search highlights and click targets intact.
        const style = {color: '#00baff', interactive: false, fill: false};
        for (const feature of features) {
            if (!trace && feature.isParentChildLine()) continue;
            const coordinates = feature.getCoordinates();
            if (feature.isNode()) {
                L.circleMarker(L.GeoJSON.coordsToLatLng(coordinates), {...style, radius: 10, weight: 4}).addTo(this.#overlay);
            } else if (feature.isLine()) {
                // - Open devices that stopped the trace are drawn in red
                L.polyline(L.GeoJSON.coordsToLatLngs(coordinates), {...style, weight: 8, opacity: 0.65,
                    color: stopped?.has(feature) ? '#d7263d' : style.color,
                    dashArray: feature.isParentChildLine() ? '4 8' : null}).addTo(this.#overlay);
            } else {
                continue;
            }
            if (!feature.isParentChildLine()) this.#selected.add(feature);
        }
        this.#render(trace, stopped);
    }

    #clear() {
        if (!this.#selected.size) return;
        this.#selected.clear();
        this.#overlay.clearLayers();
        this.#panel.replaceChildren();
    }

    // Drop stale traces after topology changes, including dragging a node.
    handleDeletedObservable() { this.#clear(); }
    handleNewObservable() { this.#clear(); }
    handleUpdatedCoordinates() { this.#clear(); }
    handleUpdatedProperty(graph, key) {
        if (this.#applying || !this.#selected.size) return;
        if (['name', 'from', 'to', 'parent'].includes(key)) {
            this.#clear();
        } else if (this.#controller.history?.applying) {
            this.#stale = true;
        } else {
            this.#render();
        }
    }

    #render(trace = '', stopped = null) {
        this.#panel.replaceChildren();
        if (!this.#selected.size) return;
        const items = [...this.#selected];
        const nodes = items.filter(f => f.isNode()).length;
        const heading = document.createElement('strong');
        heading.setAttribute('role', 'status');
        heading.textContent = trace || 'Selected objects';
        const count = document.createElement('div');
        const lines = items.length - nodes;
        count.textContent = nodes + (nodes === 1 ? ' node, ' : ' nodes, ') + lines + (lines === 1 ? ' line' : ' lines');
        count.title = items.slice(0, 10).map(f => f.getProperty('name')).join(', ') + (items.length > 10 ? '…' : '');
        this.#panel.append(heading, count);
        if (trace) {
            const note = document.createElement('div');
            note.className = 'circuitTraceNote';
            if (!stopped) {
                note.textContent = 'Follows line direction through open switches.';
            } else if (stopped.size === 0) {
                note.textContent = 'No open device on this path.';
            } else {
                const names = [...stopped].map(f => f.getProperty('name'));
                note.textContent = 'Stopped at ' + names.length + (names.length === 1 ? ' open device (red): ' : ' open devices (red): ') +
                    names.slice(0, 5).join(', ') + (names.length > 5 ? '…' : '');
            }
            this.#panel.append(note);
        }
        const buttons = document.createElement('div');
        buttons.className = 'circuitActions';
        buttons.append(this.#button('Zoom', () => this.#map.fitBounds(this.#overlay.getBounds(),
            {maxZoom: 19, padding: [30, 30]})), this.#button('Clear', () => this.#clear()));
        this.#panel.append(buttons);
        const keys = commonNumericFields(items);
        if (keys.length) {
            const field = document.createElement('select');
            field.setAttribute('aria-label', 'Shared numeric property');
            for (const key of keys) field.add(new Option(key, key));
            const value = document.createElement('input');
            value.type = 'number';
            value.step = 'any';
            value.required = true;
            value.placeholder = 'New value';
            value.setAttribute('aria-label', value.placeholder);
            const resetInput = () => {
                value.value = '';
                value.min = ['kw', 'kvar'].includes(field.value.toLowerCase()) ? '' : '0';
            };
            resetInput();
            field.addEventListener('change', resetInput);
            const apply = this.#button('Apply to ' + items.length, () => {
                if (!value.reportValidity() || !Number.isFinite(value.valueAsNumber)) return;
                this.#apply(field.value, value);
            });
            apply.title = 'Change every selected object at once. Undo puts back each old value.';
            this.#panel.append(field, value, apply);
        } else if (!trace && items.length > 1) {
            this.#panel.append('No shared numeric field. Select the same equipment type and units.');
        }
    }

    // A bulk edit is one step in the editor's undo history. Numbers stay numbers and text stays text.
    #apply(key, input) {
        const items = [...this.#selected];
        this.#applying = true;
        try {
            this.#controller.history.transact(`Edit ${key} of ${items.length} objects`, () => items.forEach(feature =>
                this.#controller.setProperty([feature], key, typeof feature.getProperty(key) === 'number' ? input.valueAsNumber : input.value)));
        } finally {
            this.#applying = false;
        }
        this.#render();
    }
}
