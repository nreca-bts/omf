export { ClusterControlClass, clusterByDefault, clusterGroupOptions, opensWithResultColoring, sharedClusterColor };
import { FeatureController } from './featureController.js'
import { LeafletLayer } from './leafletLayer.js';

// - Feeders with more nodes than this open with node clustering on. It is a display choice, not an engineering value: below it, the canvas
//   renderer draws every node quickly and seeing each one helps editing
const CLUSTER_NODE_THRESHOLD = 5000;

/**
 * @param {number} nodeCount - the number of nodes drawn on the map
 * @param {boolean} [resultColoring=false] - whether the map opens colored by a result (see opensWithResultColoring)
 * @returns {boolean} whether node clustering starts on. A map that opens colored by a result never starts clustered, because a cluster hides the
 *  colors of its nodes
 */
function clusterByDefault(nodeCount, resultColoring = false) {
    return nodeCount > CLUSTER_NODE_THRESHOLD && !resultColoring;
}

/**
 * - The result maps that models build with omf.solvers.geo.map_omd attach their results as coloring files and name a column to color by when the
 *   map opens. ColorModal applies that column. A null or empty column colors nothing
 * @param {Object} attachments - the "attachments" of the feeder's omd feature
 * @returns {boolean} whether the map opens colored by a result
 */
function opensWithResultColoring(attachments) {
    const files = attachments?.coloringFiles;
    if (files === null || typeof files !== 'object') {
        return false;
    }
    return Object.values(files).some(file => file?.colorOnLoadColumnIndex !== undefined && file.colorOnLoadColumnIndex !== null &&
        file.colorOnLoadColumnIndex !== '');
}

/**
 * - While a result overlay is on, a cluster is filled with the overlay color of its nodes only when they all have the same one. A cluster of
 *   nodes with different colors gets no color, so that it never reads as one value from the legend
 * @param {Array} markers - the circle markers of the nodes in a cluster
 * @returns {(string|null)} the fill color every marker has, or null
 */
function sharedClusterColor(markers) {
    const colors = new Set(markers.map(marker => marker.options.fillColor));
    return colors.size === 1 ? [...colors][0] ?? null : null;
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
        this._resultOverlay = false;
        // - The plugin's own icon: a circle that shows the number of nodes, colored green, yellow or orange by that number
        this._countIcon = LeafletLayer.nodeClusterLayers.options.iconCreateFunction;
        // - The options take effect when the group is added to the map, so set them first
        L.setOptions(LeafletLayer.nodeClusterLayers, {...clusterGroupOptions(), iconCreateFunction: cluster => this._createIcon(cluster)});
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
    /**
     * - ColorModal calls this when a result overlay is turned on or off, so that clusters never show the plugin's count colors next to a result
     *   legend
     * @param {boolean} on - whether a result overlay colors the map
     * @returns {undefined}
     */
    setResultOverlay(on) {
        this._resultOverlay = Boolean(on);
        this.refreshIcons();
    },
    /**
     * - Redraw the cluster icons, for example after nodes in clusters change color
     * @param {Array} [markers] - only the clusters that hold these node markers (not their LeafletLayer groups, which the cluster group takes
     *  apart). All clusters when it is left out
     * @returns {undefined}
     */
    refreshIcons(markers) {
        if (this._on) {
            LeafletLayer.nodeClusterLayers.refreshClusters(markers);
        }
    },
    /**
     * @param {L.MarkerCluster} cluster
     * @returns {L.DivIcon}
     */
    _createIcon(cluster) {
        if (!this._resultOverlay) {
            return this._countIcon(cluster);
        }
        const count = cluster.getChildCount();
        const color = sharedClusterColor(cluster.getAllChildMarkers());
        const div = document.createElement('div');
        const span = document.createElement('span');
        span.textContent = String(count);
        div.appendChild(span);
        if (color !== null) {
            div.style.backgroundColor = color;
        }
        div.title = color === null ?
            `${count} nodes with different result colors. Zoom in, or turn grouping off, to see each node's color.` :
            `${count} nodes, all drawn in this color.`;
        return L.divIcon({html: div, className: 'marker-cluster marker-cluster-result' + (color === null ? ' -mixed' : ''), iconSize: L.point(40, 40)});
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