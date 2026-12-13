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
    #edit = null;
    #applying = false;

    constructor(controller, map) {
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
    }

    #button(label, action) {
        const button = document.createElement('button');
        button.type = 'button';
        button.textContent = label;
        button.addEventListener('click', action);
        return button;
    }

    actionsFor(feature) {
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
            const button = this.#button(label, () => {
                const trace = this.#controller.observableGraph.trace(feature, label.toLowerCase());
                this.select(trace, label + ' from ' + feature.getProperty('name'));
            });
            button.title = 'Trace ' + label.toLowerCase() + ' using line direction, regardless of switch state';
            actions.append(button);
        }
        return actions;
    }

    select(features, trace = '') {
        this.#map.closePopup();
        this.#overlay.clearLayers();
        this.#selected = new Set();
        this.#edit = null;
        // Separate, non-interactive paths keep custom colors, search highlights and click targets intact.
        const style = {color: '#00baff', interactive: false, fill: false};
        for (const feature of features) {
            if (!trace && feature.isParentChildLine()) continue;
            const coordinates = feature.getCoordinates();
            if (feature.isNode()) {
                L.circleMarker(L.GeoJSON.coordsToLatLng(coordinates), {...style, radius: 10, weight: 4}).addTo(this.#overlay);
            } else if (feature.isLine()) {
                L.polyline(L.GeoJSON.coordsToLatLngs(coordinates), {...style, weight: 8, opacity: 0.65,
                    dashArray: feature.isParentChildLine() ? '4 8' : null}).addTo(this.#overlay);
            } else {
                continue;
            }
            if (!feature.isParentChildLine()) this.#selected.add(feature);
        }
        this.#render(trace);
    }

    #clear() {
        if (!this.#selected.size) return;
        this.#selected.clear();
        this.#overlay.clearLayers();
        this.#panel.replaceChildren();
        this.#edit = null;
    }

    // Drop stale traces after topology changes, including dragging a node.
    handleDeletedObservable() { this.#clear(); }
    handleNewObservable() { this.#clear(); }
    handleUpdatedCoordinates() { this.#clear(); }
    handleUpdatedProperty(graph, key) {
        if (this.#applying || !this.#selected.size) return;
        if (['name', 'from', 'to', 'parent'].includes(key)) {
            this.#clear();
        } else {
            this.#edit = null;
            this.#render();
        }
    }

    #render(trace = '') {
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
            note.textContent = 'Follows line direction through open switches.';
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
                const key = field.value;
                const before = items.map(f => f.getProperty(key));
                const after = before.map(old => typeof old === 'number' ? value.valueAsNumber : value.value);
                this.#edit = {key, before, after};
                this.#apply(false);
            });
            this.#panel.append(field, value, apply);
        } else if (!trace && items.length > 1) {
            this.#panel.append('No shared numeric field. Select the same equipment type and units.');
        }
        if (this.#edit) {
            const edit = this.#edit;
            this.#panel.append(this.#button((edit.undone ? 'Redo ' : 'Undo ') + edit.key,
                () => this.#apply(!edit.undone)));
        }
    }

    #apply(undo) {
        const edit = this.#edit;
        const values = undo ? edit.before : edit.after;
        this.#applying = true;
        try {
            [...this.#selected].forEach((feature, i) => this.#controller.setProperty([feature], edit.key, values[i]));
            edit.undone = undo;
        } finally {
            this.#applying = false;
        }
        this.#render();
    }
}
