export { hideModalInsert };
import { DropdownDiv } from '../v4/ui-components/dropdown-div/dropdown-div.js';
import { IconLabelButton } from '../v4/ui-components/iconlabel-button/iconlabel-button.js';
import { Feature } from  './feature.js';
import { FeatureGraph } from  './featureGraph.js';
import { FeatureController } from './featureController.js';
import { getLoadingSpan, getAnonymizationButton, getSaveButton, getRawDataButton, getRenameButton, getLoadFeederButton, getBlankFeederButton, getWindmilButton, getGridlabdButton, getCymdistButton, getOpendssButton, getAmiButton, getAttachmentsButton, getClimateButton, getScadaButton, getColorButton, getGeojsonButton, getSearchButton, getAddComponentsButton} from './modalFeatures.js';
import { LeafletLayer } from './leafletLayer.js';
import { Nav } from './nav.js';
import { SearchModal } from './searchModal.js';
import { TopTab } from './topTab.js';
import { ClusterControlClass, clusterByDefault, opensWithResultColoring } from './clusterControl.js';
import { MultiselectControl } from './multiselectControl.js';
import { ZoomControlClass } from './zoomControl.js';
import { createUndoControl } from './undoControl.js';
import { ColorModal } from './colorModal.js';

function main() {
    const features = gFeatureCollection.features.map(f => new Feature(f));
    const featureGraph = new FeatureGraph();
    // - Insert nodes
    features.filter(f => !f.isLine()).forEach(f => featureGraph.insertObservable(f));
    // - Insert lines. Lines can be parents, so they must be inserted before parent-child lines
    features.filter(f => f.isLine()).forEach(f => featureGraph.insertObservable(f));
    // - Create and insert parent-child lines
    features.filter(f => f.isChild()).forEach(f => {
        const parentKey = featureGraph.getKey(f.getProperty('parent'), f.getProperty('treeKey', 'meta'));
        const childKey = f.getProperty('treeKey', 'meta');
        const parentChildLineFeature = featureGraph.getParentChildLineFeature(parentKey, childKey);
        featureGraph.insertObservable(parentChildLineFeature);
    });
    const controller = new FeatureController(featureGraph);
    const nav = new Nav();
    setupNav(controller, nav);
    const topTab = new TopTab();
    setupMap(controller, nav);
    createSearchModal(controller, nav, topTab);
    setupControls(controller);
    const modalInsert = document.getElementById('modalInsert');
    modalInsert.addEventListener('click', hideModalInsert);
    createHelpMenu();
    createEditMenu(controller, nav, topTab);
    if (gIsOnline && gShowFileMenu) {
        createFileMenu(controller);
    }
    // - Save before rendering the interface to remove any previous error files, but only in "online mode"
    if (gIsOnline) {
        const saveDiv = document.getElementById('saveDiv');
        if (saveDiv) {
            saveDiv.click();
        } else {
            hideModalInsert();
        }
    }
}

/**
 * @param {FeatureController} controller - a FeatureController instance
 * @param {Nav} nav - a Nav instance
 * @returns {undefined}
 */
/**
 * - Describe the simulation engine for the top bar: the engine the model runs, or the engine the feeder was built for, and a warning
 *   when the model does not take feeders of that format: the formats it lists, else its engine's. gModelEngine, gModelFormats and
 *   gFeederFormat are set by the /displayMap route; other pages that load this script lack them.
 * @returns {string}
 */
function getEngineLabel() {
    const modelEngine = typeof gModelEngine === 'undefined' ? null : gModelEngine;
    const modelFormats = typeof gModelFormats === 'undefined' || gModelFormats === null ? [] : gModelFormats;
    const feederFormat = typeof gFeederFormat === 'undefined' ? null : gFeederFormat;
    if (modelEngine && feederFormat) {
        const formats = modelFormats.length ? modelFormats : [modelEngine];
        if (!formats.includes(feederFormat)) {
            const takes = formats.includes(modelEngine) ? `runs ${modelEngine}` : `takes ${formats.join(' or ')} feeders`;
            return ` (model ${takes}, but this feeder is in ${feederFormat} format)`;
        }
        if (modelEngine !== feederFormat) {
            return ` (model runs ${modelEngine} and converts this ${feederFormat} feeder)`;
        }
    }
    if (modelEngine) {
        return ` (${modelEngine})`;
    }
    if (feederFormat) {
        return ` (${feederFormat} feeder)`;
    }
    return '';
}

function setupNav(controller, nav) {
    if (!(controller instanceof FeatureController)) {
        throw TypeError('The "controller" argument must be instanceof FeatureController.');
    }
    if (!(nav instanceof Nav)) {
        throw TypeError('The "nav" argument must be instanceof Nav.');
    }
    const header = document.getElementsByTagName('header')[0];
    if (gIsOnline) {
        nav.topNav.setHomepageName(`"${gThisFeederName}" from ${gThisModelName}${getEngineLabel()}`);
    } else {
        nav.topNav.setHomepageName('');
    }
    header.prepend(nav.topNavNavElement);
    const main = document.getElementsByTagName('main')[0];
    main.prepend(nav.sideNavArticleElement);
    main.prepend(nav.sideNavDivElement);
    main.prepend(nav.sideNavNavElement);
}

function setupMap(controller, nav) {
    if (!(controller instanceof FeatureController)) {
        throw Error('The "controller" argument must be instanceof controller.');
    }
    if (!(nav instanceof Nav)) {
        throw TypeError('The "nav" argument must be instanceof Nav.');
    }
    const div = document.createElement('div');
    div.id = 'map';
    nav.sideNavArticleElement.prepend(div);
    const maxZoom = 32;
    var esri_satellite_layer = L.esri.basemapLayer('Imagery', {
        maxZoom: maxZoom
    });
    // - Esri street and topographic tiles stop at zoom 19; past that, Leaflet enlarges them instead of showing blank tiles
    const esri_streets_layer = L.esri.basemapLayer('Streets', {
        maxZoom: maxZoom,
        maxNativeZoom: 19
    });
    const esri_topography_layer = L.esri.basemapLayer('Topographic', {
        maxZoom: maxZoom,
        maxNativeZoom: 19
    });
    const blank_layer = L.tileLayer('', {
        maxZoom: maxZoom
    });
    LeafletLayer.map = L.map('map', {
        // - This zoom level sensibly displays all circuits to start, even the ones with weird one-off players that skew where the center is
        zoom: 14,
        // - Provide the layers that the map should start with
        layers: [esri_satellite_layer, LeafletLayer.parentChildLineLayers, LeafletLayer.lineLayers, LeafletLayer.nodeLayers],
        // - Better performance for large datasets
        renderer: L.canvas(),
        // - Disable box zoom shortcut because we use the shift key for multiselection
        boxZoom: false
    });
    // - Whenever there is a mouseup event on the map, it's possible that a marker was being dragged. To prevent the marker from "sticking" to the
    //   cursor, just turn off the active trackCursor function
    LeafletLayer.map.on('mouseup', (e) => {
        if (LeafletLayer.trackCursor !== null) {
            LeafletLayer.map.off('mousemove', LeafletLayer.trackCursor);
        }
    });
    // - Prevent all leaflet popup "x" buttons from triggering a "mouseup" event on the map
    LeafletLayer.map.on('popupopen', (e) => {
        for (const btn of [...document.getElementsByClassName('leaflet-popup-close-button')]) {
            btn.addEventListener('mouseup', (e) => {
                e.stopPropagation();
            });
        }
    });
    // - This stops mouseup events from propagating from this pane to the map because otherwise clicking on a popup modal will highlight objects if
    //   multiselection is enabled
    L.DomEvent.on(LeafletLayer.map.getPane('popupPane'), 'mouseup', (e) => {
        e.stopPropagation();
    });
    const baseMaps = {
        'Satellite': esri_satellite_layer,
        'Streets': esri_streets_layer,
        'Topo': esri_topography_layer,
        'Blank': blank_layer
    };
    // - overlayMaps is still needed for GeoJSON layers
    const overlayMaps = {}
    LeafletLayer.control = L.control.layers(baseMaps, overlayMaps, {
        position: 'topleft',
        collapsed: false,
    });
    LeafletLayer.control.addTo(LeafletLayer.map);
    // - I have to add the cluster control before LeafletLayer instances are created. I have no choice
    // - 2024-09-03: the cluster control was turned off, with no reason recorded. Its toggle lost track of node layers, so a node deleted after a
    //   toggle came back. ClusterControlClass now moves each node's LeafletLayer group instead of the markers inside it
    const clusterControl = new ClusterControlClass(controller);
    LeafletLayer.map.addControl(clusterControl);
    LeafletLayer.clusterControl = clusterControl;
    LeafletLayer.map.addLayer(LeafletLayer.nodeClusterLayers);
    // - Create layers for all visible objects
    controller.observableGraph.getObservables().forEach(ob => {
        if (!ob.isConfigurationObject()) {
            // - Here, the first observer is added to every visible feature
            LeafletLayer.createAndGroupLayer(ob, controller);
        }
    });
    LeafletLayer.map.fitBounds(LeafletLayer.nodeLayers.getBounds());
    // - Large feeders start with nearby nodes grouped into clusters, unless the map opens colored by a result, such as the result maps that models
    //   build with omf.solvers.geo.map_omd: a cluster would hide the colors of its nodes
    const omd = controller.observableGraph.getObservable('omd');
    const attachments = omd.hasProperty('attachments', 'meta') ? omd.getProperty('attachments', 'meta') : {};
    clusterControl.setClustering(clusterByDefault(LeafletLayer.nodeLayers.getLayers().length, opensWithResultColoring(attachments)));
    // - Disable the following annoying default Leaflet keyboard shortcuts:
    //  - TODO: do a better job and stop the event(s) from propagating in text inputs instead
    document.getElementById('map').onkeydown = function(e) {
        if ([
            '-',    // disable zoom-out for "-" key
            '_',    // disable mega zoom-out for "_" key
            '=',    // disable zoom-in for "=" key
            '+',    // disable mega zoom-in for "+" key
        ].includes(e.key)) {
            e.stopPropagation();
        }
    };
}

/**
 * @param {FeatureController} controller - a FeatureController instance
 * @param {Nav} nav - a Nav instance
 * @param {TopTab} topTab - a TopTap instance
 * @returns {undefined}
 */
function createSearchModal(controller, nav, topTab) {
    if (!(controller instanceof FeatureController)) {
        throw TypeError('The "controller" argument must be instanceof FeatureController.');
    }
    if (!(nav instanceof Nav)) {
        throw TypeError('The "nav" argument must be instanceof Nav.');
    }
    if (!(topTab instanceof TopTab)) {
        throw TypeError('The "topTab" argument must be instanceof TopTab.');
    }
    nav.sideNavNavElement.appendChild(topTab.divElement); 
    // - Add tab for searching existing features
    const searchTab = document.createElement('div');
    topTab.addTab('Search Objects', searchTab);
    topTab.selectTab(topTab.getTab('Search Objects').tab);
    let searchModal = new SearchModal(controller);
    // - add static reference
    SearchModal.searchModal = searchModal;
    searchTab.appendChild(searchModal.getDOMElement());
    let searchResultsDiv = document.createElement('div');
    searchTab.appendChild(searchResultsDiv);
    searchResultsDiv.appendChild(searchModal.getConfigSearchResultsDiv());
    searchResultsDiv.appendChild(searchModal.getNodeSearchResultsDiv());
    searchResultsDiv.appendChild(searchModal.getLineSearchResultsDiv());
    // - Add tab for adding components
    const componentTab = document.createElement('div');
    topTab.addTab('Add New Objects', componentTab);
    let components = gComponentsCollection.features.filter(f => f.properties.componentType === 'gridlabd');
    const omdFeature = controller.observableGraph.getObservable('omd');
    if (omdFeature.hasProperty('syntax', 'meta')) {
        if (omdFeature.getProperty('syntax', 'meta') === 'DSS') {
            components = gComponentsCollection.features.filter(f => f.properties.componentType === 'opendss');
        }
    }
    components = components.map(f => {
        const feature = new Feature(f);
        if (feature.hasProperty('name') && feature.getProperty('name').toString().toLowerCase() === 'null') {
            feature.setProperty('name', 'new');
        }
        return feature;
    });
    searchModal = new SearchModal(controller, components);
    // - Add static reference
    SearchModal.componentModal = searchModal;
    componentTab.appendChild(searchModal.getDOMElement());
    searchResultsDiv = document.createElement('div');
    componentTab.appendChild(searchResultsDiv);
    searchResultsDiv.appendChild(searchModal.getConfigSearchResultsDiv()); 
    searchResultsDiv.appendChild(searchModal.getNodeSearchResultsDiv()); 
    searchResultsDiv.appendChild(searchModal.getLineSearchResultsDiv()); 
    // - Add legend insert
    const legendInsert = document.createElement('div');
    legendInsert.id = 'legendInsert';
    document.getElementsByTagName('main')[0].appendChild(legendInsert);
}

/**
 * - Set up the controls in the top left hand corner of the screen
 */
function setupControls(controller) {
    if (!(controller instanceof FeatureController)) {
        throw Error('The "controller" argument must be instanceof controller.');
    }
    addCustomRadioControl(controller);
    addZoomControl(controller);
    createUndoControl(controller, LeafletLayer.map);
    controller.selection = new MultiselectControl(controller, LeafletLayer.map);
    addRuler();
    addGeocoding();
    // - Prevent mouse events from propagating from controls to the map
    for (const div of [...document.getElementsByClassName('leaflet-control')]) {
        L.DomEvent.on(div, 'mousedown', function (e) {
            L.DomEvent.stopPropagation(e);
        });
        L.DomEvent.on(div, 'mouseup', function (e) {
            L.DomEvent.stopPropagation(e);
        });
        L.DomEvent.on(div, 'click', function (e) {
            L.DomEvent.stopPropagation(e);
        });
    }
}

function addCustomRadioControl(controller) {
    if (!(controller instanceof FeatureController)) {
        throw Error('The "controller" argument must be instanceof controller.');
    }
    // - Create div for separator line
    let div = document.createElement('div');
    div.classList.add('leaflet-control-layers-separator');
    document.querySelector('section.leaflet-control-layers-list').append(div);
    // - Create div for custom radio buttons
    div = document.createElement('div');
    document.querySelector('section.leaflet-control-layers-list').append(div);
    // - Create circuit radio button
    let label = document.createElement('label');
    div.append(label);
    let outerSpan = document.createElement('span');
    label.append(outerSpan);
    let radio = document.createElement('input');
    radio.type = 'radio';
    radio.name = 'circuitDisplay'
    radio.checked = true;
    radio.value = 'displayCircuit';
    radio.addEventListener('change', function() {
        // - 2024-11-10: disabled show/hide search results and replaced it with highlight/un-highlight search results
        //LeafletLayer.resetLayerGroups(controller);
        SearchModal.searchModal.removeHighlights();
    });
    outerSpan.append(radio);
    let innerSpan = document.createElement('span');
    innerSpan.textContent = 'Display full circuit';
    outerSpan.append(innerSpan);
    // - Create search results radio button
    label = document.createElement('label');
    div.append(label);
    outerSpan = document.createElement('span');
    label.append(outerSpan);
    radio = document.createElement('input');
    radio.type = 'radio';
    radio.name = 'circuitDisplay';
    radio.value = 'displaySearch';
    radio.addEventListener('change', function() {
        // - 2024-11-10: disabled show/hide search results and replaced it with highlight/un-highlight search results
        //SearchModal.searchModal.filterLayerGroups();
        SearchModal.searchModal.addHighlights();
    });
    outerSpan.append(radio);
    innerSpan = document.createElement('span');
    innerSpan.textContent = 'Highlight search results'
    outerSpan.append(innerSpan);
}

function addZoomControl(controller) {
    if (!(controller instanceof FeatureController)) {
        throw Error('The "controller" argument must be instanceof controller.');
    }
    const zoomControl = new ZoomControlClass(controller);
    LeafletLayer.map.addControl(zoomControl);
}

function addRuler() {
    var options = {
        position: 'topleft',
        lengthUnit: {
            display: 'm',
            decimal: 3,
            factor: 1000,
            label: 'Distance (m):'
          },
          angleUnit: {
            display: '&deg;',
            decimal: 3,
            factor: null,
            label: 'Angle:'
          }
      };
    L.control.ruler(options).addTo(LeafletLayer.map);
}

function addGeocoding() {
    const search = new GeoSearch.GeoSearchControl({
        provider: new GeoSearch.OpenStreetMapProvider(),
        position: 'topleft',
        // Public Nominatim does not support search-as-you-type requests.
        autoComplete: false,
        searchLabel: 'Enter address and press Enter',
        showResultListOnSubmit: true,
        notFoundMessage: 'No locations found',
        zoomToBounds: false,
        zoomLevel: 19,
        flyTo: {duration: 0.3}
    });
    LeafletLayer.map.addControl(search);
}

function createHelpMenu() {
    const anchor = document.createElement('a');
    // - A standalone map from omf.solvers.geo.map_omd opens from disk, where the app's /docs pages do not exist
    if (location.protocol.startsWith('http')) {
        anchor.href = '/docs/Other-~-gridEdit';
    } else {
        anchor.href = 'https://github.com/dpinney/omf2/blob/master/omf/docs/Other-~-gridEdit.md';
    }
    anchor.textContent = 'Help';
    anchor.target = '_blank';
    const button = new IconLabelButton({text: anchor});
    button.button.classList.add('-clear');
    button.button.getElementsByClassName('label')[0].classList.add('-white');
    document.getElementById('menuInsert').appendChild(button.button);
}

/**
 * @param {FeatureController} controller - a FeatureController instance
 * @param {Nav} nav - a Nav instance
 * @param {TopTab} topTab - a TopTab instance
 * @returns {undefined}
 */
function createEditMenu(controller, nav, topTab) {
    if (!(controller instanceof FeatureController)) {
        throw TypeError('"controller" argument must be instanceof FeatureController.');
    }
    if (!(nav instanceof Nav)) {
        throw TypeError('"nav" argument must be instanceof Nav.');
    }
    if (!(topTab instanceof TopTab)) {
        throw TypeError('"topTab" argument must be instanceof TopTab.');
    }
    const dropdownDiv = new DropdownDiv();
    dropdownDiv.div.id = 'editMenu';
    dropdownDiv.div.classList.add('menu');
    const button = new IconLabelButton({paths: IconLabelButton.getChevronPaths(), viewBox: '0 0 24 24', text: 'Edit', textPosition: 'prepend'});
    button.button.classList.add('-clear');
    button.button.getElementsByClassName('label')[0].classList.add('-white');
    button.button.getElementsByClassName('icon')[0].classList.add('-white');
    const outerFunc = function(div) {
        if (div.lastChild.classList.contains('-expanded')) {
            div.firstChild.classList.remove('-clear');
            div.firstChild.classList.add('-white');
            div.firstChild.getElementsByClassName('icon')[0].classList.remove('-white');
            div.firstChild.getElementsByClassName('label')[0].classList.remove('-white');
            div.firstChild.getElementsByClassName('icon')[0].classList.add('-rotated');
            const fileMenuDropdownDiv = document.getElementById('fileMenu');
            if (fileMenuDropdownDiv !== null) {
                const fileMenuButton = fileMenuDropdownDiv.firstChild;
                if (fileMenuButton.getElementsByClassName('icon')[0].classList.contains('-rotated')) {
                    fileMenuButton.click();
                }
            }
        } else {
            div.firstChild.classList.remove('-white');
            div.firstChild.classList.add('-clear');
            div.firstChild.getElementsByClassName('icon')[0].classList.remove('-rotated');
            div.firstChild.getElementsByClassName('icon')[0].classList.add('-white');
            div.firstChild.getElementsByClassName('label')[0].classList.add('-white');
        }
    };
    button.button.addEventListener('click', dropdownDiv.getToggleFunction({outerFunc: outerFunc}));
    dropdownDiv.div.prepend(button.button);
    dropdownDiv.insertElement({element: getSearchButton(nav, topTab)});
    if (gShowAddNewObjectsButton) {
        dropdownDiv.insertElement({element: getAddComponentsButton(nav, topTab)});
    }
    if (gIsOnline) {
        dropdownDiv.insertElement({element: getAmiButton(controller)});
        dropdownDiv.insertElement({element: getAnonymizationButton(controller)});
    }
    if (gShowAttachmentsButton) {
        dropdownDiv.insertElement({element: getAttachmentsButton(controller)});
    }
    // - ColorModal needs to be shared between the download data button and the color circuit button
    //  - ColorModal.create() makes the ColorModal subclass the page needs, or a plain ColorModal, and draws it
    const colorModal = ColorModal.create([controller.observableGraph.getObservable('omd')], controller);
    dropdownDiv.insertElement({element: getRawDataButton(controller, colorModal)});
    if (gIsOnline) {
        dropdownDiv.insertElement({element: getClimateButton(controller)});
        dropdownDiv.insertElement({element: getScadaButton(controller)});
    }
    dropdownDiv.insertElement({element: getColorButton(controller, colorModal)});
    if (gShowAddGeojsonButton) {
        dropdownDiv.insertElement({element: getGeojsonButton(controller)});
    }
    document.getElementById('menuInsert').append(dropdownDiv.div);
}

/**
 * @param {FeatureController} controller - a FeatureController instance
 * @returns {undefined}
 */
function createFileMenu(controller) {
    if (!(controller instanceof FeatureController)) {
        throw TypeError('"controller" argument must be instanceof FeatureController.');
    }
    const dropdownDiv = new DropdownDiv();
    dropdownDiv.div.id = 'fileMenu';
    dropdownDiv.div.classList.add('menu');
    const button = new IconLabelButton({paths: IconLabelButton.getChevronPaths(), viewBox: '0 0 24 24', text: 'File', textPosition: 'prepend'});
    button.button.classList.add('-clear');
    button.button.getElementsByClassName('label')[0].classList.add('-white');
    button.button.getElementsByClassName('icon')[0].classList.add('-white');
    const outerFunc = function(div) {
        if (div.lastChild.classList.contains('-expanded')) {
            div.firstChild.classList.remove('-clear');
            div.firstChild.classList.add('-white');
            div.firstChild.getElementsByClassName('icon')[0].classList.remove('-white');
            div.firstChild.getElementsByClassName('label')[0].classList.remove('-white');
            div.firstChild.getElementsByClassName('icon')[0].classList.add('-rotated');
            const editMenuDropdownDiv = document.getElementById('editMenu');
            const editMenuButton = editMenuDropdownDiv.firstChild;
            if (editMenuButton.getElementsByClassName('icon')[0].classList.contains('-rotated')) {
                editMenuButton.click();
            }
        } else {
            div.firstChild.classList.remove('-white');
            div.firstChild.classList.add('-clear');
            div.firstChild.getElementsByClassName('icon')[0].classList.remove('-rotated');
            div.firstChild.getElementsByClassName('icon')[0].classList.add('-white');
            div.firstChild.getElementsByClassName('label')[0].classList.add('-white');
        }
    };
    button.button.addEventListener('click', dropdownDiv.getToggleFunction({outerFunc: outerFunc}));
    dropdownDiv.div.prepend(button.button);
    dropdownDiv.insertElement({element: getSaveButton(controller)});
    dropdownDiv.insertElement({element: getRenameButton(controller)});
    dropdownDiv.insertElement({element: getLoadFeederButton(controller)});
    dropdownDiv.insertElement({element: getBlankFeederButton(controller)});
    dropdownDiv.insertElement({element: getWindmilButton(controller)});
    dropdownDiv.insertElement({element: getGridlabdButton(controller)});
    dropdownDiv.insertElement({element: getCymdistButton(controller)});
    dropdownDiv.insertElement({element: getOpendssButton(controller)});
    dropdownDiv.insertElement({element: getOpendssButton(controller, true)});
    document.getElementById('menuInsert').append(dropdownDiv.div);
}

/**
 * @returns {undefined}
 */
function hideModalInsert() {
    const modalInsert = document.getElementById('modalInsert');
    modalInsert.classList.remove('visible');
}

(function loadInterface() {
    const modalInsert = document.createElement('div');
    modalInsert.id = 'modalInsert';
    if (gIsOnline) {
        modalInsert.classList.add('visible');
        modalInsert.replaceChildren(getLoadingSpan().span);
    }
    document.getElementsByTagName('main')[0].appendChild(modalInsert);
    setTimeout(() => main(), 1);
})();
