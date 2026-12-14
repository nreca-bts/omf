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
 * - Find the elements of an OpenDSS circuit that the circuit's own commands and switch controls leave open, as "<class>.<name>" in lower case. The
 *   rules below match what OpenDSSDirect.py 0.9.4 (DSS C-API 0.14.5) does with a line between a source and a load:
 *   - "open <element> <terminal>" opens the element, and a later "close" closes it again. A command that names one conductor leaves the others
 *     connected, so it does not open the element. Commands run in file order, which is the order of the OMD keys
 *   - A SwtControl acts on its switchedobj. Its "state" works like a command at its place in the file. Without a state, a "normal" or, failing that,
 *     an "action" of open keeps the element open even after a later close command, while one of closed does not close an opened element
 *   - Fuse, Recloser and Relay states are not read. That engine left the line dead for some fuse and recloser settings whose state was closed, so the
 *     editor does not guess what they do
 * @param {Array} features - Feature instances in OMD key order
 * @returns {Set} names of open elements
 */
function getOpenDssElements(features) {
    const open = new Set();
    const normallyOpen = new Set();
    const target = name => String(name ?? '').trim().toLowerCase();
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
            if (!['open', 'close'].includes(command) || !props.hasOwnProperty('!TARGET')) {
                continue;
            }
            const element = target(props['!TARGET']);
            if (command === 'open') {
                if (props.cond === undefined || String(props.cond).trim() === '0') {
                    open.add(element);
                }
            } else {
                open.delete(element);
            }
        } else if (object === 'swtcontrol' && props.hasOwnProperty('switchedobj')) {
            const element = target(props.switchedobj);
            if (props.hasOwnProperty('state')) {
                if (isDssOpenWord(props.state)) {
                    open.add(element);
                } else {
                    open.delete(element);
                }
            } else if (isDssOpenWord(props.normal ?? props.action)) {
                normallyOpen.add(element);
            }
        }
    }
    return new Set([...open, ...normallyOpen]);
}

/**
 * - Whether an OpenDSS line, switch or other two-terminal element is out of service: disabled with "enabled=no", or opened by a command or switch
 *   control
 * @param {Object} props - the treeProps of a line feature
 * @param {Set} openElements - from getOpenDssElements()
 * @returns {boolean}
 */
function isOpenDssLine(props, openElements) {
    if (props.hasOwnProperty('enabled') && isDssNo(props.enabled)) {
        return true;
    }
    const element = `${String(props.object ?? '').trim()}.${String(props.name ?? '').trim()}`.toLowerCase();
    return openElements.has(element);
}
