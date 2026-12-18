export { FeatureGraph, FeatureNotFoundError };
import { Feature, ObserverError, UnsupportedOperationError } from './feature.js';
import { Validity } from '../v4/mvc/models/validity/validity.js';
import { isOpenGridlabdDevice, getOpenDssElements, isOpenDssLine } from './switchState.js';

class FeatureGraph {

    #graph;         // - This points to the actual graph data structure. I'm using the Graphology library
    #keyToFeature;  // - Graphology graphs allow nodes and lines to have the same key. This is great for representing lines with children, but is annoying when trying to retrieve a feature by its key
    #nameToKey;     // - Names are not unique, so I potentially need to map one name to multiple keys
    #observers;     // - A FeatureGraph implements ObservableInterface
    #history;       // - An optional EditHistory that records every change for undo and redo

    /**
     * - Create an empty graph that will connect all Feature instances (regular features, components, parent-child lines, etc.) as Observables and
     *   Observers
     * @returns {Object} graph
     */
    constructor() {
        const options = {
            // - Do NOT allow self-loops. Even if a line starts and ends on the same node, the graph models it as two nodes connected by two edges
            //   (i.e. a multi-edge)
            allowSelfLoops: false,   
            // - Allow multiple edges between nodes (OMDs have them)
            multi: true,            
            // - Restrict to an undirected graph type
            type: 'undirected'      
        };
        this.#graph = new graphology.Graph(options);
        this.#keyToFeature = {};
        this.#nameToKey = {};
        this.#observers = [];
        this.#history = null;
    }

    // *********************************
    // ** ObservableInterface methods **
    // *********************************

    deleteProperty(propertyKey, namespace='treeProps') {
        throw new UnsupportedOperationError();
    }

    // - TODO: call handleDeletedObservable() on the observers of this graph in handleDeletedObservable()
    deleteObservable() {
        throw new UnsupportedOperationError();
    }

    getCoordinates() {
        throw new UnsupportedOperationError();
    }

    /**
     * @param {string} key - the key of the ObservableInterface object that I want
     * @returns {Feature} an instance of my Feature class
     */
    getObservable(key) {
        if (typeof key !== 'string') {
            throw TypeError('The "key" argument must be a string.');
        }
        if (!this.#keyToFeature.hasOwnProperty(key)) {
            throw new FeatureNotFoundError(key);
        }
        return this.#keyToFeature[key];
    }

    /**
     * @param {Function} [filterFunc=null] - a function that filters features so that only the desired features are returned. The function should take
     * a single argument (a feature), and should return a boolean depending on whether to include the feature in the array
     * - I could argue that the logic executed in Feature.getObservableExportData() could be provided via a function argument, as it is here, so while
     *   the different method signatures violate the interface, I could make both conform to it
     * @returns {Object} a GeoJSON FeatureCollection object
     */
    getObservableExportData(filterFunc=null) {
        if (filterFunc !== null && typeof filterFunc !== 'function') {
            throw TypeError('The "filterFunc" argument must be null or a typeof "function".');
        }
        if (filterFunc === null) {
            filterFunc = function(f) {
                if (f.getProperty('treeKey', 'meta') === 'omd') {
                    return true;
                } else {
                    return isNaN(+f.getProperty('treeKey', 'meta')) ? false : true;
                }
            }
        }
        return { 
            'type': 'FeatureCollection',
            'features': this.getObservables(filterFunc).map(f => f.getObservableExportData())
        };
    }

    /**
     * @param {Function} func - a function that filters features so that only the desired features are returned. The function should take a single
     * argument (a feature), and should return a boolean depending on whether to include the feature in the array
     * @returns {Array} - an array of ObservableInterface instances, where each instance met the filtering criteria
     */
    getObservables(func) {
        if (typeof func !== 'undefined') {
            return Object.values(this.#keyToFeature).filter(f => func(f));
        }
        return Object.values(this.#keyToFeature);
    }

    /**
     * Follow the recorded line orientation, including parent-to-child links.
     * Lines are vertices too, so a trace can start on a line or reach its children.
     * By default this is a structural trace, independent of switching states and power flow. With respectSwitches, a line that is open on every
     * phase it has (see switchState.js) joins the trace, with anything attached to it, but the trace does not cross it. That includes the line
     * the trace starts on. The open lines that stopped the trace are added to the stoppedAt set, if one is given.
     */
    trace(start, direction, {respectSwitches = false, stoppedAt = null} = {}) {
        if (!['upstream', 'downstream'].includes(direction)) {
            throw Error('Choose upstream or downstream.');
        }
        const [entry, exit] = direction === 'downstream' ? ['from', 'to'] : ['to', 'from'];
        const openDssElements = respectSwitches ? getOpenDssElements(this.getObservables()) : null;
        const isOpen = line => {
            if (!respectSwitches || line.isParentChildLine()) {
                return false;
            }
            const props = line.getProperties('treeProps');
            return isOpenGridlabdDevice(props) || isOpenDssLine(props, openDssElements);
        };
        const reached = new Set([start]);
        // Set iteration also visits newly added features. Loops and parallel lines need no recursion.
        for (const feature of reached) {
            const key = feature.getProperty('treeKey', 'meta');
            if (feature.isLine()) {
                if (isOpen(feature)) {
                    stoppedAt?.add(feature);
                } else {
                    reached.add(this.getObservable(this.getLineEndKey(feature, exit)));
                }
            }
            for (const neighbor of this.#graph.neighbors(key)) {
                const line = this.getObservable(neighbor);
                if (line.isLine() && this.getLineEndKey(line, entry) === key) {
                    reached.add(line);
                }
            }
        }
        return reached;
    }

    getObservers() {
        throw new UnsupportedOperationError();
    }

    getProperties(namespace) {
        throw new UnsupportedOperationError();
    }

    getProperty(propertyKey, namespace='treeProps') {
        throw new UnsupportedOperationError();
    }

    hasCoordinates() {
        throw new UnsupportedOperationError();
    }

    hasGraph() {
        throw new UnsupportedOperationError();
    }

    hasProperty(propertyKey, namespace='treeProps') {
        throw new UnsupportedOperationError();
    }

    /**
     * @param {Feature} observable - the observable that was just added to this graph
     * @returns {undefined}
     */
    notifyObserversOfNewObservable(observable) {
        if (!(observable instanceof Feature)) {
            throw TypeError('The "observable" argument must be an instance of my Feature class.');
        }
        this.#observers.forEach(ob => ob.handleNewObservable(observable));
    }

    /**
     * @param {Object} observer - an instance of ObserverInterface that wants to observer this ObservableInterface instance
     *  - E.g. a SearchModal wants to observe this FeatureGraph
     * @returns {undefined}
     */
    registerObserver(observer) {
        // - The function signature above is part of the ObservableInterface API. The implementation below is not
        if (observer instanceof Feature) {
            throw new ObserverError();
        }
        this.#observers.push(observer);
    }

    /**
     * @param {Object} observer - an instance of ObserverInterface that no longer should observe this ObservableInterface instance
     * @returns {undefined}
     */
    removeObserver(observer) {
        // - The function signature above is part of the ObservableInterface API. The implementation below is not
        if (observer instanceof Feature) {
            throw new ObserverError();
        }
        const index = this.#observers.indexOf(observer);
        if (index > -1) {
            this.#observers.splice(index, 1);
        } else {
            throw Error('The observer was not found in this.#observers');
        }
    }

    setCoordinates(coordinates) {
        throw new UnsupportedOperationError();
    }

    setGraph(graph) {
        throw new UnsupportedOperationError();
    }

    setProperty(propertyKey, propertyValue, namespace='treeProps') {
        throw new UnsupportedOperationError();
    }

    /**
     *
     */
    updateCoordinatesOfObservers(oldCoordinates) {
        this.#observers.forEach(ob => ob.handleUpdatedCoordinates(this, oldCoordinates))
    }

    /**
     *
     */
    updatePropertyOfObservers(propertyKey, oldPropertyValue, namespace='treeProps') {
        this.#observers.forEach(ob => ob.handleUpdatedProperty(this, propertyKey, oldPropertyValue, namespace));
    }

    // *******************************
    // ** ObserverInterface methods ** 
    // *******************************

    /**
     * - Remove this ObserverInterface instance (i.e. "this") from the ObservableInterface instance (i.e. "observable") that has been deleted, and
     *   perform other actions as needed
     * @param {Feature} observable - an ObservableInterface instance
     * @returns {undefined}
     */
    handleDeletedObservable(observable) {
        // - The function signature above is part of the ObserverInterface API. The implementation below is not
        if (!(observable instanceof Feature)) {
            throw TypeError('The "observable" argument must be instanceof Feature.');
        }
        const observableKey = observable.getProperty('treeKey', 'meta');
        if (this.#graph.hasNode(observableKey)) {
            this.#graph.setNodeAttribute(observableKey, 'visited', true);
            // - If a node is deleted, all of its attached lines need to be deleted too
            if (observable.isNode()) {
                this.#graph.edges(observableKey).forEach(edgeKey => {
                    const observerKey = this.#getObserverKey(observableKey, edgeKey);
                    const observer = this.getObservable(observerKey);
                    if (observer.isLine()) {
                        if (this.#graph.getNodeAttribute(observerKey, 'visited') !== true) {
                            observer.deleteObservable();
                        }
                    } else {
                        throw new GraphNodeEdgeError(observableKey, observerKey);
                    }
                });
            // - If a line is deleted, any attached lines also need to be deleted
            //  - TODO: only the line(s) that have a "from" or "to" value that matches the name of the line being deleted should also be deleted,
            //    otherwise creating a triangle of lines and deleting the bracing line deletes the other two lines
            } else if (observable.isLine()) {
                this.#graph.edges(observableKey).forEach(edgeKey => {
                    const observerKey = this.#getObserverKey(observableKey, edgeKey);
                    const observer = this.getObservable(observerKey);
                    // - If the observable is a parent-child line, delete the child and any attached lines. The child is found by its key, since
                    //   the parent can have the child's name
                    if (observable.isParentChildLine()) {
                        if (observerKey === this.getLineEndKey(observable, 'to')) {
                            if (this.#graph.getNodeAttribute(observerKey, 'visited') !== true) {
                                observer.deleteObservable();
                            }
                        }
                    // - If the observable is not a parent-child line, just delete any attached lines
                    } else if (observer.isLine()) { 
                        if (this.#graph.getNodeAttribute(observerKey, 'visited') !== true) {
                            observer.deleteObservable();
                        }
                    }
                });
            }
            this.#graph.dropNode(observableKey);
            // - Configuration objects don't have names sometimes
            if (observable.hasProperty('name')) {
                this.#removeObservableFromNameToKey(observable, observable.getProperty('name'));
            }
            this.#removeObservableFromKeytoFeature(observable);
            this.#observers.forEach(ob => ob.handleDeletedObservable(observable));
        } else {
            // - No need to throw error. It's probably the case that a parent child line has already been deleted and the code is trying to delete it again
            //throw new FeatureNotFoundError(observableKey);
        }
    }

    /**
     *
     */
    handleNewObservable(observable) {
        // - The function signature above is part of the ObserverInterface API. The implementation below is not
        throw new UnsupportedOperationError();
    }

    /**
     * - Update this ObserverInterface instance (i.e. "this") based on the coordinates of the ObservableInterface instance (i.e. "observable") that
     *   have just changed and perform other actions as needed
     *  - E.g. update the line observer's coordinates to match the node observable's coordinates if the line was connected to the node
     * @param {Object} observable - an instance of ObservableInterface that this Observer is observing
     * @param {Array} oldCoordinates - the old coordinates of the observable prior to the change in coordinates
     * @returns {undefined}
     */
    handleUpdatedCoordinates(observable, oldCoordinates) {
        // - The function signature above is part of the ObserverInterface API. The implementation below is not
        if (!(oldCoordinates instanceof Array)) {
            throw TypeError('The "oldCoordinates" argument must be an array.')
        }
        const observableKey = observable.getProperty('treeKey', 'meta');
        // - Mark this node as visited to prevent infinite recursion
        this.#graph.setNodeAttribute(observableKey, 'visited', true);
        // - Redraw attached lines. That's all I need to do for now
        if (this.#graph.hasNode(observableKey)) {
            this.#graph.edges(observableKey).forEach(edgeKey => {
                const observerKey = this.#getObserverKey(observableKey, edgeKey);                
                const observer = this.getObservable(observerKey);
                if (this.#graph.getNodeAttribute(observerKey, 'visited') !== true) {
                    if (observer.isLine()) {
                        observer.handleUpdatedCoordinates(observable, oldCoordinates);
                    } else if (observable.isNode() && observer.isNode()) {
                        throw new GraphNodeEdgeError(observableKey, observerKey);
                    }
                }
            });
            this.updateCoordinatesOfObservers(oldCoordinates);
        } else {
            throw new FeatureNotFoundError(observableKey);
        }
    }

    /**
     * - Update this ObserverInstance (i.e. "this") based on the property of the ObservableInterface instance (i.e. "observable") that has just
     *   changed and perform other actions as needed
     *  - E.g. update this line's "to" and/or "from" property to match the "name" property of the node that was just changed
     * @param {Object} observable - the observable that this observer is observing
     * @param {string} propertyKey - the property key of the property that has been created/changed/deleted in the observable
     * @param {(string|Object)} oldPropertyValue - the previous value of the property that has been created/changed/deleted in the observable
     * @param {string} namespace - the namespace of the property that has been created/changed/deleted in the observable
     * @returns {undefined}
     */
    handleUpdatedProperty(observable, propertyKey, oldPropertyValue, namespace='treeProps') {
        // - The function signature above is part of the ObserverInterface API. The implementation below is not
        if (typeof propertyKey !== 'string') {
            throw TypeError('The "propertyKey" argument must be a string.');
        }
        if (typeof namespace !== 'string') {
            throw TypeError('The "namespace" argument must be a string.');
        }
        const observableKey = observable.getProperty('treeKey', 'meta');
        // - I don't think I need to mark nodes as visited since there's no recursion
        //this.#graph.setNodeAttribute(observableKey, 'visited', true);
        if (this.#graph.hasNode(observableKey)) {
            // - Deal with property updates that don't affect the connectivity of the graph
            if (propertyKey === 'name') {
                this.#removeObservableFromNameToKey(observable, oldPropertyValue);
                this.#insertObservableIntoNameToKey(observable);
                this.#graph.forEachNode((node, attributes) => {
                    this.getObservable(node).handleUpdatedProperty(observable, propertyKey, oldPropertyValue, namespace);
                });    
            // - Deal with property updates that affect the connectivity of the graph
            } else if (['from', 'to', 'parent'].includes(propertyKey)) {
                for (const edgeKey of this.#graph.edges(observableKey)) {
                    const observer1Key = this.#getObserverKey(observableKey, edgeKey);
                    const observer1 = this.getObservable(observer1Key);
                    // - If true, observable is a line and observer1 is one of the two nodes that is connected to it
                    //  - A parent-child line is left alone here. Its parent end is joined again below, when its child's "parent" changes, and its
                    //    child end never changes. Its ends can share a name, so the name would not tell them apart
                    if (['from', 'to'].includes(propertyKey) && !observable.isParentChildLine()) {
                        if (oldPropertyValue === observer1.getProperty('name')) {
                            this.#graph.dropEdge(edgeKey);
                            this.#graph.addEdge(observableKey, this.getKey(observable.getProperty(propertyKey), observableKey));
                            // - For most lines, this break won't do anything since "from" and "to" are not the same so only one observer's name will
                            //   match the oldPropertyValue
                            // - For lines whose "from" and "to" values are the same, this break is necessary because without it, changing either "from"
                            //   or "to" of the looped line will make the graph drop all edges between the line and the node when only one edge should be
                            //   dropped
                            break;
                        }
                    }
                    // - If true, observable is a child node and observer1 is the line that connects the child and the parent
                    if (propertyKey === 'parent') {
                        // - Currently, nodes can only have a single parent, so I don't have to deal with multiple parent-child lines going to one
                        //   (child) node. That means that this entire if-statement below should only execute one time even though the outer for-loop
                        //   continues to run once edges are dropped and added
                        if (observer1.isParentChildLine()) {
                            for (const edgeKey2 of this.#graph.edges(observer1Key)) {
                                const observer2Key = this.#getObserverKey(observer1Key, edgeKey2);
                                // - If true, observer2 is the old parent node. It is the end of the line that is not the child, told apart by key,
                                //   since the parent can have the child's name
                                if (observer2Key !== observableKey) {
                                    this.#graph.dropEdge(edgeKey2);
                                    this.#graph.addEdge(observer1Key, this.getKey(observable.getProperty(propertyKey), observableKey));
                                    // - I need to update the parent-child line to have the correct "from" treeProps property. Its "to" is the child's
                                    //   name, which does not change
                                    if (observer1.getProperty('from') === oldPropertyValue) {
                                        observer1.setProperty('from', observable.getProperty(propertyKey));
                                    }
                                    // - Break in case a node has its own name as a parent and I just changed the "parent" value?
                                    break;
                                }
                            }
                        }
                    }
                }
            }
            this.updatePropertyOfObservers(propertyKey, oldPropertyValue, namespace);
        } else {
            throw new FeatureNotFoundError(observableKey);
        }
    }

    // ********************
    // ** Public methods ** 
    // ********************

    /**
     * - TODO: could I have a single getKey() function for features and components that takes the "object" property of the requesting feature, instead
     *   of requesting the entire feature?
     * @param {string} name - the name of the feature that I want to retrieve the key for
     * @param {string} featureKey - the key of an instance of my Feature class that is requesting the key
     * @returns {string} The correct tree key of the feature with the given name, depending on which object requested it, else throw an exception if
     *  there is no matching tree key
     */
    getKey(name, featureKey) {
        if (typeof name !== 'string') {
            throw TypeError('The "name" argument must be typeof string.');
        }
        if (typeof featureKey !== 'string') {
            throw TypeError('The "featureKey" argument must be typeof string.');
        }
        const feature = this.getObservable(featureKey);
        const keys = this.#nameToKey[name];
        if (keys === undefined) {
            throw new FeatureNameNotFoundError(name);
        } else if (keys.length === 1) {
            return keys[0];
        }
        // - For recorders, return the first line with the given name. Is this right?
        const objectsWithLineParents = ['recorder'];
        if (objectsWithLineParents.includes(feature.getProperty('object'))) {
            const lineKeys = keys.filter(k => this.getObservable(k).isLine());
            if (lineKeys.length === 1) {
                return lineKeys[0];
            } else {
                throw Error(`This FeatureGraph could not unambiguously find a line for the object named "${feature.getProperty('name')}".`);
            }
        } else {
            const nodeKeys = keys.filter(k => this.getObservable(k).isNode());
            if (nodeKeys.length === 1) {
                return nodeKeys[0];
            } else {
                //throw Error(`This FeatureGraph could not unambiguously find a node for the object named "${feature.getProperty('name')}".`);
                // - HACK (David): How to deal with circuit vs. bus object with same name, or duplicate bus objects with same name?
                //  - Always assume that the line or child wants the "bus" object, not the "circuit" object
                //  - If two buses have identical names, just choose the first bus arbitrarily
                const busKeys = nodeKeys.filter(k => this.getObservable(k).getProperty('object') === 'bus');
                if (busKeys.length > 0) {
                    return busKeys[0];
                } else {
                    // - In really weird situations, such as a case of multiple circuit objects with the same name, just return the first object
                    return nodeKeys[0];
                }
            }
        }
    }

    /**
     * @param {string} name - the name of the feature that I want to retrieve the key for
     * @returns {string} The correct tree key of the feature with the given name. If there are multiple keys, return the first one. Throw an exception
     * if there is no matching tree key.
     */
    getKeyForComponent(name) {
        if (typeof name !== 'string') {
            throw TypeError('The "name" argument must be a string.');
        }
        const keys = this.#nameToKey[name];
        if (keys === undefined) {
            throw new FeatureNameNotFoundError(name);
        } else {
            return keys[0];
        }
    }

    /**
     * - Find the feature at one end of a line
     * - A parent-child line finds its child by the key that it keeps, and its parent by name, the way the child finds its parent. A child can have
     *   the name of its parent, as an OpenDSS load named after its bus does, and then the name alone gives the bus at both ends
     * - Any other line finds both ends by name
     * @param {Feature} line - a line of this graph
     * @param {string} end - "from" or "to"
     * @returns {string} the key of the feature at that end of the line
     */
    getLineEndKey(line, end) {
        if (!['from', 'to'].includes(end)) {
            throw TypeError('The "end" argument must be "from" or "to".');
        }
        if (line.isParentChildLine()) {
            const childKey = line.getProperty('childKey', 'meta');
            return end === 'to' ? childKey : this.getKey(line.getProperty('from'), childKey);
        }
        return this.getKey(line.getProperty(end), line.getProperty('treeKey', 'meta'));
    }

    /**
     * @param {string} sourceKey - the key of an instance of my Feature class that has a line going from it (i.e. the parent)
     * @param {string} targetKey - the key of an instance of my Feature class that has a line going to it (i.e. the child)
     * @returns {Object} An object containing floating-point values for "sourceLat", "sourceLon", "targetLat", "targetLon"
     */
    getLineLatLon(sourceKey, targetKey) {
        let sourceLon, sourceLat, targetLon, targetLat;
        for (let i = 0; i < arguments.length; i++) {
            const observable = this.getObservable(arguments[i]);
            const coordinates = observable.getCoordinates();
            // - TODO: round coordinates?
            let lon, lat;
            if (observable.isLine()) {
                lon = (coordinates[0][0] + coordinates[1][0]) / 2;
                lat = (coordinates[0][1] + coordinates[1][1]) / 2;
            } else if (observable.isNode()) {
                lon = coordinates[0];
                lat = coordinates[1];
            } else {
                throw TypeError(`The feature "${observable.getProperty('name')}" is neither a line nor a node.`);
            }
            if (i === 0) {
                sourceLon = lon;
                sourceLat = lat;
            } else if (i === 1) {
                targetLon = lon;
                targetLat = lat;
            }
        }
        return {
            'sourceLat': sourceLat,
            'sourceLon': sourceLon,
            'targetLat': targetLat,
            'targetLon': targetLon
        }
    }

    /**
     * @param {string} namespace - the namespace of keys I'm interested in (e.g. "default" for normal keys and "parentChild" for parent-child lines)
     * @returns {number} the current maximum tree key in this FeatureGraph
     */
    getMaxKey(namespace='default') {
        let keys = [];
        for (let k of Object.keys(this.#keyToFeature)) {
            if (namespace === 'default') {
                k = +k;
                if (!isNaN(k)) {
                    keys.push(k);
                }
            } else if (['parentChild'].includes(namespace)) {
                if (k.startsWith(namespace)) {
                    k = +k.split(':')[1];
                    if (!isNaN(k)) {
                        keys.push(k);
                    }
                }
            } else {
                throw ReferenceError(`The key namespace "${namespace}" does not exist in this FeatureGraph. Leave the "namespace" argument empty to use the "default" key namespace.`);
            }
        }
        // - Math.max.apply(null, []) === -Infinity, so I start with 0
        if (keys.length === 0) {
            keys = [0];
        }
        return Math.max.apply(null, keys);
    }

    /**
     * @param {string} childKey - the treeKey of the child that I want the line for
     * @returns {Feature} - the parent-child line of the child
     */
    getParentChildLine(childKey) {
        if (this.#graph.hasNode(childKey)) {
            for (const edgeKey of this.#graph.edges(childKey)) {
                const observerKey = this.#getObserverKey(childKey, edgeKey);
                const observer = this.getObservable(observerKey);
                if (observer.isLine()) {
                    // - Currently, a node can only have a single parent, so I don't need to check any other properties of either object to confirm
                    //   that this is the correct parent-child line
                    if (observer.isParentChildLine()) {
                        return observer;
                    }
                } else {
                    throw new GraphNodeEdgeError(childKey, observerKey);
                }
            }
        } else {
            throw new FeatureNotFoundError(childKey);
        }
        throw Error(`A parent-child line could not be found for the feature "${childKey}".`);
    }

    /**
     * @param {string} parentKey - the key of an instance of my Feature class
     * @param {string} childKey - the key of an instance of my Feature class
     * @returns {Feature} - an instance of my Feature class
     */
    getParentChildLineFeature(parentKey, childKey) {
        const {sourceLat, sourceLon, targetLat, targetLon} = this.getLineLatLon(parentKey, childKey);
        const parentChildLineKey = `parentChild:${this.getMaxKey('parentChild') + 1}`;
        const parentName = this.getObservable(parentKey).getProperty('name');
        const childName = this.getObservable(childKey).getProperty('name');
        const parentChildLineFeature = new Feature({
            geometry: {
                coordinates: [[sourceLon, sourceLat], [targetLon, targetLat]],
                type: 'LineString'
            },
            properties: {
                treeKey: parentChildLineKey,
                // - The line keeps the key of its child, since a child can have the name of its parent, as an OpenDSS load named after its bus
                //   does. getLineEndKey() reads it
                childKey: childKey,
                treeProps: {
                    object: 'line',
                    name: parentChildLineKey,
                    phases: 1,
                    type: 'parentChild',
                    from: parentName,
                    to: childName
                }
            },
            type: 'Feature'
        });
        return parentChildLineFeature;
    }

    /**
     * - This function accepts an ObservableInterface instance, rather than a basic GeoJSON feature, because I need to rely on the ObservableInterface
     *   API for getting properties. I don't want to assume I'll always be working with true GeoJSON features. All nodes must be inserted before all
     *   lines. If a line is inserted and its nodes don't exist, a ReferencError is thrown.
     * @param {Feature} observable - an ObservableInterface instance
     * @returns {undefined}
     */
    insertObservable(observable) {
        if (!(observable instanceof Feature)) {
            throw TypeError('The "observable" argument must be an instance of Feature class.');
        }
        this.#history?.touch(observable);
        this.#insertObservableIntoKeyToFeature(observable);
        const observableKey = observable.getProperty('treeKey', 'meta');
        this.#graph.addNode(observableKey);
        // - Insert the feature into the nameToKey map
        // - The following objects SOMETIMES lack the "name" property: recorder, player, and sometimes other regular objects!
        //  - By far, the easiest thing to do is give them a name. I can strip it out on export if needed
        if (!observable.hasProperty('name')) {
            if (observable.hasProperty('object')) {
                const object = observable.getProperty('object');
                if (['recorder', 'player'].includes(object) || !observable.isConfigurationObject()) {
                    const name = `${object}:${observableKey}:addedName`;
                    observable.setProperty('name', name);
                }
            }
        }
        // - !CMD objects need to be able to have the same command, but the name of the !CMD object is the command. Get around this by creating a new
        //   "CMD_command" property whose value replaces the "name" property value on export
        if (observable.hasProperty('object')) {
            const object = observable.getProperty('object');
            // - A !CMD object that undo or redo puts back already has its "CMD_command" property
            if (object === '!CMD' && !observable.hasProperty('CMD_command')) {
                observable.setProperty('CMD_command', observable.getProperty('name'));
                const name = `${object}:${observableKey}:addedName`;
                observable.setProperty('name', name);
            }
        }
        // - Give the feature a pointer to this graph, which effectively makes the feature Observable to all other features and an Observer of all
        //   other features. This needs to be set after recorders and players are given names
        observable.setGraph(this);
        // - Configuration objects aren't pointed to by "to", "from", or "parent", so they don't need names
        this.#insertObservableIntoNameToKey(observable);
        // - Insert the feature into the actual graph
        //  - This logic assumes the following insertion order: (1) all nodes nodes, (2) all lines
        //  - Parent-child lines must be created and inserted with the other lines. They are not automatically created here
        // - All nodes and all lines are treated as nodes in the graph.
        //  - E.g. a node and two lines are modeled as three nodes, one of which (the actual node) is connected via edges to the other two (line)
        //    nodes
        if (observable.isLine()) {
            // - Join the line to the features at its two ends. getLineEndKey() finds them, so that a parent-child line reaches its own child even
            //   when the child has its parent's name
            const sourceKey = this.getLineEndKey(observable, 'from');
            // - <Graph>.addEdge() does throw an error for non-existent nodes, which is what I want
            this.#graph.addEdge(sourceKey, observableKey);
            const targetName = observable.getProperty('to');
            const targetKey = this.getLineEndKey(observable, 'to');
            this.#graph.addEdge(observableKey, targetKey);
            const sourceObservable = this.getObservable(sourceKey);
            //const targetObservable = this.getObservable(targetKey);
            if (sourceObservable.isChild()) {
                if (sourceObservable.getProperty('parent') === targetName) {
                    // - If these conditions are met, this line (which is modeled as a node in this graph) has "from" and "to" mixed up and I need to
                    //   check my parent-child line creation code
                    throw Error(`Parent-child lines should always go from parent (source) to child (target), but the line "${observableKey}" has a source node "${sourceKey}" that is a child.`);
                }
                // - If both conditions are not met, then this line is not a parent-child line, but it is connected to a node that is also a child
                //   node (with a separate parent-child line). This is weird but valid.
            }
            // - I don't need to add a special "isParentChild" attribute to edges anymore. When I inspect the node neighbors of a graph node, all the
            //   information about whether the neighbor node is a another node, a line, a parent-child line, etc. is already present in the
            //   ObservableInterface instance
        }
        this.notifyObserversOfNewObservable(observable);
    }

    /**
     * - Mark all nodes as unvisted. The ObservableController instance needs to call this function after calling <Observable>.setCoordinates()
     * @returns {undefined}
     */
    markNodesAsUnvisited() {
        this.#graph.forEachNode((node, attrs) => {
            this.#graph.setNodeAttribute(node, 'visited', false);
        });
    }

    /**
     * - Mark the nodes whose keys pass the test as visited. Deleting a feature does not delete visited neighbors, so EditHistory uses this to
     *   remove features one by one. Call markNodesAsUnvisited() afterward
     * @param {Function} test - takes a key and returns a boolean
     * @returns {undefined}
     */
    markNodesAsVisited(test) {
        this.#graph.forEachNode(node => {
            if (test(node)) {
                this.#graph.setNodeAttribute(node, 'visited', true);
            }
        });
    }

    /**
     * @param {string} key
     * @returns {boolean} whether this graph has a feature with the key
     */
    hasObservable(key) {
        return this.#keyToFeature.hasOwnProperty(key);
    }

    /**
     * @param {string} key
     * @returns {Array} the keys of the features joined to this one in the graph, once per connection and sorted, such as a line's two nodes
     */
    getConnectedKeys(key) {
        return this.#graph.edges(key).map(edgeKey => this.#getObserverKey(key, edgeKey)).sort();
    }

    /**
     * @param {string} name
     * @returns {boolean} whether some feature in this graph has the name
     */
    hasName(name) {
        return typeof name === 'string' && this.#nameToKey.hasOwnProperty(name) && this.#nameToKey[name].length > 0;
    }

    /**
     * - Record every change to the features in this graph in an undo history. EditHistory calls this
     * @param {Object} history - an EditHistory instance
     * @returns {undefined}
     */
    setHistory(history) {
        this.#history = history;
    }

    /**
     * - A feature in this graph calls this just before it changes or is deleted
     * @param {Feature} observable
     * @returns {undefined}
     */
    recordChange(observable) {
        this.#history?.touch(observable);
    }

    /**
     * - Return whether a name value for the "to", "from", or "parent" property is valid as a connection point for a line
     * @param {Feature} observable - an observable argument because I should use getKey() for regular features and getKeyForComponent() for
     *  component features
     * @param {string} name - the name of an object that the observable wants to connect to via the "to", "from", or "parent' property
     * @returns {Validity}
     */
    getLineConnectionNameValidity(observable, name) {
        let toFromParentKey;
        const validity = new Validity(true);
        try {
            if (observable.isComponentFeature()) {
                toFromParentKey = this.getKeyForComponent(name);
            } else {
                toFromParentKey = this.getKey(name, observable.getProperty('treeKey', 'meta'));
            }
        } catch (e) {
            validity.isValid = false;
            //validity.reason = e.message;
            validity.reason = `No object has the value "${name}" for the "name" property. Ensure that the value for the "to", "from", or "parent" property matches an existing name.`
            return validity;
        }
        if (observable.getProperty('treeKey', 'meta') === toFromParentKey) {
            validity.isValid = false;
            validity.reason = `An object cannot be a "to", "from", or "parent" of itself.`;
        }
        if (toFromParentKey.startsWith('parentChild:')) {
            validity.isValid = false;
            validity.reason = `The value "${name}" is the name of a parent-child line. Parent-child line names cannot be used as a value for the "to", "from", or "parent" properties.`;
            return validity;
        }
        if (this.getObservable(toFromParentKey).isConfigurationObject()) {
            validity.isValid = false;
            validity.reason = `The value "${name}" is the name of a configuration object. Configuration object names cannot be used as a value for the "to", "from", or "parent" properties.`;
            return validity;
        }
        return validity;
    }

    // *********************
    // ** Private methods ** 
    // *********************

    /**
     * - Return the ID of the graph node attached to the edge, as long as the ID != observableKey
     *  - E.g. if I'm examining the edge between a node and a line, and the node was changed, I don't want to be given back the node ID. I want the
     *    line ID
     * @param {string} observableKey - the ID of the ObservableInterface instance that changed in some way
     * @param {string} edgeKey - The edge ID of one edge that is connected to the graph node that represents the ObservableInterface instance
     */
    #getObserverKey(observableKey, edgeKey) {
        const sourceKey = this.#graph.source(edgeKey);
        const targetKey = this.#graph.target(edgeKey);
        if (sourceKey === targetKey) {
            throw Error(`This FeatureGraph instance does not allow self-loops, but one exists on node "${sourceKey}".`);
        }
        if (sourceKey !== observableKey) {
            return sourceKey;
        } else {
            return targetKey;
        }
    }

    /**
     * 
     */
    #insertObservableIntoKeyToFeature(observable) {
        if (!observable.hasProperty('treeKey', 'meta')) {
            throw Error('The observable does not have the "treeKey" property.');
        }
        const observableKey = observable.getProperty('treeKey', 'meta');
        if (this.#keyToFeature.hasOwnProperty(observableKey)) {
            throw Error(`The key "${observableKey}" already exists in this.#keyToFeature.`);
        }
        this.#keyToFeature[observableKey] = observable;
    }

    /**
     * - Insert an ObservableInterface instance into the nameToKey map
     * @param {Feature} observable - an ObservableInterface instance
     * @returns {undefined}
     */
    #insertObservableIntoNameToKey(observable) {
        const key = observable.getProperty('treeKey', 'meta');
        if (observable.hasProperty('name')) {
            const name = observable.getProperty('name');
            if (!this.#nameToKey.hasOwnProperty(name)) {
                this.#nameToKey[name] = [key];
            } else {
                if (this.#nameToKey[name].includes(key)) {
                    throw Error(`The key "${key}" is already mapped to the name "${name}".`);
                }
                this.#nameToKey[name].push(key);
            }
        }
    }

    /**
     *
     */
    #removeObservableFromKeytoFeature(observable) {
        const observableKey = observable.getProperty('treeKey', 'meta');
        if (this.#keyToFeature.hasOwnProperty(observableKey)) {
            delete this.#keyToFeature[observableKey];
        } else {
            throw Error(`The key "${observableKey}" does not exist in this.#keyToFeature.`);
        }
    }

    /**
     * - Remove an ObservableInterface instance from the nameToKey map
     * @param {Feature} observable - an ObservableInterface instance
     * @param {string} oldName - the previous name of the ObservableInterface instance
     * @returns {undefined}
     */
    #removeObservableFromNameToKey(observable, oldName) {
        if (!(observable instanceof Feature)) {
            throw TypeError('The "observable" argument must be an instanceof Feature');
        }
        if (typeof oldName !== 'string') {
            throw TypeError('The "oldName" argument must be a string.');
        }
        const key = observable.getProperty('treeKey', 'meta');
        // - The "name" property cannot be deleted from ObservableInterface instances, so I shouldn't have to deal with a situation where an
        //   observable no longer has a name but its old name is still in this.#nameToKey
        if (observable.hasProperty('name')) {
            if (!this.#nameToKey.hasOwnProperty(oldName)) { 
                // - This function should throw an exception if the ObservableInterface instance's name never existed in this.#nameToKey because that
                //   would only happen if an object that never had a name has been given a name, which isn't allowed (actually recorders and players
                //   are given names
                throw Error(`The name "${oldName}" does not exist in the this.#nameToKey.`);
            }
            if (this.#nameToKey[oldName].includes(key)) {
                this.#nameToKey[oldName] = this.#nameToKey[oldName].filter(k => k !== key);
                if (this.#nameToKey[oldName].length === 0) {
                    delete this.#nameToKey[oldName];
                }
            } else {
                throw Error(`The name "${oldName}" exists in this.#nameToKey, but the key "${key}" does not exist in the array for that name.`);
            }
        }
    }
}

class FeatureNotFoundError extends Error {

    constructor(key) {
        // - After this call to the Error constructor, "message" is undefined but that's okay because I set it immediately after
        super();
        this.message = `This FeatureGraph instance does not have a graph node with the key "${key}".`;
        this.name = 'FeatureNotFoundError';
    }
}

class FeatureNameNotFoundError extends Error {

    constructor(name) {
        super();
        //this.message = `This FeatureGraph instance could not find a key for the object named "${name}".`;
        this.message = `No object was found with the name "${name}".`;
        this.name = 'FeatureNameNotFoundError';
    }
}

class GraphNodeEdgeError extends Error {
    
    constructor(node1Key, node2Key) {
        super();
        this.message = `This FeatureGraph instance does not currently support edges between nodes, but an edge exists between nodes "${node1Key}" and "${node2Key}".`;
        this.name = 'GraphNodeEdgeError';
    }
}
