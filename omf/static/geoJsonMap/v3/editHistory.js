export { EditHistory };
import { Feature } from './feature.js';

/**
 * - The undo and redo history of the map editor
 * - Each step stores, for every feature that the step changed, a copy of the feature before and after the step, keyed by treeKey. A copy is null
 *   when the feature did not exist. Undo and redo put every one of those features back into one of its two states, so IDs, names and connections
 *   come back exactly as they were and nothing points at a feature that is not there
 * - Feature and FeatureGraph report each change through FeatureGraph.recordChange() before they make it. A step starts with begin() or
 *   transact() and ends when the outermost one ends. A change made outside any step, such as by a view that calls Feature.setProperty() itself,
 *   becomes a step of its own when the current task finishes
 * - The feeder's "omd" feature is left out: its attachments are changed in place by the color and GeoJSON tools, which do not go through this
 *   history, so restoring an old copy of it could silently undo them
 */
class EditHistory {
    #graph;
    #limit;
    #maxChanges;
    #onInsert;
    #undoStack = [];
    #redoStack = [];
    #step = null;
    #depth = 0;
    #gesture = false;
    #applying = false;
    #listeners = [];

    /**
     * @param {FeatureGraph} graph
     * @param {Object} [options]
     * @param {number} [options.limit=100] - the most steps to keep
     * @param {number} [options.maxChanges=200000] - the most feature copies to keep across all steps, so that repeated bulk edits of a large feeder
     *  cannot use up the browser's memory. The oldest steps are dropped first, but the newest step is always kept
     * @param {Function} [options.onInsert] - called with each feature that undo or redo puts back into the graph, so that views can draw it
     */
    constructor(graph, {limit = 100, maxChanges = 200000, onInsert = () => {}} = {}) {
        this.#graph = graph;
        this.#limit = limit;
        this.#maxChanges = maxChanges;
        this.#onInsert = onInsert;
        graph.setHistory(this);
    }

    get canUndo() {
        return this.#undoStack.length > 0;
    }

    get canRedo() {
        return this.#redoStack.length > 0;
    }

    get undoLabel() {
        return this.#undoStack.at(-1)?.label ?? '';
    }

    get redoLabel() {
        return this.#redoStack.at(-1)?.label ?? '';
    }

    get size() {
        return this.#undoStack.length;
    }

    /**
     * @returns {boolean} whether undo or redo is putting features back right now. Views that redraw on every change can wait for the next
     *  notification instead, which comes once the whole step is back
     */
    get applying() {
        return this.#applying;
    }

    /**
     * @param {Function} listener - called with this history after every change to the undo or redo stack
     */
    subscribe(listener) {
        this.#listeners.push(listener);
    }

    /**
     * - Run fn as one step. Steps nest: only the outermost one is recorded
     * @param {string} label - what the step did, for the undo and redo buttons
     * @param {Function} fn
     */
    transact(label, fn) {
        this.begin(label);
        try {
            return fn();
        } finally {
            this.end();
        }
    }

    begin(label = '') {
        if (this.#step === null) {
            this.#step = {label, entries: new Map()};
        } else if (!this.#step.label) {
            this.#step.label = label;
        }
        this.#depth++;
    }

    end() {
        if (this.#depth === 0) {
            return;
        }
        this.#depth--;
        if (this.#depth === 0) {
            this.#commit();
        }
    }

    /**
     * - Start a step that lasts until endGesture(), such as dragging a node. Calling it again before endGesture() does nothing
     * @param {string} label
     */
    beginGesture(label) {
        if (this.#gesture) {
            return;
        }
        this.#gesture = true;
        this.begin(label);
    }

    endGesture() {
        if (!this.#gesture) {
            return;
        }
        this.#gesture = false;
        this.end();
    }

    /**
     * - Remember the state of a feature before the current step first changes it. FeatureGraph calls this
     * @param {Feature} feature - a feature that is about to change, be inserted or be deleted
     */
    touch(feature) {
        const key = feature.getProperty('treeKey', 'meta');
        if (this.#applying || key === 'omd' || this.#step?.entries.has(key)) {
            return;
        }
        let snapshot = null;
        if (this.#graph.hasObservable(key)) {
            // - Ignore a feature that is no longer in the graph, such as one that a stale view still holds
            if (this.#graph.getObservable(key) !== feature) {
                return;
            }
            snapshot = feature.getSnapshot();
        }
        if (this.#step === null) {
            this.#step = {label: '', entries: new Map()};
            queueMicrotask(() => {
                if (this.#depth === 0) {
                    this.#commit();
                }
            });
        }
        this.#step.entries.set(key, snapshot);
    }

    undo() {
        return this.#move(this.#undoStack, this.#redoStack, 'before');
    }

    redo() {
        return this.#move(this.#redoStack, this.#undoStack, 'after');
    }

    clear() {
        this.#undoStack = [];
        this.#redoStack = [];
        this.#notify();
    }

    #notify() {
        this.#listeners.forEach(listener => listener(this));
    }

    #snapshot(key) {
        return this.#graph.hasObservable(key) ? this.#graph.getObservable(key).getSnapshot() : null;
    }

    #commit() {
        const step = this.#step;
        this.#step = null;
        if (step === null) {
            return;
        }
        const changes = [];
        for (const [key, before] of step.entries) {
            const after = this.#snapshot(key);
            if (JSON.stringify(before) !== JSON.stringify(after)) {
                changes.push({key, before, after});
            }
        }
        if (changes.length === 0) {
            return;
        }
        this.#undoStack.push({label: step.label || 'Edit', changes});
        let total = this.#undoStack.reduce((sum, s) => sum + s.changes.length, 0);
        while (this.#undoStack.length > 1 && (this.#undoStack.length > this.#limit || total > this.#maxChanges)) {
            total -= this.#undoStack.shift().changes.length;
        }
        this.#redoStack = [];
        this.#notify();
    }

    #move(from, to, side) {
        // - Never undo in the middle of a step, such as while a node is being dragged
        if (this.#depth > 0) {
            return false;
        }
        // - A change made outside a step and not yet recorded is the newest step
        this.#commit();
        const step = from.pop();
        if (step === undefined) {
            return false;
        }
        this.#applying = true;
        try {
            this.#restore(step.changes, side);
        } catch (e) {
            // - If the circuit could not be put back exactly, the other steps may no longer apply to it
            this.#undoStack = [];
            this.#redoStack = [];
            this.#notify();
            throw e;
        } finally {
            this.#applying = false;
        }
        to.push(step);
        this.#notify();
        return true;
    }

    /**
     * - Put each changed feature into its state on one side of a step
     * @param {Array} changes - [{key, before, after}]
     * @param {string} side - "before" or "after"
     */
    #restore(changes, side) {
        const graph = this.#graph;
        const inserts = [];
        const updates = [];
        const removals = [];
        for (const change of changes) {
            const target = change[side];
            const exists = graph.hasObservable(change.key);
            if (target === null) {
                if (exists) {
                    removals.push(graph.getObservable(change.key));
                }
            } else if (exists) {
                updates.push([graph.getObservable(change.key), target]);
            } else {
                inserts.push(new Feature(structuredClone(target)));
            }
        }
        // - 1) Put back nodes and configuration objects, which lines may connect to
        for (const feature of inserts.filter(f => !f.isLine())) {
            this.#insert(feature);
        }
        // - 2) Change features that exist on both sides: names first, so that connections can find them, then connections, then everything else
        const treeProps = target => target.properties.treeProps ?? {};
        const same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
        const setProps = (keys) => {
            for (const [feature, target] of updates) {
                const want = treeProps(target);
                for (const key of keys ?? Object.keys(want)) {
                    if (want.hasOwnProperty(key) && (!feature.hasProperty(key) || !same(feature.getProperty(key), want[key]))) {
                        feature.setProperty(key, structuredClone(want[key]));
                    }
                }
            }
        };
        setProps(['name']);
        setProps(['parent', 'from', 'to']);
        setProps();
        for (const [feature, target] of updates) {
            const want = treeProps(target);
            if (feature.hasProperty('treeProps', 'meta')) {
                for (const key of Object.keys(feature.getProperties('treeProps'))) {
                    if (!want.hasOwnProperty(key)) {
                        feature.deleteProperty(key);
                    }
                }
                feature.orderProperties(Object.keys(want));
            }
            // - Other top-level properties, apart from the feature's ID and its treeProps
            for (const key of Object.keys(target.properties)) {
                if (!['treeKey', 'treeProps'].includes(key) && !same(feature.getProperties('meta')[key], target.properties[key])) {
                    feature.setProperty(key, structuredClone(target.properties[key]), 'meta');
                }
            }
            for (const key of Object.keys(feature.getProperties('meta'))) {
                if (!target.properties.hasOwnProperty(key)) {
                    feature.deleteProperty(key, 'meta');
                }
            }
            feature.orderProperties(Object.keys(target.properties), 'meta');
        }
        // - Nodes move their lines, so set node coordinates before line coordinates. A line also moves the lines attached to it, such as the
        //   dotted line to a child of the line, which may already be in place. Repeat until nothing moves, so that every feature ends up where
        //   the step left it
        for (let pass = 0, moved = true; moved && pass < 3; pass++) {
            moved = false;
            for (const lines of [false, true]) {
                for (const [feature, target] of updates) {
                    if (feature.isLine() === lines && feature.hasCoordinates() && !same(feature.getCoordinates(), target.geometry.coordinates)) {
                        feature.setCoordinates(structuredClone(target.geometry.coordinates));
                        graph.markNodesAsUnvisited();
                        moved = true;
                    }
                }
            }
        }
        // - 3) Put back lines once the features they connect exist. A line can connect to another line, so repeat until none are left
        let pending = inserts.filter(f => f.isLine() && !f.isParentChildLine());
        while (pending.length > 0) {
            const ready = pending.filter(f => graph.hasName(f.getProperty('from')) && graph.hasName(f.getProperty('to')));
            if (ready.length === 0) {
                throw Error(`Could not reconnect the line "${pending[0].getProperty('name')}".`);
            }
            ready.forEach(f => this.#insert(f));
            pending = pending.filter(f => !ready.includes(f));
        }
        inserts.filter(f => f.isParentChildLine()).forEach(f => this.#insert(f));
        // - 4) Remove features that did not exist. Every other feature is marked as visited so that deleting a node or line does not also delete
        //   its neighbors: any neighbor that should go is in this step too
        if (removals.length > 0) {
            const removing = new Set(removals.map(f => f.getProperty('treeKey', 'meta')));
            graph.markNodesAsVisited(key => !removing.has(key));
            try {
                for (const feature of [...removals.filter(f => f.isLine()), ...removals.filter(f => !f.isLine())]) {
                    if (graph.hasObservable(feature.getProperty('treeKey', 'meta'))) {
                        feature.deleteObservable();
                    }
                }
            } finally {
                graph.markNodesAsUnvisited();
            }
        }
        // - 5) Check the result
        for (const change of changes) {
            if (!same(this.#snapshot(change.key), change[side])) {
                throw Error(`The object with ID ${change.key} could not be restored.`);
            }
        }
    }

    #insert(feature) {
        this.#graph.insertObservable(feature);
        this.#onInsert(feature);
    }
}
