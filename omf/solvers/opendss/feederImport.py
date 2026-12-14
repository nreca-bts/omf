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
        geographic = suffix != '.zip'
        if suffix == '.zip':
            commands = _snapshot(payload)
        elif suffix == '.geojson':
            commands = _geojson(json.loads(payload.decode('utf-8-sig')))
        else:
            commands, geographic = _cim(payload.decode('utf-8-sig'))
        if len(commands) > _MAX_ROWS:
            raise ImportProblem('Import a smaller feeder with at most 100,000 records.')
        omd = copy.deepcopy(dssConvert.newFeederWireframe)
        omd['syntax'] = 'DSS'
        if geographic:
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


def _shown(value):
    """Quote a short file value in an error message only when it is plainly safe to repeat."""
    return f' "{value}"' if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,40}', value) else ''


def _fmt(value):
    return format(value, '.10g')


# OpenDSS node numbers for phase letters. Node 0 is the grounded neutral. The two legs
# of a center-tapped (split-phase) secondary use nodes 1 and 2, as in OpenDSS models.
_PHASE_NODES = {'A': (1,), 'B': (2,), 'C': (3,), 'N': (0,), 's1': (1,), 's2': (2,), 's12': (1, 2)}
_PHASE_LETTERS = {1: 'A', 2: 'B', 3: 'C'}
_ABC = (1, 2, 3)
_SQRT3 = math.sqrt(3)
# Both formats give shunt susceptance. OpenDSS takes capacitance in nF, which needs the
# system frequency. OMF feeders, like OpenDSS itself, default to 60 Hz.
_NANOFARADS_PER_SIEMENS = 1e9 / (2 * math.pi * 60)
_EQUIPMENT = ('source', 'line', 'transformer', 'load', 'capacitor')


def _phase_letters(value, label):
    """GeoJSON phases: the letters A, B and C, optionally followed by N. The number 3 means ABC."""
    if value is None:
        return _ABC
    if isinstance(value, (int, float, str)) and not isinstance(value, bool):
        try:
            if float(value) == 3:
                return _ABC
        except ValueError:
            pass
    if isinstance(value, str) and re.fullmatch(r'[ABCabc]{1,3}[Nn]?', value):
        letters = value.upper().rstrip('N')
        if len(set(letters)) == len(letters):
            return tuple(sorted(_PHASE_NODES[letter][0] for letter in letters))
    raise ImportProblem(f'{label} has unknown phases{_shown(value)}. Give phases as the letters A, B and C, '
                        'such as "ABC", "AC" or "B".')


def _bus(bus, nodes):
    """DSS terminal. Three-phase ABC connections keep the bare bus name, which OpenDSS reads as .1.2.3."""
    nodes = tuple(nodes)
    return bus if nodes == _ABC else bus + ''.join(f'.{node}' for node in nodes)


def _phases(nodes):
    return {node for node in nodes if node}


class _Feeder:
    """Equipment from one GeoJSON or CIM file. It is checked as a whole before any DSS is written.

    Items are dicts with a kind (source, line, transformer, load, capacitor, linecode or regcontrol),
    a validated name and a label for messages. Every terminal names a bus and its OpenDSS nodes.
    """

    def __init__(self):
        self.points = {}
        self.items = []
        self.declared = []

    def add(self, item):
        """Add equipment. Transformer windings may carry kv_bus, the nominal kV of the bus they connect."""
        for winding in item.get('windings', ()):
            kv = winding.pop('kv_bus', None)
            if kv:
                self.declare(winding['bus'], kv, item['label'])
        self.items.append(item)
        return item

    def declare(self, bus, kv, label):
        """Record a nominal line-to-line kV at a bus, from a source, rating, transformer end or BaseVoltage."""
        self.declared.append((bus, kv, label))


def _terminals(item):
    kind = item['kind']
    if kind == 'line':
        return [(bus, item['nodes']) for bus in item['buses']]
    if kind == 'transformer':
        return [(winding['bus'], winding['nodes']) for winding in item['windings']]
    if kind in ('source', 'load', 'capacitor'):
        return [(item['bus'], item['nodes'])]
    return []


def _dss_commands(feeder):
    """Check names, connections, phases and voltage levels. Return DSS commands for the whole feeder."""
    sources = [item for item in feeder.items if item['kind'] == 'source']
    if len(sources) != 1:
        raise ImportProblem('Provide exactly one source with its nominal line-to-line kV.')
    names = defaultdict(set)
    for item in feeder.items:
        group = 'equipment' if item['kind'] in _EQUIPMENT else item['kind']
        if item['name'] in names[group]:
            raise ImportProblem('Equipment names must be unique ignoring case.')
        names[group].add(item['name'])
        buses = [bus for bus, _ in _terminals(item)]
        if any(bus not in feeder.points for bus in buses) or (item['kind'] == 'line' and buses[0] == buses[1]):
            if item['kind'] == 'transformer':
                raise ImportProblem(f'{item["label"]} is dangling: connect each end to a defined bus.')
            raise ImportProblem('Each connection must refer to distinct, defined buses.')
        if item['kind'] == 'transformer' and buses[0] in buses[1:]:
            raise ImportProblem(f'{item["label"]} must connect different buses on its two sides.')
    if not any(item['kind'] in ('line', 'transformer') for item in feeder.items):
        raise ImportProblem('Provide at least one feeder connection.')
    _check_phases(feeder, sources[0])
    levels, legs = _voltage_levels(feeder)
    commands = []
    for item in feeder.items:
        commands.extend(_item_commands(item, levels, legs))
    bases = set(levels.values()) | {leg * _SQRT3 for leg in legs.values()}
    # One base per voltage level lets calcvoltagebases give each bus its nominal kV. A center-tapped
    # secondary also gets its leg voltage times sqrt(3), so its 120 V legs read 1.0 per unit.
    commands.append({'!CMD': 'set', 'voltagebases': '[' + ', '.join(
        _fmt(round(kv, 6)) for kv in sorted(bases, reverse=True)) + ']'})
    for bus, point in feeder.points.items():
        if point is not None:
            commands.append({'!CMD': 'setbusxy', 'bus': bus, 'x': str(point[0]), 'y': str(point[1])})
    return commands


def _check_phases(feeder, source):
    """Find the phases that reach each bus from the source, then check every connection against them.

    A line delivers its phases when they all reach one end. A transformer delivers its other windings'
    phases when one winding's phases all reach its bus. This also finds islands and dangling transformers.
    """
    available = defaultdict(set)
    available[source['bus']] = set(_ABC)
    links, at_bus = [], defaultdict(list)
    for item in feeder.items:
        if item['kind'] in ('line', 'transformer'):
            link = [(bus, _phases(nodes)) for bus, nodes in _terminals(item)]
            for bus, _ in link:
                at_bus[bus].append(len(links))
            links.append(link)
    queue = [source['bus']]
    while queue:
        bus = queue.pop()
        for index in at_bus[bus]:
            link = links[index]
            if not any(here == bus and phases and phases <= available[here] for here, phases in link):
                continue
            for other, phases in link:
                if not phases <= available[other]:
                    available[other] |= phases
                    queue.append(other)
    for item in feeder.items:
        for bus, nodes in _terminals(item):
            if not available[bus]:
                if item['kind'] == 'transformer':
                    raise ImportProblem(f'{item["label"]} is dangling: bus "{bus}" has no path to the source.')
                raise ImportProblem(f'{item["label"]} at bus "{bus}" is not connected to the source.')
            missing = sorted(_phases(nodes) - available[bus])
            if missing:
                letter = _PHASE_LETTERS[missing[0]]
                raise ImportProblem(f'{item["label"]} uses phase {letter} at bus "{bus}", but phase {letter} '
                                    'does not reach that bus from the source.')


def _voltage_levels(feeder):
    """Group buses joined by lines and switches. Each group has one nominal line-to-line kV.

    Only transformers join different voltages. Return the kV of every bus and the leg kV of
    buses on center-tapped secondaries.
    """
    def close(a, b):
        return math.isclose(a, b, rel_tol=1e-3)

    parent = {}

    def find(bus):
        parent.setdefault(bus, bus)
        while parent[bus] != bus:
            parent[bus] = parent[parent[bus]]
            bus = parent[bus]
        return bus

    level = {}
    for bus, kv, label in feeder.declared:
        if bus in level and not close(level[bus][0], kv):
            other_kv, other = level[bus]
            raise ImportProblem(f'Voltage mismatch at bus "{bus}": {label} is {kv:g} kV but {other} is {other_kv:g} kV. '
                                'Connect different voltages through a transformer.')
        level.setdefault(bus, (kv, label))
    for item in feeder.items:
        if item['kind'] != 'line':
            continue
        first, second = (find(bus) for bus in item['buses'])
        if first == second:
            continue
        a, b = level.get(first), level.get(second)
        if a and b and not close(a[0], b[0]):
            raise ImportProblem(f'Voltage mismatch across {item["label"]}: bus "{item["buses"][0]}" is {a[0]:g} kV and '
                                f'bus "{item["buses"][1]}" is {b[0]:g} kV. Lines and switches cannot change voltage; '
                                'use a transformer between voltage levels.')
        parent[second] = first
        level[first] = a or b
        level.pop(second, None)
    levels, legs = {}, {}
    for item in feeder.items:
        for bus, _ in _terminals(item):
            if find(bus) not in level:
                raise ImportProblem(f'Bus "{bus}" has no nominal voltage. Give kv on a bus, line, load or transformer '
                                    'end in its section, or a BaseVoltage in CIM.')
            levels[bus] = level[find(bus)][0]
    for item in feeder.items:
        for winding in item.get('windings', ()):
            if winding.get('leg'):
                legs[find(winding['bus'])] = winding['kv']
    return levels, {bus: legs[find(bus)] for bus in levels if find(bus) in legs}


def _shunt_kv(item, kv, leg):
    """Rated kV of a load or capacitor branch: line-to-line across two phases, line-to-neutral otherwise."""
    across = item['conn'] == 'delta' or len(item['nodes']) > 1
    if leg:
        return 2 * leg if across else leg
    return kv if across else kv / _SQRT3


def _shunt_phases(item):
    count = len(item['nodes'])
    if item['conn'] == 'delta':
        return 3 if count == 3 else 1
    return 1 if item.get('single') else count


def _item_commands(item, levels, legs):
    kind, name = item['kind'], item['name']
    if kind == 'source':
        row = {'!CMD': 'new', 'object': 'circuit.source_' + name, 'bus1': item['bus'], 'basekv': _fmt(item['kv'])}
        for field in ('pu', 'angle', 'r1', 'x1', 'r0', 'x0'):
            if field in item:
                row[field] = _fmt(item[field])
        return [row]
    if kind == 'linecode':
        return [{'!CMD': 'new', 'object': 'linecode.' + name, **item['props']}]
    if kind == 'line':
        (first, second), nodes = item['buses'], item['nodes']
        row = {'!CMD': 'new', 'bus1': _bus(first, nodes), 'phases': str(len(nodes)), 'object': 'line.' + name,
               'bus2': _bus(second, nodes)}
        if item.get('switch'):
            row['switch'] = 'yes'
            return [row] + ([{'!CMD': 'open', 'object': row['object'], 'term': '1'}] if item['open'] else [])
        row.update(item['props'])
        return [row]
    if kind == 'transformer':
        windings = item['windings']
        row = {'!CMD': 'new', 'object': 'transformer.' + name, 'phases': str(item['phases']),
               'windings': str(len(windings))}
        for field, values in (('buses', [_bus(w['bus'], w['nodes']) for w in windings]),
                              ('conns', [w['conn'] for w in windings]),
                              ('kvs', [_fmt(w['kv']) for w in windings]),
                              ('kvas', [_fmt(w['kva']) for w in windings]),
                              ('%rs', [_fmt(w['r_pct']) for w in windings])):
            row[field] = '[' + ', '.join(values) + ']'
        for field in ('xhl', 'xht', 'xlt', '%noloadloss', '%imag'):
            if field in item:
                row[field] = _fmt(item[field])
        if item.get('leadlag'):
            row['leadlag'] = item['leadlag']
        rows = [row]
        taps = item.get('taps', {})
        default_range = all(math.isclose(maximum, 1.1) and math.isclose(minimum, .9) and steps == 32
                            for maximum, minimum, steps in item.get('tap_range', {}).values())
        if taps and default_range:
            row['taps'] = '[' + ', '.join(_fmt(taps.get(i, 1)) for i in range(1, len(windings) + 1)) + ']'
        else:
            # A tap outside the default 0.9-1.1 range would be clipped, so give the range first.
            for winding, tap in sorted(taps.items()):
                maximum, minimum, steps = item['tap_range'][winding]
                rows.append({'!CMD': 'edit', 'object': row['object'], 'wdg': str(winding), 'maxtap': _fmt(maximum),
                             'mintap': _fmt(minimum), 'numtaps': str(steps), 'tap': _fmt(tap)})
        return rows
    if kind == 'regcontrol':
        return [{'!CMD': 'new', 'object': 'regcontrol.' + name, 'transformer': item['transformer'],
                 'winding': str(item['winding']), **item['props']}]
    bus, nodes = item['bus'], item['nodes']
    kv = item.get('kv') or _shunt_kv(item, levels[bus], legs.get(bus))
    row = {'!CMD': 'new', 'bus1': _bus(bus, nodes), 'phases': str(_shunt_phases(item)), 'object': f'{kind}.{name}',
           'kv': _fmt(kv)}
    if kind == 'load':
        row.update(kw=_fmt(item['kw']), kvar=_fmt(item['kvar']))
    else:
        row['kvar'] = _fmt(item['kvar'])
    if item['conn'] == 'delta':
        row['conn'] = 'delta'
    row.update(item.get('props', {}))
    if 'position' in item:
        row['longitude'], row['latitude'] = item['position']
    return [row]


_GEOMETRY = {'source': 'Point', 'bus': 'Point', 'load': 'Point',
             'line': 'LineString', 'switch': 'LineString', 'transformer': 'LineString'}


def _geojson(data):
    """Read the feeder GeoJSON schema in the editor guide. Coordinates are WGS84 longitude and latitude."""
    if data.get('type') != 'FeatureCollection' or not isinstance(data.get('features'), list):
        raise ImportProblem('Choose a GeoJSON FeatureCollection of feeder equipment.')
    feeder, points = _Feeder(), {}
    for feature in data['features']:
        props, geometry = feature['properties'], feature['geometry']
        kind = props.get('object')
        if kind not in _GEOMETRY or geometry['type'] != _GEOMETRY[kind]:
            raise ImportProblem('Use source, bus and load Points and line, switch and transformer LineStrings, '
                                'each with an object property.')
        if kind in ('source', 'bus'):
            name = _name(props['name'])
            if name in feeder.points:
                raise ImportProblem('Bus names must be unique ignoring case.')
            point = _coordinates(geometry['coordinates'])
            feeder.points[name] = point
            points[point] = name if point not in points else None
    for feature in data['features']:
        props, coords = feature['properties'], feature['geometry']['coordinates']
        kind, name = props['object'], _name(props['name'])
        label = f'{kind.capitalize()} "{name}"'
        kv = _number(props['kv'], f'{kind} kv', positive=True) if 'kv' in props else None
        if kind == 'bus':
            if kv:
                feeder.declare(name, kv, label)
            continue
        if kind == 'source':
            if _phase_letters(props.get('phases'), label) != _ABC:
                raise ImportProblem('The source must supply phases A, B and C.')
            kv = _number(props.get('kv'), 'source kV', positive=True)
            feeder.add({'kind': 'source', 'name': name, 'label': label, 'bus': name, 'nodes': _ABC, 'kv': kv})
            feeder.declare(name, kv, label)
            continue
        nodes = _phase_letters(props.get('phases'), label)
        if kind == 'load':
            conn = props.get('conn', 'wye')
            if conn not in ('wye', 'delta') or (conn == 'delta' and len(nodes) == 1):
                raise ImportProblem(f'{label} needs conn "wye" or "delta". A delta load needs two or three phases.')
            bus = _name(props['bus'])
            feeder.add({'kind': 'load', 'name': name, 'label': label, 'bus': bus, 'nodes': nodes, 'conn': conn,
                        'kw': _number(props.get('kw'), 'load kW'), 'kvar': _number(props.get('kvar'), 'load kvar'),
                        'position': _coordinates(coords)})
            if kv:
                feeder.declare(bus, kv, label)
            continue
        ends = []
        for field, endpoint in (('from', coords[0]), ('to', coords[-1])):
            point = _coordinates(endpoint)
            if field not in props and points.get(point) is None:
                if kind == 'transformer':
                    raise ImportProblem(f'{label} is dangling: match each end to a unique bus point or name buses '
                                        'in from and to.')
                raise ImportProblem('Declare from and to when line endpoints do not match unique bus points.')
            ends.append(_name(props.get(field, points.get(point))))
        if kind == 'transformer':
            feeder.add(_geojson_transformer(props, name, label, ends, nodes))
            continue
        item = feeder.add({'kind': 'line', 'name': name, 'label': label, 'buses': ends, 'nodes': nodes,
                           'switch': kind == 'switch'})
        if kind == 'switch':
            if not isinstance(props.get('open'), bool):
                raise ImportProblem('Supply an explicit boolean open state for each switch.')
            item['open'] = props['open']
        else:
            r, x = (_number(props.get(field), field) for field in ('r_ohm', 'x_ohm'))
            # Without zero-sequence values each phase conductor has impedance r + jx and no mutual coupling.
            r0, x0 = _number(props.get('r0_ohm', r), 'r0_ohm'), _number(props.get('x0_ohm', x), 'x0_ohm')
            if min(r, r0) < 0 or (r == 0 and x == 0) or (r0 == 0 and x0 == 0):
                raise ImportProblem('Check line impedance. Each line needs nonnegative resistance and nonzero impedance.')
            item['props'] = {'length': '1', 'units': 'none', 'r1': _fmt(r), 'x1': _fmt(x), 'r0': _fmt(r0),
                             'x0': _fmt(x0), 'c1': '0', 'c0': '0'}
        if kv:
            for bus in ends:
                feeder.declare(bus, kv, label)
    return _dss_commands(feeder)


def _geojson_transformer(props, name, label, ends, nodes):
    if 'kv_from' not in props or 'kv_to' not in props:
        raise ImportProblem(f'{label} needs kv_from and kv_to, the line-to-line kV at its from and to buses.')
    kvs = [_number(props[field], field, positive=True) for field in ('kv_from', 'kv_to')]
    kva = _number(props.get('kva'), 'transformer kva', positive=True)
    r_pct, x_pct = _number(props.get('r_pct'), 'r_pct'), _number(props.get('x_pct'), 'x_pct', positive=True)
    if r_pct < 0:
        raise ImportProblem(f'{label} needs a nonnegative r_pct.')
    conns = [props.get('conn_from', 'wye'), props.get('conn_to', 'wye')]
    if any(conn not in ('wye', 'delta') for conn in conns) or (len(nodes) < 3 and 'delta' in conns):
        raise ImportProblem(f'{label} needs conn_from and conn_to "wye" or "delta". Delta applies to three-phase '
                            'transformers; a single-phase transformer uses one phase letter for line-to-neutral '
                            'or two for line-to-line.')
    item = {'kind': 'transformer', 'name': name, 'label': label, 'phases': 3 if len(nodes) == 3 else 1,
            'xhl': x_pct, 'windings': []}
    for bus, kv, conn in zip(ends, kvs, conns):
        # Winding ratings follow OpenDSS: line-to-line for three-phase and line-to-line single-phase
        # windings, line-to-neutral for a single-phase winding on one phase.
        rating = kv / _SQRT3 if len(nodes) == 1 else kv
        item['windings'].append({'bus': bus, 'nodes': nodes, 'conn': conn, 'kv': rating, 'kva': kva,
                                 'r_pct': r_pct / 2, 'kv_bus': kv})
    return item


_RDF = '{http://www.w3.org/1999/02/22-rdf-syntax-ns#}'
_SOURCES = {'EnergySource', 'ExternalNetworkInjection'}
_SWITCHES = {'Switch', 'Breaker', 'LoadBreakSwitch', 'Disconnector', 'Fuse', 'Recloser', 'Sectionaliser', 'Jumper'}
_LOADS = {'EnergyConsumer', 'ConformLoad', 'NonConformLoad'}
_CIM_EQUIPMENT = _SOURCES | _SWITCHES | _LOADS | {'ACLineSegment', 'LinearShuntCompensator', 'PowerTransformer'}
# Child records and the field that names their parent.
_CIM_CHILDREN = {
    'ACLineSegmentPhase': 'ACLineSegment', 'EnergyConsumerPhase': 'EnergyConsumer', 'SwitchPhase': 'Switch',
    'LinearShuntCompensatorPhase': 'ShuntCompensator', 'PhaseImpedanceData': 'PhaseImpedance',
    'PowerTransformerEnd': 'PowerTransformer', 'TransformerTank': 'PowerTransformer',
    'TransformerTankEnd': 'TransformerTank', 'TransformerEndInfo': 'TransformerTankInfo',
    'TransformerMeshImpedance': 'FromTransformerEnd', 'TransformerCoreAdmittance': 'TransformerEnd',
    'ShortCircuitTest': 'EnergisedEnd', 'NoLoadTest': 'EnergisedEnd'}
# Load response fractions in OpenDSS ZIPV order, and the plain OpenDSS models they match.
_ZIP_FIELDS = ('pConstantImpedance', 'pConstantCurrent', 'pConstantPower',
               'qConstantImpedance', 'qConstantCurrent', 'qConstantPower')
_ZIP_MODELS = {(1, 0, 0, 1, 0, 0): '2', (0, 1, 0, 0, 1, 0): '5', (0, 0, 1, 0, 0, 1): '1'}


def _enum(value):
    """The literal of a CIM enumeration, such as D from ...#PhaseShuntConnectionKind.D."""
    return (value or '').rsplit('#', 1)[-1].rsplit('.', 1)[-1]


def _flag(value, default):
    return (value or default).strip().lower() in ('true', '1')


def _phase_code(value, label):
    """OpenDSS nodes of a CIM PhaseCode, SinglePhaseKind or OrderedPhaseCodeKind, in their given order."""
    code = _enum(value)
    tokens = re.findall(r's12|s1|s2|[ABCN]', code)
    nodes = [node for token in tokens for node in _PHASE_NODES[token]]
    if not code or ''.join(tokens) != code or len(set(nodes)) != len(nodes):
        raise ImportProblem(f'{label} has unknown phases{_shown(code)}. Use CIM phase codes made of A, B, C, N, s1 and s2.')
    return tuple(nodes)


def _matrix(rows, scale=1):
    """Lower triangle in OpenDSS matrix syntax."""
    return '[' + ' | '.join(' '.join(_fmt(rows[i][j] * scale) for j in range(i + 1)) for i in range(len(rows))) + ']'


def _cim(text):
    """Read a single RDF/XML document. Resolve references by RDF identifier, never by label.

    Return the DSS commands and whether the positions are WGS84 longitude and latitude.
    """
    if re.search(r'<!\s*(DOCTYPE|ENTITY)', text, re.I) or '\0' in text:
        raise ImportProblem('CIM files cannot contain DTDs or entity declarations.')
    root = ElementTree.fromstring(text)
    if len(root) > _MAX_ROWS:
        raise ImportProblem('Import a smaller CIM file with at most 100,000 records.')
    if root.tag != _RDF + 'RDF':
        raise ImportProblem('Expected a distribution CIM RDF/XML document.')
    objects, classes = {}, defaultdict(list)
    for element in root:
        key = (element.get(_RDF + 'ID') or element.get(_RDF + 'about', '')).lstrip('#')
        kind = element.tag.split('}')[-1]
        if not key or key in objects:
            raise ImportProblem('Each CIM object needs a distinct RDF identifier.')
        fields = {}
        for child in element:
            field = child.tag.split('}')[-1].split('.')[-1]
            value = child.get(_RDF + 'resource', child.text or '').strip().lstrip('#')
            if field == 'GroundedEnds':
                fields.setdefault(field, []).append(value)
            else:
                fields[field] = value
        objects[key] = kind, fields
        classes[kind].append(key)
    return _CimReader(objects, classes).read()


class _CimReader:
    """Distribution CIM to feeder items. See the editor guide for the classes and units it reads."""

    def __init__(self, objects, classes):
        self.objects, self.classes = objects, classes
        self.children = defaultdict(lambda: defaultdict(list))
        for kind, field in _CIM_CHILDREN.items():
            for key in classes[kind]:
                self.children[kind][objects[key][1].get(field)].append(key)
        self.voltages = {key: _number(self.fields(key).get('nominalVoltage'), 'BaseVoltage', positive=True)
                         for key in classes['BaseVoltage']}
        levels = list(self.voltages.values()) + [_number(self.fields(key)['nominalVoltage'], 'nominalVoltage')
                                                 for key in classes['EnergySource'] if 'nominalVoltage' in self.fields(key)]
        # CGMES files (with an md:FullModel header) and the older single-voltage profile give voltages in kV
        # and power in MW. Distribution CIM100 files, such as those from CIMHub or the OpenDSS CIM100 export,
        # use volts and watts. A feeder in kV has no level of 1,000 kV or more, which tells the two apart.
        self.si = not classes['FullModel'] and any(level >= 1000 for level in levels)
        self.kv_unit, self.kw_unit = (1e-3, 1e-3) if self.si else (1, 1e3)
        self.feeder = _Feeder()
        self.codes, self.ends = {}, {}

    def fields(self, key):
        return self.objects.get(key, ('', {}))[1]

    def kids(self, kind, parent):
        return self.children[kind].get(parent, [])

    def base_kv(self, fields):
        base = fields.get('BaseVoltage')
        if not base:
            return None
        if base not in self.voltages:
            raise ImportProblem('A CIM object refers to a missing BaseVoltage. Include all records in the same file.')
        return self.voltages[base] * self.kv_unit

    def name(self, key):
        return _name(self.fields(key).get('name') or key)

    def read(self):
        objects, classes, feeder = self.objects, self.classes, self.feeder
        local = False
        for key in classes['Location']:
            system = self.fields(key).get('CoordinateSystem')
            if system and not re.search(r'4326|CRS84|WGS\s*84', self.fields(system).get('crsUrn', ''), re.I):
                local = True
        terminals, locations, labels = defaultdict(list), defaultdict(list), {}
        for key, (kind, fields) in objects.items():
            if kind == 'Terminal':
                if not _flag(fields.get('connected'), 'true'):
                    raise ImportProblem('Use connected terminals and model open switches with Switch.open.')
                node = fields.get('ConnectivityNode') or fields['TopologicalNode']
                terminals[fields['ConductingEquipment']].append((int(fields.get('sequenceNumber', 0)), node, key))
            elif kind in ('ConnectivityNode', 'TopologicalNode'):
                labels[key] = _name(fields.get('name') or key)
            elif kind == 'PositionPoint':
                x, y = fields['xPosition'], fields['yPosition']
                point = (_number(x, 'xPosition'), _number(y, 'yPosition')) if local else _coordinates((x, y))
                locations[fields['Location']].append((int(fields.get('sequenceNumber', 0)), point))
        self.terminal_bus, used = {}, {}
        for key, (tag, _) in objects.items():
            if tag in _CIM_EQUIPMENT and key not in terminals:
                if tag == 'PowerTransformer':
                    raise ImportProblem(f'Transformer "{self.name(key)}" is dangling: it has no terminals.')
                raise ImportProblem('Missing CIM terminals. Include all connections in the same RDF/XML file.')
        for key, ends in terminals.items():
            if key not in objects:
                raise ImportProblem('A CIM terminal refers to missing equipment. Include all records in the same file.')
            tag, fields = objects[key]
            if tag == 'BusbarSection':
                continue
            if tag not in _CIM_EQUIPMENT:
                raise ImportProblem(f'Unsupported CIM equipment{_shown(tag)}. The importer reads EnergySource, '
                                    'ACLineSegment, switches, EnergyConsumer, LinearShuntCompensator and PowerTransformer.')
            if not _flag(fields.get('inService'), 'true'):
                raise ImportProblem('Remove out-of-service equipment before importing the distribution feeder.')
            ends.sort(key=lambda end: end[0])
            buses = []
            for _, node, terminal in ends:
                if node not in labels:
                    raise ImportProblem('A CIM terminal refers to a missing ConnectivityNode. Include all connections '
                                        'in the same RDF/XML file.')
                label = labels[node]
                if used.setdefault(label, node) != node:
                    raise ImportProblem('CIM bus names must be unique ignoring case.')
                feeder.points.setdefault(label, None)
                direct = locations.get(self.fields(node).get('Location'), [])
                if len(direct) == 1:
                    feeder.points[label] = direct[0][1]
                self.terminal_bus[terminal] = label
                buses.append(label)
            positions = sorted(locations.get(fields.get('Location'), []))
            if tag not in _LOADS and tag != 'LinearShuntCompensator' and len(positions) >= min(len(set(buses)), 2):
                for bus, point in ((buses[0], positions[0][1]), (buses[-1], positions[-1][1])):
                    if feeder.points[bus] is None:
                        feeder.points[bus] = point
            if len(ends) != (1 if tag in _SOURCES | _LOADS or tag == 'LinearShuntCompensator' else 2) \
                    and tag != 'PowerTransformer':
                raise ImportProblem('Unsupported CIM terminal count. Lines and switches need two terminals; sources, '
                                    'loads and capacitors need one.')
            name = self.name(key)
            if tag in _SOURCES:
                self.source(key, fields, name, buses[0], ends[0][2])
            elif tag == 'ACLineSegment':
                self.line(key, fields, name, buses, ends[0][2])
            elif tag in _SWITCHES:
                self.switch(key, fields, name, buses, ends[0][2])
            elif tag in _LOADS:
                self.load(key, fields, name, buses[0], ends[0][2], positions)
            elif tag == 'LinearShuntCompensator':
                self.capacitor(key, fields, name, buses[0], ends[0][2])
            else:
                self.transformer(key, name)
        for key in classes['RatioTapChanger']:
            self.tap_changer(key)
        return _dss_commands(feeder), not local

    def terminal_nodes(self, terminal, label, default=_ABC):
        """Phases from Terminal.phases, without the neutral. Distribution CIM gives phases on the equipment instead."""
        phases = self.fields(terminal).get('phases')
        nodes = tuple(node for node in _phase_code(phases, label) if node) if phases else default
        return nodes or default

    def source(self, key, fields, name, bus, terminal):
        label = f'Source "{name}"'
        if self.terminal_nodes(terminal, label) != _ABC:
            raise ImportProblem('The source must supply phases A, B and C.')
        nominal = fields.get('nominalVoltage')
        node = self.objects[self.fields(terminal).get('ConnectivityNode') or self.fields(terminal)['TopologicalNode']][1]
        kv = self.base_kv(fields) or self.base_kv(node)
        if nominal:
            kv = _number(nominal, 'source nominalVoltage', positive=True) * self.kv_unit
        elif kv is None and len(self.voltages) == 1:
            kv = next(iter(self.voltages.values())) * self.kv_unit
        item = {'kind': 'source', 'name': name, 'label': label, 'bus': bus, 'nodes': _ABC,
                'kv': _number(kv, 'source kV', positive=True)}
        if nominal and 'voltageMagnitude' in fields:
            item['pu'] = _number(fields['voltageMagnitude'], 'source voltageMagnitude') / _number(nominal, 'nominalVoltage')
            if not .5 <= item['pu'] <= 1.5:
                raise ImportProblem('Check the source voltageMagnitude. It should be near nominalVoltage.')
        if 'voltageAngle' in fields:
            item['angle'] = math.degrees(_number(fields['voltageAngle'], 'source voltageAngle'))
        if fields.get('r') and fields.get('x'):
            # Thevenin impedance in ohms. OpenDSS takes it as R1, X1, R0 and X0.
            r, x = _number(fields['r'], 'source r'), _number(fields['x'], 'source x')
            item.update(r1=r, x1=x, r0=_number(fields.get('r0', r), 'source r0'), x0=_number(fields.get('x0', x), 'source x0'))
        self.feeder.add(item)
        self.feeder.declare(bus, item['kv'], label)

    def line_nodes(self, kind, key, field, label, terminal):
        entries = [self.fields(entry) for entry in self.kids(kind, key)]
        if not entries:
            return self.terminal_nodes(terminal, label)
        entries.sort(key=lambda entry: (_number(entry.get('sequenceNumber', 0), 'sequenceNumber'),
                                        _phase_code(entry.get(field), label)))
        nodes = tuple(node for entry in entries for node in _phase_code(entry.get(field), label))
        if len(set(nodes)) != len(nodes) or not _phases(nodes):
            raise ImportProblem(f'{label} lists a phase twice or has no phase conductor.')
        return nodes

    def line(self, key, fields, name, buses, terminal):
        label = f'Line "{name}"'
        nodes = self.line_nodes('ACLineSegmentPhase', key, 'phase', label, terminal)
        impedance = fields.get('PerLengthImpedance')
        if impedance:
            kind, data = self.objects.get(impedance, ('', {}))
            if not self.si:
                raise ImportProblem(f'{label} uses PerLengthImpedance. In CGMES files give ACLineSegment r and x.')
            length = _fmt(_number(fields.get('length'), 'line length', positive=True))
            if kind == 'PerLengthPhaseImpedance':
                count = int(_number(data.get('conductorCount'), 'conductorCount', positive=True))
                if count == len(nodes) - 1 and 0 in nodes:
                    nodes = tuple(node for node in nodes if node)
                if count != len(nodes):
                    raise ImportProblem(f'{label} has {len(nodes)} phases, but its impedance matrix has {count} conductors.')
                props = {'linecode': self.linecode(impedance, data, count, label), 'length': length, 'units': 'm'}
            elif kind == 'PerLengthSequenceImpedance':
                # CIM per-length values are per metre.
                r, x = _number(data.get('r'), 'line r'), _number(data.get('x'), 'line x')
                props = {'length': length, 'units': 'm', 'r1': _fmt(r), 'x1': _fmt(x),
                         'r0': _fmt(_number(data.get('r0', r), 'line r0')), 'x0': _fmt(_number(data.get('x0', x), 'line x0')),
                         'c1': _fmt(_number(data.get('bch', 0), 'line bch') * _NANOFARADS_PER_SIEMENS),
                         'c0': _fmt(_number(data.get('b0ch', 0), 'line b0ch') * _NANOFARADS_PER_SIEMENS)}
            else:
                raise ImportProblem(f'{label} refers to a missing or unsupported PerLengthImpedance.')
        elif 'r' in fields and 'x' in fields:
            # Totals for the whole segment, in ohms and siemens.
            r, x = _number(fields['r'], 'r'), _number(fields['x'], 'x')
            if r < 0 or (r == 0 and x == 0):
                raise ImportProblem('Check line impedance. Each line needs nonnegative resistance and nonzero impedance.')
            props = {'length': '1', 'units': 'none', 'r1': _fmt(r), 'x1': _fmt(x),
                     'r0': _fmt(_number(fields.get('r0', r), 'r0')), 'x0': _fmt(_number(fields.get('x0', x), 'x0')),
                     'c1': _fmt(_number(fields.get('bch', 0), 'bch') * _NANOFARADS_PER_SIEMENS),
                     'c0': _fmt(_number(fields.get('b0ch', 0), 'b0ch') * _NANOFARADS_PER_SIEMENS)}
        else:
            raise ImportProblem(f'{label} needs a PerLengthImpedance or total r and x. Wire and spacing catalogs '
                                'are not supported.')
        self.feeder.add({'kind': 'line', 'name': name, 'label': label, 'buses': buses, 'nodes': nodes, 'props': props})
        kv = self.base_kv(fields)
        if kv:
            for bus in buses:
                self.feeder.declare(bus, kv, label)

    def linecode(self, key, data, count, label):
        if key not in self.codes:
            matrices = {field: [[0.0] * count for _ in range(count)] for field in ('r', 'x', 'b')}
            for entry in self.kids('PhaseImpedanceData', key):
                entry = self.fields(entry)
                row, column = int(_number(entry['row'], 'row')) - 1, int(_number(entry['column'], 'column')) - 1
                if not (0 <= row < count and 0 <= column < count):
                    raise ImportProblem(f'{label} has an impedance matrix entry outside its conductor count.')
                for field, matrix in matrices.items():
                    matrix[row][column] = matrix[column][row] = _number(entry.get(field, 0), 'PhaseImpedanceData')
            if any(matrices['r'][i][i] < 0 or (matrices['r'][i][i] == 0 and matrices['x'][i][i] == 0)
                   for i in range(count)):
                raise ImportProblem(f'{label} needs a positive self impedance for every conductor.')
            # Per-metre values. The DSS linecode takes capacitance in nF per metre.
            self.codes[key] = self.feeder.add({
                'kind': 'linecode', 'name': self.name(key), 'label': label, 'props': {
                    'nphases': str(count), 'units': 'm', 'rmatrix': _matrix(matrices['r']),
                    'xmatrix': _matrix(matrices['x']), 'cmatrix': _matrix(matrices['b'], _NANOFARADS_PER_SIEMENS)}})['name']
        return self.codes[key]

    def switch(self, key, fields, name, buses, terminal):
        label = f'Switch "{name}"'
        nodes = self.line_nodes('SwitchPhase', key, 'phaseSide1', label, terminal)
        nodes = tuple(node for node in nodes if node)
        state = fields.get('open', fields.get('normalOpen', '')).lower()
        if state not in ('true', '1', 'false', '0'):
            raise ImportProblem('Supply an explicit boolean open state for each switch.')
        self.feeder.add({'kind': 'line', 'name': name, 'label': label, 'buses': buses, 'nodes': nodes, 'switch': True,
                         'open': state in ('true', '1')})
        kv = self.base_kv(fields)
        if kv:
            for bus in buses:
                self.feeder.declare(bus, kv, label)

    def load_props(self, key, label):
        """OpenDSS load model for a LoadResponseCharacteristic. Constant power when none is given."""
        if not key:
            return {}
        fields = self.fields(key)
        if _flag(fields.get('exponentModel'), 'false'):
            p, q = (_number(fields.get(field, 0), 'load exponent') for field in ('pVoltageExponent', 'qVoltageExponent'))
            if p != q or p not in (0, 1, 2):
                raise ImportProblem(f'{label} uses a voltage-exponent load model. Only exponents 0, 1 and 2 '
                                    '(constant power, current and impedance) are supported.')
            return {'model': {0: '1', 1: '5', 2: '2'}[p]}
        values = [_number(fields.get(field, 0), field) for field in _ZIP_FIELDS]
        if not any(values):
            return {}
        # CIMHub gives percentages; other tools give fractions.
        scale = 100 if math.isclose(sum(values[:3]), 100, abs_tol=.5) else 1
        values = [value / scale for value in values]
        if not (math.isclose(sum(values[:3]), 1, abs_tol=.005) and math.isclose(sum(values[3:]), 1, abs_tol=.005)):
            raise ImportProblem(f'{label} has load response fractions that do not add up to 100%.')
        for fractions, model in _ZIP_MODELS.items():
            if all(math.isclose(a, b, abs_tol=1e-6) for a, b in zip(values, fractions)):
                return {'model': model}
        return {'model': '8', 'zipv': '[' + ' '.join(_fmt(value) for value in values) + ' 0]'}

    def load(self, key, fields, name, bus, terminal, positions):
        label = f'Load "{name}"'
        conn = 'delta' if _enum(fields.get('phaseConnection')) == 'D' else 'wye'
        props = self.load_props(fields.get('LoadResponse'), label)
        position = {'position': positions[0][1]} if len(positions) == 1 else {}

        def power(data, field):
            return _number(data.get(field, data.get(field + 'fixed')), field) * self.kw_unit

        entries = [self.fields(entry) for entry in self.kids('EnergyConsumerPhase', key)]
        parts = []
        for entry in entries:
            nodes = tuple(node for node in _phase_code(entry.get('phase'), label) if node)
            if conn == 'delta' and len(nodes) == 1:
                # CIM names each delta branch by its first phase: A is A-B, B is B-C and C is C-A.
                nodes = (nodes[0], nodes[0] % 3 + 1)
            suffix = _enum(entry.get('phase')).lower()
            parts.append((f'{name}_{suffix}' if len(entries) > 1 else name, nodes, power(entry, 'p'), power(entry, 'q')))
        if not entries:
            parts.append((name, self.terminal_nodes(terminal, label), power(fields, 'p'), power(fields, 'q')))
        for part, nodes, kw, kvar in parts:
            self.feeder.add({'kind': 'load', 'name': _name(part), 'label': f'Load "{part}"', 'bus': bus, 'nodes': nodes,
                             'conn': conn, 'single': bool(entries), 'kw': kw, 'kvar': kvar, 'props': props, **position})
        kv = self.base_kv(fields)
        if kv:
            self.feeder.declare(bus, kv, label)

    def capacitor(self, key, fields, name, bus, terminal):
        label = f'Capacitor "{name}"'
        conn = 'delta' if _enum(fields.get('phaseConnection')) == 'D' else 'wye'
        if 'nomU' not in fields:
            raise ImportProblem(f'{label} needs nomU, its rated voltage.')
        rated = _number(fields['nomU'], 'capacitor nomU', positive=True) * self.kv_unit
        maximum = int(_number(fields.get('maximumSections', 1), 'maximumSections', positive=True))
        on = int(_number(fields.get('sections', fields.get('normalSections', maximum)), 'sections'))
        steps = {} if maximum == 1 and on == 1 else {
            'numsteps': str(maximum), 'states': '[' + ' '.join('1' if i < on else '0' for i in range(maximum)) + ']'}
        entries = [self.fields(entry) for entry in self.kids('LinearShuntCompensatorPhase', key)]
        if len(entries) > 1 and conn == 'delta':
            raise ImportProblem(f'{label} is an unbalanced delta capacitor bank, which is not supported.')
        # Reactive power per section is b U^2 at the rated voltage nomU.
        if len(entries) > 1:
            # Per-phase banks: nomU is line-to-line and each phase is a line-to-neutral capacitor.
            parts = [(f'{name}_{_enum(entry.get("phase")).lower()}',
                      tuple(node for node in _phase_code(entry.get('phase'), label) if node), rated / _SQRT3,
                      _number(entry.get('bPerSection', fields.get('bPerSection')), 'bPerSection')) for entry in entries]
        elif entries:
            parts = [(name, tuple(node for node in _phase_code(entries[0].get('phase'), label) if node), rated,
                      _number(entries[0].get('bPerSection', fields.get('bPerSection')), 'bPerSection'))]
        else:
            parts = [(name, self.terminal_nodes(terminal, label), rated, _number(fields.get('bPerSection'), 'bPerSection'))]
        for part, nodes, kv, susceptance in parts:
            self.feeder.add({'kind': 'capacitor', 'name': _name(part), 'label': f'Capacitor "{part}"', 'bus': bus,
                             'nodes': nodes, 'conn': conn, 'kv': kv, 'kvar': susceptance * kv * kv * 1000 * maximum,
                             'props': steps})
        kv = self.base_kv(fields)
        if kv:
            self.feeder.declare(bus, kv, label)

    def end_bus(self, end, label):
        bus = self.terminal_bus.get(self.fields(end).get('Terminal'))
        if bus is None:
            raise ImportProblem(f'{label} is dangling: end {self.fields(end).get("endNumber", "")} is not connected to a bus.')
        return bus

    def transformer(self, key, name):
        label = f'Transformer "{name}"'
        tanks = self.kids('TransformerTank', key)
        if tanks:
            for tank in tanks:
                self.tank(tank)
            return
        ends = sorted(self.kids('PowerTransformerEnd', key), key=lambda end: _number(self.fields(end).get('endNumber'), 'endNumber'))
        if len(ends) < 2:
            raise ImportProblem(f'{label} is dangling: it needs two or more ends with terminals.')
        windings, impedance, clocks, core = [], {}, set(), {}
        for number, end in enumerate(ends, 1):
            data = self.fields(end)
            conn = _enum(data.get('connectionKind'))
            if conn not in ('D', 'Y', 'Yn', 'I'):
                raise ImportProblem(f'{label} has an unsupported winding connection{_shown(conn)}. Use D, Y or Yn.')
            kv = _number(data.get('ratedU'), 'transformer ratedU', positive=True) * self.kv_unit
            kva = _number(data.get('ratedS'), 'transformer ratedS', positive=True) * self.kw_unit
            ohms = kv * kv * 1000 / kva
            terminal = data.get('Terminal')
            windings.append({'bus': self.end_bus(end, label), 'nodes': self.terminal_nodes(terminal, label),
                             'conn': 'delta' if conn == 'D' else 'wye', 'kv': kv, 'kva': kva,
                             'r_pct': _number(data.get('r', 0), 'transformer r') / ohms * 100, 'kv_bus': self.base_kv(data),
                             'ohms': ohms, 'x': _number(data.get('x', 0), 'transformer x'),
                             'r': _number(data.get('r', 0), 'transformer r')})
            clocks.add(int(_number(data.get('phaseAngleClock', 0) or 0, 'phaseAngleClock')))
            for mesh in self.kids('TransformerMeshImpedance', end):
                other = self.fields(mesh).get('ToTransformerEnd')
                if other in ends:
                    pair = tuple(sorted((number, ends.index(other) + 1)))
                    impedance[pair] = (_number(self.fields(mesh).get('x'), 'mesh x'), number)
            for admittance in self.kids('TransformerCoreAdmittance', end):
                admittance = self.fields(admittance)
                core = {'%imag': _number(admittance.get('b', 0), 'core b') * ohms * 100,
                        '%noloadloss': _number(admittance.get('g', 0), 'core g') * ohms * 100}
        if clocks - {0, 1, 11}:
            raise ImportProblem(f'{label} has a phase displacement OpenDSS cannot represent. Use clock numbers 0, 1 or 11.')
        first = windings[0]
        item = {'kind': 'transformer', 'name': name, 'label': label, 'windings': windings,
                'phases': 3 if len(_phases(first['nodes'])) == 3 else 1}
        if 11 in clocks:
            item['leadlag'] = 'lead'
        # Leakage reactance in percent on winding 1's kVA. Mesh impedances are ohms referred to
        # their from end; without them, each end's x is its share referred to that end (CGMES).
        for (i, j), field in (((1, 2), 'xhl'), ((1, 3), 'xht'), ((2, 3), 'xlt')):
            if j > len(windings):
                continue
            if (i, j) in impedance:
                reactance, end = impedance[i, j]
                item[field] = reactance / (windings[end - 1]['kv'] ** 2 * 1000 / first['kva']) * 100
            else:
                item[field] = sum(windings[k - 1]['x'] * (first['kv'] / windings[k - 1]['kv']) ** 2
                                  for k in (i, j)) / first['ohms'] * 100
            if item[field] <= 0:
                raise ImportProblem(f'{label} needs a positive leakage reactance between ends {i} and {j}.')
        item.update({field: value for field, value in core.items() if value})
        for number, end in enumerate(ends, 1):
            self.ends[end] = (item, number)
        self.add_transformer(item)

    def tank(self, key):
        name = self.name(key)
        label = f'Transformer "{name}"'
        tank = self.fields(key)
        ends = sorted(self.kids('TransformerTankEnd', key), key=lambda end: _number(self.fields(end).get('endNumber'), 'endNumber'))
        if len(ends) < 2:
            raise ImportProblem(f'{label} is dangling: it needs two or more ends with terminals.')
        infos = {}
        for info in self.kids('TransformerEndInfo', tank.get('TransformerTankInfo')):
            infos[int(_number(self.fields(info).get('endNumber'), 'endNumber'))] = info
        numbers = [int(_number(self.fields(end).get('endNumber'), 'endNumber')) for end in ends]
        if any(number not in infos for number in numbers):
            raise ImportProblem(f'{label} needs a TransformerTankInfo with a TransformerEndInfo for each end.')
        windings, clocks = [], set()
        for end, number in zip(ends, numbers):
            data, info = self.fields(end), self.fields(infos[number])
            conn = _enum(info.get('connectionKind'))
            if conn not in ('', 'D', 'Y', 'Yn', 'I'):
                raise ImportProblem(f'{label} has an unsupported winding connection{_shown(conn)}. Use D, Y or Yn.')
            kv = _number(info.get('ratedU'), 'transformer ratedU', positive=True) * self.kv_unit
            kva = _number(info.get('ratedS'), 'transformer ratedS', positive=True) * self.kw_unit
            windings.append({'bus': self.end_bus(end, label), 'nodes': _phase_code(data.get('orderedPhases'), label),
                             'conn': 'delta' if conn == 'D' else 'wye', 'kv': kv, 'kva': kva,
                             'r_pct': _number(info.get('r', 0), 'transformer r') / (kv * kv * 1000 / kva) * 100,
                             'kv_bus': self.base_kv(data), 'r': _number(info.get('r', 0), 'transformer r')})
            clocks.add(int(_number(info.get('phaseAngleClock', 0) or 0, 'phaseAngleClock')))
        # A single-phase tank with two secondary ends on one bus is a center-tapped (split-phase) transformer.
        if len(windings) == 3 and windings[1]['bus'] == windings[2]['bus']:
            windings[1]['leg'] = windings[2]['leg'] = True
        first = windings[0]
        item = {'kind': 'transformer', 'name': name, 'label': label, 'windings': windings,
                'phases': 3 if len(_phases(first['nodes'])) == 3 else 1}
        # A three-phase tank's clock numbers give its phase shift, as for PowerTransformerEnd. A single-phase
        # tank's clock numbers only give winding polarity (6 on the second half of a center tap), which the
        # node order of each end already carries.
        if item['phases'] == 3:
            if clocks - {0, 1, 11}:
                raise ImportProblem(f'{label} has a phase displacement OpenDSS cannot represent. Use clock numbers 0, 1 or 11.')
            if 11 in clocks:
                item['leadlag'] = 'lead'
        index = {infos[number]: position for position, number in enumerate(numbers)}
        for info in infos.values():
            for test in self.kids('ShortCircuitTest', info):
                test = self.fields(test)
                i = index.get(info)
                base_kva = _number(test.get('basePower'), 'basePower', positive=True) * self.kw_unit \
                    if test.get('basePower') else first['kva']
                for grounded in test.get('GroundedEnds', []):
                    j = index.get(grounded)
                    if i is None or j is None:
                        continue
                    # Leakage impedance in ohms referred to the energised end. Subtract the winding
                    # resistances on the same base to leave the reactance, then use winding 1's kVA.
                    z = _number(test.get('leakageImpedance'), 'leakageImpedance', positive=True)
                    z_pct = z / (windings[i]['kv'] ** 2 * 1000 / base_kva) * 100
                    r_pct = sum(windings[k]['r'] / (windings[k]['kv'] ** 2 * 1000 / base_kva) * 100 for k in (i, j))
                    x_pct = math.sqrt(max(z_pct ** 2 - r_pct ** 2, 0)) * first['kva'] / base_kva
                    field = {(0, 1): 'xhl', (0, 2): 'xht', (1, 2): 'xlt'}.get(tuple(sorted((i, j))))
                    if field:
                        item[field] = x_pct
            if index.get(info) == 0:
                for test in self.kids('NoLoadTest', info):
                    test = self.fields(test)
                    # Core loss is in kW. The exciting current is a percentage of the rated current at the test's
                    # basePower. It includes the core-loss current, which is in phase with the voltage, while
                    # OpenDSS takes the magnetizing current alone as %imag, both on winding 1's kVA.
                    base_kva = _number(test.get('basePower'), 'basePower', positive=True) * self.kw_unit \
                        if test.get('basePower') else first['kva']
                    loss = _number(test.get('loss', 0), 'no-load loss') / first['kva'] * 100
                    exciting = _number(test.get('excitingCurrent', 0), 'excitingCurrent') * base_kva / first['kva']
                    item['%noloadloss'] = loss
                    item['%imag'] = math.sqrt(max(exciting ** 2 - loss ** 2, 0))
        for field in ('xhl', 'xht', 'xlt')[:1 if len(windings) == 2 else 3]:
            if not item.get(field):
                raise ImportProblem(f'{label} needs a ShortCircuitTest for each pair of ends.')
        for field in ('%imag', '%noloadloss'):
            if not item.get(field):
                item.pop(field, None)
        for end, number in zip(ends, range(1, len(ends) + 1)):
            self.ends[end] = (item, number)
        self.add_transformer(item)

    def add_transformer(self, item):
        for winding in item['windings']:
            for field in ('ohms', 'x', 'r'):
                winding.pop(field, None)
        self.feeder.add(item)

    def tap_changer(self, key):
        data = self.fields(key)
        if data.get('TransformerEnd') not in self.ends:
            raise ImportProblem('A RatioTapChanger refers to a transformer end that is not in the file.')
        item, winding = self.ends[data['TransformerEnd']]
        label = f'Regulator "{self.name(key)}"'
        increment = _number(data.get('stepVoltageIncrement'), 'stepVoltageIncrement', positive=True) / 100
        neutral = _number(data.get('neutralStep', 0), 'neutralStep')
        high, low = _number(data.get('highStep'), 'highStep'), _number(data.get('lowStep'), 'lowStep')
        step = _number(data.get('step', data.get('normalStep', neutral)), 'step')
        rated = item['windings'][winding - 1]['kv']
        scale = 1
        if data.get('neutralU'):
            # neutralU is the winding voltage on the neutral step. The OpenDSS CIM100 export gives it line to
            # neutral even for a three-phase end, whose ratedU is line to line, so compare it with whichever
            # of the two ratings it is nearer.
            neutral_kv = _number(data['neutralU'], 'neutralU', positive=True) * self.kv_unit
            ratings = (rated, rated / _SQRT3) if item['phases'] == 3 else (rated,)
            scale = neutral_kv / min(ratings, key=lambda kv: abs(math.log(neutral_kv / kv)))
        if not low <= step <= high:
            raise ImportProblem(f'{label} has a step outside lowStep and highStep.')
        item.setdefault('taps', {})[winding] = scale * (1 + (step - neutral) * increment)
        item.setdefault('tap_range', {})[winding] = (scale * (1 + (high - neutral) * increment),
                                                     scale * (1 + (low - neutral) * increment), int(high - low))
        control = self.fields(data.get('TapChangerControl'))
        if not (control and _flag(data.get('controlEnabled'), 'true') and _flag(control.get('enabled'), 'true')
                and _enum(control.get('mode') or 'voltage') == 'voltage'):
            return
        monitored = winding
        for end, (other, number) in self.ends.items():
            if other is item and self.fields(end).get('Terminal') == control.get('Terminal'):
                monitored = number
        # OpenDSS regulates a phase-to-neutral voltage on a potential-transformer secondary, usually 120 V.
        # CIMHub and the OpenDSS export give targetValue on that base; a larger value is the primary voltage,
        # which on a three-phase end may be line to line. Values are in the file's voltage unit.
        volts = 1000 * self.kv_unit
        target = _number(control.get('targetValue'), 'targetValue', positive=True) * volts
        band = _number(control.get('targetDeadband', 0), 'targetDeadband') * volts
        ratio = _number(data['ptRatio'], 'ptRatio', positive=True) if data.get('ptRatio') else None
        if target > 300:
            if ratio is None:
                raise ImportProblem(f'{label} needs ptRatio to convert its targetValue to the 120 V base.')
            rated = item['windings'][monitored - 1]['kv'] * 1000
            if item['phases'] == 3 and abs(math.log(target / rated)) < abs(math.log(target * _SQRT3 / rated)):
                target, band = target / _SQRT3, band / _SQRT3
            target, band = target / ratio, band / ratio
        props = {'vreg': _fmt(target), 'band': _fmt(band)}
        if ratio:
            props['ptratio'] = _fmt(ratio)
        if data.get('ctRating'):
            props['ctprim'] = _fmt(_number(data['ctRating'], 'ctRating', positive=True))
        if _flag(control.get('lineDropCompensation'), 'false'):
            props.update(r=_fmt(_number(control.get('lineDropR', 0), 'lineDropR')),
                         x=_fmt(_number(control.get('lineDropX', 0), 'lineDropX')))
        if data.get('initialDelay'):
            props['delay'] = _fmt(_number(data['initialDelay'], 'initialDelay'))
        if data.get('subsequentDelay'):
            props['tapdelay'] = _fmt(_number(data['subsequentDelay'], 'subsequentDelay'))
        if _flag(control.get('reversible'), 'false'):
            props['reversible'] = 'yes'
        if monitored != winding:
            props['tapwinding'] = str(winding)
        if item['phases'] == 3 and control.get('monitoredPhase'):
            phases = _phases(_phase_code(control['monitoredPhase'], label))
            if len(phases) == 1:
                props['ptphase'] = str(phases.pop())
        self.feeder.add({'kind': 'regcontrol', 'name': self.name(key), 'label': label, 'transformer': item['name'],
                         'winding': monitored, 'props': props})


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
