export { ColorModal, ColorFile, ColorMap };
import { Feature, UnsupportedOperationError } from './feature.js';
import { FeatureController } from './featureController.js';
import { LeafletLayer } from './leafletLayer.js';
import { PropTable } from '../v4/ui-components/prop-table/prop-table.js';
import { IconLabelButton } from '../v4/ui-components/iconlabel-button/iconlabel-button.js';
import { LoadingSpan } from '../v4/ui-components/loading-span/loading-span.js';

// - Use voltDumpOlinBarre.csv, currDumpOlinBarre.csv and Olin Barre Fault.omd as examples

class ColorModal { // implements ModalInterface, ObserverInterface
    #overlaySelect;
    #colorFiles;            // - Object of ColorFiles
    #selectedColorFilename; // - The name of the file that contains the information for the currently applied coloring
    #selectedColorMapIndex; // - The 0-based index of the column in the color file for the currently applied coloring
    #controller;            // - ControllerInterface instance
    #propTable;             // - PropTable instance
    #loadingSpan
    #observables;           // - An array of ObservableInterface instances
    #removed;               // - Whether this ColorModal instance has already been deleted
    // - The color every node and line starts from when a coloring is applied
    static defaultColor = 'gray';
    // - The subclasses ColorModal.create() can make, in the order they registered with ColorModal.register()
    static #subclasses = [];

    /**
     * - Make the modal. A plain ColorModal draws itself here, and ColorModal.create() draws a subclass once the subclass's own fields exist
     * @param {Array} observables - an array of ObservableInterface instances
     * @param {FeatureController} controller - a ControllerInterface instance
     */
    constructor(observables, controller) {
        if (!(observables instanceof Array)) {
            throw TypeError('"observables" argumnet must be an Array.');
        }
        if (!(controller instanceof FeatureController)) {
            throw Error('"controller" argument must be instanceof FeatureController.');
        }
        this.#colorFiles = {};
        this.#selectedColorFilename = null;
        this.#selectedColorMapIndex = null;
        this.#controller = controller;
        this.#propTable = null;
        this.#observables = observables;
        this.#observables.forEach(ob => ob.registerObserver(this));
        this.#removed = false;
        // Let study maps switch between attached CSV results without changing the saved default.
        const label = document.createElement('label');
        label.className = 'resultOverlay';
        this.#overlaySelect = document.createElement('select');
        label.append('Result overlay', this.#overlaySelect);
        document.querySelector('section.leaflet-control-layers-list').append(label);
        this.#overlaySelect.addEventListener('change', () => {
            if (!this.#overlaySelect.value) return this.resetColors();
            const [filename, index] = JSON.parse(this.#overlaySelect.value);
            const file = this.#colorFiles[filename];
            this.colorWith(file, file.getColorMaps()[index]);
        });
        // - Features that undo, redo or Add new objects draw later get the selected overlay too
        controller.onFeatureDrawn(feature => this.applySelectedColoring([feature]));
        // - A plain ColorModal draws itself here. A subclass is drawn by ColorModal.create(), once its own fields exist
        if (new.target === ColorModal) {
            this.renderContent();
            this.refreshContent();
        }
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
            throw TypeError('"observable" argument must be instanceof Feature.');
        }
        if (!this.#removed) {
            observable.removeObserver(this);
            const index = this.#observables.indexOf(observable);
            if (index > -1) {
                this.#observables.splice(index, 1);
            } else {
                throw Error('The observable was not found in this.#observables.');
            }
            if (this.#observables.length === 0) {
                this.remove();
            } else {
                this.refreshContent();
            }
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
     * @param {Feature} observable - an ObservableInterface instance
     * @param {Array} oldCoordinates - the old coordinates of the observable prior to the change in coordinates
     * @returns {undefined}
     */
    handleUpdatedCoordinates(observable, oldCoordinates) {
        // - The function signature above is part of the ObserverInterface API. The implementation below is not
        if (!(observable instanceof Feature)) {
            throw TypeError('"observable" argument must be instanceof Feature.');
        }
        if (!(oldCoordinates instanceof Array)) {
            throw TypeError('"oldCoordinates" argument must be an array.');
        }
        this.refreshContent();
    }

    /**
     * - Update this ObserverInstance (i.e. "this") based on the property of the ObservableInterface instance (i.e. "observable") that has just
     *   changed and perform other actions as needed
     * @param {Feature} observable - an ObservableInterface instance
     * @param {string} propertyKey - the property key of the property that has been created/changed/deleted in the observable
     * @param {(string|Object)} oldPropertyValue - the previous value of the property that has been created/changed/deleted in the observable
     * @param {string} namespace - the namespace of the property that has been created/changed/deleted in the observable
     * @returns {undefined}
     */
    handleUpdatedProperty(observable, propertyKey, oldPropertyValue, namespace='treeProps') {
        // - The function signature above is part of the ObserverInterface API. The implementation below is not
        if (!(observable instanceof Feature)) {
            throw TypeError('"observable" argument must be instanceof Feature.');
        }
        if (typeof propertyKey !== 'string') {
            throw TypeError('"propertyKey" argument must be a string.');
        }
        if (typeof namespace !== 'string') {
            throw TypeError('"namespace" argument must be a string.');
        }
        this.refreshContent();
    }

    // ****************************
    // ** ModalInterface methods **
    // ****************************

    getDOMElement() {
        return this.#propTable.div;
    }

    /**
     * @returns {boolean}
     */
    isRemoved() {
        return this.#removed;
    }

    /**
     * @returns {undefined}
     */
    refreshContent() {
        this.#overlaySelect.replaceChildren(new Option('Off', ''));
        const fileListTable = new PropTable();
        fileListTable.div.classList.add('fileListTable');
        // - A subclass can add columns to the file list, after its on-load box (fileListColumns())
        const extraColumns = this.fileListColumns();
        if (Object.values(this.#colorFiles).length > 0) {
            fileListTable.insertTBodyRow({elements: ['Filename', 'Color-by column', 'Apply column color on page load', ...extraColumns.map(column => column.heading)]});
        }
        const attachments = this.#controller.observableGraph.getObservable('omd').getProperty('attachments', 'meta');
        for (const colorFile of Object.values(this.#colorFiles)) {
            const select = document.createElement('select');
            for (const [idx, cm] of Object.entries(colorFile.getColorMaps())) {
                const option = document.createElement('option');
                option.text = `${cm.getColumnName()} (column ${idx})`;
                option.value = idx;
                select.add(option);
                // - The result overlay list offers the columns that can color the map, so none of a file or column with an error
                if (colorFile.getError() === null && cm.getError() === null) {
                    const id = JSON.stringify([colorFile.getFilename(), cm.getColumnIndex()]);
                    this.#overlaySelect.add(new Option(this.resultOverlayText(colorFile, cm), id));
                }
            }
            const checkbox = document.createElement('input');
            checkbox.type = 'checkbox';
            checkbox.name = 'colorOnLoadColumnIndex';
            select.addEventListener('change', function() {
                // - Get the checkbox and check or uncheck it depending on colorOnLoad
                if (this.value === attachments.coloringFiles[colorFile.getFilename()].colorOnLoadColumnIndex) {
                    checkbox.checked = true;
                } else {
                    checkbox.checked = false;
                }
            });
            // - On load, set the select option to the equivalent colorOnLoad column, if there was one
            if (attachments.coloringFiles[colorFile.getFilename()].hasOwnProperty('colorOnLoadColumnIndex')) {
                for (const op of select.options) {
                    if (op.value === attachments.coloringFiles[colorFile.getFilename()].colorOnLoadColumnIndex) {
                        select.selectedIndex = op.index;
                        checkbox.checked = true;
                    }
                }
            }
            checkbox.addEventListener('change', function() {
                for (const [filename, obj] of Object.entries(attachments.coloringFiles)) {
                    if (filename === colorFile.getFilename()) {
                        if (this.checked) {
                            obj.colorOnLoadColumnIndex = select.value;
                        } else {
                            delete obj.colorOnLoadColumnIndex;
                        }
                    } else {
                        if (this.checked) {
                            delete obj.colorOnLoadColumnIndex;
                            for (const input of [...fileListTable.div.querySelectorAll('input[type="checkbox"][name="colorOnLoadColumnIndex"]')]) {
                                if (input !== this) {
                                    input.checked = false;
                                }
                            }
                        }
                    }
                }
            });
            const colorButton = new IconLabelButton({text: 'Color'});
            colorButton.button.classList.add('-blue');
            colorButton.button.getElementsByClassName('label')[0].classList.add('-white');
            colorButton.button.addEventListener('click', () => {
                const colorMap = colorFile.getColorMaps()[select.value];
                // - A file or column whose values could not be turned into colors is never applied: say why instead of coloring
                //  - The error is the one createColorFilesFromAttachments() put on the loading span when the file loaded
                const error = colorFile.getError() !== null ? colorFile.getError() : colorMap.getError();
                if (error !== null) {
                    this.#loadingSpan.update({text: error, showGif: false});
                    console.error(error);
                    return;
                }
                this.colorWith(colorFile, colorMap);
            });
            const removeButton = new IconLabelButton({text: 'Remove'});
            removeButton.button.classList.add('-red');
            removeButton.button.getElementsByClassName('label')[0].classList.add('-white');
            removeButton.button.addEventListener('click', () => {
                if (attachments.hasOwnProperty('coloringFiles')) {
                    const filename = colorFile.getFilename();
                    if (this.#selectedColorFilename === filename) this.resetColors();
                    delete attachments.coloringFiles[filename];
                    delete this.#colorFiles[filename];
                    this.refreshContent();
                    if (Object.keys(attachments.coloringFiles).length === 0) {
                        delete attachments.coloringFiles;
                    }
                }
            });
            fileListTable.insertTBodyRow({elements: [colorFile.getFilename(), select, checkbox, ...extraColumns.map(column => column.makeCell(colorFile)), colorButton.button, removeButton.button]});
        }
        this.#overlaySelect.parentElement.style.display = this.#overlaySelect.length > 1 ? 'block' : 'none';
        if (this.#selectedColorFilename !== null) {
            this.#overlaySelect.value = JSON.stringify([this.#selectedColorFilename, this.#selectedColorMapIndex]);
        }
        const existingRow = this.#propTable.div.getElementsByClassName('proptablediv');
        // - There was NOT already a fileListTable in place, so insert this fileListTable
        if (existingRow.length === 0) {
            this.#propTable.insertTBodyRow({elements: [fileListTable.div], colspans: [2], position: 'beforeEnd'});
        // - There was already a fileListTable in place. Replace it with this fileListTable
        } else {
            existingRow[0].replaceWith(fileListTable.div);
        }
    }

    /**
     * @returns {undefined}
     */
    remove() {
        if (!this.#removed) {
            this.#observables.forEach(ob => ob.removeObserver(this));
            this.#observables = null;
            this.#overlaySelect.parentElement.remove();
            this.#propTable.div.remove();
            this.#removed = true;
        }
    }

    /**
     * - Render the modal for the first time
     * @returns {undefined}
     */
    renderContent() {
        // - Build the modal
        const propTable = new PropTable();
        propTable.div.id = 'colorModal';
        propTable.div.addEventListener('click', function(e) {
            e.stopPropagation();
        });
        propTable.insertTHeadRow({elements: ['Color circuit'], colspans: [2]});
        const colorInput = document.createElement('input');
        colorInput.type = 'file';
        colorInput.accept = '.csv';
        colorInput.required = true;
        colorInput.id = 'colorInput';
        const that = this;
        const loadingSpan = new LoadingSpan();
        loadingSpan.span.classList.add('-yellow', '-hidden');
        propTable.insertTHeadRow({elements: [loadingSpan.span], position: 'prepend', colspans: [2]})
        colorInput.addEventListener('change', async function() {
            const file = this.files[0];
            const results = await that.#parseCsv(file);
            if (results.errors.length > 0) {
                // - Papa Parse did parse the file, but there was some kind of small problem. Make the user fix it
                loadingSpan.update({text: `There was an error "${results.errors[0].message}" when parsing the CSV file "${file.name}". Please double-check the CSV formatting.`, show: true, showGif: false});
                return;
            } else {
                loadingSpan.update({text: '', show: false});
            }
            if (!attachments.hasOwnProperty('coloringFiles')) {
                attachments.coloringFiles = {};
            }
            if (that.#selectedColorFilename === file.name) that.resetColors();
            attachments.coloringFiles[file.name] = {
                csv: Papa.unparse(results.data)
                // - colorOnLoadColumnIndex should specify a column index if the interface should color on load by a column, otherwise it shouldn't
                //   exist
            }
            that.createColorFilesFromAttachments();
            that.refreshContent();
        });
        const colorLabel = document.createElement('label');
        colorLabel.htmlFor = 'colorInput';
        colorLabel.innerHTML = 'Add a file containing bus names and electrical readings (.csv)';
        propTable.insertTBodyRow({elements: [colorLabel, colorInput]});
        const resetButton = new IconLabelButton({text: 'Reset colors'});
        resetButton.button.classList.add('-blue');
        resetButton.button.getElementsByClassName('label')[0].classList.add('-white');
        resetButton.button.addEventListener('click', () => this.resetColors());
        propTable.insertTBodyRow({elements: [resetButton.button], colspans: [2]});
        if (this.#propTable === null) {
            this.#propTable = propTable;
            this.#loadingSpan = loadingSpan;
        }
        if (document.body.contains(this.#propTable.div)) {
            this.#propTable.div.replaceWith(propTable.div);
            this.#propTable = propTable;
            this.#loadingSpan.span.replaceWith(loadingSpan.span);
            this.#loadingSpan = loadingSpan;
        }
        // - Apply any colorOnLoad colorings
        this.createColorFilesFromAttachments();
        const attachments = that.#controller.observableGraph.getObservable('omd').getProperty('attachments', 'meta');
        if (attachments.hasOwnProperty('coloringFiles')) {
            for (const [filename, obj] of Object.entries(attachments.coloringFiles)) {
                // - A subclass can keep a file from coloring the map on load (colorsOnLoad())
                if (!this.colorsOnLoad(filename)) {
                    continue;
                }
                if (obj.hasOwnProperty('colorOnLoadColumnIndex')) {
                    const colorFile = this.#colorFiles[filename];
                    const colorMap = colorFile.getColorMaps()[obj.colorOnLoadColumnIndex];
                    // - This if-statement is just in case the colorOnLoadColumnIndex value is invalid for some reason
                    // - A file or column that could not be turned into colors is not applied either: its error is already on the loading
                    //   span
                    if (colorMap instanceof ColorMap && colorFile.getError() === null && colorMap.getError() === null) {
                        this.colorWith(colorFile, colorMap);
                    }
                }
            }
        }
        // - Add map event listener to re-apply coloring after hide and show
        LeafletLayer.map.on('overlayadd', (layerControlEvent) => {
            if (this.#selectedColorFilename !== null && this.#selectedColorMapIndex !== null) {
                const colorFile = this.#colorFiles[this.#selectedColorFilename];
                const colorMap = this.#colorFiles[this.#selectedColorFilename].getColorMaps()[this.#selectedColorMapIndex];
                this.applyColorMap(colorFile, colorMap);
            }
        });
    }

    // ********************
    // ** Public methods **
    // ********************

    getColorFiles() {
        return this.#colorFiles;
    }

    /**
     * - Paint features that were drawn after the selected result overlay was applied, such as features that undo or redo put back, so that they do
     *   not read as "not in the result file". Only these features are painted: the rest of the map already has the overlay
     * @param {Array} observables - Feature instances that have just been drawn
     * @returns {undefined}
     */
    applySelectedColoring(observables) {
        if (this.#removed || this.#selectedColorFilename === null || this.#selectedColorMapIndex === null) {
            return;
        }
        const colorMap = this.#colorFiles[this.#selectedColorFilename]?.getColorMaps()[this.#selectedColorMapIndex];
        if (!(colorMap instanceof ColorMap)) {
            return;
        }
        const nodeMarkers = ColorModal.paintFeatures(observables, this.#controller.observableGraph, colorMap);
        // - A node that joined a cluster was drawn in the cluster's icon before it was painted
        if (nodeMarkers.length > 0) {
            LeafletLayer.clusterControl?.refreshIcons(nodeMarkers);
        }
    }

    /**
     * - Paint some features with one column of a result file, as applyColorMap() paints the whole map: a feature that a name in the file finds gets
     *   the color of its value and a tooltip with the value, and any other drawn feature is gray
     * @param {Array} observables - Feature instances
     * @param {FeatureGraph} graph - the graph that holds them
     * @param {ColorMap} colorMap - the column to color by
     * @returns {Array} the circle markers of the nodes that were painted
     */
    static paintFeatures(observables, graph, colorMap) {
        const mapping = colorMap.getColorMapping();
        const nodeMarkers = [];
        for (const observable of observables) {
            const name = observable.hasProperty('name') ? String(observable.getProperty('name')) : null;
            // - applyColorMap() colors the feature that graph.getKeyForComponent() finds for each name, so do the same here
            const found = name !== null && mapping.hasOwnProperty(name) && graph.hasName(name) &&
                graph.getKeyForComponent(name) === observable.getProperty('treeKey', 'meta');
            for (const ll of observable.getObservers().filter(observer => observer instanceof LeafletLayer)) {
                const path = Object.values(ll.getLayer()._layers)[0];
                if (found) {
                    ColorModal.#paint(observable, path, ColorModal.#hex(mapping[name]), ColorModal.#reading(name, colorMap, mapping[name]));
                } else {
                    ColorModal.#paint(observable, path, ColorModal.defaultColor);
                }
                if (observable.isNode()) {
                    nodeMarkers.push(path);
                }
            }
        }
        return nodeMarkers;
    }

    /**
     * - Color the map with one column of a coloring file and remember it as the coloring on the map, which the map applies again when a layer
     *   comes back into view
     * @param {ColorFile} colorFile
     * @param {ColorMap} colorMap
     * @returns {undefined}
     */
    colorWith(colorFile, colorMap) {
        this.applyColorMap(colorFile, colorMap);
        this.#selectedColorFilename = colorFile.getFilename();
        this.#selectedColorMapIndex = colorMap.getColumnIndex();
        this.#overlaySelect.value = JSON.stringify([this.#selectedColorFilename, this.#selectedColorMapIndex]);
    }

    /**
     * @returns {Object} the coloring on the map, {filename, columnIndex}, both null when the map has none
     */
    getSelectedColoring() {
        return {filename: this.#selectedColorFilename, columnIndex: this.#selectedColorMapIndex};
    }

    /**
     * - Show an error on the modal's loading line and in the console
     * @param {string} message
     * @returns {undefined}
     */
    showError(message) {
        if (typeof message !== 'string') {
            throw TypeError('The "message" argument must be typeof string.');
        }
        console.error(message);
        this.#loadingSpan.update({text: message, show: true, showGif: false});
    }

    /**
     * - Iterate through the strings in the attachments and create a ColorFile instance for each string
     *  - The menu's file list shows the files as they are after the next refreshContent()
     * @returns {undefined}
     */
    createColorFilesFromAttachments() {
        const attachments = this.#controller.observableGraph.getObservable('omd').getProperty('attachments', 'meta');
        if (attachments.hasOwnProperty('coloringFiles')) {
            // - Every file's and column's error, shown together on the loading span at the end, so that a good file can't hide a bad one's
            //   error
            const errors = [];
            // - The files made so far, which makeColorFile() gets
            const made = {};
            for (const [filename, obj] of Object.entries(attachments.coloringFiles)) {
                // - Create a ColorFile as a container for one or more ColorMaps
                const colorFile = this.makeColorFile(filename, obj, made);
                // - Fill the ColorFile with actual data, unless it already has an error
                if (colorFile.getError() === null) {
                    try {
                        colorFile.createColorMaps(obj.csv);
                    } catch (e) {
                        // - Papa Parse did parse the file and didn't find any errors, but I still couldn't create a good ColorFile object, so tell the
                        //   user to remove or fix the file
                        colorFile.setError(`The CSV "${filename}" was parsed, but there was an error "${e.message}" when converting the CSV values into colors. Please double-check the CSV content.`);
                    }
                }
                if (colorFile.getError() !== null) {
                    errors.push(colorFile.getError());
                } else {
                    // - A column that failed alone (e.g. text on a number scale) leaves the file's other columns usable
                    for (const colorMap of Object.values(colorFile.getColorMaps())) {
                        if (colorMap.getError() !== null) {
                            errors.push(`The CSV "${filename}" was parsed, but there was an error "${colorMap.getError()}" when converting the values of its column "${colorMap.getColumnName()}" into colors. Please double-check the CSV content.`);
                            colorMap.setError(errors[errors.length - 1]);
                        } else {
                            // - A subclass can still refuse a column it can't color the map with (checkColorMap())
                            const refusal = this.checkColorMap(colorFile, colorMap);
                            if (refusal !== null) {
                                errors.push(refusal);
                                colorMap.setError(refusal);
                            }
                        }
                    }
                }
                // - Save the colorFile so that refreshContent() can access it
                this.#colorFiles[filename] = colorFile;
                made[filename] = colorFile;
            }
            if (errors.length > 0) {
                errors.forEach(error => console.error(error));
                this.#loadingSpan.update({text: errors.join(' '), showGif: false});
            } else {
                this.#loadingSpan.update({text: '', show: false});
            }
        }
    }

    // *************************************
    // ** Methods a subclass can override **
    // *************************************

    /**
     * - Whether a coloring file with a "colorOnLoadColumnIndex" colors the map when the page loads. Every such file does here
     * @param {string} filename
     * @returns {boolean}
     */
    colorsOnLoad(filename) {
        return true;
    }

    /**
     * - Make the ColorFile of one coloring file in the attachments, before its colors are worked out (ColorFile.createColorMaps())
     *  - A subclass can make a ColorFile of its own kind here, or one that already has an error, which is then never colored
     * @param {string} filename - the file's name in the attachments' coloringFiles
     * @param {Object} entry - the file's entry there, its CSV text in csv and its options
     * @param {Object} made - the files made before this one as the attachments are read, by name, in the order the attachments list them
     * @returns {ColorFile}
     */
    makeColorFile(filename, entry, made) {
        return new ColorFile(filename);
    }

    /**
     * - Why a column that was turned into colors still can't color the map, or null when it can. Every column can here
     *  - createColorFilesFromAttachments() asks after the file's columns are made and shows the reason on the loading span as it is
     * @param {ColorFile} colorFile
     * @param {ColorMap} colorMap - one of the file's columns, without an error
     * @returns {(string|null)}
     */
    checkColorMap(colorFile, colorMap) {
        return null;
    }

    /**
     * - The columns a subclass adds to the menu's file list, after the on-load box. There are none here
     * @returns {Array} [{heading, makeCell}, ...], each column's heading and a function that makes its cell for a ColorFile
     */
    fileListColumns() {
        return [];
    }

    /**
     * - The text of a column's entry in the "Result overlay" list. It is the column's name and the file's name here, as "voltage — volts.csv"
     * @param {ColorFile} colorFile
     * @param {ColorMap} colorMap - one of the file's columns
     * @returns {string}
     */
    resultOverlayText(colorFile, colorMap) {
        return colorMap.getColumnName() + ' — ' + colorFile.getFilename();
    }

    /**
     * - Color the map with one column of a coloring file and show its legend. Every node and line turns gray first, paintColorMap() gives each
     *   object the column names its color, and showLegend() shows the legend
     * @param {ColorFile} colorFile
     * @param {ColorMap} colorMap
     * @returns {undefined}
     */
    applyColorMap(colorFile, colorMap) {
        if (!(colorFile instanceof ColorFile)) {
            throw TypeError('The "colorFile" argument must be instanceof ColorFile.');
        }
        if (!(colorMap instanceof ColorMap)) {
            throw TypeError('The "colorMap" argument must be instanceof ColorMap.');
        }
        // - Color everything gray to get rid of default colors
        for (const observable of this.#controller.observableGraph.getObservables()) {
            observable.getObservers().filter(observer => observer instanceof LeafletLayer).forEach(ll => {
                ColorModal.#paint(observable, Object.values(ll.getLayer()._layers)[0], ColorModal.defaultColor);
            });
        }
        // - Force refresh the map so that the lines change color
        LeafletLayer.map.setZoom(LeafletLayer.map.getZoom());
        // - Give every node and line the column names its color
        this.paintColorMap(colorMap);
        // - Display legend
        this.showLegend(colorFile, colorMap);
        LeafletLayer.clusterControl?.setResultOverlay(true);
    }

    /**
     * - Give every object named in the color map its color, a node's fill and a line's color, and a tooltip with its value
     *  - An object whose color is null gets the gray every object starts from in applyColorMap()
     * @param {ColorMap} colorMap
     * @returns {undefined}
     */
    paintColorMap(colorMap) {
        const notFound = [];
        for (const [name, obj] of Object.entries(colorMap.getColorMapping())) {
            try {
                const key = this.#controller.observableGraph.getKeyForComponent(name);
                const observable = this.#controller.observableGraph.getObservable(key);
                observable.getObservers().filter(ob => ob instanceof LeafletLayer).forEach(ll => {
                    ColorModal.#paint(observable, Object.values(ll.getLayer()._layers)[0], ColorModal.#hex(obj), ColorModal.#reading(name, colorMap, obj));
                });
            } catch (e) {
                notFound.push(name);
            }
        }
        if (notFound.length > 0) {
            console.log(`The following names in the CSV did not match any visible object in the circuit: ${notFound}.`);
        }
    }

    /**
     * - Show the legend of a column of a coloring file, the column's own legend under the file's name (ColorMap.displayLegend())
     * @param {ColorFile} colorFile
     * @param {ColorMap} colorMap
     * @returns {undefined}
     */
    showLegend(colorFile, colorMap) {
        colorMap.displayLegend(colorFile.getFilename());
    }

    /**
     * - Paint one drawn feature with a result overlay color. The first time, remember the feature's own color, so that resetColors() can put it back
     * @param {Feature} observable
     * @param {Object} path - the feature's Leaflet path
     * @param {string} color
     * @param {(HTMLElement|null)} [reading=null] - a tooltip with the feature's value, or null when the result file has no value for it
     * @returns {undefined}
     */
    static #paint(observable, path, color, reading = null) {
        if (path.getTooltip()?.options.className === 'resultReading') path.unbindTooltip();
        if (reading !== null) path.bindTooltip(reading, {className: 'resultReading', sticky: true});
        if (observable.isNode()) {
            if (!path.options.hasOwnProperty('originalFillColor')) {
                path.options.originalFillColor = path.options.fillColor;
            }
            path.setStyle({
                fillColor: color
            });
        } else if (observable.isLine()) {
            if (!path.options.hasOwnProperty('originalColor')) {
                path.options.originalColor = path.options.color;
            }
            path.options.colorModalColor = color;
            // - The line is highlighted
            if (path.options.color === '#7FFF00') {
                // - pass
            } else {
                path.setStyle({
                    color: color
                });
            }
        }
    }

    /**
     * @param {Object} value - a value of ColorMap.getColorMapping(): {color, value}
     * @returns {string} the value's color, or ColorModal.defaultColor when it has none
     */
    static #hex(value) {
        // - A value without a color gets the color every object starts from
        if (value.color === null) {
            return ColorModal.defaultColor;
        }
        return ColorModal.rgbToHex(value.color._rgb[0], value.color._rgb[1], value.color._rgb[2]);
    }

    /**
     * @param {string} name - the name in the result file
     * @param {ColorMap} colorMap
     * @param {Object} value - a value of ColorMap.getColorMapping(): {color, value}
     * @returns {HTMLElement} the text of a feature's result tooltip
     */
    static #reading(name, colorMap, value) {
        const reading = document.createElement('span');
        reading.textContent = name + ' · ' + colorMap.getColumnName() + ' = ' + value.value;
        return reading;
    }

    /**
     * - Give every node and line its color from before any coloring
     * @returns {undefined}
     */
    resetColors() {
        this.#controller.observableGraph.getObservables().forEach(observable => {
            observable.getObservers().filter(observer => observer instanceof LeafletLayer).forEach(ll => {
                const path = Object.values(ll.getLayer()._layers)[0];
                if (path.getTooltip()?.options.className === 'resultReading') path.unbindTooltip();
                if (observable.isNode() && path.options.hasOwnProperty('originalFillColor')) {
                    path.setStyle({
                        fillColor: path.options.originalFillColor
                    });
                } else if (observable.isLine()) {
                    delete path.options.colorModalColor;
                    // - The line is highlighted
                    if (path.options.color === '#7FFF00') {
                        // - pass
                    } else {
                        if (path.options.hasOwnProperty('originalColor')) {
                            path.setStyle({
                                color: path.options.originalColor
                            });
                        }
                    }
                }
            });
        });
        this.#selectedColorFilename = null;
        this.#selectedColorMapIndex = null;
        this.#overlaySelect.value = '';
        document.getElementById('legendInsert').replaceChildren();
        // - Force refresh the map so that the lines change color
        LeafletLayer.map.setZoom(LeafletLayer.map.getZoom());
        LeafletLayer.clusterControl?.setResultOverlay(false);
    }

    // *********************
    // ** Private methods **
    // *********************

    /**
     * @param {File} file
     * @returns {string}
     */
    #parseCsv(file) {
        if (!(file instanceof File)) {
            throw TypeError('"file" argument must be instanceof File.');
        }
        return new Promise(function(resolve, reject) {
            ColorFile.parseCsv(file, {
                complete: function(results, file) {
                    resolve(results);
                },
                error: function(error, file) {
                    reject(error.message);
                }
            });
        });
    }

    // ********************
    // ** Static methods **
    // ********************

    /**
     * - Make the coloring modal a map page needs and draw it
     *  - The first registered subclass whose static isNeeded() says the page needs it is made, or else a plain ColorModal
     *  - A subclass is drawn after it is made, so that its own fields exist before any of its methods run, and a plain ColorModal has drawn itself
     * @param {Array} observables - an array of ObservableInterface instances
     * @param {FeatureController} controller - a ControllerInterface instance
     * @returns {ColorModal}
     */
    static create(observables, controller) {
        const subclass = ColorModal.#subclasses.find(candidate => candidate.isNeeded(controller)) || ColorModal;
        const modal = new subclass(observables, controller);
        if (subclass !== ColorModal) {
            modal.renderContent();
            modal.refreshContent();
        }
        return modal;
    }

    /**
     * - Let ColorModal.create() make a subclass of ColorModal for the pages that need it
     * @param {Function} subclass - a subclass of ColorModal with a static isNeeded(controller) that says whether a page needs it
     * @returns {undefined}
     */
    static register(subclass) {
        if (typeof subclass !== 'function' || !(subclass.prototype instanceof ColorModal)) {
            throw TypeError('The "subclass" argument must be a subclass of ColorModal.');
        }
        if (typeof subclass.isNeeded !== 'function') {
            throw TypeError('The "subclass" argument must have a static isNeeded() method.');
        }
        ColorModal.#subclasses.push(subclass);
    }

    static rgbToHex(r, g, b) {
        return '#' + [r, g, b].map(x => {
            const hex = x.toString(16)
            return hex.length === 1 ? '0' + hex : hex
        }).join('');
    }
}

class ColorFile {

    #colorMaps;
    #error;     // - Why this file's values could not be turned into colors (the message shown on the loading span), or null
    #filename;

    static parseCsv(input, callbacks = {}) {
        return Papa.parse(input, {
            // A final blank row can prevent delimiter detection on short two-column files.
            skipEmptyLines: true,
            dynamicTyping: column => column !== 0,
            ...callbacks
        });
    }

    /**
     * @param {string} filename - the filename of the CSV
     */
    constructor(filename) {
        if (typeof filename !== 'string') {
            throw TypeError('"filename" argument must be typeof string.');
        }
        this.#colorMaps = {};   // - While columns in a CSV can have duplicate headings, they must have unique indexes
        this.#error = null;
        this.#filename = filename;
    }

    /**
     * @param {string} text - the text content of the CSV as a string
     * @returns {undefined}
     */
    createColorMaps(text) {
        if (typeof text !== 'string') {
            throw TypeError('The "text" argument must be typeof string.');
        }
        const results = ColorFile.parseCsv(text);
        const headerRow = results.data[0];
        // - i = 1 because the first column contains names, not numeric values
        for (let i = 1; i < headerRow.length; i++) {
            const cm = new ColorMap(headerRow[i].toString(), i);
            this.#colorMaps[i] = cm;
        }
        for (let i = 1; i < results.data.length; i++) {
            const row = results.data[i];
            for (let j = 1; j < row.length; j++) {
                if (row[j] !== null && row[j] !== '') {
                    this.#colorMaps[j].mapNameToValue(row[0], {color: null, value: row[j]});
                }
            }
        }
        // - A column whose values can't be colored fails alone (ColorMap.getError()); the file's other columns stay usable
        Object.values(this.#colorMaps).forEach(cm => {
            try {
                cm.generateColorsFromValues();
            } catch (e) {
                cm.setError(e.message);
            }
        });
    }

    /**
     * @returns {Object}
     */
    getColorMaps() {
        return this.#colorMaps;
    }

    /**
     * @returns {(string|null)} why this file could not be turned into colors, or null when it could
     */
    getError() {
        return this.#error;
    }

    /**
     * @returns {string}
     */
    getFilename() {
        return this.#filename;
    }

    /**
     * @param {string} message - why this file could not be turned into colors; a file with an error is never applied
     * @returns {undefined}
     */
    setError(message) {
        if (typeof message !== 'string') {
            throw TypeError('The "message" argument must be typeof string.');
        }
        this.#error = message;
    }
}

class ColorMap {

    #columnName;
    #columnIndex;
    #error;         // - Why this column's values could not be turned into colors, or null; a column with an error is never applied
    #nameToValue;
    static viridisColors = ['#440154', '#482173', '#433e85', '#38588c', '#2d708e', '#25858e', '#1e9b8a', '#2ab07f', '#52c569', '#86d549', '#c2df23', '#fde725'];
    // - These colors are great for a map but not so great for charts
    static tab20Colors = ['#46fef7', '#fe01f7', '#00ff00', '#fd9d70', '#ffff00', '#fca2fe', '#ee5605', '#11da8d', '#fc68a2', '#d7c602', '#ba76f7', '#d6049a', '#ad922b', '#3c9598', '#566eee', '#9500ff', '#0004ff', '#05a902', '#5c7612', '#9d442c']

    /**
     * @param {string} columnName
     */
    constructor(columnName, columnIndex) {
        if (typeof columnName !== 'string') {
            throw TypeError('The "columnName" argument must be typeof string.');
        }
        if (typeof columnIndex !== 'number') {
            throw TypeError('The "columnIndex" argument must be typeof number.');
        }
        this.#columnName = columnName;
        this.#nameToValue = {};
        this.#columnIndex = columnIndex;
        this.#error = null;
    }

    // ********************
    // ** Public methods **
    // ********************

    /**
     * @param {string} filename
     * @returns {undefined}
     */
    displayLegend(filename) {
        if (typeof filename !== 'string') {
            throw TypeError('The "filename" argument must be typeof string.');
        }
        const propTable = new PropTable();
        propTable.insertTHeadRow({elements: [filename]});
        propTable.insertTHeadRow({elements: [this.#columnName]});
        const legendDiv = document.createElement('div');
        legendDiv.classList.add('legenddiv');
        const legendGradient = document.createElement('div');
        legendGradient.classList.add('legendgradient');
        legendDiv.append(legendGradient);
        const legendLabels = document.createElement('div');
        legendLabels.classList.add('legendlabels');
        legendDiv.append(legendLabels);
        const values = Object.values(this.#nameToValue).map(obj => obj.value.toString());
        const uniqueValues = [...new Set(values)];
        uniqueValues.sort((a, b) => a.localeCompare(b, 'en', {numeric: true}));
        if (uniqueValues.length > 20) {
            legendLabels.style.justifyContent = 'space-between';
            legendGradient.style.background = `linear-gradient(0deg, ${ColorMap.viridisColors.join(',')})`;
            const numLabels = 5;
            const min = Math.min.apply(null, uniqueValues);
            let span = document.createElement('span');
            // - David wants two decimal points of precision
            span.textContent = min.toFixed(2);
            legendLabels.appendChild(span);
            const max = Math.max.apply(null, uniqueValues);
            const step = (max - min) / numLabels;
            for (let i = 1; i < numLabels; i++) {
                const span = document.createElement('span');
                span.textContent = `${ (min + (step * i)).toFixed(2)}`;
                legendLabels.prepend(span);
            }
            span = document.createElement('span');
            span.textContent = max.toFixed(2);
            legendLabels.prepend(span);
            // - Set 60px per label along the gradient since it's harder to differentiate values than the color blocks
            legendGradient.style.height = `${numLabels * 70}px`;
        } else {
            // - Set each label in the middle of its color
            legendLabels.style.justifyContent = 'space-around';
            const selectedColors = ColorMap.tab20Colors.slice(0, uniqueValues.length);
            const gradientStopIncrement = (100 / selectedColors.length).toFixed(2);
            let gradientString = 'linear-gradient(0deg, ';
            for (let i = 0; i < selectedColors.length; i++) {
                const span = document.createElement('span');
                span.textContent = uniqueValues[i];
                legendLabels.prepend(span);
                gradientString += `${selectedColors[i]} ${i * gradientStopIncrement}% ${(i + 1) * gradientStopIncrement}%`;
                if (i < selectedColors.length - 1) {
                    gradientString += ', ';
                } else {
                    gradientString += ')';
                }
            }
            legendGradient.style.background = gradientString;
            // - Set 30px per color block along the gradient
            legendGradient.style.height = `${selectedColors.length * 30}px`;
        }
        propTable.insertTBodyRow({elements: [legendDiv]});
        const button = new IconLabelButton({text: 'Close'});
        button.button.classList.add('-red');
        button.button.getElementsByClassName('label')[0].classList.add('-white');
        button.button.addEventListener('click', function() {
            document.getElementById('legendInsert').replaceChildren();
        });
        propTable.insertTBodyRow({elements: [button.button]});
        document.getElementById('legendInsert').replaceChildren(propTable.div);
        const draggable = new L.Draggable(propTable.div)
        draggable.enable()
    }

    /**
     * - After all names have been mapped to numeric values, iterate through the colorMap again and generate color objects
     *  - this.#nameToValue[<name>]: { color: null, value: <value> }
     * @returns {undefined}
     */
    generateColorsFromValues() {
        const values = Object.values(this.#nameToValue).map(obj => obj.value.toString());
        const uniqueValues = [...new Set(values)];
        uniqueValues.sort((a, b) => a.localeCompare(b, 'en', {numeric: true}));
        // - If there are greater than 20 unique values, assume those values are numeric and use the viridis color map
        if (uniqueValues.length > 20) {
            // - A number scale needs numbers: text in such a column is an error, not a map of gray nodes with "NaN" in the legend
            //  - Anything that isn't a finite number counts as text, including true and false, which Papa Parse's dynamic typing makes of
            //    "true" and "false"
            const notNumbers = [...new Set(Object.values(this.#nameToValue).filter(obj => typeof obj.value !== 'number' || !Number.isFinite(obj.value)).map(obj => obj.value.toString()))];
            if (notNumbers.length > 0) {
                const shown = notNumbers.slice(0, 5).map(v => `"${v}"`).join(', ') + (notNumbers.length > 5 ? ` and ${notNumbers.length - 5} more` : '');
                throw Error(`The column "${this.#columnName}" has ${uniqueValues.length} distinct values, more than 20, so it is colored on a number scale, but ${notNumbers.length} of its values are not numbers: ${shown}.`);
            }
            const min = Math.min.apply(null, uniqueValues);
            const max = Math.max.apply(null, uniqueValues);
            const func = chroma.scale(ColorMap.viridisColors).domain([min, max]);
            for (const obj of Object.values(this.#nameToValue)) {
                obj.color = func(obj.value);
                // - I round because later on I need to convert the integer values into a hex string
                obj.color._rgb = obj.color._rgb.map(float => Math.round(float));
            };
        // - If there are 20 or fewer unique values, use the tab20 color map
        } else {
            const nameToIndexMap = {};
            for (let i = 0; i < uniqueValues.length; i++) {
                nameToIndexMap[uniqueValues[i]] = i;
            }
            for (const obj of Object.values(this.#nameToValue)) {
                obj.color = chroma(ColorMap.tab20Colors[nameToIndexMap[obj.value]])
            };
        }
    }

    getColorMapping() {
        return this.#nameToValue;
    }

    getColumnName() {
        return this.#columnName;
    }

    getColumnIndex() {
        return this.#columnIndex;
    }

    /**
     * @returns {(string|null)} why this column could not be turned into colors, or null when it could
     */
    getError() {
        return this.#error;
    }

    getNameToValue() {
        return this.#nameToValue;
    }

    /**
     * @param {string} message - why this column could not be turned into colors; a column with an error is never applied
     * @returns {undefined}
     */
    setError(message) {
        if (typeof message !== 'string') {
            throw TypeError('The "message" argument must be typeof string.');
        }
        this.#error = message;
    }

    /**
     * @param {string} name - The name of an object to color (e.g. a node name)
     * @param {string|Object} value - When iterating over a CSV for the first time, only values are known. Once a Chroma scale has been generated,
     *  then colors are also mapped
     * @returns {undefined}
     */
    mapNameToValue(name, value) {
        if (typeof name !== 'string') {
            throw TypeError('The "name" argument must be typeof string.');
        }
        if (typeof value !== 'object') {
            throw TypeError('The "value" argument must be typeof object.');
        }
        if (!value.hasOwnProperty('color')) {
            throw TypeError('The "value" argument must have a "color" property.');
        }
        if (!value.hasOwnProperty('value')) {
            throw TypeError('The "value" argument must have a "value" property.');
        }
        if (this.#nameToValue[name] === undefined) {
            this.#nameToValue[name] = {};
        }
        if (value.hasOwnProperty('color')) {
            this.#nameToValue[name].color = value.color;
        }
        if (value.hasOwnProperty('value')) {
            this.#nameToValue[name].value = value.value;
        }
    }

    // *********************
    // ** Private methods **
    // *********************
}