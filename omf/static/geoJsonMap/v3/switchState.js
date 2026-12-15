export { isOpenGridlabdDevice, getOpenDssElements, isOpenDssLine };

// - The switching devices of the GridLAB-D 4.0 powerflow module. Each has the link property "status" (OPEN or CLOSED). The switch, recloser and
//   sectionalizer also have phase_A_state to phase_C_state (OPEN or CLOSED) and operating_mode (BANKED, the default, or INDIVIDUAL); the fuse has
//   phase_A_status to phase_C_status (BLOWN or GOOD) instead. Source: gridlabd --modhelp powerflow:<class>
const GRIDLABD_SWITCHES = ['switch', 'fuse', 'recloser', 'sectionalizer'];

/**
 * - Whether a GridLAB-D switching device is open on every phase it has, so that nothing passes it. This is the rule of _isOpen() in
 *   omf/solvers/opendss/gldToDss.py, which GridLAB-D 4.0 follows when it loads a feeder: "status OPEN" opens every phase; a switch, recloser or
 *   sectionalizer in BANKED mode opens every phase when more than half of its phases are OPEN and otherwise closes them all; in INDIVIDUAL mode, and
 *   for a fuse, each phase is open when its phase_X_state is OPEN or its phase_X_status is BLOWN. A device with some phases still closed passes
 *   those phases, so it does not stop a trace
 * @param {Object} props - the treeProps of a feature
 * @returns {boolean}
 */
function isOpenGridlabdDevice(props) {
    // - Some feeders name the class with an ID, as in "fuse:4339"
    const type = String(props.object ?? '').split(':')[0].trim().toLowerCase();
    if (!GRIDLABD_SWITCHES.includes(type)) {
        return false;
    }
    const value = key => String(props[key] ?? '').trim().toUpperCase();
    if (value('status') === 'OPEN') {
        return true;
    }
    const phases = ['A', 'B', 'C'].filter(p => value('phases').includes(p));
    if (phases.length === 0) {
        return false;
    }
    if (type !== 'fuse' && (value('operating_mode') || 'BANKED') !== 'INDIVIDUAL') {
        return phases.filter(p => value(`phase_${p}_state`) === 'OPEN').length * 2 > phases.length;
    }
    return phases.every(p => value(`phase_${p}_state`) === 'OPEN' || value(`phase_${p}_status`) === 'BLOWN');
}

/**
 * - OpenDSS reads a yes/no property from its first letter: "y" or "t" is yes and anything else is no. Checked with OpenDSSDirect.py 0.9.4 (DSS C-API
 *   0.14.5), where enabled=no, n, false and 0 all take a line out of the circuit
 * @param {*} value
 * @returns {boolean}
 */
function isDssNo(value) {
    const text = String(value ?? '').trim().toLowerCase();
    return text !== '' && !['y', 't'].includes(text[0]);
}

/**
 * - Whether an OpenDSS state value, such as "open", "o", "closed" or "c", is open
 * @param {*} value
 * @returns {boolean}
 */
function isDssOpenWord(value) {
    return String(value ?? '').trim().toLowerCase().startsWith('o');
}

/**
 * - Find the elements of an OpenDSS circuit that the circuit's own settings, commands and switch controls leave open or out of service, as
 *   "<class>.<name>" in lower case. The rules below match what OpenDSSDirect.py 0.9.4 (DSS C-API 0.14.5) does with a line between a source and a
 *   load. Commands run in file order, which is the order of the OMD keys:
 *   - "enabled=no" on an element takes it out of service. So do a later "disable <element>", "edit <element> enabled=no" or
 *     "<element>.enabled=no" command, and the matching "enable" or "enabled=yes" puts it back
 *   - "open <element> <terminal>" opens the element, and a later "close" closes it again. A command that names one conductor leaves the others
 *     connected, so it does not open the element. Enabling an element does not close it
 *   - A SwtControl acts on its switchedobj. Its "state", including one set later by an edit or "<control>.state=" command, works like an open or
 *     close command at its place in the file. Without a state, a "normal" or, failing that, an "action" of open keeps the element open even after a
 *     later close command, while one of closed does not close an opened element. Later edits of "normal" or "action" are not read
 *   - Fuse, Recloser and Relay states are not read. That engine left the line dead for some fuse and recloser settings whose state was closed, so the
 *     editor does not guess what they do
 * @param {Array} features - Feature instances in OMD key order
 * @returns {Set} names of open or disabled elements
 */
function getOpenDssElements(features) {
    const open = new Set();
    const normallyOpen = new Set();
    const disabled = new Map();
    const controls = new Map();
    const target = name => String(name ?? '').trim().toLowerCase();
    const setState = (element, state) => isDssOpenWord(state) ? open.add(element) : open.delete(element);
    // - An edit command, or the "<class>.<name>.<property>=<value>" form, that sets a property of an element
    const edit = (element, property, value) => {
        if (property === 'enabled') {
            disabled.set(element, isDssNo(value));
        } else if (property === 'state' && controls.has(element)) {
            setState(controls.get(element), value);
        }
    };
    for (const feature of features) {
        // - The feeder's "omd" feature holds metadata and has no treeProps
        if (!feature.hasProperty('treeProps', 'meta')) {
            continue;
        }
        const props = feature.getProperties('treeProps');
        const object = String(props.object ?? '').trim().toLowerCase();
        if (object === '!cmd') {
            // - FeatureGraph moves a command's text from "name" to "CMD_command"
            const command = String(props.CMD_command ?? props.name ?? '').trim().toLowerCase();
            const element = target(props['!TARGET']);
            if (!props.hasOwnProperty('!TARGET')) {
                const assignment = /^(.+)\.([^.=\s]+)\s*=\s*(\S+)$/.exec(command);
                if (assignment !== null) {
                    edit(assignment[1], assignment[2], assignment[3]);
                }
            } else if (command === 'open') {
                if (props.cond === undefined || String(props.cond).trim() === '0') {
                    open.add(element);
                }
            } else if (command === 'close') {
                open.delete(element);
            } else if (['enable', 'disable'].includes(command)) {
                disabled.set(element, command === 'disable');
            } else if (command === 'edit') {
                for (const property of ['enabled', 'state']) {
                    if (props.hasOwnProperty(property)) {
                        edit(element, property, props[property]);
                    }
                }
            }
            continue;
        }
        // - An element defined with "new", which the OMD stores as its class and name
        const element = `${object}.${target(props.name)}`;
        if (props.hasOwnProperty('enabled')) {
            disabled.set(element, isDssNo(props.enabled));
        }
        if (object === 'swtcontrol' && props.hasOwnProperty('switchedobj')) {
            const switched = target(props.switchedobj);
            controls.set(element, switched);
            if (props.hasOwnProperty('state')) {
                setState(switched, props.state);
            } else if (isDssOpenWord(props.normal ?? props.action)) {
                normallyOpen.add(switched);
            }
        }
    }
    return new Set([...open, ...normallyOpen, ...[...disabled].filter(([, off]) => off).map(([element]) => element)]);
}

/**
 * - Whether an OpenDSS line, switch or other two-terminal element is out of service: disabled with "enabled=no", or opened by a command or switch
 *   control
 * @param {Object} props - the treeProps of a line feature
 * @param {Set} [openElements] - from getOpenDssElements() for the whole circuit, which also covers the line's own "enabled" setting and any later
 *  command that changes it. Without it, only the line's own "enabled" setting is read
 * @returns {boolean}
 */
function isOpenDssLine(props, openElements = null) {
    if (openElements === null) {
        return props.hasOwnProperty('enabled') && isDssNo(props.enabled);
    }
    const element = `${String(props.object ?? '').trim()}.${String(props.name ?? '').trim()}`.toLowerCase();
    return openElements.has(element);
}
