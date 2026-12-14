export { ClusterControlClass, clusterByDefault, clusterGroupOptions };
import { FeatureController } from './featureController.js'
import { LeafletLayer } from './leafletLayer.js';

// - Feeders with more nodes than this open with node clustering on. It is a display choice, not an engineering value: below it, the canvas
//   renderer draws every node quickly and seeing each one helps editing
const CLUSTER_NODE_THRESHOLD = 5000;

/**
 * @param {number} nodeCount - the number of nodes drawn on the map
 * @returns {boolean} whether node clustering starts on
 */
function clusterByDefault(nodeCount) {
    return nodeCount > CLUSTER_NODE_THRESHOLD;
}

/**
 * - Options for LeafletLayer.nodeClusterLayers. Nodes stop clustering at zoom 19, the zoom that the editor's zoom buttons use, so every node can be
 *   clicked, dragged and edited there
 * @returns {Object}
 */
function clusterGroupOptions() {
    return {
        disableClusteringAtZoom: 19,
        showCoverageOnHover: false,
    };
}

const ClusterControlClass = L.Control.extend({
    options: {
        position: 'topleft' // - Position the control in the top left corner by default
    },
    /**
     * - Clustering moves each node's LeafletLayer group between LeafletLayer.nodeLayers and LeafletLayer.nodeClusterLayers. It must move the groups,
     *   which LeafletLayer adds and removes, and not the markers inside them. The control that was turned off in 2024 moved the markers, so a node
     *   deleted after a toggle stayed on the map
     * @param {FeatureController} controller - a ControllerInterface instance 
     * @param {Object} options - a plain JavaScript object containing L.Control option values that should override the default values
     * @returns {undefined}
     */
    initialize: function(controller, options=null) {
        if (!(controller instanceof FeatureController)) {
            throw TypeError('The "controller" argument must be instanceof FeatureController.');
        } 
        this._controller = controller;
        this._on = false;
        // - The options take effect when the group is added to the map, so set them first
        L.setOptions(LeafletLayer.nodeClusterLayers, clusterGroupOptions());
        this._div = L.DomUtil.create('div', 'leaflet-bar');
        this._div.classList.add('leaflet-customControlDiv');
        L.DomEvent.disableClickPropagation(this._div);
        this._button = document.createElement('button');
        this._button.type = 'button';
        this._button.className = 'clusterControlButton';
        this._button.setAttribute('aria-label', 'Group nearby nodes');
        this._div.appendChild(this._button);
        this._button.addEventListener('click', () => this.setClustering(!this._on));
        this._render();
        if (options !== null) {
            L.setOptions(this, options);
        }
    },
    /**
     * @param {boolean} on - whether to group nearby nodes into clusters
     * @returns {undefined}
     */
    setClustering(on) {
        on = Boolean(on);
        if (on !== this._on) {
            const groups = this._controller.observableGraph.getObservables(ob => ob.isNode())
                .map(ob => ob.getObservers().find(observer => observer instanceof LeafletLayer)?.getLayer())
                .filter(group => group !== undefined);
            if (on) {
                LeafletLayer.nodeLayers.clearLayers();
                LeafletLayer.nodeClusterLayers.addLayers(groups);
            } else {
                LeafletLayer.nodeClusterLayers.clearLayers();
                groups.forEach(group => LeafletLayer.nodeLayers.addLayer(group));
            }
            this._on = on;
        }
        this._render();
    },
    isClustering() {
        return this._on;
    },
    _render() {
        this._button.setAttribute('aria-pressed', String(this._on));
        this._button.title = this._on ?
            'Nearby nodes are grouped into numbered clusters. Click a cluster, or zoom in, to see its nodes. Click to show every node.' :
            'Click to group nearby nodes into numbered clusters.';
        this._button.replaceChildren(this._on ? this._getCompressSvg() : this._getExpandSvg());
        this._div.classList.toggle('-on', this._on);
    },
    onAdd(map) {
        return this._div; 
    },
    onRemove(map) {

    },
    _getExpandSvg() {
        const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
        svg.setAttribute('width', '32px');
        svg.setAttribute('height', '32px');
        svg.setAttribute('viewBox', '0 0 24 24'); 
        svg.setAttribute('fill', 'none');
        let path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', 'M9 9L5 5M5 5L5 9M5 5L9 5');
        path.setAttribute('stroke', '#000000');
        path.setAttribute('stroke-width', '2');
        path.setAttribute('stroke-linecap', 'round');
        path.setAttribute('stroke-linejoin', 'round');
        svg.appendChild(path);
        path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', 'M15 9L19 5M19 5L15 5M19 5L19 9');
        path.setAttribute('stroke', '#000000');
        path.setAttribute('stroke-width', '2');
        path.setAttribute('stroke-linecap', 'round');
        path.setAttribute('stroke-linejoin', 'round');
        svg.appendChild(path);
        path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', 'M9 15L5 19M5 19L9 19M5 19L5 15');
        path.setAttribute('stroke', '#000000');
        path.setAttribute('stroke-width', '2');
        path.setAttribute('stroke-linecap', 'round');
        path.setAttribute('stroke-linejoin', 'round');
        svg.appendChild(path);
        path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', 'M15 15L19 19M19 19L19 15M19 19L15 19');
        path.setAttribute('stroke', '#000000');
        path.setAttribute('stroke-width', '2');
        path.setAttribute('stroke-linecap', 'round');
        path.setAttribute('stroke-linejoin', 'round');
        svg.appendChild(path);
        return svg;
    },
    _getCompressSvg() {
        const svg = document.createElementNS('http://www.w3.org/2000/svg','svg');
        svg.setAttribute('width', '32px');
        svg.setAttribute('height', '32px');
        svg.setAttribute('viewBox', '0 0 24 24'); 
        svg.setAttribute('fill', 'none');
        let path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', 'M5 5L9 9M9 9V5M9 9H5');
        path.setAttribute('stroke', '#000000');
        path.setAttribute('stroke-width', '2');
        path.setAttribute('stroke-linecap', 'round');
        path.setAttribute('stroke-linejoin', 'round');
        svg.appendChild(path);
        path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', 'M19 5L15 9M15 9L19 9M15 9L15 5');
        path.setAttribute('stroke', '#000000');
        path.setAttribute('stroke-width', '2');
        path.setAttribute('stroke-linecap', 'round');
        path.setAttribute('stroke-linejoin', 'round');
        svg.appendChild(path);
        path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', 'M5 19L9 15M9 15L5 15M9 15L9 19');
        path.setAttribute('stroke', '#000000');
        path.setAttribute('stroke-width', '2');
        path.setAttribute('stroke-linecap', 'round');
        path.setAttribute('stroke-linejoin', 'round');
        svg.appendChild(path);
        path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', 'M19 19L15 15M15 15L15 19M15 15L19 15');
        path.setAttribute('stroke', '#000000');
        path.setAttribute('stroke-width', '2');
        path.setAttribute('stroke-linecap', 'round');
        path.setAttribute('stroke-linejoin', 'round');
        svg.appendChild(path);
        return svg;
    }
});