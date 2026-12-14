"""Data-only feeder imports. No DSS commands are run and no archive members are extracted."""

import copy
import io
import json
import math
import posixpath
import re
import stat
import zipfile
from collections import defaultdict
from xml.etree import ElementTree

from . import dssConvert

FORMATS = {'.zip', '.geojson', '.xml', '.rdf'}
MAX_UPLOAD = 16 * 1024 * 1024
_MAX_ROWS = 100_000


class ImportProblem(ValueError):
    """A validation message suitable for the feeder editor."""


def convert(suffix, payload):
    """Read bytes for one feeder. Return the OpenDSS OMD used by the map and solver."""
    if suffix not in FORMATS or len(payload) > MAX_UPLOAD:
        raise ImportProblem('Choose a SMART-DS ZIP, GeoJSON or CIM XML file up to 16 MiB.')
    try:
        if suffix == '.zip':
            commands = _snapshot(payload)
        elif suffix == '.geojson':
            commands = _geojson(json.loads(payload.decode('utf-8-sig')))
        else:
            commands = _cim(payload.decode('utf-8-sig'))
        if len(commands) > _MAX_ROWS:
            raise ImportProblem('Import a smaller feeder with at most 100,000 records.')
        omd = copy.deepcopy(dssConvert.newFeederWireframe)
        omd['syntax'] = 'DSS'
        if suffix != '.zip':
            omd['coordinateSystem'] = 'EPSG:4326'
        _populate_map(omd, commands)
        return omd
    except ImportProblem:
        raise
    except (AttributeError, IndexError, KeyError, TypeError, ValueError, RecursionError,
            OverflowError, zipfile.BadZipFile, ElementTree.ParseError) as error:
        raise ImportProblem('Cannot read this feeder. Check the file format and required fields in the editor guide.') from error


def _populate_map(omd, commands):
    """Create real bus records, including terminals without explicit coordinates."""
    from omf.solvers import geo
    coords = {row['bus']: row for row in commands if row['!CMD'] == 'setbusxy'}
    commands = [row for row in commands if row['!CMD'] != 'setbusxy']
    commands.append({'!CMD': 'makebuslist'})
    try:
        tree = omd['tree'] = dssConvert.evilDssTreeToGldTree(commands)
    except Exception as error:
        raise ImportProblem('Check DSS equipment names and terminal connections.') from error
    buses = {}
    for row in tree.values():
        if row['object'] == '!CMD':
            continue
        if 'parent' in row and row['object'] == 'capcontrol':
            row['element'] = row.pop('parent')
        for key in row:
            if key in ('from', 'parent') or re.fullmatch('to[0-9]*', key):
                name = _name(row[key])
                bus = buses.setdefault(name, {'object': 'bus', 'name': name})
                if name in coords:
                    bus.update(longitude=coords[name]['x'], latitude=coords[name]['y'])
    for bus in buses.values():
        tree[str(len(tree) + 1)] = bus
    # SMART-DS locates buses but not customer icons. Keep those icons close to
    # their actual bus and place fuses at the midpoint of the monitored line.
    unplaced = [row for row in tree.values() if 'latitude' not in row]
    geo.insert_wgs84_coordinates(omd)
    lines = {'line.' + row['name']: row for row in tree.values() if row['object'] == 'line'}
    for index, row in enumerate(unplaced):
        parent = buses.get(row.get('parent'))
        line = lines.get(row.get('monitoredobj'))
        if parent:
            row['latitude'] = float(parent['latitude']) + .00012 * math.sin(index * 2.4)
            row['longitude'] = float(parent['longitude']) + .00012 * math.cos(index * 2.4)
        elif line:
            for field in ('latitude', 'longitude'):
                row[field] = sum(float(buses[line[end]][field]) for end in ('from', 'to')) / 2
    for row in tree.values():
        row.pop('geo_py_validation_status', None)


def _number(value, field, positive=False):
    try:
        number = float(value)
        if isinstance(value, bool) or not math.isfinite(number) or (positive and number <= 0):
            raise ValueError
        return number
    except (ValueError, TypeError, OverflowError) as error:
        raise ImportProblem(f'Check the numeric {field} values.') from error


def _name(value):
    """Unquoted names that are safe as both map keys and individual DSS tokens."""
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,160}', value) or value.lower() in {
            '__proto__', 'constructor', 'prototype', 'hasownproperty'}:
        raise ImportProblem('Use unique equipment and bus names with letters, digits, underscores or hyphens.')
    return value.lower()


def _coordinates(pair):
    if not isinstance(pair, (tuple, list)) or len(pair) < 2:
        raise ImportProblem('Provide a longitude and latitude pair for each coordinate.')
    lon, lat = _number(pair[0], 'longitude'), _number(pair[1], 'latitude')
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise ImportProblem('Supply WGS84 longitude and latitude in decimal degrees.')
    return lon, lat


def _single_voltage(buses, equipment):
    """Build one balanced three-phase circuit. Impedances here are totals, not per length."""
    sources = [item for item in equipment if item[0] == 'source']
    if len(sources) != 1:
        raise ImportProblem('Provide exactly one source with its nominal line-to-line kV.')
    _, name, terminals, props = sources[0]
    kv = _number(props.get('kv'), 'source kV', positive=True)
    commands = [{'!CMD': 'new', 'object': 'circuit.source_' + name, 'bus1': terminals[0], 'basekv': str(kv)}]
    defined = set()
    for kind, name, terminals, props in equipment:
        if name in defined:
            raise ImportProblem('Equipment names must be unique ignoring case.')
        defined.add(name)
        if any(bus not in buses for bus in terminals) or len(set(terminals)) != len(terminals):
            raise ImportProblem('Each connection must refer to distinct, defined buses.')
        if _number(props.get('phases', 3), 'phases') != 3:
            raise ImportProblem('This feeder format supports balanced three-phase equipment only.')
        if _number(props.get('kv', kv), 'equipment kV') != kv:
            raise ImportProblem('This feeder format supports a single nominal voltage.')
        if kind == 'source':
            continue
        row = {'!CMD': 'new', 'bus1': terminals[0], 'phases': '3'}
        if kind == 'load':
            row.update(object='load.' + name, kv=str(kv), kw=str(_number(props.get('kw'), 'load kW')),
                       kvar=str(_number(props.get('kvar'), 'load kvar')))
            if 'position' in props:
                row['longitude'], row['latitude'] = _coordinates(props['position'])
        else:
            row.update(object='line.' + name, bus2=terminals[1])
            if kind == 'switch':
                row.update(switch='yes')
            else:
                r, x = (_number(props.get(field), field) for field in ('r_ohm', 'x_ohm'))
                if r < 0 or (r == 0 and x == 0):
                    raise ImportProblem('Check line impedance. Each line needs nonnegative resistance and nonzero impedance.')
                row.update(length='1', units='none', r1=str(r), x1=str(x), c1='0', c0='0')
        commands.append(row)
        if kind == 'switch':
            if not isinstance(props.get('open'), bool):
                raise ImportProblem('Supply an explicit boolean open state for each switch.')
            if props['open']:
                commands.append({'!CMD': 'open', 'object': row['object'], 'term': '1'})
    for bus, point in buses.items():
        if point is not None:
            commands.append({'!CMD': 'setbusxy', 'bus': bus, 'x': str(point[0]), 'y': str(point[1])})
    if not any(row.get('bus2') for row in commands):
        raise ImportProblem('Provide at least one feeder connection.')
    return commands


def _geojson(data):
    if data.get('type') != 'FeatureCollection' or not isinstance(data.get('features'), list):
        raise ImportProblem('Choose a GeoJSON FeatureCollection of feeder equipment.')
    buses, points, equipment = {}, {}, []
    for feature in data['features']:
        props, geometry = feature['properties'], feature['geometry']
        kind = props.get('object')
        expected_geometry = {'source': 'Point', 'bus': 'Point', 'load': 'Point',
                             'line': 'LineString', 'switch': 'LineString'}
        if kind not in expected_geometry or geometry['type'] != expected_geometry[kind]:
            raise ImportProblem('Use source, bus and load points and line and switch LineStrings.')
        if kind in ('source', 'bus'):
            name = _name(props['name'])
            if name in buses:
                raise ImportProblem('Bus names must be unique ignoring case.')
            point = _coordinates(geometry['coordinates'])
            buses[name] = point
            points[point] = name if point not in points else None
    for feature in data['features']:
        props, coords = feature['properties'], feature['geometry']['coordinates']
        kind, name = props['object'], _name(props['name'])
        if kind == 'bus':
            continue
        if kind == 'source':
            terminals = [name]
        elif kind == 'load':
            props = dict(props, position=coords)
            terminals = [_name(props['bus'])]
        else:
            terminals = []
            for field, endpoint in (('from', coords[0]), ('to', coords[-1])):
                point = _coordinates(endpoint)
                if field not in props and points.get(point) is None:
                    raise ImportProblem('Declare from and to when line endpoints do not match unique bus points.')
                terminals.append(_name(props.get(field, points.get(point))))
        equipment.append((kind, name, terminals, props))
    return _single_voltage(buses, equipment)


_RDF = '{http://www.w3.org/1999/02/22-rdf-syntax-ns#}'


def _cim(text):
    """Read a single RDF/XML document. Resolve references by RDF identifier, never by label."""
    if re.search(r'<!\s*(DOCTYPE|ENTITY)', text, re.I) or '\0' in text:
        raise ImportProblem('CIM files cannot contain DTDs or entity declarations.')
    root = ElementTree.fromstring(text)
    if len(root) > _MAX_ROWS:
        raise ImportProblem('Import a smaller CIM file with at most 100,000 records.')
    if root.tag != _RDF + 'RDF':
        raise ImportProblem('Expected a distribution CIM RDF/XML document.')
    objects = {}
    for element in root:
        key = (element.get(_RDF + 'ID') or element.get(_RDF + 'about', '')).lstrip('#')
        kind = element.tag.split('}')[-1]
        if not key or key in objects:
            raise ImportProblem('Each CIM object needs a distinct RDF identifier.')
        fields = {}
        for child in element:
            field = child.tag.split('}')[-1].split('.')[-1]
            fields[field] = child.get(_RDF + 'resource', child.text or '').strip().lstrip('#')
        objects[key] = kind, fields

    terminals, locations = defaultdict(list), defaultdict(list)
    labels, voltages = {}, {}
    for key, (kind, fields) in objects.items():
        if kind == 'Terminal':
            if fields.get('phases', 'ABC').split('.')[-1] not in ('ABC', 'ABCN'):
                raise ImportProblem('This distribution CIM import requires three-phase terminals.')
            if fields.get('connected', 'true').lower() not in ('true', '1'):
                raise ImportProblem('Use connected terminals and model open switches with Switch.open.')
            bus = fields.get('ConnectivityNode') or fields['TopologicalNode']
            terminals[fields['ConductingEquipment']].append((int(fields.get('sequenceNumber', 0)), bus))
        elif kind in ('ConnectivityNode', 'TopologicalNode'):
            labels[key] = _name(fields.get('name') or key)
        elif kind == 'PositionPoint':
            locations[fields['Location']].append((int(fields.get('sequenceNumber', 0)),
                                                 _coordinates((fields['xPosition'], fields['yPosition']))))
        elif kind == 'BaseVoltage':
            voltages[key] = _number(fields['nominalVoltage'], 'BaseVoltage', positive=True)

    kinds = {'EnergySource': 'source', 'ExternalNetworkInjection': 'source', 'ACLineSegment': 'line',
             'EnergyConsumer': 'load', 'ConformLoad': 'load', 'NonConformLoad': 'load',
             'Switch': 'switch', 'Breaker': 'switch', 'LoadBreakSwitch': 'switch', 'Disconnector': 'switch'}
    equipment, buses, used = [], {}, set()
    if len(set(voltages.values())) > 1:
        raise ImportProblem('This distribution CIM import supports a single BaseVoltage.')
    for key, ends in terminals.items():
        tag, fields = objects[key]
        if tag == 'BusbarSection':
            continue
        kind = kinds.get(tag)
        if fields.get('inService', 'true').lower() not in ('true', '1'):
            raise ImportProblem('Remove out-of-service equipment before importing the distribution feeder.')
        if not kind or len(ends) != (2 if kind in ('line', 'switch') else 1):
            raise ImportProblem('Unsupported CIM equipment or terminal count. Use the single-voltage distribution profile.')
        ends.sort(key=lambda pair: pair[0])
        connections = []
        positions = sorted(locations.get(fields.get('Location'), []))
        for i, (_, node) in enumerate(ends):
            label = labels[node]
            if node not in used and label in buses:
                raise ImportProblem('CIM bus names must be unique ignoring case.')
            used.add(node)
            direct = locations.get(objects[node][1].get('Location'), [])
            buses.setdefault(label, None)
            if len(direct) == 1:
                buses[label] = direct[0][1]
            elif buses[label] is None and len(positions) >= len(ends) and kind != 'load':
                buses[label] = positions[0 if i == 0 else -1][1]
            connections.append(label)
        props = {}
        if kind == 'source':
            base = fields.get('BaseVoltage') or objects[ends[0][1]][1].get('BaseVoltage')
            props['kv'] = fields.get('nominalVoltage', voltages.get(base))
            if not base and 'nominalVoltage' not in fields and len(voltages) == 1:
                props['kv'] = next(iter(voltages.values()))
        elif kind == 'load':
            if len(positions) == 1:
                props['position'] = positions[0][1]
            # The CGMES profile gives EnergyConsumer.p and q in MW and MVAr.
            for field, unit in [('p', 'kw'), ('q', 'kvar')]:
                props[unit] = _number(fields.get(field, fields.get(field + 'fixed')), field) * 1000
        elif kind == 'line':
            props.update(r_ohm=fields.get('r'), x_ohm=fields.get('x'))
        else:
            state = fields.get('open', fields.get('normalOpen', '')).lower()
            if state in ('true', '1', 'false', '0'):
                props['open'] = state in ('true', '1')
        equipment.append((kind, _name(fields.get('name') or key), connections, props))
    if any(tag in kinds and key not in terminals for key, (tag, _) in objects.items()):
        raise ImportProblem('Missing CIM terminals. Include all connections in the same RDF/XML file.')
    return _single_voltage(buses, equipment)


# Only declarative equipment and static electrical settings can reach the generated DSS.
# Accepting arbitrary DSS statements, model libraries or file-valued properties here
# would allow them to run later when a user runs a study.
_CLASSES = set('''circuit vsource linecode linegeometry linespacing wiredata cndata tsdata
    xfmrcode line transformer regcontrol capcontrol capacitor reactor load generator pvsystem
    fuse recloser relay swtcontrol'''.split())
_PROPERTIES = set('''object phases nphases nconds cond wire wires cncables tscables x h reduce spacing
    gmrunits gmrac diamrad diam diameter radius radunits capradius rac rdc runits normamps emergamps
    epsr inslayer diains diacable k diastrand gmrstrand rstrand diashield tapelayer tapelap
    bus bus1 bus2 buses basekv kv pu angle frequency basefreq mvasc3 mvasc1 isc3 isc1 x1r1 x0r0
    r1 x1 r0 x0 c1 c0 b1 b0 z1 z0 rg xg rho rmatrix xmatrix cmatrix units length linecode
    switch geometry enabled faultrate pctperm repair like seasons ratings sub subname
    windings wdg conn conns kva kvas kvs tap taps %r %rs %loadloss %noloadloss %imag
    xhl xht xlt x12 x13 x23 xscarray maxtap mintap numtaps normhkva emerghkva
    rneut xneut bank xfmrcode ppm_antifloat leadlag thermal n m flrise hsrise
    kw kvar pf model status vminpu vmaxpu vlowpu kvln kvll class zipv numcust
    delta irradiance pmpp %pmpp %cutin %cutout temperature
    transformer winding vreg band ptratio ptphase ctprim r x delay reversible
    tapdelay maxtapchange inverse nofollow reversevreg revband revr revx
    element terminal capacitor type ctratio onsetting offsetting delayoff
    deadtime voltoverride vmax vmin ctphase monitoredobj monitoredterm switchedobj
    switchedterm ratedcurrent action state normal shots recloseintervals phasetrip
    groundtrip phaseinst groundinst numsteps states uf harmonic %seriesrl'''.split())
_PROFILE_KEYS = {'daily', 'yearly', 'duty', 'tdaily', 'tyearly', 'tduty'}


def _member_path(name):
    """Return a canonical archive key. Resolve only in-memory references within the ZIP."""
    name = name.replace('\\', '/').casefold()
    if not name or name.startswith('/') or ':' in name or any(ord(c) < 32 for c in name):
        raise ImportProblem('Use relative paths inside the ZIP.')
    return name


def _snapshot(payload):
    commands, coords, visited = [], {}, set()
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        files = {}
        if len(archive.filelist) > 1024 or sum(m.file_size for m in archive.filelist) > 64 * 1024 * 1024:
            raise ImportProblem('Limit the ZIP to 1,024 entries and 64 MiB uncompressed.')
        for member in archive.filelist:
            key = _member_path(member.orig_filename)
            if ('..' in key.split('/') or stat.S_ISLNK(member.external_attr >> 16) or member.flag_bits & 1
                    or member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)):
                raise ImportProblem('Use regular, unencrypted files without traversal paths in the ZIP.')
            if member.is_dir():
                continue
            key = posixpath.normpath(key)
            if key in files:
                raise ImportProblem('The ZIP has duplicate file names ignoring case.')
            files[key] = member
        masters = [key for key in files if posixpath.basename(key) == 'master.dss']
        if len(masters) != 1:
            raise ImportProblem('Zip one feeder directory containing exactly one Master.dss.')

        def read(key, depth=0, coordinates=False):
            if key in visited or depth > 16:
                raise ImportProblem('Repeated, cyclic or deeply nested feeder file references.')
            if key not in files or not key.endswith(('.dss', '.txt', '.csv')):
                raise ImportProblem('A referenced DSS or coordinate file is missing from the ZIP.')
            visited.add(key)
            text = archive.read(files[key]).decode('utf-8-sig')
            if coordinates:
                for line in text.splitlines():
                    line = line.split('!')[0].strip()
                    if line:
                        name, x, y = re.split(r'[,\s]+', line)
                        _add_position(coords, name, x, y)
                return
            for line in _logical_lines(text):
                verb, *args = line.split(None, 1)
                if verb.lower() in ('redirect', 'buscoords'):
                    path = _member_path(args[0].strip('()\'" '))
                    target = posixpath.normpath(posixpath.join(posixpath.dirname(key), path))
                    if target.startswith('../') or target == '..':
                        raise ImportProblem('A reference points outside the feeder ZIP.')
                    read(target, depth + 1, verb.lower() == 'buscoords')
                else:
                    _snapshot_row(line, commands, coords)
                if len(commands) + len(coords) > _MAX_ROWS:
                    raise ImportProblem('Choose a smaller feeder.')
        read(masters[0])
    objects = [row['object'] for row in commands if row['!CMD'] == 'new']
    if len(objects) != len(set(objects)):
        raise ImportProblem('Each DSS object must be declared only once.')
    if sum(name.startswith('circuit.') for name in objects) != 1:
        raise ImportProblem('The snapshot needs exactly one circuit.')
    if not any(name.startswith(('line.', 'transformer.')) for name in objects):
        raise ImportProblem('No lines or transformers were imported.')
    for name, (x, y) in coords.items():
        commands.append({'!CMD': 'setbusxy', 'bus': name, 'x': str(x), 'y': str(y)})
    return commands


def _add_position(coords, name, x, y):
    name = _name(name.strip('"\''))
    if len(coords) >= _MAX_ROWS:
        raise ImportProblem('Choose a smaller feeder.')
    if name in coords:
        raise ImportProblem('The ZIP contains duplicate bus coordinates.')
    coords[name] = _number(x, 'bus X'), _number(y, 'bus Y')


def _logical_lines(text):
    chunks = []
    for raw in text.splitlines():
        line = dssConvert._DSS_COMMENT.sub(lambda match: match.group(1) or '', raw).strip()
        if not line:
            continue
        if line.startswith('~'):
            if not chunks:
                raise ImportProblem('Unexpected DSS continuation.')
            chunks.append(line[1:])
        else:
            if chunks:
                yield ' '.join(chunks)
            chunks = [line]
    if chunks:
        yield ' '.join(chunks)


def _snapshot_row(line, commands, coords, conductor=False):
    verb = line.split(None, 1)[0].lower()
    if verb in ('clear', 'clearall', 'makebuslist', 'calcvoltagebases', 'solve', 'export', 'show', 'plot'):
        return
    if verb not in ('new', 'edit', 'set', 'open', 'close', 'setbusxy'):
        raise ImportProblem('Unsupported DSS statement. Include only snapshot equipment and relative Redirects.')
    if re.match(r'''(?i)(new|edit)\s+(object\s*=\s*)?["']?(loadshape|monitor|energymeter)\.''', line):
        return
    if len(line) > 32768:
        raise ImportProblem('Split large DSS declarations into separate equipment records.')
    if not conductor and verb in ('new', 'edit') and re.search(r'(?i)\scond\s*=', line):
        # Each conductor has its own wire and spacing assignment. A dict would retain only the last one.
        line = re.sub(r'(?i)\s+(?=cond\s*=)', '\n~ ', line)
        first, *conductors = line.split('\n~ ')
        target = dssConvert.dssToTree(first, is_path=False)[0]['object']
        if not target.startswith('linegeometry.'):
            raise ImportProblem('Unsupported conductor assignment.')
        _snapshot_row(first, commands, coords)
        for conductor in conductors:
            _snapshot_row('edit ' + target + ' ' + conductor, commands, coords, conductor=True)
        return
    for row in dssConvert.dssToTree(line, is_path=False):
        if verb == 'setbusxy':
            _add_position(coords, row['bus'], row['x'], row['y'])
            continue
        if verb == 'set':
            row = {k: v for k, v in row.items() if k in ('!CMD', 'voltagebases')}
            if len(row) == 1:
                continue
        else:
            kind, _, name = row['object'].partition('.')
            if kind not in _CLASSES or not re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_./#:()-]{0,159}', name) or '..' in name:
                raise ImportProblem('Unrecognized DSS equipment type or unsupported name.')
            if name in ('__proto__', 'constructor', 'prototype'):
                raise ImportProblem('Reserved equipment name.')
            for key in _PROFILE_KEYS:
                row.pop(key, None)
            if row['!CMD'] == 'edit' and len(row) == 2:
                continue
            if row['!CMD'] == 'new':
                if kind == 'circuit':
                    row.setdefault('bus1', 'sourcebus')
                if ((kind == 'line' and not ('bus1' in row and 'bus2' in row))
                        or (kind == 'transformer' and 'buses' not in row)
                        or (kind == 'load' and 'bus1' not in row and 'bus' not in row)):
                    raise ImportProblem('Each line, transformer and load needs its terminal buses.')
            elif any(key in row for key in ('bus', 'buses', 'bus1', 'bus2')):
                raise ImportProblem('Declare DSS bus connections on the equipment itself.')
            if kind == 'load' and verb == 'new' and not ('kw' in row or 'kva' in row):
                raise ImportProblem('Snapshot loads need explicit kW or kVA ratings.')
        for key, value in row.items():
            if key == '!CMD':
                continue
            if key in ('kw', 'kvar', 'kva', 'kv', 'basekv', 'length', 'pu'):
                _number(value, key, positive=key in ('kv', 'basekv'))
            if key not in _PROPERTIES and key not in ('term', 'cond', 'voltagebases'):
                raise ImportProblem('Unsupported DSS property. Use static feeder equipment and inline numeric data.')
            if not re.fullmatch(r"""[a-zA-Z0-9_.+%/#:,\-\s\[\]()|'"]+""", value) or '..' in value:
                raise ImportProblem('DSS property values must be plain values or inline arrays.')
        commands.append(row)
