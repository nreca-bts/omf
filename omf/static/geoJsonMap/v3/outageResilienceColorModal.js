export { OutageResilienceColorModal };
import { ColorModal, ColorFile, ColorMap } from './colorModal.js';
import { LeafletLayer } from './leafletLayer.js';
import { PropTable } from '../v4/ui-components/prop-table/prop-table.js';
import { IconLabelButton } from '../v4/ui-components/iconlabel-button/iconlabel-button.js';

/**
 * - The coloring modal of outageResilience's results maps, a ColorModal with tabs, three more ways to color a map, legend labels and show/hide
 *   boxes
 *  - Tabs. A page that names its map's tabs in window.gMapView before the map's scripts gets a map whose tabs each color it with their own
 *    coloring file and hide their own names (#readView())
 *  - Nested coloring. A coloring file whose entry has "useNestedColoring" true colors each object by the zones it sits in (NestedColorFile and
 *    NestedColorMap). All the nested files on one map share one color per zone name
 *  - Multicolored shapes. A coloring file whose entry has "useMulticoloredShapes" true gives each part of a node or line its own color
 *    (MulticoloredShapesColorFile and MulticoloredShapesColorMap)
 *  - Restoration coloring. A coloring file whose entry has "useRestorationColoring" true colors each value of a column with one color on
 *    every such file of the map, from the values of the column of that name in all of them (RestorationColorFile and RestorationColorMap).
 *    Its entry's "specialValues" gives some values colors of their own, and a value of several colors draws its nodes and lines as
 *    multicolored shapes draw theirs
 *  - Map columns. A page whose window.gMapView names a column colors the map with the shown tab's column of that name, and the page
 *    switches the column with gMapView.showColumn(<column name>) (#showColumn())
 *  - Zoom. A page whose window.gMapView names its tabs flies the map to the objects of some names with gMapView.zoomTo(<names>), as the map's
 *    own Zoom button flies and with no popup (#zoomTo())
 *  - Result overlay. The "Result overlay" list in the map's layer control offers every column without an error of every coloring file of the
 *    map, as ColorModal's does. An entry reads as the page names it in gMapView.entryNames, else as the legend's title of a file whose entry
 *    has "columnLabels" or "label", else as ColorModal names it, the column's name and the file's name (resultOverlayText())
 *  - Picks. On a map with tabs a pick of a column of a tab's file, in the list or by the menu's Color button, switches the map to that tab,
 *    and when the tab or the column changed the map calls gMapView.onPick(<tab index>, <column name>), so that the page brings the card
 *    around the map to the same view. A column of any other file colors the map alone (colorWith())
 *  - Hover boxes. Every object a column colors gets ColorModal's hover box with its name, the column's name and its value, and every object
 *    a multicolored shapes column draws gets one with its name, the legend's title and the labels of its parts (#bindShapeReadings())
 *  - Legend label. A coloring file whose entry has "label", text that is not blank, titles each of its legends with it, and a file without
 *    one titles each legend with its column's name. A plain column's legend has that one title row in place of ColorModal's two, the file's
 *    name and the column's name
 *  - Column labels. A coloring file whose entry has "columnLabels", an object from some of the file's column names to text that is not
 *    blank, titles the legend of each of those columns with its text, before "label" and the column's name, so that two files whose
 *    columns share their names can title them differently, as outageResilience's two restoration files do on their two tabs
 *  - Empty legends. A coloring file whose entry has "emptyLegends", an object from some of the file's column names to text that is not
 *    blank, shows that text under the title of each of those columns' legends when the legend has no row, in one row with no color box
 *    (#showEmptySentence()), as outageResilience's files say that a tab has no momentary event or no new equipment
 *  - Show/hide boxes. A coloring file whose entry has "useShowHide" true shows each of its legends as a table with a show/hide box on each
 *    row (#displayShowHideLegend()). Unchecking a box grays the objects of its row, and the menu's file list has a column of boxes that add
 *    or delete the key (fileListColumns())
 *  - Each kind gives the show/hide legend its legend rows and what hiding a row does (getLegendRows() and hideRows()), and a plain column has
 *    a row per value (#legendRowsOf() and #hideRows())
 *  - Every legend of these kinds carries the class outageresiliencelegend (getLegendClass()), whose title runs as wide as the legend's widest
 *    row and wraps past that (outageResilienceColorModal.css)
 *  - Drawn again. A node or line that an undo, a redo or Add new objects draws while a column of these kinds colors the map gets what
 *    applyColorMap() gave it, and one the shown tab hides is hidden again (applySelectedColoring())
 *  - ColorModal.create() makes this modal for a page that needs it (isNeeded()), and the last line of this file registers it
 */
class OutageResilienceColorModal extends ColorModal {
    #controller;            // - ControllerInterface instance
    #view;                  // - The map's tabs, when the page that holds the map names them in window.gMapView (see #readView()), or null
    #viewColumn;            // - The column of a tab's file colored last, kept on a tab switch, so that an outage chosen in the menu stays chosen
    #drawn;                 // - Whether renderContent() has finished, after which a pick of a tab's view calls gMapView.onPick() (colorWith())
    #shapes;                // - The multicolored shapes on the map (#paintShapes()), or null
    #reordered;             // - Whether multicolored shapes brought lines and nodes forward, so that the layer groups must be re-added in order
    #hiddenPaths;           // - The nodes and lines the shown tab hides
    #labels;                // - WeakMap of ColorFile -> the title of its legends, its entry's "label", for a file whose entry has one
    #columnLabels;          // - WeakMap of ColorFile -> Map of column name -> the title of that column's legend, its entry's "columnLabels", for a
                            //   file whose entry has them
    #emptyLegends;          // - WeakMap of ColorFile -> Map of column name -> the sentence that column's legend shows when it has no row, its
                            //   entry's "emptyLegends", for a file whose entry has them
    #showHideFiles;         // - WeakSet of the ColorFiles whose entries have "useShowHide" true
    #hiddenRows;            // - The rows unchecked in the show/hide legends, as {"<filename>\u0000<column index>": Set of row keys}. They last while
                            //   the page is open, also when the files are read again, and start empty on every page load
    // - The keys of a coloring file's entry that make it a file of one of this modal's kinds
    static #coloringKeys = ['useNestedColoring', 'useMulticoloredShapes', 'useRestorationColoring'];

    /**
     * - Make the modal without drawing it
     * @param {Array} observables - an array of ObservableInterface instances
     * @param {FeatureController} controller - a ControllerInterface instance
     */
    constructor(observables, controller) {
        super(observables, controller);
        this.#controller = controller;
        this.#shapes = null;
        this.#reordered = false;
        this.#viewColumn = null;
        this.#drawn = false;
        this.#hiddenPaths = [];
        this.#labels = new WeakMap();
        this.#columnLabels = new WeakMap();
        this.#emptyLegends = new WeakMap();
        this.#showHideFiles = new WeakSet();
        this.#hiddenRows = {};
        this.#view = this.#readView();
    }

    // ********************
    // ** Static methods **
    // ********************

    /**
     * - Whether a page needs this modal rather than a plain ColorModal, which it does when it names its map's tabs in window.gMapView or a
     *   coloring file's entry has "useNestedColoring", "useMulticoloredShapes" or "useRestorationColoring"
     * @param {FeatureController} controller - a ControllerInterface instance
     * @returns {boolean}
     */
    static isNeeded(controller) {
        if (window.hasOwnProperty('gMapView')) {
            return true;
        }
        const attachments = controller.observableGraph.getObservable('omd').getProperty('attachments', 'meta');
        return attachments.hasOwnProperty('coloringFiles') && Object.values(attachments.coloringFiles).some(entry =>
            OutageResilienceColorModal.#coloringKeys.some(key => entry.hasOwnProperty(key)));
    }

    // ****************************
    // ** ModalInterface methods **
    // ****************************

    /**
     * - Draw the modal for the first time. A map with tabs then keeps the column its shown tab's file colors on load, hides the names the shown
     *   tab hides, lets the page switch the tabs and the column, and colors the map with the column the page named before the map was drawn.
     *   The coloring on load calls no gMapView.onPick(), which only a pick after the modal is drawn calls (colorWith())
     * @returns {undefined}
     */
    renderContent() {
        super.renderContent();
        if (this.#view === null) {
            return;
        }
        // - The column is kept even when the file or column has an error and so left the map uncolored
        const attachments = this.#controller.observableGraph.getObservable('omd').getProperty('attachments', 'meta');
        const filename = this.#view.tabs[this.#view.shown].file;
        const colorFile = this.getColorFiles()[filename];
        if (colorFile !== undefined && attachments.coloringFiles[filename].hasOwnProperty('colorOnLoadColumnIndex')) {
            const colorMap = colorFile.getColorMaps()[attachments.coloringFiles[filename].colorOnLoadColumnIndex];
            if (colorMap instanceof ColorMap) {
                this.#viewColumn = colorMap.getColumnIndex();
            }
        }
        this.#hideTabNames();
        // - The page switches the tabs through the view, with gMapView.showTab(<tab index>)
        this.#view.showTab = (index) => this.#showTab(index);
        // - The page switches the column through the view too, with gMapView.showColumn(<column name>), and a column it named before the map
        //   was drawn colors the map now, in place of the file's "colorOnLoadColumnIndex"
        this.#view.showColumn = (name) => this.#showColumn(name);
        // - The page flies the map to the objects of some names through the view, with gMapView.zoomTo(<names>)
        this.#view.zoomTo = (names) => this.#zoomTo(names);
        if (this.#view.column !== undefined) {
            this.#showColumn(this.#view.column);
        }
        this.#drawn = true;
    }

    // **************************************
    // ** Methods of ColorModal overridden **
    // **************************************

    /**
     * - A map with tabs colors on load with its shown tab's file alone
     * @param {string} filename
     * @returns {boolean}
     */
    colorsOnLoad(filename) {
        return this.#view === null || filename === this.#view.tabs[this.#view.shown].file;
    }

    /**
     * - The text of a column's entry in the "Result overlay" list, one rule for every map. It is the page's name for the file and column in
     *   gMapView.entryNames, as "Upgraded circuit, Outage ID 1", else the legend's title the file's entry sets with "columnLabels" or "label"
     *   (#fileTitle()), as "New equipment", else ColorModal's text, as "voltage — volts.csv"
     * @param {ColorFile} colorFile
     * @param {ColorMap} colorMap - one of the file's columns
     * @returns {string}
     */
    resultOverlayText(colorFile, colorMap) {
        const entryNames = this.#view === null ? {} : this.#view.entryNames;
        const filename = colorFile.getFilename();
        if (entryNames.hasOwnProperty(filename) && entryNames[filename].hasOwnProperty(colorMap.getColumnName())) {
            return entryNames[filename][colorMap.getColumnName()];
        }
        return this.#fileTitle(colorFile, colorMap) ?? super.resultOverlayText(colorFile, colorMap);
    }

    /**
     * - Color the map with a column that the map's own controls chose, the "Result overlay" list, the menu's Color button, the menu's show/hide
     *   boxes or the coloring on load
     *  - A map without tabs colors as ColorModal colors
     *  - A column of a tab's file switches the map to that tab, with the names the tab hides, and colors the map. When the modal is drawn and
     *    the tab or the column changed, the map calls gMapView.onPick(<tab index>, <column name>), the page's function that brings the card
     *    around the map to the same view without calling the map again
     *  - A column of any other file, another map's or one the user added, colors the map alone. The shown tab, the names it hides, the column
     *    the tabs keep and the page stay as they are
     * @param {ColorFile} colorFile
     * @param {ColorMap} colorMap
     * @returns {undefined}
     */
    colorWith(colorFile, colorMap) {
        const tab = this.#view === null ? -1 : this.#view.tabs.findIndex(candidate => candidate.file === colorFile.getFilename());
        if (tab === -1) {
            super.colorWith(colorFile, colorMap);
            return;
        }
        const shown = this.#view.shown;
        const column = this.#viewColumn;
        if (tab !== shown) {
            this.#view.shown = tab;
            this.#hideTabNames();
        }
        super.colorWith(colorFile, colorMap);
        if (this.#drawn && (tab !== shown || colorMap.getColumnIndex() !== column)) {
            if (typeof this.#view.onPick !== 'function') {
                throw TypeError(`The map's tabs (window.gMapView) must have onPick, the page's function that brings its card to a view of the map, but it is ${String(this.#view.onPick)}.`);
            }
            this.#view.onPick(tab, colorMap.getColumnName());
        }
    }

    /**
     * - Make the ColorFile of a coloring file, of the kind its entry asks for (#makeKindColorFile()), and read the entry's "label",
     *   "columnLabels", "emptyLegends" and "useShowHide"
     *  - "label" is optional, the title of the file's legends, and must be text that is not blank. A file without one titles each legend with
     *    its column's name (showLegend())
     *  - "columnLabels" is optional, an object from some of the file's column names, the names in its CSV's header after the first, to the
     *    title of each one's legend, which must be text that is not blank. A column it names takes that title before "label" (showLegend())
     *  - "emptyLegends" is optional, an object from some of the file's column names to the sentence each one's legend shows under its title
     *    when the legend has no row, which must be text that is not blank (#showEmptySentence())
     *  - "useShowHide" is optional and must be true or false. True gives every legend of the file a show/hide box on each row
     *    (#displayShowHideLegend()), and false or a missing key leaves its legends without boxes
     *  - A value of any of them that breaks its rule is an error of the file, which is then never colored
     * @param {string} filename - the file's name in the attachments' coloringFiles
     * @param {Object} entry - the file's entry there, its CSV text in csv and its options
     * @param {Object} made - the files made before this one as the attachments are read, by name, in the order the attachments list them
     * @returns {ColorFile}
     */
    makeColorFile(filename, entry, made) {
        const colorFile = this.#makeKindColorFile(filename, entry, made);
        if (colorFile.getError() === null && entry.hasOwnProperty('label')) {
            if (typeof entry.label !== 'string' || entry.label.trim() === '') {
                colorFile.setError(`The coloring file "${filename}" has "label": ${JSON.stringify(entry.label)}, but it must be text that is not blank.`);
            } else {
                this.#labels.set(colorFile, entry.label);
            }
        }
        // - "columnLabels" and "emptyLegends" are each read the same way, into a map of column name -> text
        for (const [key, texts] of [['columnLabels', this.#columnLabels], ['emptyLegends', this.#emptyLegends]]) {
            if (colorFile.getError() === null && entry.hasOwnProperty(key)) {
                // - The file's column names, its CSV's header after the first name, which the file colors by
                const columns = new Set(Papa.parse(typeof entry.csv === 'string' ? entry.csv : '', {preview: 1}).data.flat().slice(1));
                const value = entry[key];
                if (value === null || typeof value !== 'object' || Array.isArray(value) ||
                    !Object.entries(value).every(([column, text]) => columns.has(column) && typeof text === 'string' && text.trim() !== '')) {
                    colorFile.setError(`The coloring file "${filename}" has "${key}": ${JSON.stringify(value)}, but it must be an object from column names of the file to text that is not blank.`);
                } else {
                    texts.set(colorFile, new Map(Object.entries(value)));
                }
            }
        }
        if (colorFile.getError() === null && entry.hasOwnProperty('useShowHide')) {
            if (typeof entry.useShowHide !== 'boolean') {
                colorFile.setError(`The coloring file "${filename}" has "useShowHide": ${JSON.stringify(entry.useShowHide)}, but it must be true or false.`);
            } else if (entry.useShowHide) {
                this.#showHideFiles.add(colorFile);
            }
        }
        return colorFile;
    }

    /**
     * - A file whose entry has "useShowHide" true can't color the map with a column on a number scale, since show/hide boxes go on legend
     *   rows and that column's legend has none
     * @param {ColorFile} colorFile
     * @param {ColorMap} colorMap - one of the file's columns, without an error
     * @returns {(string|null)} why the column can't color the map, or null when it can
     */
    checkColorMap(colorFile, colorMap) {
        if (this.#showHideFiles.has(colorFile) && OutageResilienceColorModal.#legendRowsOf(colorMap) === null) {
            return `The coloring file "${colorFile.getFilename()}" has "useShowHide" true, but its column "${colorMap.getColumnName()}" has more than 20 distinct values, so it is colored on a number scale, whose legend has no rows to show or hide.`;
        }
        return super.checkColorMap(colorFile, colorMap);
    }

    /**
     * - The menu's file list gains the column Show/hide boxes in legend, a box per file (#makeShowHideBox())
     * @returns {Array} [{heading, makeCell}, ...]
     */
    fileListColumns() {
        return [...super.fileListColumns(), {heading: 'Show/hide boxes in legend', makeCell: (colorFile) => this.#makeShowHideBox(colorFile)}];
    }

    /**
     * - Color the map with one column of a coloring file. Multicolored shapes on the map come off first, a file with show/hide boxes hides the
     *   rows unchecked in the column's legend, the tabs remember the column of a tab's file, and a multicolored shapes column gives each object
     *   it draws a hover box with its name, the legend's title and the labels of its parts (#bindShapeReadings())
     * @param {ColorFile} colorFile
     * @param {ColorMap} colorMap
     * @returns {undefined}
     */
    applyColorMap(colorFile, colorMap) {
        // - Multicolored shapes on the map drew their own parts and brought lines and nodes forward, which every new coloring undoes first
        this.#clearShapes();
        // - A file with show/hide boxes leaves the objects of the rows unchecked in this column's legend gray, or for a nested column hands
        //   them to the next checked zone around them
        if (this.#showHideFiles.has(colorFile)) {
            OutageResilienceColorModal.#hideRows(colorMap, this.#getHiddenRows(colorFile, colorMap));
        }
        super.applyColorMap(colorFile, colorMap);
        // - The tabs of a map keep the column of a tab's file colored last, and a column of any other file leaves it as it is
        if (this.#view !== null && this.#view.tabs.some(tab => tab.file === colorFile.getFilename())) {
            this.#viewColumn = colorMap.getColumnIndex();
        }
        if (colorMap instanceof MulticoloredShapesColorMap) {
            this.#bindShapeReadings(colorFile, colorMap);
        }
    }

    /**
     * - Multicolored shapes draw each name's parts and bring what they color forward (#paintShapes()), and every other column paints as
     *   ColorModal paints it
     *  - A restoration column paints as ColorModal paints it and then draws the names of its values of several colors as multicolored shapes,
     *    when it has any. The shapes drawn before come off first, since a hidden row's names lose theirs (#repaintHiddenRows())
     * @param {ColorMap} colorMap
     * @returns {undefined}
     */
    paintColorMap(colorMap) {
        if (colorMap instanceof MulticoloredShapesColorMap) {
            this.#paintShapes(colorMap);
        } else if (colorMap instanceof RestorationColorMap) {
            this.#clearShapes();
            super.paintColorMap(colorMap);
            if (colorMap.getParts().size > 0) {
                this.#paintShapes(colorMap);
            }
        } else {
            super.paintColorMap(colorMap);
        }
    }

    /**
     * - Paint the nodes and lines that an undo, a redo or Add new objects drew while a column colors the map, so that each looks as the
     *   coloring left it
     *  - A plain column paints them as ColorModal paints them
     *  - A column of this modal's kinds gives each what applyColorMap() gave it, its color and its hover box, gray when its legend row is
     *    unchecked, since the column's colors already leave that row gray (#hideRows()). A column with multicolored shapes draws their parts
     *    and puts every shape in its place in the drawing order again (#paintShapes()), and a multicolored shapes column gives each object
     *    its hover box with the legend's title (#bindShapeReadings())
     *  - On a map with tabs, a drawn object that the shown tab hides is hidden again (#hidePath())
     * @param {Array} observables - Feature instances that have just been drawn
     * @returns {undefined}
     */
    applySelectedColoring(observables) {
        const selected = this.getSelectedColoring();
        const colorFile = selected.filename === null ? undefined : this.getColorFiles()[selected.filename];
        const colorMap = colorFile === undefined ? undefined : colorFile.getColorMaps()[selected.columnIndex];
        if (this.isRemoved() || !OutageResilienceColorModal.#isOwnKind(colorMap)) {
            super.applySelectedColoring(observables);
        } else {
            const nodeMarkers = ColorModal.paintFeatures(observables, this.#controller.observableGraph, colorMap);
            if (colorMap instanceof MulticoloredShapesColorMap || (colorMap instanceof RestorationColorMap && colorMap.getParts().size > 0)) {
                this.#paintShapes(colorMap);
            }
            if (colorMap instanceof MulticoloredShapesColorMap) {
                this.#bindShapeReadings(colorFile, colorMap);
            }
            // - A node that joined a cluster was drawn in the cluster's icon before it was painted
            if (nodeMarkers.length > 0) {
                LeafletLayer.clusterControl?.refreshIcons(nodeMarkers);
            }
        }
        if (this.#view === null || this.isRemoved()) {
            return;
        }
        const hidden = new Set(this.#view.tabs[this.#view.shown].hide);
        for (const observable of observables) {
            if (observable.hasProperty('name') && hidden.has(String(observable.getProperty('name')))) {
                observable.getObservers().filter(observer => observer instanceof LeafletLayer).forEach(ll => this.#hidePath(Object.values(ll.getLayer()._layers)[0]));
            }
        }
    }

    /**
     * - Multicolored shapes' parts and draw order go first, then every node and line gets its color from before any coloring
     * @returns {undefined}
     */
    resetColors() {
        this.#clearShapes();
        super.resetColors();
    }

    /**
     * - Show the legend of a column of a coloring file, titled with the column's entry in the file's "columnLabels", else with the file's
     *   label, else with the column's name
     *  - A file whose entry has "useShowHide" true shows a table with a show/hide box on each row (#displayShowHideLegend())
     *  - A column of this modal's kinds shows its own legend, and a plain column shows ColorModal's legend with the title alone
     *  - A legend with no row shows the column's entry in the file's "emptyLegends" under its title, when the file has one
     *    (#showEmptySentence())
     * @param {ColorFile} colorFile
     * @param {ColorMap} colorMap
     * @returns {undefined}
     */
    showLegend(colorFile, colorMap) {
        const title = this.#fileTitle(colorFile, colorMap) ?? colorMap.getColumnName();
        if (this.#showHideFiles.has(colorFile)) {
            this.#displayShowHideLegend(colorFile, colorMap, title);
        } else if (OutageResilienceColorModal.#isOwnKind(colorMap)) {
            colorMap.displayLegend(title);
        } else {
            // - ColorMap.displayLegend() titles the legend with two rows, the text it is given and the column's name, so the second row goes
            colorMap.displayLegend(title);
            const head = document.querySelector('#legendInsert > .proptablediv > .prop-table > .propthead');
            head.rows[1].remove();
        }
        this.#showEmptySentence(colorFile, colorMap);
    }

    // *********************
    // ** Private methods **
    // *********************

    /**
     * - The legend's title that a coloring file's entry sets for a column, the column's text in its "columnLabels", else its "label"
     * @param {ColorFile} colorFile
     * @param {ColorMap} colorMap - one of the file's columns
     * @returns {(string|null)} the title, or null when the entry sets none, so that the column's name titles the legend
     */
    #fileTitle(colorFile, colorMap) {
        const columnLabels = this.#columnLabels.get(colorFile);
        if (columnLabels !== undefined && columnLabels.has(colorMap.getColumnName())) {
            return columnLabels.get(colorMap.getColumnName());
        }
        return this.#labels.has(colorFile) ? this.#labels.get(colorFile) : null;
    }

    /**
     * - Give every node and line that a multicolored shapes column draws a hover box, its name, " · ", the legend's title, " = " and the labels
     *   of its parts joined with " / ", each label once in the parts' order, as "l_3030_3035 · New equipment = Recloser / Vegetation trimming"
     *  - The box is ColorModal's kind, of the class resultReading, so that the next coloring and "Reset colors" take it off as they take off
     *    ColorModal's boxes
     *  - A name the map does not have is passed over, since #paintShapes() has logged it
     * @param {ColorFile} colorFile
     * @param {MulticoloredShapesColorMap} colorMap
     * @returns {undefined}
     */
    #bindShapeReadings(colorFile, colorMap) {
        const graph = this.#controller.observableGraph;
        const title = this.#fileTitle(colorFile, colorMap) ?? colorMap.getColumnName();
        for (const name of colorMap.getParts().keys()) {
            let layers;
            try {
                layers = graph.getObservable(graph.getKeyForComponent(name)).getObservers().filter(observer => observer instanceof LeafletLayer);
            } catch (e) {
                continue;
            }
            for (const ll of layers) {
                const path = Object.values(ll.getLayer()._layers)[0];
                const reading = document.createElement('span');
                reading.textContent = name + ' · ' + title + ' = ' + colorMap.getPartLabels(name).join(' / ');
                if (path.getTooltip()?.options.className === 'resultReading') path.unbindTooltip();
                path.bindTooltip(reading, {className: 'resultReading', sticky: true});
            }
        }
    }

    /**
     * - Put the column's sentence in the file's "emptyLegends" in the legend on the map when the legend has no row, in place of the legend's
     *   empty rows, as one row with the sentence and no color box. A legend with a row, a column on a number scale, which has no rows by its
     *   nature, and a column the file's "emptyLegends" does not name keep their legend as it is
     *  - Every legend, of every kind, with and without show/hide boxes, holds its rows in the first row of its body, above its Close button,
     *    so the sentence takes that row's place
     * @param {ColorFile} colorFile
     * @param {ColorMap} colorMap - the column whose legend is on the map
     * @returns {undefined}
     */
    #showEmptySentence(colorFile, colorMap) {
        const sentences = this.#emptyLegends.get(colorFile);
        const legendRows = OutageResilienceColorModal.#legendRowsOf(colorMap);
        if (sentences === undefined || !sentences.has(colorMap.getColumnName()) || legendRows === null || legendRows.length > 0) {
            return;
        }
        const sentence = document.createElement('div');
        sentence.classList.add('emptylegendsentence');
        sentence.textContent = sentences.get(colorMap.getColumnName());
        const body = document.querySelector('#legendInsert > .proptablediv > .prop-table > .proptbody');
        body.rows[0].querySelector('.propdiv').replaceChildren(sentence);
    }

    /**
     * - Make a NestedColorFile for an entry with "useNestedColoring" true, a MulticoloredShapesColorFile for one with "useMulticoloredShapes"
     *   true, a RestorationColorFile for one with "useRestorationColoring" true, and a ColorFile otherwise
     *  - A nested file's zones keep the colors that the nested files listed before it gave them (#sharedZoneColors())
     *  - A restoration file gets the entries of every restoration file of the map, its own included, so that a value takes one color in all
     *    of them (#restorationEntries())
     *  - Each option must be true or false, and a file can't have two of them true. Otherwise the file gets an error and is never colored
     * @param {string} filename - the file's name in the attachments' coloringFiles
     * @param {Object} entry - the file's entry there, its CSV text in csv and its options
     * @param {Object} made - the files made before this one as the attachments are read, by name, in the order the attachments list them
     * @returns {ColorFile}
     */
    #makeKindColorFile(filename, entry, made) {
        // - "useNestedColoring" is optional and read like "colorOnLoadColumnIndex": true colors every column of the file by nested zones,
        //   false or a missing key colors it as always, and anything else is an error
        // - "useMulticoloredShapes" is read the same way. True colors the map by the file's rows, each a color for one part of a name
        //   (MulticoloredShapesColorMap)
        // - "useRestorationColoring" is read the same way. True colors each column by its values and the values of the columns of that name in
        //   the map's other restoration files, with the special values of all of them (RestorationColorMap)
        const notBoolean = OutageResilienceColorModal.#coloringKeys.find(key => entry.hasOwnProperty(key) && typeof entry[key] !== 'boolean');
        const ways = OutageResilienceColorModal.#coloringKeys.filter(key => entry[key] === true).map(key => `"${key}"`);
        let error = null;
        if (notBoolean !== undefined) {
            error = `The coloring file "${filename}" has "${notBoolean}": ${JSON.stringify(entry[notBoolean])}, but it must be true or false.`;
        } else if (ways.length > 1) {
            const named = ways.length === 2 ? `both ${ways.join(' and ')}` : `all of ${ways.slice(0, -1).join(', ')} and ${ways[ways.length - 1]}`;
            error = `The coloring file "${filename}" has ${named} true, but a file is colored one way.`;
        }
        if (error !== null) {
            const colorFile = new ColorFile(filename);
            colorFile.setError(error);
            return colorFile;
        }
        if (entry.useNestedColoring === true) {
            return new NestedColorFile(filename, this.#getMapLayout(), OutageResilienceColorModal.#sharedZoneColors(made));
        }
        if (entry.useMulticoloredShapes === true) {
            return new MulticoloredShapesColorFile(filename, this.#getMapLayout());
        }
        if (entry.useRestorationColoring === true) {
            return new RestorationColorFile(filename, this.#restorationEntries());
        }
        return super.makeColorFile(filename, entry, made);
    }

    /**
     * - The entry of every coloring file whose entry has "useRestorationColoring" true, by name, whose CSV texts and special values the
     *   restoration files read together
     * @returns {Object} {<filename>: <entry>, ...}
     */
    #restorationEntries() {
        const attachments = this.#controller.observableGraph.getObservable('omd').getProperty('attachments', 'meta');
        return Object.fromEntries(Object.entries(attachments.coloringFiles).filter(([filename, entry]) => entry.useRestorationColoring === true));
    }

    /**
     * - The file's box in the menu's Show/hide boxes in legend column. Checking it sets "useShowHide" true on the file's entry and unchecking
     *   it deletes the key, as the box before it sets and deletes "colorOnLoadColumnIndex"
     *  - The files are read again, as when a CSV is added, so that the file's errors and the boxes of its legends follow the key
     *  - A column of the file that is the coloring on the map is colored again, so that its legend gains or loses its boxes at once. One with
     *    an error leaves the map as it is, with its error on the loading line
     * @param {ColorFile} colorFile
     * @returns {HTMLInputElement}
     */
    #makeShowHideBox(colorFile) {
        const attachments = this.#controller.observableGraph.getObservable('omd').getProperty('attachments', 'meta');
        const showHideCheckbox = document.createElement('input');
        showHideCheckbox.type = 'checkbox';
        showHideCheckbox.name = 'useShowHide';
        showHideCheckbox.checked = attachments.coloringFiles[colorFile.getFilename()].useShowHide === true;
        showHideCheckbox.addEventListener('change', () => {
            const filename = colorFile.getFilename();
            if (showHideCheckbox.checked) {
                attachments.coloringFiles[filename].useShowHide = true;
            } else {
                delete attachments.coloringFiles[filename].useShowHide;
            }
            this.createColorFilesFromAttachments();
            this.refreshContent();
            const madeAgain = this.getColorFiles()[filename];
            const selected = this.getSelectedColoring();
            const colorMap = selected.filename === filename ? madeAgain.getColorMaps()[selected.columnIndex] : undefined;
            if (colorMap instanceof ColorMap && madeAgain.getError() === null && colorMap.getError() === null) {
                this.colorWith(madeAgain, colorMap);
            }
        });
        return showHideCheckbox;
    }

    /**
     * - Show the legend of a column of a file whose entry has "useShowHide" true. It is a table with the headings Show/hide, Color and Value
     *   and one row per legend row of the column (#legendRowsOf()), each with a box, its color and its value
     *  - A box starts checked unless its row was unchecked before in this file's and column's legend while the page has been open
     *  - Unchecking a box hides its row and checking it shows the row again, and the map is painted again when the column is the coloring on
     *    the map (#repaintHiddenRows()). The boxes' states are kept for the next time the column colors the map
     *  - A click on a box must not drag the legend (L.Draggable listens for mousedown on the whole legend), so the boxes stop mousedown from
     *    reaching it
     * @param {ColorFile} colorFile
     * @param {ColorMap} colorMap
     * @param {string} title - the legend's title
     * @returns {undefined}
     */
    #displayShowHideLegend(colorFile, colorMap, title) {
        const hidden = this.#getHiddenRows(colorFile, colorMap);
        const propTable = new PropTable();
        // - A column of this modal's kinds gives its legends the class that styles their title (getLegendClass())
        if (OutageResilienceColorModal.#isOwnKind(colorMap)) {
            propTable.div.classList.add(colorMap.getLegendClass());
        }
        propTable.insertTHeadRow({elements: [title]});
        const table = document.createElement('table');
        table.classList.add('showhidelegend');
        const headRow = table.createTHead().insertRow();
        for (const heading of ['Show/hide', 'Color', 'Value']) {
            const th = document.createElement('th');
            th.textContent = heading;
            headRow.append(th);
        }
        const body = table.createTBody();
        for (const legendRow of OutageResilienceColorModal.#legendRowsOf(colorMap)) {
            const row = body.insertRow();
            const checkbox = document.createElement('input');
            checkbox.type = 'checkbox';
            checkbox.checked = !hidden.has(legendRow.key);
            L.DomEvent.on(checkbox, 'mousedown touchstart', L.DomEvent.stopPropagation);
            checkbox.addEventListener('change', () => {
                if (checkbox.checked) {
                    hidden.delete(legendRow.key);
                } else {
                    hidden.add(legendRow.key);
                }
                this.#repaintHiddenRows(colorFile, colorMap);
            });
            row.insertCell().append(checkbox);
            const colorBox = document.createElement('div');
            colorBox.classList.add('legendcolorbox');
            // - The row's colors come from the coloring file at run time, so they are set on the box itself, a row of several colors side by side
            RestorationColorMap.paintColorBox(colorBox, legendRow.hasOwnProperty('colors') ? legendRow.colors : [legendRow.color]);
            row.insertCell().append(colorBox);
            row.insertCell().textContent = legendRow.value;
        }
        propTable.insertTBodyRow({elements: [table]});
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
     * - Paint the map again after a show/hide box in a legend changed, when that file and column are the coloring on the map
     * @param {ColorFile} colorFile
     * @param {ColorMap} colorMap
     * @returns {undefined}
     */
    #repaintHiddenRows(colorFile, colorMap) {
        const selected = this.getSelectedColoring();
        if (selected.filename !== colorFile.getFilename() || selected.columnIndex !== colorMap.getColumnIndex()) {
            return;
        }
        OutageResilienceColorModal.#hideRows(colorMap, this.#getHiddenRows(colorFile, colorMap));
        this.paintColorMap(colorMap);
        // - Force refresh the map so that the lines change color
        LeafletLayer.map.setZoom(LeafletLayer.map.getZoom());
    }

    /**
     * - The keys of the rows unchecked in the show/hide legend of one column of one file (an empty Set until a box is unchecked)
     *  - Kept by filename and column index rather than on the ColorMap, because the ColorFiles are made again whenever the files are read again
     * @param {ColorFile} colorFile
     * @param {ColorMap} colorMap
     * @returns {Set}
     */
    #getHiddenRows(colorFile, colorMap) {
        const key = `${colorFile.getFilename()}\u0000${colorMap.getColumnIndex()}`;
        if (!this.#hiddenRows.hasOwnProperty(key)) {
            this.#hiddenRows[key] = new Set();
        }
        return this.#hiddenRows[key];
    }

    /**
     * - Where the circuit's objects are, for nested coloring: it needs node coordinates and line ends only when a column has more zones than
     *   colors, to keep a reused color away from the zones beside and above a zone (NestedColorMap.generateColorsFromValues())
     *  - Both are looked up on demand, so a file that doesn't need them costs nothing
     * @returns {Object} {coordinatesOf: function(name) -> [<lon>, <lat>] or null, lineEnds: function() -> [[<from name>, <to name>], ...]}
     */
    #getMapLayout() {
        const graph = this.#controller.observableGraph;
        let lines = null;
        return {
            // - The coordinates of the node a CSV name points to, the same lookup ColorModal.paintColorMap() uses, or null when it points to no node
            coordinatesOf: (name) => {
                try {
                    const observable = graph.getObservable(graph.getKeyForComponent(name));
                    return observable.isNode() ? observable.getCoordinates() : null;
                } catch (e) {
                    return null;
                }
            },
            // - Whether a CSV name points to a node or line the map draws, by the same lookup ColorModal.paintColorMap() uses
            has: (name) => {
                try {
                    return graph.getObservable(graph.getKeyForComponent(name)).getObservers().some(observer => observer instanceof LeafletLayer);
                } catch (e) {
                    return false;
                }
            },
            // - The two ends of every line by name (its "from" and "to" properties), parent-child lines included; a line without both is skipped
            lineEnds: () => {
                if (lines === null) {
                    lines = [];
                    for (const observable of graph.getObservables()) {
                        if (observable.isLine() && observable.hasProperty('from') && observable.hasProperty('to')) {
                            lines.push([observable.getProperty('from').toString(), observable.getProperty('to').toString()]);
                        }
                    }
                }
                return lines;
            }
        };
    }

    /**
     * - The map's tabs, when the page that holds the map names them in window.gMapView before the map's scripts, or null for a map without tabs, as
     *   on every other page and in the circuit editor
     *  - window.gMapView holds tabs, a list of each tab's file and hide list, and shown. Each tab colors the map with its coloring file, colored on load at the file's
     *    "colorOnLoadColumnIndex", and hides the names in its hide list (an Existing circuit tab hides what an Upgraded circuit tab adds). shown is the index of the tab
     *    shown first. It may also hold column, the name of the column the map colors on load in place of the file's "colorOnLoadColumnIndex"
     *  - entryNames is an object from file names to objects from column names to the text of the column's entry in the "Result overlay" list,
     *    text that is not blank (resultOverlayText()). It may be empty
     *  - The page switches the tabs with gMapView.showTab(<tab index>), which keeps the zoom, the position and the column of a tab's file
     *    colored last, the column with gMapView.showColumn(<column name>), and flies the map to the objects of some names with
     *    gMapView.zoomTo(<names>)
     *  - onPick is the function the page puts on the view after it writes the map's frame. The map calls it with the tab's index and the
     *    column's name when its own controls show a view of its tabs that the page did not ask for (colorWith())
     *  - A view shaped any other way is an error, since only a page's own code writes it
     * @returns {(Object|null)}
     */
    #readView() {
        if (!window.hasOwnProperty('gMapView')) {
            return null;
        }
        const view = window.gMapView;
        const isObject = (value) => value !== null && typeof value === 'object' && !Array.isArray(value);
        const valid = isObject(view) && Array.isArray(view.tabs) && view.tabs.length > 0 && view.tabs.every(tab => tab !== null &&
            typeof tab === 'object' && typeof tab.file === 'string' && Array.isArray(tab.hide) && tab.hide.every(name => typeof name === 'string')) &&
            Number.isInteger(view.shown) && view.shown >= 0 && view.shown < view.tabs.length && (view.column === undefined || typeof view.column === 'string') &&
            isObject(view.entryNames) && Object.values(view.entryNames).every(names => isObject(names) &&
            Object.values(names).every(text => typeof text === 'string' && text.trim() !== ''));
        if (!valid) {
            throw TypeError(`The map's tabs (window.gMapView) must be an object with tabs, a list of each tab's file and hide list, shown, the index of the tab shown, entryNames, an object from file names to objects from column names to text that is not blank, and optionally column, the name of a column, but they are ${JSON.stringify(view)}.`);
        }
        return view;
    }

    /**
     * - Show what another tab hid and hide the names of the shown tab. A hidden node or line is transparent and takes no clicks, and its own
     *   opacity and interactivity come back when it is shown again
     *  - A name the map does not have is an error on the loading line
     * @returns {undefined}
     */
    #hideTabNames() {
        const graph = this.#controller.observableGraph;
        for (const path of this.#hiddenPaths || []) {
            path.options.interactive = path.options.tabHidden.interactive;
            path.setStyle({opacity: path.options.tabHidden.opacity, fillOpacity: path.options.tabHidden.fillOpacity});
            delete path.options.tabHidden;
        }
        this.#hiddenPaths = [];
        const missing = [];
        for (const name of this.#view.tabs[this.#view.shown].hide) {
            let layers = [];
            try {
                layers = graph.getObservable(graph.getKeyForComponent(name)).getObservers().filter(observer => observer instanceof LeafletLayer);
            } catch (e) {
                // - Not on the map, which the check below reports
            }
            if (layers.length === 0) {
                missing.push(name);
            }
            for (const ll of layers) {
                this.#hidePath(Object.values(ll.getLayer()._layers)[0]);
            }
        }
        if (missing.length > 0) {
            this.showError(`The map's tab ${this.#view.shown + 1} hides ${missing.map(name => `"${name}"`).join(', ')}, which the map does not have.`);
        }
    }

    /**
     * - Hide one node or line for the shown tab. It turns transparent and takes no clicks, and it keeps its own opacity and interactivity,
     *   which #hideTabNames() gives it back when another tab shows it
     * @param {Object} path - the node's or line's Leaflet path
     * @returns {undefined}
     */
    #hidePath(path) {
        path.options.tabHidden = {opacity: path.options.opacity, fillOpacity: path.options.fillOpacity, interactive: path.options.interactive};
        path.options.interactive = false;
        path.setStyle({opacity: 0, fillOpacity: 0});
        this.#hiddenPaths.push(path);
    }

    /**
     * - Switch the map to one of its tabs. The tab's hide list takes effect, the other tab's legend closes and the tab's file colors the map at
     *   the column of a tab's file colored last, so that an outage chosen in the menu stays chosen, or at its "colorOnLoadColumnIndex". A file
     *   or column that could not be turned into colors leaves the map uncolored and without a legend, with its error on the loading line. The
     *   zoom and the position stay as they are, since the map is not drawn again, and gMapView.onPick() is not called
     * @param {number} index - the tab's index in gMapView.tabs
     * @returns {undefined}
     */
    #showTab(index) {
        if (!Number.isInteger(index) || index < 0 || index >= this.#view.tabs.length) {
            throw RangeError(`The map's tabs are numbered from 0 to ${this.#view.tabs.length - 1}, so ${JSON.stringify(index)} is none of them.`);
        }
        this.#view.shown = index;
        this.#hideTabNames();
        // - The legend on the map is the other tab's, so it closes, and the tab's own coloring shows its own legend
        document.getElementById('legendInsert').replaceChildren();
        const filename = this.#view.tabs[index].file;
        const colorFile = this.getColorFiles()[filename];
        let colorMap = null;
        let error = `The map's tab ${index + 1} colors the map with "${filename}", which the map does not have.`;
        if (colorFile !== undefined) {
            const attachments = this.#controller.observableGraph.getObservable('omd').getProperty('attachments', 'meta');
            const colorMaps = colorFile.getColorMaps();
            colorMap = colorMaps[this.#viewColumn] || colorMaps[attachments.coloringFiles[filename].colorOnLoadColumnIndex] || Object.values(colorMaps)[0] || null;
            error = colorFile.getError() !== null ? colorFile.getError() : (colorMap === null ? `The coloring file "${filename}" has no column to color by.` : colorMap.getError());
        }
        if (error !== null) {
            this.resetColors();
            this.showError(error);
            return;
        }
        // - The page asked for the tab, so it is not told of it again (colorWith())
        super.colorWith(colorFile, colorMap);
    }

    /**
     * - Color the map with the shown tab's column of a name, which the tab keeps on a switch to another tab as it keeps a column chosen in the
     *   menu. A tab whose file has no column of that name leaves the map uncolored, with no legend and the error on the loading line
     * @param {string} name - the column's name, the same in every tab's file
     * @returns {undefined}
     */
    #showColumn(name) {
        if (typeof name !== 'string') {
            throw TypeError('The "name" argument must be typeof string.');
        }
        this.#view.column = name;
        const filename = this.#view.tabs[this.#view.shown].file;
        const colorFile = this.getColorFiles()[filename];
        const colorMap = colorFile === undefined ? undefined : Object.values(colorFile.getColorMaps()).find(cm => cm.getColumnName() === name);
        if (colorMap === undefined) {
            this.resetColors();
            document.getElementById('legendInsert').replaceChildren();
            this.showError(`The map's tab ${this.#view.shown + 1} colors the map with "${filename}", which has no column "${name}".`);
            return;
        }
        this.#viewColumn = colorMap.getColumnIndex();
        this.#showTab(this.#view.shown);
    }

    /**
     * - Fly the map to the objects of some names, as the map's own Zoom button flies (zoom() in featureEditModal.js), over 0.3 s, and open no
     *   popup. One object flies to zoom 19, the closest zoom that keeps the map, centered on it, a node at its place and a line at the middle
     *   of its two ends. Several fly to fit them all, at zoom 19 at the closest. A bus at an end of a line among the names is a part of that
     *   line and not an object of its own, so a line with its two buses is one object
     *  - A name the map does not have, or one of an object that is neither a node nor a line, is an error
     * @param {Array} names - the names of the objects, at least one
     * @returns {undefined}
     */
    #zoomTo(names) {
        if (!Array.isArray(names) || names.length === 0 || !names.every(name => typeof name === 'string')) {
            throw TypeError('The "names" argument must be an array of at least one name, each typeof string.');
        }
        const graph = this.#controller.observableGraph;
        const observables = names.map(name => {
            let observable;
            try {
                observable = graph.getObservable(graph.getKeyForComponent(name));
            } catch (e) {
                throw Error(`The map has no object named "${name}" to zoom to.`);
            }
            if (!observable.isNode() && !observable.isLine()) {
                throw Error(`The map can zoom to nodes and lines, and "${name}" is neither.`);
            }
            return observable;
        });
        // - The buses at the ends of the lines among the names
        const ends = new Set(observables.filter(ob => ob.isLine()).flatMap(ob => [ob.getProperty('from').toString(), ob.getProperty('to').toString()]));
        const objects = observables.filter((ob, i) => ob.isLine() || !ends.has(names[i]));
        if (objects.length === 1) {
            const [lon, lat] = objects[0].isNode() ? objects[0].getCoordinates() : objects[0].getCoordinates().reduce((sum, [x, y]) => [sum[0] + x / 2, sum[1] + y / 2], [0, 0]);
            LeafletLayer.map.flyTo([lat, lon], 19, {duration: .3});
            return;
        }
        const points = objects.flatMap(ob => ob.isNode() ? [ob.getCoordinates()] : ob.getCoordinates());
        const lons = points.map(point => point[0]);
        const lats = points.map(point => point[1]);
        LeafletLayer.map.flyToBounds([[Math.min(...lats), Math.min(...lons)], [Math.max(...lats), Math.max(...lons)]], {maxZoom: 19, duration: .3});
    }

    /**
     * - Draw multicolored shapes. Every node or line they name draws its parts (MulticoloredShapesColorMap.drawNode() and drawLine()), and the
     *   lines and nodes are brought forward so that colored lines lie over the other lines and every line under every node, in the order colored
     *   lines, uncolored nodes and colored nodes, each in the map's own order. #clearShapes() undoes both
     *  - A multicolored shapes file's names were checked against the map when the file loaded. One the map no longer has, or a restoration
     *    column's name the map lacks, is logged, as ColorModal.paintColorMap() does
     * @param {(MulticoloredShapesColorMap|RestorationColorMap)} colorMap - a column with getParts()
     * @returns {undefined}
     */
    #paintShapes(colorMap) {
        const graph = this.#controller.observableGraph;
        const colored = new Set();
        const lines = [];
        const nodes = [];
        const notFound = [];
        for (const [name, parts] of colorMap.getParts()) {
            try {
                const observable = graph.getObservable(graph.getKeyForComponent(name));
                observable.getObservers().filter(observer => observer instanceof LeafletLayer).forEach(ll => {
                    const path = Object.values(ll.getLayer()._layers)[0];
                    path.options.multicoloredParts = parts;
                    path._updatePath = observable.isNode() ? MulticoloredShapesColorMap.drawNode : MulticoloredShapesColorMap.drawLine;
                    (observable.isNode() ? nodes : lines).push(path);
                    colored.add(path);
                    path.redraw();
                });
            } catch (e) {
                notFound.push(name);
            }
        }
        if (notFound.length > 0) {
            console.log(`The following names in the CSV did not match any visible object in the circuit: ${notFound}.`);
        }
        lines.forEach(path => path.bringToFront());
        LeafletLayer.nodeLayers.eachLayer(layer => layer.eachLayer(path => {
            if (!colored.has(path)) {
                path.bringToFront();
            }
        }));
        nodes.forEach(path => path.bringToFront());
        this.#reordered = true;
        this.#shapes = {colorMap: colorMap, paths: [...colored]};
    }

    /**
     * - Take multicolored shapes off the map. Their nodes and lines draw as the viewer draws them again, and the three layer groups are added again
     *   in their order, which restores the viewer's order of lines and nodes. Nothing happens when no shapes were ever drawn
     * @returns {undefined}
     */
    #clearShapes() {
        if (this.#shapes !== null) {
            for (const path of this.#shapes.paths) {
                delete path._updatePath;
                delete path.options.multicoloredParts;
                path.redraw();
            }
            this.#shapes = null;
        }
        if (this.#reordered) {
            for (const group of [LeafletLayer.parentChildLineLayers, LeafletLayer.lineLayers, LeafletLayer.nodeLayers]) {
                LeafletLayer.map.removeLayer(group);
                LeafletLayer.map.addLayer(group);
            }
            this.#reordered = false;
        }
    }

    /**
     * @param {ColorMap} colorMap
     * @returns {boolean} whether the column is of one of this modal's kinds, which have their own legend, legend rows and hideRows(), rather
     *  than a plain column of ColorModal's
     */
    static #isOwnKind(colorMap) {
        return colorMap instanceof NestedColorMap || colorMap instanceof MulticoloredShapesColorMap || colorMap instanceof RestorationColorMap;
    }

    /**
     * - The rows of a column's legend from the top, each with the color of its box, the text of its Value cell and the key that hides it
     *   (#hideRows()), for the legend with show/hide boxes, and for a restoration column the colors of its box too (colors), several for a
     *   special value of several colors. A column of this modal's kinds gives its own (getLegendRows())
     *  - A plain column of 20 or fewer distinct values has a row per value, in the order its bar of colors shows them from the top, the last of
     *    the sorted values first. The values are sorted and colored as ColorMap.generateColorsFromValues() and displayLegend() sort and color
     *    them
     *  - A plain column of more than 20 distinct values is colored on a number scale, whose legend has no rows
     * @param {ColorMap} colorMap
     * @returns {(Array|null)} [{key, color, value}, ...], or null for a plain column on a number scale
     */
    static #legendRowsOf(colorMap) {
        if (OutageResilienceColorModal.#isOwnKind(colorMap)) {
            return colorMap.getLegendRows();
        }
        const values = Object.values(colorMap.getNameToValue()).map(obj => obj.value.toString());
        const uniqueValues = [...new Set(values)];
        uniqueValues.sort((a, b) => a.localeCompare(b, 'en', {numeric: true}));
        if (uniqueValues.length > 20) {
            return null;
        }
        return uniqueValues.map((value, i) => ({key: value, color: ColorMap.tab20Colors[i], value: value})).reverse();
    }

    /**
     * - Hide the rows of a column's legend whose keys are in hidden. A column of this modal's kinds hides them itself (hideRows()), and a
     *   plain column gives every object the color of its value, or no color (null, painted gray) when its value's row is hidden
     * @param {ColorMap} colorMap
     * @param {Set} hidden - the keys of the hidden legend rows (#legendRowsOf()), for a plain column the values as text
     * @returns {undefined}
     */
    static #hideRows(colorMap, hidden) {
        if (OutageResilienceColorModal.#isOwnKind(colorMap)) {
            colorMap.hideRows(hidden);
            return;
        }
        if (!(hidden instanceof Set)) {
            throw TypeError('The "hidden" argument must be instanceof Set.');
        }
        const colors = new Map(OutageResilienceColorModal.#legendRowsOf(colorMap).map(row => [row.key, row.color]));
        for (const obj of Object.values(colorMap.getNameToValue())) {
            const value = obj.value.toString();
            obj.color = hidden.has(value) ? null : chroma(colors.get(value));
        }
    }

    /**
     * - The colors that the nested files made before a file gave their zones, so that each zone name has one color on the whole map
     *  - The first file and column to color a zone gives it its color, and a file or column with an error gives none
     * @param {Object} made - the files made before it, by name, in the order the attachments list them
     * @returns {Map} zone -> hex color
     */
    static #sharedZoneColors(made) {
        const colors = new Map();
        for (const colorFile of Object.values(made)) {
            if (!(colorFile instanceof NestedColorFile) || colorFile.getError() !== null) {
                continue;
            }
            for (const colorMap of Object.values(colorFile.getColorMaps())) {
                if (colorMap.getError() !== null) {
                    continue;
                }
                for (const [zone, color] of colorMap.getZoneColors()) {
                    if (!colors.has(zone)) {
                        colors.set(zone, color);
                    }
                }
            }
        }
        return colors;
    }
}

/**
 * - A coloring file whose entry has "useNestedColoring" true. Every column is a NestedColorMap, read as text, and each zone keeps the color
 *   that an earlier column of the file, or a nested file listed before it, gave it
 */
class NestedColorFile extends ColorFile {

    #colorMaps;     // - The file's NestedColorMaps by column index
    #layout;        // - The map layout nested coloring needs past the palette (OutageResilienceColorModal's #getMapLayout())
    #sharedColors;  // - Map of zone -> hex color from the nested files listed before this one

    /**
     * @param {string} filename - the filename of the CSV
     * @param {Object} layout - the map layout, coordinatesOf(name) and lineEnds()
     * @param {Map} sharedColors - zone -> the hex color that the nested files listed before this one gave it
     */
    constructor(filename, layout, sharedColors) {
        super(filename);
        if (!(sharedColors instanceof Map)) {
            throw TypeError('The "sharedColors" argument must be instanceof Map.');
        }
        this.#colorMaps = {};
        this.#layout = layout;
        this.#sharedColors = sharedColors;
    }

    /**
     * - Read every column's zone paths and give every zone its color
     *  - Each column keeps the colors that the earlier columns and the nested files listed before this one gave its zones
     *  - A column whose zones can't be colored fails alone (ColorMap.getError()), and the file's other columns stay usable
     * @param {string} text - the text content of the CSV as a string
     * @returns {undefined}
     */
    createColorMaps(text) {
        if (typeof text !== 'string') {
            throw TypeError('The "text" argument must be typeof string.');
        }
        // - A nested file keeps its cells as text: a zone path is a list of names, and Papa Parse's dynamic typing would turn a name like "007"
        //   into the number 7
        const results = Papa.parse(text, {dynamicTyping: false});
        const headerRow = results.data[0];
        // - i = 1 because the first column contains names, not zone paths
        for (let i = 1; i < headerRow.length; i++) {
            this.#colorMaps[i] = new NestedColorMap(headerRow[i].toString(), i);
        }
        for (let i = 1; i < results.data.length; i++) {
            const row = results.data[i];
            for (let j = 1; j < row.length; j++) {
                // - In a nested file one name can't have two zone paths: the map has one color for it
                const earlier = this.#colorMaps[j].getNameToValue()[row[0].toString()];
                if (earlier !== undefined && earlier.value !== row[j]) {
                    throw Error(`The name "${row[0]}" has two rows with different zones in the column "${this.#colorMaps[j].getColumnName()}" ("${earlier.value}" and "${row[j]}").`);
                }
                this.#colorMaps[j].mapNameToValue(row[0].toString(), {color: null, value: row[j]});
            }
        }
        const shared = new Map(this.#sharedColors);
        Object.values(this.#colorMaps).forEach(cm => {
            try {
                cm.generateColorsFromValues(this.#layout, shared);
                for (const [zone, color] of cm.getZoneColors()) {
                    if (!shared.has(zone)) {
                        shared.set(zone, color);
                    }
                }
            } catch (e) {
                cm.setError(e.message);
            }
        });
    }

    /**
     * @returns {Object} the file's NestedColorMaps by column index
     */
    getColorMaps() {
        return this.#colorMaps;
    }
}

/**
 * - A coloring file whose entry has "useMulticoloredShapes" true. Its rows are one MulticoloredShapesColorMap, read as text
 */
class MulticoloredShapesColorFile extends ColorFile {

    #colorMaps;     // - The file's one MulticoloredShapesColorMap, at column index 1
    #layout;        // - The map layout, whose has(name) says whether the map draws a name

    /**
     * @param {string} filename - the filename of the CSV
     * @param {Object} layout - the map layout, with has(name)
     */
    constructor(filename, layout) {
        super(filename);
        this.#colorMaps = {};
        this.#layout = layout;
    }

    /**
     * - A multicolored shapes file is one coloring, read as text, with the columns name, color and label. Its rows' errors are the
     *   coloring's, so the file still lists it with its error, and a row the parser cannot read is the file's
     * @param {string} text - the text content of the CSV as a string
     * @returns {undefined}
     */
    createColorMaps(text) {
        if (typeof text !== 'string') {
            throw TypeError('The "text" argument must be typeof string.');
        }
        const results = Papa.parse(text, {dynamicTyping: false, skipEmptyLines: true});
        if (results.errors.length > 0) {
            throw Error(`The parser could not read row ${results.errors[0].row + 1} (${results.errors[0].message})`);
        }
        const header = results.data.length > 0 ? results.data[0] : [];
        if (header.join(',') !== MulticoloredShapesColorMap.columns.join(',')) {
            throw Error(`A multicolored shapes file has the columns ${MulticoloredShapesColorMap.columns.join(', ')}, in that order, but this one has ${header.join(', ')}`);
        }
        const cm = new MulticoloredShapesColorMap(header[1], 1);
        results.data.slice(1).forEach((row, i) => {
            if (row.length !== header.length) {
                throw Error(`Row ${i + 2} has ${row.length} cells where the header has ${header.length}`);
            }
            cm.addRow(...row.map(cell => cell.toString()));
        });
        this.#colorMaps[1] = cm;
        try {
            cm.generateColorsFromValues(this.#layout);
        } catch (e) {
            cm.setError(e.message);
        }
    }

    /**
     * @returns {Object} the file's one MulticoloredShapesColorMap, at column index 1
     */
    getColorMaps() {
        return this.#colorMaps;
    }
}

/**
 * - Colors a column by nested zones: each cell lists the zones an object sits in, outermost first, separated by spaces (a coloring file whose
 *   entry has "useNestedColoring": true; e.g. outageResilience's map_existing_protection_zones.csv and map_upgraded_protection_zones.csv, where a zone is
 *   everything a protective device clears)
 *  - Every zone gets one color for good, and the legend is a table of the zones with their colors, with a show/hide box per zone when the
 *    file's entry has "useShowHide" true (OutageResilienceColorModal's show/hide legend)
 *  - An object shows the color of its innermost zone that is not hidden. A hidden zone hands its objects to the next zone around them that is
 *    not hidden, and an object whose zones are all hidden is gray
 *  - The zones must form one tree: an item's parent is the item before it in the cell, so a zone has the same parent in every cell
 */
class NestedColorMap extends ColorMap {

    #order;         // - The zones in tree order: depth first from the outermost, each zone followed by the zones inside it
    #parents;       // - Map of zone -> the zone it sits in, or null for an outermost zone
    #zoneColors;    // - Map of zone -> hex color, fixed when the file loads
    // - The base's discrete palette as it is, the same array, in its order
    static paletteColors = ColorMap.tab20Colors;

    /**
     * @param {string} columnName
     * @param {number} columnIndex
     */
    constructor(columnName, columnIndex) {
        super(columnName, columnIndex);
        this.#order = [];
        this.#parents = new Map();
        this.#zoneColors = new Map();
    }

    // ********************
    // ** Public methods **
    // ********************

    /**
     * - Show a legend table with the headings Color and Value, one row per zone in tree order, with no indentation
     *  - A file whose entry has "useShowHide" true shows OutageResilienceColorModal's legend with a show/hide box on each row instead
     * @param {string} title - the legend's title
     * @returns {undefined}
     */
    displayLegend(title) {
        if (typeof title !== 'string') {
            throw TypeError('The "title" argument must be typeof string.');
        }
        const propTable = new PropTable();
        propTable.div.classList.add(this.getLegendClass());
        propTable.insertTHeadRow({elements: [title]});
        const table = document.createElement('table');
        table.classList.add('nestedlegend');
        const headRow = table.createTHead().insertRow();
        for (const heading of ['Color', 'Value']) {
            const th = document.createElement('th');
            th.textContent = heading;
            headRow.append(th);
        }
        const body = table.createTBody();
        for (const zone of this.#order) {
            const row = body.insertRow();
            const colorBox = document.createElement('div');
            colorBox.classList.add('legendcolorbox');
            // The zone's color is chosen at run time (the shared-colors rule), so it is set on the box itself.
            colorBox.style.backgroundColor = this.#zoneColors.get(zone);
            row.insertCell().append(colorBox);
            row.insertCell().textContent = zone;
        }
        propTable.insertTBodyRow({elements: [table]});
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
     * - Read every cell's zone path, put the zones in tree order and give each zone its color, once, when the file loads
     *  - Errors: a blank cell, a zone twice in one cell, a zone under two different zones (or outermost in one cell and inside a zone in
     *    another)
     *  - Colors. Every zone in kept keeps its color there, and the other zones take, in tree order, the first palette color no zone of this
     *    column has yet, so that with nothing kept every zone gets its own while the palette lasts. Past the palette, a zone never takes the color
     *    of a zone above it (a hidden zone shows the color of the zone around it, so any zone above can end up beside it) or of a zone a line
     *    joins it to. Of the colors left it takes the one whose nearest zone of that color is farthest away on the map (zone centroids from node
     *    coordinates, longitude scaled by the cosine of the latitude). A zone whose distance is unknown counts as near, and ties go to palette order
     * @param {Object} [layout=null] - the map layout, coordinatesOf(name) and lineEnds(), needed only past the palette
     * @param {Map} [kept=new Map()] - zone -> the color it keeps, the colors that earlier columns and nested files on the map gave their zones
     * @returns {undefined}
     */
    generateColorsFromValues(layout=null, kept=new Map()) {
        if (!(kept instanceof Map)) {
            throw TypeError('The "kept" argument must be instanceof Map.');
        }
        const nameToValue = this.getNameToValue();
        // - Each object's path, outermost zone first
        for (const [name, obj] of Object.entries(nameToValue)) {
            const text = (obj.value === null || obj.value === undefined) ? '' : obj.value.toString().trim();
            if (text === '') {
                throw Error(`The nested coloring column "${this.getColumnName()}" has a blank cell for "${name}"; every cell lists the zones its object sits in, outermost first, separated by spaces.`);
            }
            const path = text.split(/\s+/);
            const seen = new Set();
            path.forEach((zone, k) => {
                if (seen.has(zone)) {
                    throw Error(`The nested coloring column "${this.getColumnName()}" lists the zone "${zone}" twice for "${name}" ("${text}").`);
                }
                seen.add(zone);
                const parent = k === 0 ? null : path[k - 1];
                if (this.#parents.has(zone) && this.#parents.get(zone) !== parent) {
                    const before = this.#parents.get(zone) === null ? 'is an outermost zone' : `sits in "${this.#parents.get(zone)}"`;
                    const now = parent === null ? 'is an outermost zone' : `sits in "${parent}"`;
                    throw Error(`In the nested coloring column "${this.getColumnName()}" the zone "${zone}" ${before} in one cell, but ${now} in the cell of "${name}"; a zone must sit in the same zone everywhere.`);
                }
                this.#parents.set(zone, parent);
            });
            obj.path = path;
        }
        // - Tree order: depth first from the outermost zones, siblings in the numeric-aware order the discrete legend uses
        const byName = (a, b) => a.localeCompare(b, 'en', {numeric: true});
        const children = new Map();
        const roots = [];
        for (const [zone, parent] of this.#parents) {
            if (parent === null) {
                roots.push(zone);
            } else {
                if (!children.has(parent)) {
                    children.set(parent, []);
                }
                children.get(parent).push(zone);
            }
        }
        const visit = (zone) => {
            this.#order.push(zone);
            (children.get(zone) || []).sort(byName).forEach(visit);
        };
        roots.sort(byName).forEach(visit);
        // - Colors
        const palette = NestedColorMap.paletteColors;
        const innermost = {};
        for (const [name, obj] of Object.entries(nameToValue)) {
            innermost[name] = obj.path[obj.path.length - 1];
        }
        const centroids = new Map();
        const joined = new Map();
        if (this.#order.length > palette.length && layout !== null) {
            // - A zone's centroid: the mean position of the nodes whose innermost zone it is, or of every node inside it when it has none of
            //   its own
            const own = new Map();
            const all = new Map();
            const add = (sums, zone, c) => {
                const s = sums.get(zone) || [0, 0, 0];
                sums.set(zone, [s[0] + c[0], s[1] + c[1], s[2] + 1]);
            };
            for (const [name, obj] of Object.entries(nameToValue)) {
                const c = layout.coordinatesOf(name);
                if (!(c instanceof Array) || !Number.isFinite(c[0]) || !Number.isFinite(c[1])) {
                    continue;
                }
                add(own, innermost[name], c);
                obj.path.forEach(zone => add(all, zone, c));
            }
            for (const zone of this.#order) {
                const s = own.get(zone) || all.get(zone);
                if (s !== undefined) {
                    centroids.set(zone, [s[0] / s[2], s[1] / s[2]]);
                }
            }
            // - Two zones are joined when a line has one end in each (an object's zone is its innermost one)
            for (const [a, b] of layout.lineEnds()) {
                const za = innermost[a];
                const zb = innermost[b];
                if (za === undefined || zb === undefined || za === zb) {
                    continue;
                }
                for (const [x, y] of [[za, zb], [zb, za]]) {
                    if (!joined.has(x)) {
                        joined.set(x, new Set());
                    }
                    joined.get(x).add(y);
                }
            }
        }
        const distance = (a, b) => {
            const ca = centroids.get(a);
            const cb = centroids.get(b);
            if (ca === undefined || cb === undefined) {
                return 0;
            }
            const k = Math.cos((ca[1] + cb[1]) / 2 * Math.PI / 180);
            return Math.hypot((ca[0] - cb[0]) * k, ca[1] - cb[1]);
        };
        for (const zone of this.#order) {
            if (kept.has(zone)) {
                this.#zoneColors.set(zone, kept.get(zone));
            }
        }
        this.#order.forEach(zone => {
            if (this.#zoneColors.has(zone)) {
                return;
            }
            const taken = new Set(this.#zoneColors.values());
            const left = palette.find(c => !taken.has(c));
            if (left !== undefined) {
                this.#zoneColors.set(zone, left);
                return;
            }
            const above = new Set();
            for (let z = this.#parents.get(zone); z !== null; z = this.#parents.get(z)) {
                above.add(this.#zoneColors.get(z));
            }
            const beside = new Set([...(joined.get(zone) || [])].filter(z => this.#zoneColors.has(z)).map(z => this.#zoneColors.get(z)));
            let allowed = palette.filter(c => !above.has(c) && !beside.has(c));
            // - Only a zone with 18 or more colors above and beside it gets here; then above wins over beside
            if (allowed.length === 0) {
                allowed = palette.filter(c => !above.has(c));
            }
            if (allowed.length === 0) {
                allowed = palette;
            }
            let best = allowed[0];
            let bestDistance = -1;
            for (const c of allowed) {
                let nearest = Infinity;
                for (const [z, zc] of this.#zoneColors) {
                    if (zc === c) {
                        nearest = Math.min(nearest, distance(zone, z));
                    }
                }
                if (nearest > bestDistance) {
                    best = c;
                    bestDistance = nearest;
                }
            }
            this.#zoneColors.set(zone, best);
        });
        // - No zone hidden to begin with
        this.hideRows(new Set());
    }

    /**
     * @returns {string} the class of every legend of a nested column, outageresiliencelegend, whose title rule is in
     *  outageResilienceColorModal.css
     */
    getLegendClass() {
        return 'outageresiliencelegend';
    }

    /**
     * - The legend's rows from the top, one per zone in tree order, each keyed by its zone, for OutageResilienceColorModal's legend with
     *   show/hide boxes
     * @returns {Array} [{key, color, value}, ...]
     */
    getLegendRows() {
        return this.#order.map(zone => ({key: zone, color: this.#zoneColors.get(zone), value: zone}));
    }

    /**
     * @returns {Map} zone -> hex color
     */
    getZoneColors() {
        return new Map(this.#zoneColors);
    }

    /**
     * @returns {Array} the zones in tree order (the legend's order)
     */
    getZoneOrder() {
        return [...this.#order];
    }

    /**
     * - Give every object the color of its innermost zone that is not hidden, or no color (null, painted gray) when all of its zones are
     *   hidden
     * @param {Set} hidden - the hidden zones, the keys of their legend rows (getLegendRows())
     * @returns {undefined}
     */
    hideRows(hidden) {
        if (!(hidden instanceof Set)) {
            throw TypeError('The "hidden" argument must be instanceof Set.');
        }
        for (const obj of Object.values(this.getNameToValue())) {
            let zone = null;
            for (const z of obj.path) {
                if (!hidden.has(z)) {
                    zone = z;
                }
            }
            obj.color = zone === null ? null : chroma(this.#zoneColors.get(zone));
        }
    }
}

/**
 * - Colors the parts of the map's nodes and lines from a file's rows (a coloring file whose entry has "useMulticoloredShapes" true, as
 *   outageResilience's map_existing_equipment.csv and map_new_equipment.csv). Each row gives one name one part, with its color (an rgba code) and the
 *   legend label of its color
 *  - A name repeats once per part. A node is split into one equal part per row and a line into one dash per row in each repeat, the parts grouped
 *    by color in the order the colors first appear in the file, so that parts of one color sit side by side
 *  - The legend has one row per color, in the order the colors first appear, with its label. A hidden row's color draws its parts gray
 *  - Errors, all listed together on the loading line, stop the coloring. They are a color that is not an rgba code, a name the map does not
 *    have, a blank label and two labels for one color
 */
class MulticoloredShapesColorMap extends ColorMap {

    #rows;          // - The file's rows, [name, color, label] as text
    #parts;         // - Map of name -> its parts, [{color}, ...], grouped by color
    #shownParts;    // - Map of name -> its parts as drawn, the parts of a hidden row's color gray (hideRows())
    #legendRows;    // - The legend's rows, [{color, label}, ...], in the order the colors first appear
    #partLabels;    // - Map of name -> the labels of its parts in the parts' order, each label once, for its hover box
    static columns = ['name', 'color', 'label'];
    // - A dash's length along a line, in pixels
    static dashPixels = 10;

    /**
     * @param {string} columnName
     * @param {number} columnIndex
     */
    constructor(columnName, columnIndex) {
        super(columnName, columnIndex);
        this.#rows = [];
        this.#parts = new Map();
        this.#shownParts = new Map();
        this.#legendRows = [];
        this.#partLabels = new Map();
    }

    // ********************
    // ** Public methods **
    // ********************

    /**
     * @param {string} name
     * @param {string} color
     * @param {string} label
     * @returns {undefined}
     */
    addRow(name, color, label) {
        this.#rows.push([name, color, label]);
    }

    /**
     * - Show the legend, its title and one row per color, a color box and the label, in the order the colors first appear
     *  - A file whose entry has "useShowHide" true shows OutageResilienceColorModal's legend with a show/hide box on each row instead
     * @param {string} title - the legend's title
     * @returns {undefined}
     */
    displayLegend(title) {
        if (typeof title !== 'string') {
            throw TypeError('The "title" argument must be typeof string.');
        }
        const propTable = new PropTable();
        propTable.div.classList.add(this.getLegendClass());
        propTable.insertTHeadRow({elements: [title]});
        const table = document.createElement('table');
        table.classList.add('multicoloredshapeslegend');
        const body = table.createTBody();
        for (const legendRow of this.#legendRows) {
            const row = body.insertRow();
            const colorBox = document.createElement('div');
            colorBox.classList.add('legendcolorbox');
            // The color comes from the coloring file at run time, so it is set on the box itself.
            colorBox.style.backgroundColor = legendRow.color;
            row.insertCell().append(colorBox);
            row.insertCell().textContent = legendRow.label;
        }
        propTable.insertTBodyRow({elements: [table]});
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
     * - Check every row and work out each name's parts and the legend's rows, once, when the file loads
     *  - Each name also maps to its labels, joined by slashes, as its value (ColorMap.getNameToValue()), for the map's data download, and keeps
     *    its labels with each label once for its hover box (getPartLabels())
     * @param {Object} [layout=null] - the map layout, whose has(name) says whether the map draws a name
     * @returns {undefined}
     */
    generateColorsFromValues(layout=null) {
        const problems = [];
        const labels = new Map();
        const twice = new Set();
        const order = new Map();
        this.#rows.forEach(([name, color, label], i) => {
            const row = `row ${i + 2}`;
            if (!MulticoloredShapesColorMap.isRgba(color)) {
                problems.push(`The color "${color}" of "${name}" in ${row} is not an rgba code such as rgba(255, 255, 0, 1).`);
            }
            if (layout !== null && !layout.has(name)) {
                problems.push(`The map has no node or line named "${name}", which ${row} names.`);
            }
            if (label.trim() === '') {
                problems.push(`The label of "${name}" in ${row} is blank.`);
            }
            if (labels.has(color) && labels.get(color) !== label && !twice.has(color)) {
                twice.add(color);
                problems.push(`The color ${color} has two labels, "${labels.get(color)}" and "${label}".`);
            }
            if (!labels.has(color)) {
                labels.set(color, label);
                order.set(color, order.size);
                this.#legendRows.push({color: color, label: label});
            }
        });
        if (problems.length > 0) {
            throw Error(`The multicolored shapes file has ${problems.length} problem${problems.length === 1 ? '' : 's'}. ${problems.slice(0, 5).join(' ')}` +
                (problems.length > 5 ? ` And ${problems.length - 5} more.` : ''));
        }
        // - Each name's parts, grouped by the order their colors first appear
        const byName = new Map();
        for (const [name, color, label] of this.#rows) {
            if (!byName.has(name)) {
                byName.set(name, []);
            }
            byName.get(name).push({color: color, label: label, order: order.get(color)});
        }
        for (const [name, parts] of byName) {
            parts.sort((a, b) => a.order - b.order);
            this.#parts.set(name, parts.map(part => ({color: part.color})));
            this.#partLabels.set(name, [...new Set(parts.map(part => part.label))]);
            this.mapNameToValue(name, {color: null, value: parts.map(part => part.label).join(' / ')});
        }
        // - No color hidden to begin with
        this.hideRows(new Set());
    }

    /**
     * @returns {string} the class of every multicolored shapes legend, outageresiliencelegend, whose title rule is in
     *  outageResilienceColorModal.css
     */
    getLegendClass() {
        return 'outageresiliencelegend';
    }

    /**
     * - The legend's rows from the top, one per color in the order the colors first appear, each with its label and keyed by its color, for
     *   OutageResilienceColorModal's legend with show/hide boxes
     * @returns {Array} [{key, color, value}, ...]
     */
    getLegendRows() {
        return this.#legendRows.map(legendRow => ({key: legendRow.color, color: legendRow.color, value: legendRow.label}));
    }

    /**
     * @returns {Map} name -> its parts as drawn, [{color}, ...], grouped by color, the parts of a hidden row's color gray (hideRows())
     */
    getParts() {
        return this.#shownParts;
    }

    /**
     * - The labels of a name's parts in the parts' order, each label once, as its hover box shows them
     *  - A name the file does not have is an error
     * @param {string} name
     * @returns {Array} the labels, as text
     */
    getPartLabels(name) {
        if (!this.#partLabels.has(name)) {
            throw Error(`The multicolored shapes file has no row for "${name}".`);
        }
        return this.#partLabels.get(name);
    }

    /**
     * - Draw every part of a hidden row's color in the gray every object starts from (ColorModal.defaultColor), keeping its place in its node
     *   or line, and every other part in its color
     * @param {Set} hidden - the hidden colors, the keys of their legend rows (getLegendRows())
     * @returns {undefined}
     */
    hideRows(hidden) {
        if (!(hidden instanceof Set)) {
            throw TypeError('The "hidden" argument must be instanceof Set.');
        }
        this.#shownParts = new Map([...this.#parts].map(([name, parts]) => [name, parts.map(part => ({color: hidden.has(part.color) ? ColorModal.defaultColor : part.color}))]));
    }

    // ********************
    // ** Static methods **
    // ********************

    /**
     * @param {string} color
     * @returns {boolean} whether the color is an rgba code, rgba(<red>, <green>, <blue>, <alpha>), with red, green and blue whole numbers from 0 to
     *  255 and alpha from 0 to 1
     */
    static isRgba(color) {
        const match = /^rgba\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d*\.?\d+)\s*\)$/.exec(color);
        return match !== null && match.slice(1, 4).every(value => Number(value) <= 255) && Number(match[4]) <= 1;
    }

    /**
     * - Draw a node of multicolored shapes on the map's canvas, in place of its circle marker's own drawing (it is the marker's _updatePath(), so
     *   this is the marker). The dot is split into one equal slice per part, from the top clockwise, each in its part's color, under
     *   the marker's own outline, so that the search's highlight still shows on it
     *  - The closest Leaflet API is Canvas._updateCircle(), which fills a circle with one color
     * @returns {undefined}
     */
    static drawNode() {
        const renderer = this._renderer;
        if (!renderer._drawing || this._empty()) {
            return;
        }
        const ctx = renderer._ctx;
        const p = this._point;
        const r = Math.max(Math.round(this._radius), 1);
        const parts = this.options.multicoloredParts;
        const step = 2 * Math.PI / parts.length;
        ctx.save();
        ctx.globalAlpha = this.options.fillOpacity;
        parts.forEach((part, i) => {
            ctx.beginPath();
            if (parts.length > 1) {
                ctx.moveTo(p.x, p.y);
            }
            ctx.arc(p.x, p.y, r, -Math.PI / 2 + i * step, -Math.PI / 2 + (i + 1) * step, false);
            ctx.closePath();
            ctx.fillStyle = part.color;
            ctx.fill();
        });
        if (this.options.stroke && this.options.weight !== 0) {
            ctx.beginPath();
            ctx.arc(p.x, p.y, r, 0, Math.PI * 2, false);
            ctx.setLineDash([]);
            ctx.globalAlpha = this.options.opacity;
            ctx.lineWidth = this.options.weight;
            ctx.strokeStyle = this.options.color;
            ctx.stroke();
        }
        ctx.restore();
    }

    /**
     * - Draw a line of multicolored shapes on the map's canvas, in place of its polyline's own drawing (it is the line's _updatePath(), so this is
     *   the line). Each part is a dash of dashPixels in each repeat of the parts, so a line of one part is solid, and a line the search highlights
     *   draws as the viewer draws it, in the highlight's color
     *  - The closest Leaflet API is Canvas._updatePoly() with a dashArray, which strokes the line in one color
     * @returns {undefined}
     */
    static drawLine() {
        const renderer = this._renderer;
        if (!renderer._drawing) {
            return;
        }
        if (this.options.color === '#7FFF00') {
            renderer._updatePoly(this);
            return;
        }
        const rings = this._parts;
        if (rings.length === 0) {
            return;
        }
        const ctx = renderer._ctx;
        const parts = this.options.multicoloredParts;
        const dash = MulticoloredShapesColorMap.dashPixels;
        ctx.save();
        ctx.globalAlpha = this.options.opacity;
        ctx.lineWidth = this.options.weight;
        ctx.lineCap = 'butt';
        ctx.lineJoin = this.options.lineJoin;
        parts.forEach((part, i) => {
            ctx.beginPath();
            for (const ring of rings) {
                ring.forEach((point, j) => j === 0 ? ctx.moveTo(point.x, point.y) : ctx.lineTo(point.x, point.y));
            }
            ctx.setLineDash(parts.length > 1 ? [dash, dash * (parts.length - 1)] : []);
            ctx.lineDashOffset = -i * dash;
            ctx.strokeStyle = part.color;
            ctx.stroke();
        });
        ctx.restore();
    }
}

/**
 * - A coloring file whose entry has "useRestorationColoring" true. Its columns are name and then one per coloring, each read as text, and a
 *   blank cell leaves its name out of that column, so the map leaves it gray
 *  - Each coloring column is a RestorationColorMap at its own column index, from 1, colored from its own values and the values of the
 *    columns of the same name in every restoration file of the map, so that a value has one color in all of them
 *  - An entry may have "specialValues", an object from values to how each is drawn, with "failed", true or false, and "colors", a list of
 *    one or more hex colors. Such a value is a special value of every restoration file of the map, drawn in the failed component's red
 *    (specialColors) and then its colors when failed is true, and in its colors alone when it is false, as outageResilience's Upgraded
 *    circuit tab draws a failed component that an upgrade changed, "Failed component with vegetation trimming" red and #11da8d, and
 *    "Undergrounding, failure prevented" #566eee alone
 *  - A row the parser cannot read, a header that does not start with name or has no column to color by, a row of the wrong length, a name
 *    in two rows and "specialValues" shaped any other way, naming "Failed component" or giving one value two ways in two files are the
 *    file's errors, in this file or in another restoration file of the map
 */
class RestorationColorFile extends ColorFile {

    #colorMaps;     // - The file's RestorationColorMaps by column index, from 1
    #entries;       // - The entry of every restoration file of the map by name, this file's included

    /**
     * @param {string} filename - the filename of the CSV
     * @param {Object} entries - {<filename>: <entry>, ...}, every restoration file of the map, this one included, each entry with its CSV text
     *  in csv
     */
    constructor(filename, entries) {
        super(filename);
        if (entries === null || typeof entries !== 'object') {
            throw TypeError('The "entries" argument must be an object.');
        }
        this.#colorMaps = {};
        this.#entries = entries;
    }

    /**
     * - Read every column's values and give every value its color, from the values of the columns of the same name in every restoration file
     *   of the map and from the special values of all of them (#readSpecialValues()). Each of the other files is read here as well as by its
     *   own ColorFile
     *  - A column whose values can't be colored fails alone (ColorMap.getError()), and the file's other columns stay usable
     * @param {string} text - the text content of the CSV as a string
     * @returns {undefined}
     */
    createColorMaps(text) {
        if (typeof text !== 'string') {
            throw TypeError('The "text" argument must be typeof string.');
        }
        const rows = RestorationColorFile.#readRows(text);
        const header = rows[0];
        const specials = RestorationColorFile.#readSpecialValues(this.#entries);
        // - Every non-blank value of each column name in every restoration file of the map
        const pooled = new Map();
        for (const [filename, entry] of Object.entries(this.#entries)) {
            let otherRows = rows;
            if (filename !== this.getFilename()) {
                try {
                    otherRows = RestorationColorFile.#readRows(entry.csv);
                } catch (e) {
                    throw Error(`The restoration file "${filename}", whose values share their colors with this file's, could not be read (${e.message})`);
                }
            }
            for (let j = 1; j < otherRows[0].length; j++) {
                const values = pooled.get(otherRows[0][j]) || new Set();
                otherRows.slice(1).filter(row => row[j] !== '').forEach(row => values.add(row[j]));
                pooled.set(otherRows[0][j], values);
            }
        }
        for (let j = 1; j < header.length; j++) {
            this.#colorMaps[j] = new RestorationColorMap(header[j], j, specials);
        }
        for (const row of rows.slice(1)) {
            for (let j = 1; j < header.length; j++) {
                if (row[j] !== '') {
                    this.#colorMaps[j].mapNameToValue(row[0], {color: null, value: row[j]});
                }
            }
        }
        Object.values(this.#colorMaps).forEach(cm => {
            try {
                cm.generateColorsFromValues(pooled.get(cm.getColumnName()));
            } catch (e) {
                cm.setError(e.message);
            }
        });
    }

    /**
     * @returns {Object} the file's RestorationColorMaps by column index
     */
    getColorMaps() {
        return this.#colorMaps;
    }

    /**
     * - The special values of the map's restoration files, from every entry's "specialValues", each with its colors in the order it is drawn
     *  - The failed component's red (specialColors) comes first when failed is true
     *  - A value's colors are hex codes such as "#ff0000", at least one
     *  - An entry's "specialValues" shaped any other way, one that names "Failed component", the map's own special value, and one value given
     *    two ways in two files are errors
     * @param {Object} entries - {<filename>: <entry>, ...}, every restoration file of the map
     * @returns {Map} value -> [<hex color>, ...], in the order the entries give the values
     */
    static #readSpecialValues(entries) {
        const specials = new Map();
        for (const [filename, entry] of Object.entries(entries)) {
            if (!entry.hasOwnProperty('specialValues')) {
                continue;
            }
            const given = entry.specialValues;
            const valid = given !== null && typeof given === 'object' && !Array.isArray(given) && Object.entries(given).every(([value, how]) =>
                value.trim() !== '' && !RestorationColorMap.isOwnSpecialValue(value) && how !== null && typeof how === 'object' &&
                Object.keys(how).sort().join(',') === 'colors,failed' && typeof how.failed === 'boolean' && Array.isArray(how.colors) && how.colors.length > 0 &&
                how.colors.every(color => typeof color === 'string' && /^#[0-9a-f]{6}$/i.test(color)));
            if (!valid) {
                throw Error(`The restoration file "${filename}" has the specialValues ${JSON.stringify(given)}, but they must be an object from values other than "Failed component" to an object with failed, true or false, and colors, a list of one or more hex colors such as "#11da8d"`);
            }
            for (const [value, how] of Object.entries(given)) {
                const colors = (how.failed ? [RestorationColorMap.specialColors[0]] : []).concat(how.colors);
                if (specials.has(value) && specials.get(value).join(',') !== colors.join(',')) {
                    throw Error(`The special value "${value}" is drawn in ${specials.get(value).join(', ')} by one restoration file of the map and in ${colors.join(', ')} by "${filename}", but a value has one way on the whole map`);
                }
                specials.set(value, colors);
            }
        }
        return specials;
    }

    /**
     * - The rows of a restoration file's CSV text, the header first, each cell as text, so that a value like "0.50" keeps its decimals
     * @param {string} text - the CSV text
     * @returns {Array} [[<cell>, ...], ...]
     */
    static #readRows(text) {
        const results = Papa.parse(text, {dynamicTyping: false, skipEmptyLines: true});
        if (results.errors.length > 0) {
            throw Error(`The parser could not read row ${results.errors[0].row + 1} (${results.errors[0].message})`);
        }
        const header = results.data.length > 0 ? results.data[0] : [];
        if (header.length < 2 || header[0] !== 'name') {
            throw Error(`A restoration file has the column name and then one or more columns to color by, but this one has ${header.join(', ')}`);
        }
        const names = new Set();
        results.data.slice(1).forEach((row, i) => {
            if (row.length !== header.length) {
                throw Error(`Row ${i + 2} has ${row.length} cells where the header has ${header.length}`);
            }
            if (names.has(row[0])) {
                throw Error(`The name "${row[0]}" is in two rows, the second of them row ${i + 2}`);
            }
            names.add(row[0]);
        });
        return results.data;
    }
}

/**
 * - Colors one column of a restoration file (a coloring file whose entry has "useRestorationColoring" true, as outageResilience's
 *   map_existing_restoration_times.csv and map_upgraded_restoration_times.csv). A value is a number, such as a load's SAIDI "215.9", or a time out in
 *   words, as "Out 4.9 h, until repair", "Out 60 min, until switched on", "Out 30 s, until switched on", "5 min or less" or "200 s or less",
 *   or for a load a generator carries "Fed 10.5 h by generator, until repair", "Fed 120 min by generator, until switched on" or "Fed 25.0 h
 *   by generator, then out 120 min, until repair" ("by island" for a load an island carries, "by island or generator" with both, with the run's own word for an island), and a special value has colors of its own, "Failed component" pure red (specialColors) and
 *   the special values of the map's restoration files in theirs (RestorationColorFile), red and #11da8d for "Failed component with
 *   vegetation trimming"
 *  - The values are counted and sorted over the column of the same name in every restoration file of the map, so a value has one color in
 *    all of them. Numbers sort by value. Words sort by their minutes out, 0 for a "Fed" value with no "then out", at equal minutes "until
 *    repair" above "until switched on" above "or less", and then a "Fed" value above an "Out" value and two "Fed" values by their time fed,
 *    so two values of equal minutes in other words are two values
 *  - Up to 20 values take the base's tab20Colors in the list's order, the lowest value the first color, the next value the next color.
 *    More than 20 take the viridis number scale from the lowest value to the highest
 *  - The legend lists the column's own values, the highest at the top, each a box of its color beside its number or words, or above 20
 *    values shows the viridis bar with numbers, the highest at the top. Then an empty row and the special values' boxes follow, when the
 *    column has any, a box of several colors showing them side by side (paintColorBox()). A column without a value shows the title alone
 *  - A special value of one color paints its names in it. One of several colors paints them in its first and draws them as multicolored
 *    shapes draw theirs (getParts()), a line in dashes and a node in slices of its colors in their order
 *  - Errors, listed together on the loading line, stop the column. They are a value that is neither a number nor a time out in words, and
 *    numbers and words in one column
 */
class RestorationColorMap extends ColorMap {

    // - The base's own discrete list, the same array, which colors up to 20 values in its order
    static tab20Colors = ColorMap.tab20Colors;
    // - The base's own viridis list, the same array
    static viridisColors = ColorMap.viridisColors;
    // - The colors of the map's own special values, in neither palette, pure red first for a failed component
    static specialColors = ['#ff0000'];
    // - Each of the map's own special values with the index of its color in specialColors
    static #specialValues = new Map([['Failed component', 0]]);
    // - The steps between the numbers beside the viridis bar, which shows one more number than this
    static #barSteps = 5;

    #values;        // - The distinct values of the column in every restoration file of the map, special values aside, the lowest first
    #keys;          // - Map of value -> its sort key, {number, rank, fed, isNumber, decimals} (#sortKey())
    #colors;        // - Map of value -> its hex color
    #scale;         // - The viridis number scale {min, max, decimals} of more than 20 values, or null for the list's colors in order
    #specials;      // - Map of special value -> its hex colors, the map's own first and then those of the map's restoration files
    #parts;         // - Map of name -> its parts, [{color}, ...], for a name whose special value has several colors and is not hidden (hideRows())

    /**
     * @param {string} columnName
     * @param {number} columnIndex
     * @param {Map} specials - special value -> its hex colors, the special values of the map's restoration files (RestorationColorFile)
     */
    constructor(columnName, columnIndex, specials) {
        super(columnName, columnIndex);
        if (!(specials instanceof Map)) {
            throw TypeError('The "specials" argument must be instanceof Map.');
        }
        this.#values = [];
        this.#keys = new Map();
        this.#colors = new Map();
        this.#scale = null;
        this.#specials = new Map([...[...RestorationColorMap.#specialValues].map(([value, i]) => [value, [RestorationColorMap.specialColors[i]]]), ...specials]);
        this.#parts = new Map();
    }

    // ********************
    // ** Public methods **
    // ********************

    /**
     * - Show the legend, its title, the column's own values from the highest down or the viridis bar, then an empty row and the special
     *   values' boxes when the column has any
     * @param {string} title - the legend's title
     * @returns {undefined}
     */
    displayLegend(title) {
        if (typeof title !== 'string') {
            throw TypeError('The "title" argument must be typeof string.');
        }
        const propTable = new PropTable();
        propTable.div.classList.add(this.getLegendClass());
        propTable.insertTHeadRow({elements: [title]});
        const table = document.createElement('table');
        table.classList.add('restorationlegend');
        const body = table.createTBody();
        const own = this.#ownValues();
        if (this.#scale !== null && own.length > 0) {
            const cell = body.insertRow().insertCell();
            cell.colSpan = 2;
            const legendDiv = document.createElement('div');
            legendDiv.classList.add('legenddiv');
            const legendGradient = document.createElement('div');
            legendGradient.classList.add('legendgradient');
            // - The base's viridis list, lowest at the bottom, set on the bar itself as ColorMap.displayLegend() sets it
            legendGradient.style.background = `linear-gradient(0deg, ${RestorationColorMap.viridisColors.join(',')})`;
            const legendLabels = document.createElement('div');
            legendLabels.classList.add('legendlabels');
            const steps = RestorationColorMap.#barSteps;
            for (let i = steps; i >= 0; i--) {
                const span = document.createElement('span');
                span.textContent = RestorationColorMap.#formatNumber(this.#scale.min + (this.#scale.max - this.#scale.min) * i / steps, this.#scale.decimals);
                legendLabels.append(span);
            }
            legendDiv.append(legendGradient, legendLabels);
            cell.append(legendDiv);
        } else {
            for (const value of own) {
                RestorationColorMap.#addLegendRow(body, [this.#colors.get(value)], this.#label(value));
            }
        }
        const specials = this.#ownSpecialValues();
        if (specials.length > 0 && own.length > 0) {
            const gap = body.insertRow();
            gap.classList.add('restorationlegendgap');
            gap.insertCell().colSpan = 2;
        }
        for (const value of specials) {
            RestorationColorMap.#addLegendRow(body, this.#specials.get(value), value);
        }
        propTable.insertTBodyRow({elements: [table]});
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
     * - Sort the values of the column in every restoration file of the map and give each its color, once, when the file loads
     * @param {Set} pooled - every non-blank value of the columns of this name in the map's restoration files, this column's included
     * @returns {undefined}
     */
    generateColorsFromValues(pooled) {
        if (!(pooled instanceof Set)) {
            throw TypeError('The "pooled" argument must be instanceof Set.');
        }
        const unknown = [];
        for (const value of pooled) {
            if (this.#specials.has(value)) {
                continue;
            }
            const key = RestorationColorMap.#sortKey(value);
            if (key === null) {
                unknown.push(`"${value}"`);
            } else {
                this.#keys.set(value, key);
            }
        }
        if (unknown.length > 0) {
            throw Error(`The column "${this.getColumnName()}" has ${unknown.length} value${unknown.length === 1 ? '' : 's'} that ${unknown.length === 1 ? 'is' : 'are'} neither a number nor a ` +
                `time out in words such as "Out 4.9 h, until repair", "Out 60 min, until switched on" or "5 min or less", ${unknown.slice(0, 5).join(', ')}` + (unknown.length > 5 ? ` and ${unknown.length - 5} more.` : '.'));
        }
        if (new Set([...this.#keys.values()].map(key => key.isNumber)).size > 1) {
            throw Error(`The column "${this.getColumnName()}" has both numbers and times out in words, but a column holds one or the other.`);
        }
        this.#values = [...this.#keys.keys()].sort((a, b) => RestorationColorMap.#compareKeys(this.#keys.get(a), this.#keys.get(b)));
        const n = this.#values.length;
        if (n <= 20) {
            // - The list's colors in its order, value i of n, the lowest first, the color i
            this.#values.forEach((value, i) => this.#colors.set(value, RestorationColorMap.tab20Colors[i]));
        } else {
            // - The viridis number scale from the lowest value to the highest, chroma.scale() as ColorMap.generateColorsFromValues() uses it
            const numbers = this.#values.map(value => this.#keys.get(value).number);
            this.#scale = {min: numbers[0], max: numbers[n - 1], decimals: Math.max(...this.#values.map(value => this.#keys.get(value).decimals))};
            const scale = chroma.scale(RestorationColorMap.viridisColors).domain([this.#scale.min, this.#scale.max]);
            this.#values.forEach(value => this.#colors.set(value, scale(this.#keys.get(value).number).hex()));
        }
        // - No legend row hidden to begin with
        this.hideRows(new Set());
    }

    /**
     * @returns {string} the class of every restoration legend, outageresiliencelegend, whose title rule is in outageResilienceColorModal.css
     */
    getLegendClass() {
        return 'outageresiliencelegend';
    }

    /**
     * - The legend's rows from the top, the column's own values from the highest down and then its special values, each keyed by its value
     *   with its box's colors, for OutageResilienceColorModal's legend with show/hide boxes, or null for a column on the viridis number
     *   scale, whose legend has no rows of values
     * @returns {(Array|null)} [{key, color, colors, value}, ...], color the first of colors
     */
    getLegendRows() {
        if (this.#scale !== null) {
            return null;
        }
        return [...this.#ownValues().map(value => ({key: value, color: this.#colors.get(value), colors: [this.#colors.get(value)], value: this.#label(value)})),
            ...this.#ownSpecialValues().map(value => ({key: value, color: this.#specials.get(value)[0], colors: this.#specials.get(value), value: value}))];
    }

    /**
     * @returns {Map} name -> its parts as drawn, [{color}, ...], for each name whose special value has several colors and whose row is not
     *  hidden, which OutageResilienceColorModal draws as multicolored shapes (MulticoloredShapesColorMap.drawNode() and drawLine())
     */
    getParts() {
        return this.#parts;
    }

    /**
     * - Give every name the color of its value, a special value's first color, or no color (null, painted gray) when its value's row is
     *   hidden, and give the parts of a special value of several colors to its names when its row is not hidden (getParts())
     * @param {Set} hidden - the values of the hidden legend rows, the keys of their rows (getLegendRows())
     * @returns {undefined}
     */
    hideRows(hidden) {
        if (!(hidden instanceof Set)) {
            throw TypeError('The "hidden" argument must be instanceof Set.');
        }
        this.#parts = new Map();
        for (const [name, obj] of Object.entries(this.getNameToValue())) {
            const special = this.#specials.get(obj.value);
            obj.color = hidden.has(obj.value) ? null : chroma(special === undefined ? this.#colors.get(obj.value) : special[0]);
            if (special !== undefined && special.length > 1 && !hidden.has(obj.value)) {
                this.#parts.set(name, special.map(color => ({color: color})));
            }
        }
    }

    // *********************
    // ** Private methods **
    // *********************

    /**
     * @returns {Array} the column's own values, special values aside, the highest first
     */
    #ownValues() {
        const own = new Set(Object.values(this.getNameToValue()).map(obj => obj.value));
        return this.#values.filter(value => own.has(value)).reverse();
    }

    /**
     * @returns {Array} the special values the column has, the map's own first and then those of the map's restoration files in their order
     */
    #ownSpecialValues() {
        const own = new Set(Object.values(this.getNameToValue()).map(obj => obj.value));
        return [...this.#specials.keys()].filter(value => own.has(value));
    }

    /**
     * @param {string} value
     * @returns {string} a value as its legend row shows it, a number with its decimals and commas, and words as they are
     */
    #label(value) {
        const key = this.#keys.get(value);
        return key.isNumber ? RestorationColorMap.#formatNumber(key.number, key.decimals) : value;
    }

    /**
     * - A value's sort key, or null for a value that is neither a number nor a time out in words
     *  - A number, as "215.9", sorts by its value and keeps its decimals for its label
     *  - A time out in words sorts by its minutes out, its time read as outageResilience writes a time that stands alone, whole seconds
     *    ("30 s"), whole minutes ("120 min") or hours to one decimal with thousands separators ("4.9 h", "1,234.5 h"). "Out 4.9 h, until
     *    repair" sorts above "Out 4.9 h, until switched on", and "5 min or less" or "200 s or less" below both at the same minutes
     *  - A time out of a load a generator carries, as "Fed 10.5 h by generator, until repair" or "Fed 25.0 h by generator, then out 120 min,
     *    until repair", sorts by its minutes out after "then out", 0 without it, then by its end as the other words do, and then by its time
     *    fed, which is 0 for the other words
     * @param {string} value
     * @returns {(Object|null)} {number, rank, fed, isNumber, decimals}
     */
    static #sortKey(value) {
        const number = /^-?\d+(\.(\d+))?$/.exec(value);
        if (number !== null) {
            return {number: Number(value), rank: 0, fed: 0, isNumber: true, decimals: number[2] === undefined ? 0 : number[2].length};
        }
        const ranks = {', until repair': 2, ', until switched on': 1, ' or less': 0};
        // - A load a generator carries, its time fed, what carries it, the time it is out after the generator's cover ends when there is one,
        //   and its end. What carries it is "generator", the run's own word for an island, which can be any text, or that word "or generator"
        const fed = /^Fed (\S+ \S+) by .+?(?:, then out (\S+ \S+))?(, until repair|, until switched on)$/.exec(value);
        if (fed !== null) {
            const carried = RestorationColorMap.#minutes(fed[1]);
            const out = fed[2] === undefined ? 0 : RestorationColorMap.#minutes(fed[2]);
            if (carried === null || out === null) {
                return null;
            }
            return {number: out, rank: ranks[fed[3]], fed: carried, isNumber: false, decimals: fed[2] !== undefined && fed[2].endsWith(' s') ? 2 : 0};
        }
        // - Any other time out, the time and then its words
        const time = /^(?:Out )?(\S+ \S+)(, until repair|, until switched on| or less)$/.exec(value);
        if (time === null || value.startsWith('Out ') === (time[2] === ' or less')) {
            return null;
        }
        const out = RestorationColorMap.#minutes(time[1]);
        if (out === null) {
            return null;
        }
        return {number: out, rank: ranks[time[2]], fed: 0, isNumber: false, decimals: time[1].endsWith(' s') ? 2 : 0};
    }

    /**
     * @param {string} text - a time as outageResilience writes a time that stands alone, as "30 s", "120 min" or "1,234.5 h"
     * @returns {(number|null)} its minutes, or null for a text that is not such a time, seconds, which a momentary
     *  threshold can have to a thousandth ("199.8 s"), whole minutes or hours with one decimal
     */
    static #minutes(text) {
        const time = /^(\d{1,3}(?:,\d{3})*)(\.\d{1,3})? (s|min|h)$/.exec(text);
        if (time === null || (time[3] === 'h' && (time[2] || '').length !== 2) || (time[3] === 'min' && time[2] !== undefined)) {
            return null;
        }
        const amount = Number(time[1].replace(/,/g, '') + (time[2] || ''));
        return {s: amount / 60, min: amount, h: amount * 60}[time[3]];
    }

    /**
     * @param {Object} a - a sort key (#sortKey())
     * @param {Object} b - another
     * @returns {number} below 0 when a sorts first, by number, then by rank and then by the time fed
     */
    static #compareKeys(a, b) {
        return a.number - b.number || a.rank - b.rank || a.fed - b.fed;
    }

    /**
     * @param {number} number
     * @param {number} decimals
     * @returns {string} the number with that many decimals and commas, as the results page writes its indices
     */
    static #formatNumber(number, decimals) {
        return number.toLocaleString('en-US', {minimumFractionDigits: decimals, maximumFractionDigits: decimals});
    }

    /**
     * - Add a legend row, a box of its colors beside its text (paintColorBox())
     * @param {HTMLTableSectionElement} body - the legend table's body
     * @param {Array} colors - one or more hex colors
     * @param {string} text
     * @returns {undefined}
     */
    static #addLegendRow(body, colors, text) {
        const row = body.insertRow();
        const colorBox = document.createElement('div');
        colorBox.classList.add('legendcolorbox');
        RestorationColorMap.paintColorBox(colorBox, colors);
        row.insertCell().append(colorBox);
        row.insertCell().textContent = text;
    }

    /**
     * - Paint a legend row's box in its colors, one color filling it and several side by side in stripes of equal width from the left, in
     *   their order, as a line of several colors draws them in its dashes (MulticoloredShapesColorMap.drawLine())
     *  - The colors are the value's, known only when the files are read, so they are set on the box itself
     * @param {HTMLDivElement} colorBox - the box, of the class legendcolorbox
     * @param {Array} colors - one or more hex colors
     * @returns {undefined}
     */
    static paintColorBox(colorBox, colors) {
        if (colors.length === 1) {
            colorBox.style.backgroundColor = colors[0];
            return;
        }
        const stops = colors.map((color, i) => `${color} ${100 * i / colors.length}% ${100 * (i + 1) / colors.length}%`);
        colorBox.style.backgroundImage = `linear-gradient(to right, ${stops.join(', ')})`;
    }

    /**
     * @param {string} value
     * @returns {boolean} whether a value is one of the map's own special values, "Failed component", which no file's "specialValues" may name
     */
    static isOwnSpecialValue(value) {
        return RestorationColorMap.#specialValues.has(value);
    }
}

// - Let ColorModal.create() make OutageResilienceColorModal for the pages that need it
ColorModal.register(OutageResilienceColorModal);
