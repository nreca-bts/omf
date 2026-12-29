"""The outageResilience model's unit tests of each part, its user stories, its parity with outageCost's indices and its full runs."""
import collections
import copy
import datetime
import functools
import html
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from os.path import join as pJoin
from pathlib import Path

import numpy as np
import pandas as pd

import omf
from omf.models import __neoMetaModel__
from omf.models import outageResilience as model
from omf.solvers import opendss
from omf.solvers.opendss import dssConvert


def bundledFile(name):
    ''' The path of the bundled file of the file a model directory names name (bundledName). '''
    return Path(omf.omfDir, 'static', 'examples', model.bundledName(name))


class DownstreamExtent(model.ZoneExtent):
    ''' The Gen 2 / MicrogridUP assumption: only the loads below the failed element go out (no protective devices), with the
	same tie restoration. '''

    def __init__(self, feeder, manualMinutes=60.0, momentaryMinutes=5.0, **kwargs):
        ''' Make the engine as ZoneExtent does, downstream only. '''
        super().__init__(feeder, manualMinutes, useProtection=False, momentaryMinutes=momentaryMinutes, **kwargs)


def reliabilityIndices(interruptions, customersServed, momentaryMinutes=5.0):
    ''' IEEE 1366 indices from a table of interruptions, one row per interrupted load and interruption:
	- minutes: how long the interruption lasted,
	- customers: how many customers it interrupted,
	- outages_per_year: how many times a year it happens (1 / the years the history spans, for a recorded outage without a rate).
	An interruption longer than momentaryMinutes is sustained and counts in SAIFI, SAIDI and CAIDI; a shorter one counts in
	MAIFI_E, the momentary events, one a row however many times a device recloses. Built from outageCost.stats, with the
	threshold and the customers per load explicit and everything in minutes. Returns a Series: saifi (interruptions per
	customer-year), saidi (minutes per customer-year), caidi (minutes per interruption), maifi (MAIFI_E), asai (share of
	customer-minutes served) and customer_minutes (a year). '''
    if len(interruptions) == 0:
        return pd.Series({'saifi': 0.0, 'saidi': 0.0, 'caidi': 0.0, 'maifi': 0.0, 'asai': 1.0, 'customer_minutes': 0.0})
    df = interruptions
    yearly = df['customers'] * df['outages_per_year']
    sustained = df['minutes'] > momentaryMinutes
    interrupted = float(yearly[sustained].sum())
    customerMinutes = float((yearly * df['minutes'])[sustained].sum())
    momentary = float(yearly[~sustained].sum())
    served = customersServed or 1.0
    return pd.Series({
        'saifi': interrupted / served,
        'saidi': customerMinutes / served,
        'caidi': customerMinutes / interrupted if interrupted > 0 else 0.0,
        'maifi': momentary / served,
        'asai': 1.0 - customerMinutes / (served * model.MINUTES_PER_YEAR),
        'customer_minutes': customerMinutes})


def _deadLoads(feeder, runner, elementsOut):
    ''' Loads that OpenDSS leaves without voltage when the given elements are switched out: the circuit is solved with
	them open, and a load is dead when every phase of its bus is below 0.05 per unit (or its bus is not in the
	solution). This is newResDist's power-flow review, used here to check the topology code against the solver. '''
    tree = copy.deepcopy(feeder.tree) + [{'!CMD': 'open', 'object': full, 'term': '1'} for full in elementsOut]
    volts, _ = runner.run(tree, 'deadcheck_' + model._slug('_'.join(elementsOut)))
    slots = sum(1 for c in volts.columns if c.startswith('Node'))
    live = pd.concat([pd.to_numeric(volts[f'pu{k}'], errors='coerce').where(pd.to_numeric(volts[f'Node{k}'], errors='coerce') > 0) for k in range(1, slots + 1)], axis=1).max(axis=1)
    energized = set(volts['Bus'].astype(str).str.strip().str.lower()[(live.fillna(0.0) >= 0.05).to_numpy()])
    return sorted(name for name, load in feeder.loads.items() if load['vertex'].split('#')[0] not in energized)


def _writeTestData():
    ''' Regenerate the six bundled files iowa-240-four-outages-2024-2025.csv, iowa-240-thirteen-outages-2023-2025.csv, iowa-240-water-well-customer.csv, iowa-240-feeder-3-work-plan.csv,
	cooperative-upgrade-costs-and-lives.csv and brown-typical-failure-rates.csv for the bundled iowa240 feeder, each in omf's examples folder under
	its bundled name (BUNDLED_NAMES, bundledFile), brown-typical-failure-rates.csv as static/examples/outage-resilience/brown-typical-failure-rates.csv.
	Usage: python -c "from tests import test_outage_resilience; test_outage_resilience._writeTestData()", in omf's checkout
	It takes no arguments. iowa-240-thirteen-outages-2023-2025.csv is a synthetic test and showcase record over three calendar years, 2023 to 2025,
	written from a fixed table. Its 13 outages hold what the tests need, the four the default iowa-240-four-outages-2024-2025.csv is adapted from
	(its 1, 12, 8 and 13), the two-span wind, ice and heat outage 8 on l_2026_2027 and l_2027_2032 with its repeat on
	l_2026_2027 (9), two tree outages on feeder 3's branch from l_3030_3035 down (1 and 10), two short outages on l_3030_3040
	(5, lightning, and 7, vegetation), the wildlife outages of the service transformers t_3052 and t_3132 (3 and 11) for the
	animal guards, the equipment failure of service transformer t_3098 (6), the outage on l_3019_3020 below the fuse at l_3015_3018 (4), the
	vehicle outage on l_1005_1006 (2) and the cable failure on l_2024_2025 (12), with the lightning outage on l_2003_2004 (13).
	iowa-240-four-outages-2024-2025.csv, the default, is four outages adapted from it over two years, also from a fixed table. iowa-240-water-well-customer.csv holds one
	row, load_2029 with a value of lost load of $600 a kWh as a water well pumping station serving about 900 people (every
	other load's class from its phases), so that the default run proposes a generator and a user sees the New backup generators
	section filled. The custom user upgrades file is a work plan for feeder 3, trimming from bus3030 to bus3053 and a recloser on
	l_3030_3035 on its backbone and a standby generator for the home at load_3056, which does not pay, so that a run with it
	installs custom user upgrades before its search and warns of one. The costs file
	holds the default costs, lives and maintenance of the generated options, and the
	failure rates file Brown's typical values, the overhead backbone and laterals apart, the overhead rates split by cause, and
	rows of their own for service transformers, the substation transformer and voltage regulators. '''
    folder = bundledFile(model.DEFAULT_OUTAGES).parent
    folder.mkdir(parents=True, exist_ok=True)
    tree = dssConvert.omdToTree(str(Path(omf.omfDir, 'static', 'publicFeeders', model.DEFAULT_FEEDER + '.omd')))
    feeder = model.Feeder(tree)
    # iowa-240-thirteen-outages-2023-2025.csv, the test record, by date, one row per failed component. The files have the columns in the order of OUTAGE_COLUMNS.
    columns = ['outage_id', 'component_name', 'component_type', 'outage_start', 'outage_end', 'cause']
    pd.DataFrame([[1, 'l_3038_3039', 'overhead_line', '2023-03-14 05:16:00', '2023-03-14 10:11:43', 'vegetation'],
        [2, 'l_1005_1006', 'overhead_line', '2023-03-27 20:36:00', '2023-03-27 23:15:16', 'vehicle'],
        [3, 't_3052', 'service_transformer', '2023-04-11 03:26:00', '2023-04-11 05:13:59', 'wildlife'],
        [4, 'l_3019_3020', 'overhead_line', '2023-04-28 08:31:00', '2023-04-28 09:40:58', 'unknown'],
        [5, 'l_3030_3040', 'overhead_line', '2023-04-30 05:02:00', '2023-04-30 05:04:43', 'lightning'],
        [6, 't_3098', 'service_transformer', '2024-11-03 09:25:00', '2024-11-03 13:28:59', 'equipment'],
        [7, 'l_3030_3040', 'overhead_line', '2024-11-09 01:57:00', '2024-11-09 01:59:45', 'vegetation'],
        [8, 'l_2026_2027', 'overhead_line', '2025-03-26 22:24:00', '2025-03-27 08:55:44', 'wind_ice_heat'],
        [8, 'l_2027_2032', 'overhead_line', '2025-03-26 22:24:00', '2025-03-27 08:55:44', 'wind_ice_heat'],
        [9, 'l_2026_2027', 'overhead_line', '2025-04-27 00:23:00', '2025-04-27 06:14:21', 'wind_ice_heat'],
        [10, 'l_3030_3035', 'overhead_line', '2025-04-28 17:55:00', '2025-04-28 19:33:41', 'vegetation'],
        [11, 't_3132', 'service_transformer', '2025-10-12 03:23:00', '2025-10-12 04:57:48', 'wildlife'],
        [12, 'l_2024_2025', 'underground_line', '2025-11-09 15:57:00', '2025-11-09 22:15:53', 'equipment'],
        [13, 'l_2003_2004', 'overhead_line', '2025-11-28 07:57:00', '2025-11-28 11:44:43', 'lightning']], columns=columns)[list(model.OUTAGE_COLUMNS)].to_csv(bundledFile(model.TEST_OUTAGES), index=False)
    # iowa-240-four-outages-2024-2025.csv, the default, is a small example on which the search shows most of what it does. It holds four of the test
    # record's outages (its 1, 12, 8 and 13), renumbered by date, its 1 and 12 moved into 2024 so that the record covers two
    # calendar years (each outage counts 1/2 a year), and outage 4 ends 30 minutes after the record's 13 so that a generator
    # passes the Benefit/Cost Floor.
    pd.DataFrame([[1, 'l_3038_3039', 'overhead_line', '2024-03-14 05:16:00', '2024-03-14 10:11:43', 'vegetation'],
        [2, 'l_2024_2025', 'underground_line', '2024-11-09 15:57:00', '2024-11-09 22:15:53', 'equipment'],
        [3, 'l_2026_2027', 'overhead_line', '2025-03-26 22:24:00', '2025-03-27 08:55:44', 'wind_ice_heat'],
        [3, 'l_2027_2032', 'overhead_line', '2025-03-26 22:24:00', '2025-03-27 08:55:44', 'wind_ice_heat'],
        [4, 'l_2003_2004', 'overhead_line', '2025-11-28 07:57:00', '2025-11-28 12:14:43', 'lightning']], columns=columns)[list(model.OUTAGE_COLUMNS)].to_csv(bundledFile(model.DEFAULT_OUTAGES), index=False)
    # iowa-240-water-well-customer.csv has every column and one row, which gives load_2029 its own value of lost load and a description, so that
    # the default run proposes a generator there and a user sees the New backup generators section filled. Every other load takes
    # the class its phases give. The load is a water well pumping station. Its 226 kWh a day, at EPA's 1,800 kWh a million
    # gallons for a ground water system and USGS's 137.8 gallons a person a day, serve about 900 people, and FEMA's standard
    # value of $150 a person a day for lost water service (Standard Economic Value Methodology Report, Version 13.0, 2023
    # dollars) for those 900 people over the 226 kWh is about $600 a kWh.
    pd.DataFrame([['load_2029', '', '', 600, 'water well pumping station serving about 900 people']], columns=list(model.CUSTOMER_COLUMNS + model.CUSTOMER_OPTIONAL)).to_csv(
        bundledFile(model.DEFAULT_CUSTOMERS), index=False)
    # The custom user upgrades file holds two rows on the backbone of feeder 3 that share the span l_3030_3035, a pair that does
    # not conflict, and a standby generator for a home behind them. Trimming covers the six overhead spans from bus3030 to
    # bus3053, 1,260 ft, and the recloser sits on l_3030_3035. Both leave up_front_cost blank, so the default costs price them,
    # $6,300 and $40,000. The generator at load_3056 has a price of its own, $9,000, and saves far less than it costs, so the
    # run warns of it. The default run's search works with the $194,700 the three leave of its $250,000 Budget.
    pd.DataFrame([[1, 'Trimming on the backbone of feeder 3', 'vegetation', 'bus3030', 'bus3053', ''], [2, 'Recloser on the backbone of feeder 3', 'recloser', 'bus3030', 'bus3035', ''],
        [3, 'Standby generator for the home at load 3056', 'generator', 't_bus3056_l', '', 9000]],
        columns=list(model.CUSTOM_USER_UPGRADE_COLUMNS)).to_csv(bundledFile(model.DEFAULT_CUSTOM_USER_UPGRADES), index=False)
    # The default costs, placeholders for the utility's own numbers, in cooperatives' prices where the research found them
    # (the Help page gives each row's sources), line work per foot, devices and remote control per device, a generator
    # option's three parts per generator kW plus a fixed cost. Vegetation is $5/ft, covered conductor $81/ft ($430,000 a mile,
    # the middle of the $0.43-1.6M/mile range), and undergrounding $115 a foot single-phase, $180 two-phase and $250
    # three-phase in 2025 dollars, where the North Carolina Public Staff's 2003 averages, Duke's 2018 and Dominion's 2019
    # estimates agree. A three-phase recloser is $40,000 and a recloser on a one- or two-phase line $5,000 a phase, what
    # cooperatives paid installed in 2023 to 2025, and a manual switch $8,000, as is a tie's own switch, the tie row's fixed
    # cost. Remote control at a switch is $37,000, which makes a remote-controlled switch $45,000 in all, and at a recloser the
    # model or the user places $7,500, a radio and its setup, since a new electronic recloser is built for it. The vegetation
    # row's life_years is the trim cycle (utilities trim every 4-5 years). The other lives follow the books, cable 30 years and
    # overhead work 40 (Short, Electric Power Distribution Handbook, 2014, p. 144) and devices 30 (Willis, Power Distribution
    # Planning Reference Book, 2004, p. 541). The yearly maintenance per unit is a recloser's battery and test every 5 years
    # ($300), a sectionalizer's or switch's inspection every 5 years ($100), remote control's field maintenance and cellular service
    # ($800), a tie's $0.25 a foot (with the switch row's $100 for its switch, tiePrice) and REopt's $20 per generator kW, and
    # none for line work, fuses and the generator's switchgear. A generator's installed cost already holds its switchgear and
    # transfer switch in published figures (REopt's manual, Table 49, and USACE PAX), so the generator row gives up what the
    # islanding switch and the disconnect cost, and each generator option costs what one row of $1,000/kW + $30,000 did. An
    # animal guard kit on a service transformer costs $300 installed and lasts 15 years with no maintenance. Gear on cable with
    # cable above is pad-mounted and has rows of its own (PAD_MOUNTED_ROWS), a fuse cabinet at $15,000 (Clallam County PUD's
    # $14,230 of 2024 for a single-phase one with its vault), manual switchgear at $60,000 (Kenergy's $35,000 of 2016, $61,900 in
    # 2025 switchgear prices), a three-phase recloser at $85,000 (Adams-Columbia's $39,970 of hardware in 2012 and 2013, $70,100
    # in 2025 prices, and about $15,000 to install it) and the remote control at a switch at $67,000 (Southern California
    # Edison's cost guide). No source prices a pad-mounted sectionalizer or a one- or two-phase pad-mounted recloser, so their
    # rows are the pole rows times 4.875, the average of the other three's ratios to their pole rows (5.0, 7.5 and 2.125).
    # The gear lasts 30 years with $100 a year of maintenance, a recloser $300, and the remote control 15 years with $800, a
    # fuse cabinet's $100 being the detailed inspection CPUC General Order 165 asks of pad-mounted gear every 5 years. Every
    # number is written as %g writes it, so the tie's 0.25 leaves the whole numbers whole.
    costs = [('vegetation', 5, 'ft', 0, 4, 0), ('underground_1_phase', 115, 'ft', 0, 30, 0), ('underground_2_phase', 180, 'ft', 0, 30, 0), ('underground_3_phase', 250, 'ft', 0, 30, 0),
        ('harden', 40, 'ft', 0, 40, 0), ('covered', 81, 'ft', 0, 40, 0), ('recloser_1_phase', 5000, 'device', 0, 30, 300), ('recloser_2_phase', 10000, 'device', 0, 30, 300),
        ('recloser_3_phase', 40000, 'device', 0, 30, 300), ('fuse', 3000, 'device', 0, 30, 0), ('sectionalizer', 15000, 'device', 0, 30, 100), ('switch', 8000, 'device', 0, 30, 100),
        ('switch_remote_control', 37000, 'device', 0, 15, 800), ('recloser_remote_control', 7500, 'device', 0, 15, 800), ('recloser_1_phase_pad_mounted', 24375, 'device', 0, 30, 300),
        ('recloser_2_phase_pad_mounted', 48750, 'device', 0, 30, 300), ('recloser_3_phase_pad_mounted', 85000, 'device', 0, 30, 300), ('fuse_pad_mounted', 15000, 'device', 0, 30, 100),
        ('sectionalizer_pad_mounted', 73125, 'device', 0, 30, 100), ('switch_pad_mounted', 60000, 'device', 0, 30, 100), ('switch_remote_control_pad_mounted', 67000, 'device', 0, 15, 800),
        ('tie', 50, 'ft', 8000, 40, 0.25), ('animal_guard', 300, 'device', 0, 15, 0), ('generator', 910, 'kW', 27500, 20, 20), ('islanding_switch', 55, 'kW', 2000, 20, 0),
        ('generator_disconnect', 35, 'kW', 500, 30, 0)]
    pd.DataFrame([[f'{cell:g}' if isinstance(cell, (int, float)) else cell for cell in row] for row in costs], columns=list(model.COST_COLUMNS)).to_csv(bundledFile(model.DEFAULT_COSTS), index=False)
    # The failure rates are Brown's typical values (Electric Power Distribution Reliability, 2009, Tables 4.1 to 4.3, which
    # Willis's Table 23.5 repeats), 0.10 permanent failures a mile a year on the overhead backbone and 0.16 on laterals with
    # 4-hour repairs, 0.07 on cable with 10-hour repairs, 0.01 a year on service transformers with 5-hour repairs, 0.04 on a
    # substation transformer under 25 MVA with 40-hour repairs and 0.029 on a voltage regulator with 4-hour repairs, Brown's
    # typical repair time for each like every other row's, so that switching, ties and generators restore them as they
    # restore any failure. One substation transformer row serves every size, iowa240's 10 MVA class, and Brown gives 0.03 a
    # year with 70-hour repairs over 25 MVA (Table 4.3), which the Help page names. The overhead rate
    # is split by a national share of each cause (APPA 2024, Rocky Mountain Power 2024, PA PUC 2025, with weather's 0.10
    # divided between lightning and wind, ice and heat), and each cause has its own share cleared by reclosing (after Short's
    # Electric Power Distribution Handbook, 2014). The shares count sustained outages, which reclosing has already left out,
    # so each cause's rate is its share of the permanent rate over 1 - its reclosing share.
    split = (('equipment', 0.25, 0.05), ('vegetation', 0.25, 0.2), ('wildlife', 0.18, 0.7), ('unknown', 0.16, 0.7), ('lightning', 0.05, 0.85), ('wind_ice_heat', 0.05, 0.4),
        ('vehicle', 0.05, 0.05), ('flood', 0.01, 0.0))
    permanent = {'backbone': 0.10, 'lateral': 0.16}
    # Of the overhead wildlife failures, 57% happen at transformers (EPRI TE-114915's share of animal outage time), so a
    # service transformer row holds that share of iowa240's overhead wildlife failures a year, spread over its service
    # transformers, and the overhead wildlife rows keep the other 43%. A service span counts as lateral.
    atTransformers = 0.57
    topology = feeder.topology()
    miles = {part: sum(feeder.lengthFeet(f) for f in topology.order if feeder.componentType(f) == 'overhead_line' and ('backbone' if topology.part[f] == 'backbone' else 'lateral') == part)
        / model.FEET_PER_MILE for part in permanent}
    wildlife = {part: share * rate / (1 - reclosing) for part, rate in permanent.items() for cause, share, reclosing in split if cause == 'wildlife'}
    service = [f for f in topology.order if feeder.isServiceTransformer(f)]
    rates = [('overhead_line', part, cause, round(share * rate / (1 - reclosing) * ((1 - atTransformers) if cause == 'wildlife' else 1.0), 6), 'mile', 4, 0, reclosing)
        for part, rate in permanent.items() for cause, share, reclosing in split]
    rates += [('underground_line', 'all', 'unknown', 0.07, 'mile', 10, 0, 0), ('service_transformer', 'all', 'unknown', 0.01, 'unit', 5, 0, 0),
        ('service_transformer', 'all', 'wildlife', round(atTransformers * sum(wildlife[part] * miles[part] for part in permanent) / len(service), 6), 'unit', 5, 0, 0.7),
        ('substation_transformer', 'all', 'unknown', 0.04, 'unit', 40, 0, 0), ('voltage_regulator', 'all', 'unknown', 0.029, 'unit', 4, 0, 0)]
    pd.DataFrame([[f'{cell:g}' if isinstance(cell, (int, float)) else cell for cell in row] for row in rates], columns=list(model.RATE_COLUMNS)).to_csv(bundledFile(model.DEFAULT_RATES), index=False)
    return folder


def _raises(words, function, *args, **kwargs):
    ''' Call function(*args, **kwargs) and check that it stops with an exception whose message holds each of words (a text
	or a list of texts). Returns the message. '''
    try:
        function(*args, **kwargs)
    except Exception as e:
        for word in ([words] if isinstance(words, str) else words):
            assert word in str(e), (word, str(e))
        return str(e)
    raise AssertionError(f'{getattr(function, "__name__", function)} should have stopped with "{words}"')


def _written(path, text):
    ''' Write text to the file at path; returns the path. '''
    path.write_text(text)
    return path


def _candidates(feeder, workDir, upgrades='', minutes=2.0, warnings=None):
    ''' {name: UpgradeSet} from the rows of a custom user upgrades file (its header row is added), priced by the bundled
	input_defaultCosts.csv where a row's up_front_cost is blank, remote control working in minutes, the reader's
	warnings going to warnings. '''
    costs = model.parseCosts(bundledFile(model.DEFAULT_COSTS))
    return {p.name: p for p in model.readCandidates(_written(workDir / 'custom_user_upgrades_test.csv', ','.join(model.CUSTOM_USER_UPGRADE_COLUMNS) + '\n' + upgrades), feeder, costs, minutes,
        warnings)}


# The tests' user tie, custom user upgrade 1, a normally open tie from bus2026 on feeder 2 to bus3001 on feeder 3 at the
# default prices, 2,075 ft (1.3 times the 1,596 ft between them on the map) at the tie row's $50 a foot plus $8,000,
# $111,750 over 40 years, operated by a crew. TEST_REMOTE_TIE is that tie with, in rows of their own, the remote control of
# its own switch and of cb_202 and cb_203, the isolating switches its restorations use, each at the switch_remote_control
# row's $37,000, $222,750 in all.
TEST_USER_TIE = '1,A normally open tie from feeder 2 (bus2026) to feeder 3 (bus3001),tie,bus2026,bus3001,\n'


TEST_REMOTE_TIE = TEST_USER_TIE + '1,,remote_control,bus2026,bus3001,\n1,remote control of cb_202,remote_control,bus2012,bus2013,\n1,remote control of cb_203,remote_control,bus2021,bus2026,\n'


def _portfolio(name, *upgrades):
    ''' An UpgradeSet of these upgrades under this name, described like a candidate: for the user stories the tests build as
	portfolios (the generated options' kinds, and a generator at a civic load). '''
    for m in upgrades:
        m.candidate = name
    return model.UpgradeSet(name, list(upgrades), description='; '.join(dict.fromkeys(m.description for m in upgrades)))


# The tests' illustrative protection on iowa240, which has no protective devices of its own: a reclosing breaker at each
# feeder head and fuses on five laterals, which _protected gives the Feeder as the circuit's own devices.
TEST_DEVICES = (('line.cb_101', 'breaker'), ('line.cb_201', 'breaker'), ('line.cb_301', 'breaker'), ('line.l_1008_1009', 'fuse'), ('line.l_2044_2053', 'fuse'),
    ('line.l_3082_3092', 'fuse'), ('line.l_3107_3140', 'fuse'), ('line.l_3118_3132', 'fuse'))


# The civic lateral's four loads (below the fuse at l_3118_3132), the tests' loads with a generator.
TEST_CIVIC = ('load_3132', 'load_3134', 'load_3135', 'load_3137')


def _protected(tree, extra=(), warnings=None):
    ''' A Feeder of a tree of iowa240 with the tests' protection (TEST_DEVICES, then extra: (element, device type) pairs) on
	top of what the circuit has, given to the Feeder as the circuit's own devices, so it assumes no breaker of its own. '''
    circuit = model.readOpenDss(tree)
    circuit.devices.update(TEST_DEVICES + tuple(extra))
    return model.Feeder(circuit, warnings)


# A line from bus2026 to bus3001, the bundled candidate tie's route: it closes a loop, and with enabled=false it is a normally
# open tie of the circuit's own.
TEST_TIE = {'!CMD': 'new', 'object': 'line.tie_2026_3001', 'bus1': 'bus2026.1.2.3', 'bus2': 'bus3001.1.2.3', 'phases': '3', 'length': '1596', 'units': 'ft', 'linecode': 'oh_3p_type1'}


def _edited(tree, changes=None, insert=(), at=5):
    ''' A copy of an OpenDSS tree with changes made to its objects ({object name with its class, in lower case: {key: value}},
	a value of None removing the key) and the objects of insert put in at position at. '''
    edited = copy.deepcopy(tree)
    edited[at:at] = insert
    for ob in edited:
        for key, value in (changes or {}).get(str(ob.get('object', '')).lower(), {}).items():
            if value is None:
                ob.pop(key, None)
            else:
                ob[key] = value
    return edited


def _costsFile(workDir, changes=None, drop=(), extra=''):
    ''' An input_defaultCosts.csv in workDir: the bundled rows with changes ({kind: 'unit_cost,unit,fixed_cost,life_years,maintenance_cost_per_unit_per_year'}), the
	kinds in drop left out, and extra rows added. Returns its path. '''
    bundled = bundledFile(model.DEFAULT_COSTS).read_text().splitlines()
    rows = [bundled[0]] + [f'{row.split(",")[0]},{(changes or {}).get(row.split(",")[0], ",".join(row.split(",")[1:]))}' for row in bundled[1:] if row.split(',')[0] not in drop]
    return _written(workDir / 'costs_test.csv', '\n'.join(rows) + '\n' + extra)


class _FullEvaluator(model.Evaluator):
    ''' An Evaluator that simulates every group for every portfolio, to check that keeping the existing circuit's outcome for the
	groups a portfolio cannot change (affectedGroups) gives the same results. '''

    def affectedGroups(self, upgrades, state, base):
        ''' Return every group of outages, so that every group is simulated for every portfolio. '''
        return set(range(len(self.groups)))


# The standards, books, reports, tools and agencies the Help page names as sources, and what a formula has.
SOURCES = re.compile(r'IEEE|ANSI|NFPA|\bRUS\b|\bCFR\b|\bOMB\b|\bEIA\b|\bEPRI\b|FEMA|\bDOE\b|Brown|Willis|Short\b|Venkata|Pahwa|S&C|ICE Calculator|REopt|Handbook|Hydro One|Connexus|San Diego|Duke|Puget|Iowa REC|OpenDSS\'s|\bpp?\. ?\d')
FORMULA = re.compile(r'=|×| x |\+|\d [-/*] |[A-Z] [-/*] |\bminus\b')


def _plainTip(text):
    ''' Whether a tooltip names no source and holds no formula. '''
    return not SOURCES.search(text) and not FORMULA.search(text)


def _testInputs():
    ''' The input registry: defaults read back as typed values, bounds and choices are enforced, a lower bound can be open
	(the Benefit/Cost Floor must be above 0), every tooltip is one or two sentences on what its input is and then an
	example, the seven Materials per Repair inputs and the sourced price defaults, a file input has a file when the file
	its stored name names is in the model directory and a file not there is no file for an optional input and an error for
	a required one in use, and the form has every input, omf's file chooser with its Clear for each file and the file
	inputs' names. '''
    p = model.readInputs(model.defaultInputs())
    changed = lambda key, value: model.readInputs({**model.defaultInputs(), key: value})
    assert p['manualSwitchingMinutes'] == 60.0 and p['momentaryMinutes'] == 5.0 and p['extentMethod'] == 'zones' and p['fuseCoordination'] == 'saving' and p['tieSpareKw'] == 1000
    # Every input has a default. Every tooltip is one or two sentences on what its input is and then one sentence that gives
    # an example, the Customer File's and the Custom User Upgrades' alone keeping one more sentence after their examples, which
    # tells a user of another circuit to clear the bundled file or upload one of its own, with neither "The default of" nor
    # the word realistic. No tooltip has a colon or a semicolon, names a source or holds a formula (_plainTip). The Budget defaults to $250,000 and sits in Outage Costs and
    # Economics beside the Discount Rate, a blank still meaning no limit, and the form has no Targets. The form's sections
    # hold the custom user upgrades and the default model upgrades apart.
    # A tooltip's sentences, split where a period and a space come before a capital letter or a digit, so that a page number
    # such as "p. 521" or "pp. 51-52" stays inside its sentence.
    sentences = lambda text: re.split(r'(?<=[.])(?<!\bp[.])(?<!\bpp[.])\s+(?=[A-Z0-9])', text)
    examples = {e['key']: [i for i, sentence in enumerate(sentences(e['tip'])) if sentence.startswith('For example, ')] for e in model.INPUTS}
    assert len(model.INPUTS) == 45 and all(e['default'] != '' for e in model.INPUTS)
    short = lambda e: (len(examples[e['key']]) == 1 and examples[e['key']][0] in (1, 2)
        and len(sentences(e['tip'])) == examples[e['key']][0] + (2 if e['key'] in ('customers', 'customUserUpgrades') else 1)
        and 'The default of' not in e['tip'] and 'realistic' not in e['tip'].lower())
    assert all(short(e) for e in model.INPUTS), [e['key'] for e in model.INPUTS if not short(e)]
    assert all(':' not in e['tip'] and ';' not in e['tip'] for e in model.INPUTS), [e['key'] for e in model.INPUTS if ':' in e['tip'] or ';' in e['tip']]
    assert all(_plainTip(e['tip']) for e in model.INPUTS), [e['key'] for e in model.INPUTS if not _plainTip(e['tip'])]
    assert model.INPUT_BY_KEY['customers']['tip'].endswith('a value of lost load of $600 a kWh for the water service they lose. For another circuit, clear this file or upload one of that circuit\'s own loads.')
    assert model.INPUT_BY_KEY['budget']['tip'] == ('Up-front cost limit for the default model upgrades and the custom user upgrades together. Leave blank for no limit. For example, '
        'iowa240\'s 194 customers at about $320 a customer a year would receive a budget of about $250,000 over a 4-year work plan.')
    assert p['budget'] == 250000.0 and changed('budget', '')['budget'] is None and model.INPUT_BY_KEY['budget']['section'] == 'Outage Costs and Economics'
    # The seven Materials per Repair inputs, one for each component type in the order of COMPONENT_TYPES, the three kinds of
    # transformer each with its own, at the researched defaults, and the Business Electricity Price and the Utility Margin at
    # their sourced defaults.
    materials = [e for e in model.INPUTS if e['key'].startswith('materials')]
    assert [(e['key'], e['label'], e['default']) for e in materials] == [('materialsOverheadLine', 'Materials per Repair: Overhead Line ($)', '200'),
        ('materialsUndergroundLine', 'Materials per Repair: Underground Line ($)', '600'), ('materialsServiceTransformer', 'Materials per Repair: Service Transformer ($)', '2400'),
        ('materialsSubstationTransformer', 'Materials per Repair: Substation Transformer ($)', '80000'), ('materialsVoltageRegulator', 'Materials per Repair: Voltage Regulator ($)', '8000'),
        ('materialsSwitch', 'Materials per Repair: Switch ($)', '3700'), ('materialsLoad', 'Materials per Repair: Load ($)', '150')]
    assert all(e['section'] == 'Outage Costs and Economics' and (e['lo'], e['hi']) == (0, 1e7) for e in materials) and [e['newLine'] for e in materials] == [True] + [False] * 6
    assert [e['key'] for e in model.INPUTS].index('materialsOverheadLine') == [e['key'] for e in model.INPUTS].index('crewCostPerHour') + 1
    assert (p['electricityPricePerKwh'], p['utilityMarginPerKwh']) == (0.13, 0.04)
    assert [e['key'] for e in model.INPUTS].index('discountRate') == [e['key'] for e in model.INPUTS].index('budget') + 1
    assert 'Targets' not in model.SECTIONS and not any(key.startswith('target') for key in model.INPUT_BY_KEY)
    assert [e['key'] for e in model.INPUTS if e['section'] == 'Custom User Upgrades'] == ['customUserUpgrades'] and [e['key'] for e in model.INPUTS if e['section'] == 'Default Model Upgrades'] == [
        'defaultModelUpgrades', 'defaultCosts', 'benefitCostFloor', 'trimmingEffectiveness', 'coveredConductorEffectiveness', 'hardeningEquipmentEffectiveness',
        'hardeningWindIceHeatEffectiveness', 'animalGuardEffectiveness']
    # The Automated Switching Time, 2 minutes by default, sits beside the Manual Switching Time and must be given.
    assert p['automatedSwitchingMinutes'] == 2.0 and changed('automatedSwitchingMinutes', '10')['automatedSwitchingMinutes'] == 10.0
    assert [e['key'] for e in model.INPUTS].index('automatedSwitchingMinutes') == [e['key'] for e in model.INPUTS].index('manualSwitchingMinutes') + 1
    # The Islands section comes last, its three files optional and none bundled, so their name boxes start empty, and an island
    # carries every load of it by default.
    assert model.SECTIONS[-1] == 'Islands' and [e['key'] for e in model.INPUTS if e['section'] == 'Islands'] == ['islands', 'islandHours', 'criticalLoads', 'islandLoadShedding']
    unbundled = ('islands', 'islandHours', 'criticalLoads')
    assert p['islandLoadShedding'] == 'off' and [(model.defaultInputs()[key + 'DataFileName'], model.defaultInputs()[key + 'FileName']) for key in unbundled] == [('input_islands.csv', ''),
        ('input_islandHours.csv', ''), ('input_criticalLoads.csv', '')]
    # The file inputs, read with a model directory that holds the five bundled files under their stored names.
    folder = Path(tempfile.mkdtemp(prefix='outageResilience_test_inputs_'))
    for entry in model.INPUTS:
        if entry['kind'] == 'file' and entry['key'] not in unbundled:
            shutil.copyfile(bundledFile(entry['default']), folder / entry['default'])
    filed = lambda inputs: model.readInputs(inputs, folder)
    def cleared(key, inputs):
        ''' readInputs with the file of input key out of the directory, as omf's runModel leaves it after the page's Clear,
		and the file put back afterwards. '''
        path = folder / model.INPUT_BY_KEY[key]['default']
        saved = path.read_bytes()
        path.unlink()
        try:
            return filed(inputs)
        finally:
            path.write_bytes(saved)
    read = filed(model.defaultInputs())
    assert read['outagesDataFileName'] == model.DEFAULT_OUTAGES and read['customersDataFileName'] == model.DEFAULT_CUSTOMERS and read['defaultCostsDataFileName'] == model.DEFAULT_COSTS and p['outageSource'] == 'outages'
    assert p['shown']['outages'] and not p['shown']['failureRates'] and p['shown']['customers'] and p['shown']['discountRate']
    # A file input has a file when the file its stored name names is in the model directory. A file that is not there, as
    # after the page's Clear, and a blank stored name are no file. The Customer File and the Custom User Upgrades file are
    # optional, so a run goes without them (None). The Outages File, the Failure Rates File and the Default Model Upgrade
    # Costs are required, so a missing file is an error that names the input while the input is in use, and none while it
    # is not, the Failure Rates File with the outage record selected and the Outages File with failure rates. A stored name
    # missing from the inputs takes the bundled default's, and without the model directory the file inputs are left out.
    assert [e['key'] for e in model.INPUTS if e['kind'] == 'file' and e['optional']] == ['customers', 'customUserUpgrades', *unbundled] and all(read[key + 'DataFileName'] is None for key in unbundled)
    assert cleared('customers', model.defaultInputs())['customersDataFileName'] is None and filed({**model.defaultInputs(), 'customUserUpgradesDataFileName': ' '})['customUserUpgradesDataFileName'] is None
    for key in ('outages', 'defaultCosts'):
        _raises(f'"{model.INPUT_BY_KEY[key]["label"]}" needs a file. Choose a file for it.', cleared, key, model.defaultInputs())
    rates = {**model.defaultInputs(), 'outageSource': 'rates'}
    _raises('"Failure Rates File" needs a file. Choose a file for it.', cleared, 'failureRates', rates)
    assert cleared('failureRates', model.defaultInputs())['failureRatesDataFileName'] is None and cleared('outages', rates)['outagesDataFileName'] is None
    assert filed({k: v for k, v in model.defaultInputs().items() if k != 'customersDataFileName'})['customersDataFileName'] == model.DEFAULT_CUSTOMERS
    _raises('"Outages File" needs a file. Choose a file for it.', filed, {**model.defaultInputs(), 'outagesDataFileName': ''})
    assert not any(key.endswith('DataFileName') for key in p) and all(Path(folder, e['default']).is_file() for e in model.INPUTS if e['kind'] == 'file' and e['key'] not in unbundled)
    shutil.rmtree(folder)
    # The Load Growth, 2.5% a year by default, typed like the Discount Rate, the only input of the protection rules.
    assert p['loadGrowth'] == 0.025 and model.INPUT_BY_KEY['loadGrowth']['section'] == model.SECTIONS[0] and changed('loadGrowth', '0')['loadGrowth'] == 0.0
    # The benefit/cost floor of the greedy search: 1 by default, any number above 0.
    assert p['benefitCostFloor'] == 1.0 and changed('benefitCostFloor', '0.001')['benefitCostFloor'] == 0.001
    # Default Model Upgrades, On by default.
    assert p['defaultModelUpgrades'] == 'on' and changed('defaultModelUpgrades', 'Off')['defaultModelUpgrades'] == 'off'
    # The Manual Switching Time must be given.
    _raises('"Manual Switching Time (min)" needs a number between 0 and 1440.', changed, 'manualSwitchingMinutes', '')
    assert changed('fuseCoordination', 'Blowing')['fuseCoordination'] == 'blowing'
    # The effectiveness inputs, in the Default Model Upgrades section with the researched defaults, each a share from 0 to 1. They
    # set the shares the evaluator applies, hardening's two by cause, equipment and wind, ice and heat, and covered conductor's
    # one for both of its causes.
    keys = ('trimmingEffectiveness', 'coveredConductorEffectiveness', 'hardeningEquipmentEffectiveness', 'hardeningWindIceHeatEffectiveness', 'animalGuardEffectiveness')
    assert [p[key] for key in keys] == [0.25, 0.5, 0.3, 0.2, 0.8] and all(model.INPUT_BY_KEY[key]['section'] == 'Default Model Upgrades' and (model.INPUT_BY_KEY[key]['lo'], model.INPUT_BY_KEY[key]['hi']) == (0, 1) for key in keys)
    assert [model.INPUT_BY_KEY[key]['label'] for key in keys] == ['Trimming Effectiveness', 'Covered Conductor Effectiveness', 'Hardening Effectiveness on Equipment',
        'Hardening Effectiveness on Wind, Ice and Heat', 'Animal Guard Effectiveness'] and {key for causes in model.EFFECTIVENESS_INPUTS.values() for key in causes.values()} == set(keys)
    assert model.effectivenessShares(p) == model.effectivenessShares() == {'vegetation': {'vegetation': 0.25}, 'covered': {'vegetation': 0.5, 'wildlife': 0.5}, 'harden': {'equipment': 0.3, 'wind_ice_heat': 0.2},
        'animal_guard': {'wildlife': 0.8}}
    assert model.effectivenessShares(changed('coveredConductorEffectiveness', '0.7'))['covered'] == {'vegetation': 0.7, 'wildlife': 0.7} and model.effectivenessShares(changed('trimmingEffectiveness', '1'))['vegetation'] == {'vegetation': 1.0}
    # A value out of bounds or not a choice stops with a message that names the input (and, for two, says what it must be).
    for key, value, words in (('discountRate', '0.9', '"Discount Rate" must be a number between 0 and 0.5'), ('discountRate', 'seven', ''), ('momentaryMinutes', '', ''),
            ('extentMethod', 'magic', ''), ('minRestoredPu', '1.2', ''), ('fuseCoordination', 'melting', ''), ('benefitCostFloor', '0', '"Benefit/Cost Floor" must be a number above 0 and at most 1e+06; got "0"'),
            ('benefitCostFloor', '-1', ''), ('benefitCostFloor', 'one', ''), ('defaultModelUpgrades', 'maybe', 'must be one of on, off; got "maybe"'),
            ('automatedSwitchingMinutes', '', '"Automated Switching Time (min)" needs a number between 0 and 1440'), ('automatedSwitchingMinutes', '-1', ''),
            ('animalGuardEffectiveness', '1.5', '"Animal Guard Effectiveness" must be a number between 0 and 1; got "1.5"'), ('hardeningWindIceHeatEffectiveness', '', ''),
            ('loadGrowth', '0.3', '"Load Growth (per year)" must be a number between 0 and 0.2; got "0.3"'), ('loadGrowth', '', '')):
        _raises([model.INPUT_BY_KEY[key]['label'], words], changed, key, value)
    form = model._formHtml()
    unnamed = [name for name in (entry['key'] + ('DataFileName' if entry['kind'] == 'file' else '') for entry in model.INPUTS) if f"'{name}'" not in form and f'name="{name}"' not in form]
    assert not unnamed, unnamed
    assert form.count('data-show-key="outageSource" data-show-value="outages"') == 1 and form.count('class="orBreak"') == sum(1 for e in model.INPUTS if e['newLine'])
    assert form.count('data-min-open="1"') == 1 and 'id="benefitCostFloor" name="benefitCostFloor"' in form
    # Each number's pattern as written, its sign in [+\-] since browsers compile a pattern with the v flag, the optional
    # number's pattern taking a blank too. Every number but the optional one, the Budget, is marked required, so that the
    # browser stops a blank one before the form is posted, and no number sits in a block that a choice hides, which would
    # keep the browser from showing its message.
    numbers = {e['key']: re.search(f'<input type="text" id="{e["key"]}" [^>]*>', form).group(0) for e in model.INPUTS if e['kind'] == 'number'}
    optional = [key for key, tag in numbers.items() if 'required="required"' not in tag]
    assert len(numbers) == 31 and optional == [e['key'] for e in model.INPUTS if e['kind'] == 'number' and e['optional']] == ['budget'] and form.count('required="required"') == 30 and 'data-optional' not in form and not any(e['showWhen'] for e in model.INPUTS if e['kind'] == 'number'), optional
    assert all(r'pattern="^(\d*\.?\d+([eE][+\-]?\d+)?)?$"' in numbers[key] for key in optional) and all(r'pattern="^\d*\.?\d+([eE][+\-]?\d+)?$"' in tag for key, tag in numbers.items() if key not in optional)
    assert '<!-- REGISTRY INPUTS -->' not in model.template.render(allInputDataDict=model.defaultInputs(), allOutputDataDict=None, modelStatus='stopped', modelName=model.modelName)
    # The eight file inputs on the page, here with the Customer File cleared as omf keeps it after a run, its stored name kept
    # and its name box empty. Each is omf's file chooser with Clear in its menu, and its file input is named for the stored
    # name, which omf saves an upload under. The required ones are marked for the page's check (orValidate), the optional
    # ones not.
    files = [e for e in model.INPUTS if e['kind'] == 'file']
    page = model.template.render(allInputDataDict={**model.defaultInputs(), 'customersFileName': ''}, allOutputDataDict=None, modelStatus='stopped', modelName=model.modelName)
    assert len(files) == 8 and page.count('<button type="button" data-action="clear">Clear</button>') == 8 and all(f'<input id="{e["key"]}File" name="{e["default"]}" type="file" accept=".csv"' in page for e in files)
    assert '<input id="customersDataFileName" name="customersDataFileName" value="input_customers.csv" type="hidden">' in page and '<input id="customersFileName" name="customersFileName" value="" readonly class="uploadFileName" placeholder="No file chosen"' in page
    marks = {e['key']: re.search(r'<div class="shortInput"([^>]*)><label class="tooltip">' + re.escape(html.escape(e['label'])) + '<', form).group(1) for e in files}
    assert {key: 'data-required-file="1"' in mark for key, mark in marks.items()} == {'outages': True, 'failureRates': True, 'customers': False, 'customUserUpgrades': False, 'defaultCosts': True, **dict.fromkeys(unbundled, False)}, marks


def _testCallerInputs(workDir):
    ''' The inputs for a program that runs the model (CALLER_INPUTS): their defaults, the names they make (Names), the sections,
	the dollar switch, the timeline's colors, the errors, their hidden fields in the form, the inputs that a run no longer has and
	the calling program's own logs, which the page alone knows (_callerLogs). '''
    defaults = model.defaultInputs()
    assert {key: defaults[key] for key in model.CALLER_INPUTS} == model.CALLER_INPUTS and not set(model.CALLER_INPUTS) & set(model.INPUT_BY_KEY)
    # A blank or a missing input takes its default, as a form of an older study posts them.
    blank = {**defaults, **dict.fromkeys(model.CALLER_INPUTS, '')}
    missing = {key: value for key, value in defaults.items() if key not in model.CALLER_INPUTS}
    assert model.readInputs(blank) == model.readInputs(missing) == model.readInputs(defaults) and model.pageSettings(blank) == model.pageSettings(None) == model.pageSettings(defaults)
    own = model.Names()
    assert (own.existing, own.theExisting, own.upgraded, own.theUpgraded) == ('Existing circuit', 'the existing circuit', 'Upgraded circuit', 'the upgraded circuit')
    assert (own.island, own.islands, own.anIsland, own.islandTitle) == ('island', 'islands', 'an island', 'Island')
    # Without a phrase a name is quoted in a sentence, unless it is a circuit's.
    names = model.Names({'existingCircuitName': 'Base circuit', 'upgradedCircuitName': ' With  microgrids ', 'islandName': 'microgrid'})
    assert (names.theExisting, names.upgraded, names.theUpgraded) == ('the base circuit', 'With microgrids', 'the "With microgrids" circuit') and (names.anIsland, names.islandTitle) == ('a microgrid', 'Microgrid')
    assert model.Names({'upgradedCircuitPhrase': 'the circuit with the microgrids'}).theUpgraded == 'the circuit with the microgrids'
    # The sections come in the page's order.
    assert model.shownSections('all') == list(model.PAGE_SECTIONS) and model.shownSections('outageLog, timeline, logs restoration') == ['logs', 'restoration', 'timeline', 'outageLog']
    changed = lambda **inputs: model.readInputs({**defaults, **inputs})
    _raises(['shownSections lists charts, maps, but', 'annualCosts'], changed, shownSections='logs charts maps')
    _raises('shownSections lists statistics, upgradeCosts, but', changed, shownSections='statistics upgradeCosts')
    _raises('showDollars must be one of on, off; got "maybe".', changed, showDollars='Maybe')
    assert changed(showDollars='OFF')['showDollars'] == 'off' and not model.pageSettings({'showDollars': 'Off'})['dollars'] and model.pageSettings({'shownSections': 'charts'})['sections'] == list(model.PAGE_SECTIONS)
    _raises('timelineColors must be one of cause, circuit; got "month".', changed, timelineColors='Month')
    assert changed(timelineColors='CIRCUIT')['timelineColors'] == 'circuit' and [model.pageSettings(inputs)['timelineColors'] for inputs in (None, {'timelineColors': 'Circuit'}, {'timelineColors': 'Month'})] == ['cause', 'circuit', 'cause']
    # Hidden fields keep the inputs through a run from the page, each value escaped and none disabled, which a browser would not post.
    page = model.template.render(allInputDataDict={**defaults, 'islandName': '<"micro">'}, allOutputDataDict=None, modelStatus='stopped', modelName=model.modelName)
    fields = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)">', page))
    assert {key: html.unescape(value) for key, value in fields.items()} == {**model.CALLER_INPUTS, 'islandName': '<"micro">'}
    # The inputs of a study from before the caller had logs of its own change nothing, neither its run nor its page, and the form
    # no longer posts them.
    older = {**defaults, 'callerName': 'MicrogridUP', 'callerLogDataFileName': 'input_callerLog.csv'}
    assert model.readInputs(older) == model.readInputs(defaults) and model.pageSettings(older) == model.pageSettings(defaults) and not {'callerName', 'callerLogDataFileName'} & set(defaults)
    page = model.template.render(allInputDataDict=older, allOutputDataDict=None, modelStatus='stopped', modelName=model.modelName)
    assert dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)">', page)) == model.CALLER_INPUTS
    # The program's logs by their addresses as the page sees them, each link's text its file's base name.
    logs = {'name': 'MicrogridUP', 'warningCount': 2, 'warnings': 'microgridUP_resilience_warnings.csv', 'workflow': '../a%20run/work%26flow.csv?v=1'}
    assert model._callerLogs(logs) == {'name': 'MicrogridUP', 'warningCount': 2, 'warnings': {'address': 'microgridUP_resilience_warnings.csv', 'file': 'microgridUP_resilience_warnings.csv'},
        'workflow': {'address': '../a%20run/work%26flow.csv?v=1', 'file': 'work&flow.csv'}}
    assert model._callerLogs({'name': ' Micro  gridUP ', 'warningCount': 0, 'warnings': None}) == {'name': 'Micro gridUP', 'warningCount': 0, 'warnings': None, 'workflow': None}
    for changes, words in (({'name': ' '}, 'callerLogs needs a name, the name of the calling program.'), ({'name': None}, 'callerLogs needs a name'),
            *(({'warningCount': count}, 'The warningCount of callerLogs must be a whole number of 0 or more; got ' + repr(count) + '.') for count in (-1, 2.0, '2', True, None)),
            ({'warnings': None}, 'callerLogs counts 2 warnings of MicrogridUP and has no address of the file that holds them, warnings.'), ({'warningCount': 1, 'warnings': ''}, 'callerLogs counts 1 warning of MicrogridUP'),
            ({'warningCount': 0}, 'callerLogs has the address of a warnings file of MicrogridUP, microgridUP_resilience_warnings.csv, and counts 0 warnings.')):
        _raises(words, model._callerLogs, {**logs, **changes})


def _testHelpers():
    ''' CSV reading (exact columns, optional columns, line numbers, no comment rows, quoted commas), cell values, OpenDSS
	lists, GridLAB-D numbers, underground names, the annuity factors and the natural order of names. '''
    rows = model._csvRows('A, b\n1,2\n\n"x, y",4\n', 'T', ('a', 'b'))
    assert rows == [{'a': '1', 'b': '2', '_line': 2}, {'a': 'x, y', 'b': '4', '_line': 4}] and model._csvRows('', 'T', ('a',)) == []
    _raises('Missing: b', model._csvRows, 'a\n1\n', 'T', ('a', 'b'))
    _raises(['T must have exactly the columns a, b.', 'Not read by the model: c'], model._csvRows, 'a,b,c\n1,2,3\n', 'T', ('a', 'b'))
    _raises('the column a appears more than once', model._csvRows, 'a,a\n1,2\n', 'T', ('a',))
    _raises('T, line 2: comment rows are not allowed', model._csvRows, 'a,b\n#1,2\n', 'T', ('a', 'b'))
    _raises('T, line 2: 3 cells for 2 columns', model._csvRows, 'a,b\nx,y,z\n', 'T', ('a', 'b'))
    # Optional columns: any of them may be in the header, the ones left out read as blank, and anything else is an error.
    assert model._csvRows('c,a\n3,1\n', 'T', ('a',), ('b', 'c')) == [{'a': '1', 'b': '', 'c': '3', '_line': 2}] and model._csvRows('a\n1\n', 'T', ('a',), ('b',)) == [{'a': '1', 'b': '', '_line': 2}]
    _raises(['T must have the column a and may have b, nothing else.', 'Not read by the model: d'], model._csvRows, 'a,d\n1,2\n', 'T', ('a',), ('b',))
    _raises('Missing: a', model._csvRows, 'b\n1\n', 'T', ('a',), ('b',))
    assert model._number('3', 'W', lo=1, whole=True) == 3 and model._number('0.5', 'W', hi=1) == 0.5
    for bad in ('2.5', '0', 'x', ''):
        _raises('W must be a whole number from 1 up', model._number, bad, 'W', lo=1, whole=True)
    assert model._isoTime('2024-06-01 08:30:00', 'W') == pd.Timestamp('2024-06-01 08:30') == model._isoTime('2024-06-01T08:30', 'W') and model._isoTime('2024-06-01', 'W').hour == 0
    _raises('W must be an ISO 8601 time', model._isoTime, '6/1/2024 08:30', 'W')
    _raises('W is not a real date or time', model._isoTime, '2024-02-30 01:00', 'W')
    assert model._dssList(['13.8', '0.208']) == ['13.8', '0.208'] and model._dssList('[7.9677,0.12,0.12]') == ['7.9677', '0.12', '0.12']
    # GridLAB-D values, complex ones by their real part, each unit of GLD_UNITS converted to feet, volts or watts, spelled as
    # GridLAB-D spells it, with or without a space, and a unit of another kind, a unit the model does not know and an
    # expression refused.
    assert model._gldNumber('100+20j', 'power') == (100.0, None) and abs(model._gldNumber('100+60d', 'power')[0] - 50) < 1e-9 and model._gldNumber('-2.5e3', 'power') == (-2500.0, None)
    assert [model._gldNumber(value, kind)[0] for value, kind in (('7200 V', 'voltage'), ('7200V', 'voltage'), ('7.2 kV', 'voltage'), ('1 mile', 'length'), ('300 ft', 'length'), ('1 m', 'length'),
        ('15 kVA', 'power'), ('1000+500j VA', 'power'), ('2 kW', 'power'), ('40 W', 'power'))] == [7200.0, 7200.0, 7200.0, 5280.0, 300.0, 3.28084, 15000.0, 1000.0, 2000.0, 40.0]
    assert [model._gldNumber(value, kind)[1] for value, kind in (('300 kV', 'length'), ('5 hp', 'power'), ('2 km', 'length'), ('7200 v', 'voltage'), ('scadaLoads.value*3000', 'power'))] == [
        'unit', 'unit', 'unit', 'unit', 'expression']
    assert model._undergroundByName('ug_3p', 'x') and model._undergroundByName('', 'line_ug') and model._undergroundByName('ug3p', '') and model._undergroundByName('cable_1', '') and not model._undergroundByName('plug', 'oh_3p')
    assert abs(model._crf(0.07, 20) - 0.0943929) < 1e-6 and abs(model._annuity(0.07, 20) * model._crf(0.07, 20) - 1) < 1e-12 and model._crf(0, 4) == 0.25
    # Outage IDs in the order of their numbers, the failure rates' outages by rate row and then component.
    assert sorted(['10', 'R10-l_1', 'gust', '2', 'R2-l_9', 'R2-l_10', 'Tree1'], key=model._naturalKey) == ['2', '10', 'gust', 'R2-l_9', 'R2-l_10', 'R10-l_1', 'Tree1']


def _testCircuit(tree, feeder):
    ''' The OpenDSS reader and the Feeder: topology, devices (the circuit's own, and the tests' set on a Feeder), zones, name
	lookups, load shapes (as OpenDSS runs them: the shape a load names, else flat at its kW), load phases, the circuits it
	refuses (no source bus, a closed loop, and the others), and generation already in the circuit. Returns a feeder with such
	generation. '''
    # Every load reachable, three feeders below their breakers, split-bus terminals kept apart.
    assert len(feeder.loads) == 194 and feeder.kind == 'dss' and feeder.source == 'eq_source_bus' and feeder.loadsBelowElement('line.cb_102') == []
    assert len(feeder.loadsBelowElement('line.cb_101')) == 15 and len(feeder.loadsBelowElement('line.cb_201')) == 44 and len(feeder.loadsBelowElement('line.cb_301')) == 135
    assert feeder.devices['line.cb_202'] == 'switch' and feeder.devices['line.cb_301'] == 'breaker' and feeder.devices['line.l_3107_3140'] == 'fuse' and abs(feeder.lengthFeet('line.l_1001_1002') - 2967) < 1e-6
    assert feeder.componentType('line.l_2026_2027') == 'overhead_line' and feeder.componentType('line.l_1001_1002') == 'underground_line' and feeder.componentType('line.cb_202') == 'switch'
    assert feeder.clearingElement('line.l_3030_3035', feeder.devices, model.PROTECTIVE_DEVICES) == 'line.cb_301' and feeder.clearingElement('line.l_3140_3148', feeder.devices, model.PROTECTIVE_DEVICES) == 'line.l_3107_3140'
    feeder.validate()
    # Zones. Every energized line sits in exactly one zone, headed by the nearest protective device at or above it or by the source.
    zoneLines = [f for members in feeder.topology().zones.values() for f in members if feeder.elements[f]['type'] == 'line']
    energized = [full for full, el in feeder.elements.items() if el['type'] == 'line' and full in feeder.up]
    assert sorted(zoneLines) == sorted(energized) and all(head is None or feeder.devices[head] in model.PROTECTIVE_DEVICES for head in feeder.topology().zones)
    # Phases and bus voltages come from the circuit, and _testTopology tests the structure built on them.
    assert feeder.elements['line.l_1001_1002']['phases'] == 3 and feeder.elements['line.l_2006_2007']['phases'] == 1 and feeder.elements['transformer.sub_xfmr']['phases'] == 3 and not feeder.kvLn
    # Name lookups: any letter case, with or without the class; an unknown name is an error.
    assert feeder.element('L_3030_3035', 'W') == feeder.element('line.l_3030_3035', 'W') == 'line.l_3030_3035' and feeder.component('t_3052', 'W') == 'transformer.t_3052'
    assert feeder.load('LOAD_1003', 'W') == feeder.component('load.load_1003', 'W') == 'load_1003' and feeder.bus('BUS2026', 'W') == 'bus2026'
    for lookup, name, words in ((feeder.element, 'x', 'element named "x"'), (feeder.component, 'x', 'element or load named "x"'), (feeder.load, 'bus1003', 'load named "bus1003"'),
            (feeder.bus, 'bus9999', 'energized bus named "bus9999"')):
        _raises(f'W: the circuit has no {words}', lookup, name, 'W')
    # iowa240 has no protective devices of its own, only its 9 switches and a fuse on every service transformer. The model
    # assumes a circuit breaker where each of its three feeders leaves the substation, in place of the switch there, which
    # keeps the switch's role of isolating a section since a breaker is a switching device too, and warns, naming the
    # feeders and saying that the upgraded circuit file holds them, as an OpenDSS circuit's does. The tests' circuit has breakers
    # there of its own, so it gets none.
    assumed = []
    plain = model.Feeder(tree, assumed)
    assert set(plain.devices.values()) == {'switch', 'fuse', 'breaker'} and plain.assumedBreakers == ['line.cb_101', 'line.cb_201', 'line.cb_301'] and 'breaker' in model.SWITCHING_DEVICES
    assert all(plain.devices[e] == 'breaker' and plain.elements[e]['switch'] and plain.componentType(e) == 'switch' for e in plain.assumedBreakers) and all(plain.isServiceTransformer(f) for f, typ in plain.devices.items() if typ == 'fuse')
    assert sum(1 for typ in plain.devices.values() if typ == 'fuse') == 194 and sum(1 for typ in plain.devices.values() if typ == 'switch') == 6 and feeder.devices == {**plain.devices, **dict(TEST_DEVICES)}
    assert assumed == ['Each feeder is assumed to have a circuit breaker where it leaves the substation. Feeders cb_101, cb_201 and cb_301 have none in the circuit, so the model '
        'adds one at the head of each and writes them into the upgraded circuit file.'] and feeder.assumedBreakers == []
    # A relay or recloser at a feeder's head is its breaker, and one farther out is not, nor is a fuse anywhere else.
    own = model.readOpenDss(tree)
    own.devices.update({'line.cb_201': 'recloser', 'line.l_3030_3035': 'breaker', 'line.l_1001_1002': 'fuse'})
    partly = []
    assert model.Feeder(own, partly).assumedBreakers == ['line.cb_101', 'line.cb_301'] and partly == ['Each feeder is assumed to have a circuit breaker where it leaves the substation. '
        'Feeders cb_101 and cb_301 have none in the circuit, so the model adds one at the head of each and writes them into the upgraded circuit file.']
    # A fuse where the model would put a breaker is that feeder's head device, since an element holds one device, so the
    # feeder gets no breaker, and the run warns that nothing above the fuse recloses. A sectionalizer there is an error, since
    # it counts the trips of a breaker or recloser above it.
    own.devices['line.cb_301'] = 'fuse'
    fused = []
    headFused = model.Feeder(own, fused)
    assert headFused.assumedBreakers == ['line.cb_101'] and headFused.headFuses == ['line.cb_301'] and headFused.devices['line.cb_301'] == 'fuse' and fused == [
        'Each feeder is assumed to have a circuit breaker where it leaves the substation. Feeder cb_101 has none in the circuit, so the model adds one at its head and writes it into '
        'the upgraded circuit file.', 'The fuse at cb_301, the head of feeder cb_301, is that feeder\'s head device, so the model assumes no circuit breaker there. Nothing above the fuse '
        'recloses, so every fault it clears blows it, a temporary one too, and its customers wait for a crew to replace it.']
    # A temporary fault below the fuse blows it under either Fuse Coordination setting, so its 135 loads are out for the
    # Manual Switching Time until a crew replaces it, and nobody else blinks. A permanent one is cleared by the fuse.
    for blowing in (False, True):
        blown = model.ZoneExtent(headFused, 60.0, fuseBlowing=blowing).status(model.Outage('t', 'line.l_3001_3003', 2, 'vegetation', 1.0, 'test'), model.NetworkState(headFused))
        assert set(blown.minutes) == set(headFused.loadsBelowElement('line.cb_301')) and set(blown.minutes.values()) == {60.0} and blown.device == 'cb_301', blowing
    cleared = model.ZoneExtent(headFused, 60.0).status(model.Outage('p', 'line.l_3001_3003', 120, 'vegetation', 1.0, 'test'), model.NetworkState(headFused))
    assert cleared.device == 'cb_301' and set(cleared.minutes) <= set(headFused.loadsBelowElement('line.cb_301')) and max(cleared.minutes.values()) == 120
    own.devices['line.cb_301'] = 'sectionalizer'
    _raises(['cb_301 carries a sectionalizer in the circuit, where the model puts the circuit breaker it assumes for a feeder with none of its own', 'counts the trips of a breaker or '
        'recloser above it, which a feeder\'s head has none of', 'or move the sectionalizer one element down'], model.Feeder, own)
    # A name several classes share must be written with its class.
    twice = _protected(tree + [{'!CMD': 'new', 'object': 'reactor.cb_101', 'bus1': 'bus1001.1.2.3', 'bus2': 'bus1001r.1.2.3'},
        {'!CMD': 'new', 'object': 'load.l_3030_3035', 'bus1': 'bus3035.1', 'kw': '1', 'kv': '0.12'}])
    _raises(['"cb_101" names line.cb_101 and reactor.cb_101', 'e.g. line.cb_101'], twice.element, 'cb_101', 'W')
    assert twice.devices['line.cb_101'] == 'breaker' and twice.component('load.l_3030_3035', 'W') == 'l_3030_3035' and twice.component('line.l_3030_3035', 'W') == 'line.l_3030_3035'
    _raises('"l_3030_3035" names both load.l_3030_3035 and line.l_3030_3035', twice.component, 'l_3030_3035', 'W')
    # Load shapes: a load that names none is flat at its kW (nominal kW of load_1003 to load_1006: 15.29, 6.892, 4.916, 5.04);
    # multipliers, actual kW (useactual), minute steps and pmult are read; status=fixed keeps a load flat.
    assert feeder.loads['load_1003']['avg_kw'] == feeder.loads['load_1003']['peak_kw'] == 15.29 and feeder.loads['load_1003']['shape'] is feeder.flat
    shapes = model.Feeder(_edited(tree, {'load.load_1003': {'yearly': 'actual'}, 'load.load_1004': {'daily': 'quarter'}, 'load.load_1005': {'yearly': 'pq'}, 'load.load_1006': {'yearly': 'pq', 'status': 'fixed'}}, [
        {'!CMD': 'new', 'object': 'loadshape.actual', 'npts': '24', 'interval': '1', 'useactual': 'yes', 'mult': '[' + ','.join(['50'] * 24) + ']'},
        {'!CMD': 'new', 'object': 'loadshape.quarter', 'npts': '96', 'minterval': '15', 'mult': '[' + ','.join(['0.5'] * 48 + ['1.0'] * 48) + ']'},
        {'!CMD': 'new', 'object': 'loadshape.pq', 'npts': '24', 'interval': '1', 'pmult': '[' + ','.join(['0.5'] * 24) + ']'}]))
    assert shapes.loads['load_1003']['avg_kw'] == 50 and shapes.loadKw('load_1003', 13) == 50 and abs(shapes.loads['load_1005']['avg_kw'] - 0.5 * 4.916) < 1e-9 and shapes.loads['load_1006']['avg_kw'] == 5.04
    assert abs(shapes.loads['load_1004']['avg_kw'] - 0.75 * 6.892) < 1e-9 and abs(shapes.loadKw('load_1004', 13) - 6.892) < 1e-9 and abs(shapes.loadKw('load_1004', 3) - 3.446) < 1e-9
    _raises('load_1003 names loadshape nope, which the circuit does not define', model.Feeder, _edited(tree, {'load.load_1003': {'yearly': 'nope'}}))
    _raises('load_1003 uses loadshape f, but its values come from a file', model.Feeder, _edited(tree, {'load.load_1003': {'yearly': 'f'}}, [{'!CMD': 'new', 'object': 'loadshape.f', 'npts': '24', 'mult': '(file=f.csv)'}]))
    _raises('it has no multipliers', model.Feeder, _edited(tree, {'load.load_1003': {'daily': 'e'}}, [{'!CMD': 'new', 'object': 'loadshape.e', 'npts': '0', 'mult': '[]'}]))
    negative = []
    model.Feeder(_edited(tree, {'load.load_1003': {'kw': '-5'}}), negative)
    assert any('1 loads have negative kW' in w and 'load_1003' in w for w in negative), negative
    # What OpenDSS refuses, an object defined twice in its class, is an error.
    _raises('defines 1 objects twice in one class, which OpenDSS refuses: load.load_1003', model.Feeder, tree + [dict(next(ob for ob in tree if str(ob.get('object', '')).lower() == 'load.load_1003'))])
    # A line with no length unit or no length. A line with a length and no unit takes the unit the other lines of its line code
    # are written with, l_2026_2027 the ft of oh_3p_type1's other 61 lines, with a warning, and the tree is left as it is, since
    # OpenDSS solves the line as written. With no line code whose other lines lend a unit, l_1006_1007 being the one line of
    # oh_2p_type2, the run stops, and so it does for a length that is not a number.
    borrowed = []
    lent = model.Feeder(_edited(tree, {'line.l_2026_2027': {'units': 'none'}}), borrowed)
    assert lent.lengthFeet('line.l_2026_2027') == 369 == feeder.lengthFeet('line.l_2026_2027') and borrowed[0] == ('1 line has a length and no length unit, so the model takes the unit the '
        'other lines of the same line code are written with, for pricing line work and for failure rates, and OpenDSS solves it as written (l_2026_2027 in ft, as the other lines of '
        'line code oh_3p_type1 are).')
    _raises(['1 line has no length unit, on the line or its line code', 'and no line code whose other lines lend one', '(l_1006_1007). Give the lines'], model.Feeder, _edited(tree, {'line.l_1006_1007': {'units': 'none'}}))
    _raises('1 line has a length that is not a number (l_1006_1007 with length=abc), which is bad syntax', model.Feeder, _edited(tree, {'line.l_1006_1007': {'length': 'abc'}}))
    # A line with no length takes the map distance between its buses times the circuit's own ratio of line length to map
    # distance, 3.55 on iowa240, so l_1006_1007's 815 ft on the map give 2,892 ft. The length goes into the tree the Feeder
    # reads, the model's working copy, in the line's unit, so a Feeder of that tree reads it with no warning. The file the
    # tree came from is not touched. A line with no length and an end without usable coordinates stops the run.
    unmeasured, filled = _edited(tree, {'line.l_1006_1007': {'length': None}}), []
    measured = model.Feeder(unmeasured, filled)
    written = next(ob for ob in unmeasured if str(ob.get('object', '')).lower() == 'line.l_1006_1007')
    assert measured.lengthFeet('line.l_1006_1007') == 2892.4 and abs(measured.distanceFeet('bus1006', 'bus1007') * measured.mapScale() - 2892.4) < 0.05 and written['length'] == '2892.4'
    assert filled[0] == ('1 line has no length, so the model gives it the straight map distance between its buses times the circuit\'s own ratio of line length to map distance, '
        '3.55, and writes the length into its working copy of the circuit, since OpenDSS would take the line as 1 unit long (l_1006_1007 2,892 ft). The uploaded circuit is unchanged.')
    again = []
    assert model.Feeder(unmeasured, again).lengthFeet('line.l_1006_1007') == 2892.4 and not any('no length' in w for w in again)
    unplaced = [ob for ob in _edited(tree, {'line.l_1006_1007': {'length': None}}) if not (ob.get('!CMD') == 'setbusxy' and str(ob.get('bus')).lower() == 'bus1007')]
    _raises(['1 line has no length, and the model cannot take one from the map, since the two buses of each do not both have a usable latitude and longitude', '(l_1006_1007)'], model.Feeder, unplaced)
    # A line with no length whose two buses sit at one point is a jumper, with no length, no line work and no failures from
    # per-mile rates, with a warning, and the working copy writes it 1 ft long in its unit, the miles of its line code when it
    # names no unit of its own, so that OpenDSS does not take it as a mile long. l_1006_1007 with no length and no unit, and
    # bus1007 moved onto bus1006.
    atBus1006 = next((ob['x'], ob['y']) for ob in tree if ob.get('!CMD') == 'setbusxy' and str(ob.get('bus')).lower() == 'bus1006')
    onePoint = [{**ob, 'x': atBus1006[0], 'y': atBus1006[1]} if ob.get('!CMD') == 'setbusxy' and str(ob.get('bus')).lower() == 'bus1007' else ob
        for ob in _edited(tree, {'line.l_1006_1007': {'length': None, 'units': None}})]
    pointWarnings = []
    pointFeeder = model.Feeder(onePoint, pointWarnings)
    pointLine = next(ob for ob in onePoint if str(ob.get('object', '')).lower() == 'line.l_1006_1007')
    assert pointFeeder.elements['line.l_1006_1007']['jumper'] and pointFeeder.lengthFeet('line.l_1006_1007') == 0 and not pointFeeder.isRealLine('line.l_1006_1007')
    assert (pointLine['length'], 'units' in pointLine) == ('0.000189394', False) and abs(float(pointLine['length']) * model.UNITS_TO_FEET['mi'] - 1) < 1e-6 and not pointFeeder.topology().isSpan('line.l_1006_1007')
    pointCopy = pointFeeder.studyCopy(pointFeeder.tree)
    assert pointCopy.elements['line.l_1006_1007']['jumper'] and pointCopy.lengthFeet('line.l_1006_1007') == 0 and not any('no length' in w for w in pointCopy.warnings)
    assert [w for w in pointWarnings if 'no length' in w] == ['1 line has no length and its two buses sit at one point on the map, so the model takes it as a jumper, with no length, no line work '
        'and no failures from per-mile rates, and writes it into its working copy of the circuit 1 ft long, since OpenDSS would take it as 1 unit long (l_1006_1007). The uploaded circuit '
        'is unchanged.']
    # A transformer that a regulator control works is a voltage regulator at any Service Transformer Voltage. At 10 kV
    # iowa240's three regulators, whose windings are 7.9677 kV, are no service transformers and get no assumed cutout, so the
    # circuit reads as it does at the default 1 kV, its component types, its devices and its structure alike.
    atOne, atTen = model.Feeder(tree), model.Feeder(tree, [], 10.0)
    regulators = sorted(full for full, el in atTen.elements.items() if el['regulator'])
    assert regulators == [f'transformer.sub_regulator_{phase}' for phase in 'abc'] and all(atTen.elements[r]['kvs'] == [7.9677, 7.9677] for r in regulators)
    assert all(atTen.componentType(r) == 'voltage_regulator' and not atTen.isServiceTransformer(r) and r not in atTen.devices for r in regulators)
    assert {full: atTen.componentType(full) for full in atTen.elements} == {full: atOne.componentType(full) for full in atOne.elements} and atTen.devices == atOne.devices
    assert atTen.topology().part == atOne.topology().part and atTen.assumedBreakers == atOne.assumedBreakers and atTen.componentType('transformer.sub_xfmr') == 'substation_transformer'
    # A jumper for sure, a line with no length unit written the way OpenDSS writes a switch, with no line code, no capacitance and
    # a total impedance under 0.01 ohm (IEEE 8500's capacitor connector, _testProtectedDss), has no length, with a warning. A
    # capacitance written, or more impedance, makes it a line whose unit no line code lends.
    stub = {'!CMD': 'new', 'object': 'line.cap_stub', 'bus1': 'bus3132.1', 'bus2': 'bus3132_cap.1', 'length': '0.001', 'units': 'none', 'r1': '1', 'x1': '1', 'r0': '1', 'x0': '1',
        'c1': '0', 'c0': '0', 'phases': '1'}
    jumped = []
    jumper = model.Feeder(tree + [stub], jumped)
    assert jumper.elements['line.cap_stub']['jumper'] and jumper.lengthFeet('line.cap_stub') == 0 and abs(model._jumperOhms(stub) - 0.001 * 2 ** 0.5) < 1e-12 and jumped[0] == ('1 line has no '
        'length unit or no length and is a jumper, written the way OpenDSS writes a switch, with no line code, no capacitance and under 0.01 ohm in all, so the model gives it no length, no '
        'line work and no failures from per-mile rates (cap_stub).') and not jumper.topology().isSpan('line.cap_stub')
    for change in ({'c1': '1.1'}, {'length': '1'}, {'r0': None}):
        _raises('(cap_stub)', model.Feeder, tree + [{key: value for key, value in {**stub, **change}.items() if value is not None}])
    # A line written with more than three phases, a neutral or a second circuit modeled as its own conductors, is priced as a
    # three-phase line, and the run warns, naming it.
    four = []
    fourPhase = model.Feeder(_edited(tree, {'line.l_3030_3035': {'phases': '4'}}), four)
    assert fourPhase.elements['line.l_3030_3035']['phases'] == 4 and model.undergroundPhases(fourPhase, 'line.l_3030_3035') == 3 and model.recloserRow(fourPhase, 'line.l_3030_3035') == 'recloser_3_phase'
    assert four[0] == ('1 line is written with more than three phases (l_3030_3035 with 4). OpenDSS counts every conductor a line is modeled with as a phase, such as a neutral of its '
        'own or a second circuit on the same poles, so the model takes it as a three-phase line and prices undergrounding it and a recloser on it at the three-phase rows.')
    # Circuits the model cannot trace stop with a message that says why: nothing connected, no lines, a source bus connected
    # to nothing (the tree without its Vsource and circuit object falls back to OpenDSS's "sourcebus"), and a closed loop,
    # named by its elements (a normally open line between two energized buses is a tie, not a loop). A load's bus may be
    # spelled "bus"; continuation lines belong to the object above.
    _raises('No loads are connected', model.Feeder(_edited(tree, {f'line.{name}': {'enabled': 'false'} for name in ('cb_101', 'cb_201', 'cb_301')})).validate)
    _raises('no lines or transformers', model.Feeder([ob for ob in tree if not str(ob.get('object', '')).lower().startswith(('line.', 'transformer.'))]).validate)
    assert 'load_1003' in model.Feeder(_edited(tree, {'load.load_1003': {'bus': feeder.loads['load_1003']['ob']['bus1'], 'bus1': None}})).loads
    _raises(['The circuit\'s source bus "sourcebus"', 'is connected to no line or transformer', 'Connect the Vsource'], model.Feeder,
        [ob for ob in tree if 'vsource' not in str(ob.get('object', '')).lower() and not str(ob.get('object', '')).lower().startswith('circuit.')])
    looped = _raises(['The circuit has 1 closed loop(s), and the model needs a radial circuit', 'Loop 1: ', 'tie_2026_3001', 'cb_201', 'cb_301', 'cb_202'], model.Feeder, tree + [TEST_TIE])
    assert 'sub_regulator' not in looped and model.Feeder(tree + [{**TEST_TIE, 'enabled': 'false'}]).existingTies()[0]['element'] == 'line.tie_2026_3001'
    after = 1 + next(i for i, ob in enumerate(tree) if str(ob.get('object', '')).lower() == 'load.load_1003')
    assert model.Feeder(_edited(tree, {'load.load_1003': {'kw': None}}, [{'!CMD': '~', 'kw': feeder.loads['load_1003']['ob']['kw']}], after)).loads['load_1003']['kw'] == feeder.loads['load_1003']['kw']
    # Load phases (they set a load's customer class): 53 three-phase loads, 139 on two phases (the center-tapped secondaries)
    # and 2 on one; a load without phases= has three, as in OpenDSS; a phases value that is not a whole number from 1 up is an error.
    assert collections.Counter(load['phases'] for load in feeder.loads.values()) == {3: 53, 2: 139, 1: 2} and model.Feeder(_edited(tree, {'load.load_1003': {'phases': None}})).loads['load_1003']['phases'] == 3
    _raises(['1 loads have a phases value that is not a whole number from 1 up', 'load_1003 (phases=two)'], model.Feeder, _edited(tree, {'load.load_1003': {'phases': 'two'}}))
    _raises('load_1003 (phases=0)', model.Feeder, _edited(tree, {'load.load_1003': {'phases': '0'}}))
    # Generation, solar and storage already in the circuit are read by object class.
    bus = feeder.loads['load_3134']['ob']['bus1']
    withDer = _protected(_edited(tree, insert=[
        {'!CMD': 'new', 'object': 'generator.old_diesel', 'bus1': bus, 'kw': '25', 'kv': '0.208', 'phases': '3'},
        {'!CMD': 'new', 'object': 'pvsystem.roof', 'bus1': bus, 'pmpp': '10', 'kva': '12', 'kv': '0.208', 'phases': '3'},
        {'!CMD': 'new', 'object': 'storage.pack', 'bus1': bus, 'kwrated': '5', 'kwhrated': '20', 'kv': '0.208', 'phases': '3', '%stored': '80'}], at=1 + max(i for i, ob in enumerate(tree) if ob.get('!CMD') == 'new')))
    assert sorted((d['type'], d['name']) for d in withDer.der) == [('battery', 'pack'), ('generator', 'old_diesel'), ('solar', 'roof')] and {d['vertex'] for d in withDer.der} == {model._vertex(bus)}
    return withDer


def _openDssAgrees(workDir, *commands):
    ''' Read a small circuit with these commands after its definitions, as omf imports it, and check the model's view against
	OpenDSS's own solution, the loads in service with their kW and the first bus of l_d while it is in service. The source
	feeds bus b, which feeds load_b, l_c to load_c and l_d to load_d. Returns the Feeder. '''
    dss = Path(workDir, 'commands.dss')
    dss.write_text('\n'.join(['clear', 'new object=circuit.s bus1=src.1.2.3 basekv=12.47 phases=3', 'new object=linecode.oh nphases=3 r1=0.3 x1=0.4 units=mi',
        *(f'new object=line.l_{name} bus1={a}.1.2.3 bus2={name}.1.2.3 phases=3 linecode=oh length=1 units=kft' for name, a in (('b', 'src'), ('c', 'b'), ('d', 'b'))),
        *(f'new object=load.load_{name} bus1={name}.1.2.3 phases=3 kv=12.47 kw=10' for name in 'bcd'), *commands, 'set voltagebases=[12.47 4.16 0.208]', 'calcvoltagebases', 'solve']) + '\n')
    omd = Path(workDir, 'commands.omd')
    dssConvert.dssToOmd(str(dss), str(omd))
    tree = model.readCircuit(omd)[0]
    feeder = model.Feeder(tree, [])
    volts, _ = model.PowerFlowExtent(feeder, workDir).run(tree, 'commands_solved')
    live = {bus for bus, row in model.PowerFlowExtent.busVoltages(volts).iterrows() if row['pu'] > 0.5}
    engine, served = opendss.dss, {}
    for name in engine.Loads.AllNames():
        engine.Circuit.SetActiveElement(f'load.{name}')
        if engine.CktElement.Enabled() and not engine.CktElement.IsOpen(1, 0) and engine.CktElement.BusNames()[0].split('.')[0].lower() in live:
            engine.Loads.Name(name)
            served[name.lower()] = round(engine.Loads.kW(), 6)
    assert {name: load['kw'] for name, load in feeder.loads.items()} == served, (commands, {name: load['kw'] for name, load in feeder.loads.items()}, served)
    engine.Circuit.SetActiveElement('line.l_d')
    if 'line.l_d' in feeder.up:
        assert feeder.up['line.l_d'] == engine.CktElement.BusNames()[0].split('.')[0].lower(), (commands, feeder.up['line.l_d'], engine.CktElement.BusNames())
    return feeder


def _testCommands(workDir):
    ''' The commands after an object's definition, each read as OpenDSS solves it (_openDssAgrees), and the ones the model does
	not follow, which are errors or warnings. '''
    agrees = lambda *commands: _openDssAgrees(workDir, *commands)
    everyone, without = {'load_b': 10.0, 'load_c': 10.0, 'load_d': 10.0}, {'load_b': 10.0, 'load_c': 10.0}
    kw = lambda *commands: {name: load['kw'] for name, load in agrees(*commands).loads.items()}
    assert kw() == everyone
    # A line moved by an edit, by a property's full name and by a continued edit.
    for moved in (('edit line.l_d bus1=c.1.2.3',), ('edit object=line.l_d bus1=c.1.2.3',), ('line.l_d.bus1=c.1.2.3',), ('edit line.l_d length=2', 'more bus1=c.1.2.3')):
        assert agrees(*moved).up['line.l_d'] == 'c', moved
    # A line taken out of service, back in service, and the last command winning. An open terminal stays open through an edit,
    # a disable and an enable, and a close closes its own terminal alone.
    for out in (('edit line.l_d enabled=no',), ('edit line.l_d enab=n',), ('line.l_d.enabled=no',), ('disable line.l_d',), ('open line.l_d 1',), ('open line.l_d',), ('open line.l_d 2',), ('open line.l_d 1', 'close line.l_d 2'),
            ('open line.l_d 1', 'edit line.l_d enabled=yes'), ('open line.l_d 1', 'disable line.l_d', 'enable line.l_d'), ('enable line.l_d', 'disable line.l_d')):
        assert kw(*out) == without and agrees(*out).normallyOpen == {'line.l_d'}, out
    for back in (('disable line.l_d', 'enable line.l_d'), ('edit line.l_d enabled=no', 'edit line.l_d enabled=yes'), ('open line.l_d 1', 'close line.l_d 1'), ('open line.l_d 1 2', 'close line.l_d 1')):
        assert kw(*back) == everyone, back
    # Loads, whose kW and bus an edit changes and which a disable takes out, with a warning. So does an open, which is read here
    # without a solve, since OpenDSS's own solution of a load with an open terminal is not a number in some runs.
    assert kw('edit load.load_d kw=99') == {**everyone, 'load_d': 99.0} and agrees('edit load.load_d bus1=c.1.2.3').loads['load_d']['vertex'] == 'c'
    for off in ('disable load.load_d', 'edit load.load_d enabled=no'):
        assert kw(off) == without
        assert '1 load is disabled or open in the circuit and is left out, as OpenDSS leaves it out: load_d.' in agrees(off).warnings
    opened = model.Feeder(copy.deepcopy(SMALL_TREE) + [{'!CMD': 'open', 'object': 'load.load_out', 'term': '1'}], [])
    assert sorted(opened.loads) == ['load_crit', 'load_deep', 'load_soft'] and any('left out, as OpenDSS leaves it out: load_out.' in w for w in opened.warnings)
    # omf's importer writes a disabled line as enabled and then disables it by an edit, here one that would close a loop, which
    # so is a tie. OpenDSS passes over a change of an object the circuit does not have.
    loop = agrees('new object=line.l_tie bus1=c.1.2.3 bus2=d.1.2.3 phases=3 linecode=oh length=1 units=kft enabled=yes', 'edit object=line.l_tie enabled=no')
    assert [tie['element'] for tie in loop.existingTies()] == ['line.l_tie'] and kw('disable line.none', 'edit line.none bus1=c') == everyone
    # A transformer's windings, written one by one, give its buses and voltages, so it is a service transformer.
    wound = agrees('new object=transformer.t1 phases=3 windings=2 wdg=1 bus=c.1.2.3 kv=12.47 kva=50 wdg=2 bus=t.1.2.3 kv=0.208 kva=50', 'new object=load.load_t bus1=t.1.2.3 phases=3 kv=0.208 kw=5')
    assert wound.elements['transformer.t1']['kvs'] == [12.47, 0.208] and wound.componentType('transformer.t1') == 'service_transformer' and wound.devices['transformer.t1'] == 'fuse'
    assert agrees('new object=transformer.t1 phases=3 windings=2 buses=[c.1.2.3 t.1.2.3] kvs=[12.47 4.16] kvas=[50 50]', 'edit transformer.t1 wdg=1 bus=d.1.2.3').up['transformer.t1'] == 'd'
    # Devices and controls that are off do nothing, whether their definition or a later command says so.
    relay = 'new object=relay.r1 monitoredobj=line.l_d monitoredterm=1 phasetrip=100'
    assert agrees(relay).ownDevices == {'line.l_d': 'breaker'} and agrees(relay + ' enabled=no').ownDevices == agrees(relay, 'disable relay.r1').ownDevices == {}
    assert agrees(relay, 'edit relay.r1 monitoredobj=line.l_c').ownDevices == {'line.l_c': 'breaker'}
    regulator = ('new object=transformer.t1 phases=3 windings=2 buses=[c.1.2.3 t.1.2.3] kvs=[12.47 12.47] kvas=[500 500]', 'new object=regcontrol.g1 transformer=t1 winding=2 vreg=120 ptratio=60 band=2')
    assert agrees(*regulator).componentType('transformer.t1') == 'voltage_regulator' and agrees(*regulator, 'disable regcontrol.g1').componentType('transformer.t1') == 'substation_transformer'
    generator = 'new object=generator.g1 bus1=c.1.2.3 phases=3 kv=12.47 kw=5'
    assert len(agrees(generator).der) == 1 and agrees(generator, 'disable generator.g1').der == [] and agrees(generator, 'edit generator.g1 bus1=d.1.2.3').der[0]['vertex'] == 'd'
    # A line keeps the unit its line code had when it was given the code, and a load shape's edit reaches the loads that name it.
    coded = ('new object=line.l_e bus1=b.1.2.3 bus2=e.1.2.3 phases=3 linecode=oh length=2', 'edit linecode.oh units=km')
    assert agrees(*coded).lengthFeet('line.l_e') == 2 * 5280.0
    shaped = agrees('new object=loadshape.s1 npts=2 interval=12 mult=[1 1]', 'edit load.load_d yearly=s1', 'edit loadshape.s1 mult=[1 3]')
    assert (shaped.loads['load_d']['avg_kw'], shaped.loads['load_d']['peak_kw'], shaped.loads['load_c']['avg_kw']) == (20.0, 30.0, 10.0)
    # An edit that moves the circuit's own Vsource by its full name, and another that disables it.
    assert agrees('vsource.source.bus1=src.1.2.3').source == 'src' and agrees('new object=vsource.v2 bus1=src.1.2.3 basekv=12.47', 'disable vsource.v2').otherSource is None
    # What the model does not follow. A command it cannot apply is an error, and one that leaves its kW apart from OpenDSS's, or
    # opens a line on some phases alone, a warning. omf's importer takes no batchedit, so its rows come from a tree.
    read = lambda *rows: model.Feeder(copy.deepcopy(SMALL_TREE) + list(rows), [])
    for command in ('batchedit', 'reconductor'):
        _raises(f'The circuit has 1 command(s) that change its objects in a way the model does not follow ({command})', read, {'!CMD': command, 'line1': 'l_main', 'line2': 'l_in', 'linecode': 'oh_3p'})
    said = lambda words, *rows: [w for w in read(*rows).warnings if words in w]
    assert len(said('sets a load multiplier of 2 (set loadmult)', {'!CMD': 'set', 'loadmult': '2'})) == 1 and not said('load multiplier', {'!CMD': 'set', 'loadmult': '2'}, {'!CMD': 'set', 'loadmult': '1'})
    assert len(said('allocates its loads (allocateloads)', {'!CMD': 'allocateloads'})) == 1
    for key in ('kva', 'xfkva', 'kwh'):
        assert len(said('does not read (load_out), so it keeps the kw they had', {'!CMD': 'edit', 'object': 'load.load_out', key: '50'})) == 1
    assert not said('does not read', {'!CMD': 'edit', 'object': 'load.load_out', 'kw': '5', 'kva': '50'})
    one = {'!CMD': 'open', 'object': 'line.l_in', 'term': '1', 'cond': '2'}
    assert len(said('opens some conductors of line.l_in alone', one)) == 1 and not said('some conductors', *({**one, 'cond': str(k)} for k in (1, 2, 3)))
    assert not [w for w in read().warnings if 'does not' in w or 'loadmult' in w]


def _testSwitchControls(workDir):
    ''' A line that a SwtControl holds open is open, each case read as OpenDSS solves it (_openDssAgrees), and a tie that one
	holds open closes when a restoration closes it. '''
    control = 'new object=swtcontrol.s1 switchedobj=line.l_d switchedterm=1 '
    everyone, without = ['load_b', 'load_c', 'load_d'], ['load_b', 'load_c']
    served = lambda *commands: sorted(_openDssAgrees(workDir, *commands).loads)
    # Held open by its action, its normal state or its state, the last one written winning, at either terminal, and by an
    # action a close of the line does not undo, since the control opens it again at the solve.
    for held in ((control + 'action=open',), (control + 'normal=open',), (control + 'state=open',), (control + 'action=open delay=1000',), (control + 'normal=close state=open',), (control + 'state=open lock=yes',),
            (control.replace('switchedterm=1', 'switchedterm=2') + 'action=open',), (control + 'action=open', 'close line.l_d 1'), ('open line.l_d 1', control + 'action=close'), (control + 'action=close', 'open line.l_d 1'),
            (control + 'action=open lock=yes', 'edit swtcontrol.s1 lock=no')):
        assert served(*held) == without, held
    # Closed, by a later command, a lock that drops the action, a control that is off, or a close after the control acted.
    for closed in ((control + 'action=close',), (control + 'normal=open state=close',), (control + 'normal=open action=close',), (control + 'action=open', 'edit swtcontrol.s1 action=close'),
            (control + 'state=open', 'edit swtcontrol.s1 action=close'), ('open line.l_d 1', control + 'state=close'), (control + 'state=open', 'close line.l_d 1'), (control + 'action=open lock=yes',),
            (control + 'lock=yes action=open',), (control + 'lock=yes state=open',), (control + 'action=open enabled=no',), (control + 'action=open', 'disable swtcontrol.s1'), (control + 'action=open', 'set controlmode=off'),
            (control + 'action=open', 'solve', 'close line.l_d 1'), (control + 'action=open lock=yes', 'solve', 'edit swtcontrol.s1 lock=no')):
        assert served(*closed) == everyone, closed
    # A tie of the circuit's own that a SwtControl holds open is a tie, which the tie check and the second fault study close.
    tie = {**SMALL_TREE[3], 'object': 'line.tie_own', 'bus1': 'src', 'bus2': 'b4'}
    restored = []
    for opened in ([{**tie, 'enabled': 'false'}], [tie, {'!CMD': 'new', 'object': 'swtcontrol.s1', 'switchedobj': 'line.tie_own'}, {'!CMD': '~', 'switchedterm': '1', 'state': 'open'}, {'!CMD': 'edit', 'object': 'swtcontrol.s1', 'action': 'open'}]):
        feeder = model.Feeder(copy.deepcopy(SMALL_TREE) + opened, [])
        assert [t['element'] for t in feeder.existingTies()] == ['line.tie_own']
        engine = model.PowerFlowExtent(feeder, workDir, 60.0)
        status = engine.status(model.Outage('1', 'line.sw_mg', 300, 'equipment', 1.0, 'history', start=pd.Timestamp('2023-03-05 10:30')), model.NetworkState(feeder))
        restored.append((status.minutes, status.notes))
        tied = model.Feeder(model.tieClosedTree(feeder.tree, feeder.existingTies()[0], 'line.sw_deep'), [])
        assert tied.up['line.tie_own'] == 'src' and 'line.sw_deep' in tied.normallyOpen and not any('swtcontrol' in str(ob.get('object', '')) for ob in tied.tree)
    assert restored[0] == restored[1] and restored[0][0]['load_deep'] == 120, restored


def _testLike(workDir):
    ''' An object written like another takes the other's properties as they are at that point, but for its buses and whether it
	is enabled, over the ones written before it and under the ones written after it, as OpenDSS copies them. '''
    agrees = lambda *commands: _openDssAgrees(workDir, *commands)
    # A line copies the length, its unit, the line code and the phases, and a load its kW, phases and shape.
    line = 'new object=line.l_e like=l_d bus1=b.1.2.3 bus2=e.1.2.3'
    feeder = agrees(line, 'new object=load.load_e like=load_d bus1=e.1.2.3')
    copied, other = feeder.elements['line.l_e'], feeder.elements['line.l_d']
    assert all(copied[key] == other[key] for key in ('length_ft', 'linecode', 'phases', 'kvs')) and copied['vertices'] == ['b', 'e'] and feeder.loads['load_e']['kw'] == 10.0 and feeder.loads['load_e']['phases'] == 3
    # What is written before like gives way and what is written after it wins, and like takes the other's edits up to there.
    assert agrees('new object=load.load_e bus1=c.1.2.3 phases=3 kw=7 like=load_d').loads['load_e']['kw'] == 10.0 and agrees('new object=load.load_e bus1=c.1.2.3 like=load_d kw=7').loads['load_e']['kw'] == 7.0
    assert agrees('edit load.load_d kw=30', 'new object=load.load_e bus1=c.1.2.3 like=load_d', 'edit load.load_d kw=40').loads['load_e']['kw'] == 30.0
    assert agrees('edit load.load_c kw=25', 'edit load.load_d like=load_c').loads['load_d'] ['kw'] == 25.0
    # A line like one that is disabled or open is in service itself.
    for off in ('disable line.l_d', 'open line.l_d 1'):
        assert sorted(agrees(off, line, 'new object=load.load_e like=load_c bus1=e.1.2.3').loads) == ['load_b', 'load_c', 'load_e']
    # A transformer copies its windings' voltages and a relay its line.
    twin = agrees('new object=transformer.t1 phases=3 windings=2 buses=[c.1.2.3 t.1.2.3] kvs=[12.47 0.208] kvas=[50 50]', 'new object=transformer.t2 like=t1 buses=[d.1.2.3 u.1.2.3]')
    assert twin.elements['transformer.t2']['kvs'] == [12.47, 0.208] and twin.up['transformer.t2'] == 'd' and twin.componentType('transformer.t2') == 'service_transformer'
    _raises('The circuit writes load.load_e like nothing, and no load of that name is defined before it, which OpenDSS refuses.', model.Feeder,
        copy.deepcopy(SMALL_TREE) + [{'!CMD': 'new', 'object': 'load.load_e', 'bus1': 'b1', 'like': 'nothing'}])


def _testSources():
    ''' The source of an OpenDSS circuit. OpenDSS makes a Vsource named source with every circuit, and a circuit may leave it
	connected to nothing and take its power from another Vsource, whose bus is then the source, while two such Vsources on
	two buses are an error that names them. '''
    def circuit(*sources, parts=('sub',), extra=()):
        # A line from each part's bus to its load, and the Vsources given as (command, name, bus, properties).
        return [{'!CMD': 'new', 'object': 'circuit.w'}] + [{'!CMD': cmd, 'object': f'vsource.{name}', 'basekv': '2.4', 'bus1': f'{bus}.1.2.3', **more} for cmd, name, bus, more in sources] + [
            ob for part in parts for ob in ({'!CMD': 'new', 'object': f'line.{part}_line', 'phases': '3', 'bus1': f'{part}_bus.1.2.3', 'bus2': f'{part}_end.1.2.3', 'length': '1', 'units': 'kft'},
                {'!CMD': 'new', 'object': f'load.{part}_load', 'bus1': f'{part}_end.1.2.3', 'phases': '3', 'kv': '2.4', 'kw': '100'})] + list(extra)
    read = lambda *sources, **kwargs: model.Feeder(circuit(*sources, **kwargs), [])
    # The own source alone, moved to its bus by an edit, needs nothing, and neither does one that has another Vsource beside it.
    own = read(('edit', 'source', 'sub_bus', {}))
    assert (own.source, own.otherSource, list(own.loads)) == ('sub_bus', None, ['sub_load']) and read(('edit', 'source', 'sub_bus', {}), ('new', 'far', 'far_bus', {})).source == 'sub_bus'
    # One other Vsource, by its bus, in the circuit's spelling, also when a disabled one, one connected to nothing or one on
    # the same bus is beside it, and when an edit gives it its bus.
    one = read(('new', 'Sub', 'sub_bus', {}))
    assert (one.source, one.otherSource, list(one.loads)) == ('sub_bus', ('Sub', 'sourcebus'), ['sub_load']), (one.source, one.otherSource)
    for more in (('new', 'off', 'sub_end', {'enabled': 'no'}), ('new', 'far', 'far_bus', {})):
        assert read(('new', 'sub', 'sub_bus', {}), more).otherSource == ('sub', 'sourcebus')
    assert read(('new', 'sub', 'sub_bus', {}), ('new', 'spare', 'sub_end', {}), extra=[{'!CMD': 'disable', 'object': 'vsource.spare'}]).otherSource == ('sub', 'sourcebus')
    assert read(('new', 'sub', 'sub_bus', {}), ('new', 'twin', 'sub_bus', {})).otherSource == ('sub and twin', 'sourcebus')
    assert read(('new', 'sub', 'far_bus', {}), ('edit', 'sub', 'sub_bus', {})).source == 'sub_bus'
    # Two on two buses are an error, and with none connected the error is the one for a source connected to nothing.
    _raises('The circuit has 2 sources, the Vsources sub at sub_bus and sub2 at sub2_bus, and the model handles a circuit with one source', read, ('new', 'sub', 'sub_bus', {}), ('new', 'sub2', 'sub2_bus', {}),
        parts=('sub', 'sub2'))
    _raises(['The circuit\'s source bus "sourcebus"', 'is connected to no line or transformer'], read, ('new', 'far', 'far_bus', {}))


def _testCommandRun(workDir):
    ''' A full run of a circuit whose tie, line code and load are set by commands after their definitions gives the results of
	the same circuit with them in the definitions. The tie, which a command disables, closes in the tie check and in the
	second fault study, and the undergrounding of a span whose line code a command sets goes after that command. '''
    cable = [{'!CMD': 'new', 'object': 'linecode.ug_3p', 'nphases': '3', 'r1': '0.2', 'x1': '0.2', 'units': 'mi'}, {'!CMD': 'new', 'object': 'linecode.other', 'nphases': '3', 'r1': '9', 'x1': '9', 'units': 'mi'}]
    results = {}
    for name in ('definitions', 'commands'):
        later = name == 'commands'
        tree = copy.deepcopy(SMALL_TREE)
        at = next(i for i, ob in enumerate(tree) if ob['object'].startswith('line.'))
        span, load = (next(ob for ob in tree if ob['object'] == full) for full in ('line.l_in', 'load.load_deep'))
        tie = {**tree[at], 'object': 'line.tie_own', 'bus1': 'src', 'bus2': 'b4', 'enabled': 'yes' if later else 'no'}
        if later:
            span['linecode'], load['kw'] = 'other', '77'
        tree = [{'!CMD': 'clear'}] + tree[:at] + cable + tree[at:] + [{**tree[at], 'object': 'line.l_cable', 'bus1': 'b1', 'bus2': 'b5', 'linecode': 'ug_3p'}, tie] + ([
            {'!CMD': 'disable', 'object': 'line.tie_own'}, {'!CMD': 'edit', 'object': 'line.l_in', 'linecode': 'oh_3p'}, {'!CMD': 'edit', 'object': 'load.load_deep', 'kw': '10'}] if later else [])
        loc = _prepared(f' with {name}', {model.DEFAULT_OUTAGES: ','.join(model.OUTAGE_COLUMNS) + '\n1,equipment,2023-03-05 10:30,2023-03-05 15:30,sw_mg,switch\n',
            model.DEFAULT_CUSTOM_USER_UPGRADES: ','.join(model.CUSTOM_USER_UPGRADE_COLUMNS) + '\n1,,underground,b2,b3,\n'})
        os.remove(pJoin(loc, model.DEFAULT_FEEDER + '.omd'))
        dss = workDir / 'commandrun.dss'
        dssConvert.treeToDss(tree + [{'!CMD': 'set', 'voltagebases': '[12.47]'}, {'!CMD': 'calcvoltagebases'}, {'!CMD': 'solve'}], str(dss))
        dssConvert.dssToOmd(str(dss), pJoin(loc, 'small.omd'), RADIUS=0.0004)
        data = _run(loc, {'feederName1': 'small', 'defaultModelUpgrades': 'off'})
        results[name] = (data, _methods(loc), _logged(loc)['warning'].tolist(), Path(loc, model.UPGRADED_CIRCUIT_FILE).read_text().lower())
        shutil.rmtree(loc, ignore_errors=True)
    (own, ownMethods, ownWarnings, _), (later, methods, warnings, written) = results['definitions'], results['commands']
    assert all(own[key] == later[key] for key in ('reliabilityMetrics', 'expectedCosts', 'summary', 'outages', 'zoneTable', 'statistics', 'upgrades')) and methods == ownMethods and warnings == ownWarnings, (warnings, ownWarnings)
    # The tie restores load_deep, so it closes in both, and the second study solves the circuit with it closed.
    assert next(o for o in later['outages'] if o['outage_id'] == '1')['results']['Existing circuit']['customer_minutes'] < 3 * 300 and any('tie_own from src to b4 closed with' in line for line in methods)
    codes = [line for line in written.splitlines() if 'line.l_in' in line and 'linecode=' in line]
    assert [line.split('linecode=')[1].split()[0] for line in codes] == ['other', 'oh_3p', 'ug_3p'], codes


def _testSourceVoltage():
    ''' A bus with no transformer between it and the source has the source's voltage, its Vsource's basekv or the circuit
	object's, so a feeder that starts at its distribution voltage runs. The bundled SMART-DS P1U 84 Bus is one, whose fuse on
	a lateral with service transformers is sized by that voltage. '''
    read = lambda *rows, drop=(): model.Feeder([{k: v for k, v in ob.items() if not (ob['object'].startswith('circuit.') and k in drop)} for ob in copy.deepcopy(SMALL_TREE)] + list(rows), [])
    kv = lambda feeder: round(feeder.kvLineToNeutral('b3', 'W'), 6)
    assert kv(read()) == round(12.47 / math.sqrt(3), 6) and kv(read({'!CMD': 'edit', 'object': 'vsource.source', 'basekv': '4.16'})) == round(4.16 / math.sqrt(3), 6)
    assert kv(read({'!CMD': 'edit', 'object': 'vsource.source', 'basekv': '7.2', 'phases': '1'})) == 7.2
    # Another Vsource that feeds the circuit gives its own, not the circuit object's.
    assert kv(read({'!CMD': 'new', 'object': 'vsource.sub', 'bus1': 'src', 'basekv': '2.4'}, {'!CMD': 'edit', 'object': 'vsource.source', 'bus1': 'nowhere'})) == round(2.4 / math.sqrt(3), 6)
    # Without a basekv, or below a transformer that gives no voltages, the circuit gives none.
    _raises('W: the circuit gives no voltage at bus b3', read(drop=('basekv',)).kvLineToNeutral, 'b3', 'W')
    _raises('W: the circuit gives no voltage at bus low', read({'!CMD': 'new', 'object': 'transformer.t1', 'phases': '3', 'buses': '[b4 low]'}).kvLineToNeutral, 'low', 'W')
    loc = _prepared(' on SMART-DS P1U', {model.DEFAULT_OUTAGES: ','.join(model.OUTAGE_COLUMNS) + '\n1,equipment,2023-04-05 10:00,2023-04-05 14:00,transformer.tr(r:p1udt1425-p1udt1425lv),service_transformer\n'}, 'SMART-DS P1U 84 Bus')
    data = _run(loc, {'feederName1': 'SMART-DS P1U 84 Bus'}, cleared=('customers', 'customUserUpgrades'))
    assert data['reliabilityMetrics']['existing']['saidi'] > 0 and data['expectedCosts']['existing']['materials'] == 2400
    shutil.rmtree(loc, ignore_errors=True)


def _testSourceRun(workDir):
    ''' A full run of a circuit that takes its power from another Vsource than OpenDSS's own gives the results of the same
	circuit with its own source there, the tie check, the fault studies, the maps and the upgraded circuit file among them,
	and its log names the source it took. The voltage bases leave out the unconnected source's, whose bus is not reported. '''
    results = {}
    for name, sources in (('own', [{'!CMD': 'edit', 'object': 'vsource.source', 'basekv': '12.47', 'bus1': 'src.1.2.3'}]), ('other', [{'!CMD': 'new', 'object': 'vsource.sub', 'basekv': '12.47', 'bus1': 'src.1.2.3'}])):
        loc = _prepared(f' with its {name} source', {model.DEFAULT_OUTAGES: ','.join(model.OUTAGE_COLUMNS) + '\n1,equipment,2023-03-05 10:30,2023-03-05 15:30,sw_mg,switch\n',
            model.DEFAULT_CUSTOM_USER_UPGRADES: ','.join(model.CUSTOM_USER_UPGRADE_COLUMNS) + '\n1,,harden,b2,b3,\n'})
        os.remove(pJoin(loc, model.DEFAULT_FEEDER + '.omd'))
        tie = {**SMALL_TREE[3], 'object': 'line.tie_own', 'bus1': 'src', 'bus2': 'b4', 'enabled': 'false'}
        tree = [{'!CMD': 'clear'}, {'!CMD': 'new', 'object': 'circuit.small'}] + sources + copy.deepcopy(SMALL_TREE[1:]) + [tie, {'!CMD': 'set', 'voltagebases': '[12.47]'}, {'!CMD': 'calcvoltagebases'}, {'!CMD': 'solve'}]
        dss = workDir / 'source.dss'
        dssConvert.treeToDss(tree, str(dss))
        dssConvert.dssToOmd(str(dss), pJoin(loc, 'small.omd'), RADIUS=0.0004)
        data = _run(loc, {'feederName1': 'small', 'defaultModelUpgrades': 'off'})
        results[name] = (data, _methods(loc), _logged(loc)['warning'].tolist(), Path(loc, model.UPGRADED_CIRCUIT_FILE).read_text().lower())
        shutil.rmtree(loc, ignore_errors=True)
    (own, ownMethods, ownWarnings, _), (other, methods, warnings, written) = results['own'], results['other']
    assert all(own[key] == other[key] for key in ('reliabilityMetrics', 'expectedCosts', 'summary', 'outages', 'zoneTable', 'statistics', 'maps')) and warnings == ownWarnings, warnings
    said = ' Its source is the Vsource sub at src, since OpenDSS\'s own source sits at sourcebus, which no line or transformer connects to.'
    assert methods[0].endswith(said) and [line.replace(said, '') for line in methods] == ownMethods and 'vsource.sub' in written


def _testGridlabd():
    ''' A GridLAB-D feeder with fuses, a recloser and a sectionalizer is read straight from its tree: a fault below a line
	fuse takes out that fuse's loads for the repair, after a blink of the zone of the reclosing device above it; a meter is not a load; a load's phases are the letters of its phases
	property. A unit on a value the model reads is converted, and a unit it does not know or of another kind, an expression,
	a player that feeds load power and repeated names are errors. Complex power is read by its real part, and a circuit
	without a SWING node is an error. '''
    tree, kind = model.readCircuit(Path(omf.omfDir, 'static', 'publicFeeders', 'Olin Barre Fault.omd'))
    warnings = []
    feeder = model.Feeder(tree, warnings)
    feeder.validate()
    kinds = collections.Counter(feeder.devices[full] for full in feeder.devices if feeder.elements[full]['type'] == 'line')
    assert kind == 'gridlabd' and feeder.kind == 'gridlabd' and feeder.source == 'burlington' and len(feeder.loads) == 333 and not feeder.unreachable
    assert kinds == {'fuse': 44, 'recloser': 1, 'sectionalizer': 1, 'switch': 10, 'breaker': 1}, kinds
    # It is one feeder with no breaker or recloser on its trunk (its recloser has no loads below it), so the model assumes a
    # breaker on the trunk's first element, the line leaving the source. A GridLAB-D circuit has no upgraded circuit file to write
    # it into.
    assert feeder.assumedBreakers == ['line.21003'] and feeder.feeders()['trunk'][0] == 'line.21003' and warnings == ['The circuit is one feeder, assumed to have a circuit breaker where '
        'it leaves the substation. It has no breaker, relay or recloser on its trunk, the backbone from the source to where it first branches, so the model adds one at 21003, the '
        'element that leaves the source.'], warnings
    assert sum(1 for full in feeder.elements if feeder.componentType(full) == 'underground_line') == 93 and feeder.componentType('line.r1203') == 'switch'
    assert feeder.label('line.r1203') == 'R1203' and feeder.clearingElement('line.17106', feeder.devices, model.PROTECTIVE_DEVICES) == 'line.r1203'
    # Phases from the letters of the phases property, bus voltages from the nodes' nominal_voltage; the structure builds on them.
    assert feeder.elements['line.17106']['phases'] == 1 and feeder.elements['line.r1201']['phases'] == 3 and feeder.kvLineToNeutral(feeder.up['line.17106'], 'W') == 7.2
    topology = feeder.topology()
    assert topology.part['line.17106'] == 'lateral' and topology.summary()['laterals'] == 44 and max(topology.lateralAmps(h) for h in topology.lateralHeads()) < model.FUSE_MAX_AMPS
    # One feeder, since its backbone's first fork has one branch with customers (333 loads) and three without, so it gets no
    # generated ties and no new switch offered with a tie.
    fork = feeder.feeders()['fork']
    assert model.checkTieMap(feeder) == [] and model.tiePlacements(feeder) == [] and feeder.feederBuses() == {}
    assert model.switchTieOptions(feeder, model.ZoneExtent(feeder), [], [], model.parseCosts(bundledFile(model.DEFAULT_COSTS))) == []
    assert feeder.feeders()['heads'] == [] and len(feeder.feeders()['trunk']) == 2 and sorted(len(feeder.loadsBelow(child)) for child in feeder.children[fork] if topology.part[feeder.parentElement[child]] == 'backbone') == [0, 0, 0, 333]
    status = model.ZoneExtent(feeder, 60.0).status(model.Outage('g', 'line.17106', 120, 'vegetation', 1.0, 'test'), model.NetworkState(feeder))
    reclosing = feeder.clearingElement('line.r1203', feeder.devices, model.RECLOSING_DEVICES)
    blinked = set(feeder.loadsBelowElement(reclosing) if reclosing else feeder.loads) - set(feeder.loadsBelowElement('line.r1203'))
    assert {load for load, minutes in status.minutes.items() if minutes == 120} == set(feeder.loadsBelowElement('line.r1203')) and len(feeder.loadsBelowElement('line.r1203')) == 51 and status.device == 'R1203'
    assert blinked and {load for load, minutes in status.minutes.items() if minutes == model.BLINK_MINUTES} == blinked and len(status.minutes) == 51 + len(blinked)
    # The equipment map's Existing circuit tab has the circuit's 10 switches, its 46 protective devices, the breaker the model assumes at 21003
    # and its 93 cable spans as one item. A GridLAB-D circuit has no upgraded circuit file, so the maps are drawn from the upload with
    # each new tie added as a line between its nodes, spelled as the upload spells them, which the Existing circuit tabs hide.
    existing = collections.Counter(kind for kind, _, _ in model.equipmentItems(feeder))
    assert existing == {'fuse': 44, 'switch': 10, 'recloser': 1, 'sectionalizer': 1, 'breaker': 1, 'cable': 1}, existing
    assert len(next(lines for kind, lines, _ in model.equipmentItems(feeder) if kind == 'cable')) == 93
    # The Existing circuit table under the equipment map has a row for each of them, the breaker the model assumes as "Breaker (assumed)"
    # and the cable as the count and length of its 93 spans, whose names open on a click and which a click on the row finds.
    existingTable = model.equipmentExistingTable(feeder)
    assert collections.Counter(r['equipment'] for r in existingTable) == {'Fuse': 44, 'Switch': 10, 'Recloser': 1, 'Sectionalizer': 1, 'Breaker (assumed)': 1, 'Underground cable': 1}
    cableRow = existingTable[-1]
    assert (cableRow['equipment'], cableRow['location'], len(cableRow['spans'])) == ('Underground cable', '93 spans, 3.18 miles', 93) and cableRow['find'][:93] == cableRow['spans']
    assert set(cableRow['find'][93:]) == {v.split('#')[0] for full in model.cableSpans(feeder) for v in feeder.elements[full]['vertices']}
    assumedRow = next(r for r in existingTable if r['equipment'] == 'Breaker (assumed)')
    assert (assumedRow['location'], assumedRow['spans'], assumedRow['find']) == ('21003', [], ['21003'] + list(feeder.elements['line.21003']['vertices']))
    ends = (feeder.up['line.17106'], feeder.up['line.19501'])
    tie = model.TieSwitch('t', 'tie', None, 100, 25000, 40, 0, feeder, 'a tie', buses=ends, lengthFt=1000.0)
    omd, added = model.mapCircuit(feeder, Path(omf.omfDir, 'static', 'publicFeeders', 'Olin Barre Fault.omd'), model.UpgradeSet('t', [tie]).state(feeder))
    line = next(ob for ob in omd['tree'].values() if isinstance(ob, dict) and ob.get('name') == model.tieLineName(ends))
    spelled = {str(ob['name']).lower(): str(ob['name']) for ob in tree.values() if isinstance(ob, dict) and 'name' in ob}
    assert added == [model.tieLineName(ends)] and (line['from'], line['to']) == (spelled[ends[0]], spelled[ends[1]]) and len(omd['tree']) == len(tree) + 1
    # A generator option adds a diesel_dg dot, a child of its load, which the Existing circuit tabs hide too, and the generator,
    # its islanding switch and its disconnect color that dot and not the load's. The circuit's buses have no usable
    # coordinates, so no span can be measured and the dot sits on its load's.
    genLoad = sorted(feeder.loads)[0]
    generator = [model.BackupDER('g', 'generator', genLoad, 910, 27500, 20, 0, feeder, 'a generator', kw=10.0, fuelGal=50.0)] + [model.GeneratorEquipment('g', kind, genLoad, 55, 2000, 20, 0,
        feeder, 'a part of the generator', kw=10.0) for kind in ('islanding_switch', 'generator_disconnect')]
    genState = model.UpgradeSet('t', [tie] + generator).state(feeder)
    names = model.generatorNames(genState)
    omd, added = model.mapCircuit(feeder, Path(omf.omfDir, 'static', 'publicFeeders', 'Olin Barre Fault.omd'), genState)
    dot = next(ob for ob in omd['tree'].values() if isinstance(ob, dict) and ob.get('name') == names[('g', genLoad)])
    loadOb = next(ob for ob in omd['tree'].values() if isinstance(ob, dict) and ob.get('name') == feeder.label(genLoad) and 'latitude' in ob)
    assert list(names) == [('g', genLoad)] and added == [model.tieLineName(ends), names[('g', genLoad)]] and (dot['object'], dot['parent']) == ('diesel_dg', feeder.label(genLoad))
    assert (dot['latitude'], dot['longitude']) == (float(loadOb['latitude']), float(loadOb['longitude'])) and len(feeder.mapSpans()) == 0
    assert [dots for _, _, dots in model.equipmentItems(feeder, generator, names)] == [[names[('g', genLoad)]]] * 3
    # A generator is named after its load as the circuit spells it, in lower case, so evOfficeLoad's is or_gen_evofficeload.
    # A second generator at one load ends _2, and a state with one generator per load has no count.
    twoAtOneLoad = model.UpgradeSet('t2', [model.BackupDER(option, 'generator', load, 910, 27500, 20, 0, feeder, 'a generator', kw=10.0, fuelGal=50.0)
        for option, load in (('g', genLoad), ('h', 'evofficeload'), ('k', genLoad))]).state(feeder)
    assert names == {('g', genLoad): 'or_gen_62462057437'} and feeder.label('evofficeload') == 'evOfficeLoad'
    assert model.generatorNames(twoAtOneLoad) == {('g', genLoad): 'or_gen_62462057437', ('h', 'evofficeload'): 'or_gen_evofficeload', ('k', genLoad): 'or_gen_62462057437_2'}
    # A meter is not a load.
    assert len(feeder.meters) == 192
    _raises('is a meter, not a load', feeder.load, 'node62462057439t62462057478', 'W')
    # Phases: the A, B and C letters of each load's phases property (split-phase AS is one phase).
    phases = collections.Counter(load['phases'] for load in feeder.loads.values())
    assert sum(phases.values()) == 333 and set(phases) <= {1, 2, 3} and phases[1] > 0, phases
    assert model.Customers(feeder, None).classCounts() == {name: counts for name, counts in (('residential', {'phases': sum(n for p, n in phases.items() if p < 3), 'input_customers.csv': 0}),
        ('other_business', {'phases': phases[3], 'input_customers.csv': 0})) if counts['phases']}
    # What the reader refuses, and complex power.
    def changed(edit):
        copied = copy.deepcopy(tree)
        edit(copied)
        return copied
    key = next(k for k, ob in tree.items() if isinstance(ob, dict) and str(ob.get('name')) == '62463020586')
    # A unit on a value the model reads is converted as GridLAB-D converts it, a line's 1 mile to 5,280 ft, a load's 15 kVA to
    # 15 kW of real power and a transformer configuration's 7200 V to 7.2 kV, and a node's nominal_voltage of 7200 V is read
    # the same way, 7.2 kV line to neutral. Load powers of 2 MVA and 3 MW, as six loads of omf's ieee9bus.omd are written,
    # read as 2,000,000 VA and 3,000,000 W, the watts the model reads a power in, so the loads draw 2,000 and 3,000 kW. A unit
    # of another kind, 300 kV on a length, and an expression are errors that name the values, the two errors given together.
    line, node, configuration = (next(k for k, ob in tree.items() if isinstance(ob, dict) and str(ob.get('object')) == typ and 'parent' not in ob and prop in ob)
        for typ, prop in (('overhead_line', 'length'), ('node', 'nominal_voltage'), ('transformer_configuration', 'primary_voltage')))
    vertex = str(tree[node]['name']).lower()
    other = next(k for k, ob in tree.items() if isinstance(ob, dict) and 'power_12' in ob and k != key)
    units = model.Feeder(changed(lambda t: (t[line].update(length='1 mile'), t[node].update(nominal_voltage='7200 V'), t[key].update(power_12='15 kVA'),
        t[configuration].update(primary_voltage='7200 V'))))
    served = next(full for full, el in units.elements.items() if el['ob'].get('configuration') == tree[configuration]['name'])
    assert (tree[line]['name'], tree[node]['nominal_voltage'], tree[configuration]['primary_voltage']) == ('17106', '7200.0', '7200.0')
    assert units.lengthFeet('line.17106') == 5280.0 and units.loads['62463020586']['kw'] == 15.0 and units.kvLn[vertex] == 7.2 and units.elements[served]['kvs'][0] == 7.2
    assert model._gldNumber('2 MVA', 'power') == (2000000.0, None) and model._gldNumber('3 MW', 'power') == (3000000.0, None)
    large = model.Feeder(changed(lambda t: (t[key].update(power_12='2 MVA'), t[other].update(power_12='3 MW'))))
    assert (large.loads['62463020586']['kw'], large.loads[str(tree[other]['name']).lower()]['kw']) == (2000.0, 3000.0)
    _raises(['2 values the model reads have a unit it does not know or a unit of another kind than the value\'s (62463020586.power_12 = 5 hp and 17106.length = 300 kV). Write a '
        'length in ft, m or mile, a voltage in V or kV and a power in W, kW, MW, VA, kVA or MVA, as GridLAB-D spells them, or write the value as a plain number. 1 value the model reads is '
        'an expression and not a number, such as the value of a player or a schedule, which the model cannot read (62463020586.power_A = scada.value*3000). Write it as a plain number.'],
        model.Feeder, changed(lambda t: (t[line].update(length='300 kV'), t[key].update(power_12='5 hp', power_A='scada.value*3000'))))
    _raises(['1 players feed load power from files', 'p1 feeds 62463020586.power_12'], model.Feeder, changed(lambda t: t.update(test={'object': 'player', 'name': 'p1', 'parent': '62463020586', 'property': 'power_12', 'file': 'x.player'})))
    _raises(['1 names are used by more than one object', '62463020586'], model.Feeder, changed(lambda t: t.update(test=dict(t[key]))))
    assert model.Feeder(changed(lambda t: t[key].update(power_12='1000+500j'))).loads['62463020586']['kw'] == 1.0
    swing = next(k for k, ob in tree.items() if isinstance(ob, dict) and str(ob.get('bustype', '')).upper() == 'SWING')
    _raises(['The GridLAB-D circuit has no SWING node', 'Make the node at the feeder head the SWING bus'], model.Feeder, changed(lambda t: t[swing].pop('bustype')))


def _testProtectedDss():
    ''' IEEE 8500 with fuses as bundled. Its nine capacitor connectors and its substation connector have no length unit and
	are jumpers for sure, with a warning, the circuit's own Fuse and Relay objects become devices, its transformers are of
	all three kinds, and a fault below a fuse takes out the fuse's zone for the repair after a blink of the relay's zone. The
	circuit is one feeder. '''
    tree = dssConvert.dssToTree(str(Path(omf.omfDir, 'solvers', 'opendss', 'ieee8500-unbal_with_fuses.clean.dss')))
    fuses = [str(ob['monitoredobj']).lower() for ob in tree if str(ob.get('object', '')).lower().startswith('fuse.')]
    warnings = []
    feeder = model.Feeder(tree, warnings)
    feeder.validate()
    # Each connector is 0.001 long with 1 ohm of resistance and of reactance a unit, 0.0014 ohm, and the substation
    # connector about 0.00001 ohm.
    jumpers = sorted(feeder.label(full) for full, el in feeder.elements.items() if el['jumper'])
    assert jumpers == ['cap_1a', 'cap_1b', 'cap_1c', 'cap_2a', 'cap_2b', 'cap_2c', 'cap_3a', 'cap_3b', 'cap_3c', 'hvmv_sub_connector'] and all(feeder.lengthFeet(f'line.{name}') == 0 for name in jumpers)
    assert warnings[0] == ('10 lines have no length unit or no length and are jumpers, written the way OpenDSS writes a switch, with no line code, no capacitance and under 0.01 ohm in '
        'all, so the model gives them no length, no line work and no failures from per-mile rates (cap_1a, cap_2a, cap_3a, cap_3b, cap_3c, cap_2b, cap_2c, cap_1b, cap_1c and '
        'hvmv_sub_connector).') and len(warnings) == 1
    connector = next(ob for ob in tree if str(ob.get('object', '')).lower() == 'line.hvmv_sub_connector')
    assert abs(model._jumperOhms(next(ob for ob in tree if str(ob.get('object', '')).lower() == 'line.cap_1a')) - 0.0014142) < 1e-6 and model._jumperOhms(connector) < 1.01e-5
    # Its substation transformer, its 12 single-phase regulators (the RegControls' transformers) and its 1,177 service
    # transformers.
    kinds = collections.Counter(feeder.componentType(full) for full, el in feeder.elements.items() if el['type'] == 'transformer')
    assert kinds == {'service_transformer': 1177, 'voltage_regulator': 12, 'substation_transformer': 1} and feeder.componentType('transformer.hvmv_sub') == 'substation_transformer'
    assert feeder.componentType('transformer.feeder_rega') == feeder.componentType('transformer.vreg4_c') == 'voltage_regulator' and feeder.componentType('reactor.hvmv_sub_hsb') == 'reactor'
    assert len(fuses) == 30 and all(feeder.devices.get(f) == 'fuse' for f in fuses) and 'breaker' in feeder.devices.values()
    # One feeder. The way down from the source through the reactor, the substation transformer, the regulator bank and the
    # jumper hvmv_sub_connector reaches its first line, ln5710794-3, before the circuit fans out, so its split is past a line
    # and the backbone's first fork rules, 28 elements below the source and below its own relay, with 76 loads fed from above
    # it.
    feeders = feeder.feeders()
    assert feeders['heads'] == [] and len(feeders['trunk']) == 28 and feeder.devices.get('line.ln5815900-1') == 'breaker' and 'line.ln5815900-1' in feeders['trunk']
    assert feeders['trunk'][:5] == ['reactor.hvmv_sub_hsb', 'transformer.hvmv_sub', 'transformer.feeder_rega', 'line.hvmv_sub_connector', 'line.ln5710794-3'] and feeder.isRealLine('line.ln5710794-3')
    assert not feeder.isRealLine('line.hvmv_sub_connector') and not feeder.isRealLine('line.a8735_48332_sw')
    # Its relay sits on that trunk, so it is the circuit's breaker and the model assumes none.
    assert feeder.assumedBreakers == []
    # One feeder gets no generated ties and no new switch offered with a tie, so its coordinates, feet for about half its buses
    # and 0, 0 for the rest, stop nothing.
    assert model.checkTieMap(feeder) == [] and model.tiePlacements(feeder) == [] and not feeder.located(feeders['fork'])
    assert model.switchTieOptions(feeder, model.ZoneExtent(feeder), [], [], model.parseCosts(bundledFile(model.DEFAULT_COSTS))) == []
    assert sum(1 for load in feeder.loads.values() if not any(feeder.isBelow(load['vertex'], child) for child in feeder.children[feeders['fork']] if feeder.topology().part[feeder.parentElement[child]] == 'backbone')) == 76
    fuse = max(fuses, key=lambda f: len(feeder.loadsBelowElement(f)))
    inside = next(full for full, el in feeder.elements.items() if el['type'] == 'line' and full in feeder.up and full != fuse and feeder.devices.get(full) is None
        and feeder.clearingElement(full, feeder.devices, model.PROTECTIVE_DEVICES) == fuse)
    status = model.ZoneExtent(feeder, 1440.0).status(model.Outage('f', inside, 120, 'vegetation', 1.0, 'test'), model.NetworkState(feeder))
    relay = feeder.clearingElement(fuse, feeder.devices, model.RECLOSING_DEVICES)
    assert feeder.devices.get(relay) == 'breaker' and {load for load, minutes in status.minutes.items() if minutes == 120} == set(feeder.loadsBelowElement(fuse)) and 0 < len(feeder.loadsBelowElement(fuse)) < len(feeder.loads)
    assert set(status.minutes) == set(feeder.loadsBelowElement(relay)) and {load for load, minutes in status.minutes.items() if minutes == model.BLINK_MINUTES} == set(feeder.loadsBelowElement(relay)) - set(feeder.loadsBelowElement(fuse))


def _testProtection(workDir):
    ''' The fault study of an OpenDSS circuit and the protection rules on it (FaultStudy, ProtectionRules) on iowa240. The
	study's faults and peak currents, the rule set's worked example (a 50T at l_2021_2022 under a recloser at l_2013_2019,
	a recloser at l_3030_3035 and the breakers the model assumes above them), the ratings and the sectionalizers' counts, in
	series too, a lateral head where no fuse link passes and gets a sectionalizer instead, the circuit's own Fuse and Recloser checked as
	their file sets them and never resized, the Fuse Coordination setting falling back for a fuse both ways, the search's
	shortcut when a recloser changes a fuse's scheme, the run warning for the sites a device's rating rules out
	(ratingWarnings), and the Load Growth. '''
    tree = dssConvert.omdToTree(str(Path(omf.omfDir, 'static', 'publicFeeders', model.DEFAULT_FEEDER + '.omd')))
    def studied(t, growth=0.025):
        feeder = model.Feeder(t)
        engine = model.PowerFlowExtent(feeder, workDir, 60.0)
        engine.checkCircuit()
        feeder.protection = model.ProtectionRules(feeder, engine.faultStudy(growth))
        return feeder, feeder.protection
    feeder, rules = studied(tree)
    study, buses = rules.study, rules.study.buses
    # The faults match OpenDSS's own export faults, 5,116 A line-to-ground and 4,030 A line-to-line at bus1, and the rule set's,
    # 488 A through 15 ohms at the end of the cable lateral of l_2021_2022 and 196 A through 40 ohms at bus3030. The
    # buses behind service transformers are left out, and the weakest fault is 194 A at bus3082.
    assert (round(buses.at['bus1', 'max']), round(buses.at['bus1', 'minBolted']), round(buses.at['bus2013', 'max']), round(buses.at['bus2013', 'maxGround'])) == (5116, 4030, 3288, 3028)
    assert (round(buses.at['bus2025', 'ground']), buses.at['bus2025', 'ohms'], round(buses.at['bus3030', 'ground']), buses.at['bus3030', 'ohms']) == (488, 15.0, 196, 40.0)
    assert not any(v.startswith('t_bus') for v in buses.index) and (buses['ground'].idxmin(), round(buses['ground'].min())) == ('bus3082', 194)
    assert round(rules.through('line.l_2021_2022')) == 2928 and round(rules.zoneFaults('line.l_2021_2022', {**feeder.devices, 'line.l_2021_2022': 'fuse'})['ground']) == 488
    # The currents at peak, grown at 2.5% a year for 5 years, and at 5% with that Load Growth.
    assert round(study.currents.at['line.l_2021_2022', 'phase'], 2) == 1.10 and round(study.peak('line.l_2021_2022'), 2) == 1.24 and round(study.peak('line.cb_301'), 2) == 41.61
    assert round(studied(tree, 0.05)[1].study.peak('line.l_2021_2022'), 3) == round(study.currents.at['line.l_2021_2022', 'phase'] * 1.05 ** 5, 3)
    # The worked example. The 50T is the smallest link that coordinates with the 6T transformer fuses up to the lateral's
    # 2,928 A, since a 40T does only to 2,500 A, and it sets the recloser above at twice its rating.
    example = {**feeder.devices, 'line.l_2021_2022': 'fuse', 'line.l_2013_2019': 'recloser', 'line.l_3030_3035': 'recloser'}
    lines = rules.lineDevices(example)
    assert rules.settings('line.l_2021_2022', example, False) == {'kind': 'fuse', 'origin': 'new', 'rating': 50, 'curve': 'tlink'}
    assert set(rules.fuseFailures('line.l_2021_2022', example, lines, {'kind': 'fuse', 'rating': 40, 'curve': 'tlink'})) == {'fuseCoordination'}
    recloser = rules.settings('line.l_2013_2019', example, False)
    assert (recloser['phase']['pickup'], recloser['ground']['pickup'], recloser['phase']['delayed'], recloser['fast'], recloser['shots'], recloser['intervals']) == (100.0, 100.0, ('ext_inv', 2.25), 2, 4, (2.0, 2.0, 2.0))
    assert recloser['phase']['fast'] == ('a', 1.0) and rules.settings('line.l_2013_2019', example, True)['fast'] == 0
    # With nothing below it, the recloser at l_3030_3035 trips at twice its 8.72 A projected peak on d, and the breakers the
    # model assumes trip four times with a fast first trip under fuse saving, cb_201 above the recloser at 100 A over 0.95.
    other = rules.settings('line.l_3030_3035', example, False)
    assert (other['phase']['pickup'], other['ground']['pickup'], other['phase']['delayed']) == (17.5, 100.0, ('d', 1.0))
    breaker = rules.settings('line.cb_201', example, False)
    assert (breaker['origin'], breaker['phase']['pickup'], breaker['ground']['pickup'], breaker['fast'], breaker['shots'], breaker['intervals']) == ('assumed', 105.3, 100.0, 1, 4, (0.4, 15.0, 30.0))
    assert breaker['phase']['delayed'][0] == 'ext_inv' and breaker['phase']['delayed'][1] > 4 and rules.settings('line.cb_101', example, False)['phase'] == {'pickup': 8.9, 'fast': ('a', 1.0), 'delayed': ('ext_inv', 1.0), 'inst': None}
    # The breaker's delayed trips keep 0.35 s over the recloser's at the recloser's largest fault, and the recloser's over the
    # fuse's melting.
    for upper, lower, margin in (('line.cb_201', 'line.l_2013_2019', model.DEVICE_MARGIN_SECONDS), ('line.l_2013_2019', 'line.l_2021_2022', model.FUSE_MARGIN_SECONDS)):
        s, below = rules.settings(upper, example, False), rules.settings(lower, example, False)
        amps, need = rules.requirement(s['phase']['pickup'], 'phase', lower, below)
        have = rules.elementSeconds(s['phase'], 'delayed', amps)
        assert len(amps) and np.all(have >= need - 1e-9) and have[-1] >= (rules.melt(below, amps[-1:])[0] if below['kind'] == 'fuse' else rules.elementSeconds(below['phase'], 'delayed', amps[-1:])[0]) + margin - 1e-9
    assert rules.failures('line.cb_201', example, False) == {} and rules.failures('line.l_2013_2019', example, False) == {}
    assert rules.describe('line.l_2021_2022', example, False) == 'A 50T fuse link (tlink curve) in a 100 A cutout.'
    assert rules.describe('line.l_2013_2019', example, False) == ('Phase pickup 100 A and ground pickup 100 A, tripping 2 times fast on curve a at time dial 1 and 2 times delayed on '
        'curve ext_inv at time dial 2.25, reclosing after 2, 2 and 2 s.')
    # Fuse saving holds for the 50T only below 1,425 A, and its faults reach 2,928 A, so it fails there, while fuse blowing works.
    # A new fuse there blows anyway, its lateral being cable (fuseBlows).
    assert rules.schemeWorks('line.l_2021_2022', example, False) == (False, 'the recloser at l_2013_2019 above it saves it only below 1,425 A, and its faults reach 2,928 A')
    assert rules.schemeWorks('line.l_2021_2022', example, True) == (True, '')
    # Ratings. No cutout takes a link above 200 A, a three-phase recloser interrupts 12,500 A, and a sectionalizer under a
    # breaker counts its first three trips and opens in its 30 s interval, at 80% of its pickups.
    assert rules.fuseFailures('line.l_2021_2022', example, lines, {'kind': 'fuse', 'rating': 250, 'curve': 'tlink'})['interrupting'] == 'no cutout holds a 250 A link'
    split = {**feeder.devices, 'line.l_2013_2019': 'sectionalizer'}
    assert rules.settings('line.l_2013_2019', split, False) == {'kind': 'sectionalizer', 'origin': 'new', 'backup': 'line.cb_201', 'count': 3, 'phaseActuating': 28.4, 'groundActuating': 80.0, 'open': 30.0}
    assert rules.candidateFailures(feeder.devices, 'line.l_2013_2019', 'sectionalizer', False) == {}
    # A sectionalizer at l_1002_1004 leaves the own zone of cb_101 above it cable, so cb_101 stops reclosing and trips once,
    # and the sectionalizer has no trip to count, so the site fails.
    assert rules.candidateFailures(feeder.devices, 'line.l_1002_1004', 'sectionalizer', False) == {('line.l_1002_1004', 'count'): 'the breaker at cb_101 above it trips once, so it has no trip to count'}
    # Sectionalizers in series, each counting one trip fewer than the one above it, as in item 93's steered run. Under cb_301,
    # which trips four times, the sectionalizers at l_3080_3082 and l_3082_3107 count 3 and 2, and the lower one's settings
    # name the breaker whose trips it counts. A third below them, at l_3107_3118, counts 1 and fails, since cb_301's first
    # reclose comes after 0.4 s, under the 2 s a sectionalizer needs to open in, and a fourth, at l_3118_3119, has no trip
    # left to count. Under a new recloser at l_3079_3080, whose recloses come after 2 s, the third passes and the fourth is
    # refused. One put in above another lowers the other's count, so the pair passes in either order.
    series = ['line.l_3080_3082', 'line.l_3082_3107', 'line.l_3107_3118', 'line.l_3118_3119']
    for backup, counts, opens, third in (('line.cb_301', [3, 2, 1, 0], [30.0, 15.0, 0.4, None], {('line.l_3107_3118', 'openInterval'): 'the breaker at cb_301 above it stays open '
            'only 0.4 s after its last count, under 2 s'}), ('line.l_3079_3080', [3, 2, 1, 0], [2.0, 2.0, 2.0, None], {})):
        chained, found = {**feeder.devices, backup: feeder.devices.get(backup, 'recloser')}, []
        for element in series:
            assert feeder.deviceConflict(chained, element, 'sectionalizer') is None
            failed = rules.candidateFailures(chained, element, 'sectionalizer', False)
            chained = {**chained, element: 'sectionalizer'}
            found.append((rules.settings(element, chained, False)['count'], rules.settings(element, chained, False)['open'], failed))
        assert [f[:2] for f in found] == list(zip(counts, opens)) and [f[2] for f in found[:3]] == [{}, {}, third], found
        assert found[3][2] == {('line.l_3118_3119', 'count'): 'the sectionalizer at l_3107_3118 above it counts 1 trip, so it has no trip left to count'}, found
    pair = {**feeder.devices, 'line.l_3080_3082': 'sectionalizer', 'line.l_3082_3107': 'sectionalizer'}
    assert rules.describe('line.l_3082_3107', pair, False) == 'Counts 2 trips of the breaker at cb_301 and opens in its 15 s open interval, actuating at 66.7 A phase and 80 A ground.'
    lower = {**feeder.devices, 'line.l_3082_3107': 'sectionalizer'}
    assert rules.settings('line.l_3082_3107', lower, False)['count'] == 3 and rules.candidateFailures(lower, 'line.l_3080_3082', 'sectionalizer', False) == {}
    # A second sectionalizer under a breaker that trips twice is refused. With a Relay of the circuit's own at cb_301 that
    # trips twice, reclosing once after 15 s, one at l_3080_3082 counts its first trip, and a second at l_3082_3107, below it
    # or put in above it there, would leave the lower one no trip to count.
    twice, twiceRules = studied(tree + [{'!CMD': 'new', 'object': 'relay.r_cb_301', 'monitoredobj': 'line.cb_301', 'monitoredterm': '1', 'switchedobj': 'line.cb_301', 'switchedterm': '1',
        'type': 'current', 'phasecurve': 'ext_inv', 'phasetrip': '83.3', 'tdphase': '2.56', 'phaseinst': '0', 'groundcurve': 'ext_inv', 'groundtrip': '100', 'tdground': '2.32',
        'groundinst': '0', 'shots': '2', 'recloseintervals': '(15)'}])
    once = {**twice.devices, 'line.l_3080_3082': 'sectionalizer'}
    assert twiceRules.settings('line.cb_301', twice.devices, False)['shots'] == 2 and twiceRules.candidateFailures(twice.devices, 'line.l_3080_3082', 'sectionalizer', False) == {}
    assert twiceRules.describe('line.l_3080_3082', once, False) == 'Counts 1 trip of the breaker at cb_301 and opens in its 15 s open interval, actuating at 66.7 A phase and 80 A ground.'
    refused = {('line.l_3082_3107', 'count'): 'the sectionalizer at l_3080_3082 above it counts 1 trip, so it has no trip left to count'}
    assert twiceRules.candidateFailures(once, 'line.l_3082_3107', 'sectionalizer', False) == refused == twiceRules.candidateFailures({**twice.devices, 'line.l_3082_3107': 'sectionalizer'},
        'line.l_3080_3082', 'sectionalizer', False)
    # A lateral with 30 times its load, 159 A at the peak 5 years out, takes no link, since a 140T would carry more than 80% of
    # its rating and a 200T would not melt within 20 s at its 441 A minimum, so defaultModelUpgradeOptions offers a sectionalizer there
    # instead of the fuse and says why the fuse was skipped.
    base = model.Feeder(tree)
    lateral = 'line.l_3107_3108'
    heavy, heavyRules = studied(_edited(tree, {f'load.{l}': {'kw': str(30 * float(base.loads[l]['ob']['kw']))} for l in base.loadsBelowElement(lateral)}))
    assert round(heavyRules.study.peak(lateral)) == 159 and heavyRules.fuseRating(lateral, {**heavy.devices, lateral: 'fuse'}, heavyRules.lineDevices({**heavy.devices, lateral: 'fuse'})) is None
    assert heavyRules.candidateFailures(heavy.devices, lateral, 'fuse', False)[(lateral, 'size')].startswith('no T link from 6 to 200 A passes its checks, and the best, a 200T, fails since it would not melt within 20 s')
    # So a fuse row of the custom user upgrades file there leaves the model no fuse to install, an error, while a fuse row at
    # l_2021_2022 of iowa240 as it is gets the 50T and a sectionalizer row at l_3107_3108 is installed.
    _raises('custom_user_upgrades_test.csv, line 2, the model has no fuse to install at l_3107_3108, since no T link from 6 to 200 A passes its checks, and the best, a 200T, fails since it would '
        'not melt within 20 s', _candidates, heavy, workDir, '1,,fuse,bus3107,bus3108,\n')
    assert _candidates(feeder, workDir, '1,,fuse,bus2021,bus2022,\n')['custom user upgrade 1'].devices() == {'line.l_2021_2022': 'fuse'} and rules.fuseRating('line.l_2021_2022', {**feeder.devices,
        'line.l_2021_2022': 'fuse'}, rules.lineDevices({**feeder.devices, 'line.l_2021_2022': 'fuse'})) == 50
    assert _candidates(heavy, workDir, '1,,sectionalizer,bus3107,bus3108,\n')['custom user upgrade 1'].devices() == {lateral: 'sectionalizer'}
    inside = next(e for e in heavy.topology().laterals[lateral] if e != lateral and heavy.topology().isSpan(e))
    outages = [model.Outage('h', inside, 120, 'equipment', 1.0, model.RateModel.name)]
    heavyCustomers = model.Customers(heavy, None)
    costTable = model.parseCosts(bundledFile(model.DEFAULT_COSTS))
    rejected = []
    options = model.defaultModelUpgradeOptions(heavy, outages, model.Evaluator(heavy, heavyCustomers, outages, model.ZoneExtent(heavy, 60.0), model.buildCosts(model.readInputs(model.defaultInputs()), heavyCustomers, heavy)).existingResult(),
        costTable, rejected=rejected)
    there = {o.upgrades[0].kind: o for o in options if o.upgrades[0].component == lateral and o.upgrades[0].kind in model.DEVICE_KINDS}
    assert set(there) == {'recloser', 'sectionalizer'} and there['sectionalizer'].rule == 'A sectionalizer at the head of a lateral where no fuse link passes the protection checks.'
    assert [(kind, element, list(failed)) for kind, element, failed in rejected] == [('fuse', lateral, [(lateral, 'size')])]
    # A site whose largest fault is more than a new device's rating gets no such device, and the run names it in a warning with
    # the fault and the rating (ratingWarnings), while a site skipped for another check, as the heavy lateral's fuse, is not
    # named. With the three-phase recloser's interrupting rating lowered to 3,000 A, a recloser at the branch head l_2013_2019,
    # whose largest fault is 3,288 A at bus2013, is skipped and named, and with the cutouts' ratings lowered to 2,000 A so is
    # the fuse at l_2021_2022, which no link passes.
    assert model.ratingWarnings(heavy, rejected) == []
    import sys
    module, savedRecloser = sys.modules[model.ratingWarnings.__module__], dict(model.RECLOSER_RATINGS[3])
    savedCutouts = module.CUTOUT_RATINGS
    model.RECLOSER_RATINGS[3]['interrupting'] = 3000.0
    try:
        low, _ = studied(tree)
        lowOutages = [model.Outage('r', 'line.l_2019_2021', 240, 'vegetation', 1.0, 'test')]
        lowCustomers = model.Customers(low, None)
        lowRejected = []
        lowOptions = model.defaultModelUpgradeOptions(low, lowOutages, model.Evaluator(low, lowCustomers, lowOutages, model.ZoneExtent(low, 60.0), model.buildCosts(model.readInputs(model.defaultInputs()), lowCustomers, low)).existingResult(), costTable,
            rejected=lowRejected)
        recloserWarning = model.ratingWarnings(low, lowRejected)
        module.CUTOUT_RATINGS = ((100, 1000.0), (200, 2000.0))
        fuseSite = low.protection.study.fault(low.up['line.l_2021_2022'], 'max')
        fuseWarning = model.ratingWarnings(low, [('fuse', 'line.l_2021_2022', {('line.l_2021_2022', 'size'): 'no T link passes'})])
    finally:
        model.RECLOSER_RATINGS[3].update(savedRecloser)
        module.CUTOUT_RATINGS = savedCutouts
    assert 'Default model upgrade: recloser at l_2013_2019' not in {o.name for o in lowOptions} and any(kind == 'recloser' and element == 'line.l_2013_2019' for kind, element, _ in lowRejected)
    assert len(recloserWarning) == 1 and recloserWarning[0].startswith('The protection checks skipped ') and ('a recloser at l_2013_2019 (the largest fault at its site, 3,288 A, is more than '
        'the 3,000 A it interrupts)') in recloserWarning[0] and recloserWarning[0].endswith('. The model takes one rating for each kind of device by its phases, so a device rated higher could still go there.')
    assert fuseWarning == [f'The protection checks skipped 1 device site because a new device\'s rating there is smaller than the largest fault, so the model offers no such device there, a fuse at '
        f'l_2021_2022 (the largest fault at its site, {fuseSite:,.0f} A, is more than the 2,000 A the largest cutout interrupts). The model takes one rating for each kind of device by its phases, so '
        'a device rated higher could still go there.'] and fuseSite > 2000
    # The circuit's own devices are checked by the same rules with the settings their file gives, OpenDSS's defaults filling
    # the rest, and never resized. A 10 A fuse on the lateral of l_3015_3018 melts on its transformers' inrush and coordinates
    # with them only to 410 A, and a recloser whose ground trip is 50 A is under the 100 A floor.
    own, ownRules = studied(tree + [{'!CMD': 'new', 'object': 'fuse.f3015', 'monitoredobj': 'line.l_3015_3018', 'monitoredterm': '1', 'ratedcurrent': '10'},
        {'!CMD': 'new', 'object': 'recloser.r3030', 'monitoredobj': 'line.l_3030_3035', 'monitoredterm': '1', 'phasetrip': '50', 'groundtrip': '50', 'groundfast': 'a', 'grounddelayed': 'd'}])
    assert own.deviceObjects == {'line.l_3015_3018': 'fuse.f3015', 'line.l_3030_3035': 'recloser.r3030'} and ownRules.settings('line.l_3015_3018', own.devices, False) == {'kind': 'fuse', 'origin': 'own', 'rating': 10.0, 'curve': 'tlink'}
    ownRecloser = ownRules.settings('line.l_3030_3035', own.devices, False)
    assert (ownRecloser['fast'], ownRecloser['shots'], ownRecloser['intervals'], ownRecloser['phase']['fast'], ownRecloser['ground']['delayed']) == (1, 4, (0.5, 2.0, 2.0), ('a', 1.0), ('d', 1.0))
    assert set(ownRules.failures('line.l_3015_3018', own.devices, False)) == {'inrush', 'fuseCoordination'} and set(ownRules.failures('line.l_3030_3035', own.devices, False)) == {'groundPickup'}
    report = model.protectionReport(own, model.NetworkState(own), False, True, [])
    assert report['warnings'][0] == ('2 of the circuit\'s own protective devices fail the protection checks with the settings their file gives, which the model never changes. The fuse at '
        'l_3015_3018 fails on inrush and its coordination with the fuses below it, as it would melt on the inrush of the 212 kVA of transformers below it, whose full-load current is 26.7 A. '
        'The recloser at l_3030_3035 fails on its ground pickup floor, as its ground pickup of 50 A is under 100 A.')
    # With failure rates the setting reaches the circuit's own fuse, which fuse saving cannot save at its 3,311 A, so it works
    # under fuse blowing, named in one warning. With input_outages.csv it works as the record shows.
    assert report['warnings'][1].startswith('Fuse saving, the Fuse Coordination setting, cannot work at the fault currents of 1 fuse, so it works under fuse blowing instead') and 'l_3015_3018 (the breaker at cb_301' in report['warnings'][1]
    assert len(model.protectionReport(own, model.NetworkState(own), False, False, [])['warnings']) == 1
    assert "The circuit's own 2 protective devices are checked by the same rules" in ' '.join(report['methods']) and own.devices['line.l_3015_3018'] == 'fuse'
    # A breaker or recloser of the circuit's own whose object gives no ground curve and no ground instantaneous trip has no
    # ground element, so the checks read its phase element alone, and a warning of its own names it on every run, apart from
    # the warning of the devices that fail a check, whose count it leaves as it is. A Relay at cb_301 with the phase element
    # the model writes for the default run's tie state, 107.2 A on ext_inv, and no ground curve fails no check, so the
    # methods log counts 0 failing and the warning names the breaker alone. With a Recloser of no ground curve at l_3030_3035
    # too, whose 10 A phase trip fails on its phase pickup against the 8.7 A it carries, the warning names both and the count
    # of failing devices is 1, the recloser's. The same Relay with a ground curve gets no warning.
    relay = {'!CMD': 'new', 'object': 'relay.r_cb_301', 'monitoredobj': 'line.cb_301', 'monitoredterm': '1', 'switchedobj': 'line.cb_301', 'switchedterm': '1', 'type': 'current',
        'phasecurve': 'ext_inv', 'phasetrip': '107.2', 'tdphase': '2.31', 'phaseinst': '0', 'shots': '4', 'recloseintervals': '(0.4,15,30)'}
    bare, bareRules = studied(tree + [relay])
    assert bareRules.origin('line.cb_301', 'breaker') == 'own' and bareRules.settings('line.cb_301', bare.devices, False)['ground'] is None and not bareRules.failures('line.cb_301', bare.devices, False)
    bareReport = model.protectionReport(bare, model.NetworkState(bare), False, False, [])
    assert bareReport['warnings'] == ['1 of the circuit\'s own breakers and reclosers has no ground element, since its object gives no ground curve and no ground instantaneous trip, so '
        'the protection checks read its phase element alone and nothing checks the leftover current a tie restoration moves onto it (the breaker at cb_301). The model never changes '
        'the circuit\'s own devices, so check its object in the circuit editor.'], bareReport['warnings']
    assert "The circuit's own 1 protective device is checked by the same rules with the settings its file gives, and 0 fail a check." in ' '.join(bareReport['methods'])
    both, _ = studied(tree + [relay, {'!CMD': 'new', 'object': 'recloser.r3030', 'monitoredobj': 'line.l_3030_3035', 'monitoredterm': '1', 'phasetrip': '10'}])
    bothReport = model.protectionReport(both, model.NetworkState(both), False, False, [])
    assert len(bothReport['warnings']) == 2 and bothReport['warnings'][0].startswith('1 of the circuit\'s own protective devices fail the protection checks with the settings their file '
        'gives, which the model never changes. The recloser at l_3030_3035 fails on its phase pickup against its load') and bothReport['warnings'][1] == (
        '2 of the circuit\'s own breakers and reclosers have no ground element, since their objects give no ground curve and no ground instantaneous trip, so the protection checks '
        'read their phase elements alone and nothing checks the leftover current a tie restoration moves onto them (the breaker at cb_301 and the recloser at l_3030_3035). The model '
        'never changes the circuit\'s own devices, so check their objects in the circuit editor.'), bothReport['warnings']
    assert "The circuit's own 2 protective devices are checked by the same rules with the settings their file gives, and 1 fail a check." in ' '.join(bothReport['methods'])
    grounded, _ = studied(tree + [{**relay, 'groundcurve': 'ext_inv', 'groundtrip': '100', 'tdground': '2.34', 'groundinst': '0'}])
    assert model.protectionReport(grounded, model.NetworkState(grounded), False, False, [])['warnings'] == []
    # Fuse blowing falls back the other way. A recloser of the circuit's own at cb_301 with a fast trip clears a temporary fault
    # below a new fuse at l_3040_3041 before the fuse melts, so the fuse works under fuse saving and is saved there (fuseBlows).
    # A new recloser at l_3030_3040 between them trips no fast trip under fuse blowing and waits for the fuse, so the fuse
    # blows again, and the search's shortcut, which re-simulates the outages below a fuse whose scheme changes, still gives what
    # simulating every outage does.
    fast, fastRules = studied(tree + [{'!CMD': 'new', 'object': 'recloser.r301', 'monitoredobj': 'line.cb_301', 'monitoredterm': '1', 'phasetrip': '200', 'groundtrip': '200', 'groundfast': 'a',
        'grounddelayed': 'd'}])
    fuse, between = 'line.l_3040_3041', 'line.l_3030_3040'
    span = next(e for e in fast.topology().laterals[fuse] if e != fuse and fast.topology().isSpan(e))
    blink = model.Outage('t', span, model.BLINK_MINUTES, 'wildlife', 2.0, model.RateModel.name)
    baseState = model.UpgradeSet('f', [model.ProtectiveDevice('f', 'fuse', fuse, 3000, 0, 30, 0, fast)]).state(fast)
    trialState = model.UpgradeSet('r', [model.ProtectiveDevice('f', 'fuse', fuse, 3000, 0, 30, 0, fast), model.ProtectiveDevice('r', 'recloser', between, 30000, 0, 30, 0, fast)]).state(fast)
    assert fast.assumedBreakers == ['line.cb_101', 'line.cb_201'] and fastRules.schemeWorks(fuse, baseState.devices, True)[1].startswith('the recloser at cb_301 above it trips before it melts at')
    assert baseState.schemeSwitched(fuse, True) and not model.fuseBlows(fast, baseState, blink, fuse, True) and not trialState.schemeSwitched(fuse, True) and model.fuseBlows(fast, trialState, blink, fuse, True)
    fastCustomers = model.Customers(fast, None)
    permanent = model.Outage('p', span, 240, 'vegetation', 1.0, model.RateModel.name)
    elsewhere = model.Outage('e', 'line.l_2013_2019', 240, 'vegetation', 1.0, model.RateModel.name)
    totals = []
    for kind in (model.Evaluator, _FullEvaluator):
        evaluator = kind(fast, fastCustomers, [blink, permanent, elsewhere], model.ZoneExtent(fast, 60.0, fuseBlowing=True), model.buildCosts(model.readInputs(model.defaultInputs()), fastCustomers, fast))
        baseResult = evaluator.evaluate(model.UpgradeSet('base', [model.ProtectiveDevice('f', 'fuse', fuse, 3000, 0, 30, 0, fast)]), details=True)
        added = model.ProtectiveDevice('r', 'recloser', between, 30000, 0, 30, 0, fast)
        trial = model.UpgradeSet('trial', list(baseResult.portfolio.upgrades) + [added], base=baseResult, changed=[added])
        totals.append(evaluator.evaluate(trial).totals)
        if kind is model.Evaluator:
            assert evaluator.affectedGroups([added], trialState, baseResult) == {0, 1}
    assert totals[0] == totals[1]
    # GridLAB-D circuits get no fault study, so no device is sized, set or checked, no scheme falls back and no tie
    # restoration is held back by the load of the devices beyond the tie.
    assert model.Feeder(tree).protection is None and not model.NetworkState(model.Feeder(tree)).schemeSwitched(fuse, False)
    assert model.NetworkState(model.Feeder(tree)).receivingFailure('bus1001', 'line.cb_202', False, True) is None


def _testSecondStudy(workDir):
    ''' The upgraded circuit file (NetworkState.circuitTree), the second fault study (secondFaultStudy) and the load check of the
	devices beyond a tie (receivingFits) on iowa240 with a fault study. A portfolio holds the rule set's worked example, a
	50T at l_2021_2022 under a recloser at l_2013_2019 and a recloser at l_3030_3035, with the tie from bus2026 to bus3001
	remote controlled, a sectionalizer at l_3080_3082, a new remote-controlled switch, the remote control of cb_203, a
	generator and the undergrounding of the zone of the recloser at l_3030_3035 and of the two-phase l_1006_1007, which
	leaves that recloser a zone of cable, so it trips once and needs no warning. The
	upgraded circuit file solves in OpenDSS and holds the uploaded circuit unchanged with every change written in, and with the tie
	closed and cb_202 open the study finds the fuse past its coordination limit, the breaker above it at cb_301 short of its
	margin over the fuse and the recloser reversed, giving the recloser and the breaker second setting groups. A tie used
	both ways is studied in the heaviest state of each direction. A manual tie into feeder 1 would trip the breaker assumed
	at cb_101, which the model sets, so the restoration goes ahead and the study gives the breaker a second setting group
	that carries it, while a recloser of the circuit's own there refuses it by its phase pickup when the restoration comes
	more than 30 minutes after the outage starts and by its ground pickup with every switch remote controlled, and a relay
	of the circuit's own at cb_301 refuses a cold restoration by the leftover current of the section counted once, the
	larger of its two. A single-phase recloser the model places gets a
	warning and no second group. A fuse below cb_101 that raises its pickup changes no restoration, which the search's
	shortcut keeps. A relay of the circuit's own at cb_301 is checked again on the second study, at 65.3 A with the
	backbones of feeders 2 and 3 on cable, and named in a warning with no second group when the cable takes its leftover
	current past its ground pickup. A cutout-mounted recloser at l_2044_2045 refuses the restoration of the lateral below
	l_3118_3119 through a single-phase tie of the circuit's own, and the run's warning names it, while a fuse below it lets
	the restoration through. A tie of the circuit's own that a restoration closes is studied in a run that proposes
	nothing, the breaker assumed at cb_201 getting a second group, and one that no restoration closes is not. '''
    tree = dssConvert.omdToTree(str(Path(omf.omfDir, 'static', 'publicFeeders', model.DEFAULT_FEEDER + '.omd')))
    feeder = model.Feeder(tree)
    engine = model.PowerFlowExtent(feeder, workDir, 60.0)
    engine.checkCircuit()
    feeder.protection = model.ProtectionRules(feeder, engine.faultStudy(0.025))
    rules, study = feeder.protection, feeder.protection.study
    def device(kind, element):
        return model.ProtectiveDevice('d', kind, element, 30000, 0, 30, 0, feeder, kind)
    def tieTo(bus):
        return model.TieSwitch('tie', 'tie', None, 100, 25000, 40, 0, feeder, 'a tie', buses=('bus2026', bus), lengthFt=1596.0)
    # The load a tie restoration moves adds phase by phase. cb_301 carries 41.6 A at the peak 5 years out and the section
    # below cb_202 14.9 A, which make 53.6 A, as a power flow with the tie closed and cb_202 open gives, and 65.6 A with it
    # counted twice for cold-load pickup, 79% of cb_301's 83.3 A phase pickup. Their leftover currents, the phases' currents
    # added together, make 8.5 A, and 6.2 A with the section counted twice, since its unbalance offsets cb_301's own 11.2 A.
    # cb_301 is a breaker the model assumes, which never refuses a restoration.
    assert (round(study.peak('line.cb_301'), 1), round(study.peak('line.cb_202'), 1), round(study.transferred('line.cb_301', 'line.cb_202'), 1)) == (41.6, 14.9, 53.6)
    assert round(study.transferred('line.cb_301', 'line.cb_202', model.COLD_LOAD_FACTOR), 1) == 65.6 and model.NetworkState(feeder).receivingFailure('bus3001', 'line.cb_202', False, True) is None
    assert (round(study.peak('line.cb_301', residual=True), 1), round(study.transferred('line.cb_301', 'line.cb_202', residual=True), 1),
        round(study.transferred('line.cb_301', 'line.cb_202', model.COLD_LOAD_FACTOR, residual=True), 1)) == (11.2, 8.5, 6.2)
    tie = tieTo('bus3001')
    remote = model.TieRemoteControl('tie', 'automation', None, 15000, 0, 15, 0, feeder, 'remote control', tieKey=tie.tieKey(), buses=tie.vertices, minutes=2.0)
    devices = {'line.l_2021_2022': 'fuse', 'line.l_2013_2019': 'recloser', 'line.l_3030_3035': 'recloser', 'line.l_3080_3082': 'sectionalizer'}
    zoneSpans = [e for e in rules.zone('line.l_3030_3035', {**feeder.devices, **devices})[0] if feeder.componentType(e) == 'overhead_line']
    portfolio = model.UpgradeSet('p', [tie, remote] + [device(kind, element) for element, kind in devices.items()] + [model.Automation('a', 'automation', e, 15000, 0, 15, 0, feeder, minutes=2.0)
        for e in ('line.l_2032_2033', 'line.cb_203')] + [model.BackupDER('g', 'generator', 'load_2029', 1000, 0, 20, 0, feeder, kw=10.0, fuelGal=50.0),
        model.LineWork('u', 'underground', zoneSpans + ['line.l_1006_1007'], 100, 0, 40, 0, feeder)])
    state = portfolio.state(feeder)
    # The Upgrade description column gives the size and settings of an option's fuses, reclosers and sectionalizers after its placement
    # rule, each the sentence of the bill of materials' notes. An option with several such devices names each one's element
    # first, and one with none, as a tie alone, has no entry.
    sentences = [(element, state.protection().describe(element, state.devices, False)) for element in devices]
    described = [(element, text) for element, text in sentences if text]
    assert len(described) >= 2 and model.optionSettings(feeder, [portfolio], state, False) == {'p': ' '.join(f'At {feeder.label(e)}, {t[0].lower()}{t[1:]}' for e, t in described)}
    assert model.optionSettings(feeder, [model.UpgradeSet('one', [portfolio.upgrades[2]]), model.UpgradeSet('none', [tie])], state, False) == {'one': sentences[0][1]}
    assert sentences[0][1].startswith('A ') and sentences[0][1].endswith(' fuse link (tlink curve) in a 100 A cutout.'), sentences[0]
    # The zone's six overhead spans, l_3030_3035 among them, take ug_3p_type2, the circuit's most common three-phase cable
    # code, and the two-phase l_1006_1007 keeps its overhead code, since the circuit has no two-phase cable.
    assert len(zoneSpans) == 6 and state.undergrounded() == {**{span: 'ug_3p_type2' for span in zoneSpans}, 'line.l_1006_1007': None}
    # The second study, with the tie closed in its restoration of an outage on l_2011_2012 that moves the most load, the
    # section below cb_202 rather than the one below cb_203, both fed from bus3001. The section below cb_202 comes back at 62
    # minutes, once a crew has opened cb_202, more than 30 minutes after the outage starts, and so comes back cold, though the
    # tie is remote controlled, and the one below cb_203 at its normal load in 4.
    outage = model.Outage('up', 'line.l_2011_2012', 240, 'vegetation', 1.0, 'test')
    plan = engine.plan('line.l_2011_2012', state)
    uses = plan['tieUses']
    assert [(sorted(switches), restore, far) for _, restore, switches, far in uses] == [(['line.cb_203'], 4.0, 'bus3001'), (['line.cb_202'], 62.0, 'bus3001')]
    assert sorted({(plan['restore'][vertex], cold) for vertex, cold in plan['tieCold'].items()}) == [(4.0, False), (62.0, True)] and model.COLD_LOAD_MINUTES == 30
    second = model.secondFaultStudy(feeder, portfolio, engine, model.OutageSet([outage]), False, False, workDir)
    assert second['methods'][0].startswith('The second fault study solves the upgraded circuit as upgraded_circuit.dss holds it with its '
        'undergrounded spans on cable, and once more for each of its ties in each direction its restorations use it') and 'the tie from bus2026 to bus3001 closed with cb_202 open.' in second['methods'][0]
    # Undergrounding the zone of the recloser at l_3030_3035, 76% cable before, leaves it all cable, so the recloser stops
    # reclosing in the portfolio's own circuit, in its outage costs (NetworkState.recloses) and its settings, one delayed trip
    # (ProtectionRules.within), and the second study needs no warning for it. Its faults change too little to fail a check.
    assert round(feeder.cableShare('line.l_3030_3035', state.devices), 2) == 0.76 and feeder.cableShare('line.l_3030_3035', state.devices, state.cable()) == 1.0
    assert not state.recloses('line.l_3030_3035') and model.NetworkState(feeder).recloses('line.cb_301') and model.UpgradeSet('r', [device('recloser', 'line.l_3030_3035')]).state(feeder).recloses('line.l_3030_3035')
    stopped = state.protection().settings('line.l_3030_3035', state.devices, False)
    assert (stopped['recloses'], stopped['shots'], stopped['fast'], stopped['intervals']) == (False, 1, 0, ()) and rules.settings('line.l_3030_3035', state.devices, False)['recloses']
    assert not any('is cable, so the protection rules would have' in w for w in second['warnings'])
    # With the tie closed and cb_202 open the 50T at l_2021_2022 sees 3,956 A at the transformer fuses below it, past the
    # 3,200 A it coordinates to, and suggests a sectionalizer. The recloser at l_2013_2019 sees fault current from its load
    # side, so it gets a second setting group for its reversed zone, bus2013's laterals, 5 A on d. The 50T then hangs below
    # the breaker at cb_301, set for feeder 3's own devices, whose delayed trip would come 115.16 s before the 50T melts at
    # 100 A, twice its link, where it should wait 0.35 s, the wait over fuses being rechecked with a tie closed, and too soon
    # after the recloser's group, so cb_301 gets a group too, at twice the 53.6 A it then carries, which keeps both waits.
    # The restorations keep their credit.
    assert second['warnings'][0] == ('With the tie from bus2026 to bus3001 closed and cb_202 open, as in the restoration that moves the most load through the tie from the bus3001 side, the '
        'breaker at cb_301 fails on its time margin over 2 devices below it, as its phase element trips 115.16 s too soon after the fuse at l_2021_2022 at 100 A, where it should wait '
        '0.35 s. A second setting group for that state is written below it in upgraded_circuit.dss, disabled, to use while the tie is closed. The fuse at l_2021_2022 fails '
        'on its coordination with the fuses below it, as it coordinates with a 6 A fuse below it only up to 3,200 A, and the largest fault at the fuses below it is 3,956 A. The '
        'recloser at l_2013_2019 sees fault current from its load side. A second setting group for that state is written below it in upgraded_circuit.dss, disabled, to '
        'use while the tie is closed. A fuse has one link for both states, so a sectionalizer in place of the fuse at l_2021_2022 would suit them both. The restorations through the '
        'tie keep their credit, since this study checks the protection and simulates no fault while the tie is closed.'), second['warnings']
    groups = {element: [(t['name'], isolator, s['phase']['pickup'], s['phase']['delayed']) for t, isolator, s in found] for element, found in second['groups'].items()}
    assert groups == {'line.l_2013_2019': [('tie_bus2026_bus3001', 'line.cb_202', 5.0, ('d', 1.0))], 'line.cb_301': [('tie_bus2026_bus3001', 'line.cb_202', 107.2, ('ext_inv', 2.49))]}, groups
    # The upgraded circuit file holds every line of the uploaded circuit unchanged and solves in OpenDSS. The breakers the model
    # assumes are Relays, the new reclosers and fuse carry the rules' settings, the sectionalizer is a switch with its count
    # in its comment, the undergrounded spans take their cable code by an edit after their definitions, the tie is a normally
    # open line with a SwtControl for the remote control of its switch, the generator is disabled, and each second group is a
    # disabled copy below its normal object. Each change is a comment and an object, 20 of them.
    path = workDir / model.UPGRADED_CIRCUIT_FILE
    dssConvert.treeToDss(state.circuitTree(False, second['groups']), str(path))
    dssConvert.treeToDss(tree, str(workDir / 'uploaded.dss'))
    written, uploaded = path.read_text().splitlines(), (workDir / 'uploaded.dss').read_text().splitlines()
    assert set(uploaded) <= set(written) and len(written) == len(uploaded) + 2 * 20
    opendss.runDssCommand('clear')
    for command in (f'redirect "{path}"', 'calcvoltagebases', 'solve'):
        opendss.runDssCommand(command, strict=True)
    assert opendss.dss.Solution.Converged()
    added = [line for line in written if line not in set(uploaded)]
    assert 'new object=relay.or_cb_301 monitoredobj=line.cb_301 monitoredterm=1 switchedobj=line.cb_301 switchedterm=1 type=current phasecurve=ext_inv phasetrip=83.3 tdphase=2.56 phaseinst=0 groundcurve=ext_inv groundtrip=100 tdground=2.32 groundinst=0 shots=4 recloseintervals=(0.4,15,30) breakertime=0.05' in added
    assert 'new object=fuse.or_l_2021_2022 monitoredobj=line.l_2021_2022 monitoredterm=1 switchedobj=line.l_2021_2022 switchedterm=1 fusecurve=tlink ratedcurrent=50' in added
    assert ('new object=recloser.or_l_2013_2019 monitoredobj=line.l_2013_2019 monitoredterm=1 switchedobj=line.l_2013_2019 switchedterm=1 phasetrip=100 numfast=2 phasefast=a tdphfast=1 '
        'phasedelayed=ext_inv tdphdelayed=2.25 groundtrip=100 groundfast=a tdgrfast=1 grounddelayed=ext_inv tdgrdelayed=2.25 shots=4 recloseintervals=(2,2,2)') in added
    assert added[added.index('new object=swtcontrol.or_l_3080_3082 switchedobj=line.l_3080_3082 switchedterm=1 action=close lock=yes') - 1].startswith(
        '! A new sectionalizer, written as a switch since OpenDSS has no sectionalizer. Counts 3 trips of the breaker at cb_301')
    assert sum(line.startswith('edit object=line.') and line.endswith(' linecode=ug_3p_type2') for line in added) == 6 and not any('l_1006_1007' in line for line in added)
    stoppedLine = next(line for line in added if line.startswith('new object=recloser.or_l_3030_3035 '))
    assert stoppedLine.endswith(' shots=1') and ' numfast=0 ' in stoppedLine and 'recloseintervals' not in stoppedLine and 'phasefast' not in stoppedLine
    assert 'new object=line.tie_bus2026_bus3001 bus1=bus2026.1.2.3 bus2=bus3001.1.2.3 phases=3 length=1596.0 units=ft linecode=oh_3p_type1 enabled=false' in added
    assert added[added.index('new object=line.tie_bus2026_bus3001 bus1=bus2026.1.2.3 bus2=bus3001.1.2.3 phases=3 length=1596.0 units=ft linecode=oh_3p_type1 enabled=false') - 1] == (
        '! A new tie from bus2026 to bus3001, normally open, closed in a restoration by remote control.')
    swtcontrol = 'new object=swtcontrol.or_tie_bus2026_bus3001 switchedobj=line.tie_bus2026_bus3001 switchedterm=1 action=open lock=yes'
    assert added[added.index(swtcontrol) - 1] == '! Remote control of the switch of the new tie from bus2026 to bus3001, which is normally open.'
    assert any(line.startswith('new object=generator.') and line.endswith(' enabled=false') for line in added) and 'new object=swtcontrol.or_cb_203 switchedobj=line.cb_203 switchedterm=1 action=close lock=yes' in added
    normal = added.index(next(line for line in added if line.startswith('new object=relay.or_cb_301 ')))
    assert added[normal + 1].startswith('! The second setting group of the breaker at cb_301, for while the tie from bus2026 to bus3001 is closed and cb_202 open. Use it in place of the one above')
    assert added[normal + 2].startswith('new object=relay.or_cb_301_tie_bus2026_bus3001 ') and 'phasetrip=107.2 tdphase=2.49' in added[normal + 2] and added[normal + 2].endswith(' enabled=false')
    opendss.dss.Circuit.SetActiveElement('relay.or_cb_301_tie_bus2026_bus3001')
    assert not opendss.dss.CktElement.Enabled()
    # A manual tie from bus2026 into feeder 1 would put the section below cb_202 on the breaker assumed at cb_101, 34.2 A at
    # the peak 5 years out with the section counted twice for cold-load pickup, more than 80% of its 8.9 A phase pickup. The
    # model sets that breaker, so the restoration goes ahead, in 120 minutes in an outage on l_2011_2012, and the second study
    # gives cb_101 a second setting group for the tie's state at 42.7 A, the 34.2 A over 0.8, with its ground pickup at the
    # 100 A floor, above twice the 6.3 A of leftover current, and a warning.
    toFeeder1 = tieTo('bus1001')
    alone = model.UpgradeSet('tie', [toFeeder1])
    aloneState = alone.state(feeder)
    assert aloneState.receivingFailure('bus1001', 'line.cb_202', False, True) is None and all(engine.status(outage, aloneState).minutes[l] == 120 for l in feeder.loadsBelowElement('line.cb_202'))
    cold, leftover = study.transferred('line.cb_101', 'line.cb_202', model.COLD_LOAD_FACTOR), study.transferred('line.cb_101', 'line.cb_202', model.COLD_LOAD_FACTOR, residual=True)
    assert (round(cold, 1), round(leftover, 1)) == (34.2, 6.3) and cold > model.RECEIVING_PICKUP_SHARE * rules.settings('line.cb_101', feeder.devices, False)['phase']['pickup']
    feeder1 = model.secondFaultStudy(feeder, alone, engine, model.OutageSet([outage]), False, False, workDir)
    assert [(t['name'], isolator, s['phase']['pickup'], s['ground']['pickup']) for t, isolator, s in feeder1['groups']['line.cb_101']] == [('tie_bus2026_bus1001', 'line.cb_202', 42.7, 100.0)]
    assert feeder1['warnings'] == ['With the tie from bus2026 to bus1001 closed and cb_202 open, as in the restoration that moves the most load through the tie from the bus1001 side, the '
        'breaker at cb_101 fails on its phase pickup against the load a restoration moves onto it, as with the 37 loads below cb_202 picked up through the tie it would carry 34.2 A at '
        'the peak 5 years out, the section counted 2 times for cold-load pickup since the restoration comes more than 30 minutes after the outage starts, more than 80% of its 8.9 A '
        'phase pickup. A second setting group for that state is written below it in upgraded_circuit.dss, disabled, to use while the tie is closed. The restorations through the '
        'tie keep their credit, since this study checks the protection and simulates no fault while the tie is closed.'], feeder1['warnings']
    # One of the circuit's own devices refuses a restoration, by its phase pickup or by its ground pickup. A Recloser of the
    # circuit's own at cb_101 with a 40 A phase trip would carry the 34.2 A, more than 80% of it, whenever the restoration
    # comes more than 30 minutes after the outage starts, by a manual tie at 120 minutes or by a remote-controlled tie at 62,
    # once a crew has opened its isolating switch cb_202. With both remote controlled the section comes back in 4 minutes at
    # its normal load, 19.3 A, and its leftover current, 3.2 A, is more than half of the recloser's 5 A ground trip.
    own = model.Feeder(tree + [{'!CMD': 'new', 'object': 'recloser.r101', 'monitoredobj': 'line.cb_101', 'monitoredterm': '1', 'phasetrip': '40', 'groundtrip': '5', 'groundfast': 'a', 'grounddelayed': 'd'}])
    ownEngine = model.PowerFlowExtent(own, workDir, 60.0)
    ownEngine.checkCircuit()
    own.protection = model.ProtectionRules(own, ownEngine.faultStudy(0.025))
    ownTie = model.TieSwitch('tie', 'tie', None, 100, 25000, 40, 0, own, 'a tie', buses=('bus2026', 'bus1001'), lengthFt=1596.0)
    ownRemote = model.TieRemoteControl('tie', 'automation', None, 15000, 0, 15, 0, own, 'remote control', tieKey=ownTie.tieKey(), buses=ownTie.vertices, minutes=2.0)
    refusals = {}
    for name, parts in (('manual', [ownTie]), ('remote tie', [ownTie, ownRemote]), ('both remote', [ownTie, ownRemote, model.Automation('a', 'automation', 'line.cb_202', 15000, 0, 15, 0, own, minutes=2.0)])):
        ownStatus = ownEngine.status(outage, model.UpgradeSet(name, parts).state(own))
        refusals[name] = ({ownStatus.minutes[l] for l in own.loadsBelowElement('line.cb_202')}, [note for note in ownStatus.notes if note.startswith('Tie tie_bus2026_bus1001 cannot pick up')])
    assert own.assumedBreakers == ['line.cb_201', 'line.cb_301'] and own.protection.origin('line.cb_101', 'recloser') == 'own'
    assert refusals['manual'] == refusals['remote tie'] == ({240.0}, ['Tie tie_bus2026_bus1001 cannot pick up the 37 loads below cb_202, since the recloser at cb_101 would then carry 34.2 A '
        'at the peak 5 years out, the section counted 2 times for cold-load pickup since the restoration comes more than 30 minutes after the outage starts, more than 80% of its 40 A '
        'phase pickup.']), refusals
    assert refusals['both remote'] == ({240.0}, ['Tie tie_bus2026_bus1001 cannot pick up the 37 loads below cb_202, since the recloser at cb_101 would then see 3.2 A of leftover current, its '
        'phases\' currents added together, at the peak 5 years out, more than 50% of its 5 A ground pickup.']), refusals
    # On the ground side a cold pickup is checked at the larger of the leftover current with the section counted once and
    # counted twice (FaultStudy.leftover), since the section's unbalance can offset the device's own. cb_301's 11.2 A with the
    # section below cb_202 make 8.5 A counted once and 6.2 A counted twice, so 8.5 A is checked. A Relay of the circuit's own
    # at cb_301 with the phase element the model writes for the default run's tie state and a ground pickup of 15 A refuses
    # the manual tie from bus2026, whose restoration at 120 minutes is cold, by the 8.5 A, more than half of 15 A, where the
    # 6.2 A of the section counted twice alone would pass. A restoration that is not cold reads the leftover counted once.
    assert round(study.leftover('line.cb_301', 'line.cb_202', model.COLD_LOAD_FACTOR), 1) == 8.5 and study.leftover('line.cb_301', 'line.cb_202') == study.transferred('line.cb_301', 'line.cb_202', residual=True)
    low = model.Feeder(tree + [{'!CMD': 'new', 'object': 'relay.r_cb_301', 'monitoredobj': 'line.cb_301', 'monitoredterm': '1', 'switchedobj': 'line.cb_301', 'switchedterm': '1', 'type': 'current',
        'phasecurve': 'ext_inv', 'phasetrip': '107.2', 'tdphase': '2.31', 'phaseinst': '0', 'groundcurve': 'ext_inv', 'groundtrip': '15', 'tdground': '2.34', 'groundinst': '0', 'shots': '4',
        'recloseintervals': '(0.4,15,30)'}])
    lowEngine = model.PowerFlowExtent(low, workDir, 60.0)
    lowEngine.checkCircuit()
    low.protection = model.ProtectionRules(low, lowEngine.faultStudy(0.025))
    lowState = model.UpgradeSet('manual', [model.TieSwitch('tie', 'tie', None, 100, 25000, 40, 0, low, 'a tie', buses=('bus2026', 'bus3001'), lengthFt=1596.0)]).state(low)
    lowStatus = lowEngine.status(outage, lowState)
    assert low.protection.origin('line.cb_301', 'breaker') == 'own' and {lowStatus.minutes[l] for l in low.loadsBelowElement('line.cb_202')} == {240.0}
    assert [note for note in lowStatus.notes if note.startswith('Tie tie_bus2026_bus3001 cannot pick up')] == ['Tie tie_bus2026_bus3001 cannot pick up the 37 loads below cb_202, since the '
        'breaker at cb_301 would then see 8.5 A of leftover current, its phases\' currents added together, at the peak 5 years out, the larger of the section counted once and counted '
        '2 times for cold-load pickup since the restoration comes more than 30 minutes after the outage starts, more than 50% of its 15 A ground pickup.'], lowStatus.notes
    assert lowState.receivingFailure('bus3001', 'line.cb_202', False, False)[1:3] == lowState.receivingFailure('bus3001', 'line.cb_202', False, True)[1:3] == ('ground', low.protection.study.leftover('line.cb_301', 'line.cb_202'))
    # A tie used both ways is studied in the heaviest state of each direction, each with its own solve, warning and second
    # setting groups. The tie from bus2026 to bus3076 picks up the section below cb_202 from feeder 3 in an outage on
    # l_2011_2012, which cb_301 carries within 80% of its pickup, and the section below cb_302 from feeder 2 in an outage on
    # l_3068_3075, which would put 66.1 A on the breaker assumed at cb_201, more than 80% of its 35.5 A, so it gets a group
    # at 82.6 A for that state alone.
    bothWays = model.UpgradeSet('both ways', [model.TieSwitch('tie', 'tie', None, 100, 25000, 40, 0, feeder, 'a tie', buses=('bus2026', 'bus3076'), lengthFt=4318.0)])
    twoWays = model.secondFaultStudy(feeder, bothWays, engine, model.OutageSet([outage, model.Outage('f3', 'line.l_3068_3075', 240, 'vegetation', 1.0, 'test')]), False, False, workDir)
    assert 'the tie from bus2026 to bus3076 closed with cb_302 open and the tie from bus2026 to bus3076 closed with cb_202 open.' in twoWays['methods'][0]
    assert [(element, t['name'], isolator, s['phase']['pickup']) for element, found in twoWays['groups'].items() for t, isolator, s in found] == [('line.cb_201', 'tie_bus2026_bus3076', 'line.cb_302', 82.6)]
    assert len(twoWays['warnings']) == 1 and twoWays['warnings'][0].startswith('With the tie from bus2026 to bus3076 closed and cb_302 open, as in the restoration that moves the most load '
        'through the tie from the bus2026 side, the breaker at cb_201 fails on its phase pickup against the load a restoration moves onto it, as with the 74 loads below cb_302 picked up '
        'through the tie it would carry 66.1 A at the peak 5 years out')
    assert {'second_study_tie_bus2026_bus3076_cb_202.dss', 'second_study_tie_bus2026_bus3076_cb_302.dss'} <= {path.name for path in Path(workDir).iterdir()}
    # A recloser the model places on one or two phases is a cutout-mounted one, which holds one set of settings, so it gets a
    # warning alone and no second setting group. A recloser at l_2021_2022 interrupts the 3,268 A at its site in the normal
    # state and not the 4,084 A there with the tie from bus2026 to bus3001 closed and cb_202 open, past its 4,000 A, while
    # cb_301, over it in that state, gets its group.
    assert rules.holdsGroups('line.cb_301', 'breaker') and rules.holdsGroups('line.l_2013_2019', 'recloser') and not rules.holdsGroups('line.l_2021_2022', 'recloser')
    cutout = model.secondFaultStudy(feeder, model.UpgradeSet('cutout', [tieTo('bus3001'), device('recloser', 'line.l_2021_2022')]), engine, model.OutageSet([outage]), False, False, workDir)
    assert list(cutout['groups']) == ['line.cb_301'] and len(cutout['warnings']) == 1, cutout
    assert cutout['warnings'][0].endswith('The recloser at l_2021_2022 fails on its interrupting rating, as the largest fault at its site, 4,084 A, is more than the 4,000 A it interrupts. It '
        'is a cutout-mounted recloser, which holds one set of settings, so it gets no second setting group. The restorations through the tie keep their credit, since this study '
        'checks the protection and simulates no fault while the tie is closed.'), cutout['warnings']
    # A fuse at l_1002_1004, a 65T, raises cb_101's pickup to twice its link, 130 A, which changes no restoration, since the
    # model's breakers never refuse one, so the search's shortcut leaves the outage on feeder 2 as it was, as simulating every
    # outage does.
    fuse = device('fuse', 'line.l_1002_1004')
    fused = model.UpgradeSet('fused', [toFeeder1, fuse]).state(feeder)
    assert fused.receivingFailure('bus1001', 'line.cb_202', False, True) is None and all(engine.status(outage, fused).minutes[l] == 120 for l in feeder.loadsBelowElement('line.cb_202'))
    customers = model.Customers(feeder, None)
    costs = model.buildCosts(model.readInputs(model.defaultInputs()), customers, feeder)
    totals = []
    for kind in (model.Evaluator, _FullEvaluator):
        evaluator = kind(feeder, customers, [outage], engine, costs)
        base = evaluator.evaluate(model.UpgradeSet('base', [toFeeder1]), details=True)
        trial = model.UpgradeSet('trial', [toFeeder1, fuse], base=base, changed=[fuse])
        totals.append(evaluator.evaluate(trial).totals)
        if kind is model.Evaluator:
            assert 0 not in evaluator.pathIn['line.l_1002_1004'] and evaluator.affectedGroups([fuse], fused, base) == set()
    assert totals[0] == totals[1] and totals[0]['customer_minutes'] < evaluator.existingResult().totals['customer_minutes']
    def studied(extra):
        # iowa240 with these objects of the circuit's own, with its fault study and an engine on it.
        changed = model.Feeder(tree + extra)
        changedEngine = model.PowerFlowExtent(changed, workDir, 60.0)
        changedEngine.checkCircuit()
        changed.protection = model.ProtectionRules(changed, changedEngine.faultStudy(0.025))
        return changed, changedEngine
    # The second study's load check covers the circuit's own breakers and reclosers too, on the upgraded circuit. A Relay of
    # the circuit's own at cb_301 with a phase pickup of 107.2 A carries 65.6 A on the search's study when the section below
    # cb_202 comes back cold, at 120 minutes, through a tie by crew from bus2034 in an outage on l_2003_2004, within the 85.8 A
    # that are 80% of it, and 65.3 A on the second study with the backbones of zones cb_201 and cb_301, 57 spans, on cable,
    # so no warning names it. With a ground pickup of 16.97 A its leftover current, the larger of the section counted once
    # and counted twice, is 8.478 A on the search's study, within the 8.485 A that are half of that pickup, so the
    # restoration goes ahead, and 8.494 A with the cable, so the second study names the relay in a warning, with no second
    # setting group, since the model never changes its settings, and the restoration keeps its credit.
    trunk = model.Outage('trunk', 'line.l_2003_2004', 240, 'vegetation', 1.0, 'test')
    cabledWarnings = {}
    for groundTrip in ('100', '16.97'):
        relayed, relayedEngine = studied([{'!CMD': 'new', 'object': 'relay.r_cb_301', 'monitoredobj': 'line.cb_301', 'monitoredterm': '1', 'switchedobj': 'line.cb_301', 'switchedterm': '1',
            'type': 'current', 'phasecurve': 'ext_inv', 'phasetrip': '107.2', 'tdphase': '2.31', 'phaseinst': '0', 'groundcurve': 'ext_inv', 'groundtrip': groundTrip, 'tdground': '2.34',
            'groundinst': '0', 'shots': '4', 'recloseintervals': '(0.4,15,30)'}])
        backbones = [s for head in ('line.l_2003_2004', 'line.l_3038_3039') for s in relayed.topology().lineWorkUnit(head)['spans'] if relayed.componentType(s) == 'overhead_line']
        cabled = model.UpgradeSet('cabled', [model.TieSwitch('tie', 'tie', None, 100, 25000, 40, 0, relayed, 'a tie', buses=('bus2034', 'bus3001'), lengthFt=2386.0),
            model.ProtectiveDevice('d', 'fuse', 'line.l_2021_2022', 30000, 0, 30, 0, relayed, 'fuse'), model.LineWork('u', 'underground', backbones, 100, 0, 40, 0, relayed)])
        cabledState = cabled.state(relayed)
        assert len(backbones) == 57 and relayed.protection.origin('line.cb_301', 'breaker') == 'own' and cabledState.receivingFailure('bus3001', 'line.cb_202', False, True) is None
        assert {relayedEngine.status(trunk, cabledState).minutes[l] for l in relayed.loadsBelowElement('line.cb_202')} == {120.0}
        again = model.PowerFlowExtent(relayed.studyCopy(cabledState.changedTree(), set(cabledState.undergrounded())), workDir).faultStudy(0.025, 'second_study_check')
        assert [round(s.transferred('line.cb_301', 'line.cb_202', model.COLD_LOAD_FACTOR), 1) for s in (relayed.protection.study, again)] == [65.6, 65.3]
        assert [round(s.leftover('line.cb_301', 'line.cb_202', model.COLD_LOAD_FACTOR), 3) for s in (relayed.protection.study, again)] == [8.478, 8.494]
        cabledSecond = model.secondFaultStudy(relayed, cabled, relayedEngine, model.OutageSet([trunk]), False, False, workDir)
        assert cabledSecond['groups'] == {} and len(cabledSecond['warnings']) == 1, cabledSecond
        assert 'whether the load the restorations move would trip a breaker or recloser beyond the tie, the circuit\'s own included,' in cabledSecond['methods'][0]
        cabledWarnings[groundTrip] = cabledSecond['warnings'][0]
    assert 'cb_301' not in cabledWarnings['100'] and cabledWarnings['16.97'] == ('With the tie from bus2034 to bus3001 closed and cb_202 open, as in the restoration that moves the most '
        'load through the tie from the bus3001 side, the breaker at cb_301 fails on its ground pickup against the leftover current a restoration moves onto it and its time margin over '
        '1 device below it, as with the 37 loads below cb_202 picked up through the tie it would see 8.5 A of leftover current, its phases\' currents added together, at the peak 5 years '
        'out, the larger of the section counted once and counted 2 times for cold-load pickup since the restoration comes more than 30 minutes after the outage starts, more than 50% of '
        'its 16.97 A ground pickup. It is one of the circuit\'s own, whose settings the model never changes, so it gets no second setting group. The fuse at l_2021_2022 fails on its '
        'coordination with the fuses below it, as it coordinates with a 6 A fuse below it only up to 3,200 A, and the largest fault at the fuses below it is 3,237 A. A fuse has one link '
        'for both states, so a sectionalizer in place of the fuse at l_2021_2022 would suit them both. The restorations through the tie keep their credit, since this study checks the '
        'protection and simulates no fault while the tie is closed.'), cabledWarnings
    # A recloser the model sets on one or two phases is a cutout-mounted one, which holds one set of settings, so it refuses a
    # tie restoration whose load it cannot carry, as the circuit's own devices do. A normally open single-phase line of the
    # circuit's own from bus3122 to bus2048, both on phase 2 alone, would bring the 12 loads below a recloser at l_3118_3119
    # back at 120 minutes in a 300-minute outage on l_3076_3077, through feeder 2's lateral below l_2044_2045. A recloser
    # there, with its 5.3 A phase pickup, would then carry 15.6 A, the section counted twice, so it refuses the restoration,
    # the 12 loads stay out the 300 minutes, a note says why and the run's warning names the recloser. A fuse below it, a
    # 40T at l_2045_2047, takes its phase pickup to twice the link, 80 A, which carries the load, so the loads come back. In
    # the upgraded circuit no restoration closes the tie, so the second study leaves it unstudied.
    lateralTied, lateralEngine = studied([{'!CMD': 'new', 'object': 'line.tie_3122_2048', 'bus1': 'bus3122.2', 'bus2': 'bus2048.2', 'phases': '1', 'length': '500', 'units': 'ft',
        'linecode': 'ug_1p_type2', 'enabled': 'false'}])
    lateralOutage = model.Outage('1', 'line.l_3076_3077', 300, 'equipment', 1.0, model.HistoryRecord.name, start=pd.Timestamp('2025-06-10 08:00'))
    lateral = lateralTied.loadsBelowElement('line.l_3118_3119')
    reclosers = [model.ProtectiveDevice('d', 'recloser', element, 30000, 0, 30, 0, lateralTied, 'recloser') for element in ('line.l_3118_3119', 'line.l_2044_2045')]
    belowFuse = model.ProtectiveDevice('d', 'fuse', 'line.l_2045_2047', 30000, 0, 30, 0, lateralTied, 'fuse')
    lateralStatus = {name: lateralEngine.status(lateralOutage, model.UpgradeSet(name, parts).state(lateralTied)) for name, parts in (('alone', reclosers[:1]), ('both', reclosers),
        ('fused', reclosers + [belowFuse]))}
    assert [lateralTied.elements[e]['phases'] for e in ('line.tie_3122_2048', 'line.l_3118_3119', 'line.l_2044_2045')] == [1, 1, 1] and len(lateral) == 12
    assert {name: {status.minutes[l] for l in lateral} for name, status in lateralStatus.items()} == {'alone': {120.0}, 'both': {300.0}, 'fused': {120.0}}
    bothState = model.UpgradeSet('both', reclosers).state(lateralTied)
    bothSettings, fusedState = bothState.protection().settings('line.l_2044_2045', bothState.devices, False), model.UpgradeSet('fused', reclosers + [belowFuse]).state(lateralTied)
    assert (bothSettings['phase']['pickup'], fusedState.protection().settings('line.l_2044_2045', fusedState.devices, False)['phase']['pickup']) == (5.3, 80.0)
    assert not bothState.protection().holdsGroups('line.l_2044_2045', 'recloser') and bothState.protection().refuses('line.l_2044_2045', 'recloser')
    assert [n for n in lateralStatus['both'].notes if 'cannot pick up' in n] == ['Tie tie_3122_2048 cannot pick up the 12 loads below l_3118_3119, since the recloser at l_2044_2045 would '
        'then carry 15.6 A at the peak 5 years out, the section counted 2 times for cold-load pickup since the restoration comes more than 30 minutes after the outage starts, more than 80% '
        'of its 5.3 A phase pickup. It is a cutout-mounted recloser, which holds one set of settings.'], lateralStatus['both'].notes
    assert model.refusalWarnings(lateralTied, lateralEngine.refusals) == ['The recloser at l_2044_2045, a cutout-mounted one on one phase, refused restorations through 1 tie the run tried '
        '(tie_3122_2048), since at worst it would then carry 15.6 A at the peak 5 years out, the section counted 2 times for cold-load pickup since the restoration comes more than 30 '
        'minutes after the outage starts, more than 80% of its 5.3 A phase pickup. It holds one set of settings, so it gets no second setting group for a tie\'s state, and the run left '
        'those restorations out.'], lateralEngine.refusals
    lateralSecond = model.secondFaultStudy(lateralTied, model.UpgradeSet('both', reclosers), lateralEngine, model.OutageSet([lateralOutage]), False, False, workDir)
    assert lateralSecond['groups'] == {} and lateralSecond['warnings'] == [] and lateralSecond['methods'][0].endswith(' No restoration closes the circuit\'s own tie tie_3122_2048 from '
        'bus3122 to bus2048, so it is not studied.'), lateralSecond
    # The second study also solves the state of each tie of the circuit's own that a restoration closes, in a run that
    # proposes nothing too, the second study then solving the circuit as uploaded. With the tie from bus2026 to bus3076 as a
    # normally open line of the circuit's own, its restoration of the 74 loads below cb_302 at 120 minutes in an outage on
    # l_3068_3075 would put 66.1 A on the breaker assumed at cb_201, more than 80% of its 35.5 A phase pickup, so the breaker
    # gets a second setting group at 82.6 A for that state, written into the upgraded circuit file, with a warning, as the
    # same tie as an upgrade gets. A tie of the circuit's own that no restoration closes is not studied.
    ownTied, ownTiedEngine = studied([{'!CMD': 'new', 'object': 'line.tie_2026_3076', 'bus1': 'bus2026.1.2.3', 'bus2': 'bus3076.1.2.3', 'phases': '3', 'length': '4318', 'units': 'ft',
        'linecode': 'oh_3p_type1', 'enabled': 'false'}])
    nothing = model.UpgradeSet('Existing circuit', origin='existing circuit')
    ownTiedSecond = model.secondFaultStudy(ownTied, nothing, ownTiedEngine, model.OutageSet([model.Outage('f3', 'line.l_3068_3075', 240, 'vegetation', 1.0, 'test')]), False, False, workDir)
    assert ownTiedSecond['methods'][0].startswith('The second fault study solves the circuit as uploaded, since nothing is proposed, as upgraded_circuit.dss holds it, and once more for each '
        'of its ties in each direction its restorations use it') and 'the circuit\'s own tie tie_2026_3076 from bus2026 to bus3076 closed with cb_302 open.' in ownTiedSecond['methods'][0]
    assert [(element, t['name'], isolator, s['phase']['pickup']) for element, found in ownTiedSecond['groups'].items() for t, isolator, s in found] == [('line.cb_201', 'tie_2026_3076', 'line.cb_302', 82.6)]
    assert ownTiedSecond['warnings'] == ['With the circuit\'s own tie tie_2026_3076 from bus2026 to bus3076 closed and cb_302 open, as in the restoration that moves the most load through the '
        'tie from the bus2026 side, the breaker at cb_201 fails on its phase pickup against the load a restoration moves onto it, as with the 74 loads below cb_302 picked up through the tie '
        'it would carry 66.1 A at the peak 5 years out, the section counted 2 times for cold-load pickup since the restoration comes more than 30 minutes after the outage starts, more than '
        '80% of its 35.5 A phase pickup. A second setting group for that state is written below it in upgraded_circuit.dss, disabled, to use while the tie is closed. The restorations '
        'through the tie keep their credit, since this study checks the protection and simulates no fault while the tie is closed.'], ownTiedSecond['warnings']
    ownTiedPath = workDir / 'own_tie.dss'
    dssConvert.treeToDss(nothing.state(ownTied).circuitTree(False, ownTiedSecond['groups']), str(ownTiedPath))
    ownTiedLines = ownTiedPath.read_text().splitlines()
    grouped = next(n for n, line in enumerate(ownTiedLines) if line.startswith('new object=relay.or_cb_201_tie_2026_3076 '))
    assert ownTiedLines[grouped - 1].startswith('! The second setting group of the breaker at cb_201, for while the circuit\'s own tie tie_2026_3076 from bus2026 to bus3076 is closed and '
        'cb_302 open.') and ' phasetrip=82.6 ' in ownTiedLines[grouped] and ownTiedLines[grouped].endswith(' enabled=false')
    unused = model.secondFaultStudy(ownTied, nothing, ownTiedEngine, model.OutageSet([model.Outage('f1', 'line.l_1002_1004', 240, 'vegetation', 1.0, 'test')]), False, False, workDir)
    assert unused['groups'] == {} and unused['warnings'] == [] and unused['methods'] == ['The second fault study solves the circuit as uploaded, since nothing is proposed, as '
        'upgraded_circuit.dss holds it. It checks each device with the settings the search gave it, its interrupting duty and reach. It changes no outage cost. No restoration closes the '
        'circuit\'s own tie tie_2026_3076 from bus2026 to bus3076, so it is not studied.'], unused


def _testWrittenCircuits(workDir):
    ''' The circuits the model writes. A new tie takes the most used line code defined with three phases, among the overhead
	lines and else among all lines, whatever the codes' names, and a circuit none of whose lines uses one cannot have a new
	tie. An object written over two lines, its second a continuation line that omf's import keeps apart, stays whole where
	the model adds objects, in the fault studies' circuit with a new tie (NetworkState.changedTree), in the upgraded circuit
	file (NetworkState.circuitTree) and in a tie check's circuit (PowerFlowExtent.solve). '''
    # IEEE 13 as omf bundles it, whose only line code with a 3 in its name is the two-phase mtx603 on 2 lines, gives a new tie
    # the three-phase mtx601 on 4. iowa240 gives oh_3p_type1 (62 overhead lines), a line code with no nphases being
    # three-phase as in OpenDSS, and with no three-phase overhead line code ug_3p_type2, its most used three-phase cable code
    # (33 spans). With no three-phase line code at all a new tie is an error.
    ieee13 = model.Feeder(dssConvert.dssToTree(str(Path(omf.omfDir, 'solvers', 'opendss', 'ieee13.clean.dss'))))
    assert (ieee13.linecodePhases['mtx601'], ieee13.linecodePhases['mtx603']) == (3, 2) and model.NetworkState(ieee13).defaultLinecode() == 'mtx601'
    tree = dssConvert.omdToTree(str(Path(omf.omfDir, 'static', 'publicFeeders', model.DEFAULT_FEEDER + '.omd')))
    codes = sorted(str(ob['object']).lower().split('.', 1)[1] for ob in tree if str(ob.get('object', '')).lower().startswith('linecode.'))
    def phased(changes):
        return model.Feeder(_edited(tree, {f'linecode.{code}': {'nphases': value} for code, value in changes.items()}))
    assert model.NetworkState(model.Feeder(tree)).defaultLinecode() == 'oh_3p_type1' and model.NetworkState(phased({'oh_3p_type1': None})).defaultLinecode() == 'oh_3p_type1'
    assert model.NetworkState(phased({'oh_3p_type1': '2', 'oh_3p_type5': '2'})).defaultLinecode() == 'ug_3p_type2'
    unphased = phased(dict.fromkeys(codes, '2'))
    newTie = model.TieSwitch('tie', 'tie', None, 100, 25000, 40, 0, unphased, 'a tie', buses=('bus2026', 'bus3001'), lengthFt=1596.0)
    _raises('The model cannot write the new tie from bus2026 to bus3001, a three-phase line, since no line of the circuit uses a line code defined with three phases (nphases=3, or no '
        'nphases) for the tie to take. Give the circuit\'s three-phase lines a three-phase line code in the circuit editor.', model.UpgradeSet('t', [newTie]).state(unphased).changedTree)
    # cap_301, the circuit's last object, and cb_303, its last line, each written over two lines with an indented "~", whose
    # line omf's import keeps as an entry of its own. The model's objects go after the continuation lines, so each object
    # keeps its second line, and OpenDSS solves the upgraded circuit file with cap_301 at its 13.8 kV and 50 kvar and the
    # generator at the kV of its load.
    def twoLines(objects, name):
        split = []
        for ob in objects:
            if ob.get('!CMD') == 'new' and str(ob.get('object', '')).lower() == name:
                split += [{k: v for k, v in ob.items() if k in ('!CMD', 'object', 'bus1', 'bus2', 'phases')}, {'!CMD': '~', **{k: v for k, v in ob.items() if k not in ('!CMD', 'object',
                    'bus1', 'bus2', 'phases')}}]
            else:
                split.append(ob)
        return split
    split = twoLines(twoLines(copy.deepcopy(tree), 'capacitor.cap_301'), 'line.cb_303')
    def places(objects):
        return {name: next(i for i, ob in enumerate(objects) if ob.get('!CMD') == 'new' and str(ob.get('object', '')).lower() == name) for name in ('capacitor.cap_301', 'line.cb_303')}
    continued = {name: split[i + 1] for name, i in places(split).items()}
    def whole(objects):
        # Whether each of the two objects has its continuation line right after it, and where each is.
        at = places(objects)
        return all(objects[i + 1] == continued[name] for name, i in at.items()), at
    feeder = model.Feeder(split)
    last = max(i for i, ob in enumerate(split) if ob.get('!CMD') == 'new')
    assert split[last]['object'] == 'capacitor.cap_301' and split[last + 1] == {'!CMD': '~', 'kv': '13.80000', 'kvar': '[50]', 'enabled': 'true'} and feeder.elements['line.cb_303']['switch']
    (workDir / 'twolines').mkdir()
    engine = model.PowerFlowExtent(feeder, workDir / 'twolines', 60.0)
    assert engine.checkCircuit()['iterations'] == 2
    feeder.protection = model.ProtectionRules(feeder, engine.faultStudy(0.025))
    tie = model.TieSwitch('tie', 'tie', None, 100, 25000, 40, 0, feeder, 'a tie', buses=('bus2026', 'bus3001'), lengthFt=1596.0)
    state = model.UpgradeSet('p', [tie, model.ProtectiveDevice('d', 'recloser', 'line.l_3030_3035', 30000, 0, 30, 0, feeder, 'a recloser'), model.BackupDER('g', 'generator', 'load_2058', 1000, 0, 20, 0,
        feeder, kw=10.0, fuelGal=50.0)]).state(feeder)
    changed = state.changedTree()
    kept, at = whole(changed)
    assert kept and changed[at['capacitor.cap_301'] + 2] == model._dssComment('A new tie from bus2026 to bus3001, normally open, closed in a restoration by a crew.')
    written = state.circuitTree(False)
    kept, at = whole(written)
    assert kept and written[at['capacitor.cap_301'] + 2] == changed[at['capacitor.cap_301'] + 2]
    path = workDir / 'twolines' / model.UPGRADED_CIRCUIT_FILE
    dssConvert.treeToDss(written, str(path))
    opendss.runDssCommand('clear')
    for command in (f'redirect "{path}"', 'calcvoltagebases', 'solve'):
        opendss.runDssCommand(command, strict=True)
    def value(prop):
        opendss.runDssCommand(f'? {prop}', strict=True)
        return opendss.dss.Text.Result().strip()
    generator = next(str(ob['object']) for ob in written if str(ob.get('object', '')).startswith('generator.'))
    solved = (value('capacitor.cap_301.kv'), value('capacitor.cap_301.kvar'), value(f'{generator}.kv'))
    assert opendss.dss.Solution.Converged() and solved == ('13.8', '[ 50]', '0.208'), solved
    # A tie check of the new tie, in an outage on l_2011_2012, puts the tie after cb_303 and its continuation line.
    engine.status(model.Outage('up', 'line.l_2011_2012', 240, 'vegetation', 1.0, 'test'), model.UpgradeSet('t', [tie]).state(feeder))
    checked = (workDir / 'twolines' / model.TIE_CHECK_DIR / 'tiecheck_0.dss').read_text().splitlines()
    at = next(i for i, line in enumerate(checked) if line.startswith('new object=line.cb_303 '))
    assert engine.runs >= 1 and checked[at + 1].startswith('~ ') and 'switch=true' in checked[at + 1] and checked[at + 2].startswith('new object=line.tie_bus2026_bus3001 '), checked[at:at + 3]


def _testCustomers(feeder, workDir):
    ''' input_customers.csv and the classes from phases. A run without a customer file gives every load the class its phases give,
	and the bundled file's one row gives load_2029 its own value of lost load. A file's rows override a load's class and give
	it costs of its own, a row with a load name alone changes nothing (with a warning), a load with an average kW of 0 is
	named in a warning, a class given with both costs is not used (with a warning), and every way a row can be wrong is an
	error. The class log reads back as input_customers.csv. Returns the tests' customers, every load of the class its phases give
	with the civic lateral's four loads the loads with a generator (TEST_CIVIC). '''
    # With no customer file every load is one customer, its class from its phases.
    warnings = []
    byPhases = model.Customers(feeder, None, warnings)
    # iowa240's two loads with no kW (load_2028, load_3139) are named in a warning, priced at $0 with no generator option. The
    # warning names the customer file when the run has one.
    zeroKw = '2 load(s) have an average kW of 0 and no cost_per_interruption in iowa-240-water-well-customer.csv, so their interruptions are priced at $0 and no generator option is made for them: load_2028, load_3139.'
    assert warnings == [zeroKw.replace(' in iowa-240-water-well-customer.csv', '')] and byPhases.total == len(feeder.loads) == 194 and byPhases.count('load_1003') == 1 and byPhases.withGenerators() == [] and not byPhases.hasGenerator('load_3132'), warnings
    assert all(r['class'] == ('other_business' if feeder.loads[l]['phases'] == 3 else 'residential') and r['classSource'] == 'phases' for l, r in byPhases.rows.items())
    assert byPhases.classCounts() == {'residential': {'phases': 141, 'input_customers.csv': 0}, 'other_business': {'phases': 53, 'input_customers.csv': 0}}
    assert byPhases.rows['load_1003']['annual_kwh'] == feeder.loads['load_1003']['avg_kw'] * 8760 and byPhases.rows['load_1003']['avg_kw_per_customer'] == feeder.loads['load_1003']['avg_kw']
    assert all(r['cost_per_interruption'] is None and r['value_of_lost_load'] is None and r['description'] == '' for r in byPhases.rows.values())
    # A file of the header row alone gives the same customers as no file, and its warning names the file.
    warnings = []
    assert model.Customers(feeder, _written(workDir / 'customers_header.csv', ','.join(model.CUSTOMER_COLUMNS + model.CUSTOMER_OPTIONAL) + '\n'), warnings).rows == byPhases.rows
    assert warnings == [zeroKw.replace('iowa-240-water-well-customer.csv', 'customers_header.csv')], warnings
    # The bundled file has every column and one row, which gives load_2029, a water well pumping station of 226 kWh a day, a
    # value of lost load of $600 a kWh and its description, so that the default run proposes a generator there. Every other
    # load keeps the class its phases give, and so does load_2029, whose damage function prices its interruptions per
    # interruption beside the value of lost load.
    assert bundledFile(model.DEFAULT_CUSTOMERS).read_text() == ','.join(model.CUSTOMER_COLUMNS + model.CUSTOMER_OPTIONAL) + '\nload_2029,,,600,water well pumping station serving about 900 people\n'
    warnings = []
    bundled = model.Customers(feeder, bundledFile(model.DEFAULT_CUSTOMERS), warnings)
    water = bundled.rows['load_2029']
    assert warnings == [zeroKw] and round(water['annual_kwh'] / 365) == 226, (warnings, water)
    assert (water['class'], water['classSource'], water['cost_per_interruption'], water['value_of_lost_load'], water['description']) == (byPhases.rows['load_2029']['class'], 'phases', None, 600.0,
        'water well pumping station serving about 900 people'), water
    assert all(bundled.rows[l] == byPhases.rows[l] for l in feeder.loads if l != 'load_2029')
    file = lambda text: _written(workDir / 'customers_test.csv', text)
    # A cost_per_interruption prices a load with no kW, so the file's row takes it out of the warning.
    warnings = []
    model.Customers(feeder, file('load_name,cost_per_interruption\nload_2028,100\n'), warnings)
    assert warnings == [zeroKw.replace('2 load(s)', '1 load(s)').replace('iowa-240-water-well-customer.csv', 'customers_test.csv').replace('load_2028, ', '')], warnings
    # A file of load names alone (the other columns left out, names in any letter case) changes nothing, and one warning
    # names the rows' loads.
    warnings = []
    assert model.Customers(feeder, file('load_name\nload_1003\nLOAD_3132\n'), warnings).rows == byPhases.rows
    assert warnings == ['2 row(s) of customers_test.csv give only a load name and change nothing: load_1003, load_3132.', zeroKw.replace('iowa-240-water-well-customer.csv', 'customers_test.csv')], warnings
    # A class overrides the phases; costs of one's own, one or both; a class given with both costs is not used, and the
    # warning names that load only.
    three = next(l for l in sorted(feeder.loads) if feeder.loads[l]['phases'] == 3 and l not in TEST_CIVIC)
    two = next(l for l in sorted(feeder.loads, reverse=True) if feeder.loads[l]['phases'] == 2 and l not in TEST_CIVIC)
    untouched = next(l for l in sorted(feeder.loads) if l not in (three, two) + TEST_CIVIC)
    warnings = []
    given = model.Customers(feeder, file(f'load_name,customer_class,cost_per_interruption,value_of_lost_load,description\n{three},Residential,,,a home on three phases\n'
        f'{two},health_care,25000,,clinic\nload_3134,,,50,\nload_3135,retail,5000,40,store\nload_3137,,100,2,\n'), warnings)
    t = given.rows
    assert (t[three]['class'], t[three]['classSource'], t[three]['description']) == ('residential', 'input_customers.csv', 'a home on three phases') and (t[two]['class'], t[two]['cost_per_interruption'], t[two]['value_of_lost_load']) == ('health_care', 25000.0, None)
    assert (t['load_3134']['class'], t['load_3134']['classSource'], t['load_3134']['value_of_lost_load']) == ('residential', 'phases', 50.0) and t[untouched] == byPhases.rows[untouched]
    assert (t['load_3135']['cost_per_interruption'], t['load_3135']['value_of_lost_load'], t['load_3137']['cost_per_interruption'], t['load_3137']['value_of_lost_load']) == (5000.0, 40.0, 100.0, 2.0)
    assert len(warnings) == 2 and 'gives 1 load(s) a customer_class together with both cost_per_interruption and value_of_lost_load' in warnings[0] and 'load_3135' in warnings[0] and 'load_3137' not in warnings[0], warnings
    assert warnings[1] == zeroKw.replace('iowa-240-water-well-customer.csv', 'customers_test.csv')
    assert given.classCounts() == {'residential': {'phases': 139, 'input_customers.csv': 1}, 'health_care': {'phases': 0, 'input_customers.csv': 1}, 'retail': {'phases': 0, 'input_customers.csv': 1},
        'other_business': {'phases': 52, 'input_customers.csv': 0}}, given.classCounts()
    # Every way a row can be wrong.
    for text, words in (('load_name\nnope\n', 'the circuit has no load named "nope"'), ('load_name\nload_1004\nload_1004\n', 'line 3: load load_1004 is listed again (first on line 2)'),
            ('load_name,customer_class\nload_1004,church\n', 'unknown customer_class "church"'), ('load_name,cost_per_interruption\nload_1004,x\n', 'cost_per_interruption must be a number from 0 up; got "x"'),
            ('load_name,value_of_lost_load\nload_1004,-1\n', 'value_of_lost_load must be a number from 0 up; got "-1"'), ('load_name,notes\nload_1004,x\n', 'Not read by the model: notes'),
            ('customer_class\nresidential\n', 'Missing: load_name')):
        _raises(words, model.Customers, feeder, file(text))
    # The class log: every load in input_customers.csv's columns, saying how its class was set; a load whose two costs price it
    # alone has its class left blank. Uploaded as input_customers.csv it gives every other load the same class (now from the file),
    # every load the same costs and prices, and raises no warning but the circuit's zero-kW one.
    log = given.frame()
    rows = log.set_index('load_name')
    assert list(log.columns) == list(model.CUSTOMER_COLUMNS + model.CUSTOMER_OPTIONAL) and len(log) == 194 and set(log['load_name']) == {feeder.label(l) for l in feeder.loads}
    assert rows.loc[three, 'description'] == 'Class from input_customers.csv. a home on three phases' and rows.loc[two, 'cost_per_interruption'] == '25000' and rows.loc[two, 'value_of_lost_load'] == ''
    assert rows.loc[untouched, 'description'] == f'Class from phases: a {("one", "two", "three")[feeder.loads[untouched]["phases"] - 1]}-phase load.' and rows.loc[untouched, 'customer_class'] == t[untouched]['class']
    assert (rows.loc['load_3135', 'customer_class'], rows.loc['load_3135', 'description']) == ('', 'Class left blank: both costs are given, so no damage function is used. store') and (rows.loc['load_3137', 'customer_class'], rows.loc['load_3137', 'value_of_lost_load']) == ('', '2')
    warnings = []
    again = model.Customers(feeder, _written(workDir / 'customers_again.csv', log.to_csv(index=False)), warnings)
    both = {'load_3135', 'load_3137'}
    assert warnings == [zeroKw.replace('iowa-240-water-well-customer.csv', 'customers_again.csv')] and all((again.rows[l]['cost_per_interruption'], again.rows[l]['value_of_lost_load']) == (r['cost_per_interruption'], r['value_of_lost_load']) for l, r in t.items())
    assert all((again.rows[l]['class'], again.rows[l]['classSource']) == (r['class'], 'input_customers.csv') for l, r in t.items() if l not in both)
    # Read back, the descriptions lose the log's notes, so another round trip writes the same log.
    assert (again.rows[three]['description'], again.rows[untouched]['description'], again.rows['load_3135']['description']) == ('a home on three phases', '', 'store')
    assert again.frame().equals(model.Customers(feeder, _written(workDir / 'customers_twice.csv', again.frame().to_csv(index=False))).frame())
    # The tests' customers. Every load is one customer of the class its phases give, as in a run without a customer file, 141
    # homes and 53 other businesses on iowa240, and the civic lateral's four loads, two-phase and so homes, are the loads with
    # a generator (TEST_CIVIC).
    customers = model.Customers(feeder, None)
    customers.generatorLoads = set(TEST_CIVIC)
    assert collections.Counter(r['class'] for r in customers.rows.values()) == {'residential': 141, 'other_business': 53}
    assert customers.rows['load_3132']['class'] == 'residential' and customers.withGenerators() == list(TEST_CIVIC) and customers.hasGenerator('load_3137') and not customers.hasGenerator('load_1003')
    return customers


def _testOutages(feeder, workDir):
    ''' Outage sources: the 13-outage test record (iowa-240-thirteen-outages-2023-2025.csv, with a wind, ice and heat outage of two components), every rule of
	input_outages.csv, the record's length in whole years, start times as recorded or at any time, the failure rate table, and the
	groups of outages whose times overlap. '''
    warnings = []
    record = model.HistoryRecord(bundledFile(model.TEST_OUTAGES))
    history = record.outages(feeder, warnings)
    # The record runs from 2023-03-14 to 2025-11-28 (2.71 years), the calendar years 2023 to 2025, 3, each outage 1/3 a year.
    assert len(history) == 13 and abs(record.span - 2.71) < 0.01 and (record.years, record.firstYear, record.lastYear) == (3, 2023, 2025) and all(abs(e.weight - 1 / 3) < 1e-12 for e in history) and not warnings, warnings
    storm = next(e for e in history if e.id == '8')
    assert storm.elements == ['line.l_2026_2027', 'line.l_2027_2032'] and storm.causes == {'line.l_2026_2027': 'wind_ice_heat', 'line.l_2027_2032': 'wind_ice_heat'}
    assert sum(1 for e in history if e.element == 'line.l_3030_3040' and e.isMomentary(5.0)) == 2 and history[2].id == '3' and history[2].elements == ['transformer.t_3052']
    # The two lightning outages are coded lightning, the short one on l_3030_3040 and the one on l_2003_2004 the default record
    # keeps as its outage 4.
    assert [(e.id, e.element) for e in history if e.category == 'lightning'] == [('5', 'line.l_3030_3040'), ('13', 'line.l_2003_2004')]
    assert collections.Counter(e.category for e in history) == {'vegetation': 3, 'wildlife': 2, 'lightning': 2, 'equipment': 2, 'wind_ice_heat': 2, 'vehicle': 1, 'unknown': 1}
    assert list(pd.read_csv(bundledFile(model.TEST_OUTAGES)).columns) == list(model.OUTAGE_COLUMNS) and all(e.start is not None for e in history)
    # Every recorded outage ends at its record's outage_end to the digit, in the 13-outage record and in the default record, whose
    # outage 4 the table under the restoration times map prints with that end.
    for fileName, outages in ((model.TEST_OUTAGES, history), (model.DEFAULT_OUTAGES, model.HistoryRecord(bundledFile(model.DEFAULT_OUTAGES)).outages(feeder, []))):
        recorded = pd.read_csv(bundledFile(fileName), dtype=str).drop_duplicates('outage_id').set_index('outage_id')['outage_end']
        assert [str(e.end) for e in outages] == [recorded[e.id] for e in outages], (fileName, [(e.id, str(e.end), recorded[e.id]) for e in outages if str(e.end) != recorded[e.id]])
    assert model.outageTableRows(feeder, outages[-1])[0] == [['lightning', '2025-11-28 07:57:00', '2025-11-28 12:14:43', 'l_2003_2004', 'overhead_line']], model.outageTableRows(feeder, outages[-1])[0]
    # A record reads the same with its columns in any order, the order of the files made before OUTAGE_COLUMNS had the cause second among them.
    pd.read_csv(bundledFile(model.TEST_OUTAGES), dtype=str)[['outage_id', 'component_name', 'component_type', 'outage_start', 'outage_end', 'cause']].to_csv(workDir / 'outages_reordered.csv', index=False)
    reordered = model.HistoryRecord(workDir / 'outages_reordered.csv').outages(feeder, [])
    assert [vars(e) for e in reordered] == [vars(e) for e in model.HistoryRecord(bundledFile(model.TEST_OUTAGES)).outages(feeder, [])]
    # Every rule, on small records.
    def recordRows(rows, warnings=None, source=None, circuit=None):
        pd.DataFrame([{**dict.fromkeys(model.OUTAGE_COLUMNS, ''), **row} for row in rows], columns=list(model.OUTAGE_COLUMNS)).to_csv(workDir / 'outages_test.csv', index=False)
        return (source or model.HistoryRecord(workDir / 'outages_test.csv')).outages(circuit or feeder, [] if warnings is None else warnings)
    def row(outageId='a', component='l_2026_2027', typ='overhead_line', start='2024-01-01 01:00', end='2024-01-01 03:00', cause='vegetation', **cells):
        return {'outage_id': outageId, 'component_name': component, 'component_type': typ, 'outage_start': start, 'outage_end': end, 'cause': cause, **cells}
    for rows, words in (([row(cause='')], 'line 2: cause is required'), ([row(component='nope')], 'the circuit has no element or load named "nope"'),
            ([row(typ='underground_line')], ['l_2026_2027 is an overhead line in the circuit, not an underground line', 'whole word of its line code or name']), ([row(typ='cable')], 'component_type must be one of'),
            ([row(start='1/1/2024 01:00')], 'outage_start must be an ISO 8601 time'), ([row(end='2024-01-01 01:00')], 'the outage must end after it starts'),
            ([row(cause='tree')], 'cause must be one of'), ([row(), row(component='l_2027_2032', end='2024-01-01 04:00')], 'outage a has other times on line 2'),
            ([row(component='sub_xfmr', typ='service_transformer')], 'sub_xfmr is a substation transformer in the circuit, not a service transformer'),
            ([row(component='sub_regulator_b', typ='substation_transformer')], 'sub_regulator_b is a voltage regulator in the circuit, not a substation transformer'),
            ([row(), row()], 'outage a lists l_2026_2027 twice'), ([row(), row('b', start='2024-01-01 02:00', end='2024-01-01 05:00')], 'l_2026_2027 is in outages a and b, whose times overlap')):
        _raises(words, recordRows, rows)
    warnings = []
    a, b, c = recordRows([row(), row('b', component='load_2028', typ='load', start='2024-02-01 01:00', end='2024-02-01 01:03', cause='wildlife'),
        row('c', component='l_2004_2005', start='2024-01-01 02:00', end='2024-01-01 04:00', cause='wind_ice_heat')], warnings)
    assert a.weight == 1.0 and not warnings and b.elements == ['load_2028'] and b.types == {'load_2028': 'load'} and b.isMomentary(5.0)
    assert recordRows([row(cause='Lightning')])[0].category == 'lightning' and recordRows([row(component='sub_regulator_c', typ='voltage_regulator')])[0].types == {'transformer.sub_regulator_c': 'voltage_regulator'}
    assert model.OutageSet([a, b, c]).groups == [['a', 'c'], ['b']]
    _raises('Outage ids must be unique across outages: a', model.OutageSet, [a, a])
    # A row that names a component that carries no power in the circuit as uploaded stops the run, since a record lists
    # interruptions. That is a normally open line of the circuit's own from bus2026 to bus3001, and with transformer t_3052
    # disabled the transformer and its load_3052, which is cut off from the source, named bare or with its class.
    tieFeeder = model.Feeder(feeder.tree + [{**TEST_TIE, 'enabled': 'false'}])
    cutFeeder = model.Feeder(_edited(feeder.tree, {'transformer.t_3052': {'enabled': 'false'}}))
    assert cutFeeder.unreachable == ['load_3052'] and 'line.tie_2026_3001' in tieFeeder.normallyOpen
    advice = 'so its outage would interrupt nobody. An outage record lists interruptions, so check the name against the circuit or delete the row.'
    for component, typ, circuit, why in (('tie_2026_3001', 'overhead_line', tieFeeder, 'normally open'), ('load_3052', 'load', cutFeeder, 'cut off from the source'),
            ('load.load_3052', 'load', cutFeeder, 'cut off from the source'), ('t_3052', 'service_transformer', cutFeeder, 'normally open')):
        _raises(f'Outages file outages_test.csv, line 2, {component} carries no power in the circuit as uploaded, since it is {why}, {advice}', recordRows, [row(component=component, typ=typ)],
            circuit=circuit)
    # The record's length: whole calendar years, from January 1 of the first outage's year to December 31 of the last
    # outage's year (at least 1); every outage counts 1 / those years a year.
    for end, years in (('2024-01-01 03:00', 1), ('2025-01-01 00:30', 2), ('2026-01-01 01:00', 3), ('2026-12-31 23:00', 3), ('2027-01-01 02:00', 4)):
        measured = model.HistoryRecord(workDir / 'outages_test.csv')
        outages = recordRows([row(), row('z', component='l_2004_2005', start='2024-01-01 01:00', end=end, cause='wind_ice_heat')], source=measured)
        assert (measured.years, measured.firstYear, measured.lastYear) == (years, 2024, 2023 + years) and all(abs(e.weight - 1 / years) < 1e-12 for e in outages), (end, measured.years)
    outages = model.OutageSet(history)
    table = outages.table(feeder).set_index('outage_id')
    assert len(outages) == 13 and abs(outages.perYear() - 13 / 3) < 1e-9 and outages.groups == [[e.id] for e in history]
    assert table.loc['8', 'element'] == 'l_2026_2027 + l_2027_2032' and list(table.columns) == ['source', 'element', 'component_type', 'cause', 'category', 'start', 'minutes', 'outages_per_year', 'condition']
    # Failure rates. Every overhead span gets its miles' share of each cause's rate for its part, the backbone or a lateral (the
    # bundled file holds Brown's 0.10 permanent failures a mile-year on the backbone and 0.16 on laterals, split into eight
    # causes, each cause's rate its share over 1 - its reclosing share, with 57% of the wildlife failures moved to the
    # transformers), each split into a temporary part and repair times (three when the repair time has a spread, at the 10th,
    # 50th and 90th percentiles, whose mean is close to the mean asked for).
    t = feeder.topology()
    miles = feeder.lengthFeet('line.l_2026_2027') / model.FEET_PER_MILE
    lateralSpan = t.lateralSpans('line.l_3015_3018')[0]
    lateralMiles = feeder.lengthFeet(lateralSpan) / model.FEET_PER_MILE
    assert t.part['line.l_2026_2027'] == 'backbone' and t.part[lateralSpan] == 'lateral' and feeder.componentType(lateralSpan) == 'overhead_line'
    bundled = pd.read_csv(bundledFile(model.DEFAULT_RATES))
    overheadRows = bundled[bundled['component_type'] == 'overhead_line']
    causes = ['equipment', 'vegetation', 'wildlife', 'unknown', 'lightning', 'wind_ice_heat', 'vehicle', 'flood']
    assert list(bundled.columns) == list(model.RATE_COLUMNS) and overheadRows['line_part'].tolist() == ['backbone'] * 8 + ['lateral'] * 8 and overheadRows['cause'].tolist() == causes * 2
    assert (overheadRows['repair_hours_mean'] == 4).all() and overheadRows.set_index('cause')['share_of_failures_cleared_by_reclosing'].iloc[:8].to_dict() == {
        'equipment': 0.05, 'vegetation': 0.2, 'wildlife': 0.7, 'unknown': 0.7, 'lightning': 0.85, 'wind_ice_heat': 0.4, 'vehicle': 0.05, 'flood': 0.0}
    partRates = {}
    for part, permanent, total in (('backbone', 0.10, 0.219), ('lateral', 0.16, 0.350)):
        rows = overheadRows[overheadRows['line_part'] == part]
        partRates[part] = rows['failures_per_year'].sum()
        # The permanent rate is Brown's less the 57% of the permanent wildlife failures moved to the transformers, and all the
        # failures add up to the decided 0.219 and 0.350 a mile-year with those wildlife failures back.
        assert abs((rows['failures_per_year'] * (1 - rows['share_of_failures_cleared_by_reclosing'])).sum() + 0.57 * 0.18 * permanent - permanent) < 1e-5, part
        assert abs(partRates[part] + 0.57 * 0.18 * permanent / 0.3 - total) < 1e-3, part
    cables = bundled[bundled['component_type'] == 'underground_line']
    transformers = bundled[bundled['component_type'] == 'service_transformer'].set_index('cause')
    assert cables[['line_part', 'cause', 'failures_per_year', 'repair_hours_mean', 'share_of_failures_cleared_by_reclosing']].values.tolist() == [['all', 'unknown', 0.07, 10, 0]]
    assert transformers.loc['unknown', ['line_part', 'failures_per_year', 'repair_hours_mean', 'share_of_failures_cleared_by_reclosing']].tolist() == ['all', 0.01, 5, 0]
    # The substation transformer and the voltage regulators have rows of their own, Brown's typical rates and repair times,
    # 0.04 a year and 40 hours for a power transformer under 25 MVA and 0.029 and 4 hours for an overhead voltage regulator.
    own = bundled[bundled['component_type'].isin(['substation_transformer', 'voltage_regulator'])]
    assert own[['component_type', 'line_part', 'cause', 'failures_per_year', 'per', 'repair_hours_mean', 'repair_hours_sd', 'share_of_failures_cleared_by_reclosing']].values.tolist() == [
        ['substation_transformer', 'all', 'unknown', 0.04, 'unit', 40, 0, 0], ['voltage_regulator', 'all', 'unknown', 0.029, 'unit', 4, 0, 0]]
    # The service transformer wildlife row holds 57% of iowa240's overhead wildlife failures a year, spread over its 194
    # service transformers, at the 5-hour transformer repair, and reclosing clears 0.7 of them as for overhead wildlife.
    overheadMiles = {part: sum(feeder.lengthFeet(f) for f in t.order if feeder.componentType(f) == 'overhead_line' and (t.part[f] == 'backbone') == (part == 'backbone')) / model.FEET_PER_MILE
        for part in ('backbone', 'lateral')}
    wildlifeYear = sum(0.18 * permanent / 0.3 * overheadMiles[part] for part, permanent in (('backbone', 0.10), ('lateral', 0.16)))
    service = [f for f in t.order if feeder.isServiceTransformer(f)]
    assert len(service) == 194 and abs(wildlifeYear - 0.395) < 1e-3 and abs(transformers.loc['wildlife', 'failures_per_year'] - 0.57 * wildlifeYear / 194) < 1e-6
    assert transformers.loc['wildlife', ['line_part', 'repair_hours_mean', 'share_of_failures_cleared_by_reclosing']].tolist() == ['all', 5, 0.7]
    allRates = model.RateModel(bundledFile(model.DEFAULT_RATES)).outages(feeder, [])
    mine = [e for e in allRates if e.element == 'line.l_2026_2027' and e.requires is None]
    vegetation = [e for e in mine if e.category == 'vegetation']
    assert len(mine) == 15 and {e.minutes for e in mine} == {model.BLINK_MINUTES, 240.0} and abs(sum(e.weight for e in mine) - partRates['backbone'] * miles) < 1e-12
    assert [e.minutes for e in vegetation] == [model.BLINK_MINUTES, 240.0] and abs(vegetation[0].weight - 0.03125 * miles * 0.2) < 1e-12 and abs(vegetation[1].weight - 0.03125 * miles * 0.8) < 1e-12
    # The outages table, the page's Outage log and existing_vs_upgraded_outages.csv give minutes to two decimals, so a blink of 2
    # seconds reads 0.03.
    assert model.OutageSet(vegetation).table(feeder)['minutes'].tolist() == [0.03, 240.0]
    lateral = [e for e in allRates if e.element == lateralSpan and e.requires is None]
    assert len(lateral) == 15 and abs(sum(e.weight for e in lateral) - partRates['lateral'] * lateralMiles) < 1e-12 and sorted({e.category for e in lateral}) == sorted(causes)
    # Every service transformer fails at both service transformer rows, with the unknown one's permanent failures and the
    # wildlife one's temporary and permanent ones, the substation transformer at its own row for 40 hours, and each of the
    # three regulators at its own for 4 hours, each of the four taking out all 194 customers, since they lie above the
    # breakers.
    assert sorted((e.category, e.minutes) for e in allRates if e.element == 'transformer.t_3052') == [('unknown', 300.0), ('wildlife', model.BLINK_MINUTES), ('wildlife', 300.0)]
    assert sum(1 for e in allRates if feeder.componentType(e.element) == 'service_transformer') == 3 * 194
    assert [(e.element, e.category, e.minutes, e.weight) for e in allRates if feeder.componentType(e.element) in ('substation_transformer', 'voltage_regulator')] == [
        ('transformer.sub_xfmr', 'unknown', 2400.0, 0.04)] + [(f'transformer.sub_regulator_{phase}', 'unknown', 240.0, 0.029) for phase in 'abc']
    # Every overhead span also carries the underground_line rows' failures of its part, whatever its overhead causes (the
    # bundled file's one unknown row for all), which happen only once it is undergrounded, at the cable rate and repair time
    # with no reclosing share, and count in nothing until then.
    buried = [e for e in allRates if e.element == 'line.l_2026_2027' and e.requires is not None]
    assert len(buried) == 1 and buried[0].requires == 'underground' and buried[0].minutes == 10 * 60 and abs(buried[0].weight - 0.07 * miles) < 1e-12 and buried[0].category == 'unknown'
    assert buried[0].types == {'line.l_2026_2027': 'underground_line'} and buried[0].id.startswith('U') and all(e.requires is None for e in allRates if e.element == 'line.l_1001_1002')
    rateSet = model.OutageSet(allRates)
    assert len(rateSet.conditional()) == sum(1 for f in feeder.elements if f in feeder.up and feeder.componentType(f) == 'overhead_line') and abs(rateSet.perYear() - sum(e.weight for e in allRates if e.requires is None)) < 1e-9
    assert rateSet.table(feeder).set_index('outage_id').loc[buried[0].id, 'condition'] == 'only once l_2026_2027 is under underground work' and rateSet.table(feeder).loc[0, 'condition'] == ''
    rates = lambda text: model.RateModel(_written(workDir / 'rates_test.csv', ','.join(model.RATE_COLUMNS) + '\n' + text)).outages(feeder, [])
    spread = rates('overhead_line,all,wind_ice_heat,0.1,mile,4,2,0.5\nunderground_line,all,wind_ice_heat,0.02,mile,8,0,0\nunderground_line,all,equipment,0.05,mile,8,0,0\nservice_transformer,all,equipment,0.005,unit,6,3,0\n')
    mine = [e for e in spread if e.element == 'line.l_2026_2027' and e.requires is None]
    assert len(mine) == 4 and abs(sum(e.weight for e in mine) - 0.1 * miles) < 1e-12 and sum(1 for e in mine if e.isMomentary(5.0)) == 1
    permanent = [e for e in mine if not e.isMomentary(5.0)]
    assert abs(sum(e.weight * e.minutes for e in permanent) / sum(e.weight for e in permanent) / 60 - 4) < 0.15
    assert [(e.minutes, e.category) for e in spread if e.element == 'line.l_1001_1002'] == [(480.0, 'wind_ice_heat'), (480.0, 'equipment')] and all(e.start is None for e in spread)
    # An undergrounded span takes every underground_line row of its part, whatever its overhead causes.
    assert sorted(e.category for e in spread if e.element == 'line.l_2026_2027' and e.requires == 'underground') == ['equipment', 'wind_ice_heat']
    # A row for the backbone or a lateral fails only the elements of its part, its underground_line rows too, and a lightning
    # cause is read like any other.
    parted = rates('overhead_line,lateral,lightning,0.05,mile,4,0,0.85\noverhead_line,backbone,lightning,0.03,mile,4,0,0.85\nunderground_line,backbone,unknown,0.07,mile,10,0,0\n'
        'underground_line,lateral,unknown,0.1,mile,10,0,0\nservice_transformer,lateral,unknown,0.01,unit,3.75,0,0\n')
    assert abs(sum(e.weight for e in parted if e.element == lateralSpan and e.requires is None) - 0.05 * lateralMiles) < 1e-12 and {e.category for e in parted if e.requires is None and feeder.componentType(e.element) == 'overhead_line'} == {'lightning'}
    assert abs(sum(e.weight for e in parted if e.element == 'line.l_2026_2027' and e.requires is None) - 0.03 * miles) < 1e-12
    assert [round(e.weight / lateralMiles, 9) for e in parted if e.element == lateralSpan and e.requires] == [0.1] and [round(e.weight / miles, 9) for e in parted if e.element == 'line.l_2026_2027' and e.requires] == [0.07]
    assert {e.element for e in parted if feeder.componentType(e.element) == 'service_transformer'} == set(service)
    for text, words in (('overhead_line,all,wind_ice_heat,0.1,mile,4,2,0.5\noverhead_line,all,wind_ice_heat,0.2,mile,4,2,0.5\n', 'line 3, overhead_line and wind_ice_heat are already on line 2 for the backbone elements (a line_part of all'),
        ('overhead_line,lateral,wind_ice_heat,0.1,mile,4,2,0.5\noverhead_line,all,wind_ice_heat,0.2,mile,4,2,0.5\n', 'line 3, overhead_line and wind_ice_heat are already on line 2 for the lateral elements (a line_part of all'),
        ('overhead_line,backbone,wind_ice_heat,0.1,mile,4,2,0.5\noverhead_line,backbone,wind_ice_heat,0.2,mile,4,2,0.5\n', 'line 3, overhead_line and wind_ice_heat are already on line 2 for the backbone elements.'),
        ('overhead_line,trunk,wind_ice_heat,0.1,mile,4,0,0\n', 'line 2, line_part must be backbone, lateral or all, not "trunk".'),
        ('voltage_regulator,all,equipment,0.1,mile,4,0,0\n', 'per must be mile (lines only) or unit'), ('load,all,equipment,0.1,unit,4,0,0\n', 'component_type must be one of'),
        ('overhead_line,all,tree,0.1,mile,4,0,0\n', 'cause must be one of'), ('overhead_line,all,wind_ice_heat,0.1,mile,4,0,1.5\n', 'share_of_failures_cleared_by_reclosing must be a number from 0 to 1'),
        ('overhead_line,all,wind_ice_heat,,mile,4,0,0\n', 'failures_per_year must be a number'),
        ('overhead_line,all,wind_ice_heat,0.1,mile,4,0,0.5\nservice_transformer,all,equipment,0.005,unit,6,0,0\n', ['has overhead_line rows for the backbone elements (the first on line 2) but no underground_line row for them', 'so add one']),
        ('overhead_line,all,wind_ice_heat,0.1,mile,4,0,0.5\nunderground_line,backbone,unknown,0.07,mile,10,0,0\n', 'has overhead_line rows for the lateral elements (the first on line 2) but no underground_line row')):
        _raises(words, rates, text)
    return history


def _testExtent(feeder, tied, candidates, workDir):
    ''' The extent engines, zones, downstream, ties (a crew opens a tie's isolating switch and then closes the tie, each in the
	manual switching time, or with remote control of both, each in the automated switching time), automation, the two stages of
	a restoration where remote-controlled and manual switches mix, the restoration crew trips, fuse saving and fuse blowing,
	a service transformer's failures, the power-flow check at emergency limits with cold-load pickup, existing ties, failures
	that happen together, and the status table's two forms. '''
    zones = model.ZoneExtent(feeder, 60.0)
    down = DownstreamExtent(feeder, 60.0)
    base = model.NetworkState(feeder)
    # A trunk fault takes out the breaker's zone, and a fault on a fused lateral its fuse zone for the repair, after a blink
    # of the rest of the breaker's zone (below). In downstream mode a fault takes out only what is below it.
    sustained = lambda status: {load for load, minutes in status.minutes.items() if minutes > model.BLINK_MINUTES}
    trunk = model.Outage('t', 'line.l_3030_3035', 240, 'vegetation', 1.0, 'test')
    status = zones.status(trunk, base)
    assert set(status.minutes) == set(feeder.loadsBelowElement('line.cb_301')) and status.device == 'cb_301' and status.devices == ['line.cb_301'] and set(down.status(trunk, base).minutes) == set(feeder.loadsBelowElement('line.l_3030_3035'))
    lateral = model.Outage('f', 'line.l_3140_3148', 240, 'vegetation', 1.0, 'test')
    assert sustained(zones.status(lateral, base)) == set(feeder.loadsBelowElement('line.l_3107_3140'))
    tie2 = model.Outage('t2', 'line.l_2003_2004', 300, 'wind_ice_heat', 1.0, 'test')
    status = zones.status(tie2, base)
    beyond = set(feeder.loadsBelowElement('line.cb_202'))
    assert set(status.minutes) == set(feeder.loadsBelowElement('line.cb_201')) and beyond and all(status.minutes[l] == 300 for l in beyond) and not status.tieFar
    # The topology against the solver: the loads OpenDSS leaves dead when the clearing device opens are the zone.
    runner = model.PowerFlowExtent(feeder, workDir, 60.0)
    for outage, device in ((trunk, 'line.cb_301'), (lateral, 'line.l_3107_3140'), (tie2, 'line.cb_201')):
        assert set(_deadLoads(feeder, runner, [device])) == sustained(zones.status(outage, base)), device
    assert set(_deadLoads(feeder, runner, ['line.l_3030_3035'])) == set(down.status(trunk, base).minutes)
    # Ties and automation. After a trunk fault above cb_202 the loads beyond it come back through the new tie once a crew has
    # opened the isolating switch and then closed the tie, two steps of the 60-minute manual switching time, 120 minutes, with
    # bus3001 as the tie's far end. Automation brings the loads above the faulted section back in 2 minutes instead of 60.
    tieState = candidates['Feeder 2 to 3 tie'].state(feeder)
    status = zones.status(tie2, tieState)
    assert all(status.minutes[l] == 120 for l in beyond) and all(status.tieFar[l] == 'bus3001' for l in beyond), {l: status.minutes[l] for l in beyond}
    assert all(model.ZoneExtent(feeder, 45.0).status(tie2, tieState).minutes[l] == 90 for l in beyond) and all(model.ZoneExtent(feeder, 1440.0).status(tie2, tieState).minutes[l] == 300 for l in beyond)
    autoStatus = zones.status(model.Outage('a', 'line.l_2026_2027', 300, 'wind_ice_heat', 1.0, 'test'), candidates['Automate feeder switches'].state(feeder))
    upstreamLoads = set(feeder.loadsBelowElement('line.cb_201')) - set(feeder.loadsBelowElement('line.cb_203'))
    assert upstreamLoads and all(autoStatus.minutes[l] == 2 for l in upstreamLoads)
    # Restoration crew trips: every switching step done by hand that restores loads before the repair. The manual tie takes
    # two (open cb_202, close the tie). Remote control of the tie switch alone takes one, the crew opening cb_202 in 60 minutes
    # and the tie closing 2 minutes later, 62 in all, and remote control of both takes no crew and 2 + 2 = 4 minutes, still a
    # momentary interruption. Opening cb_203 above the fault on l_2026_2027 is one trip by hand and none remote-controlled,
    # and nothing restored before the repair takes no trip.
    tiesSwitch = tieState.ties[-1]
    tieRemote = model.TieRemoteControl('t', 'automation', None, 15000, 0, 15, 0, feeder, 'remote control of the new tie', tieKey=tiesSwitch['key'], buses=tiesSwitch['vertices'], minutes=2.0)
    tieFull = _portfolio('full', *candidates['Feeder 2 to 3 tie'].upgrades, tieRemote, model.Automation('full', 'automation', 'line.cb_202', 15000, 0, 15, 0, feeder, 'remote control of cb_202', minutes=2.0))
    half = zones.status(tie2, _portfolio('half', *candidates['Feeder 2 to 3 tie'].upgrades, tieRemote).state(feeder))
    assert status.trips == 2 and half.trips == 1 and all(half.minutes[l] == 62 for l in beyond)
    fullStatus = zones.status(tie2, tieFull.state(feeder))
    assert fullStatus.trips == 0 and all(fullStatus.minutes[l] == 4 for l in beyond) and tieFull.tieKeys() == candidates['Feeder 2 to 3 tie'].tieKeys() == {tiesSwitch['key']}
    # Remote control that takes 10 minutes, above the Momentary Threshold, brings the same loads back in 20 minutes.
    slowFull = _portfolio('slow', *candidates['Feeder 2 to 3 tie'].upgrades, model.TieRemoteControl('t', 'automation', None, 15000, 0, 15, 0, feeder, 'remote control of the new tie',
        tieKey=tiesSwitch['key'], buses=tiesSwitch['vertices'], minutes=10.0), model.Automation('slow', 'automation', 'line.cb_202', 15000, 0, 15, 0, feeder, 'remote control of cb_202', minutes=10.0))
    assert all(zones.status(tie2, slowFull.state(feeder)).minutes[l] == 20 for l in beyond) and zones.status(tie2, slowFull.state(feeder)).trips == 0
    assert autoStatus.trips == 0 and zones.status(model.Outage('a', 'line.l_2026_2027', 300, 'wind_ice_heat', 1.0, 'test'), base).trips == 1
    assert zones.status(model.Outage('a', 'line.l_2026_2027', 50, 'wind_ice_heat', 1.0, 'test'), base).trips == 0 and zones.status(trunk, base).trips == 0
    # The two stages of a restoration, where remote-controlled and manual switches mix. Above the fault, with cb_202 remote
    # controlled and cb_203 not, a fault on l_2026_2027 below cb_203 brings the loads above cb_202 back in 2 minutes (the
    # first stage opens cb_202) and those between cb_202 and cb_203 in 60 (the second stage's crew opens cb_203 and cb_202
    # closes again), a crew trip, where with neither remote controlled both wait 60 minutes.
    below202, below203 = set(feeder.loadsBelowElement('line.cb_202')), set(feeder.loadsBelowElement('line.cb_203'))
    upFault = model.Outage('u', 'line.l_2026_2027', 300, 'wind_ice_heat', 1.0, 'test')
    staged = zones.status(upFault, _portfolio('staged', model.Automation('staged', 'automation', 'line.cb_202', 15000, 0, 15, 0, feeder, 'remote control of cb_202', minutes=2.0)).state(feeder))
    zone201 = set(feeder.loadsBelowElement('line.cb_201'))
    assert all(staged.minutes[l] == 2 for l in zone201 - below202) and all(staged.minutes[l] == 60 for l in below202 - below203) and all(staged.minutes[l] == 300 for l in below203)
    assert staged.trips == 1 and all(zones.status(upFault, base).minutes[l] == 60 for l in zone201 - below203)
    # Below the fault, with the tie and cb_203 remote controlled and a manual switch at l_2019_2021 between a fault on
    # l_2013_2019 and cb_203, the first stage opens cb_203 and closes the tie, bringing the loads below cb_203 back in 4
    # minutes, and the second stage's crew opens the switch, bringing the lateral between them back through the tie in 62.
    # Without cb_203's remote control every one of them waits 62 minutes.
    downFault = model.Outage('d', 'line.l_2013_2019', 300, 'wind_ice_heat', 1.0, 'test')
    switch2019 = model.ProtectiveDevice('s', 'switch', 'line.l_2019_2021', 8000, 0, 30, 0, feeder, 'a new switch')
    between = set(feeder.loadsBelowElement('line.l_2019_2021')) - below203
    twoStage = zones.status(downFault, _portfolio('two', *candidates['Feeder 2 to 3 tie'].upgrades, tieRemote, model.Automation('two', 'automation', 'line.cb_203', 15000, 0, 15, 0, feeder,
        'remote control of cb_203', minutes=2.0), switch2019).state(feeder))
    oneStage = zones.status(downFault, _portfolio('one', *candidates['Feeder 2 to 3 tie'].upgrades, tieRemote, switch2019).state(feeder))
    assert between and all(twoStage.minutes[l] == 4 for l in below203) and all(twoStage.minutes[l] == 62 for l in between) and all(twoStage.tieFar[l] == 'bus3001' for l in below203 | between)
    assert all(oneStage.minutes[l] == 62 for l in below203 | between) and twoStage.trips == oneStage.trips == 2
    # Fuse coordination. Fuse saving (the default): a temporary fault blinks the zone of the nearest reclosing device. Fuse
    # blowing: a temporary fault below a new fuse blows it, its customers out for the manual switching time and one crew trip,
    # nobody else blinking; below the circuit's own fuse a recorded blink happens as recorded, while under failure rates every
    # fuse blows.
    blowing = model.ZoneExtent(feeder, 60.0, fuseBlowing=True)
    blink = model.Outage('m', 'line.l_3019_3020', 2, 'vegetation', 1.0, 'test')
    newFuse = _portfolio('fuse', model.ProtectiveDevice('fuse', 'fuse', 'line.l_3015_3018', 3000, 0, 20, 0, feeder, 'a new lateral fuse')).state(feeder)
    lateralLoads = set(feeder.loadsBelowElement('line.l_3015_3018'))
    saving = zones.status(blink, newFuse)
    assert set(saving.minutes) == set(feeder.loadsBelowElement('line.cb_301')) and set(saving.minutes.values()) == {2.0} and saving.trips == 0
    blown = blowing.status(blink, newFuse)
    assert blown.minutes == {l: 60.0 for l in lateralLoads} and blown.trips == 1 and blown.device == 'l_3015_3018'
    ownFuse = model.Outage('o', 'line.l_3140_3148', 2, 'vegetation', 1.0, 'test')
    assert set(blowing.status(ownFuse, base).minutes) == set(feeder.loadsBelowElement('line.cb_301')) and blowing.status(ownFuse, base).trips == 0
    rateBlink = model.Outage('r', 'line.l_3140_3148', 1, 'vegetation', 1.0, model.RateModel.name)
    assert blowing.status(rateBlink, base).minutes == {l: 60.0 for l in feeder.loadsBelowElement('line.l_3107_3140')} and model.blownFuse(feeder, base, rateBlink, 'line.l_3140_3148', True) == 'line.l_3107_3140'
    assert model.blownFuse(feeder, base, ownFuse, 'line.l_3140_3148', True) is None
    # A fuse on a lateral at least 80% cable always blows, whatever the Fuse Coordination (UNDERGROUND_SHARE, fuseBlows), since
    # cable faults are permanent. A new fuse at the head of the all-cable lateral l_2021_2022 blows under fuse saving on a
    # temporary fault below it, its 4 loads out for the manual switching time and one crew trip, nobody else blinking, and a
    # permanent fault below it blinks nobody, where the new fuse on the overhead lateral l_3015_3018 is saved (above). With a
    # record the circuit's own fuses work as the record shows, so the tests' fuse at l_3107_3140, on a lateral all cable,
    # lets cb_301 blink for a recorded momentary fault (above), while under failure rates it blows under fuse saving too.
    assert feeder.onCableLateral('line.l_2021_2022') and feeder.onCableLateral('line.l_3140_3148') and not feeder.onCableLateral('line.l_3015_3018')
    assert not feeder.onCableLateral('line.l_3030_3035') and not feeder.onCableLateral('transformer.t_3052') and sum(feeder.onCableLateral(head) for head in feeder.topology().lateralHeads()) == 17
    cableFuse = _portfolio('cable', model.ProtectiveDevice('cable', 'fuse', 'line.l_2021_2022', 3000, 0, 30, 0, feeder, 'a new fuse on a cable lateral')).state(feeder)
    cableLoads = set(feeder.loadsBelowElement('line.l_2021_2022'))
    cableBlink = zones.status(model.Outage('cm', 'line.l_2024_2025', 2, 'equipment', 1.0, 'test'), cableFuse)
    cableFault = zones.status(model.Outage('cp', 'line.l_2024_2025', 240, 'equipment', 1.0, 'test'), cableFuse)
    assert cableBlink.minutes == {l: 60.0 for l in cableLoads} and cableBlink.trips == 1 and cableBlink.device == 'l_2021_2022' and cableFault.minutes == {l: 240.0 for l in cableLoads}
    assert zones.status(rateBlink, base).minutes == blowing.status(rateBlink, base).minutes and zones.status(rateBlink, base).trips == 1
    # A breaker or recloser at least 80% of whose own zone is cable does not reclose (Feeder.recloses). The tests' breakers
    # reclose, their own zones 42.4, 47.9 and 56.5% cable, as do the breakers the model assumes on the bare circuit, their
    # feeders 44.5, 57.1 and 65.8% cable. A new recloser at the head of the all-cable lateral l_3053_3055 does not, so a
    # temporary fault below it locks it out, its 12 loads out for the manual switching time and one crew trip, where one on
    # the overhead lateral l_3008_3009 recloses and blinks only its own 4 loads. A fuse below the recloser that does not
    # reclose blows on a temporary fault below the fuse instead of being saved. A sectionalizer below it leaves the recloser's
    # zone out for the manual switching time on a permanent fault below the sectionalizer, where a breaker that recloses
    # blinks its zone (the sectionalizer at l_3080_3082, above), and without a manual switching time a lockout is an error.
    assert [round(feeder.cableShare(head, feeder.devices), 3) for head in ('line.cb_101', 'line.cb_201', 'line.cb_301')] == [0.424, 0.479, 0.565]
    assert all(feeder.recloses(head, feeder.devices) for head in ('line.cb_101', 'line.cb_201', 'line.cb_301')) and not feeder.recloses('line.cb_202', feeder.devices)
    plain = model.Feeder(feeder.tree)
    assert [round(plain.cableShare(head, plain.devices), 3) for head in plain.assumedBreakers] == [0.445, 0.571, 0.658] and all(plain.recloses(head, plain.devices) for head in plain.assumedBreakers)
    cableRecloser = model.ProtectiveDevice('c', 'recloser', 'line.l_3053_3055', 30000, 0, 30, 0, feeder, 'a new recloser on a cable lateral')
    lockState = _portfolio('lock', cableRecloser).state(feeder)
    overheadState = _portfolio('overhead', model.ProtectiveDevice('o', 'recloser', 'line.l_3008_3009', 30000, 0, 30, 0, feeder, 'a new recloser on an overhead lateral')).state(feeder)
    assert not lockState.recloses('line.l_3053_3055') and feeder.cableShare('line.l_3053_3055', lockState.devices) == 1.0 and overheadState.recloses('line.l_3008_3009') and lockState.recloses('line.cb_301')
    locked = zones.status(model.Outage('lk', 'line.l_3056_3057', 2, 'wildlife', 1.0, 'test'), lockState)
    assert locked.minutes == {l: 60.0 for l in feeder.loadsBelowElement('line.l_3053_3055')} and len(locked.minutes) == 12 and locked.trips == 1 and locked.device == 'l_3053_3055'
    assert zones.status(model.Outage('ov', 'line.l_3009_3010', 2, 'wildlife', 1.0, 'test'), overheadState).minutes == {l: 2.0 for l in feeder.loadsBelowElement('line.l_3008_3009')}
    underLock = _portfolio('under', cableRecloser, model.ProtectiveDevice('f', 'fuse', 'line.l_3055_3062', 3000, 0, 30, 0, feeder, 'a fuse below it')).state(feeder)
    assert zones.status(model.Outage('uf', 'line.l_3063_3064', 2, 'wildlife', 1.0, 'test'), underLock).minutes == {l: 60.0 for l in feeder.loadsBelowElement('line.l_3055_3062')}
    sectioned = _portfolio('sect', cableRecloser, model.ProtectiveDevice('s', 'sectionalizer', 'line.l_3055_3062', 15000, 0, 30, 0, feeder, 'a sectionalizer below it')).state(feeder)
    sectionFault, sectionLoads3062 = model.Outage('sf', 'line.l_3063_3064', 240, 'equipment', 1.0, 'test'), set(feeder.loadsBelowElement('line.l_3055_3062'))
    lockedOut = zones.status(sectionFault, sectioned)
    assert lockedOut.minutes == {**{l: 60.0 for l in set(feeder.loadsBelowElement('line.l_3053_3055')) - sectionLoads3062}, **{l: 240.0 for l in sectionLoads3062}} and lockedOut.trips == 1
    # A service transformer's failure, such as the failure rates' wildlife row's. A permanent one takes out only the loads
    # below the transformer's fuse for the repair. A temporary one blinks the zone of the nearest reclosing device above it
    # under fuse saving (cb_301's on feeder 3), and under fuse blowing with failure rates it blows the transformer's fuse.
    animal, blinkAtTransformer = (model.Outage(f'w{k}', 'transformer.t_3052', minutes, 'wildlife', 0.001, model.RateModel.name, types={'transformer.t_3052': 'service_transformer'}) for k, minutes in ((1, 300.0), (2, 1.0)))
    assert feeder.isServiceTransformer('transformer.t_3052') and zones.status(animal, base).minutes == {l: 300.0 for l in feeder.loadsBelowElement('transformer.t_3052')}
    assert zones.status(animal, base).device == 't_3052' and set(zones.status(blinkAtTransformer, base).minutes) == set(feeder.loadsBelowElement('line.cb_301'))
    assert blowing.status(blinkAtTransformer, base).minutes == {l: 60.0 for l in feeder.loadsBelowElement('transformer.t_3052')} and blowing.status(blinkAtTransformer, base).trips == 1
    # The reclosing blinks. A permanent fault below the circuit's own line fuse at l_3107_3140 takes out the fuse's loads for
    # the repair, and breaker cb_301 trips first, so the rest of its zone blinks for BLINK_MINUTES, 2 seconds, the first
    # reclose of a line recloser. That happens with a record
    # under either setting, which leaves the circuit's own fuses as they behaved. Under failure rates the fuse blows first
    # under either setting, since its lateral is all cable (UNDERGROUND_SHARE), so nobody else is out. A service transformer's
    # fuse blinks nobody (above, a permanent failure at t_3052 takes out only its loads).
    fuseLoads, zoneLoads = set(feeder.loadsBelowElement('line.l_3107_3140')), set(feeder.loadsBelowElement('line.cb_301'))
    recorded, rated = model.Outage('p', 'line.l_3140_3148', 240, 'vegetation', 1.0, 'test'), model.Outage('pr', 'line.l_3140_3148', 240, 'vegetation', 1.0, model.RateModel.name)
    blinked = {**{l: model.BLINK_MINUTES for l in zoneLoads - fuseLoads}, **{l: 240.0 for l in fuseLoads}}
    assert model.BLINK_MINUTES == 2.0 / 60.0 and fuseLoads < zoneLoads and all(engine.status(recorded, base).minutes == blinked for engine in (zones, blowing))
    assert all(engine.status(rated, base).minutes == {l: 240.0 for l in fuseLoads} for engine in (zones, blowing)) and zones.status(recorded, base).device == 'l_3107_3140'
    # A new sectionalizer at l_3080_3082 opens on a permanent fault below it, while cb_301 above it trips, under either setting.
    sectionalized = _portfolio('s', model.ProtectiveDevice('s', 'sectionalizer', 'line.l_3080_3082', 15000, 0, 30, 0, feeder, 'a new sectionalizer')).state(feeder)
    sectionLoads = set(feeder.loadsBelowElement('line.l_3080_3082'))
    opened = {**{l: model.BLINK_MINUTES for l in zoneLoads - sectionLoads}, **{l: 240.0 for l in sectionLoads}}
    fault = model.Outage('q', 'line.l_3082_3107', 240, 'unknown', 1.0, 'test')
    assert all(engine.status(fault, sectionalized).minutes == opened for engine in (zones, blowing)) and zones.status(fault, sectionalized).device == 'l_3080_3082'
    # On the circuit without the tests' devices, the breaker the model assumes at cb_301 is the nearest reclosing device above
    # a new fuse on an overhead lateral, so it trips first and feeder 3 blinks, the other feeders seeing nothing.
    bare = model.Feeder(feeder.tree)
    bareFused = _portfolio('f', model.ProtectiveDevice('f', 'fuse', 'line.l_3015_3018', 3000, 0, 30, 0, bare, 'a new lateral fuse')).state(bare)
    bareLateral = set(bare.loadsBelowElement('line.l_3015_3018'))
    assert model.ZoneExtent(bare, 60.0).status(model.Outage('b', 'line.l_3019_3020', 240, 'vegetation', 1.0, 'test'), bareFused).minutes == {**{l: model.BLINK_MINUTES for l in bare.loadsBelowElement('line.cb_301')
        if l not in bareLateral}, **{l: 240.0 for l in bareLateral}} and not bare.onCableLateral('line.l_3015_3018')
    # The power flow of the circuit as uploaded, which work() runs before anything else (checkCircuit). iowa240 solves in 2
    # iterations, its buses between 0.995 and 1.021 pu and its capacitors the most loaded, at 76% of their normal rating, so
    # it gets no warning. With every load six times as large it still solves, in 11 iterations, and the warning names 10 of
    # the 12 buses below 0.95 pu and 10 of the 38 elements above their normal rating, the farthest out first. A line code the
    # circuit lacks, which OpenDSS's runner would only print, stops the run.
    checked = model.PowerFlowExtent(feeder, workDir, 60.0).checkCircuit()
    assert {k: (round(v, 3) if isinstance(v, float) else v) for k, v in checked.items()} == {'iterations': 2, 'raised': None, 'lowPu': 0.995, 'highPu': 1.021, 'loaded': 'Capacitor.CAP_201',
        'loadedPct': 75.54, 'warnings': []}
    # The solve's files, the circuit and its two exports, go into the inner directory of the tie checks (TIE_CHECK_DIR), made
    # when the first is written, and none into the directory itself.
    assert {'tiecheck_base.dss', 'tiecheck_base_voltages.csv', 'tiecheck_base_capacity.csv'} <= {path.name for path in (workDir / model.TIE_CHECK_DIR).iterdir()}
    assert not any(workDir.glob('tiecheck_*'))
    heavyLoads = model.Feeder(_edited(feeder.tree, {f'load.{l}': {'kw': str(6 * float(feeder.loads[l]['ob']['kw']))} for l in feeder.loads}))
    heavyCheck = model.PowerFlowExtent(heavyLoads, workDir, 60.0).checkCircuit()
    assert heavyCheck['iterations'] == 11 and len(heavyCheck['warnings']) == 1 and heavyCheck['warnings'][0].startswith('The circuit as uploaded solves in OpenDSS, but 12 of its buses are '
        'outside 0.95 to 1.05 pu, ANSI C84.1\'s Range A for normal operation (t_bus3109_l at 0.906 pu, t_bus3097_l at 0.924 pu, ')
    assert 'and 2 more) and 38 elements carry more than 100% of their normal rating (Transformer.T_3002 at 249%, ' in heavyCheck['warnings'][0] and heavyCheck['warnings'][0].endswith(
        'and 28 more). The outages are simulated on the circuit as it is, so check it in the circuit editor.')
    _raises(['OpenDSS cannot solve the circuit as uploaded (OpenDSS reports "Line.l_3038_3039.LineCode: LineCode object "no_such_code" not found.', 'Fix the circuit in the circuit editor.'],
        model.PowerFlowExtent(model.Feeder(_edited(feeder.tree, {'line.l_3038_3039': {'linecode': 'no_such_code'}})), workDir, 60.0).checkCircuit)
    # A circuit that does not converge at its own limits gets them raised to 50 iterations a solution and 200 control rounds
    # in the model's working copy, the tree the Feeder reads, by set commands at its end, which every later solve copies,
    # with a warning. iowa240 held to one iteration converges in 2 with them. One that still does not converge stops the run,
    # as iowa240 does with a capacitor control set to switch its capacitor on above the voltage that switches it off, which
    # OpenDSS reports as its control rounds exceeded.
    last = 1 + max(i for i, ob in enumerate(feeder.tree) if ob.get('!CMD') == 'new')
    capped = model.Feeder(_edited(feeder.tree, insert=[{'!CMD': 'set', 'maxiterations': '1'}], at=last))
    raisedCheck = model.PowerFlowExtent(capped, workDir, 60.0).checkCircuit()
    assert raisedCheck['raised'] == {'maxiterations': 50, 'maxcontroliter': 200} and raisedCheck['iterations'] == 2 and capped.tree[-2:] == [{'!CMD': 'set', 'maxiterations': '50'},
        {'!CMD': 'set', 'maxcontroliter': '200'}] and capped.tree[-3] == model._dssComment('The model raises OpenDSS\'s limits, since the circuit does not converge at its own.')
    assert raisedCheck['warnings'] == ['The circuit\'s power flow does not converge in OpenDSS at its own limits of 1 iteration a solution and 10 control rounds (it stops after 1 '
        'iteration), as when regulator and capacitor controls keep adjusting, so the model raises them to 50 iterations and 200 control rounds in its own solves and in the upgraded '
        'circuit file, where it converges in 2 iterations. The uploaded circuit is unchanged.']
    hunting = {'!CMD': 'new', 'object': 'capcontrol.hunt', 'capacitor': 'cap_201', 'element': 'line.cb_201', 'terminal': '1', 'type': 'voltage', 'ptratio': '66.395', 'onsetting': '130',
        'offsetting': '110', 'delay': '0', 'delayoff': '0', 'deadtime': '0'}
    _raises(['The circuit\'s power flow does not converge in OpenDSS at its own limits of 15 iterations a solution and 10 control rounds, or at the 50 iterations and 200 control '
        'rounds the model raises them to (it stops after', 'so the model cannot simulate outages on it. Fix the circuit in the circuit editor.'],
        model.PowerFlowExtent(model.Feeder(_edited(feeder.tree, insert=[hunting], at=last)), workDir, 60.0).checkCircuit)
    # The power-flow check passes this tie, in zone and in downstream mode, its emergency limits by default 0.917 pu and 100%
    # of each element's emergency rating. It refuses a tie 100 miles long when the restored loads must stay at 0.99 per unit
    # (the short tie leaves them at 0.997 at twice their load, its crew closing it), and any tie when nothing may be loaded
    # past 1% of its emergency rating.
    powerflow = model.PowerFlowExtent(feeder, workDir, 60.0)
    assert all(powerflow.status(tie2, tieState).minutes[l] == 120 for l in beyond) and powerflow.runs == 1 and powerflow.name == 'zones+powerflow'
    assert (powerflow.minRestoredPu, powerflow.maxLoadingPct) == (0.917, 100.0) == (model.readInputs(model.defaultInputs())['minRestoredPu'], model.readInputs(model.defaultInputs())['maxLoadingPct'])
    downflow = model.PowerFlowExtent(feeder, workDir, 60.0, useProtection=False)
    downStatus, strictStatus = downflow.status(tie2, tieState), model.PowerFlowExtent(feeder, workDir, 60.0, minRestoredPu=0.99).status(tie2, tieState)
    assert downflow.name == 'downstream+powerflow' and downflow.runs == 1 and all(downStatus.minutes[l] == 120 for l in beyond) and all(strictStatus.minutes[l] == 120 for l in beyond)
    longCandidate = _portfolio('long', model.TieSwitch('long', 'tie', None, 1, 0, 30, 0, feeder, 'a tie 100 miles long', buses=('bus2026', 'bus3001'), lengthFt=528000))
    longTie = longCandidate.state(feeder)
    refused = model.PowerFlowExtent(feeder, workDir, 60.0, minRestoredPu=0.99).status(tie2, longTie)
    assert all(refused.minutes[l] == 300 for l in beyond) and any('pu (minimum 0.99)' in note for note in refused.notes), refused.notes
    # Range B. The 100-mile tie with its switches remote controlled, so that the branch keeps its normal load, leaves its
    # lowest load bus at 0.903 pu, which a limit of 0.9 passes and the default, the bottom of ANSI C84.1 Range B, refuses.
    longRemote = _portfolio('long remote', *longCandidate.upgrades, model.TieRemoteControl('l', 'automation', None, 15000, 0, 15, 0, feeder, 'remote control of the tie', tieKey=longTie.ties[-1]['key'],
        buses=longTie.ties[-1]['vertices'], minutes=2.0), model.Automation('l', 'automation', 'line.cb_202', 15000, 0, 15, 0, feeder, 'remote control of cb_202', minutes=2.0)).state(feeder)
    assert all(model.PowerFlowExtent(feeder, workDir, 60.0, minRestoredPu=0.9).status(tie2, longRemote).minutes[l] == 4 for l in beyond)
    rangeB = model.PowerFlowExtent(feeder, workDir, 60.0).status(tie2, longRemote)
    assert all(rangeB.minutes[l] == 300 for l in beyond) and any('pu (minimum 0.917).' in note for note in rangeB.notes), rangeB.notes
    tight = model.PowerFlowExtent(feeder, workDir, 60.0, maxLoadingPct=1.0).status(tie2, tieState)
    assert all(tight.minutes[l] == 300 for l in beyond) and any('of its emergency rating (maximum 1%)' in note for note in tight.notes), tight.notes
    # Cold-load pickup in the power flow. The manual tie picks the branch up at twice its loads' power, which takes service
    # transformer t_2040 below cb_202 to 38% of its emergency rating, 52% of its normal one, so a 45% limit passes it, as a
    # limit on the normal rating would not, and a 30% limit refuses it, while the tie with remote control picks the branch up at
    # its normal load, t_2040 at its 19% from before the outage, and passes.
    assert all(model.PowerFlowExtent(feeder, workDir, 60.0, maxLoadingPct=45.0).status(tie2, tieState).minutes[l] == 120 for l in beyond)
    coldFlow = model.PowerFlowExtent(feeder, workDir, 60.0, maxLoadingPct=30.0)
    coldStatus, warmStatus = coldFlow.status(tie2, tieState), coldFlow.status(tie2, tieFull.state(feeder))
    assert all(coldStatus.minutes[l] == 300 for l in beyond) and any('transformer.t_2040 would carry 38% of its emergency rating (maximum 30%) with the branch\'s loads at 2 times their power for cold-load pickup '
        'since the restoration comes more than 30 minutes after the outage starts.' in note for note in coldStatus.notes), coldStatus.notes
    assert all(warmStatus.minutes[l] == 4 for l in beyond) and coldFlow.runs == 2
    # A tie check whose power flow does not settle refuses the restoration, with a note. Held to 1 iteration a solution after
    # its own solve, which converges in 2, the circuit's tie check does not converge, and with a capacitor control that switches
    # its capacitor on above the voltage that switches it off, OpenDSS reports its control rounds exceeded. Any other error
    # OpenDSS reports in a tie check stops the run, such as a new tie on a line code the circuit lacks, a bad edit of the
    # model's own.
    def settling(edit):
        held = _protected(copy.deepcopy(feeder.tree))
        flow = model.PowerFlowExtent(held, workDir, 60.0)
        flow.checkCircuit()
        held.tree.append(edit)
        status = flow.status(tie2, _candidates(held, workDir, TEST_USER_TIE)['custom user upgrade 1'].state(held))
        assert all(status.minutes[l] == 300 for l in beyond) and flow.runs == 1, status.notes
        return status.notes
    assert settling({'!CMD': 'set', 'maxiterations': '1'}) == ['Tie tie_bus2026_bus3001 cannot pick up the loads below cb_202, since its power flow does not converge within the 1 '
        'iteration a solution OpenDSS allows.']
    hunted = settling({'!CMD': 'new', 'object': 'capcontrol.hunt', 'capacitor': 'cap_201', 'element': 'line.cb_201', 'terminal': '1', 'type': 'voltage', 'ptratio': '66.395', 'onsetting': '130',
        'offsetting': '110', 'delay': '0', 'delayoff': '0', 'deadtime': '0'})
    assert len(hunted) == 1 and hunted[0].startswith('Tie tie_bus2026_bus3001 cannot pick up the loads below cb_202: the power flow failed (OpenDSS reports "') and 'max control iterations exceeded' in hunted[0].lower()
    badTie = candidates['Feeder 2 to 3 tie'].state(feeder)
    badTie.ties[-1]['linecode'] = 'no_such_code'
    _raises(['OpenDSS cannot carry out a command of tie check 0, the circuit with l_2003_2004 failed, cb_202 open and the new tie from bus2026 to bus3001 closed (OpenDSS reports "',
        'no_such_code', '"). The error is in the circuit or in the model\'s edit of it, so the run stops. The tie check\'s circuit is tiecheck_0.dss in runtime/tiecheck. Check the circuit '
        'in the circuit editor, and if it is right, report the error with the run\'s inputs.'], model.PowerFlowExtent(feeder, workDir, 60.0).status, tie2, badTie)
    # An existing normally open tie closes after the manual switching time, or the automated time once a candidate automates
    # it (its switch carries no power, but can be automated), each after the opening of cb_202 in the same time.
    assert [t['element'] for t in model.NetworkState(tied).ties] == ['line.tie_2026_3001']
    assert all(model.ZoneExtent(tied, 60.0).status(tie2, model.NetworkState(tied)).minutes[l] == 120 for l in beyond) and all(model.ZoneExtent(tied, 1440.0).status(tie2, model.NetworkState(tied)).minutes[l] == 300 for l in beyond)
    # The tie with the remote control of its switch and of cb_202, one of the model's mixes of it.
    automated = _portfolio('a', model.TieRemoteControl('a', 'automation', 'line.tie_2026_3001', 15000, 0, 15, 0, tied, 'remote control of the tie', minutes=2.0),
        model.Automation('a', 'automation', 'line.cb_202', 15000, 0, 15, 0, tied, 'automate cb_202', minutes=2.0))
    assert all(model.ZoneExtent(tied, 60.0).status(tie2, automated.state(tied)).minutes[l] == 4 for l in beyond) and model.ZoneExtent(tied, 60.0).status(tie2, automated.state(tied)).trips == 0
    tiedFlow = model.PowerFlowExtent(tied, workDir, 60.0)
    assert all(tiedFlow.status(tie2, automated.state(tied)).minutes[l] == 4 for l in beyond) and tiedFlow.runs == 1
    # Each tie check's circuit and exports go into the inner directory too, tiecheck_0 and on, and none into the directory itself.
    assert {'tiecheck_0.dss', 'tiecheck_0_voltages.csv', 'tiecheck_0_capacity.csv', 'tiecheck_1.dss'} <= {path.name for path in (workDir / model.TIE_CHECK_DIR).iterdir()} and not any(workDir.glob('tiecheck_*'))
    # Failures that happen together: both feeders are out, and the tie from feeder 2 to feeder 3 cannot restore the loads
    # beyond cb_202 while its far end, on feeder 3's trunk, is in the other fault's section.
    both = model.Outage('b', ['line.l_2003_2004', 'line.l_3030_3035'], 300, 'wind_ice_heat', 1.0, 'test')
    status = zones.status(both, tieState)
    assert set(status.minutes) == set(feeder.loadsBelowElement('line.cb_201')) | set(feeder.loadsBelowElement('line.cb_301')) and all(status.minutes[l] == 300 for l in beyond) and 'cb_201' in status.device and 'cb_301' in status.device
    # The status table and its matrix form.
    status = model.LoadStatus([('a', 0, 90), ('b', 30, 45), ('b', 120, 240), ('c', 0, 0)])
    assert status.minutes == {'a': 90.0, 'b': 135.0} and list(status.table()['minutes']) == [90.0, 15.0, 120.0]
    matrix = status.toMatrix(60.0, 240.0, ['a', 'b', 'c'])
    assert matrix['a'].tolist() == [0, 0, 1, 1] and matrix['b'].tolist() == [1, 1, 0, 0] and matrix['c'].tolist() == [1, 1, 1, 1]
    assert model.LoadStatus.fromMatrix(matrix, 60.0).minutes == {'a': 120.0, 'b': 120.0} and model.LoadStatus.fromMatrix(status.toMatrix(15.0, 240.0), 15.0).rows == [('a', 0.0, 90.0), ('b', 30.0, 45.0), ('b', 120.0, 240.0)]
    return zones, beyond


def _testCosts(feeder, customers, history, costs, workDir):
    ''' Indices against outageCost.stats, the damage functions against ICE Calculator 2's documented example, the customers'
	cost (the damage function, or a load's own costs), the four business classes' prices, the utility's costs, outage
	credits, and indices by hand. '''
    from omf.models import outageCost
    # The same record through both: one customer per load, five-minute threshold, three calendar years. At the longest Manual
    # Switching Time, 1440 minutes, which no outage of the record reaches, every load an outage cuts off stays out for the
    # whole outage, which is how outageCost counts each row's meters. The meters of each outage are the loads the model cuts
    # off. outageCost counts every row, so the two-span outage's second row is left out of its copy.
    unswitched = model.ZoneExtent(feeder, 1440.0)
    cutOff = {e.id: ' '.join(sorted(unswitched.status(e, model.NetworkState(feeder)).minutes)) for e in history}
    record = pd.read_csv(bundledFile(model.TEST_OUTAGES), dtype={'outage_id': str}).drop_duplicates('outage_id').rename(columns={'outage_start': 'Start', 'outage_end': 'Finish'})
    record['Meters Affected'] = record['outage_id'].map(cutOff)
    saidi, saifi, caidi, asai, maifi = outageCost.stats(record, 300, int(customers.total))
    t = model.Evaluator(feeder, customers, history, unswitched, costs, 0.07, 20).existingResult().totals
    assert customers.total == 194 and all(cutOff.values()) and abs(t['saidi'] - saidi) < 1e-4 and abs(t['saifi'] - saifi) < 1e-4 and abs(t['maifi'] - maifi) < 1e-4 and abs(t['caidi'] - caidi) < 1e-3 and abs(t['asai'] - asai) < 1e-5, (t, saidi, saifi, caidi, asai, maifi)
    # The index function by hand: 10 customers out 100 minutes twice a year, 5 customers blinking once a year, 50 served.
    table = pd.DataFrame({'minutes': [100.0, 2.0], 'customers': [10.0, 5.0], 'outages_per_year': [2.0, 1.0]})
    index = reliabilityIndices(table, 50.0, 5.0)
    assert index['saifi'] == 0.4 and index['saidi'] == 40 and index['caidi'] == 100 and index['maifi'] == 0.1 and abs(index['asai'] - (1 - 40 / 525600)) < 1e-15
    assert reliabilityIndices(table, 50.0, 1.0)['saifi'] == 0.5 and reliabilityIndices(table.iloc[:0], 50.0)['asai'] == 1.0
    # The damage functions against the ICE Calculator API documentation's example: its California + Washington lookup table
    # and a 120-minute interruption give $10.93 per home and $4,854.08 per business (interruption.2.2.0). The business has the
    # documented industry mix (shares, not one flag) and no advance warning.
    caWa = {'backupGeneration': 0.1786, 'recentInterruption': 0.7565, 'workFromHome': 0.3969, 'healthConditions': 0.2113, 'gdpPerCapita': 107634.7,
        'income50To100k': 0.2485, 'income100To150k': 0.1813, 'incomeOver150k': 0.3189, 'weekday': 0.7143, 'offHours': 0.2949, 'advancedWarning': 0.0,
        'healthCare': 0.1163, 'manufacturing': 0.0725, 'education': 0.0315, 'retail': 0.1469}
    assert abs(model.DamageFunction.residentialDollars(120, 7164.89, caWa) - 10.93) < 0.01 and abs(model.DamageFunction.nonResidentialDollars(120, 89056.43, caWa, 0.2314) - 4854.08) < 1.0
    # The report's modeled results (2025 $): a 1.08 kW home $1.83 / $10.91 / $26.62 / $56.66 at momentary, 2, 8 and 24 hours,
    # which the national shares reproduce within 5% at 9,468 kWh a year; a business $548 / $3,571 / $7,708 / $13,878, an
    # average over respondents of every size, which one 89,056 kWh business (the tool's California-Washington average) lands
    # within 15% of from 2 hours up (its momentary value sits higher, as a single customer's does).
    damage = model.DamageFunction(customers, 1.0, 0.12)
    for minutes, home in ((5, 1.83), (120, 10.91), (480, 26.62), (1440, 56.66)):
        assert abs(damage.perCustomer('residential', 9468, minutes) / home - 1) < 0.05, (minutes, damage.perCustomer('residential', 9468, minutes))
    for minutes, firm in ((120, 3571), (480, 7708), (1440, 13878)):
        assert abs(damage.perCustomer('other_business', 89056, minutes) / firm - 1) < 0.15, (minutes, damage.perCustomer('other_business', 89056, minutes))
    # Priced per interruption and monotone in duration: two one-hour interruptions cost more than one two-hour one; a blink is
    # priced as 5 minutes; past 24 hours the curve keeps rising at its 24-hour slope in log duration; nothing at zero length.
    home = lambda m: damage.perCustomer('residential', 9468, m)
    assert 2 * home(60) > home(120) > home(60) > home(5) == home(1) > 0 and home(0) == 0 and home(1440) < home(2880) < home(1440) * 2 and abs(home(1441) / home(1440) - 1) < 1e-3
    firm = lambda cls, m, kwh=162700: damage.perCustomer(cls, kwh, m)
    assert firm('other_business', 2880) > firm('other_business', 1440) > firm('other_business', 480) > firm('other_business', 5) > 0
    # Industry flags and size: manufacturing and health care cost more than other businesses at the same size; retail is likelier
    # to report a cost and education less; a bigger business costs more.
    assert firm('manufacturing', 240) > firm('other_business', 240) and firm('health_care', 240) > firm('other_business', 240) and firm('retail', 240) > firm('other_business', 240) > firm('education', 240)
    assert firm('other_business', 240, 1e6) > firm('other_business', 240, 1e5)
    # The outage sets weekday, hour and warning: a weekday business-hours outage costs more than a Sunday night one, and a
    # scheduled outage (advance warning) less than an unplanned one; homes do not change.
    monday = model.Outage('w', 'line.l_2026_2027', 240, 'wind_ice_heat', 1.0, 'test', start=datetime.datetime(2024, 6, 3, 10))
    sunday = model.Outage('s', 'line.l_2026_2027', 240, 'wind_ice_heat', 1.0, 'test', start=datetime.datetime(2024, 6, 2, 22))
    planned = model.Outage('p', 'line.l_2026_2027', 240, 'scheduled', 1.0, 'test', start=datetime.datetime(2024, 6, 3, 10))
    business = lambda outage=None: damage.perCustomer('other_business', 162700, 240, outage)
    assert business(monday) > business() > business(sunday) and business(planned) < business(monday)
    assert damage.perCustomer('residential', 9468, 240, monday) == damage.perCustomer('residential', 9468, 240, sunday) == damage.perCustomer('residential', 9468, 240)
    # A load's price: one customer x the function for its class and annual kWh x the multiplier.
    kwh = customers.rows['load_1003']['annual_kwh']
    assert abs(damage.dollars('load_1003', 90) - damage.perCustomer(customers.rows['load_1003']['class'], kwh, 90)) < 1e-9 and abs(model.DamageFunction(customers, 2.0).dollars('load_1003', 90) - 2 * damage.dollars('load_1003', 90)) < 1e-9
    # The customers' cost of a load without costs of its own is the damage function: one customer per load.
    own = model.CustomerCost(customers, feeder, damage)
    kw = feeder.loads['load_1003']['avg_kw']
    assert own.dollars('load_1003', 90) == damage.dollars('load_1003', 90) and own.dollars('load_1004', 90, monday) == own.damage.dollars('load_1004', 90, monday)
    # A load's own costs (input_customers.csv): both are the whole price, with no damage function and no multiplier; one alone
    # replaces its part of the damage function's price, the 5-minute price standing for the interruption and the rest for its
    # length; the multiplier scales the damage-function parts only. A blink with cost_per_interruption alone costs exactly it.
    priced = model.Customers(feeder, _written(workDir / 'customers_costs.csv', 'load_name,cost_per_interruption,value_of_lost_load\nload_1003,25000,50\nload_1004,25000,\nload_1005,,50\n'))
    for multiplier in (1.0, 2.0):
        ice = model.DamageFunction(priced, multiplier)
        cost = model.CustomerCost(priced, feeder, ice)
        for minutes, outage in ((90, None), (240, monday), (3, sunday)):
            hours = minutes / 60.0
            assert abs(cost.dollars('load_1003', minutes, outage) - (25000 + 50 * feeder.loads['load_1003']['avg_kw'] * hours)) < 1e-9
            assert abs(cost.dollars('load_1004', minutes, outage) - (25000 + ice.dollars('load_1004', minutes, outage) - ice.dollars('load_1004', 5, outage))) < 1e-9
            assert abs(cost.dollars('load_1005', minutes, outage) - (ice.dollars('load_1005', 5, outage) + 50 * feeder.loads['load_1005']['avg_kw'] * hours)) < 1e-9
            assert cost.dollars('load_1006', minutes, outage) == ice.dollars('load_1006', minutes, outage) > 0
        assert cost.dollars('load_1004', 3) == 25000
    assert model.DamageFunction(priced, 2.0).dollars('load_1005', 90) == 2 * model.DamageFunction(priced, 1.0).dollars('load_1005', 90)
    # The four business classes on the circuit, given four of its three-phase loads by a customers file with no costs of its
    # own, as a user's file gives them, each load priced for a 120-minute interruption by its class's damage function.
    classed = model.Customers(feeder, _written(workDir / 'customers_classes.csv', 'load_name,customer_class\nload_1003,retail\nload_1004,manufacturing\nload_1005,health_care\n'
        'load_1008,education\n'))
    classedCost = model.CustomerCost(classed, feeder, model.DamageFunction(classed))
    classedLoads = ('load_1003', 'load_1004', 'load_1005', 'load_1008')
    assert [classed.rows[load]['class'] for load in classedLoads] == ['retail', 'manufacturing', 'health_care', 'education']
    assert [round(classedCost.dollars(load, 120), 2) for load in classedLoads] == [6013.11, 4272.63, 3495.85, 4214.6]
    # The utility: margin on the energy not sold, and materials for each failed component by its type in a sustained outage
    # (the evaluator counts the repair crews' hours and prices them in close()).
    utility = model.UtilityCost(feeder, 0.03, 100, {'overhead_line': 500, 'service_transformer': 50}, 5.0, manualMinutes=60.0)
    storm = model.Outage('s', ['line.l_2026_2027', 'transformer.t_3052'], 240, 'wind_ice_heat', 1.0, 'test')
    blink = model.Outage('m', 'line.l_2026_2027', 3, 'wind_ice_heat', 1.0, 'test')
    assert abs(utility.margin('load_1003', 120) - 0.03 * kw * 2) < 1e-12 and utility.repair(storm) == 550 and utility.repair(blink) == 0
    # Restoration crews cost the crew rate for the manual switching time of each trip, and none at a Manual Switching Time of 0.
    assert utility.restoration(3) == 300 and model.UtilityCost(feeder, 0.03, 100, manualMinutes=0.0).restoration(3) == 0
    # buildCosts prices each component type by its own Materials per Repair input, the service transformer, the substation
    # transformer and the voltage regulator each by its own, so an outage of one of each costs the three inputs together.
    assert costs.utility.materials == {'overhead_line': 200.0, 'underground_line': 600.0, 'service_transformer': 2400.0, 'substation_transformer': 80000.0,
        'voltage_regulator': 8000.0, 'switch': 3700.0, 'load': 150.0} and list(costs.utility.materials) == list(model.COMPONENT_TYPES)
    typed = model.buildCosts(model.readInputs({**model.defaultInputs(), 'materialsServiceTransformer': '1', 'materialsSubstationTransformer': '20', 'materialsVoltageRegulator': '300'}), customers, feeder).utility
    threeKinds = model.Outage('k', ['transformer.t_3052', 'transformer.sub_xfmr', 'transformer.sub_regulator_a'], 240, 'equipment', 1.0, 'test')
    assert [feeder.componentType(e) for e in threeKinds.elements] == list(model.TRANSFORMER_TYPES) and typed.repair(threeKinds) == 321 and costs.utility.repair(threeKinds) == 90400
    # A price cached for a repeated interruption is the price: a Monday 10:00 outage is on a weekday, in business hours.
    assert damage.perCustomer('retail', 162700, 240, monday) == damage.price('retail', 162700, 240, (True, True), False) and damage.cachedPrice.cache_info().currsize > 0
    assert damage.perCustomer('retail', 162700, 240, planned) == damage.price('retail', 162700, 240, (True, True), True) != damage.price('retail', 162700, 240)
    # Outage credits: per customer, for each interruption longer than the set hours.
    credit = model.OutageCredit(customers, 25.0, 24.0)
    assert credit.dollars('load_1003', 25 * 60) == 25 * customers.count('load_1003') and credit.dollars('load_1003', 24 * 60) == 0 and model.OutageCredit(customers).dollars('load_1003', 1e6) == 0
    assert model.Costs(own, utility, credit, 2.25).interruption('load_1003', 1500) == (own.dollars('load_1003', 1500), utility.margin('load_1003', 1500), credit.dollars('load_1003', 1500))


def _testTopology(feeder, heavy):
    ''' The feeder's structure for placing upgrades: phases from the circuit, the backbone through the regulator
	bank, laterals and their heads, zones and their kinds, the feeders, line-work and trimming units, customer-split points,
	three-phase branch heads, loads' tap sites, lateral currents, the series and placement exclusions, and the circuits and
	buses it refuses. '''
    t = feeder.topology()
    assert t is feeder.topology()
    # Phases: from phases=, else the nonzero nodes of the first bus; the three single-phase regulators make a three-phase bank,
    # so the backbone runs from the source through them to the breakers.
    assert feeder.elements['line.l_3008_3009']['phases'] == 1 and feeder.elements['line.l_1006_1007']['phases'] == 2 and feeder.elements['line.cb_301']['phases'] == 3
    assert feeder.elements['transformer.sub_regulator_a']['phases'] == 1 and t.part['transformer.sub_regulator_a'] == 'backbone' and t.part['line.cb_301'] == 'backbone'
    assert model._dssPhases({'bus1': 'bus1003.1.2.3'}) == 3 and model._dssPhases({'bus1': 'bus3008.2.0'}) == 1 and model._dssPhases({'buses': '[a.1.2, b.1.2]'}) == 2 and model._dssPhases({'bus1': 'bus1'}) is None and model._dssPhases({'phases': '2', 'bus1': 'x.1.2.3'}) == 2
    # Backbone, laterals and service: 115 backbone elements, 27 laterals, every service transformer and nothing below it in service.
    summary = t.summary()
    assert summary == {'backbone': 115, 'laterals': 27, 'backboneZones': 7, 'lateralZones': 2, 'feeders': 3}, summary
    heads = t.lateralHeads()
    assert len(heads) == 27 and {'line.l_3015_3018', 'line.l_3118_3132', 'line.l_1006_1007', 'line.l_3053_3055'} <= set(heads) and 'line.l_3030_3035' not in heads
    assert t.lateralHead['line.l_3019_3020'] == 'line.l_3015_3018' and t.part['line.l_3030_3035'] == 'backbone' and t.part['transformer.t_3052'] == 'service'
    assert sum(1 for f in t.order if t.part[f] == 'service') == 194 and all(t.part[f] == 'service' for f in t.order if feeder.isServiceTransformer(f))
    assert all(feeder.elements[h]['phases'] < 3 and t.part[feeder.parentElement[feeder.up[h]]] == 'backbone' for h in heads)
    assert [feeder.label(s) for s in t.lateralSpans('line.l_3015_3018')] == ['l_3015_3018', 'l_3018_3019', 'l_3019_3020', 'l_3020_3021'] and abs(t.lateralFeet('line.l_3015_3018') - 1072) < 1
    # Zones: every energized element in exactly one; the breakers, the three fuses on three-phase lines and the source head
    # backbone zones, the two lateral fuses lateral zones, the 194 service transformers service zones.
    assert sum(len(v) for v in t.zones.values()) == len(feeder.up) and len(t.zones) == 9 + 194
    assert {feeder.label(h) for h in t.backboneZones() if h} == {'cb_101', 'cb_201', 'cb_301', 'l_1008_1009', 'l_2044_2053', 'l_3082_3092'} and t.backboneZones()[0] is None
    assert {feeder.label(h) for h in t.zones if t.zoneKind(h) == 'lateral'} == {'l_3107_3140', 'l_3118_3132'} and t.zoneKind('transformer.t_3052') == 'service'
    assert t.zoneHead['line.l_3038_3039'] == 'line.cb_301' and t.zoneHead['line.l_3140_3148'] == 'line.l_3107_3140' and t.zoneHead['transformer.sub_xfmr'] is None
    serviceFuses = [f for f, typ in feeder.devices.items() if typ in model.PROTECTIVE_DEVICES and f in feeder.up and feeder.isServiceTransformer(f)]
    assert t.zoneKind('line.cb_301') == 'backbone' and t.zoneKind('line.l_3118_3132') == 'lateral' and t.zoneKind(None) == 'backbone'
    assert len(serviceFuses) == 194 and all(t.zoneKind(f) == 'service' for f in serviceFuses)
    # Line-work units. A lateral span takes its whole lateral, a backbone span the backbone spans of its zone (feeder 3's trunk
    # from cb_301 to the ends, laterals and switches left out), and trimming takes these units and every overhead span of the
    # feeder too.
    unit = t.lineWorkUnit('line.l_3019_3020')
    assert unit['kind'] == 'lateral' and unit['head'] == 'line.l_3015_3018' and unit['spans'] == t.lateralSpans('line.l_3015_3018') and unit['label'] == 'lateral l_3015_3018'
    unit = t.lineWorkUnit('line.l_3030_3035')
    assert unit['kind'] == 'backbone' and unit['head'] == 'line.cb_301' and len(unit['spans']) == 45 and unit['label'] == 'backbone of zone cb_301'
    assert all(t.part[s] == 'backbone' and t.zoneHead[s] == 'line.cb_301' and t.isSpan(s) for s in unit['spans']) and abs(sum(feeder.lengthFeet(s) for s in unit['spans']) - 18530) < 1
    assert {'line.l_3030_3035', 'line.l_3038_3039', 'line.l_3001_3003'} <= set(unit['spans']) and not {'line.l_3019_3020', 'line.cb_302', 'line.l_3092_3093'} & set(unit['spans'])
    assert t.lineWorkUnit('line.l_3038_3039')['spans'] == unit['spans'] and t.lineWorkUnit('line.l_3092_3093')['head'] == 'line.l_3092_3093'
    trim = t.feederUnit('line.l_3030_3035')
    assert trim['kind'] == 'feeder' and trim['head'] == 'line.cb_301' and len(trim['spans']) == 59 and trim['label'] == 'feeder cb_301' and 'line.l_3019_3020' in trim['spans']
    assert all(feeder.componentType(s) == 'overhead_line' for s in trim['spans']) and abs(sum(feeder.lengthFeet(s) for s in trim['spans']) - 16131) < 1
    assert t.feederUnit('line.l_3019_3020')['spans'] == trim['spans'] and t.feederUnit('line.l_2026_2027')['head'] == 'line.cb_201' and len(t.feederUnit('line.l_2026_2027')['spans']) == 24
    # Feeders. The substation bus is bus1, the first bus where the circuit fans out on the way down from the source through the
    # substation transformer and the regulator bank, where cb_101, cb_201 and cb_301 leave with 15, 44 and 135 loads, so each
    # heads a feeder, breakers or not. The substation transformer above it is in no feeder and gets no whole-feeder trim, and
    # so is a load at bus1 itself.
    assert feeder.feeders() == {'heads': ['line.cb_101', 'line.cb_201', 'line.cb_301'], 'trunk': ['transformer.sub_xfmr', 'transformer.sub_regulator_a'], 'fork': 'bus1'}
    assert [len(feeder.loadsBelowElement(head)) for head in feeder.feeders()['heads']] == [15, 44, 135] and model.Feeder(feeder.tree).feeders() == feeder.feeders()
    assert feeder.feederOf('load_3132') == 'line.cb_301' and feeder.feederOf('line.cb_201') == 'line.cb_201' and feeder.feederOf('transformer.sub_xfmr') is None and t.feederUnit('transformer.sub_xfmr') is None
    atBus = model.Feeder(feeder.tree + [{'!CMD': 'new', 'object': 'load.at_bus1', 'bus1': 'bus1.1.2.3', 'phases': '3', 'kw': '10', 'kv': '13.8'}])
    assert atBus.feeders() == feeder.feeders() and atBus.feederOf('at_bus1') is None
    # Every line with customers that leaves the substation bus is a feeder, whatever its phases. A single-phase line from bus1
    # with a customer heads a fourth feeder with its own assumed breaker, so a fault on feeder 2 interrupts feeder 2's loads
    # alone. It has no three-phase line, so it has no backbone bus and no generated tie reaches it (Feeder.tieFeeders), and
    # its whole-feeder trim is its own.
    singleLines = [{'!CMD': 'new', 'object': 'line.l_1_9001', 'bus1': 'bus1.1', 'bus2': 'bus9001.1', 'phases': '1', 'linecode': 'oh_1p_type5', 'length': '800', 'units': 'ft'},
        {'!CMD': 'new', 'object': 'line.l_9001_9002', 'bus1': 'bus9001.1', 'bus2': 'bus9002.1', 'phases': '1', 'linecode': 'oh_1p_type5', 'length': '600', 'units': 'ft'},
        {'!CMD': 'new', 'object': 'load.load_9002', 'bus1': 'bus9002.1', 'phases': '1', 'kw': '10', 'kv': '7.9677'}]
    singleWarnings = []
    single = model.Feeder(feeder.tree + singleLines, singleWarnings)
    singleHeads = ['line.cb_101', 'line.cb_201', 'line.cb_301', 'line.l_1_9001']
    assert single.feeders() == {'heads': singleHeads, 'trunk': ['transformer.sub_xfmr', 'transformer.sub_regulator_a'], 'fork': 'bus1'} and single.assumedBreakers == singleHeads
    assert single.tieFeeders() == singleHeads[:3] and single.feederBuses()['line.l_1_9001'] == [] and single.topology().part['line.l_1_9001'] == 'lateral'
    assert single.topology().feederUnit('line.l_9001_9002')['spans'] == ['line.l_1_9001', 'line.l_9001_9002'] and len(single.topology().feederUnit('line.l_2026_2027')['spans']) == 24
    assert singleWarnings == ['Each feeder is assumed to have a circuit breaker where it leaves the substation. Feeders cb_101, cb_201, cb_301 and l_1_9001 have none in the circuit, so '
        'the model adds one at the head of each and writes them into the upgraded circuit file.']
    assert model.checkTieMap(single)[0] == 'Feeder l_1_9001 has no three-phase line, so no generated tie reaches it, since a tie joins the three-phase backbones of two feeders.'
    assert set(model.ZoneExtent(single, 60.0).status(model.Outage('f2', 'line.l_2026_2027', 120, 'vegetation', 1.0, 'test'), model.NetworkState(single)).minutes) <= set(single.loadsBelowElement('line.cb_201'))
    assert model.ZoneExtent(single, 60.0).status(model.Outage('s', 'line.l_9001_9002', 120, 'vegetation', 1.0, 'test'), model.NetworkState(single)).device == 'l_1_9001'
    # Past a line the backbone's first fork rules. With a 100 ft line from bus1 to a new bus0 that the three feeder heads
    # leave, the way down from the source meets the line before the circuit fans out, and the fork at bus0 makes the same three
    # feeders. A load fed from above that fork makes the circuit one feeder, as would a fork with one branch of customers (Olin
    # Barre Fault, _testGridlabd), and its whole-feeder trim covers the whole circuit, the new line too.
    pastLine = _edited(feeder.tree, {f'line.{name}': {'bus1': 'bus0.1.2.3'} for name in ('cb_101', 'cb_201', 'cb_301')},
        [{'!CMD': 'new', 'object': 'line.l_1_0', 'bus1': 'bus1.1.2.3', 'bus2': 'bus0.1.2.3', 'phases': '3', 'linecode': 'oh_3p_type1', 'length': '100', 'units': 'ft'}])
    assert model.Feeder(pastLine).feeders() == {'heads': ['line.cb_101', 'line.cb_201', 'line.cb_301'], 'trunk': ['transformer.sub_xfmr', 'transformer.sub_regulator_a', 'line.l_1_0'], 'fork': 'bus0'}
    fedAbove = model.Feeder(pastLine + [{'!CMD': 'new', 'object': 'load.above_fork', 'bus1': 'bus0.1.2.3', 'phases': '3', 'kw': '10', 'kv': '13.8'}])
    whole = fedAbove.topology().feederUnit('line.l_3030_3035')
    assert fedAbove.feeders()['heads'] == [] and fedAbove.feeders()['fork'] == 'bus0' and fedAbove.feederOf('load_3132') is None and fedAbove.topology().summary()['feeders'] == 1
    assert whole['label'] == 'the whole circuit' and whole['head'] is None and len(whole['spans']) == 7 + 24 + 59 + 1
    # Customer-split points: feeder 3's trunk at 71, 49 and 83 of its 135 loads; a small zone repeats a point and keeps one;
    # the source zone has no element with some but not all of the customers.
    assert [(feeder.label(e), f) for e, f in t.splitPoints('line.cb_301')] == [('l_3080_3082', '1/2'), ('l_3082_3107', '1/3'), ('l_3030_3031', '2/3')]
    assert [len(feeder.loadsBelowElement(e)) for e, _ in t.splitPoints('line.cb_301')] == [71, 49, 83] and len(feeder.loadsBelowElement('line.cb_301')) == 135
    assert [(feeder.label(e), f) for e, f in t.splitPoints('line.l_3082_3092')] == [('l_3092_3100', '1/2')] and t.splitPoints(None) == []
    assert all(t.part[e] == 'backbone' and t.zoneHead[e] == 'line.cb_201' for e, _ in t.splitPoints('line.cb_201')) and len(t.splitPoints('line.cb_101')) == 2
    # Three-phase branch heads.
    assert len(t.branchHeads) == 42 and {'line.l_3030_3035', 'line.l_3030_3040', 'line.l_3030_3031', 'line.cb_301'} <= set(t.branchHeads) and 'line.l_3015_3018' not in t.branchHeads
    # A load's tap sites are the backbone elements leaving the bus where its branch taps the backbone. load_3019's lateral taps
    # feeder 3's trunk at bus3015, which the trunk leaves through l_3015_3022, and load_2002 taps feeder 2's trunk at bus2002,
    # which the trunk leaves through l_2002_2003. The civic lateral taps the trunk where it ends, so it has none.
    assert t.tapSites('load_3019') == ['line.l_3015_3022'] and t.tapSites('load_2002') == ['line.l_2002_2003'] and t.tapSites('load_3132') == []
    assert all(t.part[e] == 'backbone' for l in feeder.loads for e in t.tapSites(l))
    # Lateral current: peak kW over the line-to-neutral kV at the head (7.9677 kV from the regulators), the power factor and
    # the phases; every bundled lateral is under 20 A, and five times the load on one lateral passes it.
    assert abs(feeder.kvLineToNeutral('bus3008', 'W') - 7.9677) < 1e-9 and abs(feeder.kvLineToNeutral('bus2026', 'W') - 7.9677) < 1e-9
    kw = sum(feeder.loads[l]['peak_kw'] for l in feeder.loadsBelowElement('line.l_3107_3140'))
    assert abs(t.lateralAmps('line.l_3107_3140') - kw / (7.9677 * model.LATERAL_POWER_FACTOR)) < 1e-9 and 12 < t.lateralAmps('line.l_3107_3140') < 13
    assert abs(t.lateralAmps('line.l_1006_1007') - feeder.loads['load_1007']['peak_kw'] / (7.9677 * model.LATERAL_POWER_FACTOR * 2)) < 1e-9 and max(t.lateralAmps(h) for h in heads) < model.FUSE_MAX_AMPS
    assert abs(heavy.topology().lateralAmps('line.l_3107_3108') - 5 * t.lateralAmps('line.l_3107_3108')) < 1e-9 and heavy.topology().lateralAmps('line.l_3107_3108') > model.FUSE_MAX_AMPS
    assert abs(feeder.kvLineToNeutral('eq_source_bus', 'W') - 69 / math.sqrt(3)) < 1e-9
    # The series and placement exclusions (Feeder.deviceConflict). No path holds more than four breakers, reclosers and fuses,
    # the service transformer's fuse included. Below breaker cb_301, two reclosers leave room for nothing more above a service
    # transformer, of either kind and above or below them, a sectionalizer or a switch is not counted, and a fuse on the
    # lateral holding the fuse at l_3107_3140 makes four. A sectionalizer needs a breaker or recloser above it, with only
    # sectionalizers between, and this circuit has no fault study, as a GridLAB-D circuit has none, so its breakers count as
    # tripping four times and at most three sectionalizers sit in series under one, a fourth refused below three or above
    # them. The circuit without the tests' devices has the breakers the model assumes at its feeders' heads, each counted
    # once like the tests', so a path there takes two new devices above a service transformer.
    devices = dict(feeder.devices)
    chain = {**devices, 'line.l_3030_3035': 'recloser', 'line.l_3035_3036': 'recloser'}
    fuses = {**devices, 'line.l_3107_3108': 'fuse', 'line.l_3108_3109': 'fuse'}
    bare = model.Feeder(feeder.tree)
    fourth = ('would make 4 sectionalizers in series under the breaker at cb_301, and on a circuit without a fault study that breaker counts as tripping 4 times, so with each '
        'sectionalizer counting one trip fewer than the one above it the last would have no trip left to count')
    topThree, lowThree = ({**devices, **{e: 'sectionalizer' for e in elements}} for elements in (('line.l_3080_3082', 'line.l_3082_3107', 'line.l_3107_3118'),
        ('line.l_3082_3107', 'line.l_3107_3118', 'line.l_3118_3119')))
    assert feeder.protection is None and feeder.sectionalizersAbove('line.l_3118_3119', topThree) == (['line.l_3107_3118', 'line.l_3082_3107', 'line.l_3080_3082'], 'line.cb_301')
    for circuit, there, element, kind, words in ((feeder, chain, 'line.l_3036_3037', 'recloser', 'would make 5 breakers, reclosers and fuses in series (3 above it, 1 below), more than 4'),
            (feeder, chain, 'line.l_3036_3037', 'fuse', '5 breakers, reclosers and fuses in series (3 above it, 1 below)'), (feeder, chain, 'line.l_3022_3030', 'recloser', '5 breakers, reclosers and fuses in series (1 above it, 3 below)'),
            (feeder, {**devices, 'line.l_3030_3035': 'recloser'}, 'line.l_3036_3037', 'recloser', None), (feeder, chain, 'line.l_3036_3037', 'sectionalizer', None), (feeder, chain, 'line.l_3036_3037', 'switch', None),
            (feeder, devices, 'line.l_3082_3107', 'fuse', None), (feeder, fuses, 'line.l_3082_3107', 'fuse', '5 breakers, reclosers and fuses in series (1 above it, 3 below)'),
            (feeder, devices, 'line.l_3140_3148', 'sectionalizer', 'the nearest protective device above l_3140_3148 is a fuse'), (feeder, devices, 'line.l_3080_3082', 'sectionalizer', None),
            (feeder, {}, 'line.l_3080_3082', 'sectionalizer', 'is the source'), (bare, {**bare.devices, 'line.l_3030_3035': 'recloser'}, 'line.l_3036_3037', 'recloser', None),
            (bare, {**bare.devices, 'line.l_3030_3035': 'recloser', 'line.l_3035_3036': 'recloser'}, 'line.l_3036_3037', 'recloser', '5 breakers, reclosers and fuses in series (3 above it, 1 below)'),
            (feeder, {**devices, 'line.l_3080_3082': 'sectionalizer'}, 'line.l_3082_3107', 'sectionalizer', None), (feeder, {**topThree, 'line.l_3107_3118': 'switch'}, 'line.l_3118_3119', 'sectionalizer', None),
            (feeder, topThree, 'line.l_3118_3119', 'sectionalizer', fourth), (feeder, lowThree, 'line.l_3080_3082', 'sectionalizer', fourth), (feeder, lowThree, 'line.l_3079_3080', 'sectionalizer', fourth),
            (feeder, {**devices, 'line.l_3140_3148': 'sectionalizer'}, 'line.l_3148_3149', 'sectionalizer', 'and the nearest protective device above l_3148_3149 that is not a sectionalizer is a fuse')):
        conflict = circuit.deviceConflict(there, element, kind)
        assert conflict is None if words is None else words in conflict, (element, kind, conflict)
    above, below = feeder.seriesCounts(devices)
    assert above['bus3140'] == 2 and below['bus1'] == 3 and above[feeder.source] == 0 and feeder.seriesCounts(devices)[0] is above
    assert above['bus3036'] == bare.seriesCounts(bare.devices)[0]['bus3036'] == 1 and bare.seriesCounts(bare.devices)[1]['bus1'] == 2
    # A circuit whose element gives no phases (no phases= and no bus nodes) stops the Feeder, whose feeders need the backbone,
    # and names it. A GridLAB-D feeder reads its phases letters and node voltages.
    blind = _edited(feeder.tree, {'line.l_3008_3009': {'phases': None, 'bus1': 'bus3008', 'bus2': 'bus3009'}})
    assert next(el for el in model.readOpenDss(blind).elements if el['name'] == 'l_3008_3009')['phases'] is None
    _raises(['1 elements have no phase data', 'l_3008_3009'], _protected, blind)


def _testCandidates(feeder, tied, heavy, customers, outages, workDir):
    ''' input_defaultCosts.csv with reclosers by phase count and remote control by device. The custom user upgrades file
	(its tie, remote_control and recloser rows placed by their two buses, the other nine kinds in _testCustomKinds), its two bundled rows, the tests' tie, blank and typed
	up-front costs, the warnings for a device a recloser replaces and for a row that covers several elements, every rule a
	row must follow, that the model installs exactly what the rows ask and generates nothing at their places, and the
	warning for a user's recloser past the cap of devices in series. Line work over a set of spans and the causes each kind addresses, and animal
	guards on a transformer. The generated options on the 13-outage test record, their kinds and sites, the animal guards at
	the transformers with wildlife outages, the units of the line work (trimming
	on the same units as the other kinds and on the whole feeder), a fuse at every lateral head and the 20 A recloser rule,
	tree-caused and long laterals, the series caps, automation that adds a switch, the four-section cap, the generator
	screen and sizing with its islanding switch and disconnect, the mixes of remote control for the circuit's own ties, and
	that every device option can change an outage, and on iowa240 as it is a recloser at a switch and just downstream of
	the tap of each load that passes the generator screen. Returns the user stories as portfolios (the
	tests' user tie, operated by a crew, plus the generated-option stories and a generator at a civic load, built directly). '''
    # input_defaultCosts.csv has one row for each kind, undergrounding and reclosers one per phase count and remote
    # control one for a switch and one for a recloser, every cell filled. A missing, repeated or unknown kind is an error, and
    # so is a unit other than the one the model prices the kind in, letter case included. The bundled rows hold undergrounding
    # at $115, $180 and $250 a foot for one, two and three phases, reclosers at $5,000, $10,000 and $40,000, remote control at
    # $37,000 at a switch and $7,500 at a recloser, lives of 30 years for cable and devices, 15 for remote control and 40 for
    # hardening, and the yearly maintenance per unit in maintenance_cost_per_unit_per_year.
    maintenance = model.COST_COLUMNS[-1]
    costs = model.parseCosts(_costsFile(workDir, {'vegetation': '4,ft,0,5,0'}))
    assert maintenance == 'maintenance_cost_per_unit_per_year' and costs.loc['vegetation'].to_dict() == {'unit_cost': 4.0, 'fixed_cost': 0.0, 'life_years': 5.0, maintenance: 0.0}
    assert costs.loc[list(model.UNDERGROUND_ROWS.values()), 'unit_cost'].tolist() == [115, 180, 250] and (costs.loc[list(model.UNDERGROUND_ROWS.values()), 'life_years'] == 30).all()
    assert costs.loc[list(model.RECLOSER_ROWS.values()), 'unit_cost'].tolist() == [5000, 10000, 40000] and costs.loc[list(model.REMOTE_CONTROL_ROWS), 'unit_cost'].tolist() == [37000, 7500]
    assert costs.loc['generator'].to_dict() == {'unit_cost': 910.0, 'fixed_cost': 27500.0, 'life_years': 20.0, maintenance: 20.0}
    assert costs.loc['islanding_switch'].to_dict() == {'unit_cost': 55.0, 'fixed_cost': 2000.0, 'life_years': 20.0, maintenance: 0.0}
    assert costs.loc['generator_disconnect'].to_dict() == {'unit_cost': 35.0, 'fixed_cost': 500.0, 'life_years': 30.0, maintenance: 0.0}
    assert costs.loc['covered'].to_dict() == {'unit_cost': 81.0, 'fixed_cost': 0.0, 'life_years': 40.0, maintenance: 0.0} and costs.at['harden', 'life_years'] == 40
    devices = list(model.RECLOSER_ROWS.values()) + ['fuse', 'sectionalizer', 'switch'] + list(model.REMOTE_CONTROL_ROWS)
    assert costs.loc[devices, 'life_years'].tolist() == [30, 30, 30, 30, 30, 30, 15, 15] and costs.loc[devices, maintenance].tolist() == [300, 300, 300, 0, 100, 100, 800, 800]
    # An animal guard kit costs $300 a transformer, lasts 15 years and needs no maintenance, priced per device.
    assert costs.loc['animal_guard'].to_dict() == {'unit_cost': 300.0, 'fixed_cost': 0.0, 'life_years': 15.0, maintenance: 0.0} and model.COST_UNITS['animal_guard'] == 'device'
    assert set(costs.index) == set(model.COST_KINDS) and model.parseCosts(bundledFile(model.DEFAULT_COSTS)).equals(model.parseCosts(_costsFile(workDir)))
    assert list(pd.read_csv(bundledFile(model.DEFAULT_COSTS)).columns) == list(model.COST_COLUMNS) and sorted(pd.read_csv(bundledFile(model.DEFAULT_COSTS))['upgrade']) == sorted(model.COST_KINDS)
    assert pd.read_csv(bundledFile(model.DEFAULT_COSTS)).set_index('upgrade')['unit'].to_dict() == model.COST_UNITS and 'unit' not in costs.columns
    _raises(['line 28: "battery" is not a kind of option the model prices', 'the file prices underground_1_phase'], model.parseCosts, _costsFile(workDir, extra='battery,1,device,1,1,0\n'))
    _raises('line 11, unit_cost must be a number from 0 up; got "x"', model.parseCosts, _costsFile(workDir, {'fuse': 'x,device,0,30,0'}))
    _raises('life_years must be a number from 0.01 up', model.parseCosts, _costsFile(workDir, {'switch': '8000,device,0,0,100'}))
    _raises('line 10, maintenance_cost_per_unit_per_year must be a number from 0 up; got "x"', model.parseCosts, _costsFile(workDir, {'recloser_3_phase': '40000,device,0,30,x'}))
    _raises('it lacks recloser_2_phase, switch_remote_control, generator', model.parseCosts, _costsFile(workDir, drop=('recloser_2_phase', 'switch_remote_control', 'generator')))
    _raises('it lacks underground_2_phase', model.parseCosts, _costsFile(workDir, drop=('underground_2_phase',)))
    _raises('line 28: fuse is already on line 11', model.parseCosts, _costsFile(workDir, extra='fuse,3000,device,0,30,0\n'))
    _raises('it lacks animal_guard', model.parseCosts, _costsFile(workDir, drop=('animal_guard',)))
    # A tie costs $50 a foot plus $8,000 for its own switch, lasts 40 years and needs $0.25 a foot a year of maintenance, priced per
    # foot like line work.
    assert costs.loc['tie'].to_dict() == {'unit_cost': 50.0, 'fixed_cost': 8000.0, 'life_years': 40.0, maintenance: 0.25} and model.COST_UNITS['tie'] == 'ft'
    _raises('it lacks tie', model.parseCosts, _costsFile(workDir, drop=('tie',)))
    _raises('the unit of tie must be ft, since the model prices it per foot of line; got "device"', model.parseCosts, _costsFile(workDir, {'tie': '50,device,8000,40,0.25'}))
    _raises('the unit of animal_guard must be device, since the model prices it per device; got "transformer"', model.parseCosts, _costsFile(workDir, {'animal_guard': '300,transformer,0,15,0'}))
    _raises('the unit of recloser_1_phase must be device, since the model prices it per device; got "ft"', model.parseCosts, _costsFile(workDir, {'recloser_1_phase': '5000,ft,0,30,300'}))
    _raises('Missing: life_years', model.parseCosts, _written(workDir / 'costs_short.csv', 'upgrade,unit_cost,unit,fixed_cost\nfuse,1,device,0\n'))
    _raises('Missing: unit.', model.parseCosts, _written(workDir / 'costs_no_unit.csv', f'upgrade,unit_cost,fixed_cost,life_years,{maintenance}\nfuse,1,0,20,0\n'))
    _raises('line 2: the unit of vegetation must be ft, since the model prices it per foot of line; got "mile"', model.parseCosts, _costsFile(workDir, {'vegetation': '26400,mile,0,4,0'}))
    _raises('the unit of underground_3_phase must be ft, since the model prices it per foot of line; got "device"', model.parseCosts, _costsFile(workDir, {'underground_3_phase': '250,device,0,30,0'}))
    _raises('the unit of fuse must be device, since the model prices it per device; got "ft"', model.parseCosts, _costsFile(workDir, {'fuse': '3000,ft,0,30,0'}))
    _raises('the unit of generator must be kW, since the model prices it per generator kW; got "kw"', model.parseCosts, _costsFile(workDir, {'generator': '910,kw,27500,20,20'}))
    # The vegetation row's life_years is the trim cycle as it stands.
    assert model.parseCosts(bundledFile(model.DEFAULT_COSTS)).at['vegetation', 'life_years'] == 4 and model.parseCosts(_costsFile(workDir, {'vegetation': '5,ft,0,6,0'})).at['vegetation', 'life_years'] == 6
    # An upgrade's yearly maintenance is its row's maintenance per unit times its quantity, so a generator's is $20 per kW, and its
    # annual cost adds the maintenance to the up-front cost spread over its life. A recloser is priced by its phase count, more than
    # three phases as three, so the one-phase lateral head l_3015_3018 takes the $5,000 row and the three-phase cb_202 the
    # $40,000 one.
    price = model._priced(costs)
    assert price('recloser_3_phase') == {'unitCost': 40000.0, 'fixedCost': 0.0, 'lifeYears': 30.0, 'maintenancePerYear': 300.0, 'costRow': 'recloser_3_phase'} and price('generator', 28)['maintenancePerYear'] == 560.0 and price('underground_1_phase', 1000)['maintenancePerYear'] == 0
    assert (model.recloserRow(feeder, 'line.l_3015_3018'), model.recloserRow(feeder, 'line.cb_202'), feeder.elements['line.l_3015_3018']['phases']) == ('recloser_1_phase', 'recloser_3_phase', 1)
    assert abs(model.ProtectiveDevice('r', 'recloser', 'line.l_3015_3018', **model.devicePrice(feeder, price, 'recloser', 'line.l_3015_3018'), feeder=feeder).annualCost(0.07) - (5000 * model._crf(0.07, 30) + 300)) < 1e-9
    assert model.devicePrice(feeder, price, 'fuse', 'line.l_3015_3018') == price('fuse')
    # A tie's maintenance is the tie row's $0.25 a foot and the switch row's $100 for its own switch, $499 a year on 1,596 ft.
    assert model.tiePrice(price, 1596) == {'unitCost': 50.0, 'fixedCost': 8000.0, 'lifeYears': 40.0, 'maintenancePerYear': 499.0, 'costRow': 'tie'}
    # Remote control is priced by the device it goes on. A switch's (cb_202) and that of an element with no device, whose new
    # switch is the caller's, is $37,000, a recloser the model places takes a $7,500 radio, and a recloser the circuit already
    # has is assumed hydraulic, so it is replaced whole, a new $40,000 three-phase recloser with the radio, $47,500.
    def parts(where, devices, element):
        return [(type(m).__name__, m.kind, m.unitCost) for m in model.remoteControlParts(where, devices, element, 'x', price, 2.0, 'remote control')]
    ownRecloser = _protected(feeder.tree, [('line.l_3030_3035', 'recloser')])
    assert parts(feeder, feeder.devices, 'line.cb_202') == [('Automation', 'automation', 37000.0)] and parts(feeder, feeder.devices, 'line.l_2032_2033') == [('Automation', 'automation', 37000.0)]
    assert parts(feeder, {**feeder.devices, 'line.l_3030_3035': 'recloser'}, 'line.l_3030_3035') == [('Automation', 'automation', 7500.0)]
    assert parts(ownRecloser, ownRecloser.devices, 'line.l_3030_3035') == [('Automation', 'automation', 7500.0), ('RecloserReplacement', 'recloser', 40000.0)]
    replaced = model.UpgradeSet('', model.remoteControlParts(ownRecloser, ownRecloser.devices, 'line.l_3030_3035', 'x', price, 2.0, 'remote control'))
    assert replaced.upfront() == 47500 and replaced.devices() == {} and replaced.state(ownRecloser).devices == ownRecloser.devices and replaced.state(ownRecloser).automated == {'line.l_3030_3035': 2.0}
    # Gear on cable with cable above is pad-mounted, priced by seven rows of its own (PAD_MOUNTED_ROWS), the pole row's name
    # with _pad_mounted at its end, fuse cabinets at $15,000, switchgear at $60,000, a three-phase recloser at $85,000, the
    # remote control at a switch at $67,000, and the sectionalizer and the one- and two-phase reclosers at the pole rows times
    # 4.875, $73,125, $24,375 and $48,750, with the lives and maintenance of the pole rows but $100 a year for a fuse cabinet.
    # A costs file without them is an error that names them, as it is for any row.
    pad = list(model.PAD_MOUNTED_ROWS.values())
    assert pad == ['recloser_1_phase_pad_mounted', 'recloser_2_phase_pad_mounted', 'recloser_3_phase_pad_mounted', 'fuse_pad_mounted', 'sectionalizer_pad_mounted', 'switch_pad_mounted',
        'switch_remote_control_pad_mounted'] and all(model.POLE_ROWS[model.PAD_MOUNTED_ROWS[row]] == row for row in model.PAD_MOUNTED_ROWS)
    assert costs.loc[pad, 'unit_cost'].tolist() == [24375, 48750, 85000, 15000, 73125, 60000, 67000] and costs.loc[pad, 'life_years'].tolist() == [30, 30, 30, 30, 30, 30, 15]
    assert costs.loc[pad, maintenance].tolist() == [300, 300, 300, 100, 100, 100, 800] and all(model.COST_UNITS[row] == 'device' and row in model.COST_ROW_WORDS for row in pad)
    assert [costs.at[row, 'unit_cost'] / costs.at[model.POLE_ROWS[row], 'unit_cost'] for row in ('sectionalizer_pad_mounted', 'recloser_1_phase_pad_mounted', 'recloser_2_phase_pad_mounted')] == [4.875] * 3
    assert 4.875 == sum(costs.at[row, 'unit_cost'] / costs.at[model.POLE_ROWS[row], 'unit_cost'] for row in ('fuse_pad_mounted', 'switch_pad_mounted', 'recloser_3_phase_pad_mounted')) / 3
    _raises('it lacks recloser_1_phase_pad_mounted, recloser_2_phase_pad_mounted, recloser_3_phase_pad_mounted, fuse_pad_mounted, sectionalizer_pad_mounted, switch_pad_mounted, '
        'switch_remote_control_pad_mounted.', model.parseCosts, _costsFile(workDir, drop=tuple(pad)))
    _raises('it lacks fuse_pad_mounted.', model.parseCosts, _costsFile(workDir, drop=('fuse_pad_mounted',)))
    # A device is pad-mounted on cable whose next span above is cable too, any switch and anything else that is not a span
    # passed over. The fuse at l_2021_2022 has the overhead l_2019_2021 above it, so it sits on the riser pole at the fuse
    # row's $3,000. A recloser at l_2001_2002, with only the breaker at cb_201 and the substation's regulators and
    # transformer above it, is on a first span out of the substation, a three-phase pad-mounted recloser at $85,000. A fuse at
    # l_3107_3140, below the cable l_3082_3107, is a fuse cabinet at $15,000. On iowa240 129 of the 143 cable spans are
    # pad-mounted sites and 14 have overhead line above.
    assert feeder.componentType('line.l_2019_2021') == 'overhead_line' and model.devicePrice(feeder, price, 'fuse', 'line.l_2021_2022') == price('fuse') and price('fuse')['unitCost'] == 3000
    assert [feeder.componentType(e) for e in feeder.pathUp('line.l_2001_2002')[1:]] == ['switch', 'voltage_regulator', 'substation_transformer'] and feeder.padMounted('line.l_2001_2002')
    assert model.devicePrice(feeder, price, 'recloser', 'line.l_2001_2002') == price('recloser_3_phase_pad_mounted') and price('recloser_3_phase_pad_mounted')['unitCost'] == 85000
    assert model.devicePrice(feeder, price, 'fuse', 'line.l_3107_3140')['unitCost'] == 15000 and model.devicePrice(feeder, price, 'fuse', 'line.l_3107_3140')['costRow'] == 'fuse_pad_mounted'
    cableSpans = [f for f in feeder.elements if feeder.isSpan(f) and feeder.componentType(f) == 'underground_line']
    assert (len(cableSpans), sum(feeder.padMounted(f) for f in cableSpans)) == (143, 129) and not any(feeder.padMounted(f) for f in feeder.elements if feeder.componentType(f) == 'overhead_line')
    # A span a portfolio undergrounds counts as cable. On the overhead lateral of l_3015_3018 a switch at its second span sits on
    # the riser pole while only its own span is buried, and is pad-mounted switchgear at $60,000 once the lateral's head span
    # above it is buried too.
    lateral = feeder.topology().lateralSpans('line.l_3015_3018')
    assert model.deviceRow(feeder, 'switch', lateral[1], frozenset(lateral[1:2])) == 'switch' and model.devicePrice(feeder, price, 'switch', lateral[1], frozenset(lateral[:2]))['unitCost'] == 60000
    # The remote control at a switch on cable with cable above is $67,000, and a recloser's radio is $7,500 on a pole or a pad.
    # A recloser of the circuit's own there is replaced by a pad-mounted one of its phase count. The remote control of a
    # normally open tie of the circuit's own takes the pad-mounted row when the tie's line is cable, since a tie has no span
    # above it, and a new tie's switch is on its new overhead line.
    assert parts(feeder, feeder.devices, 'line.l_3107_3108') == [('Automation', 'automation', 67000.0)] and parts(feeder, {**feeder.devices, 'line.l_3107_3108': 'recloser'}, 'line.l_3107_3108') == [('Automation', 'automation', 7500.0)]
    cableRecloser = _protected(feeder.tree, [('line.l_3107_3108', 'recloser')])
    assert parts(cableRecloser, cableRecloser.devices, 'line.l_3107_3108') == [('Automation', 'automation', 7500.0), ('RecloserReplacement', 'recloser', price(model.PAD_MOUNTED_ROWS[model.recloserRow(feeder, 'line.l_3107_3108')])['unitCost'])]
    remotePart = model.remoteControlParts(feeder, feeder.devices, 'line.l_3107_3108', 'x', price, 2.0, 'remote control')[0]
    assert model.partLine(feeder, model.UpgradeSet('x', [remotePart]), remotePart) == 'Remote control at the pad-mounted switch at l_3107_3108' and model.partWords(model.UpgradeSet('x', [remotePart]), remotePart) == 'Remote control at a pad-mounted switch'
    cableTie = _protected(feeder.tree + [{**TEST_TIE, 'enabled': 'false', 'linecode': 'ug_3p_type1'}])
    cableRemote = model.readCandidates(_written(workDir / 'custom_user_upgrades_test.csv', ','.join(model.CUSTOM_USER_UPGRADE_COLUMNS) + '\n1,remote control of the tie,remote_control,bus2026,bus3001,\n'), cableTie,
        costs)[0]
    assert [(type(m).__name__, m.unitCost, m.costRow) for m in cableRemote.upgrades] == [('TieRemoteControl', 67000.0, 'switch_remote_control_pad_mounted')] and cableTie.padMounted('line.tie_2026_3001')
    assert model.partLine(cableTie, cableRemote, cableRemote.upgrades[0]) == 'Remote control at the pad-mounted switch at tie_2026_3001' and not tied.padMounted('line.tie_2026_3001')
    # The bundled custom user upgrades file holds three rows in the six columns, trimming of the six overhead spans from bus3030 to
    # bus3053 on the backbone of feeder 3 and a recloser on l_3030_3035, which share that span, a pair that does not conflict, and
    # a generator at load_3056. At the bundled default prices the first two cost $6,300 and $40,000, and the third has its own
    # $9,000, split over its three parts by their default prices, with no warning. A file in any other columns stops with the
    # error that names them.
    quiet = []
    bundled = model.readCandidates(bundledFile(model.DEFAULT_CUSTOM_USER_UPGRADES), feeder, model.parseCosts(bundledFile(model.DEFAULT_COSTS)), warnings=quiet)
    assert list(pd.read_csv(bundledFile(model.DEFAULT_CUSTOM_USER_UPGRADES)).columns) == list(model.CUSTOM_USER_UPGRADE_COLUMNS) and quiet == [] and [(o.name, round(o.upfront(), 2), o.rule) for o in bundled] == [
        ('custom user upgrade 1', 6300.0, 'Vegetation trimming from the custom user upgrades file.'), ('custom user upgrade 2', 40000.0, 'A recloser from the custom user upgrades file.'),
        ('custom user upgrade 3', 9000.0, 'A generator, with a transfer switch and a disconnect, from the custom user upgrades file.')]
    assert bundled[0].upgrades[0].components == [f'line.{s}' for s in ('l_3030_3035', 'l_3035_3036', 'l_3036_3037', 'l_3037_3038', 'l_3038_3039', 'l_3039_3053')] and bundled[0].upgrades[0].quantity() == 1260
    assert [(m.kind, m.component, m.costRow) for m in bundled[1].upgrades] == [('recloser', 'line.l_3030_3035', 'recloser_3_phase')]
    assert [(m.kind, m.component, m.costRow, round(m.upfront(), 2)) for m in bundled[2].upgrades] == [('generator', 'load_3056', None, 8242.94), ('islanding_switch', 'load_3056', None, 587.65),
        ('generator_disconnect', 'load_3056', None, 169.41)] and bundled[2].upgrades[0].kw == 4
    assert model.CUSTOM_USER_UPGRADE_COLUMNS == ('upgrade_id', 'description', 'upgrade', 'bus1', 'bus2', 'up_front_cost')
    _raises('Custom user upgrades file custom_user_upgrades_test.csv must have exactly the columns upgrade_id, description, upgrade, bus1, bus2, up_front_cost. Missing: up_front_cost. '
        'Not read by the model: component_name, length_ft', model.readCandidates, _written(workDir / 'custom_user_upgrades_test.csv', 'upgrade_id,description,upgrade,component_name,bus1,bus2,'
        'length_ft\n'), feeder, costs)
    # The tests' user tie (TEST_USER_TIE), custom user upgrade 1, is one tie line from bus2026 to bus3001, 1.3 times the map
    # distance between them long, 2,075 ft, at the tie row's $50 a foot and $8,000 for its own switch over 40 years, with $0.25
    # a foot and the switch's $100 a year of maintenance, operated by a crew. A manual line is told apart by its key, its
    # parts are marked user, and a tie holds no element, so it fixes none. Its capacity is the Spare Capacity of Ties.
    tie = _candidates(feeder, workDir, TEST_USER_TIE)['custom user upgrade 1']
    line = tie.upgrades[0]
    assert len(tie.upgrades) == 1 and line.vertices == ('bus2026', 'bus3001') and line.lengthFt == 2075 == round(model.TIE_LENGTH_FACTOR * feeder.distanceFeet('bus2026', 'bus3001')) and line.sites() == ['bus2026', 'bus3001']
    assert (line.unitCost, line.fixedCost, line.lifeYears, line.maintenancePerYear, line.costRow, tie.upfront()) == (50.0, 8000.0, 40.0, 0.25 * 2075 + 100, 'tie', 111750.0)
    assert line.unit == 'ft' and line.row(0.07)['elements'] == 'bus2026 bus3001' and tie.rule == model.PLACEMENT_RULES['candidateTie'] == 'A tie from the custom user upgrades file.'
    assert line.user and tie.state(feeder).fixed == set() and tie.origin == 'custom user upgrade' and tie.name == line.candidate == 'custom user upgrade 1'
    assert tie.description == line.description == 'A normally open tie from feeder 2 (bus2026) to feeder 3 (bus3001)' and model.partType(tie, line) == 'Tie'
    added = tie.state(feeder).ties[-1]
    assert 'spareKw' not in added and added['element'] is None and added['minutes'] is None and added['key'] == line.key() == line.tieKey()
    assert tie.tieKeys() == {line.key()} and not tie.state(feeder).automated
    # A blank description gives the tie its own, as a generated tie has.
    assert _candidates(feeder, workDir, '1,,tie,bus2026,bus3001,\n')['custom user upgrade 1'].upgrades[0].description == 'new tie bus2026 to bus3001, 2,075 ft long (1.3 times the 1,596 ft between them on the map)'
    # A remote_control row on the tie's two buses is the remote control of its own switch, the switch_remote_control row's
    # $37,000, whichever row comes first, the tie line first in the parts, so it closes in the Automated Switching Time while
    # a crew opens its isolating switch.
    for upgrades, rule in ((TEST_USER_TIE + '1,,remote_control,bus3001,bus2026,\n', 'A tie from the custom user upgrades file. Remote control from the custom user upgrades file.'),
            ('1,,remote_control,bus3001,bus2026,\n' + TEST_USER_TIE, 'Remote control from the custom user upgrades file. A tie from the custom user upgrades file.')):
        remote = _candidates(feeder, workDir, upgrades, minutes=10.0)['custom user upgrade 1']
        assert [type(m).__name__ for m in remote.upgrades] == ['TieSwitch', 'TieRemoteControl'] and remote.upfront() == 111750 + 37000 and remote.tieKeys() == tie.tieKeys() and remote.rule == rule
        assert [t['minutes'] for t in remote.state(feeder).ties] == [10.0] and not remote.state(feeder).automated and remote.upgrades[1].description == 'remote control of the switch of the tie bus2026 to bus3001'
        assert abs(remote.annualCost(0.07) - tie.annualCost(0.07) - (37000 * model._crf(0.07, 15) + 800)) < 1e-6
    # The tests' tie with the remote control of its switch and of cb_202 and cb_203 (TEST_REMOTE_TIE), $111,750 and three
    # remote controls at $37,000, exactly what the rows ask, the two switches fixed.
    old = _candidates(feeder, workDir, TEST_REMOTE_TIE)['custom user upgrade 1']
    assert [(type(m).__name__, m.component) for m in old.upgrades] == [('TieSwitch', None), ('TieRemoteControl', None), ('Automation', 'line.cb_202'), ('Automation', 'line.cb_203')]
    assert old.upfront() == 111750 + 3 * 37000 == 222750 and old.state(feeder).automated == {'line.cb_202': 2.0, 'line.cb_203': 2.0} and old.state(feeder).fixed == {'line.cb_202', 'line.cb_203'}
    assert old.rule == model.PLACEMENT_RULES['candidateTie'] + ' ' + model.PLACEMENT_RULES['candidateRemote'] and old.description == (tie.description + '; remote control of the switch of the tie bus2026 '
        'to bus3001; remote control of cb_202; remote control of cb_203')
    # A recloser row is a new recloser of its phase count on the element that joins its two buses, a remote_control row with it
    # in one custom user upgrade its radio, $7,500, whichever row comes first, and a remote_control row at a switch a motor
    # operator and its control, $37,000. A blank description gives each part its own.
    rows = _candidates(feeder, workDir, '1,,recloser,bus3030,bus3035,\n2,,remote_control,bus2004,bus2003,\n2,a recloser,recloser,bus2003,bus2004,\n3,,remote_control,bus2012,bus2013,\n')
    assert rows['custom user upgrade 1'].devices() == {'line.l_3030_3035': 'recloser'} and rows['custom user upgrade 1'].upfront() == 40000 and rows['custom user upgrade 1'].rule == model.PLACEMENT_RULES['candidateRecloser']
    assert rows['custom user upgrade 1'].upgrades[0].description == rows['custom user upgrade 1'].description == 'new recloser at l_3030_3035'
    assert [(type(m).__name__, m.unitCost, m.description) for m in rows['custom user upgrade 2'].upgrades] == [('Automation', 7500.0, 'remote control of the recloser at l_2003_2004'),
        ('ProtectiveDevice', 40000.0, 'a recloser')] and rows['custom user upgrade 2'].description == 'remote control of the recloser at l_2003_2004; a recloser'
    assert [(type(m).__name__, m.unitCost, m.description) for m in rows['custom user upgrade 3'].upgrades] == [('Automation', 37000.0, 'remote control of the switch at cb_202')]
    assert rows['custom user upgrade 3'].state(feeder).fixed == {'line.cb_202'} and rows['custom user upgrade 3'].rule == model.PLACEMENT_RULES['candidateRemote']
    # A recloser row replaces whatever device the circuit holds at its place, with a warning that names it, the circuit's own
    # fuse at l_2044_2053 and breaker at cb_201 here, and on iowa240 as it is the breaker the model assumes at cb_201. A
    # remote_control row with a recloser row of its own custom user upgrade works that recloser, wherever the recloser goes.
    replaced = []
    swaps = _candidates(feeder, workDir, '3,,recloser,bus2044,bus2053,\n4,,recloser,bus1,bus2001,\n5,,remote_control,bus1008,bus1009,\n5,,recloser,bus1008,bus1009,\n', warnings=replaced)
    assert replaced == ['In custom user upgrade 3, the recloser at l_2044_2053 replaces the circuit\'s own fuse there. It is installed as the file asks.',
        'In custom user upgrade 4, the recloser at cb_201 replaces the circuit\'s own breaker there. It is installed as the file asks.',
        'In custom user upgrade 5, the recloser at l_1008_1009 replaces the circuit\'s own fuse there. It is installed as the file asks.'], replaced
    assert swaps['custom user upgrade 3'].upgrades[0].description == 'new recloser at l_2044_2053, in place of the fuse there' and swaps['custom user upgrade 3'].state(feeder).devices['line.l_2044_2053'] == 'recloser'
    assert swaps['custom user upgrade 3'].upfront() == model.devicePrice(feeder, price, 'recloser', 'line.l_2044_2053')['unitCost'] and swaps['custom user upgrade 4'].devices() == {'line.cb_201': 'recloser'}
    assert [(type(m).__name__, m.unitCost) for m in swaps['custom user upgrade 5'].upgrades] == [('Automation', 7500.0), ('ProtectiveDevice', 40000.0)]
    plain, assumed = model.Feeder(feeder.tree, []), []
    _candidates(plain, workDir, '3,,recloser,bus1,bus2001,\n', warnings=assumed)
    assert plain.assumedBreakers == ['line.cb_101', 'line.cb_201', 'line.cb_301'] and assumed == ['In custom user upgrade 3, the recloser at cb_201 replaces the breaker the model assumes there. '
        'It is installed as the file asks.'], assumed
    # A recloser of the circuit's own takes the remote control and a whole new recloser, a pad-mounted single-phase one at
    # l_3107_3108, and one a recloser row puts in its place, which replaces it, the remote control alone.
    ownRemote = _candidates(cableRecloser, workDir, '1,,remote_control,bus3107,bus3108,\n')['custom user upgrade 1']
    assert [(type(m).__name__, m.unitCost, m.costRow) for m in ownRemote.upgrades] == [('Automation', 7500.0, 'recloser_remote_control'), ('RecloserReplacement', 24375.0, 'recloser_1_phase_pad_mounted')]
    ownReplaced = []
    newRecloser = _candidates(cableRecloser, workDir, '2,,recloser,bus3107,bus3108,\n2,,remote_control,bus3107,bus3108,\n', warnings=ownReplaced)['custom user upgrade 2']
    assert [(type(m).__name__, m.unitCost) for m in newRecloser.upgrades] == [('ProtectiveDevice', 24375.0), ('Automation', 7500.0)] and ownReplaced == ['In custom user upgrade 2, the recloser at '
        'l_3107_3108 replaces the circuit\'s own recloser there. It is installed as the file asks.']
    # A typed up_front_cost is the row's whole up-front cost, its life and maintenance the costs row's. On a tie it is the tie
    # line's, spread over its feet, and a type of its own. On a row of several parts, the remote control of a recloser of the
    # circuit's own and its new recloser, it is split in proportion to their default prices, $7,500 and $24,375.
    typed = _candidates(feeder, workDir, '1,a tie at its own price,tie,bus2026,bus3001,150000\n')['custom user upgrade 1']
    typedLine = typed.upgrades[0]
    assert abs(typed.upfront() - 150000) < 1e-6 and abs(typedLine.unitCost * 2075 - 150000) < 1e-6 and (typedLine.fixedCost, typedLine.lifeYears, typedLine.maintenancePerYear, typedLine.costRow) == (0.0, 40.0, 618.75, None)
    assert model.partWords(typed, typedLine) == 'Tie' and model.partType(typed, typedLine) == 'Tie (custom user upgrade 1)' and model.upgradeType(typed) == 'Tie (custom user upgrade 1)'
    split = _candidates(cableRecloser, workDir, '1,,remote_control,bus3107,bus3108,50000\n')['custom user upgrade 1']
    assert [(round(m.upfront(), 2), m.lifeYears, m.maintenancePerYear, m.costRow) for m in split.upgrades] == [(round(50000 * 7500 / 31875, 2), 15.0, 800.0, None), (round(50000 * 24375 / 31875, 2), 30.0, 300.0, None)]
    # A row covers every element that joins its two buses, each priced on its own, here l_3030_3035 and a single-phase line
    # beside it, with a warning when its up_front_cost is blank, and a typed one split by the two reclosers' prices.
    doubled = _protected(feeder.tree + [{'!CMD': 'new', 'object': 'line.l_3030_3035b', 'bus1': 'bus3030.2', 'bus2': 'bus3035.2', 'phases': '1', 'length': '220', 'units': 'ft', 'linecode': 'oh_1p_type5'}])
    several = []
    both = _candidates(doubled, workDir, '3,,recloser,bus3030,bus3035,\n', warnings=several)['custom user upgrade 3']
    assert doubled.joining('bus3030', 'bus3035') == ['line.l_3030_3035', 'line.l_3030_3035b'] and both.devices() == {'line.l_3030_3035': 'recloser', 'line.l_3030_3035b': 'recloser'} and both.upfront() == 45000
    assert several == ['In custom user upgrade 3, the recloser row from bus3030 to bus3035 covers 2 lines that join the same two buses (l_3030_3035 and l_3030_3035b) and is priced for each of them. '
        'If they are one line written once for each phase, type the real price in up_front_cost.'], several
    quiet = []
    priced = _candidates(doubled, workDir, '3,,recloser,bus3030,bus3035,9000\n', warnings=quiet)['custom user upgrade 3']
    assert quiet == [] and [round(m.upfront(), 2) for m in priced.upgrades] == [8000.0, 1000.0]
    # One bus given twice places a row on an element whose two ends are on that bus, cb_102 from bus1010.1.2.3 to bus1010.4.5.6.
    assert feeder.joining('bus1010', 'bus1010') == ['line.cb_102'] and _candidates(feeder, workDir, '1,,remote_control,bus1010,bus1010,\n')['custom user upgrade 1'].state(feeder).automated == {'line.cb_102': 2.0}
    # At one of the circuit's own ties, remote control is that tie's.
    ownTie = _candidates(tied, workDir, '1,remote control of the tie,remote_control,bus2026,bus3001,\n')['custom user upgrade 1']
    assert [(type(m).__name__, m.component, m.unitCost) for m in ownTie.upgrades] == [('TieRemoteControl', 'line.tie_2026_3001', 37000.0)] and ownTie.state(tied).automated == {'line.tie_2026_3001': 2.0}
    # A generator at a load, a generator option's three parts, the generator, its islanding switch and its disconnect, each
    # priced per generator kW. The generator serves that load, and the other two change nothing themselves.
    civicKw = math.ceil(feeder.loads['load_3132']['peak_kw'])
    civic = _portfolio('Civic generator', model.BackupDER('Civic generator', 'generator', 'load_3132', 910, 27500, 20, 0, feeder, 'Diesel generator for the clinic at load_3132', kw=civicKw, fuelGal=100),
        model.GeneratorEquipment('Civic generator', 'islanding_switch', 'load_3132', 55, 2000, 20, 0, feeder, 'its transfer switch', kw=civicKw),
        model.GeneratorEquipment('Civic generator', 'generator_disconnect', 'load_3132', 35, 500, 30, 0, feeder, 'its disconnect', kw=civicKw))
    assert [m.kind for m in civic.upgrades] == list(model.GENERATOR_KINDS) and civic.upfront() == civicKw * (910 + 55 + 35) + 27500 + 2000 + 500 and civic.upgrades[0].served == ['load_3132']
    assert all(m.row(0.07)['unit'] == 'kW' and m.quantity() == civicKw for m in civic.upgrades) and model.optionSize(civic) == (civicKw, 'kW') and model.upgradeType(civic) == 'Generator (Civic generator)'
    civicState = civic.state(feeder)
    assert len(civicState.backups) == 1 and civicState.backups[0].load == 'load_3132' and civicState.backups[0].genKw == civicKw and civicState.devices == feeder.devices
    # Every rule a row must follow, each error naming the file and the line. An upgrade_id that is not a whole number, any other
    # upgrade, a blank or unknown bus, an up_front_cost below 0, a tie on one bus, on a bus that does not carry three phases
    # (bus3122, bus2048 and bus2025 carry one each) or on a bus with no usable latitude and longitude, two ties on the same two
    # buses whatever their order, two buses no element joins, a recloser or remote control on a voltage regulator or the
    # substation transformer, remote control at a breaker, at a fuse or where no device is, remote control in another custom
    # user upgrade than the recloser or tie it works, and two reclosers or two remote controls on one element.
    unplaced = _protected(feeder.tree)
    unplaced.coords['bus3001'] = (0.0, 0.0)
    for where, upgrades, words in (
            (feeder, 'Tie A,x,tie,bus2026,bus3001,\n', 'custom_user_upgrades_test.csv, line 2, upgrade_id must be a whole number, not "Tie A". Put the words in description.'),
            (feeder, '1.5,x,tie,bus2026,bus3001,\n', 'line 2, upgrade_id must be a whole number, not "1.5". Put the words in description.'),
            (feeder, '1,x,trim,bus3030,bus3035,\n', 'line 2, upgrade must be vegetation, underground, harden, covered, recloser, fuse, sectionalizer, switch, remote_control, animal_guard, tie or '
                'generator, not "trim".'),
            (feeder, '1,x,tie,bus2026,,\n', 'line 2, a tie row needs bus2.'), (feeder, '1,x,tie,bus2026,bus9999,\n', 'line 2, bus2: the circuit has no energized bus named "bus9999".'),
            (feeder, '1,x,recloser,bus3030,bus3035,-5\n', 'line 2, up_front_cost must be a number from 0 up, not "-5".'),
            (feeder, '1,x,recloser,bus3030,bus3035,a lot\n', 'line 2, up_front_cost must be a number from 0 up, not "a lot".'),
            (feeder, '1,x,tie,bus2026,bus2026,\n', 'line 2, a tie needs two different buses.'),
            (feeder, '1,x,tie,bus3122,bus2048,\n', 'line 2, the tie from bus3122 to bus2048 needs two buses that carry three phases, and bus3122 and bus2048 do not. A tie joins the '
                'three-phase backbones of two feeders.'),
            (feeder, '1,x,tie,bus2026,bus2025,\n', 'line 2, the tie from bus2026 to bus2025 needs two buses that carry three phases, and bus2025 does not.'),
            (unplaced, '1,x,tie,bus2026,bus3001,\n', 'line 2, bus bus3001 has no usable latitude and longitude, so the model cannot measure the tie\'s length on the map.'),
            (feeder, '1,x,tie,bus2026,bus3001,\n2,y,tie,bus3001,bus2026,\n', 'line 3, custom user upgrade 2 ties bus3001 to bus2026, which custom user upgrade 1 ties already on line 2. Two '
                'ties cannot join the same two buses.'),
            (feeder, '1,x,tie,bus2026,bus3001,\n1,y,tie,bus2026,bus3001,\n', 'line 3, custom user upgrade 1 ties bus2026 to bus3001, which custom user upgrade 1 ties already on line 2.'),
            (feeder, '1,x,recloser,bus2026,bus2030,\n', 'line 2, no line, switch or transformer joins bus2026 and bus2030, so a recloser has no place. Give the two buses of the element it goes on.'),
            (feeder, '1,x,recloser,bus_xfmr,bus1,\n', 'line 2, a recloser cannot go on sub_regulator_a, which is a voltage regulator. A recloser goes on an overhead line, an underground line, a '
                'service transformer or a switch.'),
            (feeder, '1,x,recloser,eq_source_bus,bus_xfmr,\n', 'line 2, a recloser cannot go on sub_xfmr, which is a substation transformer.'),
            (feeder, '1,x,remote_control,bus1,bus_xfmr,\n', 'line 2, remote control cannot go on sub_regulator_a, which is a voltage regulator. Remote control goes on an overhead line, an '
                'underground line or a switch.'),
            (feeder, '1,x,remote_control,bus1,bus2001,\n', 'line 2, cb_201 holds a breaker, which takes no remote control, since a feeder\'s breaker clears its own feeder\'s faults rather than '
                'opening to isolate them.'),
            (feeder, '1,x,remote_control,bus1008,bus1009,\n', 'line 2, l_1008_1009 holds a fuse, which takes no remote control, since a fuse is a cutout, not a switch.'),
            (feeder, '2,x,remote_control,bus2032,bus2033,\n', 'line 2, no device sits on l_2032_2033 between bus2032 and bus2033 for the remote control to work. Add a switch row for the same two '
                'buses to custom user upgrade 2.'),
            (feeder, '1,x,recloser,bus2032,bus2033,\n2,y,remote_control,bus2033,bus2032,\n', 'line 3, the remote control between bus2033 and bus2032 works the recloser of custom user upgrade 1 at '
                'l_2032_2033, so it belongs in custom user upgrade 1, where a Budget buys both or neither.'),
            (feeder, '2,,remote_control,bus2026,bus3001,\n1,x,tie,bus2026,bus3001,\n', 'line 2, the remote control between bus2026 and bus3001 works the switch of the tie of custom user upgrade 1, so '
                'it belongs in custom user upgrade 1, where a Budget buys both or neither.'),
            (feeder, '1,x,recloser,bus2032,bus2033,\n2,y,recloser,bus2032,bus2033,\n', 'line 3, the recloser row of custom user upgrade 2 and the recloser row of custom user upgrade 1 on line 2 both '
                'go on l_2032_2033, and one element holds one device.'),
            (feeder, '1,x,remote_control,bus2012,bus2013,\n2,y,remote_control,bus2012,bus2013,\n', 'line 3, the remote_control row of custom user upgrade 2 and the remote_control row of custom user '
                'upgrade 1 on line 2 both go on cb_202, and a device takes one remote control.')):
        _raises(words, _candidates, where, workDir, upgrades)
    # A user's recloser goes in as the file asks, so one that breaks the cap of four breakers, reclosers and fuses in series is
    # named in a warning. With the breaker at cb_301 and the service transformers' fuses, a third recloser in series on feeder
    # 3's branch makes five, and a custom user upgrade's remote control, which no cap counts, gets none.
    series = list(_candidates(feeder, workDir, '1,first,recloser,bus3030,bus3035,\n1,second,recloser,bus3035,bus3036,\n2,third,recloser,bus3036,bus3037,\n'
        '3,a remote switch,remote_control,bus2012,bus2013,\n').values())
    seriesWarnings = model.userDeviceWarnings(feeder, series)
    assert len(seriesWarnings) == 1 and seriesWarnings[0].startswith('In custom user upgrade 2, a recloser at l_3036_3037 would make 5 breakers, reclosers and fuses in series') and model.userDeviceWarnings(feeder, series[:1]) == []
    assert seriesWarnings[0].endswith('more than 4. It is installed as the file asks.'), seriesWarnings
    # A set of a crew-operated tie and one with remote control gives both placement rules, its tie lines first.
    mixed = _candidates(feeder, workDir, '1,x,tie,bus2026,bus3001,\n1,,remote_control,bus2026,bus3001,\n1,y,tie,bus2019,bus3001,\n')['custom user upgrade 1']
    assert [type(m).__name__ for m in mixed.upgrades] == ['TieSwitch', 'TieSwitch', 'TieRemoteControl'] and mixed.rule == model.PLACEMENT_RULES['candidateTie'] + ' ' + model.PLACEMENT_RULES['candidateRemote']
    # Line work covers a set of spans and says per covered component whether it addresses a failure of a given cause
    # (LINE_WORK_CAUSES). Trimming addresses vegetation, undergrounding every cause, hardening wind, ice and heat and equipment, covered
    # conductor vegetation and wildlife, and none of them a span it does not cover. Which share of those failures it prevents
    # is the evaluator's (the effectiveness inputs). Animal guards address only their transformer's wildlife failures.
    work = model.LineWork('t', 'vegetation', ['line.l_3030_3035', 'line.l_3035_3036'], 5, 0, 4, 0, feeder, where='two spans')
    assert work.quantity() == feeder.lengthFeet('line.l_3030_3035') + feeder.lengthFeet('line.l_3035_3036') and work.where() == 'two spans' and work.sites() == ['l_3030_3035', 'l_3035_3036']
    assert work.component == 'line.l_3030_3035' and work.row(0.07)['elements'] == 'two spans' and work.row(0.07)['unit'] == 'ft' and work.componentSet == {'line.l_3030_3035', 'line.l_3035_3036'}
    assert work.addresses('line.l_3030_3035', 'vegetation') and work.addresses('line.l_3035_3036', 'vegetation') and not work.addresses('line.l_2026_2027', 'vegetation') and {cause for cause in model.CATEGORIES if work.addresses('line.l_3030_3035', cause)} == {'vegetation'}
    bury = model.LineWork('u', 'underground', ['line.l_3030_3035'], 350, 0, 40, 0, feeder)
    assert all(bury.addresses('line.l_3030_3035', cause) for cause in model.CATEGORIES) and not bury.addresses('line.l_3035_3036', 'wind_ice_heat')
    hard = model.LineWork('h', 'harden', ['line.l_3030_3035'], 40, 0, 30, 0, feeder)
    assert {cause for cause in model.CATEGORIES if hard.addresses('line.l_3030_3035', cause)} == {'wind_ice_heat', 'equipment'} and {cause for cause in model.CATEGORIES if model.LineWork('c', 'covered', ['line.l_3030_3035'], 81, 0, 40, 0, feeder).addresses('line.l_3030_3035', cause)} == {'vegetation', 'wildlife'}
    assert set(model.LINE_WORK_CAUSES) == set(model.LINE_WORK) and all(causes <= set(model.CATEGORIES) for causes in model.LINE_WORK_CAUSES.values()) and set(model.UNDERGROUNDING_EXCLUDES) == {'harden', 'covered'}
    assert {kind: set(causes) for kind, causes in model.EFFECTIVENESS_INPUTS.items()} == {**{kind: set(model.LINE_WORK_CAUSES[kind]) for kind in model.LINE_WORK if kind != 'underground'}, 'animal_guard': set(model.GUARD_CAUSES)}
    guard = model.AnimalGuard('g', 'animal_guard', 'transformer.t_3052', **price('animal_guard'), feeder=feeder)
    assert guard.addresses('transformer.t_3052', 'wildlife') and not guard.addresses('transformer.t_3052', 'equipment') and not guard.addresses('transformer.t_2035', 'wildlife')
    assert guard.upfront() == 300 and guard.lifeYears == 15 and guard.maintenancePerYear == 0 and guard.row(0.07)['unit'] == 'device' and guard.components == ['transformer.t_3052'] and model.optionSize(model.UpgradeSet('g', [guard])) == (1.0, 'device')
    guarded = model.UpgradeSet('g', [guard]).state(feeder)
    assert guarded.guards == [guard] and not guarded.lineWork and guarded.devices == feeder.devices and model.UpgradeSet('g', [guard]).lineWorkKind() is None
    # The keys that tell options apart hold the kind and the spans only.
    assert work.key() == ('LineWork', 'vegetation', 'line.l_3030_3035', ('line.l_3030_3035', 'line.l_3035_3036')) and bury.key() != hard.key()
    # The generated options on the 13-outage test record (every outage simulated, so the counts and sites can be checked by hand).
    # Of the 13 reclosers 5 go just downstream of the taps of loads the generator screen passes, three-phase businesses whose
    # sustained interruptions cost at least what a generator there would a year.
    costTable = model.parseCosts(bundledFile(model.DEFAULT_COSTS))
    zones = model.ZoneExtent(feeder, 60.0)
    full = _FullEvaluator(feeder, customers, outages, zones, model.buildCosts(model.readInputs(model.defaultInputs()), customers, feeder), 0.07, 20)
    options = model.defaultModelUpgradeOptions(feeder, outages, full.existingResult(), costTable)
    byName = {o.name: o for o in options}
    kinds = collections.Counter(o.upgrades[0].kind for o in options)
    generatorCount = kinds['generator']
    assert kinds == {'underground': 4, 'vegetation': 7, 'harden': 4, 'covered': 4, 'recloser': 13, 'switch': 7, 'sectionalizer': 1, 'fuse': 2, 'automation': 2, 'animal_guard': 2,
        'generator': generatorCount}, kinds
    assert all(o.origin == 'default model upgrade' for o in options) and len(byName) == len(options) == 46 + generatorCount and generatorCount > 0, (len(byName), len(options), generatorCount)
    # Animal guards go on the two service transformers with a recorded wildlife outage and not on t_3098, whose outage was
    # equipment, each a $300 kit with its placement rule, the last options generated.
    guards = [o for o in options if o.upgrades[0].kind == 'animal_guard']
    assert {o.upgrades[0].component for o in guards} == {'transformer.t_3052', 'transformer.t_3132'} and options[-len(guards):] == guards, {o.upgrades[0].component for o in guards}
    assert all(isinstance(o.upgrades[0], model.AnimalGuard) and o.upfront() == 300 and o.rule == 'An animal guard at a service transformer that had a wildlife outage.' for o in guards)
    assert byName['Default model upgrade: animal guard at t_3052'].description.startswith('animal guards on service transformer t_3052 (bushing covers') and byName['Default model upgrade: animal guard at t_3052'].description.endswith('against its 0.333 wildlife outages a year')
    # A guarded transformer gets no second guard, and under failure rates the rule speaks of failures.
    assert 'Default model upgrade: animal guard at t_3052' not in {o.name for o in model.defaultModelUpgradeOptions(feeder, outages, full.existingResult(), costTable, state=byName['Default model upgrade: animal guard at t_3052'].state(feeder))}
    rateGuard = [o for o in model.defaultModelUpgradeOptions(feeder, [model.Outage('w', 'transformer.t_3052', 300, 'wildlife', 0.001, model.RateModel.name)], full.existingResult(), costTable) if o.upgrades[0].kind == 'animal_guard']
    assert [o.rule for o in rateGuard] == ['An animal guard at a service transformer with wildlife failures.'] and rateGuard[0].description.endswith('against its 0.001 wildlife failures a year')
    t = feeder.topology()
    # Line work has one option per kind and unit, each unit holding a failed span (for a feeder's trim, the failed span's
    # feeder), each kind on the spans it applies to, priced by their total length.
    failed = {x for e in outages for x in e.elements}
    for o in options:
        for m in o.upgrades:
            if m.kind in model.LINE_WORK:
                assert isinstance(m, model.LineWork) and all(feeder.componentType(c) in model.ELIGIBILITY[m.kind] for c in m.components) and m.quantity() == sum(feeder.lengthFeet(c) for c in m.components), o.name
        kind = o.lineWorkKind()
        if kind is not None:
            spans = o.lineWorkSpans((kind,))
            assert failed & spans if not o.name.startswith('Default model upgrade: vegetation on feeder') else failed & {s for s in t.order if feeder.feederOf(s) == feeder.feederOf(next(iter(spans)))}, o.name
    # Undergrounding is priced span by span by phase count, the single-phase lateral l_3015_3018 at $115 a foot and the
    # three-phase backbone at $250, one part each, since no line-work unit of iowa240 mixes phase counts.
    ugOption = byName['Default model upgrade: underground on lateral l_3015_3018']
    ug = ugOption.upgrades[0]
    assert len(ugOption.upgrades) == 1 and ug.components == t.lateralSpans('line.l_3015_3018') and abs(ug.upfront() - 115 * t.lateralFeet('line.l_3015_3018')) < 1e-6 and ug.where() == 'lateral l_3015_3018'
    assert '4 spans' in ug.description and ug.description.startswith('the single-phase spans of the undergrounding on lateral l_3015_3018') and ug.lifeYears == 30 and ug.maintenancePerYear == 0
    assert ugOption.description == f'underground on lateral l_3015_3018: 4 spans, {t.lateralFeet("line.l_3015_3018"):,.0f} ft ({t.lateralFeet("line.l_3015_3018"):,.0f} ft single-phase); addresses every outage there'
    backbone = set(t.lineWorkUnit('line.l_3030_3035')['spans'])
    overhead = {s for s in backbone if feeder.componentType(s) == 'overhead_line'}
    backboneUg = byName['Default model upgrade: underground on backbone of zone cb_301']
    assert [m.unitCost for m in backboneUg.upgrades] == [250] and abs(backboneUg.upfront() - 250 * sum(feeder.lengthFeet(s) for s in overhead)) < 1e-6
    assert overhead < backbone and set(byName['Default model upgrade: harden on backbone of zone cb_301'].upgrades[0].components) == backboneUg.lineWorkSpans(('underground',)) == overhead
    assert byName['Default model upgrade: vegetation on feeder cb_301'].upgrades[0].components == t.feederUnit('line.l_3030_3035')['spans'] and {'Default model upgrade: vegetation on feeder cb_101', 'Default model upgrade: vegetation on feeder cb_201'} <= set(byName)
    assert set(byName['Default model upgrade: covered on backbone of zone cb_301'].upgrades[0].components) == backboneUg.lineWorkSpans(('underground',))
    # Trimming goes on the same units as the other kinds, the lateral (1,072 ft at $5 a foot) and the backbone of a zone,
    # beside the feeder's trim, each with its unit's placement rule.
    lateralTrim, backboneTrim = byName['Default model upgrade: vegetation on lateral l_3015_3018'], byName['Default model upgrade: vegetation on backbone of zone cb_301']
    assert lateralTrim.upgrades[0].components == t.lateralSpans('line.l_3015_3018') and abs(lateralTrim.upfront() - 5 * t.lateralFeet('line.l_3015_3018')) < 1e-6
    assert set(backboneTrim.upgrades[0].components) == overhead and backboneTrim.rule == model.PLACEMENT_RULES['backbone'] and lateralTrim.rule == model.PLACEMENT_RULES['lateral']
    assert {o.name for o in options if o.lineWorkKind() == 'vegetation'} == {f'Default model upgrade: vegetation on {where}' for where in ('lateral l_3015_3018', 'backbone of zone cb_101', 'backbone of zone cb_201',
        'backbone of zone cb_301', 'feeder cb_101', 'feeder cb_201', 'feeder cb_301')}
    # Each line-work option's description names what it addresses.
    assert 'addresses vegetation outages there' in byName['Default model upgrade: vegetation on feeder cb_301'].description and 'addresses equipment and wind, ice and heat outages there' in byName['Default model upgrade: harden on backbone of zone cb_301'].description and 'addresses every outage there' in backboneUg.description
    # An underground lateral (l_2024_2025's) takes no line work, and no line work covers a cable span; a span's unit is never the span alone.
    assert not any(feeder.componentType(c) == 'underground_line' for o in options for m in o.upgrades if isinstance(m, model.LineWork) for c in m.components)
    assert 'Default model upgrade: harden on lateral l_2021_2022' not in byName and 'Default model upgrade: underground on lateral l_2021_2022' not in byName and 'Default model upgrade: underground on l_2026_2027' not in byName
    # Spans undergrounded in a portfolio get no more line work: the lateral's other kinds go, and trimming leaves its spans out.
    buriedState = model.UpgradeSet('', [ug]).state(feeder)
    afterBury = {o.name: o for o in model.defaultModelUpgradeOptions(feeder, outages, full.existingResult(), costTable, state=buriedState)}
    assert not {'Default model upgrade: underground on lateral l_3015_3018', 'Default model upgrade: harden on lateral l_3015_3018', 'Default model upgrade: covered on lateral l_3015_3018'} & set(afterBury)
    assert set(afterBury['Default model upgrade: vegetation on feeder cb_301'].upgrades[0].components) == set(byName['Default model upgrade: vegetation on feeder cb_301'].upgrades[0].components) - set(ug.components)
    # A trim chosen before an undergrounding of some of its spans shrinks to the spans still overhead, priced again at its $5
    # a foot (LineWork.shrunk), the same spans as the trim generated after the pick (afterBury), and one the undergrounding
    # takes every span of keeps them, for the removal pass.
    trim = byName['Default model upgrade: vegetation on feeder cb_301'].upgrades[0]
    buriedFeet = sum(feeder.lengthFeet(c) for c in ug.components)
    small = trim.shrunk(set(ug.components))
    assert set(ug.components) <= set(trim.components) and small.components == afterBury['Default model upgrade: vegetation on feeder cb_301'].upgrades[0].components and small.key() == afterBury['Default model upgrade: vegetation on feeder cb_301'].upgrades[0].key()
    assert abs(small.upfront() - (trim.upfront() - 5 * buriedFeet)) < 1e-6 and small.where() == 'feeder cb_301' and small.description.endswith('leaving out the spans undergrounded after it was picked')
    assert model.LineWork('x', 'vegetation', ug.components, 5, 0, 4, 0, feeder).shrunk(set(ug.components)) is None
    # Devices. Fuses go to lateral heads only, and reclosers, sectionalizers and switches to three-phase branch heads and
    # customer-split points, a recloser also just downstream of the tap of each load the generator screen passes (costlyTaps).
    # Nothing goes where a device sits, and nothing off the way from a failed component up to its clearing device (the
    # reclosing device for a momentary outage, reclosers only).
    reach = {'clear': set(), 'reclose': set()}
    for e in outages:
        for x in e.elements:
            for element in feeder.pathUp(x):
                if feeder.devices.get(element) in (model.RECLOSING_DEVICES if e.isMomentary(5.0) else model.PROTECTIVE_DEVICES):
                    break
                reach['reclose' if e.isMomentary(5.0) else 'clear'].add(element)
    splitPoints = {e for h in t.backboneZones() for e, _ in t.splitPoints(h)}
    costlyTaps = {e for o in options if o.upgrades[0].kind == 'generator' for e in t.tapSites(o.upgrades[0].component)}
    for o in options:
        m = o.upgrades[0]
        if m.kind in model.DEVICE_KINDS:
            assert isinstance(m, model.ProtectiveDevice) and not feeder.devices.get(m.component) and len(o.upgrades) == 1, o.name
            assert m.component in reach['clear'] or (m.kind == 'recloser' and m.component in reach['reclose']), o.name
            assert m.component in t.laterals if m.kind == 'fuse' else m.component in t.branchHeads or m.component in splitPoints or (m.kind == 'recloser' and m.component in costlyTaps), o.name
    assert {'Default model upgrade: fuse at l_3015_3018', 'Default model upgrade: fuse at l_2021_2022', 'Default model upgrade: recloser at l_3030_3040', 'Default model upgrade: recloser at l_3030_3035', 'Default model upgrade: switch at l_3030_3035',
        'Default model upgrade: sectionalizer at l_2019_2021', 'Default model upgrade: recloser at l_2019_2021', 'Default model upgrade: switch at l_2019_2021'} <= set(byName)
    assert not {'Default model upgrade: fuse at l_3030_3035', 'Default model upgrade: switch at l_3030_3040', 'Default model upgrade: recloser at l_3080_3082', 'Default model upgrade: fuse at l_3107_3140'} & set(byName)
    assert '2/3 customer-split point of zone cb_201' in byName['Default model upgrade: sectionalizer at l_2019_2021'].description and 'lateral head (3.2 A of peak load)' in byName['Default model upgrade: fuse at l_3015_3018'].description
    assert all(feeder.deviceConflict(feeder.devices, o.upgrades[0].component, o.upgrades[0].kind) is None for o in options if o.upgrades[0].kind in model.DEVICE_KINDS)
    # Each option's placement rule: one sentence that names the option's own device type and joins every rule that put it at
    # its site, with the numbers of the rules' constants.
    assert byName['Default model upgrade: fuse at l_3015_3018'].rule == 'A fuse at the head of a lateral.' and byName['Default model upgrade: sectionalizer at l_2019_2021'].rule == 'A sectionalizer on the backbone where it splits the zone\'s customers in half or into thirds.'
    assert byName['Default model upgrade: underground on lateral l_3015_3018'].rule == 'Covers the whole lateral that holds a failed span.' and byName['Default model upgrade: vegetation on feeder cb_301'].rule == 'Trims every overhead span of the feeder that holds a failed span.'
    assert byName['Default model upgrade: harden on backbone of zone cb_301'].rule == 'Covers every backbone span of the protection zone that holds a failed span.' and byName['Default model upgrade: automation at cb_202'].rule == 'Remote control of an existing switch that has loads below it.'
    assert all(o.rule.startswith(f'A {o.upgrades[0].kind} ') for o in options if o.upgrades[0].kind in model.DEVICE_KINDS) and all(o.rule for o in options)
    assert model.placementRule('recloser', ['lateralAmps', 'longLateral', 'treeLateral']) == 'A recloser at the head of a lateral whose peak load is over 20 A, that is longer than 1 mile and that had a tree-caused outage.'
    assert model.placementRule('recloser', ['longLateral']) == 'A recloser at the head of a lateral longer than 1 mile.' and model.placementRule('recloser', ['treeLateral', 'longLateral']) == 'A recloser at the head of a lateral that is longer than 1 mile and that had a tree-caused outage.'
    assert model.placementRule('recloser', ['lateralAmps', 'treeLateral']) == 'A recloser at the head of a lateral whose peak load is over 20 A and that had a tree-caused outage.'
    assert model.placementRule('recloser', ['branchHead', 'costlyLoad', 'existingSwitch']) == ('A recloser at the head of a three-phase branch and on the backbone just downstream of the tap of a load whose '
        'sustained outages cost at least the Benefit/Cost Floor times what a generator there would a year. It sits at an existing switch and keeps that switch\'s role of isolating a section.')
    assert model.placementRule('recloser', ['treeFailures']) == 'A recloser at the head of a lateral with tree-caused failures.' and model.placementRule('recloser', ['longLateral', 'treeFailures']) == 'A recloser at the head of a lateral that is longer than 1 mile and that has tree-caused failures.'
    assert model.placementRule('switch', ['branchHead', 'splitPoint']) == 'A switch at the head of a three-phase branch and on the backbone where it splits the zone\'s customers in half or into thirds.'
    assert model.placementRule('recloser', ['busyFuse']) == 'A recloser in place of a lateral-head fuse that clears 5 or more sustained outages a year.' and model.placementRule('service', ['service']) == model.PLACEMENT_RULES['service']
    assert model.placementRule('automation', ['existingDevice'], 'recloser') == 'Remote control of an existing recloser that has loads below it.'
    assert model.placementRule('automation', ['splitSwitch']) == 'A new remote-controlled switch at a backbone point that splits the zone\'s customers in half or into thirds, while the feeder has fewer than 4 sections.'
    # Automation: the existing switches on the way from feeder 2's faults up to cb_201, and no new switch (no split point lies
    # on a failure path in the 13-outage test record).
    assert {o.name for o in options if o.upgrades[0].kind == 'automation'} == {'Default model upgrade: automation at cb_202', 'Default model upgrade: automation at cb_203'} and all(len(o.upgrades) == 1 and o.upfront() == 37000 for o in options if o.upgrades[0].kind == 'automation')
    # Generators: at every load whose sustained interruptions cost at least the floor (1) x the generator option's yearly cost,
    # sized to its peak (rounded up) with a day of fuel at its average demand, with its islanding switch and disconnect priced
    # per generator kW; a higher floor leaves fewer, and a load already with a generator in the portfolio gets none.
    sustained = full.existingResult().loadSustainedCost
    generators = [o for o in options if o.upgrades[0].kind == 'generator']
    for o in generators:
        g, switch, disconnect = o.upgrades
        load = g.component
        assert isinstance(g, model.BackupDER) and [switch.kind, disconnect.kind] == ['islanding_switch', 'generator_disconnect'] and switch.component == disconnect.component == load and o.name == f'Default model upgrade: generator at {load}'
        assert g.kw == switch.kw == disconnect.kw == max(1.0, math.ceil(feeder.loads[load]['peak_kw'])) and g.fuelGal == math.ceil(24 * model.fuelGallonsPerHour(g.kw, feeder.loads[load]['avg_kw'])) > 0
        assert abs(o.upfront() - (g.kw * 1000 + 30000)) < 1e-9 and sustained[load] >= o.annualCost(0.07) and o.description.startswith(f'{g.kw:g} kW generator with {g.fuelGal:g} gal')
        assert g.maintenancePerYear == 20 * g.kw and switch.maintenancePerYear == disconnect.maintenancePerYear == 0
        assert o.rule == 'A generator, with a transfer switch and a disconnect, at a load whose sustained outages cost at least the Benefit/Cost Floor times what the generator would a year.'
    def generatorYearly(load):
        # The generator option's yearly cost, its three parts' up-front costs over their lives plus the generator's $20 a kW of maintenance.
        kw = max(1.0, math.ceil(feeder.loads[load]['peak_kw']))
        return (910 * kw + 27500) * model._crf(0.07, 20) + (55 * kw + 2000) * model._crf(0.07, 20) + (35 * kw + 500) * model._crf(0.07, 30) + 20 * kw
    paying = {l for l, cost in sustained.items() if cost > 0 and cost >= generatorYearly(l)}
    assert {o.upgrades[0].component for o in generators} == paying and len(paying) < len(feeder.loads)
    assert len([o for o in model.defaultModelUpgradeOptions(feeder, outages, full.existingResult(), costTable, floor=5.0) if o.upgrades[0].kind == 'generator']) < generatorCount
    firstGenerator = generators[0]
    withGenerator = {o.name for o in model.defaultModelUpgradeOptions(feeder, outages, full.existingResult(), costTable, state=firstGenerator.state(feeder))}
    assert firstGenerator.name not in withGenerator and {o.name for o in generators[1:]} <= withGenerator
    # The 20 A rule, a tree-caused outage, a long lateral, the series cap and automation with a new switch, on crafted runs.
    def generated(f, evs, fuseBlowing=False):
        ''' The default model upgrade options for these outages on circuit f, every load of the class its phases give (no customer file). '''
        c = model.Customers(f, None)
        return model.defaultModelUpgradeOptions(f, evs, model.Evaluator(f, c, evs, model.ZoneExtent(f, 60.0), model.buildCosts(model.readInputs(model.defaultInputs()), c, f), 0.07, 20).existingResult(), costTable, fuseBlowing=fuseBlowing)
    optionsAt = lambda f, evs, element, fuseBlowing=False: {o.upgrades[0].kind: o for o in generated(f, evs, fuseBlowing) if o.upgrades[0].kind in model.DEVICE_KINDS and o.upgrades[0].component == element}
    # Under fuse blowing a new fuse changes a momentary outage too (it would blow on it), so a lateral head on the way from a
    # blink up to its reclosing device gets a fuse option then, and only a recloser under fuse saving.
    blinkOnly = [model.Outage('b', t.lateralSpans('line.l_3015_3018')[2], 2, 'vegetation', 1.0, 'test')]
    assert set(optionsAt(feeder, blinkOnly, 'line.l_3015_3018')) == {'recloser'} and set(optionsAt(feeder, blinkOnly, 'line.l_3015_3018', fuseBlowing=True)) == {'fuse', 'recloser'}
    # A sustained outage below the circuit's own fuse at l_3107_3140 blinks breaker cb_301's zone under fuse saving, so the
    # split point l_3082_3107 between the fuse and the breaker gets a recloser option, which would shrink the blink, and no
    # other device. Under fuse blowing with failure rates the fuse blows first and nothing above it blinks, so the point gets
    # nothing.
    belowFuse = [model.Outage('u', 'line.l_3140_3148', 120, 'equipment', 1.0, 'test')]
    assert 'line.l_3082_3107' in feeder.pathUp('line.l_3107_3140') and set(optionsAt(feeder, belowFuse, 'line.l_3082_3107')) == {'recloser'}
    assert optionsAt(feeder, [model.Outage('u', 'line.l_3140_3148', 120, 'equipment', 1.0, model.RateModel.name)], 'line.l_3082_3107', fuseBlowing=True) == {}
    treeFault = [model.Outage('h', t.lateralSpans('line.l_3107_3108')[1], 120, 'vegetation', 1.0, 'test')]
    light = optionsAt(feeder, treeFault, 'line.l_3107_3108')
    assert set(light) == {'fuse', 'recloser'} and 'head of a lateral with a tree-caused outage' in light['recloser'].description and 'lateral head (' in light['fuse'].description
    # Every lateral head gets a fuse, and one over 20 A a recloser too.
    heavyKinds = optionsAt(heavy, treeFault, 'line.l_3107_3108')
    assert set(heavyKinds) == {'fuse', 'recloser'} and 'of peak load, over 20 A' in heavyKinds['recloser'].description and 'tree-caused' in heavyKinds['recloser'].description
    assert heavyKinds['recloser'].rule == 'A recloser at the head of a lateral whose peak load is over 20 A and that had a tree-caused outage.' and heavyKinds['fuse'].rule == 'A fuse at the head of a lateral.'
    assert light['recloser'].rule == 'A recloser at the head of a lateral that had a tree-caused outage.'
    # Under failure rates the rule speaks of failures.
    rateRecloser = optionsAt(feeder, [model.Outage('h', t.lateralSpans('line.l_3107_3108')[1], 120, 'vegetation', 1.0, model.RateModel.name)], 'line.l_3107_3108')['recloser']
    assert rateRecloser.rule == 'A recloser at the head of a lateral with tree-caused failures.' and 'head of a lateral with tree-caused failures' in rateRecloser.description
    longFeeder = _protected(_edited(feeder.tree, {s: {'length': str(2 * float(feeder.elements[s]['ob']['length']))} for s in t.lateralSpans('line.l_3053_3055')}))
    equipmentFault = [model.Outage('l', t.lateralSpans('line.l_3053_3055')[1], 120, 'equipment', 1.0, 'test')]
    assert set(optionsAt(feeder, equipmentFault, 'line.l_3053_3055')) == {'fuse'} and longFeeder.topology().lateralFeet('line.l_3053_3055') > model.LONG_LATERAL_FEET
    longKinds = optionsAt(longFeeder, equipmentFault, 'line.l_3053_3055')
    assert set(longKinds) == {'fuse', 'recloser'} and 'miles long' in longKinds['recloser'].description and longKinds['recloser'].rule == 'A recloser at the head of a lateral longer than 1 mile.'
    # Below breaker cb_301, two reclosers in series above the tree branch leave only the switch at its head, since a recloser
    # there would make five breakers, reclosers and fuses in series with a service transformer's fuse. One leaves room for it.
    reclosers = [('line.l_3003_3005', 'recloser'), ('line.l_3005_3008', 'recloser')]
    assert set(optionsAt(_protected(feeder.tree, reclosers), [model.Outage('c', 'line.l_3038_3039', 120, 'vegetation', 1.0, 'test')], 'line.l_3030_3035')) == {'switch'}
    assert set(optionsAt(_protected(feeder.tree, reclosers[:1]), [model.Outage('c', 'line.l_3038_3039', 120, 'vegetation', 1.0, 'test')], 'line.l_3030_3035')) == {'recloser', 'switch'}
    # A fault below feeder 3's 1/2 point puts the split points on its path: a new remote-controlled switch at the 1/2 and 1/3
    # points (cb_302 is the feeder's one existing boundary, so two more make four sections; the 2/3 point gets none), priced
    # as a switch plus its automation and counted as a device.
    trunkOptions = {o.name: o for o in generated(feeder, [model.Outage('d', 'line.l_3082_3107', 120, 'equipment', 1.0, 'test')])}
    auto = trunkOptions['Default model upgrade: automation at l_3080_3082']
    assert [m.kind for m in auto.upgrades] == ['automation', 'switch'] and auto.devices() == {'line.l_3080_3082': 'switch'} and auto.upfront() == 37000 + 8000 and auto.rule == model.PLACEMENT_RULES['splitSwitch']
    assert abs(auto.annualCost(0.07) - (37000 * model._crf(0.07, 15) + 800 + 8000 * model._crf(0.07, 30) + 100)) < 1e-6 and 'new switch with remote control at the 1/2 customer-split point' in auto.description
    assert 'Default model upgrade: automation at l_3082_3107' in trunkOptions and 'Default model upgrade: automation at l_3030_3031' not in trunkOptions and 'Default model upgrade: automation at cb_302' in trunkOptions
    assert auto.state(feeder).devices['line.l_3080_3082'] == 'switch' and auto.state(feeder).automated == {'line.l_3080_3082': 2.0}
    # Undergrounding a lateral whose spans differ in phase count. With one span of lateral l_3015_3018 made two-phase, the
    # option holds a single-phase part at $115 a foot and a two-phase part at $180, one measure under one name.
    twoPhaseSpan = t.lateralSpans('line.l_3015_3018')[1]
    twoPhase = _protected(_edited(feeder.tree, {twoPhaseSpan: {'phases': '2'}}))
    mixedUg = {o.name: o for o in generated(twoPhase, [model.Outage('u', twoPhaseSpan, 120, 'equipment', 1.0, 'test')])}['Default model upgrade: underground on lateral l_3015_3018']
    feet, twoFeet = t.lateralFeet('line.l_3015_3018'), feeder.lengthFeet(twoPhaseSpan)
    assert [(m.kind, m.unitCost, len(m.components)) for m in mixedUg.upgrades] == [('underground', 115, 3), ('underground', 180, 1)] and mixedUg.lineWorkKind() == 'underground'
    assert abs(mixedUg.upfront() - (115 * (feet - twoFeet) + 180 * twoFeet)) < 1e-6 and mixedUg.lineWorkSpans(('underground',)) == set(t.lateralSpans('line.l_3015_3018')) and model.optionSize(mixedUg) == (round(feet, 2), 'ft')
    assert f'({feet - twoFeet:,.0f} ft single-phase, {twoFeet:,.0f} ft two-phase)' in mixedUg.description and model.upgradeType(mixedUg) == 'Single-phase undergrounding + Two-phase undergrounding'
    assert {'Default model upgrade: recloser at l_3080_3082', 'Default model upgrade: sectionalizer at l_3080_3082', 'Default model upgrade: switch at l_3080_3082'} <= set(trunkOptions)
    # A recloser at a switch, and past a costly load, on iowa240 as it is (its feeder heads are switches, and it has no
    # protective devices) with the default four-outage record. A switch site a placement rule picks gets a recloser and no
    # other device, so the three-phase branch heads cb_201 and cb_301, on the way up from the outages, get a recloser and
    # not the branch heads' switch. The recloser keeps the switch's isolating role, and its remote control when it has one.
    # Each load that passes the generator screen gets a recloser just downstream of its tap too, load_2002's at l_2002_2003,
    # priced with the description naming the load and what its sustained interruptions cost.
    bare = model.Feeder(dssConvert.omdToTree(str(Path(omf.omfDir, 'static', 'publicFeeders', model.DEFAULT_FEEDER + '.omd'))), [])
    bareOutages = model.HistoryRecord(bundledFile(model.DEFAULT_OUTAGES)).outages(bare, [])
    bareCustomers = model.Customers(bare, None)
    bareBase = model.Evaluator(bare, bareCustomers, bareOutages, model.ZoneExtent(bare, 60.0), model.buildCosts(model.readInputs(model.defaultInputs()), bareCustomers, bare), 0.07, 20).existingResult()
    bareOptions = {o.name: o for o in model.defaultModelUpgradeOptions(bare, bareOutages, bareBase, costTable)}
    bareTopology = bare.topology()
    # The switches at the feeders' heads hold the breakers the model assumes, so they get no device and no remote control. A
    # recloser at another switch's site keeps the switch's role of isolating a section, and at one of the circuit's own
    # switches its remote control too, as at l_3030_3035 made a switch, a three-phase branch head above outage 1.
    assert not {f'Default model upgrade: {kind} at {head}' for kind in model.DEVICE_KINDS + ('automation',) for head in ('cb_101', 'cb_201', 'cb_301')} & set(bareOptions)
    switched = model.Feeder(_edited(feeder.tree, {'line.l_3030_3035': {'switch': 'yes'}}))
    atSwitch = {o.name: o for o in model.defaultModelUpgradeOptions(switched, model.HistoryRecord(bundledFile(model.DEFAULT_OUTAGES)).outages(switched, []), bareBase, costTable)}['Default model upgrade: recloser at l_3030_3035']
    assert atSwitch.rule.startswith('A recloser at the head of a three-phase branch') and atSwitch.rule.endswith(' It sits at an existing switch and keeps that switch\'s role of isolating a section.')
    assert atSwitch.description.startswith('new recloser at l_3030_3035, at the existing switch there: three-phase branch head') and atSwitch.state(switched).devices['line.l_3030_3035'] == 'recloser'
    remote = model.UpgradeSet('', [model.Automation('a', 'automation', 'line.l_3030_3035', 15000, 0, 15, 0, switched, minutes=2.0)] + atSwitch.upgrades).state(switched)
    assert remote.devices['line.l_3030_3035'] == 'recloser' in model.SWITCHING_DEVICES and remote.automated == {'line.l_3030_3035': 2.0}
    screenedLoads = [o.upgrades[0].component for o in bareOptions.values() if o.upgrades[0].kind == 'generator']
    costly = {o.upgrades[0].component for o in bareOptions.values() if model.PLACEMENT_RULES['costlyLoad'] in o.rule}
    assert 'load_2002' in screenedLoads and costly and costly <= {e for l in screenedLoads for e in bareTopology.tapSites(l)} and not bareTopology.tapSites('load_2034')
    pastLoad = bareOptions['Default model upgrade: recloser at l_2002_2003']
    assert pastLoad.rule == 'A recloser on the backbone just downstream of the tap of a load whose sustained outages cost at least the Benefit/Cost Floor times what a generator there would a year.'
    assert pastLoad.description == f'new recloser at l_2002_2003: backbone just downstream of the tap of load load_2002, whose sustained interruptions cost ${bareBase.loadSustainedCost["load_2002"]:,.0f} a year'
    # A higher floor screens out more loads, and their tap reclosers with them (load_2002's sustained interruptions cost about
    # 2.3 times its generator's yearly cost).
    strict = {o.name for o in model.defaultModelUpgradeOptions(bare, bareOutages, bareBase, costTable, floor=3.0)}
    assert 'Default model upgrade: generator at load_2002' not in strict and 'Default model upgrade: recloser at l_2002_2003' not in strict
    # On a circuit with a tie every device site can bound a section the tie restores, and the tie's remote control is one of
    # the tie's mixes (automatedTies), not a default model upgrade automation option.
    tiedOptions = model.defaultModelUpgradeOptions(tied, outages, full.existingResult(), costTable)
    assert len(tiedOptions) > len(options) and not any(o.upgrades[0].component == 'line.tie_2026_3001' for o in tiedOptions)
    # The generated options leave a custom user upgrade's places alone (NetworkState.fixed). With a user recloser at l_3030_3035
    # the site gets no device and no remote control option, and the generated ties' isolating switches leave it out too.
    userRecloser = _candidates(feeder, workDir, '1,a user recloser,recloser,bus3030,bus3035,\n')['custom user upgrade 1']
    fixedOptions = {o.name for o in model.defaultModelUpgradeOptions(feeder, outages, full.existingResult(), costTable, state=userRecloser.state(feeder))}
    assert not {name for name in fixedOptions if name.endswith(' at l_3030_3035')} and 'Default model upgrade: automation at l_3030_3035' not in fixedOptions
    assert 'line.l_3030_3035' not in {m.component for o in model.tieOptions(feeder, zones, outages, userRecloser.upgrades, costTable) for m in o.upgrades}
    # Every mix of remote control for the circuit's own tie (origin default model upgrade), over the tie switch and the isolating switches
    # its restorations use, cb_202 and cb_203, each charged once at the switch_remote_control row's cost, 7 mixes, since the
    # circuit holds the tie by crew already. A switch the portfolio already automates is left out of the mixes, and once the
    # portfolio remote-controls the tie switch its other mixes come from that pick (pickVariants), each with the tie switch,
    # so that each is a swap for the pick.
    tiedZones = model.ZoneExtent(tied, 60.0)
    existing = {o.name: o for o in model.automatedTies(tied, tiedZones, outages, [], costTable)}
    mixName = 'Default model upgrade: existing tie tie_2026_3001 with remote control of '
    assert set(existing) == {mixName + words for words in ('the tie switch', 'the switch at cb_202', 'the switch at cb_203', 'the tie switch and the switch at cb_202',
        'the tie switch and the switch at cb_203', 'the switches at cb_202 and cb_203', 'the tie switch and the switches at cb_202 and cb_203')} and all(o.origin == 'default model upgrade' for o in existing.values())
    allThree = existing[mixName + 'the tie switch and the switches at cb_202 and cb_203']
    assert allThree.rule == ('For an existing tie, remote control goes on the tie switch and the switches at cb_202 and cb_203, and a crew operates any other switch the tie needs to restore '
        'customers.') and [m.component for m in allThree.upgrades] == ['line.tie_2026_3001', 'line.cb_202', 'line.cb_203'] and allThree.upfront() == 3 * 37000
    assert {o.name for o in model.automatedTies(tied, tiedZones, outages, [model.Automation('x', 'automation', 'line.cb_202', 15000, 0, 15, 0, tied, minutes=2.0)], costTable)} == {
        mixName + 'the tie switch', mixName + 'the switch at cb_203', mixName + 'the tie switch and the switch at cb_203'}
    assert model.automatedTies(tied, tiedZones, outages, allThree.upgrades, costTable) == []
    assert {o.name for o in model.pickVariants(tied, tiedZones, outages, [allThree], costTable)} == {mixName + words for words in ('the tie switch', 'the tie switch and the switch at cb_202',
        'the tie switch and the switch at cb_203')}
    # The user stories as portfolios, the tests' user tie, operated by a crew, and the generated-option stories and the civic
    # generator built directly.
    branch = ['line.l_3030_3035', 'line.l_3035_3036', 'line.l_3036_3037', 'line.l_3037_3038', 'line.l_3038_3039']
    stories = {
        'Trim feeder 3 branch': _portfolio('Trim feeder 3 branch', model.LineWork('Trim feeder 3 branch', 'vegetation', branch, 5, 0, 4, 0, feeder,
            'Vegetation clearance on the overhead branch with five tree outages', 'feeder 3 branch')),
        'Underground l_2026_2027': _portfolio('Underground l_2026_2027', model.LineWork('Underground l_2026_2027', 'underground', ['line.l_2026_2027'], 350, 0, 40, 0, feeder,
            'Underground the line that failed in three wind, ice and heat outages')),
        'Recloser on l_3030_3040': _portfolio('Recloser on l_3030_3040', model.ProtectiveDevice('Recloser on l_3030_3040', 'recloser', 'line.l_3030_3040', 30000, 0, 20, 0, feeder,
            'Recloser for the line with five momentary faults')),
        'Automate feeder switches': _portfolio('Automate feeder switches', *[model.Automation('Automate feeder switches', 'automation', f'line.{s}', 15000, 0, 15, 0, feeder,
            f'Remote control of switch {s}', minutes=2.0) for s in ('cb_202', 'cb_203', 'cb_302')]),
        'Feeder 2 to 3 tie': tie, 'Civic generator': civic}
    assert len(stories['Trim feeder 3 branch'].upgrades) == 1 and abs(stories['Trim feeder 3 branch'].upfront() - 5 * sum(feeder.lengthFeet(s) for s in branch)) < 1e-9
    return stories


# The tests' file of the twelve kinds on iowa240, a row of each, which the runs' scenario custom12 holds too. Trimming on the
# backbone of feeder 3 where the tree outage was, a recloser at the head of the feeder 3 branch with its remote control, the
# hardening of the feeder 2 spans the wind storm took down, the undergrounding of the span the lightning struck, covered
# conductor on the lateral l_3015_3018, a fuse at the head of the cable lateral that failed on feeder 2, a sectionalizer at the
# head of the lateral l_3022_3026, a switch at the middle of the feeder 2 backbone, animal guards on t_3052, the tests' tie
# and a generator at the water well pumping station at a typed $50,000, eleven custom user upgrades.
TEST_TWELVE_KINDS = ('1,Trimming on the backbone of feeder 3 where the tree outage was,vegetation,bus3030,bus3053,\n'
    '2,Recloser at the head of the feeder 3 branch,recloser,bus3030,bus3035,\n2,Remote control of the feeder 3 branch recloser,remote_control,bus3030,bus3035,\n'
    '3,Hardening of the feeder 2 spans the wind storm took down,harden,bus2026,bus2032,\n4,Undergrounding of the feeder 2 span the lightning struck,underground,bus2003,bus2004,\n'
    '5,Covered conductor on the overhead lateral l_3015_3018,covered,bus3015,bus3021,\n6,Fuse at the head of the cable lateral that failed on feeder 2,fuse,bus2021,bus2022,\n'
    '7,Sectionalizer at the head of the overhead lateral l_3022_3026,sectionalizer,bus3022,bus3026,\n8,Switch at the middle of the feeder 2 backbone,switch,bus2032,bus2033,\n'
    '9,Animal guards on service transformer t_3052,animal_guard,bus3052,t_bus3052_l,\n10,Tie from feeder 2 to feeder 3,tie,bus2026,bus3001,\n'
    '11,Generator at the water well pumping station,generator,t_bus2029_l,,50000\n')


def _testCustomKinds(feeder, outages, workDir):
    ''' The custom user upgrades file's nine kinds beside the tie, remote control and recloser, on iowa240 as it is and on the
	tests' protected tree (feeder). A row of each of the twelve kinds and what it installs, the paths of line work and the
	warning for the spans of cable a row leaves out, the devices in place of the circuit's own and of the breaker the model
	assumes, with the errors for a sectionalizer or a switch there, the pad-mounted price of a switch on a span a row
	buries, a typed up_front_cost split over a generator's parts and over undergrounding of two phase counts, the warnings
	for a row that covers several components, every conflict within one custom user upgrade and across two, the generated
	line work kept off a custom user upgrade's work and every error of the nine kinds. '''
    plain = model.Feeder(feeder.tree, [])
    costs = model.parseCosts(bundledFile(model.DEFAULT_COSTS))
    price = model._priced(costs)
    assert model.CANDIDATE_KINDS == ('vegetation', 'underground', 'harden', 'covered', 'recloser', 'fuse', 'sectionalizer', 'switch', 'remote_control', 'animal_guard', 'tie', 'generator')
    assert set(model.CANDIDATE_RULES) == set(model.CANDIDATE_KINDS) and all(model.PLACEMENT_RULES[rule].endswith(' from the custom user upgrades file.') for rule in model.CANDIDATE_RULES.values())
    # A row of each kind, every part at the default prices but the generator's, whose typed $50,000 is split over its three
    # parts in proportion to their default prices, $36,600, $2,550 and $850 for its 10 kW, each keeping its own life.
    quiet = []
    twelve = _candidates(plain, workDir, TEST_TWELVE_KINDS, warnings=quiet)
    assert quiet == [] and model.userDeviceWarnings(plain, list(twelve.values())) == [], quiet
    assert [(name, round(o.upfront(), 2)) for name, o in twelve.items()] == [('custom user upgrade 1', 6300.0), ('custom user upgrade 2', 47500.0), ('custom user upgrade 3', 20720.0),
        ('custom user upgrade 4', 199500.0), ('custom user upgrade 5', 86832.0), ('custom user upgrade 6', 3000.0), ('custom user upgrade 7', 15000.0), ('custom user upgrade 8', 8000.0),
        ('custom user upgrade 9', 300.0), ('custom user upgrade 10', 111750.0), ('custom user upgrade 11', 50000.0)]
    assert [o.rule for o in twelve.values()] == ['Vegetation trimming from the custom user upgrades file.', 'A recloser from the custom user upgrades file. Remote control from the custom user '
        'upgrades file.', 'Hardening from the custom user upgrades file.', 'Undergrounding from the custom user upgrades file.', 'Covered conductor from the custom user upgrades file.',
        'A fuse from the custom user upgrades file.', 'A sectionalizer from the custom user upgrades file.', 'A switch from the custom user upgrades file.',
        'An animal guard from the custom user upgrades file.', 'A tie from the custom user upgrades file.', 'A generator, with a transfer switch and a disconnect, from the custom user upgrades file.']
    trim = twelve['custom user upgrade 1'].upgrades[0]
    assert trim.components == [f'line.{s}' for s in ('l_3030_3035', 'l_3035_3036', 'l_3036_3037', 'l_3037_3038', 'l_3038_3039', 'l_3039_3053')] and trim.quantity() == 1260 and trim.where() == 'spans from bus3030 to bus3053'
    assert model.partLine(plain, twelve['custom user upgrade 1'], trim) == 'Vegetation trimming on spans from bus3030 to bus3053' and trim.row(0.07)['elements'] == 'spans from bus3030 to bus3053'
    assert [(type(m).__name__, m.kind, m.component, m.costRow) for m in twelve['custom user upgrade 2'].upgrades] == [('ProtectiveDevice', 'recloser', 'line.l_3030_3035', 'recloser_3_phase'),
        ('Automation', 'automation', 'line.l_3030_3035', 'recloser_remote_control')]
    assert twelve['custom user upgrade 3'].upgrades[0].components == ['line.l_2026_2027', 'line.l_2027_2032'] and twelve['custom user upgrade 4'].upgrades[0].components == ['line.l_2003_2004']
    assert [(m.kind, m.costRow, m.lifeYears) for m in twelve['custom user upgrade 4'].upgrades] == [('underground', 'underground_3_phase', 30.0)]
    assert twelve['custom user upgrade 5'].upgrades[0].components == [f'line.{s}' for s in ('l_3015_3018', 'l_3018_3019', 'l_3019_3020', 'l_3020_3021')]
    assert [(m.kind, m.component, m.costRow) for o in ('custom user upgrade 6', 'custom user upgrade 7', 'custom user upgrade 8', 'custom user upgrade 9') for m in twelve[o].upgrades] == [
        ('fuse', 'line.l_2021_2022', 'fuse'), ('sectionalizer', 'line.l_3022_3026', 'sectionalizer'), ('switch', 'line.l_2032_2033', 'switch'), ('animal_guard', 'transformer.t_3052', 'animal_guard')]
    generator = twelve['custom user upgrade 11']
    assert [(type(m).__name__, m.kind, m.component, m.kw, round(m.upfront(), 2), m.lifeYears, m.costRow) for m in generator.upgrades] == [
        ('BackupDER', 'generator', 'load_2029', 10.0, 45750.0, 20.0, None), ('GeneratorEquipment', 'islanding_switch', 'load_2029', 10.0, 3187.5, 20.0, None),
        ('GeneratorEquipment', 'generator_disconnect', 'load_2029', 10.0, 1062.5, 30.0, None)]
    assert generator.upgrades[0].fuelGal == math.ceil(24 * model.fuelGallonsPerHour(10, plain.loads['load_2029']['avg_kw'])) and model.upgradeType(generator) == 'Generator (custom user upgrade 11)'
    # The places of the devices and the remote control are fixed, and the line work, the guards and the generator fix none,
    # so the search may still put a device on a span a row trims.
    everything = model.UpgradeSet('', [m for o in twelve.values() for m in o.upgrades]).state(plain)
    assert everything.fixed == {'line.l_3030_3035', 'line.l_2021_2022', 'line.l_3022_3026', 'line.l_2032_2033'} and everything.cable() == {'line.l_2003_2004'}
    assert [g.component for g in everything.guards] == ['transformer.t_3052'] and [(s.load, s.genKw) for s in everything.backups] == [('load_2029', 10.0)]
    assert [(w.kind, len(w.components)) for w in everything.lineWork] == [('vegetation', 6), ('harden', 2), ('underground', 1), ('covered', 4)] and all(w.user for w in everything.lineWork)
    # Blank descriptions give each part its own.
    own = _candidates(plain, workDir, '1,,vegetation,bus3030,bus3053,\n2,,underground,bus3008,bus3018,\n3,,animal_guard,bus3052,t_bus3052_l,\n4,,generator,t_bus2029_l,,\n5,,switch,bus2032,bus2033,\n')
    assert own['custom user upgrade 1'].description == 'vegetation from bus3030 to bus3053, 6 spans and 1,260 ft'
    assert [m.description for m in own['custom user upgrade 2'].upgrades] == ['the single-phase spans of the undergrounding from bus3008 to bus3018, 1 span and 181 ft',
        'the three-phase spans of the undergrounding from bus3008 to bus3018, 1 span and 322 ft']
    assert own['custom user upgrade 3'].description == 'animal guards on service transformer t_3052 (bushing covers, an arrester cap, a cutout cover and covered jumpers)'
    assert own['custom user upgrade 4'].description == (f'10 kW generator with {generator.upgrades[0].fuelGal:g} gal (a day at its average demand) for load load_2029; the islanding (transfer) '
        'switch of the generator at load_2029; the disconnect of the generator at load_2029') and own['custom user upgrade 5'].description == 'new switch at l_2032_2033'
    # A typed up_front_cost on undergrounding of two phase counts, l_3015_3018 on one phase at $115 a foot and l_3008_3015 on
    # three at $250, is split in proportion to their default prices, $20,815 and $80,500.
    assert [round(m.upfront(), 2) for m in own['custom user upgrade 2'].upgrades] == [20815.0, 80500.0]
    typed = _candidates(plain, workDir, '2,,underground,bus3008,bus3018,50000\n')['custom user upgrade 2']
    assert [(round(m.upfront(), 2), m.lifeYears, m.costRow) for m in typed.upgrades] == [(round(50000 * 20815 / 101315, 2), 30.0, None), (round(50000 * 80500 / 101315, 2), 30.0, None)]
    # A line work row covers the overhead spans of the path between its buses and names the spans of cable it leaves out.
    # The trim from bus3001 to bus3035 covers its five overhead spans, 1,154 ft, and leaves out the cable l_3001_3003 and
    # l_3003_3005, and the path runs from either bus.
    left = []
    path = _candidates(plain, workDir, '2,,vegetation,bus3001,bus3035,\n', warnings=left)['custom user upgrade 2']
    assert left == ['In custom user upgrade 2, the vegetation row from bus3001 to bus3035 covers 5 overhead spans and leaves out 2 spans of cable, l_3001_3003 and l_3003_3005.'], left
    assert path.upgrades[0].components == [f'line.{s}' for s in ('l_3005_3008', 'l_3008_3015', 'l_3015_3022', 'l_3022_3030', 'l_3030_3035')] and path.upfront() == 5 * 1154
    assert _candidates(plain, workDir, '2,,vegetation,bus3053,bus3030,\n')['custom user upgrade 2'].upgrades[0].components == trim.components[::-1]
    # A path between two branches of one feeder runs up to where they meet and down, l_3015_3016's lateral to l_3015_3018's.
    across = _candidates(plain, workDir, '1,,harden,bus3016,bus3018,\n')['custom user upgrade 1'].upgrades[0].components
    assert across == ['line.l_3015_3016', 'line.l_3015_3018'], across
    # A device row replaces whatever the circuit holds at its place. A recloser and a fuse in place of the breaker the model
    # assumes at cb_201 are installed with a warning, the fuse's saying that nothing above it recloses, and a sectionalizer or a
    # switch there is an error, since neither clears a fault, as it is in place of the circuit's own breaker. A fuse of the
    # circuit's own keeps the approved words.
    assumed = []
    recloserHead = _candidates(plain, workDir, '3,,recloser,bus1,bus2001,\n', warnings=assumed)
    fuseHead = _candidates(plain, workDir, '3,,fuse,bus2001,bus1,\n', warnings=assumed)
    assert assumed == ['In custom user upgrade 3, the recloser at cb_201 replaces the breaker the model assumes there. It is installed as the file asks.',
        'In custom user upgrade 3, the fuse at cb_201 replaces the breaker the model assumes there. It is installed as the file asks. Nothing above it recloses, so every fault it clears blows it.'], assumed
    assert recloserHead['custom user upgrade 3'].devices() == {'line.cb_201': 'recloser'} and fuseHead['custom user upgrade 3'].state(plain).devices['line.cb_201'] == 'fuse'
    assert fuseHead['custom user upgrade 3'].upgrades[0].description == 'new fuse at cb_201, in place of the breaker there' and fuseHead['custom user upgrade 3'].upfront() == 3000
    for where, upgrades, words in ((plain, '1,,sectionalizer,bus1,bus2001,\n', 'line 2, a sectionalizer cannot replace the breaker at cb_201, since a sectionalizer clears no fault and the breaker '
            'clears the faults below it. A recloser or a fuse row can replace it.'), (plain, '1,,switch,bus2001,bus1,\n', 'line 2, a switch cannot replace the breaker at cb_201'),
            (feeder, '1,,switch,bus1,bus3001,\n', 'line 2, a switch cannot replace the breaker at cb_301')):
        _raises(words, _candidates, where, workDir, upgrades)
    ownFuse = []
    _candidates(feeder, workDir, '3,,switch,bus2044,bus2053,\n5,,fuse,bus1,bus2001,\n', warnings=ownFuse)
    assert ownFuse == ['In custom user upgrade 3, the switch at l_2044_2053 replaces the circuit\'s own fuse there. It is installed as the file asks.',
        'In custom user upgrade 5, the fuse at cb_201 replaces the circuit\'s own breaker there. It is installed as the file asks.'], ownFuse
    # A span a row of the file buries counts as cable for the devices' prices, so a switch on l_3018_3019, whose span above,
    # l_3015_3018, the same row buries, is pad-mounted switchgear at $60,000, in another custom user upgrade too, and one on
    # the row's first span sits on the riser pole at $8,000. Undergrounding and a device on one span do not conflict.
    buriedSwitch = _candidates(plain, workDir, '1,,underground,bus3015,bus3019,\n2,,switch,bus3018,bus3019,\n2,,remote_control,bus3019,bus3018,\n3,,switch,bus3015,bus3018,\n'
        '3,,remote_control,bus3015,bus3018,\n')
    assert [(m.kind, m.costRow, m.upfront()) for m in buriedSwitch['custom user upgrade 2'].upgrades] == [('switch', 'switch_pad_mounted', 60000.0), ('automation', 'switch_remote_control_pad_mounted', 67000.0)]
    assert [(m.kind, m.costRow, m.upfront()) for m in buriedSwitch['custom user upgrade 3'].upgrades] == [('switch', 'switch', 8000.0), ('automation', 'switch_remote_control', 37000.0)]
    assert buriedSwitch['custom user upgrade 1'].upfront() == 115 * (plain.lengthFeet('line.l_3015_3018') + plain.lengthFeet('line.l_3018_3019'))
    # A row that covers several components is priced for each, with a warning when its up_front_cost is blank, two lines that
    # join bus3030 and bus3035 for line work and two loads on one bus for a generator.
    doubled = _protected(feeder.tree + [{'!CMD': 'new', 'object': 'line.l_3030_3035b', 'bus1': 'bus3030.2', 'bus2': 'bus3035.2', 'phases': '1', 'length': '220', 'units': 'ft', 'linecode': 'oh_1p_type5'},
        {**plain.loads['load_2029']['ob'], 'object': 'load.load_2029b'}])
    several = []
    both = _candidates(doubled, workDir, '3,,vegetation,bus3030,bus3036,\n4,,generator,t_bus2029_l,,\n', warnings=several)
    assert both['custom user upgrade 3'].upgrades[0].components == ['line.l_3030_3035', 'line.l_3030_3035b', 'line.l_3035_3036'] and both['custom user upgrade 3'].upfront() == 5 * (103 + 220 + 271)
    assert several == ['In custom user upgrade 3, the vegetation row from bus3030 to bus3036 covers 2 lines that join the same two buses (l_3030_3035 and l_3030_3035b) and is priced for each of them. '
        'If they are one line written once for each phase, type the real price in up_front_cost.', 'In custom user upgrade 4, the generator row at t_bus2029_l covers 2 loads on that bus (load_2029 and '
        'load_2029b) and is priced for each of them. If they are one load written once for each phase, type the real price in up_front_cost.'], several
    assert [m.component for m in both['custom user upgrade 4'].upgrades] == ['load_2029'] * 3 + ['load_2029b'] * 3
    # Two rows that conflict on one place are an error, in one custom user upgrade or in two, the same kind of line work twice
    # on a span, undergrounding with any other line work, two devices on one element, two kits of animal guards on one
    # transformer and two generators at one load, and a remote control belongs in the custom user upgrade of its device.
    # Trimming, hardening and covered conductor on one span, and a recloser on a trimmed span, do not conflict.
    assert len(_candidates(plain, workDir, '1,,vegetation,bus3030,bus3036,\n1,,harden,bus3035,bus3036,\n2,,covered,bus3030,bus3036,\n2,,recloser,bus3035,bus3036,\n')) == 2
    for upgrades, words in (
            ('1,,vegetation,bus3030,bus3036,\n1,,vegetation,bus3035,bus3037,\n', 'line 3, the vegetation row of custom user upgrade 1 and the vegetation row of custom user upgrade 1 on line 2 both '
                'cover l_3035_3036, and a span takes each kind of line work once.'),
            ('1,,harden,bus3030,bus3036,\n2,,harden,bus3036,bus3035,\n', 'line 3, the harden row of custom user upgrade 2 and the harden row of custom user upgrade 1 on line 2 both cover l_3035_3036'),
            ('1,,vegetation,bus3030,bus3053,\n2,,underground,bus3038,bus3039,\n', 'line 3, the underground row of custom user upgrade 2 and the vegetation row of custom user upgrade 1 on line 2 both '
                'cover l_3038_3039, and undergrounding and vegetation trimming cannot share a span.'),
            ('1,,underground,bus3038,bus3039,\n1,,harden,bus3030,bus3053,\n', 'line 3, the harden row of custom user upgrade 1 and the underground row of custom user upgrade 1 on line 2 both '
                'cover l_3038_3039, and undergrounding and hardening cannot share a span.'),
            ('1,,underground,bus3038,bus3039,\n2,,covered,bus3039,bus3038,\n', 'and undergrounding and covered conductor cannot share a span.'),
            ('1,,recloser,bus2032,bus2033,\n1,,fuse,bus2032,bus2033,\n', 'line 3, the fuse row of custom user upgrade 1 and the recloser row of custom user upgrade 1 on line 2 both go on l_2032_2033, '
                'and one element holds one device.'),
            ('1,,switch,bus2032,bus2033,\n2,,sectionalizer,bus2033,bus2032,\n', 'line 3, the sectionalizer row of custom user upgrade 2 and the switch row of custom user upgrade 1 on line 2 both go on '
                'l_2032_2033'),
            ('1,,animal_guard,bus3052,t_bus3052_l,\n2,,animal_guard,t_bus3052_l,bus3052,\n', 'line 3, the animal_guard row of custom user upgrade 2 and the animal_guard row of custom user upgrade 1 on '
                'line 2 both go on t_3052, and a transformer takes one kit of animal guards.'),
            ('1,,generator,t_bus2029_l,,\n1,,generator,t_bus2029_l,,\n', 'line 3, the generator row of custom user upgrade 1 and the generator row of custom user upgrade 1 on line 2 both go at load_2029, '
                'and a load takes one generator.'),
            ('1,,switch,bus2032,bus2033,\n2,,remote_control,bus2033,bus2032,\n', 'line 3, the remote control between bus2033 and bus2032 works the switch of custom user upgrade 1 at l_2032_2033, so it '
                'belongs in custom user upgrade 1, where a Budget buys both or neither.'),
            ('2,,remote_control,bus3022,bus3026,\n1,,sectionalizer,bus3022,bus3026,\n', 'line 2, the remote control between bus3022 and bus3026 works the sectionalizer of custom user upgrade 1 at '
                'l_3022_3026'),
            ('1,,fuse,bus2032,bus2033,\n1,,remote_control,bus2032,bus2033,\n', 'line 3, l_2032_2033 holds a fuse, which takes no remote control, since a fuse is a cutout, not a switch.')):
        _raises(words, _candidates, plain, workDir, upgrades)
    # A remote control with the sectionalizer of its own custom user upgrade is a switch's, $37,000.
    assert [(m.kind, m.upfront()) for m in _candidates(plain, workDir, '1,,remote_control,bus3022,bus3026,\n1,,sectionalizer,bus3022,bus3026,\n')['custom user upgrade 1'].upgrades] == [
        ('automation', 37000.0), ('sectionalizer', 15000.0)]
    # The errors of the nine kinds, each naming the file and the line. Any other word, an underground row on cable alone, a
    # line work row across two feeders or on one bus, a generator row with bus2, at a bus with no load or at a load with no
    # demand (load_2028), an animal guard off a service transformer, and a fuse, sectionalizer or switch on a voltage
    # regulator or the substation transformer.
    for upgrades, words in (
            ('1,x,trim,bus3030,bus3035,\n', 'line 2, upgrade must be vegetation, underground, harden, covered, recloser, fuse, sectionalizer, switch, remote_control, animal_guard, tie or generator, '
                'not "trim".'),
            ('1,,underground,bus3107,bus3140,\n', 'line 2, the underground row from bus3107 to bus3140 covers no overhead span, since every span between them is cable.'),
            ('1,,vegetation,bus3030,bus3030,\n', 'line 2, the vegetation row from bus3030 to bus3030 covers no overhead span, since no span lies between them.'),
            ('1,,vegetation,bus2026,bus3001,\n', 'line 2, bus2026 is on feeder cb_201 and bus3001 on feeder cb_301, and a vegetation row covers the spans of one feeder. Give a row for each feeder.'),
            ('1,,underground,bus2026,,\n', 'line 2, an underground row needs bus2.'),
            ('1,,generator,t_bus2029_l,bus2029,\n', 'line 2, a generator row leaves bus2 blank, since a generator goes at the load on bus1.'),
            ('1,,generator,bus2029,,\n', 'line 2, bus bus2029 holds no load, so the generator has no place. Give the bus of the load it goes at.'),
            ('1,,generator,t_bus2028_l,,\n', 'line 2, load load_2028 on bus t_bus2028_l has no demand, an average of 0 kW, so a generator there has nothing to carry.'),
            ('1,,animal_guard,bus2026,bus2027,\n', 'line 2, an animal guard cannot go on l_2026_2027, which is an overhead line. An animal guard goes on a service transformer.'),
            ('1,,animal_guard,bus2026,bus2030,\n', 'line 2, no line, switch or transformer joins bus2026 and bus2030, so an animal guard has no place.'),
            ('1,,fuse,bus_xfmr,bus1,\n', 'line 2, a fuse cannot go on sub_regulator_a, which is a voltage regulator. A fuse goes on an overhead line, an underground line, a service transformer or a switch.'),
            ('1,,sectionalizer,eq_source_bus,bus_xfmr,\n', 'line 2, a sectionalizer cannot go on sub_xfmr, which is a substation transformer. A sectionalizer goes on an overhead line, an underground line '
                'or a switch.'),
            ('1,,switch,bus1,bus_xfmr,\n', 'line 2, a switch cannot go on sub_regulator_a, which is a voltage regulator.')):
        _raises(words, _candidates, plain, workDir, upgrades)
    # The generated options keep off the work of a custom user upgrade they conflict with, so the search never tries them. With
    # a custom trim of the backbone of feeder 3 from bus3030 to bus3053, the undergrounding of that backbone and the feeder's
    # trims leave its six spans out, while hardening and covered conductor, which combine with trimming, keep them, and a
    # device may go on a trimmed span. Its undergrounding of l_2003_2004 leaves that span to no generated line work.
    full = _FullEvaluator(plain, model.Customers(plain, None), outages, model.ZoneExtent(plain, 60.0), model.buildCosts(model.readInputs(model.defaultInputs()), model.Customers(plain, None), plain), 0.07, 20)
    before = {o.name: o for o in model.defaultModelUpgradeOptions(plain, outages, full.existingResult(), costs)}
    custom = _candidates(plain, workDir, '1,,vegetation,bus3030,bus3053,\n2,,underground,bus3008,bus3015,\n')
    after = {o.name: o for o in model.defaultModelUpgradeOptions(plain, outages, full.existingResult(), costs, state=model.UpgradeSet('', [m for o in custom.values() for m in o.upgrades]).state(plain))}
    trimmed, buried = set(custom['custom user upgrade 1'].upgrades[0].components), {'line.l_3008_3015'}
    def spans(options, name):
        return {c for m in options[name].upgrades for c in m.components}
    for name in ('Default model upgrade: underground on backbone of zone cb_301', 'Default model upgrade: vegetation on backbone of zone cb_301', 'Default model upgrade: vegetation on feeder cb_301'):
        assert trimmed <= spans(before, name) and spans(after, name) == spans(before, name) - trimmed - buried, name
    for name in ('Default model upgrade: harden on backbone of zone cb_301', 'Default model upgrade: covered on backbone of zone cb_301'):
        assert spans(after, name) == spans(before, name) - buried, name
    assert not any(c in trimmed for o in after.values() for m in o.upgrades if isinstance(m, model.LineWork) and m.kind in ('vegetation', 'underground') for c in m.components)
    assert {name for name in after if name.endswith('at l_3030_3035')} == {name for name in before if name.endswith('at l_3030_3035')} != set()


def _testTies(feeder, tied, customers, outages, candidates, remoteTie):
    ''' The generated ties on iowa240 with the tests' protection and the 13-outage test record. The checks cover usable
	coordinates and the map checks of a run that generates ties (checkTieMap), the switch sections, rule A, rule B and
	both together (tiePlacements), equal distances broken by bus name, the length and the 2-mile cap, the parallel rule
	against a user's tie, the circuit's own tie and a tie the search bought, every mix of remote control and the bought tie's
	other mixes from the pick (tieOptions, pickVariants), the tie row's price, life and maintenance, the Spare Capacity of Ties
	against a typed tie's own, the placement-rule sentences, the warning when one outage's restoration draws on one feeder
	through two ties (lendingWarnings), and the new switches offered with a tie (switchTieOptions), their sites, ties, parts,
	mixes, prices and sentences, a site whose tie would be parallel to the tests' user tie left out, an outage only a switch
	and a tie together can help, the search buying the pair, its mixes swapped and its parts never swapped for it, and the
	menus after a bought pair. '''
    costTable = model.parseCosts(bundledFile(model.DEFAULT_COSTS))
    zones = model.ZoneExtent(feeder, 60.0)
    def moved(points):
        # The tests' circuit with the buses of points ({bus: (longitude, latitude)}) moved there.
        return _protected([{**ob, 'x': str(points[model._vertex(ob['bus'])][0]), 'y': str(points[model._vertex(ob['bus'])][1])} if ob.get('!CMD') == 'setbusxy' and model._vertex(ob['bus']) in points else ob
            for ob in feeder.tree])
    # Usable coordinates are a longitude and a latitude in range that are not 0, 0, and a bus's nodes 4 and up sit where the
    # bus does. A bus without them has no map distance.
    assert feeder.located('bus2017') and feeder.located('bus1010#4.5.6') and feeder.distanceFeet('bus1010', 'bus1010#4.5.6') == 0 and all(feeder.located(v) for v in feeder.tin)
    zeroed = moved({'bus2017': (0, 0)})
    assert not zeroed.located('bus2017') and zeroed.distanceFeet('bus2017', 'bus3001') is None and not moved({'bus2017': (500.0, 40.0)}).located('bus2017')
    # A run that generates ties checks the map. iowa240's buses all have latitude and longitude, but its lines are a median
    # 3.55 times as long as the map distance between their ends, so it warns. A backbone bus of a feeder at 0, 0, or in
    # drawing units outside latitude and longitude, stops the run, the message naming up to 10 such buses.
    mapWarnings = model.checkTieMap(feeder)
    assert len(mapWarnings) == 1 and mapWarnings[0].startswith('The circuit\'s lines are a median 3.55 times as long as the straight map distance between their ends, more than 2 times, so') and 2 < feeder.mapScale() < 4
    assert mapWarnings[0].endswith('so the generated ties may be priced too short and too cheap, and the 2-mile cap on a tie\'s length may let longer ties through.')
    _raises(['The circuit has 3 feeders with a three-phase backbone, so the model places new ties between them by the straight map distance between their backbone buses', '1 of those buses has no usable latitude and '
        'longitude (none, or 0, 0), among them bus2017.', 'or turn Default Model Upgrades Off'], model.checkTieMap, zeroed)
    thirdFeeder = feeder.feederBuses()['line.cb_301']
    _raises([f'{len(thirdFeeder)} of those buses', f'among them {", ".join(thirdFeeder[:10])}.'], model.checkTieMap, moved({bus: (900.0, 700.0) for bus in thirdFeeder}))
    # The feeders' backbone buses are the ends a tie can have, each feeder's head bus first, 13, 48 and 50 of them.
    assert {head: (len(buses), buses[0]) for head, buses in feeder.feederBuses().items()} == {'line.cb_101': (13, 'bus1001'), 'line.cb_201': (48, 'bus2001'), 'line.cb_301': (50, 'bus3001')}
    # Switch sections are below the switches on the backbone with loads below them that head no feeder, cb_202, cb_203
    # and cb_302 (cb_102, cb_204 and cb_303 have no loads below them). A portfolio's recloser or switch on the backbone heads
    # one too, and one at a feeder's head does not.
    assert sorted(feeder.topology().switchSections()) == ['line.cb_202', 'line.cb_203', 'line.cb_302']
    assert sorted(feeder.topology({**feeder.devices, 'line.l_3030_3035': 'recloser', 'line.l_2013_2019': 'switch', 'line.cb_301': 'recloser'}).switchSections()) == [
        'line.cb_202', 'line.cb_203', 'line.cb_302', 'line.l_2013_2019', 'line.l_3030_3035']
    # Rule A gives each switch section a tie to the closest backbone bus of another feeder, bus2017 to bus3001 from cb_202's,
    # bus2026 to bus3001 from cb_203's and bus1001 to bus3076 from cb_302's. Rule B ties each pair of feeders from their
    # deepest switch sections, cb_203's and cb_302's (feeder cb_101 has none), bus2026 to bus3076 for feeders cb_201 and
    # cb_301, and bus1001 to bus2026 and bus1001 to bus3076 for feeder cb_101 with each of the others. The pair both rules
    # find is one placement with both rules.
    places = {p['ends']: p for p in model.tiePlacements(feeder)}
    assert {ends: (round(p['feet'], 1), p['rules']) for ends, p in places.items()} == {('bus2017', 'bus3001'): (1505.5, ['tieSection']), ('bus2026', 'bus3001'): (1596.1, ['tieSection']),
        ('bus1001', 'bus3076'): (1876.2, ['tieSection', 'tieDeepestOne']), ('bus1001', 'bus2026'): (1596.4, ['tieDeepestOne']), ('bus2026', 'bus3076'): (3321.4, ['tieDeepest'])}, places
    assert places[('bus1001', 'bus3076')]['why'] == ['from the switch section below cb_302', 'from the deepest switch section, below cb_302, to feeder cb_101, which has none']
    assert places[('bus2026', 'bus3076')]['why'] == ['between the deepest switch sections, below cb_203 and cb_302'] and [p['rules'][0] for p in places.values()][:3] == ['tieSection'] * 3
    # Equal distances are broken by bus name. With bus2026 moved onto bus2017's spot, the two are equally far from bus3001,
    # and cb_202's section, which holds both, gets bus2017's tie.
    equal = {p['ends']: p for p in model.tiePlacements(moved({'bus2026': feeder.coords['bus2017']}))}
    assert equal[('bus2017', 'bus3001')]['why'] == ['from the switch section below cb_202'] and equal[('bus2026', 'bus3001')]['feet'] == equal[('bus2017', 'bus3001')]['feet']
    # The options with the tests' user tie installed, with the remote control of its switch and of cb_202 and cb_203
    # (TEST_REMOTE_TIE). bus2026 to bus3001 is the user's tie, so only the user's is evaluated, and bus1001 to bus2026 is
    # parallel to it, bus1001 being 0.5 ft from bus3001. The other three are offered with every mix of remote control.
    installed = remoteTie
    options = {o.name: o for o in model.tieOptions(feeder, zones, outages, installed.upgrades, costTable)}
    byTie = collections.defaultdict(list)
    for o in options.values():
        byTie[o.upgrades[0].vertices].append(o)
    assert set(byTie) == {('bus2017', 'bus3001'), ('bus1001', 'bus3076'), ('bus2026', 'bus3076')}, set(options)
    assert model.parallelTies(feeder, ('bus1001', 'bus2026'), ('bus2026', 'bus3001')) and model.parallelTies(feeder, ('bus3001', 'bus2019'), ('bus2026', 'bus3001')) and not model.parallelTies(feeder, ('bus2017', 'bus3001'), ('bus2026', 'bus3001'))
    assert feeder.distanceFeet('bus1001', 'bus3001') < 1 and 10 < feeder.distanceFeet('bus2019', 'bus2026') < model.PARALLEL_TIE_FEET < 200 < feeder.distanceFeet('bus2017', 'bus2026') < 250
    # A tie is 1.3 times its map distance long, rounded to the foot, priced by the tie row, $50 a foot plus $8,000 for its
    # own switch over 40 years with $0.25 a foot a year of maintenance and the switch row's $100 for its switch, so bus2017 to
    # bus3001, 1,506 ft on the map, is 1,957 ft, $105,850 and $589.25 a year. Its spare capacity is the Spare Capacity of Ties,
    # as every tie's is.
    manual, remote = options['Default model upgrade: tie bus2017 to bus3001'], options['Default model upgrade: tie bus2017 to bus3001 with remote control of the tie switch']
    line = manual.upgrades[0]
    assert len(manual.upgrades) == 1 and isinstance(line, model.TieSwitch) and line.vertices == ('bus2017', 'bus3001') and line.lengthFt == 1957 == round(1.3 * places[('bus2017', 'bus3001')]['feet'])
    assert manual.upfront() == 105850 and line.lifeYears == 40 and line.maintenancePerYear == 0.25 * 1957 + 100 and abs(manual.annualCost(0.07) - (105850 * model._crf(0.07, 40) + 589.25)) < 1e-6
    assert manual.origin == remote.origin == 'default model upgrade' and model.optionSize(manual) == (1957.0, 'ft') and model.upgradeType(manual) == 'Tie' and model.upgradeType(remote) == 'Tie + Remote control at a switch'
    assert manual.description == 'new tie bus2017 to bus3001 between feeders cb_201 and cb_301, 1,957 ft long (1.3 times the 1,506 ft between them on the map), from the switch section below cb_202, operated by a crew'
    assert remote.description.endswith('from the switch section below cb_202, with remote control of the tie switch')
    assert 'spareKw' not in manual.state(feeder).ties[-1] and manual.state(feeder).ties[-1]['name'] == 'tie_bus2017_bus3001' and line.row(0.07)['unit'] == 'ft'
    # Each switch's remote control is a choice of its own, so a tie whose restorations work n switches, its own among them,
    # has 2 ** n mixes, each an option of its own holding the same tie, the tie switch's remote control at the
    # switch_remote_control row's cost and each isolating switch's at its device's. The user's cb_202 and cb_203 are left out.
    for ends, mixes in byTie.items():
        circuit = model.UpgradeSet('', installed.upgrades + [mixes[0].upgrades[0]]).state(feeder)
        sites = model.tieRemoteSites(feeder, zones, outages, circuit, mixes[0].upgrades[0].tieKey())
        assert len(mixes) == 2 ** (1 + len(sites)) and len({o.key() for o in mixes}) == len(mixes) and len({k for o in mixes for k in o.tieKeys()}) == 1, (ends, sites)
        assert not {'line.cb_202', 'line.cb_203'} & set(sites) and all(o.upfront() == 105850 + 37000 * (len(o.upgrades) - 1) for o in mixes if ends == ('bus2017', 'bus3001'))
    assert [type(m).__name__ for m in remote.upgrades] == ['TieSwitch', 'TieRemoteControl'] and remote.upfront() == 105850 + 37000 and manual.tieKeys() == remote.tieKeys()
    assert remote.state(feeder).ties[-1]['minutes'] == 2.0 and manual.state(feeder).ties[-1]['minutes'] is None
    assert options['Default model upgrade: tie bus2026 to bus3076'].upgrades[0].lengthFt == 4318 and options['Default model upgrade: tie bus1001 to bus3076'].upgrades[0].lengthFt == 2439
    assert 'from the switch section below cb_302 and from the deepest switch section, below cb_302, to feeder cb_101, which has none' in options['Default model upgrade: tie bus1001 to bus3076'].description
    # The placement-rule sentences, one clause for each rule that placed the tie and a sentence for its mix.
    assert manual.rule == 'A tie from a switch section to the closest backbone bus of another feeder. A crew operates the tie and the switches it needs to restore customers.'
    assert remote.rule == ('A tie from a switch section to the closest backbone bus of another feeder. Remote control goes on the tie switch, and a crew operates any other switch the tie '
        'needs to restore customers.')
    assert options['Default model upgrade: tie bus2026 to bus3076'].rule == 'A tie between the deepest switch sections of two feeders. A crew operates the tie and the switches it needs to restore customers.'
    assert options['Default model upgrade: tie bus1001 to bus3076'].rule == ('A tie from a switch section to the closest backbone bus of another feeder and from the deepest switch section of one feeder to the '
        'closest backbone bus of another feeder, which has no switch section. A crew operates the tie and the switches it needs to restore customers.')
    assert model.placementRule('tie', ['tieDeepestOne']) == 'A tie from the deepest switch section of one feeder to the closest backbone bus of another feeder, which has no switch section.'
    # Without the user's tie both parallel ties are offered, with every mix, until the search buys one. The menu after that
    # pick leaves out the other and offers the bought tie in no mix, and its other mixes come from the pick itself
    # (pickVariants), whatever spot the rules give the tie, each holding the same tie, so that the search swaps it for the pick.
    fresh = {o.name: o for o in model.tieOptions(feeder, zones, outages, [], costTable)}
    freshTies = {o.upgrades[0].vertices for o in fresh.values()}
    assert len(freshTies) == 5 and {('bus2026', 'bus3001'), ('bus1001', 'bus2026')} <= freshTies
    bought = fresh['Default model upgrade: tie bus2026 to bus3001']
    assert {o.upgrades[0].vertices for o in model.tieOptions(feeder, zones, outages, bought.upgrades, costTable)} == freshTies - {('bus2026', 'bus3001'), ('bus1001', 'bus2026')}
    others = model.pickVariants(feeder, zones, outages, [bought], costTable)
    assert others and all(o.tieKeys() == bought.tieKeys() and o.key() != bought.key() for o in others) and {o.key() for o in others} == {o.key() for o in fresh.values() if o.tieKeys() == bought.tieKeys()} - {bought.key()}
    # A switch section the search adds gets its tie, bus1001 to bus3035 below a recloser at l_3030_3035, and one whose tie
    # would be parallel to the user's gets none, bus2019 to bus3001 below a switch at l_2013_2019 (bus2019 is 12 ft from bus2026).
    picks = [model.ProtectiveDevice('r', 'recloser', 'line.l_3030_3035', **model._priced(costTable)('recloser_3_phase'), feeder=feeder), model.ProtectiveDevice('s', 'switch', 'line.l_2013_2019', **model._priced(costTable)('switch'), feeder=feeder)]
    assert ('bus2019', 'bus3001') in {p['ends'] for p in model.tiePlacements(feeder, model.UpgradeSet('', picks).state(feeder).devices)}
    withPicks = {o.name for o in model.tieOptions(feeder, zones, outages, installed.upgrades + picks, costTable)}
    assert 'Default model upgrade: tie bus1001 to bus3035' in withPicks and not any('bus2019' in name for name in withPicks)
    # A tie parallel to one of the circuit's own ties is not offered either.
    ownTie = {o.name for o in model.tieOptions(tied, model.ZoneExtent(tied, 60.0), outages, [], costTable)}
    assert ownTie and not any(name.endswith(('bus2026 to bus3001', 'bus1001 to bus2026')) for name in ownTie)
    # The 2-mile cap. With the map three times as large around bus1 the same rules give longer ties, and one longer than 2
    # miles at 1.3 times its map distance is not offered, every other being offered with its mixes.
    center = feeder.coords['bus1']
    large = moved({bus: (center[0] + 3 * (x - center[0]), center[1] + 3 * (y - center[1])) for bus, (x, y) in feeder.coords.items()})
    largePlaces = model.tiePlacements(large)
    longest = [p['ends'] for p in largePlaces if round(model.TIE_LENGTH_FACTOR * p['feet']) > model.TIE_MAX_FEET]
    largeOptions = model.tieOptions(large, model.ZoneExtent(large, 60.0), outages, [], costTable)
    assert longest and {o.upgrades[0].vertices for o in largeOptions} == {p['ends'] for p in largePlaces} - set(longest) and all(o.upgrades[0].lengthFt <= model.TIE_MAX_FEET for o in largeOptions)
    assert not any(o.upgrades[0].vertices in longest for o in largeOptions) and model.TIE_MAX_FEET == 10560
    # The Spare Capacity of Ties limits every tie. In a wind, ice and heat outage above cb_202 the generated tie at bus2017 picks
    # up the 37 loads below cb_202, about 280 kW, twice that since a crew closes it, in two manual steps, with the default
    # 1,000 kW to spare, and nothing with 100 kW, and so does the user's tie at bus2026.
    fault = model.Outage('s', 'line.l_2003_2004', 300, 'wind_ice_heat', 1.0, 'test')
    beyond = feeder.loadsBelowElement('line.cb_202')
    assert all(zones.status(fault, manual.state(feeder)).minutes[l] == 120 for l in beyond) and all(model.ZoneExtent(feeder, 60.0, tieSpareKw=100).status(fault, manual.state(feeder)).minutes[l] == 300 for l in beyond)
    assert all(model.ZoneExtent(feeder, 60.0, tieSpareKw=100).status(fault, candidates['Feeder 2 to 3 tie'].state(feeder)).minutes[l] == 300 for l in beyond)
    assert all(zones.status(fault, candidates['Feeder 2 to 3 tie'].state(feeder)).minutes[l] == 120 for l in beyond)
    # Two ties drawing on one feeder in one outage. With a new switch on l_2013_2014, a fault on l_2013_2019 cuts off the
    # branch below that switch, which the generated tie at bus2017 picks up, and the branch below cb_203, which the user's
    # tie at bus2026 picks up, both from bus3001 on feeder cb_301. Each passes its capacity test alone, and the outage's
    # status names the feeder and the two ties with their loads at twice their peak kW, since both restorations wait for a
    # crew. The run
    # warns once for the feeder. One tie alone draws on no feeder twice, and the existing circuit has no tie.
    newSwitch = model.ProtectiveDevice('w', 'switch', 'line.l_2013_2014', **model._priced(costTable)('switch'), feeder=feeder)
    twoTies = model.UpgradeSet('Two ties', candidates['Feeder 2 to 3 tie'].upgrades + manual.upgrades + [newSwitch])
    split = model.Outage('two', 'line.l_2013_2019', 300, 'equipment', 1.0, 'test')
    lent = 2 * sum(feeder.loads[l]['peak_kw'] for l in feeder.loadsBelowElement('line.l_2013_2014') + feeder.loadsBelowElement('line.cb_203'))
    status = zones.status(split, twoTies.state(feeder))
    assert set(status.lends) == {'line.cb_301'} and status.lends['line.cb_301'][1] == ('tie_bus2017_bus3001', 'tie_bus2026_bus3001') and abs(status.lends['line.cb_301'][0] - lent) < 1e-6, status.lends
    assert all(status.minutes[l] == 120 for l in feeder.loadsBelowElement('line.l_2013_2014') + feeder.loadsBelowElement('line.cb_203'))
    assert zones.status(split, model.UpgradeSet('', candidates['Feeder 2 to 3 tie'].upgrades + [newSwitch]).state(feeder)).lends == {}
    lendEvaluator = model.Evaluator(feeder, customers, [split], zones, model.buildCosts(model.readInputs(model.defaultInputs()), customers, feeder), 0.07, 20)
    lending = lendEvaluator.evaluate(twoTies, details=True)
    assert [(outageId, head, ties) for outageId, head, _, ties in lending.lends] == [('two', 'line.cb_301', ('tie_bus2017_bus3001', 'tie_bus2026_bus3001'))] and model.lendingWarnings(feeder, lendEvaluator.existingResult(), True) == []
    assert model.lendingWarnings(feeder, lending) == [f'On the upgraded circuit, the restoration of 1 outage draws on feeder cb_301 through two or more ties, up to {lent:,.0f} kW in outage two through '
        'tie_bus2017_bus3001 and tie_bus2026_bus3001, each tie\'s load counted as the tie capacity test counts it (2 times when its restoration comes more than 30 minutes after the '
        'outage starts). The spare capacity is tested for each tie alone, so check that feeder cb_301 can lend that much at once.']
    # A new switch and a new tie together (switchTieOptions, step 10). Every site where the default model upgrade switch options put a new
    # switch, a three-phase branch head or a customer-split point (Topology.switchSites), is also offered with the tie rule A
    # would place below it (Feeder.sectionTie), with every mix of remote control over the tie switch, the new switch and the
    # isolating switches the tie's restorations use. With the tests' protection and the tests' user tie there are 50 such
    # sites. Six hold a device (the breakers at the three feeder heads, cb_204 and the fuses at l_2044_2053 and l_3082_3092),
    # and the ties below l_2013_2019 and l_2019_2021, from bus2019 and bus2021 to bus3001, would be parallel to the user tie,
    # so 42 sites get a pair, each with at least the 4 mixes of its new switch and its tie switch.
    L = feeder.label
    pairs = {o.name: o for o in model.switchTieOptions(feeder, zones, outages, installed.upgrades, costTable)}
    sites = feeder.topology(installed.state(feeder).devices).switchSites()
    paired = {o.upgrades[0].component for o in pairs.values()}
    assert len(sites) == 50 and len(paired) == 42 and all(len([o for o in pairs.values() if o.upgrades[0].component == e]) >= 4 for e in paired)
    assert sorted(L(e) for e in sites if e not in paired) == ['cb_101', 'cb_201', 'cb_204', 'cb_301', 'l_2013_2019', 'l_2019_2021', 'l_2044_2053', 'l_3082_3092']
    assert [feeder.sectionTie(f'line.{e}')[0] for e in ('l_2013_2019', 'l_2019_2021')] == [('bus2019', 'bus3001'), ('bus2021', 'bus3001')] and all(model.parallelTies(feeder, (f'bus{n}', 'bus3001'), ('bus2026', 'bus3001')) for n in (2019, 2021))
    # On feeder cb_101, which has no switch partway along it, the pair at the three-phase branch head l_1009_1011 has rule A's tie
    # from the section below it, bus1011 to bus2001 on feeder cb_201, 2,063 ft on the map and so 2,681 ft long. It costs the
    # switch row's $8,000 and the tie row's $50 a foot plus $8,000, $150,050, by crew, and with the remote control of the tie
    # switch and of the new switch $224,050. A new switch and a tie's switch make 4 mixes, since its restorations work no other
    # switch, and the mixes hold the same switch and the same tie.
    pairName = 'Default model upgrade: switch at l_1009_1011 and tie bus1011 to bus2001'
    manualPair, bothRemote = pairs[pairName], pairs[f'{pairName} with remote control of the tie switch and the switch at l_1009_1011']
    assert {o.name for o in pairs.values() if o.upgrades[0].component == 'line.l_1009_1011'} == {pairName, bothRemote.name, f'{pairName} with remote control of the tie switch',
        f'{pairName} with remote control of the switch at l_1009_1011'}
    switch, pairTie = manualPair.upgrades
    assert isinstance(switch, model.ProtectiveDevice) and (switch.kind, switch.component) == ('switch', 'line.l_1009_1011') and isinstance(pairTie, model.TieSwitch) and pairTie.pairedSwitch == 'line.l_1009_1011'
    assert pairTie.vertices == ('bus1011', 'bus2001') and pairTie.lengthFt == 2681 == round(model.TIE_LENGTH_FACTOR * feeder.sectionTie('line.l_1009_1011')[1]) and manualPair.upfront() == 8000 + 50 * 2681 + 8000 == 150050
    assert [type(m).__name__ for m in bothRemote.upgrades] == ['ProtectiveDevice', 'TieSwitch', 'TieRemoteControl', 'Automation'] and bothRemote.upgrades[3].component == 'line.l_1009_1011'
    assert bothRemote.upfront() == 150050 + 2 * 37000 and manualPair.tieKeys() == bothRemote.tieKeys() and manualPair.devices() == bothRemote.devices() == {'line.l_1009_1011': 'switch'}
    # The check after the search (remoteControlCheck) passes the mix and stops a portfolio holding the new switch's remote
    # control without the switch, or the mix's remote control twice.
    model.remoteControlCheck(feeder, bothRemote.upgrades)
    _raises('The circuit upgrades hold remote control with no priced device at l_1009_1011, which is a fault of the model.', model.remoteControlCheck, feeder, bothRemote.upgrades[1:])
    _raises('remote control priced twice at l_1009_1011 and the tie switch from bus1011 to bus2001, which', model.remoteControlCheck, feeder, bothRemote.upgrades + bothRemote.upgrades[2:])
    # The pair's tie line is the same upgrade as the tie alone, whatever switch it came with.
    assert pairTie.key() == model.TieSwitch('', 'tie', None, **model.tiePrice(model._priced(costTable), 2681), feeder=feeder, buses=('bus1011', 'bus2001'), lengthFt=2681).key() and manualPair.origin == bothRemote.origin == 'default model upgrade'
    assert model.upgradeType(manualPair) == 'Switch + Tie' and model.upgradeType(bothRemote) == 'Switch + Tie + Remote control at a switch' and model.optionSize(manualPair) == (None, '')
    # The pie's types. A switch alone is a type of its own beside a switch bought with a tie, every part named by the row that
    # prices it, and the page's words cover every row of the costs file.
    assert set(model.COST_ROW_WORDS) == set(model.COST_KINDS) and model.upfrontBreakdown([manualPair, model.UpgradeSet('s', [manualPair.upgrades[0]], origin='default model upgrade')])[1]['upgrade'] == 'Switch'
    assert manualPair.description == ('new switch at l_1009_1011 (three-phase branch head) with new tie bus1011 to bus2001 from the switch section below it, between feeders cb_101 and cb_201, 2,681 ft '
        'long (1.3 times the 2,063 ft between them on the map), operated by a crew')
    assert bothRemote.description.endswith(', with remote control of the tie switch and the switch at l_1009_1011')
    # The placement-rule sentences, the switch's places, the tie and a sentence for the mix.
    tieClause = 'with a tie from the switch section below it to the closest backbone bus of another feeder.'
    assert manualPair.rule == f'A switch at the head of a three-phase branch, {tieClause} A crew operates the tie and the switches it needs to restore customers.'
    assert bothRemote.rule == (f'A switch at the head of a three-phase branch, {tieClause} Remote control goes on the tie switch and the switch at l_1009_1011, and a crew operates any other '
        'switch the tie needs to restore customers.')
    assert pairs['Default model upgrade: switch at l_1009_1010 and tie bus1010 to bus2001'].rule.startswith('A switch at the head of a three-phase branch and on the backbone where it splits the zone\'s customers in half or into thirds, ' + tieClause)
    # A wind, ice and heat outage on l_1009_1010, which the fuse at l_1008_1009 clears, cuts off the 7 loads below l_1009_1011. Only the
    # pair brings them back, the new switch cutting them off from the faulted section and the tie feeding them from feeder
    # cb_201, in two steps of 60 minutes by crew or two of 2 minutes with remote control. The switch alone has no tie to feed
    # them, and the tie alone has its end bus1011 in the faulted section.
    fault = model.Outage('w', 'line.l_1009_1010', 300, 'wind_ice_heat', 1.0, 'test')
    cut = feeder.loadsBelowElement('line.l_1009_1011')
    minutes = lambda portfolio: {zones.status(fault, portfolio.state(feeder)).minutes[l] for l in cut}
    switchAlone, tieAlone = model.UpgradeSet('Switch alone', [switch]), model.UpgradeSet('Tie alone', [pairTie])
    assert len(cut) == 7 and minutes(model.UpgradeSet('Nothing')) == minutes(switchAlone) == minutes(tieAlone) == {300} and minutes(manualPair) == {120} and minutes(bothRemote) == {4}
    assert minutes(pairs[f'{pairName} with remote control of the tie switch']) == minutes(pairs[f'{pairName} with remote control of the switch at l_1009_1011']) == {62}
    # So the search buys the pair, here at a floor near 0, since the 7 loads, six homes and a business, are worth little.
    # The pair with both switches remote controlled goes in first, the one by crew is then tried as a swap for it and saves
    # less for less, and the switch alone and the tie alone, which hold its switch and its tie, are never swapped for it.
    pairEvaluator = model.Evaluator(feeder, customers, [fault], zones, model.buildCosts(model.readInputs(model.defaultInputs()), customers, feeder), 0.07, 20)
    pairSearch = model.GreedySearch(floor=0.001)
    steps = model.search(pairSearch, pairEvaluator, [switchAlone, tieAlone, manualPair, bothRemote])[1]
    assert [(s['added'], s['replaced']) for s in steps] == [(bothRemote.name, '')]
    assert [(row['option'], row['verdict']) for row in pairSearch.log if row['step'] == 1] == [('Switch alone', 'tried, not the best'), ('Tie alone', 'tried, not the best'),
        (manualPair.name, 'tried, not the best'), (bothRemote.name, 'accepted')]
    assert [(row['option'], row['replaced'], row['verdict']) for row in pairSearch.log if row['step'] == 2] == [('Switch alone', '', 'skipped: device conflict'), ('Tie alone', '', 'skipped: tie rule'),
        (manualPair.name, bothRemote.name, 'best but below the floor'), (bothRemote.name, '', 'skipped: already chosen')]
    # A recloser may take the place of a switch the search picked with remote control or with a tie (GreedySearch.reclosersFor),
    # the swap menu's recloser at the site, the tie and the other remote control staying. For the pair at l_1009_1011 with both
    # switches remote controlled it gives a recloser that keeps the switch's remote control, charged the $40,000 recloser less
    # the $8,000 switch, and one without it, both other forms of the pick (variant). A remote-controlled switch with no tie
    # gives the recloser keeping its remote control, and a switch alone gives none, since it swaps for the recloser directly.
    recloserThere = model.UpgradeSet('Default model upgrade: recloser at l_1009_1011', [model.ProtectiveDevice('Default model upgrade: recloser at l_1009_1011', 'recloser', 'line.l_1009_1011',
        **model.devicePrice(feeder, model._priced(costTable), 'recloser', 'line.l_1009_1011'), feeder=feeder, description='new recloser at l_1009_1011, three-phase branch head')], origin='default model upgrade',
        rule=model.placementRule('recloser', ['branchHead']))
    swapper = model.GreedySearch()
    swapper.feeder, swapper.chosen = feeder, [installed, bothRemote]
    forms = {o.name: o for o in swapper.reclosersFor([bothRemote], [recloserThere])}
    keeps = forms['Default model upgrade: recloser at l_1009_1011 and tie bus1011 to bus2001 with remote control of the tie switch and the recloser at l_1009_1011']
    loses = forms['Default model upgrade: recloser at l_1009_1011 and tie bus1011 to bus2001 with remote control of the tie switch']
    assert len(forms) == 2 and all(model.GreedySearch.variant(o, bothRemote) for o in forms.values()) and keeps.devices() == loses.devices() == {'line.l_1009_1011': 'recloser'}
    assert keeps.upfront() - bothRemote.upfront() == 40000 - 8000 and keeps.upfront() - loses.upfront() == 37000 and keeps.tieKeys() == bothRemote.tieKeys()
    assert keeps.rule == ('A recloser at the head of a three-phase branch, with a tie from the switch section below it to the closest backbone bus of another feeder. It takes the place of a '
        'switch the search picked there. Remote control goes on the tie switch and the recloser at l_1009_1011, and a crew operates any other switch the tie needs to restore customers.')
    withRemote = model.UpgradeSet('Default model upgrade: automation at l_1009_1011', model.remoteControlParts(feeder, feeder.devices, 'line.l_1009_1011', 'a', model._priced(costTable), 2.0, 'remote control')
        + [model.ProtectiveDevice('a', 'switch', 'line.l_1009_1011', **model._priced(costTable)('switch'), feeder=feeder)], origin='default model upgrade')
    swapper.chosen = [withRemote]
    assert [o.name for o in swapper.reclosersFor([withRemote], [recloserThere])] == ['Default model upgrade: recloser at l_1009_1011 with remote control'] and swapper.reclosersFor([switchAlone], [recloserThere]) == []
    # Once a pair is bought, switchTieOptions offers nothing at its site and leaves out the pairs whose ties are parallel to its
    # tie (those of l_1009_1010, l_1011_1012 and l_1012_1013, whose ends lie within 100 ft of bus1011 and at bus2001), and
    # rule A offers its tie alone in no mix. Its other mixes come from the pick itself (pickVariants), swaps for it. Rule B
    # then ties feeder cb_101's new deepest section to the other two feeders.
    afterPair = {o.name for o in model.switchTieOptions(feeder, zones, outages, installed.upgrades + manualPair.upgrades, costTable)}
    assert not any('l_1009_1011' in o or 'bus1011' in o for o in afterPair) and not any(n in o for o in afterPair for n in ('l_1009_1010', 'l_1011_1012', 'l_1012_1013')) and afterPair
    assert {o.name for o in model.pickVariants(feeder, zones, outages, [installed, manualPair], costTable)} == {bothRemote.name, f'{pairName} with remote control of the tie switch',
        f'{pairName} with remote control of the switch at l_1009_1011'}
    assert all(model.parallelTies(feeder, feeder.sectionTie(f'line.{e}')[0], ('bus1011', 'bus2001')) for e in ('l_1009_1010', 'l_1011_1012', 'l_1012_1013'))
    tiesAfter = {o.name for o in model.tieOptions(feeder, zones, outages, installed.upgrades + manualPair.upgrades, costTable)}
    assert not any('bus1011 to bus2001' in o for o in tiesAfter) and {'Default model upgrade: tie bus1011 to bus2026', 'Default model upgrade: tie bus1011 to bus3076'} <= tiesAfter


def _testBackup(feeder, withDer, customers, candidates, zones, costs):
    ''' Backup power: the fuel curve and survival by hand, a load's own generator carrying it through an outage after its
	10-second takeover (a momentary interruption, priced as one), its fuel in its yearly cost and kept per system, the
	load's own failure, two generators and one too small, generation already in the circuit (read, not used), and the
	survival sweep. '''
    # The fuel curve: 0.066 gal/kWh plus an idle burn per rated kW that falls with size (log-interpolated, clamped).
    assert abs(model.fuelGallonsPerHour(20.0, 10.0) - 0.935) < 1e-9 and abs(model.fuelGallonsPerHour(100.0, 100.0) - 7.45) < 1e-9 and model.fuelGallonsPerHour(100.0, 0.0) == 0 and model.fuelGallonsPerHour(0.0, 5.0) == 0
    assert model.idleBurnPerRatedKw(5.0) == 0.01375 and model.idleBurnPerRatedKw(1000.0) == 0.00405 and model.idleBurnPerRatedKw(5000.0) == 0.00405 and abs(model.idleBurnPerRatedKw(250.0) - 0.00625) < 1e-4
    assert model.idleBurnPerRatedKw(20.0) > model.idleBurnPerRatedKw(100.0) > model.idleBurnPerRatedKw(500.0) > model.idleBurnPerRatedKw(1000.0)
    # Survival: a 20 kW generator at 10 kW burns 0.935 gal/h, so 9.35 gal last the ten-hour profile; 8 gal run dry in the
    # 35th quarter-hour (all 8 burned); a load above the rating stops it at once; no load burns nothing.
    (hours, gallons), (shortHours, shortGallons) = model.survival([10.0] * 40, 4, 20.0, 9.35), model.survival([10.0] * 4 + [30.0] * 4, 4, 20.0, 100.0)
    assert hours == 10.0 and abs(gallons - 9.35) < 1e-9 and shortHours == 1.0 and abs(shortGallons - 0.935) < 1e-9
    assert model.survival([10.0] * 40, 4, 20.0, 8.0) == (8.5, 8.0) and model.survival([30.0] * 8, 4, 20.0, 100.0) == (0.0, 0.0) and model.survival([0.0] * 8, 4, 20.0, 1.0) == (2.0, 0.0)
    civic = candidates['Civic generator']
    trunk = model.Outage('m', 'line.l_3030_3035', 240, 'vegetation', 1.0, 'test')
    # The generator carries its load through the trunk fault (the load's peak is within its rating) after its takeover: the
    # load is out for GENERATOR_TAKEOVER_MINUTES, a momentary interruption priced at the damage function's 5-minute price,
    # and the generator burns fuel. evaluate() needs no existingResult() call first.
    sure = model.Evaluator(feeder, customers, [trunk], zones, costs, 0.07, 20)
    system = civic.state(feeder).backups[0]
    served = sorted(sure.servedLoads(system))
    assert served == ['load_3132'] and system.fuelGal == 100 and feeder.loads['load_3132']['peak_kw'] <= system.genKw == math.ceil(feeder.loads['load_3132']['peak_kw'])
    result = sure.evaluate(civic, details=True)
    base = sure.existingResult()
    assert result.interruptions.loc[result.interruptions['load'] == 'load_3132', 'minutes'].tolist() == [model.GENERATOR_TAKEOVER_MINUTES] and model.GENERATOR_TAKEOVER_MINUTES == 10 / 60
    assert result.outageRows.at['m', 'momentary_customers'] == 1 and abs(result.outageRows.at['m', 'customers'] - (base.outageRows.at['m', 'customers'] - 1)) < 1e-9 and base.outageRows.at['m', 'momentary_customers'] == 0
    blink = costs.customer.dollars('load_3132', model.GENERATOR_TAKEOVER_MINUTES, trunk)
    assert blink == costs.customer.dollars('load_3132', 5, trunk) > 0 and abs(base.totals['customer_cost'] - result.totals['customer_cost'] - (costs.customer.dollars('load_3132', 240, trunk) - blink)) < 1e-6
    # The loads with a generator are the tests' four civic loads, and the generator's load keeps only its takeover.
    assert abs(result.totals['customer_hours_of_loads_with_generators'] - (12 + model.GENERATOR_TAKEOVER_MINUTES / 60)) < 1e-9 and base.totals['customer_hours_of_loads_with_generators'] == 16
    assert result.outageRows.at['m', 'minutes_of_loads_with_generators'] == {'load_3132': 0.17, 'load_3134': 240.0, 'load_3135': 240.0, 'load_3137': 240.0} and base.outageRows.at['m', 'minutes_of_loads_with_generators'] == {f'load_{n}': 240.0 for n in (3132, 3134, 3135, 3137)}
    assert result.totals['fuel_gallons'] > 0 and abs(result.totals['fuel_cost'] - result.totals['fuel_gallons'] * costs.fuelPrice) < 1e-9 and base.totals['fuel_cost'] == 0
    assert result.fuelBySystem == {system.key: result.totals['fuel_gallons']} and system.key == ('Civic generator', 'load_3132')
    # Past MAX_OUTCOMES combinations of the backup systems' outcomes each system is taken at its expected cover, and the Result
    # counts the cases that were (capped_cases): none here; under a cap of 0 the one case with the generator, whose single
    # outcome is its own expected cover, so nothing else changes.
    capped = model.Evaluator(feeder, customers, [trunk], zones, costs, 0.07, 20)
    capped.MAX_OUTCOMES = 0
    cappedResult = capped.evaluate(civic)
    assert result.totals['capped_cases'] == 0 and capped.existingResult().totals['capped_cases'] == 0 and cappedResult.totals['capped_cases'] == 1
    assert abs(cappedResult.totals['customer_cost'] - result.totals['customer_cost']) < 1e-9 and abs(cappedResult.totals['fuel_gallons'] - result.totals['fuel_gallons']) < 1e-9
    # The fuel is in the backup option's yearly cost, like maintenance, and not in the cost of outages it avoids:
    # the avoided customers' cost is the existing circuit's customers' cost less its own, the utility's avoided cost the same for the
    # utility (nothing about fuel), the ratio is that avoided cost over the yearly cost with the fuel in it, and the payback
    # counts the fuel against the yearly saving.
    t, b = result.totals, base.totals
    assert abs(t['annual_cost'] - civic.annualCost(0.07) - t['fuel_cost']) < 1e-9 and t['fuel_cost'] > 0 and b['annual_cost'] == 0
    assert abs(t['avoided_cost'] - (b['customer_cost'] - t['customer_cost'])) < 1e-9 and abs(t['avoided_utility_cost'] - (b['utility_cost'] - t['utility_cost'])) < 1e-9
    assert abs(t['benefit_cost_ratio'] - t['avoided_cost'] / t['annual_cost']) < 1e-12 and abs(t['payback_years'] - civic.upfront() / (t['avoided_cost'] - t['fuel_cost'])) < 1e-9
    cover = model.BackupSimulator(feeder).coverage(system, served, 240.0, 12)
    assert [(p, minutes) for p, minutes, _ in cover] == [(1.0, 240.0)] and abs(cover[0][2] - sum(model.fuelGallonsPerHour(system.genKw, kw) / 4 for kw in model.BackupSimulator(feeder).profile(served, 12, 4.0))) < 1e-9
    assert len(model.BackupSimulator(feeder).coverage(system, served, 240.0)) >= 1 and abs(sum(p for p, _, _ in model.BackupSimulator(feeder).coverage(system, served, 240.0)) - 1) < 1e-9
    # An outage whose length is not a multiple of 0.01 min, as 155.0333 min, is covered whole,
    # not to 155.03 min: the load keeps its takeover and no 0.003-minute sliver at the end. A partial cover is rounded to
    # 0.01 min.
    odd = model.BackupSimulator(feeder).coverage(system, served, 155.0333, 12)
    assert [(p, minutes) for p, minutes, _ in odd] == [(1.0, 155.0333)], odd
    oddTrunk = model.Outage('odd', 'line.l_3030_3035', 155.0333, 'vegetation', 1.0, 'test')
    oddEvaluator = model.Evaluator(feeder, customers, [oddTrunk], zones, costs, 0.07, 20)
    oddResult = oddEvaluator.evaluate(civic, details=True)
    assert oddResult.outageRows.at['odd', 'momentary_customers'] == 1 and abs(oddResult.totals['maifi'] - 1 / customers.total) < 1e-12 and oddEvaluator.existingResult().totals['maifi'] == 0
    assert oddResult.interruptions.loc[oddResult.interruptions['load'] == 'load_3132', 'minutes'].tolist() == [model.GENERATOR_TAKEOVER_MINUTES] and len(oddResult.interruptions) == len(oddEvaluator.existingResult().interruptions)
    assert [(p, minutes) for p, minutes, _ in model.BackupSimulator(feeder).coverage(model.BackupSystem('k', 'k', 'load_3132'), served, 155.0333, 12)] == [(1.0, 0.0)]
    # A generator does not carry its load through the load's own failure (its service drop or meter).
    own = model.Outage('own', 'load_3132', 240, 'equipment', 1.0, 'test')
    ownEvaluator = model.Evaluator(feeder, customers, [own], zones, costs, 0.07, 20)
    assert ownEvaluator.evaluate(civic).totals['customer_minutes'] == ownEvaluator.existingResult().totals['customer_minutes'] > 0
    # Two generators at two loads are two systems; one too small carries nothing, and its load has no takeover.
    sized = {'big': _portfolio('big', model.BackupDER('big', 'generator', 'load_3132', 1000, 0, 20, 0, feeder, 'generator for one load', kw=50, fuelGal=100),
            model.BackupDER('big', 'generator', 'load_3134', 1000, 0, 20, 0, feeder, 'generator for another', kw=50, fuelGal=100)),
        'small': _portfolio('small', model.BackupDER('small', 'generator', 'load_3132', 1000, 0, 20, 0, feeder, 'a small generator', kw=0.01, fuelGal=100))}
    assert len(sized['big'].state(feeder).backups) == 2 and sized['big'].state(feeder).backups[0].load == 'load_3132'
    assert sure.evaluate(sized['big'], details=True).outageRows.at['m', 'minutes_of_loads_with_generators'] == {'load_3132': 0.17, 'load_3134': 0.17, 'load_3135': 240.0, 'load_3137': 240.0}
    small = sure.evaluate(sized['small'], details=True)
    assert small.totals['customer_hours_of_loads_with_generators'] == 16 and small.outageRows.at['m', 'momentary_customers'] == 0
    sweep = sure.backup.sweep(sized['small'].state(feeder).backups[0], ['load_3132'])
    assert 'Cannot carry the peak of its load' in sweep['notes'] and sweep['survival_hours_max'] == 0 and sweep['survival_probability'][0] == 0
    sweep = sure.backup.sweep(system, served)
    assert sweep['loads'] == 1 and sweep['load'] == 'load_3132' and sweep['survival_hours_min'] == model.SURVIVAL_HORIZON_HOURS and sweep['survival_probability'][-1] == 1 and not sweep['notes']
    assert abs(sweep['peak_kw'] - feeder.loads['load_3132']['peak_kw']) < 0.01 and abs(sweep['fuel_hours_at_average_load'] - 100 / model.fuelGallonsPerHour(system.genKw, sweep['average_kw'])) < 0.06
    # Equipment already in the circuit is read (the run warns about it) but never joins a generator.
    joined = _portfolio('own', model.BackupDER('own', 'generator', 'load_3134', 1000, 0, 20, 0, withDer, 'a generator for a load', kw=10, fuelGal=50))
    system = joined.state(withDer).backups[0]
    assert sorted(d['type'] for d in withDer.der) == ['battery', 'generator', 'solar']
    assert system.genKw == 10 and system.fuelGal == 50 and joined.upfront() == 10000 and not joined.upgrades[0].notes


def _testEvaluator(feeder, customers, history, candidates, zones, costs, beyond, remoteTie):
    ''' The user stories, indices, cost tables and economics by hand, outages whose times overlap, a momentary one among them
	blinking the loads a tie restored (remoteTie, the tests' tie remote controlled), the incremental evaluation against a
	full one, the cache and the search (with a swap and its log). '''
    trunk = model.Outage('t', 'line.l_3030_3035', 240, 'vegetation', 1.0, 'test')
    # User story A (vegetation clearance): trimming the spans prevents the Trimming Effectiveness's share, 0.25, of the
    # tree-caused outage, which keeps 0.75 of its weight. With a share of 1 the trim stops it outright.
    trim = candidates['Trim feeder 3 branch']
    evaluator = model.Evaluator(feeder, customers, [trunk], zones, costs, 0.07, 20)
    b, r = evaluator.existingResult().totals, evaluator.evaluate(trim).totals
    assert b['customer_minutes'] > 0 and abs(r['customer_minutes'] - 0.75 * b['customer_minutes']) < 1e-6, (b['customer_minutes'], r['customer_minutes'])
    full = model.Evaluator(feeder, customers, [trunk], zones, costs, 0.07, 20, effectiveness={**model.effectivenessShares(), 'vegetation': {'vegetation': 1.0}})
    assert full.evaluate(trim).totals['customer_minutes'] == 0 and full.existingResult().totals['customer_minutes'] == b['customer_minutes']
    # The log's line on the trimmed outage says that it happens 75% as often, and the map's Upgraded circuit tab gives each
    # load its weighted time, its time when the outage happens times 0.75, with the words of how it comes back. Its coloring
    # file has the four all outages views and then the outage's, which holds each load's time out in words, each bus the
    # highest of its loads', and the failed line. A load the outage leaves on has no row.
    trimmedResult = evaluator.evaluate(trim, details=True)
    assert model.frequencyNote(trunk, evaluator.existingResult(), trimmedResult) == 'On the upgraded circuit outage t happens 75% as often as before.'
    assert model.frequencyNote(trunk, evaluator.existingResult(), None) is None and model.frequencyNote(trunk, evaluator.existingResult(), evaluator.existingResult()) is None
    ratio = model.frequencyRatio(trunk, evaluator.existingResult(), trimmedResult)
    assert abs(ratio - 0.75) < 1e-12 and model.frequencyRatio(trunk, evaluator.existingResult(), evaluator.existingResult()) == 1.0
    # The outage's total under the restoration times map (outageTotal). The Existing circuit tab reads its customer-minutes
    # with (actual). The trim makes it happen 75% as often, so the Upgraded circuit tab's total is weighted by that and reads
    # (weighted), though the outage goes one way there. A run that proposes nothing reads the existing circuit on that tab,
    # the same total with (actual).
    trunkMinutes = evaluator.existingResult().outageRows.at['t', 'customer_minutes']
    assert trunkMinutes > 0 and model.outageTotal(trunk, evaluator.existingResult(), evaluator.existingResult(), False, 5.0) == f'{model.hoursWords(trunkMinutes)} (actual)'
    assert model.outageTotal(trunk, evaluator.existingResult(), trimmedResult, True, 5.0) == f'{model.hoursWords(trimmedResult.outageRows.at["t", "customer_minutes"] * ratio)} (weighted)'
    assert not model.goesMoreThanOneWay(trunk, trimmedResult, 5.0) and not model.goesMoreThanOneWay(trunk, evaluator.existingResult(), 5.0)
    assert model.outageTotal(trunk, evaluator.existingResult(), evaluator.existingResult(), True, 5.0) == f'{model.hoursWords(trunkMinutes)} (actual)'
    # How a tab's total comes about (outageCalculation), one line on the existing circuit, whose sum is the tab's total, and a
    # line more where the outage happens less often.
    onExisting, onUpgraded = (model.outageCalculation(trunk, evaluator.existingResult(), result, 5.0) for result in (evaluator.existingResult(), trimmedResult))
    assert len(onExisting) == 1 and re.fullmatch(r'\d+ customers? x \d+\.\d\d h( \+ \d+ customers? x \d+\.\d\d h)* = ' + re.escape(model.hoursWords(trunkMinutes)), onExisting[0]), onExisting
    assert len(onUpgraded) == 2 and onUpgraded[1] == f'x 75% as often as on the existing circuit = {model.hoursWords(trimmedResult.outageRows.at["t", "customer_minutes"] * ratio)}', onUpgraded
    assert [model.hoursWords(m) for m in (0, 6, 650, 39922, 400000)] == ['0.0 h', '0.1 h', '10.8 h', '665.4 h', '6,666.7 h'] and model.hoursWords(295.72, 2) == '4.93 h'
    # A total under half a second on the Upgraded circuit tab reads (actual) whatever made it so. A 2-minute tree outage of the same
    # span happens 75% as often under the trim and leaves momentary interruptions alone, and with a Trimming Effectiveness of
    # 1 - 1e-7 the outage of trunk happens a ten-millionth as often, which weights its total under half a second.
    brief = model.Outage('b', 'line.l_3030_3035', 2, 'vegetation', 1.0, 'test')
    briefEvaluator = model.Evaluator(feeder, customers, [brief], zones, costs, 0.07, 20)
    briefResult = briefEvaluator.evaluate(trim, details=True)
    assert abs(model.frequencyRatio(brief, briefEvaluator.existingResult(), briefResult) - 0.75) < 1e-12 and briefResult.outageRows.at['b', 'customer_minutes'] == 0 < briefResult.outageRows.at['b', 'momentary_customers']
    assert model.outageTotal(brief, briefEvaluator.existingResult(), briefResult, True, 5.0) == '0.0 h (actual)' and model.outageCalculation(brief, briefEvaluator.existingResult(), briefResult, 5.0) == ['No customer has a sustained interruption.']
    rare = model.Evaluator(feeder, customers, [trunk], zones, costs, 0.07, 20, effectiveness={**model.effectivenessShares(), 'vegetation': {'vegetation': 1 - 1e-7}})
    rareResult = rare.evaluate(trim, details=True)
    rareMinutes = rareResult.outageRows.at['t', 'customer_minutes'] * model.frequencyRatio(trunk, rare.existingResult(), rareResult)
    assert 0 < rareMinutes < 0.5 / 60 and 0 < model.frequencyRatio(trunk, rare.existingResult(), rareResult) < 1e-6 and model.outageTotal(trunk, rare.existingResult(), rareResult, True, 5.0) == '0.0 h (actual)'
    trimmed, specials = model.restorationColoring(feeder, customers, [trunk], trimmedResult, evaluator.existingResult(), True, 5.0, {})
    trimmed = trimmed.set_index('name')
    assert specials == {}
    assert list(trimmed.columns) == ['SAIDI (minutes out a year)', 'SAIFI (interruptions a year)', 'CAIDI (minutes per interruption)', 'MAIFI_E (momentary events a year)',
        'Outage t (time out)'] == [column for _, column, _ in model.RESTORATION_INDICES.values()] + [model.restorationColumn(trunk)]
    outageT = trimmed['Outage t (time out)']
    expected = {feeder.label(load): model.restorationWords(m * ratio, trimmedResult.ends['t'][load], 5.0)[0] for load, m in trimmedResult.extent['t'].items() if m > 0}
    assert outageT['l_3030_3035'] == model.FAILED_COMPONENT and {name: outageT[name] for name in expected} == expected and len(trimmed) < len(feeder.loads) + len(feeder.loadsAtVertex)
    assert 'Out 3.0 h, until repair' in set(outageT) and set(outageT) - {''} <= {model.FAILED_COMPONENT, 'Out 3.0 h, until repair', 'Out 45 min, until switched on', 'Out 47 min, until switched on',
        '5 min or less'}, set(outageT)
    # The trim credited on the outage gives its failed span its color on the Upgraded circuit tab, red and the trim's green,
    # under "Failed component with vegetation trimming", as the default run's outage 1. Two credited upgrades on the span
    # name both in the order of the equipment map's legend whatever order they are credited in, trimming before hardening,
    # red then green then brown. Every other cell stays as it was, and the Existing circuit tab, which no credit reaches,
    # keeps the span red.
    trimItems = model.equipmentItems(feeder, trim.upgrades)
    assert [(kind, [name for name, _ in lines]) for kind, lines, _ in trimItems] == [('vegetation', [feeder.label(span) for span in trim.upgrades[0].components])] and 'line.l_3030_3035' in trim.upgrades[0].componentSet
    credited, creditedSpecials = model.restorationColoring(feeder, customers, [trunk], trimmedResult, evaluator.existingResult(), True, 5.0, {'t': trimItems})
    credited = credited.set_index('name')['Outage t (time out)']
    assert credited['l_3030_3035'] == 'Failed component with vegetation trimming' and credited.drop('l_3030_3035').equals(outageT.drop('l_3030_3035'))
    assert creditedSpecials == {'Failed component with vegetation trimming': {'failed': True, 'colors': ['#11da8d']}} and model.EQUIPMENT_COLORS['vegetation'] == '#11da8d'
    hardening = model.LineWork('Harden the span', 'harden', ['line.l_3030_3035'], 0, 0, 40, 0, feeder)
    twoKinds, twoSpecials = model.restorationColoring(feeder, customers, [trunk], trimmedResult, evaluator.existingResult(), True, 5.0, {'t': model.equipmentItems(feeder, [hardening]) + trimItems})
    assert twoKinds.set_index('name').at['l_3030_3035', 'Outage t (time out)'] == 'Failed component with vegetation trimming and hardening'
    assert twoSpecials == {'Failed component with vegetation trimming and hardening': {'failed': True, 'colors': ['#11da8d', '#9d442c']}}
    # The same outage on the Existing circuit tab has each load's actual time in the same words, 240 min until the repair
    # reading 4.0 h. A load keeps its words on both tabs and its time is 0.75 as long on the Upgraded circuit tab.
    actual = model.restorationColoring(feeder, customers, [trunk], evaluator.existingResult(), evaluator.existingResult(), False, 5.0, {})[0].set_index('name')['Outage t (time out)']
    assert 'Out 4.0 h, until repair' in set(actual) and set(actual) - {''} <= {model.FAILED_COMPONENT, 'Out 4.0 h, until repair', 'Out 60 min, until switched on', 'Out 62 min, until switched on',
        '5 min or less'}, set(actual)
    assert all(actual[name].split(', ')[-1] == outageT[name].split(', ')[-1] for name in expected) and evaluator.existingResult().ends['t'].keys() == trimmedResult.ends['t'].keys()
    assert [model.restorationWords(m, {'repair': 1.0}, 5.0) for m in (240.0, 180.0)] == [('Out 4.0 h, until repair', (240.0, 2, 0.0)), ('Out 3.0 h, until repair', (180.0, 2, 0.0))]
    busLoads = collections.defaultdict(list)
    for vertex, loads in feeder.loadsAtVertex.items():
        busLoads[vertex.split('#')[0]] += [model.restorationWords(trimmedResult.extent['t'][load] * ratio, trimmedResult.ends['t'][load], 5.0) for load in loads if trimmedResult.extent['t'].get(load, 0) > 0]
    assert all(outageT.get(bus, '') == (max(own, key=lambda w: w[1])[0] if own else '') for bus, own in busLoads.items())
    # The words of a time out come from how the load comes back and never from its time. The Momentary Threshold by the rule
    # and then "or less", until the repair, until switched on, the time by the rule, and until the repair sorting above until
    # switched on at equal minutes. A load that waits for the repair in one case reads until repair however short its time,
    # and a load switched back on in one case and momentary in the others reads until switched on below the threshold.
    assert model.restorationWords(5.0, {'momentary': 1.0}, 5.0) == ('5 min or less', (5.0, 0, 0.0)) and model.restorationWords(0.2, {'momentary': 1.0}, 0.5) == ('30 s or less', (0.5, 0, 0.0))
    assert model.restorationWords(0.2, {'momentary': 1.0}, 1.0) == ('1 min or less', (1.0, 0, 0.0)) and model.restorationWords(0.2, {'momentary': 1.0}, 2.5) == ('150 s or less', (2.5, 0, 0.0))
    # The threshold reads exactly, where every other time is rounded.
    assert [model.thresholdWords(m) for m in (5.0, 1.0, 0.0, 60.0, 200 / 60, 3.33, 0.5, 59.5)] == ['5 min', '1 min', '0 min', '60 min', '200 s', '199.8 s', '30 s', '3,570 s'] and model.timeWords(200 / 60) == '3 min'
    exact = model.restorationWords(2.0, {'momentary': 1.0}, 200 / 60)
    assert exact[0] == '200 s or less' and model.restorationWords(3.0, {'switched': 1.0}, 200 / 60)[1] < exact[1] < model.restorationWords(4.0, {'switched': 1.0}, 200 / 60)[1]
    assert model.restorationWords(240.0, {'repair': 1.0}, 5.0) == ('Out 4.0 h, until repair', (240.0, 2, 0.0)) and model.restorationWords(59.6, {'switched': 1.0}, 5.0) == ('Out 60 min, until switched on', (60.0, 1, 0.0))
    assert model.restorationWords(0.5, {'switched': 0.1, 'momentary': 0.9}, 5.0) == ('Out 30 s, until switched on', (0.5, 1, 0.0)) and model.restorationWords(1.0, {'repair': 0.2, 'switched': 0.8}, 5.0) == ('Out 60 s, until repair', (1.0, 2, 0.0))
    assert model.restorationWords(60.0, {'repair': 1.0}, 5.0)[1] > model.restorationWords(60.0, {'switched': 1.0}, 5.0)[1] > model.restorationWords(60.0, {'momentary': 1.0}, 60.0)[1]
    thousands = model.restorationWords(39921.75, {'repair': 1.0}, 5.0)
    assert thousands[0] == 'Out 665.4 h, until repair' and abs(thousands[1][0] - 39924) < 1e-6 and model.restorationWords(400000, {'repair': 1.0}, 5.0)[0] == 'Out 6,666.7 h, until repair'
    _raises('with no way its interruption ends', model.restorationWords, 10.0, {}, 5.0)
    _raises('with no way its interruption ends', model.restorationWords, 10.0, {'repair': 0.0}, 5.0)
    # How a load's interruptions end, by case, over an outage of two cases (Evaluator._record). Out until the repair in one
    # case and not out in the other reads until repair. Switched back in one case and out until the repair in the other
    # reads until repair. Momentary in every case, two blinks in one case among them, reads the threshold's row. Switched
    # back in every case reads until switched on. Out for 30 minutes and then from 200 minutes to the repair reads until
    # repair, though its 70 minutes are less than the outage's 240, since its last stretch ends with the outage.
    waits, switchedThenWaits, blinks, switched, twoStretches = sorted(feeder.loads)[:5]
    twoCases = model.GroupOutcome([trunk])
    evaluator._record(twoCases, [(waits, 0.0, 240.0, trunk, 'out'), (switchedThenWaits, 0.0, 60.0, trunk, 'out'), (blinks, 0.0, 2.0, trunk, 'out'), (switched, 0.0, 62.0, trunk, 'out'),
        (twoStretches, 0.0, 30.0, trunk, 'out'), (twoStretches, 200.0, 240.0, trunk, 'out')], 0.8, {}, {'t': 240.0})
    evaluator._record(twoCases, [(switchedThenWaits, 0.0, 240.0, trunk, 'out'), (blinks, 0.0, 3.0, trunk, 'out'), (blinks, 10.0, 13.0, trunk, 'out'), (switched, 0.0, 60.0, trunk, 'out')], 0.2,
        {}, {'t': 240.0})
    assert {load: dict(ends) for load, ends in twoCases.ends['t'].items()} == {waits: {'repair': 0.8}, switchedThenWaits: {'switched': 0.8, 'repair': 0.2}, blinks: {'momentary': 1.0},
        switched: {'switched': 1.0}, twoStretches: {'repair': 0.8}} and not twoCases.fed['t']
    assert [model.restorationWords(twoCases.extent['t'][load], twoCases.ends['t'][load], 5.0)[0] for load in (waits, switchedThenWaits, blinks, switched, twoStretches)] == ['Out 3.2 h, until repair',
        'Out 96 min, until repair', '5 min or less', 'Out 62 min, until switched on', 'Out 56 min, until repair']
    # A load a generator carries, over the same two cases, the takeover's 10 seconds left out of its words. Carried to the
    # repair in one case and to the fuel's end 60 minutes before it in the other reads "then out" and until repair, its time
    # fed and its time out averaged over the cases. Carried until switching in one case and to the repair in the other reads
    # until repair with no time out. Carried to the fuel's end 30 minutes before switching reads "then out" and until
    # switched on. Carried to the repair in one case and in the other out the whole outage, its cover ended before the
    # takeover, reads "then out". A generator's takeover is a momentary interruption, which the indices count, and the time
    # a generator carries a load is no interruption.
    takeover = model.GENERATOR_TAKEOVER_MINUTES
    fedThenOut, fedSwitchedOrRepaired, fedThenOutSwitched, fedOrNot = sorted(feeder.loads)[5:9]
    evaluator._record(twoCases, [(fedThenOut, 0.0, takeover, trunk, 'takeover'), (fedThenOut, takeover, 240.0, trunk, 'fed'), (fedSwitchedOrRepaired, 0.0, takeover, trunk, 'takeover'),
        (fedSwitchedOrRepaired, takeover, 60.0, trunk, 'fed'), (fedThenOutSwitched, 0.0, takeover, trunk, 'takeover'), (fedThenOutSwitched, takeover, 30.0, trunk, 'fed'),
        (fedThenOutSwitched, 30.0, 60.0, trunk, 'ranOut'), (fedOrNot, 0.0, takeover, trunk, 'takeover'), (fedOrNot, takeover, 240.0, trunk, 'fed')], 0.8, {}, {'t': 240.0})
    evaluator._record(twoCases, [(fedThenOut, 0.0, takeover, trunk, 'takeover'), (fedThenOut, takeover, 180.0, trunk, 'fed'), (fedThenOut, 180.0, 240.0, trunk, 'ranOut'),
        (fedSwitchedOrRepaired, 0.0, takeover, trunk, 'takeover'), (fedSwitchedOrRepaired, takeover, 240.0, trunk, 'fed'), (fedThenOutSwitched, 0.0, takeover, trunk, 'takeover'),
        (fedThenOutSwitched, takeover, 30.0, trunk, 'fed'), (fedThenOutSwitched, 30.0, 60.0, trunk, 'ranOut'), (fedOrNot, 0.0, 240.0, trunk, 'ranOut')], 0.2, {}, {'t': 240.0})
    assert {load: dict(twoCases.ends['t'][load]) for load in (fedThenOut, fedSwitchedOrRepaired, fedThenOutSwitched, fedOrNot)} == {fedThenOut: {'repair': 1.0},
        fedSwitchedOrRepaired: {'switched': 0.8, 'repair': 0.2}, fedThenOutSwitched: {'switched': 1.0}, fedOrNot: {'repair': 1.0}}
    assert all(abs(a - b) < 1e-9 for a, b in zip(twoCases.fed['t'][fedThenOut], (0.8 * (240 - takeover) + 0.2 * (180 - takeover), takeover, 0.2))), twoCases.fed['t'][fedThenOut]
    fedWords = {load: model.restorationWords(twoCases.extent['t'][load], twoCases.ends['t'][load], 5.0, *twoCases.fed['t'][load][:2], twoCases.fed['t'][load][2] > 0)
        for load in (fedThenOut, fedSwitchedOrRepaired, fedThenOutSwitched, fedOrNot)}
    assert {load: words for load, (words, _) in fedWords.items()} == {fedThenOut: 'Fed 3.8 h by generator, then out 12 min, until repair',
        fedSwitchedOrRepaired: 'Fed 96 min by generator, until repair', fedThenOutSwitched: 'Fed 30 min by generator, then out 30 min, until switched on',
        fedOrNot: 'Fed 3.2 h by generator, then out 48 min, until repair'}, fedWords
    assert abs(twoCases.rows['t']['momentary_customers'] - (1.2 * customers.count(blinks) + sum(customers.count(load) for load in (fedThenOut, fedSwitchedOrRepaired, fedThenOutSwitched))
        + 0.8 * customers.count(fedOrNot))) < 1e-9 and abs(twoCases.extent['t'][fedOrNot] - (0.8 * takeover + 0.2 * 240)) < 1e-9
    # The four forms of the bullet's rows with its numbers, load_2029 of the default run in outages 3 (631.7 minutes) and 4
    # (switched on at 120 minutes) and of item R38's run, and the key the map sorts them by. A row with no time out sorts
    # below the Momentary Threshold's row and two such rows by their end and then their time fed. A row of a load a
    # generator carries sorts by its time out after "then out", above the rows of the same minutes until switched on and
    # until repair, and two such rows by their time fed, so no two of these values share a key.
    forms = [model.restorationWords(takeover, {'switched': 1.0}, 5.0, 120 - takeover, takeover), model.restorationWords(takeover, {'repair': 1.0}, 5.0, 631.733 - takeover, takeover),
        model.restorationWords(5.0, {'momentary': 1.0}, 5.0), model.restorationWords(120.0, {'switched': 1.0}, 5.0), model.restorationWords(120.0, {'repair': 1.0}, 5.0),
        model.restorationWords(120 + takeover, {'repair': 1.0}, 5.0, 1500 - takeover, takeover, True), model.restorationWords(120 + takeover, {'repair': 1.0}, 5.0, 1515 - takeover, takeover, True),
        model.restorationWords(30 + takeover, {'switched': 1.0}, 5.0, 1500 - takeover, takeover, True)]
    assert [words for words, _ in forms] == ['Fed 120 min by generator, until switched on', 'Fed 10.5 h by generator, until repair', '5 min or less', 'Out 120 min, until switched on',
        'Out 120 min, until repair', 'Fed 25.0 h by generator, then out 120 min, until repair', 'Fed 25.2 h by generator, then out 120 min, until repair',
        'Fed 25.0 h by generator, then out 30 min, until switched on']
    assert [key for _, key in forms] == [(0.0, 1, 120.0), (0.0, 2, 630.0), (5.0, 0, 0.0), (120.0, 1, 0.0), (120.0, 2, 0.0), (120.0, 2, 1500.0), (120.0, 2, 1512.0), (30.0, 1, 1500.0)]
    assert sorted(forms, key=lambda form: form[1]) == forms[:3] + [forms[7]] + forms[3:7]
    # Each load's indices a year follow the page's. Weighted by the loads' customers, a load without one counted as 0, their
    # averages are the system's SAIDI, SAIFI and MAIFI_E, and a load's CAIDI is its SAIDI over its SAIFI. The coloring file
    # writes them with Brown's decimals, SAIDI and CAIDI one and SAIFI and MAIFI_E two.
    values = model.loadIndexValues(feeder, customers, trimmedResult, 5.0)
    weights = pd.Series({load: customers.count(load) for load in values.index}, dtype=float)
    assert weights.sum() == customers.total and all(abs((values[key].fillna(0.0) * weights).sum() / weights.sum() - trimmedResult.totals[key]) < 1e-9 for key in ('saidi', 'saifi', 'maifi'))
    assert ((values['caidi'] - values['saidi'] / values['saifi']).abs().dropna() < 1e-9).all() and values['saifi'].notna().sum() == values['caidi'].notna().sum()
    for key, (_, column, decimals) in model.RESTORATION_INDICES.items():
        cells = trimmed[column]
        assert all(cells[feeder.label(load)] == f'{value:.{decimals}f}' for load, value in values[key].dropna().items()) and (cells != '').sum() >= values[key].notna().sum()
        assert all(cell == '' or len(cell.split('.')[1]) == decimals for cell in cells), (key, set(cells))
    # The two cost buckets: the customers' cost avoided drives the ratio, NPV and payback; the utility's avoided cost
    # (its margin and the crews at $200 an hour for the four hours, here) is reported beside it and enters no ratio; the yearly
    # cost is the trim's annual cost (no maintenance, no fuel).
    assert abs(r['avoided_cost'] - 0.25 * b['customer_cost']) < 1e-6 and abs(r['avoided_utility_cost'] - 0.25 * b['utility_cost']) < 1e-6 and b['utility_crews'] == 200 * 4 and b['utility_margin'] > 0
    assert abs(b['utility_cost'] - b['utility_margin'] - b['utility_crews'] - b['utility_materials'] - b['credit_cost']) < 1e-9 and abs(r['utility_cost'] - 0.75 * b['utility_cost']) < 1e-6
    assert abs(r['annual_cost'] - trim.annualCost(0.07)) < 1e-9 and abs(r['benefit_cost_ratio'] - r['avoided_cost'] / (trim.upfront() * model._crf(0.07, 4))) < 1e-9
    assert abs(r['npv'] - r['net_benefit'] * model._annuity(0.07, 20)) < 1e-6 and abs(r['payback_years'] - trim.upfront() / r['avoided_cost']) < 1e-9
    # User story B, undergrounding. The wind, ice and heat outage 9 of l_2026_2027 alone no longer happens, and the two-span
    # outage 8, which also brought down l_2027_2032, still happens as the failure of l_2027_2032 alone (one of two spans covered
    # leaves the outage whole), with the same extent here since both spans are in one section.
    storms = [e for e in history if 'line.l_2026_2027' in e.elements]
    assert [e.id for e in storms] == ['8', '9'] and all(e.category == 'wind_ice_heat' for e in storms)
    evaluator = model.Evaluator(feeder, customers, storms, zones, costs, 0.07, 20)
    base = evaluator.existingResult()
    buried = evaluator.evaluate(candidates['Underground l_2026_2027'], details=True)
    assert base.totals['customer_minutes'] > 0 and buried.outageRows.at['9', 'weight'] == 0 and abs(buried.outageRows.at['8', 'weight'] - 1 / 3) < 1e-12
    assert abs(buried.totals['customer_minutes'] - base.outageRows.at['8', 'weight'] * base.outageRows.at['8', 'customer_minutes']) < 1e-6 and abs(buried.outageRows.at['8', 'customers'] - 44) < 1e-9
    # On the restoration times map's Upgraded circuit tab the outage the undergrounding prevents has no load out and its span,
    # which can no longer fail, in undergrounding's blue alone under "Undergrounding, failure prevented", since the
    # undergrounding is credited on it. Outage 8, as often as before and as costly, gets no credit from it, so it is drawn as
    # it plays out with both its lines solid red, the undergrounded l_2026_2027 too. The note below the map has a line for
    # the prevented outage alone. Both tabs have the same columns, and the Existing circuit tab has both outages' lines red.
    assert abs(model.yearlyOutageCost(base)['8'] - model.yearlyOutageCost(buried)['8']) < 1e-6 and model.yearlyOutageCost(base)['8'] > 0 and model.yearlyOutageCost(buried)['9'] == 0 < model.yearlyOutageCost(base)['9']
    (existing, _), (upgraded, buriedSpecials) = (model.restorationColoring(feeder, customers, storms, result, base, result is buried, 5.0, credited) for result, credited in ((base, {}),
        (buried, {'9': model.equipmentItems(feeder, candidates['Underground l_2026_2027'].upgrades)})))
    existing, upgraded = existing.set_index('name'), upgraded.set_index('name')
    assert [model.frequencyNote(outage, base, buried) for outage in storms] == [None, 'On the upgraded circuit outage 9 no longer happens.'] and list(existing.columns) == list(upgraded.columns)
    # Outage 9's total on the Upgraded circuit tab reads 0 s with (actual), since it no longer happens, and outage 8, as often
    # as before, one way and as costly, reads the Existing circuit tab's total.
    assert model.frequencyRatio(storms[1], base, buried) == 0 and model.outageTotal(storms[1], base, buried, True, 5.0) == '0.0 h (actual)' != model.outageTotal(storms[1], base, base, False, 5.0)
    assert model.outageTotal(storms[0], base, buried, True, 5.0) == model.outageTotal(storms[0], base, base, False, 5.0) != '0.0 h (actual)'
    assert upgraded['Outage 9 (time out)'].to_dict() == {name: model.FAILURE_PREVENTED if name == 'l_2026_2027' else '' for name in upgraded.index} and existing.at['l_2026_2027', 'Outage 9 (time out)'] == model.FAILED_COMPONENT
    assert upgraded.at['l_2027_2032', 'Outage 8 (time out)'] == upgraded.at['l_2026_2027', 'Outage 8 (time out)'] == model.FAILED_COMPONENT
    assert buriedSpecials == {model.FAILURE_PREVENTED: {'failed': False, 'colors': ['#566eee']}} and model.EQUIPMENT_COLORS['underground'] == '#566eee'
    assert (existing.loc[[feeder.label(load) for load in base.extent['9'] if base.extent['9'][load] > 0], 'Outage 9 (time out)'] != '').all()
    # User story C (recloser for repeated short faults): the momentaries shrink from the feeder breaker's zone to the
    # recloser's.
    blinks = [e for e in history if e.element == 'line.l_3030_3040' and e.isMomentary(5.0)]
    evaluator = model.Evaluator(feeder, customers, blinks, zones, costs, 0.07, 20)
    baseMaifi = evaluator.existingResult().totals['maifi']
    result = evaluator.evaluate(candidates['Recloser on l_3030_3040'], details=True)
    zoneCustomers = sum(customers.count(l) for l in feeder.loadsBelowElement('line.l_3030_3040'))
    assert len(blinks) == 2 and abs(result.totals['maifi'] - 2 / 3 * zoneCustomers / customers.total) < 1e-9 and result.totals['maifi'] < baseMaifi / 5
    assert result.totals['saifi'] == 0 and result.totals['avoided_cost'] > 0 and result.outageRows.at[blinks[0].id, 'device'] == 'l_3030_3040'
    # Indices and every cost table by hand on one outage: a failed load, its damage-function price, crews at $100 an hour.
    one = model.Outage('h', 'load_1003', 120, 'unknown', 0.5, 'test')
    byHand = model.Costs(model.CustomerCost(customers, feeder, model.DamageFunction(customers)), model.UtilityCost(feeder, 0.0, 100.0, manualMinutes=60.0), model.OutageCredit(customers), 2.25)
    t = model.Evaluator(feeder, customers, [one], zones, byHand, 0.07, 20).existingResult().totals
    n, kw = customers.count('load_1003'), feeder.loads['load_1003']['avg_kw']
    assert n == 1 and abs(t['saifi'] - 0.5 * n / customers.total) < 1e-12 and abs(t['saidi'] - 0.5 * n * 120 / customers.total) < 1e-9 and abs(t['caidi'] - 120) < 1e-9 and t['outages_per_year'] == 0.5
    assert abs(t['customer_cost'] - 0.5 * byHand.customer.dollars('load_1003', 120, None)) < 1e-9 and t['customer_cost'] > 0 and t['utility_crews'] == 0.5 * 2 * 100 and t['utility_margin'] == 0 and t['utility_materials'] == 0
    assert abs(t['utility_cost'] - 100) < 1e-9 and t['credit_cost'] == 0 and abs(t['unserved_kwh'] - 0.5 * 2 * kw) < 1e-9 and t['avoided_cost'] == 0 and t['avoided_utility_cost'] == 0 and t['upfront_cost'] == 0 and t['benefit_cost_ratio'] is None
    # Outages whose times overlap are one outage: each load's interruptions merge, credited to the outage that cut it off
    # first, and a load a tie restores goes out again while the other outage keeps the tie's far end out (the crew opens
    # cb_202 and then closes the tie, two steps of the 60-minute manual switching time, so the tie closes at 120 minutes, and
    # the other outage starts at 150 minutes).
    t0 = pd.Timestamp('2024-03-01 08:00')
    first = model.Outage('A', 'line.l_2003_2004', 300, 'wind_ice_heat', 1.0, model.HistoryRecord.name, start=t0)
    second = model.Outage('B', 'line.l_3030_3035', 300, 'wind_ice_heat', 1.0, model.HistoryRecord.name, start=t0 + pd.Timedelta(minutes=150))
    evaluator = model.Evaluator(feeder, customers, [first, second], zones, costs, 0.07, 20)
    assert evaluator.groups == [['A', 'B']] and any('Outages A and B overlap in time' in note for note in evaluator.existingResult().notes)
    tied = evaluator.evaluate(candidates['Feeder 2 to 3 tie'], details=True)
    far = sorted(beyond)[0]
    rows = tied.interruptions[tied.interruptions['load'] == far]
    assert sorted(zip(rows['minutes'], rows['outage_id'])) == [(120.0, 'A'), (150.0, 'A')], rows
    assert f'Outages A and B overlap, so {far}, which a tie restores in outage A, has no power while outage B takes the tie\'s far end out.' in tied.notes, tied.notes
    together = evaluator.existingResult().interruptions
    assert len(together[together['load'] == far]) == 1 and together[together['load'] == far]['minutes'].iloc[0] == 300
    # The tie cuts outage A's customer-minutes, so it is credited on it. Outage A happens as often as before and goes one way,
    # the far end's two interruptions each in its one way, so its total on the Upgraded circuit tab reads (actual).
    assert tied.outageRows.at['A', 'customer_minutes'] < evaluator.existingResult().outageRows.at['A', 'customer_minutes'] and not model.goesMoreThanOneWay(first, tied, 5.0)
    assert model.outageTotal(first, evaluator.existingResult(), tied, True, 5.0) == f'{model.hoursWords(tied.outageRows.at["A", "customer_minutes"])} (actual)'
    # A momentary outage at the far end of a tie blinks the loads the tie restored too, for its own length, credited to the
    # outage whose tie restored them. With the tests' tie remote controlled (TEST_REMOTE_TIE) a 300-minute fault on
    # l_2003_2004 brings the 37 loads below cb_202 back in 4 minutes, and a 3-minute outage on l_3030_3040 an hour later
    # blinks cb_301's zone, bus3001 among it, so the 37 loads blink again. Outage 1's momentary customers go from 37 to 74,
    # MAIFI_E rises by the 37 of the 194 customers, SAIFI and SAIDI stay, each of the 37 is out 7 minutes in outage 1 and reads
    # the Momentary Threshold's row on the restoration times map, and outage 2 keeps its 135 momentary customers. With the
    # outages a day apart nothing blinks again, and a 30-minute outage in the blink's place puts the 37 out again for 30
    # minutes, sustained.
    below202 = set(feeder.loadsBelowElement('line.cb_202'))
    blinks = {}
    for name, minutes, offset in (('blink', 3, 60), ('apart', 3, 24 * 60), ('sustained', 30, 60)):
        pair = [model.Outage('1', 'line.l_2003_2004', 300, 'equipment', 1.0, model.HistoryRecord.name, start=t0), model.Outage('2', 'line.l_3030_3040', minutes, 'equipment', 1.0, model.HistoryRecord.name,
            start=t0 + pd.Timedelta(minutes=offset))]
        blinks[name] = model.Evaluator(feeder, customers, pair, zones, costs, 0.07, 20).evaluate(remoteTie, details=True)
    rows = {name: result.interruptions[result.interruptions['load'].isin(below202)] for name, result in blinks.items()}
    assert len(below202) == 37 and customers.total == 194 and all(set(rows[name]['outage_id']) == {'1'} for name in blinks)
    assert sorted(rows['blink']['minutes'].value_counts().items()) == [(3.0, 37), (4.0, 37)] and sorted(rows['apart']['minutes'].value_counts().items()) == [(4.0, 37)]
    assert sorted(rows['sustained']['minutes'].value_counts().items()) == [(4.0, 37), (30.0, 37)]
    blinked, apart = blinks['blink'], blinks['apart']
    assert (blinked.outageRows.at['1', 'momentary_customers'], apart.outageRows.at['1', 'momentary_customers'], blinked.outageRows.at['2', 'momentary_customers']) == (74, 37, 135)
    assert abs(blinked.totals['maifi'] - apart.totals['maifi'] - 37 / 194) < 1e-9 and blinked.totals['saifi'] == apart.totals['saifi'] and blinked.totals['saidi'] == apart.totals['saidi']
    assert all(blinked.extent['1'][load] == 7.0 and dict(blinked.ends['1'][load]) == {'momentary': 1.0} for load in below202)
    assert model.restorationWords(blinked.extent['1'][sorted(below202)[0]], blinked.ends['1'][sorted(below202)[0]], 5.0)[0] == '5 min or less'
    assert sum(note.startswith('Outages 1 and 2 overlap, so ') for note in blinked.notes) == 37 and not any(note.startswith('Outages 1 and 2 overlap, so ') for note in apart.notes)
    # A load with two stretches out and no generator, as the blink at a tie's far end makes it. The tests' tie operated by a
    # crew brings the 37 loads below cb_202 back at 120 minutes of the 300-minute outage on l_2003_2004, and a 3-minute outage
    # on l_3030_3040 that starts at 298 minutes blinks them until the first outage's repair at 300 minutes. Their last
    # stretch ends with the outage, so they read until repair, 122 minutes in all, 2.0 h. The same blink at 200 minutes ends
    # before the repair, and they read until switched on, 123 minutes in all.
    tieWords = {}
    for offset in (298, 200):
        pair = [model.Outage('1', 'line.l_2003_2004', 300, 'equipment', 1.0, model.HistoryRecord.name, start=t0), model.Outage('2', 'line.l_3030_3040', 3, 'equipment', 1.0, model.HistoryRecord.name,
            start=t0 + pd.Timedelta(minutes=offset))]
        pairEvaluator = model.Evaluator(feeder, customers, pair, zones, costs, 0.07, 20)
        pairResult = pairEvaluator.evaluate(candidates['Feeder 2 to 3 tie'], details=True)
        column = model.restorationColoring(feeder, customers, pair, pairResult, pairEvaluator.existingResult(), True, 5.0, {})[0].set_index('name')['Outage 1 (time out)']
        tieWords[offset] = {(column[feeder.label(load)], round(pairResult.extent['1'][load], 9)) for load in below202}
    assert tieWords == {298: {('Out 2.0 h, until repair', 122)}, 200: {('Out 2.0 h, until switched on', 123)}}, tieWords
    # A load on a generator in an outage that can go two ways, which no bundled run has. The generator at load_3132 has 3
    # gallons, which carry its load 180 minutes from the outage's start, with the tests' tie operated by a crew and the trim
    # of the feeder 3 branch, against a 240-minute outage of l_3030_3035 by a tree and of cb_303 by its equipment. The trim
    # spares l_3030_3035 a quarter of the time, and then a crew switches load_3132 back at 60 minutes, its generator carrying
    # it until then. Otherwise its generator carries it until the fuel runs out at 180 minutes and it waits for the repair.
    # Its row takes the worse way's words, "then out" and until repair, its time fed and its time out averaged over the two
    # ways, 0.25 x 59.8 + 0.75 x 179.8 minutes fed, 2.5 h, and 0.75 x 60 minutes out.
    smallTank = model.BackupDER('Small tank', 'generator', 'load_3132', 910, 27500, 20, 0, feeder, 'a generator with 3 gallons', kw=math.ceil(feeder.loads['load_3132']['peak_kw']), fuelGal=3)
    twoWay = model.Outage('w', ['line.l_3030_3035', 'line.cb_303'], 240, {'line.l_3030_3035': 'vegetation', 'line.cb_303': 'equipment'}, 1.0, model.HistoryRecord.name, start=t0)
    twoWayEvaluator = model.Evaluator(feeder, customers, [twoWay], zones, costs, 0.07, 20)
    twoWayResult = twoWayEvaluator.evaluate(model.UpgradeSet('Two ways', [smallTank] + candidates['Feeder 2 to 3 tie'].upgrades + trim.upgrades), details=True)
    assert twoWayResult.ends['w']['load_3132'] == {'switched': 0.25, 'repair': 0.75} and abs(model.frequencyRatio(twoWay, twoWayEvaluator.existingResult(), twoWayResult) - 1) < 1e-12
    assert model.restorationColoring(feeder, customers, [twoWay], twoWayResult, twoWayEvaluator.existingResult(), True, 5.0, {})[0].set_index('name').at['load_3132', 'Outage w (time out)'] == (
        'Fed 2.5 h by generator, then out 45 min, until repair')
    # The outage happens as often as before and goes two ways on the upgraded circuit, so its total there is an average over
    # the ways and reads (weighted).
    assert model.goesMoreThanOneWay(twoWay, twoWayResult, 5.0) and model.outageTotal(twoWay, twoWayEvaluator.existingResult(), twoWayResult, True, 5.0) == (
        f'{model.hoursWords(twoWayResult.outageRows.at["w", "customer_minutes"])} (weighted)')
    # A load on a generator in an outage that happens less often, which no bundled run has. The civic generator carries
    # load_3132 through the 240-minute tree outage of trunk, and the trim makes the outage happen 75% as often. On the
    # Upgraded circuit tab its time fed is weighted as every time there, 0.75 x 239.8 minutes, 3.0 h, where the Existing
    # circuit tab has the load out until the repair.
    lessOften = model.Evaluator(feeder, customers, [trunk], zones, costs, 0.07, 20)
    lessResult = lessOften.evaluate(model.UpgradeSet('Less often', candidates['Civic generator'].upgrades + trim.upgrades), details=True)
    assert [model.restorationColoring(feeder, customers, [trunk], result, lessOften.existingResult(), upgraded, 5.0, {})[0].set_index('name').at['load_3132', 'Outage t (time out)']
        for result, upgraded in ((lessOften.existingResult(), False), (lessResult, True))] == ['Out 4.0 h, until repair', 'Fed 3.0 h by generator, until repair']
    assert abs(model.frequencyRatio(trunk, lessOften.existingResult(), lessResult) - 0.75) < 1e-12
    # The 13-outage test record's evaluator, which the search tests below use.
    evaluator = model.Evaluator(feeder, customers, history, zones, costs, 0.07, 20)
    # Keeping the existing circuit's outcome for the groups a portfolio cannot change gives the results of simulating every group.
    settings = {}
    quick = model.Evaluator(feeder, customers, history, zones, costs, 0.07, 20, settings)
    full = _FullEvaluator(feeder, customers, history, zones, costs, 0.07, 20, settings)
    for portfolio in candidates.values():
        a, b = quick.evaluate(portfolio).totals, full.evaluate(portfolio).totals
        assert all(abs((a[k] or 0) - (b[k] or 0)) <= 1e-6 * max(1.0, abs(b[k] or 0)) for k in b), portfolio.name
    # The cache: the same upgrades under another name are not simulated again.
    size = len(quick.cache)
    again = quick.evaluate(model.UpgradeSet('again', trim.upgrades))
    assert len(quick.cache) == size and again.name == 'again' and again.totals['customer_cost'] == quick.evaluate(trim).totals['customer_cost']
    # The cache keeps totals only (the existing circuit excepted); details simulate a cached portfolio again, with the numbers of a
    # first simulation.
    assert again.groups is None and all(r.groups is None for r in quick.cache.values() if r is not quick.existingResult())
    generator = candidates['Civic generator']
    cached = quick.evaluate(model.UpgradeSet('cached', generator.upgrades), details=True)
    first = model.Evaluator(feeder, customers, history, zones, costs, 0.07, 20, settings).evaluate(generator, details=True)
    assert cached.outageRows.equals(first.outageRows) and cached.loadMinutesAll.equals(first.loadMinutesAll) and cached.totals == first.totals and cached.fuelBySystem == first.fuelBySystem
    # The outputs of the loads with a generator come from the interruptions, so a new set of them needs no simulation. With
    # none, their customer-hours are 0, and with the four again, they are what they were.
    hoursBefore = cached.totals['customer_hours_of_loads_with_generators']
    size = len(quick.cache)
    quick.setGeneratorLoads([])
    again = quick.evaluate(model.UpgradeSet('again with no generator loads', generator.upgrades), details=True)
    assert again.totals['customer_hours_of_loads_with_generators'] == 0 and quick.existingResult().totals['customer_hours_of_loads_with_generators'] == 0 and len(quick.cache) == size
    quick.setGeneratorLoads(TEST_CIVIC)
    assert quick.evaluate(model.UpgradeSet('the generator loads once more', generator.upgrades), details=True).totals['customer_hours_of_loads_with_generators'] == hoursBefore > 0 and customers.withGenerators() == list(TEST_CIVIC)
    # The greedy search (on the customers' cost) keeps only options that pay for themselves, in
    # order of their ratios, stays within a budget, and logs every option of every round.
    everything = list(candidates.values())
    manual = [evaluator.evaluate(c) for c in everything]
    greedySearch = model.GreedySearch()
    greedy, steps = model.search(greedySearch, evaluator, everything)
    assert steps and all((s['marginal_benefit_cost_ratio'] is None or s['marginal_benefit_cost_ratio'] >= 1) and 'marginal_avoided_utility_cost' in s for s in steps)
    assert len(greedy) == 1 and greedy[0].name == 'Upgraded circuit' and [c.name for c in greedySearch.chosen] == [s['added'] for s in steps] and not greedy[0].portfolio.trial and greedy[0].portfolio.origin == 'upgraded circuit'
    assert abs(greedy[0].totals['customer_cost'] - steps[-1]['portfolio_cost']) < 0.01 and abs(greedy[0].totals['upfront_cost'] - steps[-1]['portfolio_upfront_cost']) < 0.01
    ratios = {r.name: r.totals['benefit_cost_ratio'] for r in manual}
    assert steps[0]['added'] == max(ratios, key=ratios.get) and abs(steps[0]['marginal_benefit_cost_ratio'] - max(ratios.values())) < 1e-3
    # The greedy log: every candidate has one row in every round (a trial, or skipped as already chosen), the
    # accepted row of each round is its step, the round that stopped the search holds the one 'best but below the floor' row,
    # and the skipped rows carry no marginal numbers. The budget search skips the options that do not fit, saying so. After
    # the search's rounds (the trim, the undergrounding, the tests' user tie, the automation and the recloser) the removal
    # pass has one round, which keeps every pick, each at the ratio it adds on top of the others. The trim's, the
    # automation's and the recloser's are their steps' ratios. The undergrounding's is lower than its step's, since the
    # automation picked after it shortens the outages the undergrounding prevents, and the tie's is higher, since the same
    # automation works the switches its restorations use. The civic generator, whose load is a home, does not pay for itself
    # and is the best of the last round, below the floor.
    log = [row for row in greedySearch.log if row['verdict'] not in model.GreedySearch.REMOVAL_VERDICTS]
    rounds = len(steps) + 1
    removal = [row for row in greedySearch.log if row['verdict'] in model.GreedySearch.REMOVAL_VERDICTS]
    assert [s['added'] for s in steps] == ['Trim feeder 3 branch', 'Underground l_2026_2027', 'custom user upgrade 1', 'Automate feeder switches', 'Recloser on l_3030_3040'], steps
    assert [(row['step'], row['option'], row['verdict']) for row in removal] == [(rounds + 1, s['added'], 'kept in the removal pass') for s in steps] and not greedySearch.drops
    removalRatios, stepRatios = {row['option']: row['marginal_benefit_cost_ratio'] for row in removal}, {s['added']: s['marginal_benefit_cost_ratio'] for s in steps}
    assert all(abs(removalRatios[name] - stepRatios[name]) < 1e-3 for name in ('Trim feeder 3 branch', 'Automate feeder switches', 'Recloser on l_3030_3040')) and removalRatios['Underground l_2026_2027'] < stepRatios['Underground l_2026_2027'] - 0.2
    assert all(row['fits_budget'] == '' for row in removal)
    assert log and all(set(row) == set(model.GreedySearch.LOG_COLUMNS) and row['verdict'] in model.GreedySearch.VERDICTS for row in greedySearch.log) and {row['step'] for row in log} == set(range(1, rounds + 1))
    assert all(sum(1 for row in log if row['step'] == k and row['option'] == c.name) == 1 for k in range(1, rounds + 1) for c in everything) and len(log) == rounds * len(everything)
    for s in steps:
        accepted = [row for row in log if row['step'] == s['step'] and row['verdict'] == 'accepted']
        assert len(accepted) == 1 and accepted[0]['option'] == s['added'] and accepted[0]['replaced'] == s['replaced'] and accepted[0]['fits_budget'] == 'yes', (s, accepted)
        assert all(accepted[0][key] == s[key] for key in ('marginal_avoided_cost', 'marginal_avoided_utility_cost', 'marginal_annual_cost', 'marginal_benefit_cost_ratio'))
    last = [row for row in log if row['step'] == rounds]
    assert sum(1 for row in last if row['verdict'] == 'best but below the floor') == 1 and all(row['verdict'] in ('tried, not the best', 'best but below the floor', 'skipped: already chosen') for row in last)
    assert all(row['marginal_avoided_cost'] is None and row['fits_budget'] == '' and row['replaced'] == '' for row in log if row['verdict'].startswith('skipped'))
    assert sum(1 for row in log if row['verdict'] == 'skipped: already chosen') == sum(range(rounds)) and all(row['marginal_avoided_utility_cost'] is not None for row in log if row['verdict'].startswith(('tried', 'best', 'accepted')))
    # The first step's rows are every option alone against the existing circuit: their numbers are the options' own, with their
    # indices; candidates are never dropped, so every round tries them.
    alone = {r.name: r.totals for r in manual}
    assert all(abs(row['marginal_avoided_cost'] - round(alone[row['option']]['avoided_cost'], 2)) < 0.01 and row['saifi'] == round(alone[row['option']]['saifi'], 4) for row in log if row['step'] == 1)
    assert all(row['origin'] == 'custom user upgrade' and row['upfront_cost'] == round({c.name: c for c in candidates.values()}[row['option']].upfront(), 2) for row in log) and not greedySearch.dropped
    budgeted = model.GreedySearch(budget=40000)
    budgetGreedy, budgetSteps = model.search(budgeted, evaluator, everything)
    assert [s['added'] for s in budgetSteps] == ['Trim feeder 3 branch', 'Recloser on l_3030_3040'] and budgetGreedy[0].totals['upfront_cost'] <= 40000, budgetSteps
    overBudget = [row for row in budgeted.log if row['verdict'] == 'skipped: over budget']
    assert overBudget and all(row['fits_budget'] == 'no' and 'against a budget of $40,000' in row['detail'] for row in overBudget) and {row['option'] for row in overBudget} >= {'custom user upgrade 1'}
    # Building each trial on the portfolio so far (the search above) gives the steps of simulating every group of every trial.
    fullSteps = model.search(model.GreedySearch(), _FullEvaluator(feeder, customers, history, zones, costs, 0.07, 20), everything)[1]
    assert [(s['added'], s['replaced'], s['portfolio_cost']) for s in steps] == [(s['added'], s['replaced'], s['portfolio_cost']) for s in fullSteps]
    assert model.search(model.GreedySearch(budget=1), evaluator, everything) == ([], [])
    # One device per element, and the swap: a fuse on l_3030_3040 pays best for its permanent fault; a recloser there also
    # keeps the blinks in its own zone, and replaces the fuse for the difference in their annual costs (the log's accepted
    # row names what it replaced).
    devices = {'fuse': _portfolio('fuse', model.ProtectiveDevice('fuse', 'fuse', 'line.l_3030_3040', 3000, 0, 20, 0, feeder, 'a fuse')),
        'recloser': _portfolio('recloser', model.ProtectiveDevice('recloser', 'recloser', 'line.l_3030_3040', 30000, 0, 20, 0, feeder, 'a recloser'))}
    swapping = model.Evaluator(feeder, customers, list(history) + [model.Outage('p', 'line.l_3030_3040', 180, 'vegetation', 1.0, 'test')], zones, costs, 0.07, 20)
    swapSearch = model.GreedySearch()
    greedy, steps = model.search(swapSearch, swapping, list(devices.values()))
    assert [(s['added'], s['replaced']) for s in steps] == [('fuse', ''), ('recloser', 'fuse')] and [m.kind for m in greedy[0].portfolio.upgrades] == ['recloser'], steps
    assert abs(steps[1]['marginal_annual_cost'] - (devices['recloser'].annualCost(0.07) - devices['fuse'].annualCost(0.07))) < 0.01
    assert [(row['step'], row['option'], row['replaced'], row['verdict']) for row in swapSearch.log if row['step'] == 2] == [(2, 'fuse', '', 'skipped: already chosen'), (2, 'recloser', 'fuse', 'accepted')]
    # The swap search's picks: the recloser entered at step 2 in place of the fuse of step 1.
    assert [(pick['option'].name, pick['step'], pick['replaced'], pick['replaced_step']) for pick in swapSearch.picks] == [('recloser', 2, 'fuse', 1)] and [s['replaced_step'] for s in steps] == [None, 1]


def _testRoundedTimes(feeder, customers):
    ''' A time or a length that equals a limit does not pass it because floats round its sum (isOver, Evaluator._endOf), and one a
	microsecond past the limit does. The limits are the Momentary Threshold, the hours of the outage credit, a generator's quarter
	hours of fuel, the hour it starts in and the other times of a group of overlapping outages. '''
    microsecond, day, load = 1 / 6e7, pd.Timestamp('2024-03-01 00:00'), 'load_3035'
    span, below, loads2 = 'line.l_3030_3035', feeder.loadsBelowElement('line.l_3030_3035'), len(feeder.loadsBelowElement('line.cb_201'))
    assert load in below
    minutesTo = lambda start: (start - day).total_seconds() / 60
    costs = model.buildCosts({**model.readInputs(model.defaultInputs()), 'outageCreditPerCustomer': 10.0}, customers, feeder)
    generator = model.BackupDER('generator', 'generator', load, 1000, 0, 20, 0, feeder, kw=50, fuelGal=100)
    def evaluated(outages, threshold=5.0, engine=None, upgrades=(), coverage=None):
        made = [model.Outage(i, element, minutes, 'equipment', 1.0, 'history', start=start) for i, element, start, minutes in outages]
        evaluator = model.Evaluator(feeder, customers, model.OutageSet(made), engine or DownstreamExtent(feeder, momentaryMinutes=threshold), costs, settings={'momentaryMinutes': threshold})
        evaluator.backup.coverage = coverage or evaluator.backup.coverage
        return evaluator.details(evaluator.evaluate(model.UpgradeSet('generator', list(upgrades))) if upgrades else evaluator.existingResult())
    counts = lambda result: tuple(round(result.totals[key] * customers.total, 6) for key in ('saifi', 'maifi'))
    # Every record below has an outage of the whole of feeder 2 for 60 days, and the others, on feeder 3, lie within it.
    long = ('long', 'line.cb_201', day, 86400.0)
    starts = [day + pd.Timedelta(seconds=401 * k + 1) for k in range(200)]
    for threshold in (200 / 60, 5.0):
        # The timeline makes some of 200 outages of the threshold's length longer than it.
        assert any((minutesTo(start) + threshold) - minutesTo(start) > threshold for start in starts)
        record = lambda minutes: [long] + [(str(k), span, start, minutes) for k, start in enumerate(starts)]
        exact, longer = evaluated(record(threshold), threshold), evaluated(record(threshold + microsecond), threshold)
        assert counts(exact) == (loads2, 200 * len(below)) and counts(longer) == (loads2 + 200 * len(below), 0), (threshold, counts(exact), counts(longer))
        # The tables made of the lengths count them alike.
        assert [round(model.loadIndices(exact, feeder, threshold)[key].sum(), 6) for key in ('interruptions', 'momentary')] == [loads2, 200 * len(below)]
        assert model.loadInterruptions(exact, threshold)['sustainedRate'].sum() == loads2 and exact.ends['0'][load] == {'momentary': 1.0}
        # A generator does not start for one of exactly the threshold.
        backed = evaluated(record(threshold), threshold, upgrades=[generator])
        assert not any(backed.fed[str(k)] for k in range(200)) and backed.totals['fuel_gallons'] == 0
        # What is left of an outage once the cover of whole hours ends counts the same way, beside the momentary takeover.
        for hours in range(1, 25):
            for extra, expected in ((0.0, (len(below) - 1, 2)), (microsecond, (len(below), 1))):
                left = evaluated([('1', span, day, hours * 60.0 + threshold + extra)], threshold, upgrades=[generator], coverage=lambda *args: [(1.0, hours * 60.0, 1.0)])
                assert counts(left) == expected, (threshold, hours, extra, counts(left))
    # 1.1 and 2.2 minutes of switching are 3.3 minutes, though the floats' sum is above 3.3, and the generator does not start.
    class Switched(model.ExtentEngine):
        def status(self, outage, state):
            return model.LoadStatus.fromMinutes({load: 1.1 + 2.2})
    assert 1.1 + 2.2 > 3.3
    for upgrades in ((), (generator,)):
        switched = evaluated([('1', span, day, 60.0)], 3.3, engine=Switched(), upgrades=upgrades)
        assert counts(switched) == (0, 1) and switched.interruptions['minutes'].tolist() == [3.3] and switched.totals['fuel_gallons'] == 0
    # An outage of exactly 24 hours earns no credit after 24 hours, and a longer one does.
    credited = [day + pd.Timedelta(seconds=90401 * k + 1) for k in range(40)]
    assert any((minutesTo(start) + 1440) - minutesTo(start) > 1440 for start in credited)
    for extra, dollars in ((0.0, 0.0), (microsecond, 10.0 * len(below))):
        rows = evaluated([long] + [(str(k), span, start, 1440 + extra) for k, start in enumerate(credited)]).outageRows
        assert all(abs(rows.at[str(k), 'credit_cost'] - dollars) < 1e-9 for k in range(40)), (extra, rows['credit_cost'].tolist())
    # A generator burns the fuel of the quarter hours it runs, an outage of 90 minutes alone and in a group, and two of 45 minutes.
    burned = lambda outages: evaluated(outages, upgrades=[generator]).totals['fuel_gallons']
    fuel = burned([('1', span, day, 90.0)])
    rounded = [start for start in starts if (minutesTo(start) + 90) - minutesTo(start) > 90]
    assert fuel > 0 and len(rounded) > 2 and all(abs(burned([long, ('1', span, start, 90.0)]) - fuel) < 1e-9 for start in rounded[:3])
    halves = [start for start in starts if (minutesTo(start) + 45) - minutesTo(start) > 45]
    assert halves and all(abs(burned([long, ('1', span, start, 45.0), ('2', span, start + pd.Timedelta(minutes=90), 45.0)]) - fuel) < 1e-9 for start in halves[:3])
    # It runs from the hour its outage starts in, though the sum of the times falls a billionth of a second short of the hour.
    asked, at = [], pd.Timestamp('2024-05-01 10:00')
    def recorder(system, loads, outMinutes, startHour=None, outWhen=None):
        asked.append(startHour)
        return [(1.0, outMinutes, 1.0)]
    firsts = [at - pd.Timedelta(seconds=401 * k + 1) for k in range(200)]
    short = [first for first in firsts if first + pd.Timedelta(minutes=(at - first).total_seconds() / 60) < at]
    for first in short[:3]:
        evaluated([('long', 'line.cb_201', first, 1440.0), ('1', span, at, 90.0)], upgrades=[generator], coverage=recorder)
    assert short and set(asked) == {model._hourOfYear(at)}, asked
    # Two outages that touch, in one group since the long one overlaps both, are one interruption.
    apart = [start for start in starts if minutesTo(start) + 1234 / 60 < minutesTo(start + pd.Timedelta(seconds=1234))]
    for start in apart[:3]:
        touching = evaluated([long, ('1', span, start, 1234 / 60), ('2', span, start + pd.Timedelta(seconds=1234), 60.0)])
        assert counts(touching) == (loads2 + len(below), 0), counts(touching)
    # A load a tie restores in outage 1 is not out again when the tie's far end goes out just as outage 1 is repaired.
    class Tied(model.ExtentEngine):
        def status(self, outage, state):
            return model.LoadStatus([(load, 0.0, 20.0)], tieFar={load: 'far'}) if outage.id == '1' else model.LoadStatus(vertexOut={'far': outage.minutes} if outage.id == '2' else {})
    late = [start for start in starts if minutesTo(start) + 1234 / 60 > minutesTo(start + pd.Timedelta(seconds=1234))]
    for start in late[:3]:
        restored = evaluated([long, ('1', span, start, 1234 / 60), ('2', span, start + pd.Timedelta(seconds=1234), 60.0)], engine=Tied())
        assert restored.interruptions['minutes'].round(6).tolist() == [20.0] and not any('far end out' in note for note in restored.notes), (restored.interruptions, restored.notes)
    assert apart and late


def _testEffects(feeder, tied, customers, history, candidates, zones, costs, beyond, workDir):
    ''' The effect rules. Undergrounding in a record takes a buried component out of an outage, so one buried span of two
	leaves the outage as the failure of the other, and nothing else changes, momentaries and every cause gone. The other
	kinds act by their effectiveness with either outage source. Hardening prevents a share of wind, ice and heat and equipment
	failures and leaves trees and vehicles alone, trimming a share of tree failures and leaves wildlife alone, and covered
	conductor a share of trees and wildlife, each kind acting once on an outage of several spans and kinds on one span
	combining. Also the trim's annual cost over the vegetation cost row's life, an undergrounded span's cable failures
	untouched by other line work, animal guards on their transformer's wildlife failures, overlapping outages that are
	prevented only some of the time with the cap on their combinations, recorded fuse-cleared outages happening as recorded
	under a new recloser with the lateral recloser that replaces a busy fuse, the tie capacity test with cold-load pickup by
	the restoration's time alone, more than 30 minutes from the outage's start, at a Manual Switching Time of 60, 30 and 20
	minutes, restoration crews priced and fuse blowing in the costs. '''
    topology = feeder.topology()
    def evaluated(outages, portfolio, engine=zones, settings=None):
        evaluator = model.Evaluator(feeder, customers, outages, engine, costs, 0.07, 20, settings)
        return evaluator.existingResult(), evaluator.evaluate(portfolio, details=True)
    # D1, per-component cases under undergrounding. Two spans of one tree-caused outage both undergrounded leave nothing, and
    # one of two undergrounded leaves the outage as the failure of the other span alone, for the recorded length (with the
    # same extent here, both spans being in one section). Under undergrounding alone the evaluator lists one case or none.
    pair = model.Outage('pair', ['line.l_3030_3035', 'line.l_3035_3036'], 240, 'vegetation', 1.0, 'test')
    both = _portfolio('both', model.LineWork('both', 'underground', ['line.l_3030_3035', 'line.l_3035_3036'], 350, 0, 40, 0, feeder))
    base, result = evaluated([pair], both)
    assert base.outageRows.at['pair', 'weight'] == 1 and base.totals['customer_minutes'] > 0 and result.outageRows.at['pair', 'weight'] == 0 and result.totals['customer_minutes'] == 0
    one = _portfolio('one', model.LineWork('one', 'underground', ['line.l_3030_3035'], 350, 0, 40, 0, feeder))
    base, result = evaluated([pair], one)
    alone = model.Evaluator(feeder, customers, [model.Outage('alone', 'line.l_3035_3036', 240, 'vegetation', 1.0, 'test')], zones, costs, 0.07, 20).existingResult()
    assert result.outageRows.at['pair', 'weight'] == 1 and abs(result.totals['customer_minutes'] - alone.totals['customer_minutes']) < 1e-6 and result.totals['customer_minutes'] > 0
    caseEvaluator = model.Evaluator(feeder, customers, [pair], zones, costs, 0.07, 20)
    assert [(p, v.elements, v.minutes, v.id) for p, v in caseEvaluator.lineWorkCases(pair, one.state(feeder))] == [(1.0, ['line.l_3035_3036'], 240.0, 'pair')]
    assert caseEvaluator.lineWorkCases(pair, both.state(feeder)) == [] and caseEvaluator.lineWorkCases(pair, model.NetworkState(feeder)) == [(1.0, pair)]
    assert pair.variant() is pair and pair.variant(['line.l_3035_3036']).causes == {'line.l_3035_3036': 'vegetation'} and pair.variant(minutes=10).elements == pair.elements
    # Hardening both spans does nothing to the tree-caused pair. On a pair caused by wind, ice and heat on the same spans it acts once for
    # the outage and prevents it 20% of the time (Hardening Effectiveness on Weather), so the outage keeps 0.8 of its weight.
    # Hardening one span of the two leaves the outage as recorded 80% of the time and as the failure of the other span alone
    # 20% of the time, which saves nothing here, both spans being in one section.
    hardPair = _portfolio('hardPair', model.LineWork('hardPair', 'harden', ['line.l_3030_3035', 'line.l_3035_3036'], 40, 0, 30, 0, feeder))
    base, result = evaluated([pair], hardPair)
    assert result.outageRows.at['pair', 'weight'] == 1 and abs(result.totals['customer_minutes'] - base.totals['customer_minutes']) < 1e-9 and result.totals['avoided_cost'] == 0
    wind = model.Outage('wind', ['line.l_3030_3035', 'line.l_3035_3036'], 240, 'wind_ice_heat', 1.0, 'test')
    base, result = evaluated([wind], hardPair)
    assert abs(result.outageRows.at['wind', 'weight'] - 0.8) < 1e-12 and abs(result.totals['customer_minutes'] - 0.8 * base.totals['customer_minutes']) < 1e-6 and abs(result.totals['avoided_cost'] - 0.2 * base.totals['customer_cost']) < 1e-6
    assert [(round(p, 12), v.elements) for p, v in caseEvaluator.lineWorkCases(wind, hardPair.state(feeder))] == [(0.8, ['line.l_3030_3035', 'line.l_3035_3036'])]
    hardOne = _portfolio('hardOne', model.LineWork('hardOne', 'harden', ['line.l_3030_3035'], 40, 0, 30, 0, feeder))
    assert [(round(p, 12), v.elements) for p, v in caseEvaluator.lineWorkCases(wind, hardOne.state(feeder))] == [(0.2, ['line.l_3035_3036']), (0.8, ['line.l_3030_3035', 'line.l_3035_3036'])]
    base, result = evaluated([wind], hardOne)
    assert abs(result.outageRows.at['wind', 'weight'] - 1) < 1e-12 and abs(result.totals['customer_cost'] - base.totals['customer_cost']) < 1e-6
    # Its two ways leave every load out alike, so each interruption adds up to the outage's own times a year, the outage counts
    # as going one way (goesMoreThanOneWay), and its total on the Upgraded circuit tab reads (actual), the Existing circuit
    # tab's total.
    assert not model.goesMoreThanOneWay(wind, result, 5.0) and model.outageTotal(wind, base, result, True, 5.0) == model.outageTotal(wind, base, base, False, 5.0)
    # One draw decides every span a kind covers. Hardening both spans of an outage whose spans failed by wind, ice and heat (a share of
    # 0.2) and by equipment (0.3) spares both 20% of the time and the equipment span alone 10%.
    mixed = model.Outage('mixed', ['line.l_3030_3035', 'line.l_3035_3036'], 240, {'line.l_3030_3035': 'wind_ice_heat', 'line.l_3035_3036': 'equipment'}, 1.0, 'test')
    assert [(round(p, 12), v.elements) for p, v in caseEvaluator.lineWorkCases(mixed, hardPair.state(feeder))] == [(0.1, ['line.l_3030_3035']), (0.7, ['line.l_3030_3035', 'line.l_3035_3036'])]
    # D2, undergrounding a lateral: its momentary outage and its sustained unknown-cause outage are both gone (every cause),
    # the crews and the utility's cost with them.
    lateral = topology.lateralSpans('line.l_3015_3018')
    outage4 = next(e for e in history if e.id == '4')
    blink = model.Outage('blink', 'line.l_3019_3020', 3, 'vegetation', 1.0, 'test')
    bury = _portfolio('bury', model.LineWork('bury', 'underground', lateral, 350, 0, 40, 0, feeder))
    base, result = evaluated([outage4, blink], bury)
    assert outage4.element == 'line.l_3019_3020' and outage4.category == 'unknown' and abs(base.outageRows.at['blink', 'momentary_customers'] - 135) < 1e-9 and base.totals['maifi'] > 0
    assert result.outageRows.at['blink', 'weight'] == 0 and result.totals['maifi'] == 0 and result.outageRows.at['4', 'weight'] == 0 and result.totals['customer_minutes'] == 0
    assert result.totals['utility_crews'] == 0 and abs(base.totals['utility_crews'] - outage4.minutes / 60 * 200 / 3) < 1e-6 and result.totals['utility_cost'] == 0
    assert abs(result.totals['avoided_utility_cost'] - base.totals['utility_cost']) < 1e-9 and base.totals['utility_cost'] > base.totals['utility_crews']
    # D3, hardening. A pole (equipment) failure keeps 0.7 of its weight (Hardening Effectiveness on Equipment, 0.3), the crews
    # with it, and a vehicle's and a tree-caused outage on the hardened unit are untouched.
    unit = topology.lineWorkUnit('line.l_3005_3008')['spans']
    hard = _portfolio('hard', model.LineWork('hard', 'harden', unit, 40, 0, 30, 0, feeder))
    pole = model.Outage('pole', 'line.l_3005_3008', 120, 'equipment', 1.0, 'test')
    base, result = evaluated([pole], hard)
    assert abs(result.outageRows.at['pole', 'weight'] - 0.7) < 1e-12 and abs(result.totals['customer_minutes'] - 0.7 * base.totals['customer_minutes']) < 1e-6 and abs(base.outageRows.at['pole', 'customers'] - 135) < 1e-9
    assert abs(result.totals['utility_crews'] - 0.7 * base.totals['utility_crews']) < 1e-9
    assert evaluated([model.Outage('car', 'line.l_3005_3008', 120, 'vehicle', 1.0, 'test')], hard)[1].outageRows.at['car', 'weight'] == 1
    treeOnUnit = model.Outage('treeOnUnit', 'line.l_3005_3008', 120, 'vegetation', 1.0, 'test')
    base, result = evaluated([treeOnUnit], hard)
    assert result.outageRows.at['treeOnUnit', 'weight'] == 1 and abs(result.totals['customer_minutes'] - base.totals['customer_minutes']) < 1e-9 and base.totals['customer_minutes'] > 0
    # D4, trimming. A tree-caused outage keeps 0.75 of its weight, and a wildlife outage on the trimmed feeder is untouched.
    # Covered conductor keeps half of the wildlife outage and half of a tree-caused one (not a wind, ice and heat one), and covered
    # conductor and trimming together keep 0.5 x 0.75 of the tree-caused one, as of the default run's outage 1. The default model upgrade trimming
    # option's annual cost spreads its up-front cost over the vegetation cost row's life_years, its trim cycle, with no hazard
    # factor anywhere and no hazard-tree option.
    feederSpans = topology.feederUnit('line.l_3030_3035')['spans']
    trimOption = _portfolio('trim', model.LineWork('trim', 'vegetation', feederSpans, 5, 0, 4, 0, feeder))
    tree = model.Outage('tree', 'line.l_3030_3035', 240, 'vegetation', 1.0, 'test')
    base, result = evaluated([tree], trimOption)
    assert abs(result.outageRows.at['tree', 'weight'] - 0.75) < 1e-12 and abs(result.totals['customer_minutes'] - 0.75 * base.totals['customer_minutes']) < 1e-6 and base.totals['customer_minutes'] > 0
    squirrel = model.Outage('squirrel', 'line.l_3030_3035', 90, 'wildlife', 1.0, 'test')
    assert evaluated([squirrel], trimOption)[1].outageRows.at['squirrel', 'weight'] == 1
    coveredOption = _portfolio('covered', model.LineWork('covered', 'covered', topology.lineWorkUnit('line.l_3030_3035')['spans'], 81, 0, 40, 0, feeder))
    assert evaluated([squirrel], coveredOption)[1].outageRows.at['squirrel', 'weight'] == 0.5 and evaluated([tree], coveredOption)[1].outageRows.at['tree', 'weight'] == 0.5
    assert evaluated([model.Outage('gust', 'line.l_3030_3035', 90, 'wind_ice_heat', 1.0, 'test')], coveredOption)[1].outageRows.at['gust', 'weight'] == 1
    base, result = evaluated([tree], _portfolio('coveredTrim', *coveredOption.upgrades, *trimOption.upgrades))
    assert abs(result.outageRows.at['tree', 'weight'] - 0.375) < 1e-12 and abs(result.totals['customer_cost'] - 0.375 * base.totals['customer_cost']) < 1e-6
    # The effectiveness inputs set the shares, so with a Covered Conductor Effectiveness of 0.7 the tree outage keeps 0.3.
    assert abs(model.Evaluator(feeder, customers, [tree], zones, costs, 0.07, 20, effectiveness=model.effectivenessShares(model.readInputs({**model.defaultInputs(), 'coveredConductorEffectiveness': '0.7'})))
        .evaluate(coveredOption, details=True).outageRows.at['tree', 'weight'] - 0.3) < 1e-12
    cycled = {o.name: o for o in model.defaultModelUpgradeOptions(feeder, [tree], base, model.parseCosts(_costsFile(workDir, {'vegetation': '5,ft,0,6,0'})))}
    veg = cycled['Default model upgrade: vegetation on feeder cb_301']
    assert veg.upgrades[0].lifeYears == 6 and abs(veg.annualCost(0.07) - veg.upfront() * model._crf(0.07, 6)) < 1e-6 and {o.upgrades[0].kind for o in cycled.values() if isinstance(o.upgrades[0], model.LineWork)} <= set(model.LINE_WORK)
    # D5, failure rates: each kind cuts the failures of each cause it addresses by its share, permanent and temporary alike
    # (hardening keeps 0.7 of an equipment failure, 0.8 of a wind, ice and heat one and every vehicle one; covered conductor and trimming
    # together keep 0.5 x 0.75 of a tree failure); undergrounding leaves none of the overhead failures, and its cable
    # failures (requires underground) happen only under it, whatever other line work there is.
    rate = lambda outageId, cause, minutes=150.0: model.Outage(outageId, 'line.l_3030_3035', minutes, cause, 0.1, model.RateModel.name)
    coverTrim = _portfolio('coverTrim', model.LineWork('coverTrim', 'covered', ['line.l_3030_3035'], 81, 0, 40, 0, feeder), model.LineWork('coverTrim', 'vegetation', feederSpans, 5, 0, 4, 0, feeder))
    hardSpan = _portfolio('hardSpan', model.LineWork('hardSpan', 'harden', ['line.l_3030_3035'], 40, 0, 30, 0, feeder))
    for outage, portfolio, left in ((rate('e', 'equipment'), hardSpan, 0.7), (rate('w', 'wind_ice_heat', 1.0), hardSpan, 0.8), (rate('v', 'vehicle'), hardSpan, 1.0),
            (rate('t', 'vegetation'), coverTrim, 0.5 * 0.75), (rate('s', 'wildlife', 1.0), coverTrim, 0.5), (rate('u', 'unknown'), one, 0.0)):
        cases = caseEvaluator.lineWorkCases(outage, portfolio.state(feeder))
        assert (cases == [] if left == 0 else (len(cases) == 1 and abs(cases[0][0] - left) < 1e-12 and cases[0][1] is outage)), (outage.id, cases)
    shared = model.Evaluator(feeder, customers, [rate('t', 'vegetation')], zones, costs, 0.07, 20)
    assert abs(shared.evaluate(coverTrim).totals['customer_cost'] - 0.375 * shared.existingResult().totals['customer_cost']) < 1e-6 and shared.existingResult().totals['customer_cost'] > 0
    cable = model.Outage('U-cable', 'line.l_3030_3035', 294, 'vegetation', 0.01, model.RateModel.name, types={'line.l_3030_3035': 'underground_line'}, requires='underground')
    assert caseEvaluator.lineWorkCases(cable, model.NetworkState(feeder)) == [] and caseEvaluator.lineWorkCases(cable, _portfolio('bt', *one.upgrades, *coverTrim.upgrades).state(feeder)) == [(1.0, cable)]
    # The incremental evaluation sees an undergrounded span's cable failures: a generator at a load below the span, in a set
    # built on the undergrounding's Result, is credited for them as in the same set evaluated from scratch.
    belowSpan = sorted(feeder.loadsBelowElement('line.l_3030_3035'))[0]
    cableGenerator = model.BackupDER('cableGenerator', 'generator', belowSpan, 1000, 0, 20, 0, feeder, 'a generator below the undergrounded span', kw=max(1.0, math.ceil(feeder.loads[belowSpan]['peak_kw'])), fuelGal=1000)
    buried = model.Evaluator(feeder, customers, [rate('t', 'vegetation'), cable], zones, costs, 0.07, 20)
    undergrounded = buried.evaluate(one)
    incremental = buried.evaluate(model.UpgradeSet('incremental', one.upgrades + [cableGenerator], trial=True, base=undergrounded, changed=[cableGenerator]))
    scratch = model.Evaluator(feeder, customers, [rate('t', 'vegetation'), cable], zones, costs, 0.07, 20).evaluate(model.UpgradeSet('scratch', one.upgrades + [cableGenerator]))
    assert scratch.totals['customer_cost'] < undergrounded.totals['customer_cost'] and abs(incremental.totals['customer_cost'] - scratch.totals['customer_cost']) < 1e-6, (incremental.totals['customer_cost'], scratch.totals['customer_cost'])
    # D6, animal guards. A recorded wildlife outage of the guarded service transformer keeps 0.2 of its weight (Animal Guard
    # Effectiveness, 0.8), its equipment outage and another transformer's wildlife outage are untouched, and a failure-rate
    # wildlife failure of the transformer keeps 0.2 of its rate. A guard changes only the groups that fail its transformer,
    # so evaluating it on the existing circuit's other groups gives what simulating every group does.
    guard = _portfolio('guard', model.AnimalGuard('guard', 'animal_guard', 'transformer.t_3052', 300, 0, 15, 0, feeder))
    nest = model.Outage('nest', 'transformer.t_3052', 90, 'wildlife', 1.0, 'test', types={'transformer.t_3052': 'service_transformer'})
    worn = model.Outage('worn', 'transformer.t_3052', 90, 'equipment', 1.0, 'test', types={'transformer.t_3052': 'service_transformer'})
    elsewhere = model.Outage('elsewhere', 'transformer.t_2035', 90, 'wildlife', 1.0, 'test', types={'transformer.t_2035': 'service_transformer'})
    base, result = evaluated([nest, worn, elsewhere], guard)
    assert abs(result.outageRows.at['nest', 'weight'] - 0.2) < 1e-12 and result.outageRows.at['worn', 'weight'] == 1 and result.outageRows.at['elsewhere', 'weight'] == 1
    assert abs(result.totals['avoided_cost'] - 0.8 * base.outageRows.at['nest', 'customer_cost']) < 1e-6 and base.outageRows.at['nest', 'customer_cost'] > 0
    rated = model.Outage('R-t_3052', 'transformer.t_3052', 300, 'wildlife', 0.001, model.RateModel.name, types={'transformer.t_3052': 'service_transformer'})
    assert [(round(p, 12), v) for p, v in caseEvaluator.lineWorkCases(rated, guard.state(feeder))] == [(0.2, rated)]
    everyGroup = _FullEvaluator(feeder, customers, [nest, worn, elsewhere], zones, costs, 0.07, 20).evaluate(guard).totals
    assert abs(everyGroup['customer_cost'] - result.totals['customer_cost']) < 1e-9 and model.Evaluator(feeder, customers, [nest, worn, elsewhere], zones, costs, 0.07, 20).affectedGroups(guard.upgrades, guard.state(feeder), base) == {0, 1}
    # D7, overlapping outages that line work prevents only some of the time. A tree outage on feeder 3's branch and a wind, ice and heat
    # outage on feeder 2 at the same time share no load, so with covered conductor and trimming on the first (0.375 left) and
    # hardening on the second (0.8 left) the group's cost is each outage's cost alone times what is left of it, the four
    # combinations of the two outages happening or not adding up. With MAX_GROUP_COMBINATIONS under four the group gets no
    # effectiveness credit, so it costs what the existing circuit does, and the evaluator counts it.
    start = pd.Timestamp('2024-03-01 08:00')
    branch = model.Outage('A', 'line.l_3038_3039', 240, 'vegetation', 1.0, model.HistoryRecord.name, start=start)
    trunkWind = model.Outage('B', 'line.l_2003_2004', 240, 'wind_ice_heat', 1.0, model.HistoryRecord.name, start=start + pd.Timedelta(minutes=30))
    works = _portfolio('works', model.LineWork('works', 'covered', ['line.l_3038_3039'], 81, 0, 40, 0, feeder), model.LineWork('works', 'vegetation', ['line.l_3038_3039'], 5, 0, 4, 0, feeder),
        model.LineWork('works', 'harden', ['line.l_2003_2004'], 40, 0, 40, 0, feeder))
    grouped = model.Evaluator(feeder, customers, [branch, trunkWind], zones, costs, 0.07, 20)
    apart = [model.Evaluator(feeder, customers, [outage], zones, costs, 0.07, 20).existingResult().totals['customer_cost'] for outage in (branch, trunkWind)]
    together = grouped.evaluate(works, details=True)
    assert grouped.groups == [['A', 'B']] and abs(together.totals['customer_cost'] - (0.375 * apart[0] + 0.8 * apart[1])) < 1e-6 and abs(grouped.existingResult().totals['customer_cost'] - sum(apart)) < 1e-6
    assert abs(together.outageRows.at['A', 'weight'] - 0.375) < 1e-12 and abs(together.outageRows.at['B', 'weight'] - 0.8) < 1e-12 and together.totals['uncredited_groups'] == 0 and not grouped.uncredited
    capped = model.Evaluator(feeder, customers, [branch, trunkWind], zones, costs, 0.07, 20)
    capped.MAX_GROUP_COMBINATIONS = 3
    uncredited = capped.evaluate(works)
    assert abs(uncredited.totals['customer_cost'] - sum(apart)) < 1e-6 and uncredited.totals['uncredited_groups'] == 1 and capped.uncredited == {0} and capped.existingResult().totals['uncredited_groups'] == 0
    # B5, temporary faults and the blinks above a fuse. A fuse is added at the head of the overhead lateral l_3015_3018. A
    # recorded sustained outage on its span l_3019_3020 happens as recorded, one case with the lateral out for the recorded
    # length, under the fuse, a new recloser in its place or one above it. Under the fuse the rest of breaker cb_301's zone
    # blinks first, under the recloser above it the rest of that recloser's zone, and under the recloser in its place nobody
    # else, so that recloser avoids the zone's blinks and no sustained interruption.
    fused = _protected(feeder.tree, [('line.l_3015_3018', 'fuse')])
    fusedCustomers = model.Customers(fused, None)
    fusedCosts = model.buildCosts(model.readInputs(model.defaultInputs()), fusedCustomers, fused)
    lateralLoads = set(fused.loadsBelowElement('line.l_3015_3018'))
    trunk = fused.parentElement[fused.up['line.l_3015_3018']]
    fault = model.Outage('f', 'line.l_3019_3020', 120, 'unknown', 1.0, 'test')
    fusedZones = model.ZoneExtent(fused, 60.0)
    assert fusedZones.tieSpareKw == 1000 and lateralLoads
    swap = _portfolio('swap', model.ProtectiveDevice('swap', 'recloser', 'line.l_3015_3018', 30000, 0, 20, 0, fused))
    above = _portfolio('above', model.ProtectiveDevice('above', 'recloser', trunk, 30000, 0, 20, 0, fused))
    zoneLoads, trunkLoads = set(fused.loadsBelowElement('line.cb_301')), set(fused.loadsBelowElement(trunk))
    for state, blinked in ((model.NetworkState(fused), zoneLoads - lateralLoads), (swap.state(fused), set()), (above.state(fused), trunkLoads - lateralLoads)):
        cases = fusedZones.outcomes(fault, state)
        assert len(cases) == 1 and cases[0][0] == 1 and cases[0][1] is fault and cases[0][2].minutes == {**{l: model.BLINK_MINUTES for l in blinked}, **{l: 120.0 for l in lateralLoads}}, cases
    assert lateralLoads < trunkLoads < zoneLoads
    swapEvaluator = model.Evaluator(fused, fusedCustomers, [fault], fusedZones, fusedCosts, 0.07, 20)
    swapped, fusedBase = swapEvaluator.evaluate(swap, details=True), swapEvaluator.existingResult()
    assert swapped.outageRows.at['f', 'momentary_customers'] == 0 and abs(swapped.outageRows.at['f', 'customers'] - len(lateralLoads)) < 1e-9 and swapped.totals['maifi'] == 0
    assert abs(fusedBase.outageRows.at['f', 'momentary_customers'] - len(zoneLoads - lateralLoads)) < 1e-9 and swapped.totals['avoided_cost'] > 0 and abs(swapped.totals['customer_minutes'] - fusedBase.totals['customer_minutes']) < 1e-9
    # The lateral recloser in a busy fuse's place: fifteen sustained outages in three years (five a year) make the option;
    # fourteen do not. The recorded sustained outages happen as recorded, so it changes no sustained interruption here and
    # ends the blinks the fuse's outages gave the rest of cb_301's zone.
    repeated = lambda count: [model.Outage(f'rep{k}', 'line.l_3019_3020', 120, 'unknown', 1 / 3, model.HistoryRecord.name, start=pd.Timestamp('2023-01-01') + pd.Timedelta(days=30 * k)) for k in range(count)]
    def optionNames(outages):
        evaluator = model.Evaluator(fused, fusedCustomers, outages, fusedZones, fusedCosts, 0.07, 20)
        return {o.name: o for o in model.defaultModelUpgradeOptions(fused, outages, evaluator.existingResult(), model.parseCosts(bundledFile(model.DEFAULT_COSTS)))}, evaluator
    busy, busyEvaluator = optionNames(repeated(15))
    assert 'Default model upgrade: recloser at l_3015_3018' in busy and 'in place of the fuse' in busy['Default model upgrade: recloser at l_3015_3018'].description and 'clears 5.0 sustained outages a year' in busy['Default model upgrade: recloser at l_3015_3018'].description
    assert 'Default model upgrade: fuse at l_3015_3018' not in busy and 'Default model upgrade: recloser at l_3015_3018' not in optionNames(repeated(14))[0]
    busyResult = busyEvaluator.evaluate(busy['Default model upgrade: recloser at l_3015_3018'])
    assert abs(busyResult.totals['saifi'] - busyEvaluator.existingResult().totals['saifi']) < 1e-12 and busyResult.totals['maifi'] == 0
    # B6, the tie capacity test. The tests' user tie, with the Spare Capacity of Ties' 1,000 kW, picks up the loads beyond cb_202
    # (about 280 kW, twice that when a crew closes the tie). With less than their load to spare it restores nothing through
    # it, with a note that names the load, and the power-flow engine refuses it before any power flow. The circuit's own ties
    # take the same input.
    tie2 = model.Outage('t2', 'line.l_2003_2004', 300, 'wind_ice_heat', 1.0, 'test')
    kw = sum(feeder.loads[l]['peak_kw'] for l in beyond)
    assert 200 < kw < 500 and all(zones.status(tie2, candidates['Feeder 2 to 3 tie'].state(feeder)).minutes[l] == 120 for l in beyond)
    small = model.ZoneExtent(feeder, 60.0, tieSpareKw=math.floor(kw) - 1)
    status = small.status(tie2, candidates['Feeder 2 to 3 tie'].state(feeder))
    assert all(status.minutes[l] == 300 for l in beyond) and any(f'{len(beyond)} loads below cb_202' in note and 'at peak, counted 2 times for cold-load pickup since the restoration comes more '
        'than 30 minutes after the outage starts, exceed its' in note for note in status.notes), status.notes
    dated = model.Outage('t3', 'line.l_2003_2004', 300, 'wind_ice_heat', 1.0, 'test', start=pd.Timestamp('2024-03-01 08:00'))
    assert any("at the outage's start, counted 2 times" in note for note in small.status(dated, candidates['Feeder 2 to 3 tie'].state(feeder)).notes)
    flow = model.PowerFlowExtent(feeder, workDir, 60.0, tieSpareKw=math.floor(kw) - 1)
    assert all(flow.status(tie2, candidates['Feeder 2 to 3 tie'].state(feeder)).minutes[l] == 300 for l in beyond) and flow.runs == 0
    restored = model.PowerFlowExtent(feeder, workDir, 60.0).status(tie2, candidates['Feeder 2 to 3 tie'].state(feeder))
    assert all(restored.minutes[l] == 120 for l in beyond)
    assert all(model.ZoneExtent(tied, 60.0).status(tie2, model.NetworkState(tied)).minutes[l] == 120 for l in beyond) and all(model.ZoneExtent(tied, 60.0, tieSpareKw=100).status(tie2, model.NetworkState(tied)).minutes[l] == 300 for l in beyond)
    # Cold-load pickup in the capacity test. With 1.5 times the branch's load to spare, the tie restores nothing when the
    # restoration comes more than 30 minutes after the outage starts, since the branch comes back at twice its load, whether a
    # crew closes the tie, at 120 minutes, or a crew opens cb_202 before the remote-controlled tie closes, which would restore
    # it at 62, and restores the branch in 4 minutes with both switches remote controlled, at its normal load. The same holds
    # for the circuit's own tie with that capacity, by crew on the existing circuit.
    middle, middleZones = candidates['Feeder 2 to 3 tie'], model.ZoneExtent(feeder, 60.0, tieSpareKw=round(1.5 * kw))
    middleKey = middle.state(feeder).ties[-1]
    middleTieRemote = model.TieRemoteControl('m', 'automation', None, 15000, 0, 15, 0, feeder, 'remote control of the tie', tieKey=middleKey['key'], buses=middleKey['vertices'], minutes=2.0)
    middleRemote = _portfolio('middle remote', *middle.upgrades, middleTieRemote, model.Automation('m', 'automation', 'line.cb_202', 15000, 0, 15, 0, feeder, 'remote control of cb_202', minutes=2.0))
    for crewed in (middle, _portfolio('middle tie remote', *middle.upgrades, middleTieRemote)):
        coldStatus = middleZones.status(tie2, crewed.state(feeder))
        assert all(coldStatus.minutes[l] == 300 for l in beyond) and any(f'their {kw:,.1f} kW at peak, counted 2 times for cold-load pickup since the restoration comes more than 30 '
            'minutes after the outage starts' in note for note in coldStatus.notes), coldStatus.notes
    assert all(middleZones.status(tie2, middleRemote.state(feeder)).minutes[l] == 4 for l in beyond) and model.COLD_LOAD_FACTOR == 2
    assert all(model.ZoneExtent(tied, 60.0, tieSpareKw=1.5 * kw).status(tie2, model.NetworkState(tied)).minutes[l] == 300 for l in beyond)
    # Whether a restoration is cold depends on its time alone, more than 30 minutes from the outage's start, whoever works the
    # switches. A tie inside feeder 2 from bus2026, below cb_203, to bus2001, with remote control of its own switch and of
    # cb_203, picks up the 27 loads below cb_203, 253.8 kW at the outage's start, in a 300-minute outage of l_2013_2019 once
    # a crew has opened cb_202, at 60 minutes, so they count twice. With 1,000 kW to spare it restores them at 60 minutes,
    # cold, and with 381 kW it restores nothing, since 507.6 kW counted twice exceed it. At a Manual Switching Time of 20
    # minutes the crew's single step brings them back at 20 minutes, at their normal load, so the 381 kW suffice, and at 30
    # minutes too, since only more than 30 minutes is cold.
    loopRows = ('1,A normally open tie inside feeder 2 from bus2026 to bus2001,tie,bus2026,bus2001,\n1,,remote_control,bus2026,bus2001,\n'
        '1,remote control of cb_203,remote_control,bus2021,bus2026,\n')
    loop = model.Outage('loop', 'line.l_2013_2019', 300, 'equipment', 1.0, model.HistoryRecord.name, start=pd.Timestamp('2025-06-10 08:00'))
    below203 = feeder.loadsBelowElement('line.cb_203')
    assert len(below203) == 27 and round(sum(feeder.loadKw(l, model._hourOfYear(loop.start)) for l in below203), 1) == 253.8
    coldTimes = {}
    for spare in (1000, 381):
        for manual in (60.0, 30.0, 20.0):
            looped = _candidates(feeder, workDir, loopRows)['custom user upgrade 1'].state(feeder)
            engine = model.ZoneExtent(feeder, manual, tieSpareKw=spare)
            loopPlan, loopStatus = engine.plan('line.l_2013_2019', looped, hour=model._hourOfYear(loop.start)), engine.status(loop, looped)
            coldTimes[(spare, manual)] = ({loopStatus.minutes[l] for l in below203}, set(loopPlan['tieCold'].values()), [note for note in loopStatus.notes if 'cannot pick up' in note])
    assert coldTimes == {(1000, 60.0): ({60.0}, {True}, []), (1000, 30.0): ({30.0}, {False}, []), (1000, 20.0): ({20.0}, {False}, []), (381, 60.0): ({300.0}, set(), ['Tie tie_bus2026_bus2001 '
        'cannot pick up the 27 loads below cb_203, since their 253.8 kW at the outage\'s start, counted 2 times for cold-load pickup since the restoration comes more than 30 minutes '
        'after the outage starts, exceed its 381 kW of spare capacity.']), (381, 30.0): ({30.0}, {False}, []), (381, 20.0): ({20.0}, {False}, [])}, coldTimes
    # Restoration plans are kept per start hour.
    tiedEngine = model.ZoneExtent(tied, 60.0)
    tiedState = model.NetworkState(tied)
    tiedEngine.status(tie2, tiedState)
    tiedEngine.status(dated, tiedState)
    assert {key[2] for key in tiedState.cache} == {None, model._hourOfYear(dated.start)}
    # B7, restoration crews: each manual switching step that restores loads before the repair is a crew trip at the crew rate
    # for the manual switching time ($200 at the defaults), a utility cost the remote control of the switch avoids.
    upstream = model.Outage('up', 'line.l_2026_2027', 300, 'wind_ice_heat', 0.5, 'test')
    base, result = evaluated([upstream], candidates['Automate feeder switches'])
    assert abs(base.totals['utility_restoration'] - 0.5 * 200) < 1e-9 and result.totals['utility_restoration'] == 0 and abs(result.totals['avoided_utility_cost'] - (base.totals['utility_cost'] - result.totals['utility_cost'])) < 1e-9
    assert abs(base.totals['utility_cost'] - base.totals['utility_margin'] - base.totals['utility_crews'] - base.totals['utility_restoration'] - base.totals['utility_materials'] - base.totals['credit_cost']) < 1e-9
    assert abs(base.outageRows.at['up', 'utility_cost'] - (base.totals['utility_cost'] / 0.5)) < 1e-9
    # B8, fuse blowing: a recorded blink below a new lateral fuse blows it, so the lateral is out for the manual switching
    # time (sustained) with a crew trip to replace it, and the rest of the feeder no longer blinks; under fuse saving the new
    # fuse changes nothing for the blink.
    blink = model.Outage('blink', 'line.l_3019_3020', 2, 'vegetation', 1.0, 'test')
    lateralFuse = _portfolio('lateralFuse', model.ProtectiveDevice('lateralFuse', 'fuse', 'line.l_3015_3018', 3000, 0, 20, 0, feeder))
    base, saving = evaluated([blink], lateralFuse)
    _, blowing = evaluated([blink], lateralFuse, model.ZoneExtent(feeder, 60.0, fuseBlowing=True))
    lateral = feeder.loadsBelowElement('line.l_3015_3018')
    assert saving.totals['customer_cost'] == base.totals['customer_cost'] and abs(base.outageRows.at['blink', 'momentary_customers'] - len(feeder.loadsBelowElement('line.cb_301'))) < 1e-9
    assert blowing.outageRows.at['blink', 'momentary_customers'] == 0 and abs(blowing.outageRows.at['blink', 'customers'] - len(lateral)) < 1e-9 and abs(blowing.totals['saidi'] - 60 * len(lateral) / customers.total) < 1e-9
    assert blowing.totals['utility_restoration'] == 200 and blowing.totals['utility_crews'] == 0 and base.totals['utility_restoration'] == 0


def _testShortcut(feeder, tied, customers, candidates, costs, workDir):
    ''' The search's shortcut on circuits with a tie (Evaluator.affectedGroups). A device or automation trial built on a
	portfolio's Result simulates only the groups the rule names, and every other group's outages come out exactly as
	simulating them again gives, so the trial's totals equal those of simulating every group. It is checked for reclosers,
	switches with remote control, the remote control of a switch, a removal and a swap at many sites, with the tie as the
	circuit's own and as an installed custom user upgrade, manual and remote controlled, in protection zones, downstream and
	under fuse blowing. A switch between an outage and the tie end, which the outage's way to the source does not pass,
	changes that outage, and so does the remote control of a switch beyond a manual one, through the first stage of the
	restoration, and so do a recloser and an undergrounding that stop the breaker above them reclosing, and the rule still
	leaves most groups out. With a fault study, a one-phase recloser added above a tie's end of the circuit's own, or a fuse
	added below that recloser, which sets its pickup, changes whether the recloser refuses a restoration through the tie, so
	the trial changes every group. '''
    topology = feeder.topology()
    lines = [f for f in topology.order if feeder.elements[f]['type'] == 'line' and feeder.loadsBelowElement(f)]
    start = pd.Timestamp('2024-01-01 08:00')
    day = lambda days, minutes=0: start + pd.Timedelta(days=days, minutes=minutes)
    # Sustained outages on every eighth line with loads below it and on feeder 2's trunk between cb_202 and the tie end,
    # blinks on four lines, a service transformer's failure on feeder 2 and two outages whose times overlap, so one group.
    service = next(f for f in topology.order if feeder.isServiceTransformer(f) and feeder.isBelow(feeder.up[f], feeder.down['line.cb_202'][0]))
    outages = [model.Outage(f's{k}', f, 240, 'vegetation', 0.5, 'test', start=day(k)) for k, f in enumerate(lines[::8] + ['line.l_2013_2019', 'line.l_2019_2021'])]
    outages += [model.Outage(f'b{k}', f, 2, 'wildlife', 0.5, 'test', start=day(200 + k)) for k, f in enumerate(lines[3::60])]
    outages += [model.Outage('x', service, 180, 'equipment', 0.5, 'test', start=day(300)), model.Outage('o1', 'line.l_2003_2004', 300, 'wind_ice_heat', 0.5, 'test', start=day(310)),
        model.Outage('o2', 'line.l_3030_3035', 120, 'wind_ice_heat', 0.5, 'test', start=day(310, 60))]
    # The sites are every sixth such line, every switch and every line on a tie end's way to the source.
    tieWay = set(feeder.pathUp(feeder.parentElement['bus2026'])) | set(feeder.pathUp(feeder.parentElement['bus3001']))
    sites = [f for f in lines if f in set(lines[::6]) or feeder.devices.get(f) == 'switch' or f in tieWay]
    def same(a, b):
        # Everything of a LoadStatus that the evaluator reads.
        return (sorted(a.rows), a.notes, a.device, a.vertexOut, a.tieFar, a.devices, a.trips, a.lends) == (sorted(b.rows), b.notes, b.device, b.vertexOut, b.tieFar, b.devices, b.trips, b.lends)
    def check(circuit, engine, installed, extra=()):
        # The portfolio the trials are built on holds the installed upgrades with the extra ones, a recloser on the tie end's
        # way up and a switch.
        picked = [model.ProtectiveDevice('p', 'recloser', 'line.l_2002_2003', 30000, 0, 30, 0, circuit), model.ProtectiveDevice('p', 'switch', 'line.l_3030_3035', 8000, 0, 30, 0, circuit)]
        installed = list(installed) + list(extra)
        basePortfolio = model.UpgradeSet('base', installed + picked)
        baseState = basePortfolio.state(circuit)
        trials = []
        for site in sites:
            held = baseState.devices.get(site)
            if held is None:
                trials.append([model.ProtectiveDevice('t', 'recloser', site, 30000, 0, 30, 0, circuit)])
                trials.append([model.Automation('t', 'automation', site, 15000, 0, 15, 0, circuit, minutes=2.0), model.ProtectiveDevice('t', 'switch', site, 8000, 0, 30, 0, circuit)])
            elif held == 'switch':
                trials.append([model.Automation('t', 'automation', site, 15000, 0, 15, 0, circuit, minutes=2.0)])
        evaluator = model.Evaluator(circuit, customers, outages, engine, costs, 0.07, 20)
        full = _FullEvaluator(circuit, customers, outages, engine, costs, 0.07, 20)
        base = evaluator.evaluate(basePortfolio)
        swap = model.ProtectiveDevice('t', 'recloser', 'line.l_3030_3035', 30000, 0, 30, 0, circuit)
        # Each trial is (its upgrades, the changed ones). The additions come first, then the removal of the recloser and the
        # swap of the switch for a recloser.
        cases = [(installed + picked + changed, changed) for changed in trials] + [(installed + picked[1:], picked[:1]), (installed + picked[:1] + [swap], [swap, picked[1]])]
        simulated = 0
        for n, (upgrades, changed) in enumerate(cases):
            trial = model.UpgradeSet(f'trial {n}', upgrades, trial=True, base=base, changed=changed)
            state = trial.state(circuit)
            affected = evaluator.affectedGroups(changed, state, evaluator.withGroups(base))
            simulated += len(affected)
            for i, group in enumerate(evaluator.groups):
                if i not in affected:
                    for outageId in group:
                        outage = evaluator.outages.byId[outageId]
                        assert same(engine.status(outage, state), engine.status(outage, baseState)), (engine.name, [m.kind for m in changed], changed[0].component, outageId)
            if n % 7 == 0 or n >= len(trials):
                a, b = evaluator.evaluate(trial).totals, full.evaluate(model.UpgradeSet(f'full {n}', upgrades)).totals
                assert all(abs((a[k] or 0) - (b[k] or 0)) <= 1e-6 * max(1.0, abs(b[k] or 0)) for k in b), (engine.name, n)
        assert simulated < 0.5 * len(cases) * len(evaluator.groups), (simulated, len(cases), len(evaluator.groups))
        return evaluator, base, baseState
    check(tied, model.ZoneExtent(tied, 60.0), [])
    check(feeder, DownstreamExtent(feeder, 60.0), list(candidates['Feeder 2 to 3 tie'].upgrades))
    check(feeder, model.ZoneExtent(feeder, 60.0, fuseBlowing=True), list(candidates['Feeder 2 to 3 tie'].upgrades))
    engine = model.ZoneExtent(feeder, 60.0)
    evaluator, base, baseState = check(feeder, engine, list(candidates['Feeder 2 to 3 tie'].upgrades))
    # A switch at l_2019_2021 cuts the part of the circuit below it out of the faulted section of an outage on l_2013_2019,
    # and the tie brings that part back, the lateral l_2021_2022 among it, in two steps of the manual switching time instead
    # of the repair. The outage's way to the source does not pass the switch, so only the tie part of the rule names it.
    upstream = next(e for e in outages if e.elements == ['line.l_2013_2019'])
    group = next(i for i, g in enumerate(evaluator.groups) if upstream.id in g)
    switch = [model.ProtectiveDevice('t', 'switch', 'line.l_2019_2021', 8000, 0, 30, 0, feeder)]
    state = model.UpgradeSet('switch', base.portfolio.upgrades + switch).state(feeder)
    lateral = feeder.loadsBelowElement('line.l_2021_2022')
    before, after = engine.status(upstream, baseState).minutes, engine.status(upstream, state).minutes
    assert group in evaluator.affectedGroups(switch, state, evaluator.withGroups(base)) and group not in evaluator.pathIn['line.l_2019_2021']
    assert lateral and all(before[l] == 240 and after[l] == 120 for l in lateral), (before, after)
    # With the tie remote controlled and that switch picked, the remote control of cb_203, beyond the manual switch, lets the
    # first stage of the outage's restoration open cb_203 and close the tie, so the loads below cb_203 come back in 4 minutes
    # instead of 62. Neither the outage's way to the source nor its faulted section, which ends at the manual switch, reaches
    # cb_203, so only the first stage's part of the rule names the outage. Every trial on that portfolio is checked too.
    tieKey = baseState.ties[-1]
    remote = model.TieRemoteControl('r', 'automation', None, 15000, 0, 15, 0, feeder, 'remote control of the tie', tieKey=tieKey['key'], buses=tieKey['vertices'], minutes=2.0)
    evaluator, base, baseState = check(feeder, engine, list(candidates['Feeder 2 to 3 tie'].upgrades) + [remote], switch)
    automation = [model.Automation('t', 'automation', 'line.cb_203', 15000, 0, 15, 0, feeder, 'remote control of cb_203', minutes=2.0)]
    state = model.UpgradeSet('remote', base.portfolio.upgrades + automation).state(feeder)
    below203 = feeder.loadsBelowElement('line.cb_203')
    before, after = engine.status(upstream, baseState).minutes, engine.status(upstream, state).minutes
    assert all(before[l] == 62 and after[l] == 4 for l in below203) and all(before[l] == after[l] == 62 for l in lateral), (before, after)
    assert group in evaluator.affectedGroups(automation, state, evaluator.withGroups(base)) and group not in evaluator.pathIn['line.cb_203']
    assert group not in evaluator.sectionGroups(feeder.up['line.cb_203'], {element for element in state.devices if element != 'line.cb_203'})
    # A recloser at l_3003_3005 leaves cb_301's own zone all cable, so cb_301 stops reclosing (Feeder.recloses), and a
    # temporary fault on l_3001_3003, above the recloser, then locks cb_301 out, feeder 3 out for the manual switching time.
    # The fault's way to the source does not pass the recloser, so only the reclosing part of the rule names the outage, and
    # the trial's totals equal those of simulating every outage.
    flipOutages = [model.Outage('t', 'line.l_3001_3003', 2, 'wildlife', 0.5, 'test', start=day(400)), model.Outage('u', 'line.l_3038_3039', 240, 'vegetation', 0.5, 'test', start=day(401))]
    flipper = [model.ProtectiveDevice('f', 'recloser', 'line.l_3003_3005', 30000, 0, 30, 0, feeder)]
    flipEvaluator, flipFull = (kind(feeder, customers, flipOutages, engine, costs, 0.07, 20) for kind in (model.Evaluator, _FullEvaluator))
    flipState = model.UpgradeSet('flip', flipper).state(feeder)
    assert not flipState.recloses('line.cb_301') and flipEvaluator.reclosingOf(flipEvaluator.existingResult().portfolio)['line.cb_301'] and 0 not in flipEvaluator.pathIn['line.l_3003_3005']
    assert flipEvaluator.affectedGroups(flipper, flipState, flipEvaluator.existingResult()) == {0, 1} and engine.status(flipOutages[0], flipState).minutes == {l: 60.0 for l in feeder.loadsBelowElement('line.cb_301')}
    a, b = flipEvaluator.evaluate(model.UpgradeSet('flip', flipper)).totals, flipFull.evaluate(model.UpgradeSet('flip', flipper)).totals
    assert all(abs((a[k] or 0) - (b[k] or 0)) <= 1e-6 * max(1.0, abs(b[k] or 0)) for k in b), (a, b)
    # The spans a portfolio undergrounds count as cable in the 80% rule (NetworkState.cable). Burying every overhead span of
    # cb_301's own zone but the shortest takes the zone past 80% cable, so cb_301 stops reclosing, and a temporary fault on
    # that span locks it out, feeder 3 out for the manual switching time. The fault is on no span the undergrounding buries,
    # so only the reclosing part of the rule names it, and the trial's totals equal those of simulating every outage.
    zoneOverhead = sorted((f for f in topology.zones['line.cb_301'] if topology.isSpan(f) and feeder.componentType(f) == 'overhead_line'), key=lambda f: (feeder.lengthFeet(f), f))
    burying = [model.LineWork('u', 'underground', zoneOverhead[1:], 100, 0, 40, 0, feeder)]
    buryOutages = [model.Outage('t', zoneOverhead[0], 2, 'wildlife', 0.5, 'test', start=day(400)), model.Outage('u', 'line.l_3038_3039', 240, 'vegetation', 0.5, 'test', start=day(401))]
    buryEvaluator, buryFull = (kind(feeder, customers, buryOutages, engine, costs, 0.07, 20) for kind in (model.Evaluator, _FullEvaluator))
    buryState = model.UpgradeSet('bury', burying).state(feeder)
    assert feeder.cableShare('line.cb_301', buryState.devices, buryState.cable()) >= model.UNDERGROUND_SHARE > feeder.cableShare('line.cb_301', buryState.devices)
    assert not buryState.recloses('line.cb_301') and model.NetworkState(feeder).recloses('line.cb_301') and 0 in buryEvaluator.affectedGroups(burying, buryState, buryEvaluator.existingResult())
    assert engine.status(buryOutages[0], buryState).minutes == {l: 60.0 for l in feeder.loadsBelowElement('line.cb_301')}
    a, b = buryEvaluator.evaluate(model.UpgradeSet('bury', burying)).totals, buryFull.evaluate(model.UpgradeSet('bury', burying)).totals
    assert all(abs((a[k] or 0) - (b[k] or 0)) <= 1e-6 * max(1.0, abs(b[k] or 0)) for k in b), (a, b)
    # A cutout-mounted recloser the model sets on one or two phases refuses a tie restoration whose load it cannot carry, by
    # pickups the protective devices below it set (ProtectionRules.refuses), so with a fault study a trial that adds one, or
    # adds a protective device below one, with a tie end below it changes every group, though no outage's way to the source
    # passes its site. On iowa240 with a normally open single-phase line of its own from bus3122 to bus2048 and a recloser at
    # l_3118_3119, a recloser added at l_2044_2045 refuses the restoration of the 12 loads below l_3118_3119 in an outage on
    # l_3076_3077 on feeder 3, so they stay out the 300 minutes instead of 120, and a fuse added at l_2045_2047, below both,
    # raises that recloser's phase pickup to 80 A, so they come back at 120. Each trial's totals equal those of simulating
    # every outage.
    plain = dssConvert.omdToTree(str(Path(omf.omfDir, 'static', 'publicFeeders', model.DEFAULT_FEEDER + '.omd')))
    lateralTied = model.Feeder(plain + [{'!CMD': 'new', 'object': 'line.tie_3122_2048', 'bus1': 'bus3122.2', 'bus2': 'bus2048.2', 'phases': '1', 'length': '500', 'units': 'ft',
        'linecode': 'ug_1p_type2', 'enabled': 'false'}])
    lateralEngine = model.PowerFlowExtent(lateralTied, workDir, 60.0)
    lateralEngine.checkCircuit()
    lateralTied.protection = model.ProtectionRules(lateralTied, lateralEngine.faultStudy(0.025))
    lateralCustomers = model.Customers(lateralTied, None)
    lateralCosts = model.buildCosts(model.readInputs(model.defaultInputs()), lateralCustomers, lateralTied)
    lateralOutages = [model.Outage('l', 'line.l_3076_3077', 300, 'equipment', 0.5, 'test', start=day(0)), model.Outage('t', 'line.l_2003_2004', 240, 'vegetation', 0.5, 'test', start=day(30)),
        model.Outage('f', 'line.l_1002_1004', 240, 'vegetation', 0.5, 'test', start=day(60))]
    lateral = lateralTied.loadsBelowElement('line.l_3118_3119')
    def piece(kind, element):
        return model.ProtectiveDevice('t', kind, element, 30000, 0, 30, 0, lateralTied, kind)
    for baseParts, added, before, after in (([piece('recloser', 'line.l_3118_3119')], piece('recloser', 'line.l_2044_2045'), 120.0, 300.0),
            ([piece('recloser', 'line.l_3118_3119'), piece('recloser', 'line.l_2044_2045')], piece('fuse', 'line.l_2045_2047'), 300.0, 120.0)):
        totals = []
        for kind in (model.Evaluator, _FullEvaluator):
            lateralEvaluator = kind(lateralTied, lateralCustomers, lateralOutages, lateralEngine, lateralCosts, 0.07, 20)
            lateralBase = lateralEvaluator.evaluate(model.UpgradeSet('base', baseParts), details=True)
            trial = model.UpgradeSet('trial', baseParts + [added], trial=True, base=lateralBase, changed=[added])
            totals.append(lateralEvaluator.evaluate(trial).totals)
            if kind is model.Evaluator:
                trialState, baseState = trial.state(lateralTied), lateralBase.portfolio.state(lateralTied)
                assert lateralEvaluator.affectedGroups([added], trialState, lateralBase) == {0, 1, 2} and 0 not in lateralEvaluator.pathIn.get(added.component, set())
                assert {lateralEngine.status(lateralOutages[0], baseState).minutes[l] for l in lateral} == {before} and {lateralEngine.status(lateralOutages[0], trialState).minutes[l] for l in lateral} == {after}
        assert all(abs((totals[0][k] or 0) - (totals[1][k] or 0)) <= 1e-6 * max(1.0, abs(totals[1][k] or 0)) for k in totals[1]), totals


def _testSearchRules(feeder, customers, history, candidates, zones, costs, remoteTie, workDir):
    ''' The search rules: the Benefit/Cost Floor as the stop rule (1,000 picks nothing, 1 picks options that pay for
	themselves, a floor under 1 goes on into options that do not); line work on a span, one measure of each kind,
	undergrounding excluding hardening and covered conductor and swapped in for one of them, while hardening, covered
	conductor and trimming combine; two mixes of remote control of a tie, one swapped in for the other, and installed
	options (the custom user upgrades) first, credited first, never swapped out, and alone when there is no menu; options told
	apart by content, so an option generated again finds the cached result; the menu rebuilt after each pick (a chosen
	recloser splits a zone, and the new zone's line-work unit and the swap alternatives at the taken sites appear), the
	first step's generated options below the floor leaving the search and later ones tried from the next step on; the greedy
	log, with the removal pass after the search (a pick a later pick made useless dropped, one pick a round, never a custom user
	upgrade, the credits worked out again, and a line-work pick named after a zone that is gone renamed by where its
	spans are), a trim shrunk by a later undergrounding of some of its spans; and each zone's own indices and the zones each
	option sits in. '''
    topology = feeder.topology()
    costTable = model.parseCosts(bundledFile(model.DEFAULT_COSTS))
    everything = list(candidates.values())
    evaluator = model.Evaluator(feeder, customers, history, zones, costs, 0.07, 20)
    # The floor: 1,000 picks nothing; 1 picks the options that pay for themselves; a floor near 0 goes on into the
    # options whose marginal ratio is under 1 (the civic generator), and stops before a ratio under the floor.
    assert model.search(model.GreedySearch(floor=1000), evaluator, everything) == ([], [])
    stepsAt1 = model.search(model.GreedySearch(floor=1), evaluator, everything)[1]
    assert stepsAt1 and [(s['added'], s['replaced']) for s in stepsAt1] == [(s['added'], s['replaced']) for s in model.search(model.GreedySearch(), evaluator, everything)[1]]
    assert all(s['marginal_benefit_cost_ratio'] is None or s['marginal_benefit_cost_ratio'] >= 1 for s in stepsAt1) and all(s['options_tried'] > 0 for s in stepsAt1)
    stepsLow = model.search(model.GreedySearch(floor=0.001), evaluator, everything)[1]
    assert len(stepsLow) > len(stepsAt1) and [s['added'] for s in stepsLow[:len(stepsAt1)]] == [s['added'] for s in stepsAt1] and 0.001 <= stepsLow[-1]['marginal_benefit_cost_ratio'] < 1, stepsLow
    top = stepsAt1[0]['marginal_benefit_cost_ratio']
    # (the step's ratio is rounded to three decimals, so the floor just under it sits a rounding's width below)
    assert len(model.search(model.GreedySearch(floor=top + 1), evaluator, everything)[1]) == 0 and model.search(model.GreedySearch(floor=top - 0.001), evaluator, everything)[1][0]['added'] == stepsAt1[0]['added']
    # Line work on one span. On the overhead lateral l_3015_3018 are a wind, ice and heat, a tree and a wildlife outage (0.1, 0.1 and
    # 0.11 a year), and the three construction kinds are priced by input_defaultCosts.csv ($3,216, $6,513 and $10,883 a
    # year on the 1,072-foot lateral, undergrounding priced as if its first span were two-phase, so that it holds two parts,
    # one per phase count, and is still one measure). These search rules are checked with line work that stops what it
    # addresses outright (every effectiveness share 1, stopping), so hardening stops the wind, ice and heat outage, covered
    # conductor the tree and wildlife ones, undergrounding all three. Hardening and covered conductor combine, so the search
    # takes hardening first (the best ratio alone), then covered conductor beside it (the tree and wildlife outages for its
    # own yearly cost, more than the undergrounding swap would give for the difference), and then undergrounding, which
    # excludes both, can be swapped for neither of the two (it clashes with two chosen options), so the search ends with
    # nothing left to avoid.
    lateral = topology.lateralSpans('line.l_3015_3018')
    feederSpans = topology.feederUnit('line.l_3015_3018')['spans']
    faults = {'wind': model.Outage('wind', 'line.l_3019_3020', 240, 'wind_ice_heat', 0.1, 'test'), 'tree': model.Outage('tree', 'line.l_3019_3020', 120, 'vegetation', 0.1, 'test'),
        'squirrel': model.Outage('squirrel', 'line.l_3019_3020', 120, 'wildlife', 0.11, 'test')}
    priced = lambda row: (costTable.at[row, 'unit_cost'], 0, costTable.at[row, 'life_years'], 0)
    work = {'underground': _portfolio('underground', model.LineWork('underground', 'underground', lateral[:1], *priced('underground_2_phase'), feeder, where='lateral l_3015_3018'),
        model.LineWork('underground', 'underground', lateral[1:], *priced('underground_1_phase'), feeder, where='lateral l_3015_3018')),
        **{kind: _portfolio(kind, model.LineWork(kind, kind, lateral, *priced(kind), feeder, where='lateral l_3015_3018')) for kind in ('harden', 'covered')}}
    assert [round(work[kind].annualCost(0.07)) for kind in ('harden', 'covered', 'underground')] == [3216, 6513, 10883] and round(sum(feeder.lengthFeet(s) for s in lateral)) == 1072
    stopping = {kind: dict.fromkeys(causes, 1.0) for kind, causes in model.effectivenessShares().items()}
    unitEvaluator = model.Evaluator(feeder, customers, list(faults.values()), zones, costs, 0.07, 20, effectiveness=stopping)
    alone = {kind: unitEvaluator.evaluate(p).totals['benefit_cost_ratio'] for kind, p in work.items()}
    unitSearch = model.GreedySearch()
    greedy, steps = model.search(unitSearch, unitEvaluator, list(work.values()))
    assert [(s['added'], s['replaced']) for s in steps] == [('harden', ''), ('covered', '')] and max(alone, key=alone.get) == 'harden', (steps, alone)
    assert sorted(m.kind for m in greedy[0].portfolio.upgrades) == ['covered', 'harden'] and all(s['marginal_benefit_cost_ratio'] >= 1 for s in steps) and greedy[0].totals['customer_cost'] == 0
    assert not any({'underground', 'harden'} <= {k[1] for k in key if k[0] == 'LineWork'} or {'underground', 'covered'} <= {k[1] for k in key if k[0] == 'LineWork'} for key in unitEvaluator.cache), 'a trial held undergrounding with work it excludes'
    assert [(row['option'], row['replaced'], row['verdict']) for row in unitSearch.log if row['step'] == 2] == [('underground', 'harden', 'tried, not the best'), ('harden', '', 'skipped: already chosen'), ('covered', '', 'accepted')]
    assert [(row['option'], row['verdict'], row['detail']) for row in unitSearch.log if row['step'] == 3][0] == ('underground', 'skipped: unit rule', 'cannot be swapped for harden and covered')
    # With undergrounding chosen first, hardening on its spans is tried only as a swap for it, and trimming the feeder is not
    # held back by it; the clash rule by itself.
    workSpans = lambda name: {kind: work[name].lineWorkSpans((kind,)) for kind in model.LINE_WORK}
    trimSpans = {kind: (set(feederSpans) if kind == 'vegetation' else set()) for kind in model.LINE_WORK}
    assert model.GreedySearch.lineWorkClash(workSpans('harden'), workSpans('underground')) and model.GreedySearch.lineWorkClash(workSpans('covered'), workSpans('underground')) and model.GreedySearch.lineWorkClash(workSpans('underground'), workSpans('underground'))
    assert not model.GreedySearch.lineWorkClash(trimSpans, workSpans('underground')) and model.GreedySearch.lineWorkClash(trimSpans, trimSpans) and not model.GreedySearch.lineWorkClash(workSpans('harden'), workSpans('covered'))
    undergroundFirst = model.GreedySearch()
    underEvaluator = model.Evaluator(feeder, customers, [faults['tree'], faults['squirrel']], zones, costs, 0.07, 20, effectiveness=stopping)
    steps = model.search(undergroundFirst, underEvaluator, [work['underground'], work['harden']])[1]
    assert steps[0]['added'] == 'underground' and [row['replaced'] for row in undergroundFirst.log if row['step'] == 2 and row['option'] == 'harden'] == ['underground']
    # Two mixes of remote control of one tie exclude each other. Once the tie by crew is chosen, the tie with the remote
    # control of its switch and of cb_202 and cb_203 is tried only as a swap for it, charged the difference (variant).
    tie = candidates['Feeder 2 to 3 tie']
    automatedTie = remoteTie
    variant = model.UpgradeSet('Feeder 2 to 3 tie with remote control', automatedTie.upgrades)
    assert model.GreedySearch.variant(variant, tie) and not model.GreedySearch.variant(tie, model.UpgradeSet('nothing'))
    tieEvaluator = model.Evaluator(feeder, customers, [model.Outage('t2', 'line.l_2003_2004', 300, 'wind_ice_heat', 1.0, 'test')], zones, costs, 0.07, 20)
    tieSearch = model.GreedySearch(floor=0.001)
    steps = model.search(tieSearch, tieEvaluator, [tie, variant])[1]
    assert steps and all(len(c.tieKeys()) == 1 for c in tieSearch.chosen) and len(tieSearch.chosen) == 1 and len(steps) <= 2
    assert all(row['replaced'] in ('', tie.name, variant.name) for row in tieSearch.log) and any(row['replaced'] for row in tieSearch.log if row['step'] == 2)
    # Installed options, the custom user upgrades. The search starts from the circuit with them in, in their order, credits them
    # first, never swaps one out (an option that clashes with one is skipped), and with no menu its result is the installed
    # options alone. On the 13-outage record the tie with remote control goes in first and every trial of the first step is
    # built on it.
    menu = [candidates['Trim feeder 3 branch'], candidates['Recloser on l_3030_3040']]
    installedSearch = model.GreedySearch(installed=[automatedTie])
    found, steps = model.search(installedSearch, evaluator, menu)
    alone = evaluator.evaluate(model.UpgradeSet('the tie alone', automatedTie.upgrades))
    assert installedSearch.picks[0] == {'option': automatedTie, 'step': None, 'replaced': '', 'replaced_step': None} and installedSearch.chosen[0] is automatedTie
    assert installedSearch.accepted[0][0] is automatedTie and installedSearch.accepted[0][2].totals['customer_cost'] == alone.totals['customer_cost'] < evaluator.existingResult().totals['customer_cost']
    assert {s['added'] for s in steps} == {o.name for o in menu} and all(row['option'] != automatedTie.name and row['replaced'] != automatedTie.name for row in installedSearch.log)
    assert len(installedSearch.accepted) == 1 + len(steps) and [pick['option'] for pick in installedSearch.picks][1:] == [o for name in (s['added'] for s in steps) for o in menu if o.name == name]
    firstPick = next(row for row in installedSearch.log if row['step'] == 1 and row['verdict'] == 'accepted')
    assert abs(firstPick['marginal_avoided_cost'] - round(alone.totals['customer_cost'] - steps[0]['portfolio_cost'], 2)) < 0.02
    assert found[0].portfolio.origin == 'upgraded circuit' and found[0].name == 'Upgraded circuit' and installedSearch.chosen[0].name == 'custom user upgrade 1' and len(installedSearch.chosen) > 1
    assert found[0].portfolio.upgrades[:len(automatedTie.upgrades)] == automatedTie.upgrades
    assert found[0].portfolio.description == 'The custom user upgrades and the options the greedy search picked on the customers\' cost of outages'
    only, noSteps = model.search(model.GreedySearch(installed=[automatedTie]), evaluator, [])
    assert noSteps == [] and only[0].portfolio.upgrades == automatedTie.upgrades and only[0].totals['customer_cost'] == alone.totals['customer_cost'] and only[0].portfolio.description == 'The custom user upgrades'
    # The generated menu leaves out the remote control of the switches the installed tie automates, a custom user upgrade's places.
    # On feeder 2's trunk outage, with the tie manual the menu holds automation at cb_202 and cb_203, and with the tie and those
    # two remote controlled neither.
    trunk = [e for e in history if e.element in ('line.l_2003_2004', 'line.l_2004_2005')]
    trunkExisting = model.Evaluator(feeder, customers, trunk, zones, costs, 0.07, 20).existingResult()
    trunkMenu = lambda upgrades: {o.name for o in model.defaultModelUpgradeOptions(feeder, trunk, trunkExisting, costTable, state=model.UpgradeSet('', upgrades).state(feeder))}
    switches = {'Default model upgrade: automation at cb_202', 'Default model upgrade: automation at cb_203'}
    assert len(trunk) == 1 and switches <= trunkMenu(tie.upgrades) and not switches & trunkMenu(automatedTie.upgrades)
    # With a Budget the custom user upgrades go in the best benefit/cost first, each tried on top of the ones already in, while one
    # still fits, with no floor, and the ones that never fit are left out. On the trunk outage with a Budget of $320,000 the
    # tie with remote control ($222,750) pays best and goes in first, and the $5,000 trim of a lateral with no outage, which
    # avoids nothing, still fits and goes in after it, while a feeder 1 to 3 tie at the default prices ($129,950), which
    # avoids nothing either, does not fit and is left out. With no Budget all three go in, in file order.
    idle = _portfolio('Idle trim', model.LineWork('i', 'vegetation', ['line.l_3019_3020'], 5000 / feeder.lengthFeet('line.l_3019_3020'), 0, 4, 0, feeder))
    spare = _portfolio('Spare tie', model.TieSwitch('Spare tie', 'tie', None, **model.tiePrice(model._priced(costTable), 2439), feeder=feeder, description='a spare tie', buses=('bus1001', 'bus3076'),
        lengthFt=2439))
    trunkEvaluator = model.Evaluator(feeder, customers, trunk, zones, costs, 0.07, 20)
    picking = model.GreedySearch(budget=320000, installed=[idle, automatedTie, spare])
    model.search(picking, trunkEvaluator, [])
    assert [c.name for c in picking.installed] == ['custom user upgrade 1', 'Idle trim'] and [c.name for c in picking.leftOut] == ['Spare tie'] and spare.upfront() == 129950
    assert [option.name for option, _, _ in picking.accepted] == ['custom user upgrade 1', 'Idle trim'] and abs(idle.upfront() - 5000) < 1e-6 and automatedTie.upfront() == 222750
    unlimited = model.GreedySearch(installed=[idle, automatedTie, spare])
    model.search(unlimited, trunkEvaluator, [])
    assert [c.name for c in unlimited.installed] == ['Idle trim', 'custom user upgrade 1', 'Spare tie'] and unlimited.leftOut == []
    # The ones that went in under the floor are kept for the run's warnings with what they save and cost, in the order they went in,
    # and one that is left out is not. One whose ratio is the floor itself reaches it, as an option of the search does.
    assert [(option.name, gain) for option, gain, _ in picking.underFloor] == [('Idle trim', 0)] and abs(picking.underFloor[0][2] - idle.annualCost(0.07)) < 1e-9
    assert [option.name for option, _, _ in unlimited.underFloor] == ['Idle trim', 'Spare tie']
    ratio = model.GreedySearch.marginal(trunkEvaluator.existingResult().totals, trunkEvaluator.evaluate(model.UpgradeSet('tie', automatedTie.upgrades)).totals)[3]
    for floor, under in ((ratio, []), (math.nextafter(ratio, math.inf), ['custom user upgrade 1'])):
        exact = model.GreedySearch(floor=floor, installed=[automatedTie])
        model.search(exact, trunkEvaluator, [])
        assert ratio > 1 and [option.name for option, _, _ in exact.underFloor] == under, (ratio, floor)
    # A Budget no custom user upgrade fits leaves them all out, and the search then adds nothing that costs anything.
    none = model.GreedySearch(budget=1000, installed=[automatedTie, spare])
    model.search(none, trunkEvaluator, [])
    assert none.installed == [] and [c.name for c in none.leftOut] == ['custom user upgrade 1', 'Spare tie'] and none.chosen == [] and none.underFloor == []
    guarded = model.GreedySearch(floor=0.001, installed=[automatedTie])
    kept = model.search(guarded, tieEvaluator, [tie])[0]
    assert [(row['option'], row['verdict'], row['detail']) for row in guarded.log] == [(tie.name, 'skipped: tie rule', 'cannot be swapped for custom user upgrade 1')] and kept[0].portfolio.upgrades == automatedTie.upgrades
    # The removal pass after the search. On one tree outage on feeder 3's branch, a recloser at the branch's head pays best
    # (about 22.7), so it goes in first, and a trim of the failed span at $100 a foot comes second (about 11.3 alone, 2.5 on
    # top of the recloser). The trim stops the outage outright (stopping, a share of 1), so the recloser no longer avoids anything. The pass drops it
    # in its first round (ratio 0) and keeps the trim in its second, so the circuit upgrades are the trim alone, credited
    # with the whole outage. Each removal trial is a row of the log after the search's three rounds. (Every load is priced by
    # the class its phases give here, with no customer file.)
    branchTree = model.Outage('tree', 'line.l_3038_3039', 120, 'vegetation', 1.0, 'test')
    plainCustomers = model.Customers(feeder, None)
    treeEvaluator = model.Evaluator(feeder, plainCustomers, [branchTree], zones, model.buildCosts(model.readInputs(model.defaultInputs()), plainCustomers, feeder), 0.07, 20, effectiveness=stopping)
    headRecloser = _portfolio('Recloser at l_3030_3035', model.ProtectiveDevice('r', 'recloser', 'line.l_3030_3035', 30000, 0, 30, 300, feeder))
    spanTrim = _portfolio('Trim l_3038_3039', model.LineWork('t', 'vegetation', ['line.l_3038_3039'], 100, 0, 4, 0, feeder))
    pruning = model.GreedySearch()
    pruned, steps = model.search(pruning, treeEvaluator, [spanTrim, headRecloser])
    treeCost, recloserLeft = treeEvaluator.existingResult().totals['customer_cost'], treeEvaluator.evaluate(headRecloser).totals['customer_cost']
    assert [s['added'] for s in steps] == ['Recloser at l_3030_3035', 'Trim l_3038_3039'] and [d['dropped'] for d in pruning.drops] == ['Recloser at l_3030_3035'] and pruning.drops[0]['picked_step'] == 1
    assert [c.name for c in pruning.chosen] == ['Trim l_3038_3039'] and pruned[0].name == 'Upgraded circuit' and pruned[0].totals['customer_cost'] == 0 < recloserLeft < treeCost
    removal = [row for row in pruning.log if row['verdict'] in model.GreedySearch.REMOVAL_VERDICTS]
    assert [(row['step'], row['option'], row['verdict']) for row in removal] == [(4, 'Recloser at l_3030_3035', 'dropped in the removal pass'), (4, 'Trim l_3038_3039', 'kept in the removal pass'),
        (5, 'Trim l_3038_3039', 'kept in the removal pass')] and max(row['step'] for row in pruning.log if row not in removal) == 3
    assert removal[0]['marginal_avoided_cost'] == 0 and removal[0]['marginal_benefit_cost_ratio'] == 0 and removal[0]['detail'].startswith('without it the customers\' cost of outages rises $0 a year')
    assert abs(removal[1]['marginal_avoided_cost'] - recloserLeft) < 0.01 and abs(removal[2]['marginal_benefit_cost_ratio'] - treeCost / spanTrim.annualCost(0.07)) < 1e-3 and removal[2]['marginal_annual_cost'] == round(spanTrim.annualCost(0.07), 2)
    saved, _, prunedReasons = model.pickOrderShares(treeEvaluator, pruning.accepted, pruning.chosen)
    # The trim that is left takes away every failure of the tree outage, so it prevents the outage.
    assert set().union(*prunedReasons[0].values()) == {'prevent'} and model.reasonText({'prevent', 'keep'}) == 'by preventing the outage', prunedReasons
    assert [option.name for option, _, _ in pruning.accepted] == ['Trim l_3038_3039'] and abs(saved[0].sum() - treeCost) < 1e-6
    # One pick a round. Covered conductor and the trim on the failed span each stop the outage, so each avoids nothing while
    # the other is there (both at ratio 0). The pass drops the trim, the costlier of the two ($6,938 a year against $1,428),
    # and then keeps covered conductor, which alone avoids the whole outage. Dropping both at once would bring the outage back.
    spanCovered = _portfolio('Covered l_3038_3039', model.LineWork('c', 'covered', ['line.l_3038_3039'], 81, 0, 40, 0, feeder))
    pair = model.GreedySearch()
    pair.begin(treeEvaluator)
    for option in (spanCovered, spanTrim):
        pair.currentResult = treeEvaluator.evaluate(model.UpgradeSet(f'with {option.name}', [m for c in pair.chosen for m in c.upgrades] + option.upgrades, trial=True))
        pair.chosen.append(option)
        pair.picks.append({'option': option, 'step': len(pair.picks) + 1, 'replaced': '', 'replaced_step': None})
        pair.accepted.append((option, None, pair.currentResult))
    pair.prune()
    assert [d['dropped'] for d in pair.drops] == ['Trim l_3038_3039'] and [c.name for c in pair.chosen] == ['Covered l_3038_3039'] and pair.currentResult.totals['customer_cost'] == 0
    assert [(row['step'], row['option'], row['verdict']) for row in pair.log] == [(1, 'Covered l_3038_3039', 'kept in the removal pass'), (1, 'Trim l_3038_3039', 'dropped in the removal pass'),
        (2, 'Covered l_3038_3039', 'kept in the removal pass')]
    # A custom user upgrade is never tried for removal. Installed, a trim of a lateral with no outage stays, while the pick the
    # trim of the failed span made useless goes.
    useless = _portfolio('Useless trim', model.LineWork('u', 'vegetation', ['line.l_3019_3020'], 5, 0, 4, 0, feeder))
    keeper = model.GreedySearch(installed=[useless])
    model.search(keeper, treeEvaluator, [spanTrim, headRecloser])
    assert keeper.chosen[0] is useless and [d['dropped'] for d in keeper.drops] == ['Recloser at l_3030_3035'] and not any(row['option'] == 'Useless trim' for row in keeper.log)
    # A line-work pick named after the zone of a device the removal pass drops is named by where its spans are
    # (renameZoneless). With the trim of the failed span named after the recloser's zone, the pass drops the recloser and the
    # trim stays as the vegetation on the backbone below l_3030_3035, in its name, its part and its description, while the log
    # keeps the name it was tried under. With the default effectiveness the trim prevents a quarter of the outage, the
    # recloser stays and so does the trim's name.
    zoneName = 'Default model upgrade: vegetation on backbone of zone l_3030_3035'
    zoneTrim = _portfolio(zoneName, model.LineWork(zoneName, 'vegetation', ['line.l_3038_3039'], 100, 0, 4, 0, feeder, 'vegetation on backbone of zone l_3030_3035, 1 span',
        'backbone of zone l_3030_3035', zone='line.l_3030_3035'))
    renaming = model.GreedySearch()
    renamed = model.search(renaming, treeEvaluator, [zoneTrim, headRecloser])[0]
    assert [d['dropped'] for d in renaming.drops] == ['Recloser at l_3030_3035'] and [c.name for c in renaming.chosen] == ['Default model upgrade: vegetation on backbone below l_3030_3035']
    part = renaming.chosen[0].upgrades[0]
    assert (part.where(), part.candidate, part.description, part.zone) == ('backbone below l_3030_3035', 'Default model upgrade: vegetation on backbone below l_3030_3035', 'vegetation on backbone below l_3030_3035, 1 span', None)
    assert renamed[0].name == 'Upgraded circuit' and renamed[0].portfolio.upgrades == [part] and zoneName in {row['option'] for row in renaming.log}
    zoneTrim = _portfolio(zoneName, model.LineWork(zoneName, 'vegetation', ['line.l_3038_3039'], 100, 0, 4, 0, feeder, 'vegetation on backbone of zone l_3030_3035, 1 span',
        'backbone of zone l_3030_3035', zone='line.l_3030_3035'))
    quarter = model.Evaluator(feeder, plainCustomers, [branchTree], zones, model.buildCosts(model.readInputs(model.defaultInputs()), plainCustomers, feeder), 0.07, 20)
    keeping = model.GreedySearch(floor=0.001)
    model.search(keeping, quarter, [zoneTrim, headRecloser])
    assert {c.name for c in keeping.chosen} == {'Recloser at l_3030_3035', zoneName} and not keeping.drops
    # Line work picked before an undergrounding of some of its spans shrinks to the spans left overhead in the
    # undergrounding's own trial, which so counts the money saved (GreedySearch.shrunk). On the lateral of l_3015_3018 a cheap
    # trim of all of its spans goes in first against tree outages on its last span, and then the undergrounding of its first
    # span against a lightning outage there, which no trim addresses. The trim shrinks to the spans the undergrounding leaves
    # overhead, priced again, and keeps its place and the credit of its own step, and the undergrounding's step is charged its
    # yearly cost less what the trim saves.
    bury = [model.Outage('tree', lateral[-1], 120, 'vegetation', 3.0, 'test'), model.Outage('bolt', lateral[0], 120, 'lightning', 0.5, 'test')]
    buryEvaluator = model.Evaluator(feeder, customers, bury, zones, costs, 0.07, 20, effectiveness=stopping)
    wholeTrim = _portfolio('Trim the lateral', model.LineWork('Trim the lateral', 'vegetation', lateral, 0.5, 0, 4, 0, feeder, 'vegetation on lateral l_3015_3018', 'lateral l_3015_3018'))
    firstSpan = _portfolio('Underground the first span', model.LineWork('Underground the first span', 'underground', lateral[:1], *priced('underground_2_phase'), feeder))
    before = wholeTrim.annualCost(0.07)
    shrinking = model.GreedySearch(floor=0.001)
    found, steps = model.search(shrinking, buryEvaluator, [wholeTrim, firstSpan])
    assert [(s['added'], s['replaced']) for s in steps] == [('Trim the lateral', ''), ('Underground the first span', '')] and shrinking.chosen[0] is wholeTrim, steps
    small = wholeTrim.upgrades[0]
    assert small.components == lateral[1:] and abs(wholeTrim.upfront() - 0.5 * sum(feeder.lengthFeet(c) for c in lateral[1:])) < 1e-6 and small.description.endswith('leaving out the spans undergrounded after it was picked')
    assert abs(steps[1]['marginal_annual_cost'] - round(firstSpan.annualCost(0.07) - (before - wholeTrim.annualCost(0.07)), 2)) < 0.01 and found[0].totals['customer_cost'] < 1e-6
    shrunkSaved, _, _ = model.pickOrderShares(buryEvaluator, shrinking.accepted, [pick['option'] for pick in shrinking.picks])
    assert abs(shrunkSaved[0].sum() - steps[0]['marginal_avoided_cost']) < 0.01 and abs(shrunkSaved.sum().sum() - buryEvaluator.existingResult().totals['customer_cost']) < 0.01
    # A device picked before an undergrounding that puts it on cable with cable above takes its pad-mounted price in the
    # undergrounding's own trial (GreedySearch.repriced). On the overhead lateral of l_3015_3018 a switch at its second span,
    # l_3018_3019, costs the switch row's $8,000, the overhead l_3015_3018 being above it, and goes in first against a tree
    # outage on the lateral's last span (0.025 a year), which it cuts off from the rest of breaker cb_301's zone, about
    # $3,700 a year, 5.0 times its $745 a year. The undergrounding of the lateral's first two spans ($53,130) goes in second
    # against a lightning outage on its first span (0.04 a year, about $9,200 a year). It puts the switch on cable under
    # cable, so in its trial the switch is a $60,000 pad-mounted switch, whose $52,000 more over 30 years at 7% ($4,190 a year)
    # the trial's marginal yearly cost carries, and the switch keeps that price once the undergrounding is in. The removal
    # pass then tries the switch at its new price, $4,935 a year, more than it avoids, and drops it, and its trial without the
    # undergrounding saves the rise too, the switch going back to its pole price there. With a Budget $1,000 over the two at
    # the switch's old price, the undergrounding's trial is $113,130, over it, so it is not tried, and the switch keeps its
    # $8,000. The zone's loads of the classes their phases give cost too little for these steps, so a customers file of the
    # test's own prices the interruptions of load_3077, the zone's largest load (41 kW on average), at a value of lost load of
    # $800 a kWh.
    assert feeder.pathUp(lateral[1])[1] == lateral[0] and feeder.componentType(lateral[0]) == 'overhead_line' and lateral[1] in feeder.pathUp(lateral[-1])
    padPrice = model._priced(costTable)
    padSwitch = _portfolio('Switch at l_3018_3019', model.ProtectiveDevice('s', 'switch', lateral[1], **model.devicePrice(feeder, padPrice, 'switch', lateral[1]), feeder=feeder))
    twoSpans = _portfolio('Underground two spans', model.LineWork('u', 'underground', lateral[:2], **padPrice('underground_1_phase', sum(feeder.lengthFeet(c) for c in lateral[:2])), feeder=feeder))
    assert (padSwitch.upfront(), padSwitch.upgrades[0].costRow, twoSpans.upfront()) == (8000, 'switch', 53130) and model.deviceRow(feeder, 'switch', lateral[1], frozenset(lateral[:2])) == 'switch_pad_mounted'
    padCustomers = model.Customers(feeder, _written(workDir / 'customers_pad.csv', 'load_name,value_of_lost_load\nload_3077,800\n'))
    padEvaluator = model.Evaluator(feeder, padCustomers, [model.Outage('tree', lateral[-1], 240, 'vegetation', 0.025, 'test'), model.Outage('bolt', lateral[0], 240, 'lightning', 0.04, 'test')], zones,
        model.buildCosts(model.readInputs(model.defaultInputs()), padCustomers, feeder), 0.07, 20, effectiveness=stopping)
    rise = (60000 - 8000) * model._crf(0.07, 30)
    padding = model.GreedySearch(costs=costTable)
    found, steps = model.search(padding, padEvaluator, [padSwitch, twoSpans])
    assert [(s['added'], s['replaced']) for s in steps] == [('Switch at l_3018_3019', ''), ('Underground two spans', '')] and steps[0]['marginal_benefit_cost_ratio'] > 4, steps
    assert abs(steps[1]['marginal_annual_cost'] - round(twoSpans.annualCost(0.07) + rise, 2)) < 0.01 and steps[1]['portfolio_upfront_cost'] == 60000 + 53130 and steps[1]['marginal_benefit_cost_ratio'] > 1
    removal = [row for row in padding.log if row['verdict'] in model.GreedySearch.REMOVAL_VERDICTS]
    assert [(row['option'], row['verdict']) for row in removal] == [('Switch at l_3018_3019', 'dropped in the removal pass'), ('Underground two spans', 'kept in the removal pass'),
        ('Underground two spans', 'kept in the removal pass')], removal
    assert removal[0]['marginal_annual_cost'] == round(60000 * model._crf(0.07, 30) + 100, 2) and removal[0]['marginal_avoided_cost'] / (8000 * model._crf(0.07, 30) + 100) > 1 > removal[0]['marginal_benefit_cost_ratio']
    assert padding.drops[0]['upfront_cost'] == 60000
    assert abs(removal[1]['marginal_annual_cost'] - round(twoSpans.annualCost(0.07) + rise, 2)) < 0.01 and removal[2]['marginal_annual_cost'] == round(twoSpans.annualCost(0.07), 2)
    assert padSwitch.upgrades[0].unitCost == 60000 and padSwitch.upgrades[0].costRow == 'switch_pad_mounted' and model.partType(padSwitch, padSwitch.upgrades[0]) == 'Pad-mounted switch'
    assert [c.name for c in padding.chosen] == ['Underground two spans'] and found[0].portfolio.upfront() == 53130
    padSwitch = _portfolio('Switch at l_3018_3019', model.ProtectiveDevice('s', 'switch', lateral[1], **model.devicePrice(feeder, padPrice, 'switch', lateral[1]), feeder=feeder))
    tight = model.GreedySearch(budget=8000 + 53130 + 1000, costs=costTable)
    found, steps = model.search(tight, padEvaluator, [padSwitch, twoSpans])
    over = [row for row in tight.log if row['step'] == 2 and row['option'] == 'Underground two spans']
    assert [s['added'] for s in steps] == ['Switch at l_3018_3019'] and [(row['verdict'], row['detail']) for row in over] == [('skipped: over budget', '$113,130 of up-front cost with it, against a budget of $62,130')]
    assert [c.name for c in tight.chosen] == ['Switch at l_3018_3019'] and padSwitch.upgrades[0].unitCost == 8000 and found[0].portfolio.upfront() == 8000
    # A search made without the Default Model Upgrade Costs table cannot price the switch at its pad-mounted row once the
    # undergrounding's trial puts it on cable, so that trial stops the search with an error.
    _raises('This search has no cost table, so it cannot price a device that undergrounding moves onto a pad.', model.search, model.GreedySearch(), padEvaluator, [padSwitch, twoSpans])
    # Trimming is maintenance on the whole feeder and goes beside a construction kind: with hardening and a $1/ft trim against
    # the wind, ice and heat and tree outages, both are added, neither replacing the other.
    trim = _portfolio('vegetation', model.LineWork('vegetation', 'vegetation', feederSpans, 1.0, 0, 4, 0, feeder, where='feeder cb_301'))
    pairEvaluator = model.Evaluator(feeder, customers, [faults['wind'], faults['tree']], zones, costs, 0.07, 20, effectiveness=stopping)
    greedy, steps = model.search(model.GreedySearch(), pairEvaluator, [work['harden'], trim])
    assert [(s['added'], s['replaced']) for s in steps] == [('harden', ''), ('vegetation', '')] and sorted(m.kind for m in greedy[0].portfolio.upgrades) == ['harden', 'vegetation'], steps
    assert any(len([k for k in key if k[0] == 'LineWork']) == 2 for key in pairEvaluator.cache) and greedy[0].totals['customer_cost'] == 0
    # From here on the 13-outage test record's evaluator prices the interruptions of load_3077, the largest load of breaker
    # cb_301's zone, at $20,000 each by a customers file of the test's own, which the regenerating search below needs, since
    # the zone's loads of the classes their phases give cost too little for its undergrounding and its recloser at
    # l_3030_3040 to pay for themselves.
    regeneratingCustomers = model.Customers(feeder, _written(workDir / 'customers_regenerating.csv', 'load_name,cost_per_interruption\nload_3077,20000\n'))
    evaluator = model.Evaluator(feeder, regeneratingCustomers, history, zones, model.buildCosts(model.readInputs(model.defaultInputs()), regeneratingCustomers, feeder), 0.07, 20)
    # Options are told apart by content: the menu generated twice has the same keys and one cache entry per option; a unit's
    # option with other spans is another key; a portfolio's key does not depend on the order of its upgrades.
    generate = lambda chosen, result: model.defaultModelUpgradeOptions(feeder, history, result, costTable, state=model.UpgradeSet('', [m for c in chosen for m in c.upgrades]).state(feeder))
    first = {o.name: o for o in generate([], evaluator.existingResult())}
    again = {o.name: o for o in generate([], evaluator.existingResult())}
    assert set(first) == set(again) and len(first) > 38 and all(first[name].key() == again[name].key() and first[name] is not again[name] for name in first)
    for option in first.values():
        evaluator.evaluate(option)
    size = len(evaluator.cache)
    assert all(evaluator.evaluate(option).totals['customer_cost'] == evaluator.evaluate(first[name]).totals['customer_cost'] for name, option in again.items()) and len(evaluator.cache) == size
    fuse, harden = first['Default model upgrade: fuse at l_3015_3018'], first['Default model upgrade: harden on backbone of zone cb_301']
    assert model.UpgradeSet('x', fuse.upgrades + harden.upgrades).key() == model.UpgradeSet('y', again['Default model upgrade: harden on backbone of zone cb_301'].upgrades + again['Default model upgrade: fuse at l_3015_3018'].upgrades).key()
    assert model.LineWork('p', 'harden', lateral[:2], 40, 0, 30, 0, feeder).key() != model.LineWork('q', 'harden', lateral, 40, 0, 30, 0, feeder).key()
    assert model.ProtectiveDevice('a', 'fuse', 'line.l_3015_3018', 3000, 0, 20, 0, feeder).key() == fuse.upgrades[0].key() and model.ProtectiveDevice('a', 'recloser', 'line.l_3015_3018', 3000, 0, 20, 0, feeder).key() != fuse.upgrades[0].key()
    # The menu rebuilt after each pick, on the 13-outage test record, the regenerating search making the picks of the fixed menu (the
    # default model upgrade options that pay for themselves), and once its recloser at l_3030_3035 is in, zone cb_301 is split: the next
    # menu holds line work on the new zone's backbone (a part of the old unit) and, at the taken site, the switch as a swap
    # alternative, while the recloser's site and the sites above it, off the reach of the outages it now clears, get nothing new.
    worth = [o for o in first.values() if (evaluator.evaluate(o).totals['benefit_cost_ratio'] or 0) >= 1]
    regenerating = model.GreedySearch(None, 1.0, generate, costs=costTable)
    found, steps = model.search(regenerating, evaluator, [])
    added = [s['added'] for s in steps]
    assert added[0] == max(worth, key=lambda o: evaluator.evaluate(o).totals['benefit_cost_ratio']).name and 'Default model upgrade: recloser at l_3030_3035' in added, steps
    assert any(s['replaced'] == 'Default model upgrade: switch at l_3030_3035' for s in steps) and set(added) <= {o.name for o in worth} | {row['option'] for row in regenerating.log if row['step'] > 1}
    assert len(found) == 1 and found[0].portfolio.origin == 'upgraded circuit' and all(s['options_tried'] > 0 for s in steps)
    # The log: one row per option per round. Its first step holds every option of the first menu alone against the existing circuit,
    # with its numbers: the ones below the floor leave the search ('tried, below the floor alone', then 'skipped: below floor
    # alone' every later round); options a later menu brings are tried from the next step on, even below the floor. The
    # removal pass then drops the fuse at l_3015_3018, whose lateral the undergrounding picked after it leaves without
    # outages, and keeps every other pick in its second round.
    log = [row for row in regenerating.log if row['verdict'] not in model.GreedySearch.REMOVAL_VERDICTS]
    assert all(row['verdict'] in model.GreedySearch.VERDICTS for row in log) and {row['step'] for row in log} == set(range(1, len(steps) + 2))
    assert [drop['dropped'] for drop in regenerating.drops] == ['Default model upgrade: fuse at l_3015_3018'] and regenerating.drops[0]['marginal_avoided_cost'] == 0 and 'Default model upgrade: underground on lateral l_3015_3018' in added
    assert {(row['step'], row['verdict']) for row in regenerating.log if row['verdict'] in model.GreedySearch.REMOVAL_VERDICTS} == {(len(steps) + 2, 'kept in the removal pass'),
        (len(steps) + 2, 'dropped in the removal pass'), (len(steps) + 3, 'kept in the removal pass')}
    assert all(sum(1 for row in log if row['step'] == 1 and row['option'] == name) == 1 for name in first) and all(row['verdict'] != 'skipped: already chosen' for row in log if row['step'] == 1)
    belowFloor = {row['option'] for row in log if row['step'] == 1 and row['verdict'] in ('tried, below the floor alone', 'best but below the floor')}
    assert belowFloor and belowFloor == set(first) - {o.name for o in worth} and all(row['marginal_benefit_cost_ratio'] is not None or row['marginal_avoided_cost'] > 0 for row in log if row['step'] == 1)
    skippedBelow = [row for row in log if row['verdict'] == 'skipped: below floor alone']
    assert skippedBelow and all(row['step'] > 1 and row['option'] in belowFloor for row in skippedBelow) and regenerating.dropped == {first[name].key() for name in belowFloor}
    later = {row['option'] for row in log if row['step'] > 1} - set(first)
    assert 'Default model upgrade: harden on backbone of zone l_3030_3035' in later and not any(row['verdict'] == 'skipped: below floor alone' for row in log if row['option'] in later)
    assert [row['option'] for row in log if row['verdict'] == 'accepted'] == added and sum(1 for row in log if row['verdict'] == 'best but below the floor') == 1
    menu = {o.name: o for o in regenerating.menu([])}
    chosen = {c.name for c in regenerating.chosen}
    old = set(harden.upgrades[0].components)
    new = menu['Default model upgrade: harden on backbone of zone l_3030_3035'].upgrades[0]
    assert set(new.components) < old and new.key() != harden.upgrades[0].key() and new.where() == 'backbone of zone l_3030_3035' and 'line.l_3038_3039' in new.components
    assert 'Default model upgrade: harden on backbone of zone cb_301' not in menu or set(menu['Default model upgrade: harden on backbone of zone cb_301'].upgrades[0].components) == old - set(new.components)
    assert 'Default model upgrade: switch at l_3030_3035' in menu and 'Default model upgrade: recloser at l_3030_3035' in chosen and 'Default model upgrade: recloser at l_3030_3040' in chosen
    splitState = first['Default model upgrade: recloser at l_3030_3035'].state(feeder)
    split = {o.name: o for o in model.defaultModelUpgradeOptions(feeder, history, evaluator.existingResult(), costTable, state=splitState)}
    assert 'Default model upgrade: recloser at l_3030_3035' not in split and 'Default model upgrade: switch at l_3030_3035' not in split and 'Default model upgrade: harden on backbone of zone l_3030_3035' in split
    assert feeder.topology(splitState.devices).zoneHead['line.l_3038_3039'] == 'line.l_3030_3035' and feeder.topology().zoneHead['line.l_3038_3039'] == 'line.cb_301' and feeder.topology(splitState.devices) is feeder.topology(splitState.devices)
    # Zone indices. Three outages on the fused lateral l_3107_3140 (21 loads) and one at a load elsewhere give that zone an
    # index many times the system's, and each outage on the lateral blinks the rest of breaker cb_301's zone before the fuse
    # blows. Options say which zones they are in.
    spans = topology.lateralSpans('line.l_3107_3140')
    onLateral = feeder.loadsBelowElement('line.l_3107_3140')
    repeated = [model.Outage(f'r{k}', spans[min(k, len(spans) - 1)], 120, 'vegetation', 1.0, 'test') for k in range(3)] + [model.Outage('one', 'load_1003', 60, 'unknown', 1.0, 'test')]
    flagEvaluator = model.Evaluator(feeder, customers, repeated, zones, costs, 0.07, 20)
    base = flagEvaluator.existingResult()
    perLoad = model.loadIndices(base, feeder, 5.0)
    blinkedLoads = sorted(set(feeder.loadsBelowElement('line.cb_301')) - set(onLateral))
    assert len(onLateral) == 21 and set(perLoad.index) == set(onLateral) | set(blinkedLoads) | {'load_1003'} and abs(perLoad.loc['load_1003', 'interruptions'] - 1) < 1e-12 and abs(perLoad['customer_minutes'].sum() - (3 * 120 * 21 + 60)) < 1e-6
    assert len(blinkedLoads) == 114 and (perLoad.loc[blinkedLoads, 'momentary'] == 3).all() and (perLoad.loc[blinkedLoads, 'interruptions'] == 0).all() and (perLoad.loc[onLateral, 'momentary'] == 0).all()
    # The zones count each zone's own customers, the ones the map colors with it
    # (zoneReliability): the lateral's 21; the source's zone has no loads of its own; the parent zone cb_301 keeps its own 94
    # loads, which the lateral's outages only blink (counting everyone below it would give 3 x 21 / 135); the zones' loads and
    # lines add up to the circuit's.
    own = model.zoneReliability(feeder, customers, base, 5.0)
    byZone = {row['location']: row for _, row in own.iterrows()}
    lateralRow, sourceRow, parentRow = byZone['l_3107_3140'], own.iloc[0], byZone['cb_301']
    assert list(own.columns) == list(model.ZONE_TABLE_COLUMNS) and lateralRow['loads_in_zone'] == 21 and abs(lateralRow['saifi'] - 3) < 1e-9 and abs(lateralRow['saidi'] - 360) < 1e-9
    assert abs(lateralRow['caidi'] - 120) < 1e-9 and abs(lateralRow['asai'] - (1 - 360 / model.MINUTES_PER_YEAR)) < 1e-6 and lateralRow['zone_type'] == 'lateral'
    assert sourceRow['device'] == 'source' and sourceRow['location'] == feeder.source and sourceRow['loads_in_zone'] == 0 and pd.isna(sourceRow['saifi'])
    assert parentRow['loads_in_zone'] == 94 and parentRow['saifi'] == 0 and parentRow['saidi'] == 0 and pd.isna(parentRow['caidi']) and parentRow['zone_type'] == 'backbone' and abs(parentRow['maifi'] - 3) < 1e-9
    # Loads in zone and nested zones counts every load below a zone's device, the loads of the zones nested in it included,
    # 135 for cb_301, and every load of the circuit for the source.
    assert parentRow['loads_in_zone_and_nested_zones'] == len(feeder.loadsBelowElement('line.cb_301')) == 135 and sourceRow['loads_in_zone_and_nested_zones'] == own['loads_in_zone'].sum()
    assert all(row['loads_in_zone_and_nested_zones'] == sum(feeder.loads[l]['vertex'] in feeder.parent for l in feeder.loadsBelowElement(feeder.element(row['location'], 'test')))
        for _, row in own.iloc[1:].iterrows())
    home = byZone[feeder.zoneRow('load_1003')]
    assert abs(home['saifi'] - 1 / home['customers']) < 1e-4 and abs(home['saidi'] - 60 / home['customers']) < 1e-2 and home['ens_kwh'] > 0
    energized = sum(1 for full, el in feeder.elements.items() if el['type'] == 'line' and full in feeder.up)
    assert own['loads_in_zone'].sum() == sum(1 for l in feeder.loads if feeder.loads[l]['vertex'] in feeder.parent) and own['line_count'].sum() == energized
    assert abs((own['saifi'].fillna(0) * own['customers']).sum() / own['customers'].sum() - base.totals['saifi']) < 1e-4
    assert feeder.zoneRow('line.l_3019_3020') == 'cb_301' and feeder.zoneRow('load_3132') == 'l_3118_3132' and feeder.zoneRow('line.cb_301') == 'cb_301' and feeder.zoneRow('transformer.sub_xfmr') == 'source'
    # Zones with added devices (the page's zones table shows the circuit upgrades): a new recloser at a branch
    # head of cb_301 cuts its zone out of cb_301's, marked new; the lateral nested in it keeps its own rows and status; the
    # indices come on the existing circuit (here the same Result) and on the upgraded circuit; loads and lines still add up to the circuit's.
    added = {**feeder.devices, feeder.element('l_3030_3035', 'test'): 'recloser'}
    assert feeder.zoneRow('line.l_3038_3039', added) == 'l_3030_3035' and feeder.zoneRow('line.l_3038_3039') == 'cb_301'
    assert feeder.zonePath(full='line.l_3038_3039', devices=added) == [feeder.source, 'cb_301', 'l_3030_3035'] and feeder.zonePath(full='line.l_3038_3039') == [feeder.source, 'cb_301']
    status = model.zoneStatusTable(feeder, customers, base, base, added, 5.0)
    byStatus = {row['location']: row for _, row in status.iterrows()}
    assert list(status.columns) == list(model.ZONE_STATUS_COLUMNS) and byStatus['l_3030_3035']['status'] == 'new' and byStatus['cb_301']['status'] == 'existing' and byStatus['l_3107_3140']['status'] == 'existing'
    assert byStatus['l_3030_3035']['loads_in_zone'] > 0 and byStatus['cb_301']['loads_in_zone'] + byStatus['l_3030_3035']['loads_in_zone'] == 94 and byStatus['l_3107_3140']['loads_in_zone'] == 21
    assert status['loads_in_zone'].sum() == own['loads_in_zone'].sum() and status['line_count'].sum() == energized and len(status) == len(own) + 1
    assert byStatus['cb_301']['loads_in_zone_and_nested_zones'] == 135 and byStatus['l_3030_3035']['loads_in_zone_and_nested_zones'] == len(feeder.loadsBelowElement('line.l_3030_3035'))
    assert all(row['saidi_existing'] == row['saidi_upgraded'] for _, row in status.iterrows() if row['saidi_existing'] is not None and not pd.isna(row['saidi_existing']))
    assert model.zoneStatusTable(feeder, customers, base, None, added, 5.0)['saidi_upgraded'].isna().all() and model.zoneStatusTable(feeder, customers, base, base, feeder.devices, 5.0)['status'].eq('existing').all()
    assert model.optionZones(feeder, [model.LineWork('x', 'harden', spans, 40, 0, 30, 0, feeder)]) == 'l_3107_3140' and model.optionZones(feeder, candidates['Feeder 2 to 3 tie'].upgrades) == 'cb_201 cb_301' and model.optionZones(feeder, candidates['Civic generator'].upgrades) == 'l_3118_3132'
    assert model.optionZones(feeder, [model.ProtectiveDevice('d', 'fuse', 'line.l_3015_3018', 3000, 0, 20, 0, feeder)]) == 'cb_301' and model.optionZones(feeder, []) == ''
    optionZoneNames = {o.name: model.optionZones(feeder, o.upgrades) for o in model.defaultModelUpgradeOptions(feeder, repeated, base, costTable)}
    # The lateral is cable, so the only line work its outages bring is its feeder's trimming, in the feeder's zone.
    assert optionZoneNames['Default model upgrade: vegetation on feeder cb_301'] == 'cb_301', optionZoneNames


def _testPageTables(feeder, customers, history, zones, costs):
    ''' The page's main tables on two circuit upgrades that share an outage: a new fuse at the head of lateral
	l_3015_3018 and the undergrounding of that lateral both fix outage 4 (on l_3019_3020, cleared by cb_301 in the
	existing circuit), the fuse all but the blink its operation gives the rest of cb_301's zone, so in the order of the picks the
	fuse, picked first, is credited with what it saved there and the undergrounding with the rest; every column of the table adds up, and each row's benefit/cost is the ratio of its step;
	a recloser swapped in for a picked switch takes over the switch's credit; the table of the loads with a generator names both
	upgrades. '''
    evaluator = model.Evaluator(feeder, customers, history, zones, costs, 0.07, 20, {'momentaryMinutes': 5.0})
    base = evaluator.existingResult()
    fuse = model.UpgradeSet('Default model upgrade: fuse at l_3015_3018', [model.ProtectiveDevice('f', 'fuse', 'line.l_3015_3018', 3000, 0, 20, 0, feeder, costRow='fuse')], origin='default model upgrade',
        rule=model.placementRule('fuse', ['lateralFuse']))
    underground = model.UpgradeSet('Default model upgrade: underground on lateral l_3015_3018', [model.LineWork('u', 'underground', feeder.topology().lateralSpans('line.l_3015_3018'), 350, 0, 40, 0, feeder,
        where='lateral l_3015_3018', costRow='underground_1_phase')], origin='default model upgrade', rule=model.placementRule('underground', ['lateral']))
    options = [fuse, underground]
    first = evaluator.evaluate(model.UpgradeSet('Fuse', fuse.upgrades), details=True)
    both = evaluator.evaluate(model.UpgradeSet('Both', fuse.upgrades + underground.upgrades), details=True)
    saved, fuel, reasons = model.pickOrderShares(evaluator, [(fuse, None, first), (underground, None, both)], options)
    change = model.yearlyOutageCost(base)['4'] - model.yearlyOutageCost(both)['4']
    alone = [model.yearlyOutageCost(base)['4'] - model.yearlyOutageCost(evaluator.evaluate(o, details=True))['4'] for o in options]
    assert change > 22000 and 0.5 * change < alone[0] < change and abs(alone[1] - change) < 1e-6 and abs(saved.at['4', 0] - alone[0]) < 1e-6 and abs(saved.at['4', 0] + saved.at['4', 1] - change) < 1e-6
    # Under the fuse alone, outage 4 takes out the lateral's 4 loads and blinks the other 131 of cb_301's zone.
    assert abs(first.outageRows.at['4', 'customers'] - 4) < 1e-9 and abs(first.outageRows.at['4', 'momentary_customers'] - 131) < 1e-9 and abs(base.outageRows.at['4', 'customers'] - 135) < 1e-9
    # Every outage's credits add up to its change, and each upgrade's to what its step avoided.
    assert (saved.sum(axis=1) - (model.yearlyOutageCost(base) - model.yearlyOutageCost(both))).abs().max() < 1e-6 and abs(saved[0].sum() - (base.totals['customer_cost'] - first.totals['customer_cost'])) < 1e-6
    assert abs(saved[1].sum() - (first.totals['customer_cost'] - both.totals['customer_cost'])) < 1e-6 and not fuel.to_numpy().any()
    # The reasons, taken per load. The fuse keeps more loads energized on outage 4 (the 131 loads it blinks were out for the repair
    # before), and the undergrounding prevents what is left of it.
    assert 'keep' in reasons[0]['4'] and reasons[1]['4'] == {'prevent'}, reasons
    assert [model.ordinalWord(n) for n in (1, 2, 10, 11, 12, 13, 21, 22, 23, 101, 111)] == ['First', 'Second', 'Tenth', '11th', '12th', '13th', '21st', '22nd', '23rd', '101st', '111th']
    assert model.reasonText({'sooner', 'keep', 'lessOften'}) == 'by making the outage happen less often and by keeping more loads energized during the outage and by restoring loads sooner during the outage'
    # The Annual cost reduction by upgrade table on the two has a row for each outage of each upgrade, by outage ID and on one
    # outage by turn, an upgrade's parts the same in each of its rows, each part its line alone, the later upgrade's remaining
    # cost the outage's whole cost less the earlier one's credit, and a Total row with the count of the upgrades and the
    # upgraded circuit's customers' cost, whose description the page writes.
    table, fileRows = model.avoidedCostTable(feeder, list(history), options, saved, fuel, reasons, base, both, settings={fuse.name: 'A fuse link.'})
    rows, none, total = table['rows'], table['none'], table['total']
    names = [o.name for o in options]
    assert [(r['outage_id'], names.index(r['option'])) for r in rows] == sorted(((r['outage_id'], names.index(r['option'])) for r in rows), key=lambda pair: (model._naturalKey(pair[0]), pair[1]))
    four = [r for r in rows if r['outage_id'] == '4']
    whole = model.yearlyOutageCost(base)['4']
    assert [r['option'] for r in four] == names and [r['turn'] for r in four] == [1, 2] and four[0]['remaining'] is None and four[0]['outage_cost'] == four[1]['outage_cost'] == round(whole, 2)
    assert abs(four[1]['remaining'] - (whole - saved.at['4', 0])) < 0.01 and abs(four[0]['avoided'] - saved.at['4', 0]) < 0.01
    assert four[0]['description'].startswith('First upgrade to reduce the cost of outage 4 by keeping more loads energized during the outage') and four[0]['description'].endswith('.')
    assert four[1]['description'] == 'Second upgrade to reduce the cost of outage 4 by preventing the outage. It can only save on the cost that remains after applying the earlier upgrades.'
    assert all(r['parts'] == four[0]['parts'] for r in rows if r['option'] == fuse.name) and [p['line'] for p in four[0]['parts']] == ['Fuse at l_3015_3018']
    assert [p['line'] for p in four[1]['parts']] == ['Single-phase undergrounding on lateral l_3015_3018'] and all(list(p) == ['line'] for r in rows for p in r['parts'])
    assert total['upgrades'] == len(options) == 2 and total['upgraded_cost'] == round(both.totals['customer_cost'], 2) and total['description'] == '' and 'total' not in total
    assert abs(total['outage_cost'] - base.totals['customer_cost']) < 0.05 and abs(total['avoided'] - (base.totals['customer_cost'] - both.totals['customer_cost'])) < 0.05
    assert total['outage_id'] == model.outageWord(len(history)) and model.outageWord(1) == '1 outage'
    # Every outage's credits add up to its change, with the None row's outages unchanged.
    for outageId, change in (model.yearlyOutageCost(base) - model.yearlyOutageCost(both)).items():
        assert abs(sum(r['avoided'] for r in rows if r['outage_id'] == outageId) - change) < 0.05, outageId
    assert none is None or (none['avoided'] == 0 and none['description'] in ('No upgrade changes this outage.', 'No upgrade changes these outages.'))
    # The file has a row for each outage of each upgrade with the placement rule and the device settings.
    assert len(fileRows) == len(rows) and set(fileRows[0]) == set(model.AVOIDED_COST_COLUMNS) and {r['device_settings'] for r in fileRows if r['option'] == fuse.name} == {'A fuse link.'}
    assert {r['placement_rule'] for r in fileRows if r['option'] == fuse.name} == {'A fuse at the head of a lateral.'} and {r['placement_rule'] for r in fileRows if r['option'] == underground.name} == {'Covers the whole lateral that holds a failed span.'}
    # The table has one title with a record and with failure rates (AVOIDED_COST_TITLE), which the page writes, so the table
    # holds none, and with failure rates it has a row for each upgrade with all of its outages together.
    assert set(table) == {'rows', 'none', 'total', 'byUpgrade'} and not table['byUpgrade'] and model.AVOIDED_COST_TITLE == 'Annual cost reduction by upgrade'
    ratedTable = model.avoidedCostTable(feeder, list(history), options, saved, fuel, reasons, base, both, byUpgrade=True)[0]
    rated = ratedTable['rows']
    assert set(ratedTable) == set(table) and ratedTable['byUpgrade'] and (ratedTable['none'] is None or ratedTable['none']['lines'] is None)
    assert [r['option'] for r in rated] == names and [r['outages'] for r in rated] == [sum(r['option'] == name for r in rows) for name in names]
    assert all(r['description'].startswith(f'Reduces the cost of {model.outageWord(r["outages"])} by ') and r['outage_id'] == model.outageWord(r['outages']) for r in rated)
    assert abs(sum(r['avoided'] for r in rated) - total['avoided']) < 0.05
    # With nothing proposed every outage of the 13-outage record is in the None row. With a record the row gives each outage a
    # line in order of ID with its cause, its components and its whole cost a year, the first 10 and then "+3 more" with the
    # summed cost of the other three and nothing in their causes and components, and no cell counts a component. With failure
    # rates the row lists them together, most costly first, and then how many more.
    unchanged = pd.DataFrame(index=base.outageRows.index)
    nothingTable = model.avoidedCostTable(feeder, list(history), [], unchanged, unchanged, [], base, None)[0]
    nothing = nothingTable['none']
    assert nothingTable['total']['upgrades'] == 0 and nothingTable['total']['upgraded_cost'] is None
    yearly, ids = model.yearlyOutageCost(base), sorted(base.outageRows.index, key=model._naturalKey)
    assert [l['outage_id'] for l in nothing['lines']] == ids[:model.TABLE_OUTAGE_LIMIT] + ['+3 more'] and all(abs(l['outage_cost'] - yearly[l['outage_id']]) < 0.01 for l in nothing['lines'][:-1])
    assert abs(nothing['lines'][-1]['outage_cost'] - yearly[ids[model.TABLE_OUTAGE_LIMIT:]].sum()) < 0.01 and (nothing['lines'][-1]['cause'], nothing['lines'][-1]['components']) == ('', '')
    assert all(l['cause'] == model.causeWords(e.category) and l['components'] == ' + '.join(feeder.label(x) for x in e.elements) for l, e in zip(nothing['lines'][:-1], sorted(history, key=lambda e: model._naturalKey(e.id))))
    assert (nothing['outage_id'], nothing['causes'], nothing['components']) == ('', '', '') and abs(nothing['outage_cost'] - yearly.sum()) < 0.05 and nothing['outages'] == len(history) == 13
    ratedNothing = model.avoidedCostTable(feeder, list(history), [], unchanged, unchanged, [], base, None, byUpgrade=True)[0]['none']
    assert ratedNothing['lines'] is None and ratedNothing['outage_id'].endswith(' +3 more') and ratedNothing['components'].endswith(' +3 more'), ratedNothing
    assert model.PICK_ORDER_NOTE.format(order=model.PICK_ORDER_USER[True]) in model.methodsNotes(model.readInputs(model.defaultInputs()), {'momentaryMinutes': 5.0}, 0.07)['avoidedCosts']
    assert model.PICK_ORDER_NOTE.format(order=model.PICK_ORDER_USER[False]) in model.methodsNotes(model.readInputs({**model.defaultInputs(), 'budget': ''}), {'momentaryMinutes': 5.0}, 0.07)['avoidedCosts']
    # The rate prints with at most two decimals, and at 0.0725 every note that names it says 7.25%.
    assert (model._ratePercent(0.07), model._ratePercent(0.0725), model._ratePercent(0.1)) == ('7%', '7.25%', '10%')
    rateNotes = model.methodsNotes(model.readInputs({**model.defaultInputs(), 'discountRate': '0.0725'}), {'momentaryMinutes': 5.0}, 0.0725)
    # The bill of materials' second note gives the yearly up-front cost column's name with the rate, and its first says
    # "at the discount rate" without a number.
    named = [note for key in ('npvChart', 'avoidedCosts') for note in rateNotes[key] if 'discount rate' in note.lower() or 'discounted to today at' in note] + rateNotes['billOfMaterials'][1:]
    assert len(named) == 5 and all('7.25%' in note and not re.search(r'\b7%', note) for note in named), named
    # The notes are keyed as NOTE_NAMES, the generator-supported loads table's note only with a generator, the outage
    # timeline's only with a record of outages and the restoration times map's the ones writeMap gives. Each becomes a line of the methods log that opens with its chart's or table's name,
    # in the page's order, and notes keyed otherwise are an error.
    assert set(rateNotes) == set(model.NOTE_NAMES) and rateNotes['generatorLoads'] == [] and rateNotes['restorationMap'] == []
    withGenerators = model.methodsNotes(model.readInputs(model.defaultInputs()), {'momentaryMinutes': 5.0}, 0.07, generators=True, restorationNotes=['A.', 'B.'])
    assert len(withGenerators['generatorLoads']) == 1 and withGenerators['restorationMap'] == ['A.', 'B.']
    lines = model.noteLines(withGenerators)
    assert lines[0] == 'NPV chart. ' + withGenerators['npvChart'][0] and lines[-2:] == ['Bill of materials table. ' + note for note in withGenerators['billOfMaterials']]
    assert lines[-14:-9] == ['Outage log table. ' + note for note in withGenerators['outages']] and len(lines) == sum(len(notes) for notes in withGenerators.values())
    assert lines[-16:-14] == ['Outage timeline chart. ' + withGenerators['timeline'][0], 'Outages by cause and Outages by failed component type tables. ' + withGenerators['statistics'][0]]
    assert lines[-9] == 'Generator-supported loads table. ' + withGenerators['generatorLoads'][0]
    ratesNotes = model.methodsNotes(model.readInputs({**model.defaultInputs(), 'outageSource': 'rates'}), {'momentaryMinutes': 5.0}, 0.07)
    assert ratesNotes['timeline'] == [] and len(ratesNotes['outages']) == 6 and ratesNotes['outages'][1].startswith('An underground failure that happens only once its span is undergrounded')
    assert ['Restoration times map. A.', 'Restoration times map. B.'] == [line for line in lines if line.startswith('Restoration times map. ')]
    _raises('not as NOTE_NAMES keys them', model.noteLines, {key: notes for key, notes in withGenerators.items() if key != 'outages'})
    # A time that stands alone reads by one rule, at most 60 s in whole seconds, then at most 120 min in whole minutes, and
    # beyond that in hours to one decimal, each boundary on the true value within a millionth of a minute, and a half second
    # or a half minute rounds up within the same tolerance.
    assert [model.timeWords(m) for m in (0, 2 / 60, 10 / 60, 1, 1 + 1e-7, 61 / 60, 5, 120, 60 + 60, 120 + 1e-7, 120.5, 296, 39922, 400000)] == ['0 s', '2 s', '10 s', '60 s', '60 s',
        '1 min', '5 min', '120 min', '120 min', '120 min', '2.0 h', '4.9 h', '665.4 h', '6,666.7 h']
    assert [model.timeWords(m) for m in (0.5 / 60, 2.5 / 60, 2.5, 3.5, 2.5 - 1e-7, 2.5 - 1e-5, 90.5)] == ['1 s', '3 s', '3 min', '4 min', '3 min', '2 min', '91 min']
    # The hover texts of the two cost charts' columns, the two of the customers' parts quoting the run's threshold by the rule,
    # and of the NPV chart's six columns, the three that name the Analysis Period quoting it as the section's heading does.
    tips = model.costTooltips(model.readInputs(model.defaultInputs()))
    assert list(tips) == ['sustained', 'momentary', 'lostRevenue', 'repairCrews', 'restorationCrews', 'materials', 'credits']
    assert tips['sustained'] == 'What interruptions longer than the Momentary Threshold (5 min in this run) cost the customers a year.'
    assert tips['momentary'] == 'What interruptions up to the Momentary Threshold (5 min in this run) cost the customers a year.'
    assert tips['materials'] == 'The parts for each component that fails in a sustained outage, priced by the Materials per Repair of its type.'
    oneMinute = model.costTooltips(model.readInputs({**model.defaultInputs(), 'momentaryMinutes': '1'}))
    assert '(1 min in this run)' in oneMinute['sustained'] and '(1 min in this run)' in oneMinute['momentary'] and all(oneMinute[key] == tips[key] for key in list(tips)[2:])
    npvTips = model.npvTooltips(model.readInputs(model.defaultInputs()))
    assert list(npvTips) == ['customer', 'utility'] and all(list(texts) == ['avoided', 'analysisPeriodCosts', 'npv'] for texts in npvTips.values())
    assert npvTips['customer']['avoided'] == 'The customers\' outage costs that the circuit upgrades avoid over 20 years, in today\'s dollars. Negative when the costs rise.'
    assert all(_plainTip(text) for text in list(tips.values()) + [text for texts in npvTips.values() for text in texts.values()])
    assert model.npvTooltips(model.readInputs({**model.defaultInputs(), 'analysisYears': '1'}))['utility']['analysisPeriodCosts'].endswith(' cost the utility over 1 year, in today\'s dollars.')
    # The pie has a type for each costs row, so two three-phase reclosers are one slice and a single-phase one another,
    # a generator with its islanding switch and disconnect one slice, and a custom part priced by its own costs a type of its own.
    price = model._priced(model.parseCosts(bundledFile(model.DEFAULT_COSTS)))
    threePhase = [model.UpgradeSet(f'r{k}', [model.ProtectiveDevice('r', 'recloser', element, **price('recloser_3_phase'), feeder=feeder)], origin='default model upgrade') for k, element in enumerate(('line.l_3030_3035', 'line.l_2003_2004'))]
    single = model.UpgradeSet('r1', [model.ProtectiveDevice('r', 'recloser', 'line.l_3015_3018', **price('recloser_1_phase'), feeder=feeder)], origin='default model upgrade')
    generator = model.UpgradeSet('g', [model.BackupDER('g', 'generator', 'load_2029', **price('generator', 10), feeder=feeder, kw=10.0, fuelGal=50.0)] + [model.GeneratorEquipment('g', kind, 'load_2029',
        **price(kind, 10), feeder=feeder, kw=10.0) for kind in ('islanding_switch', 'generator_disconnect')], origin='default model upgrade')
    ownTie = model.UpgradeSet('Feeder 2 to 3 tie', [model.TieSwitch('Feeder 2 to 3 tie', 'tie', None, 100, 25000, 40, 0, feeder, 'a tie', buses=('bus2034', 'bus3001'), lengthFt=1000.0)])
    # A switch bought with a tie and the remote control of the tie's switch is one slice, and so is a generator with its
    # islanding switch and disconnect.
    switchTie = model.UpgradeSet('st', [model.ProtectiveDevice('st', 'switch', 'line.l_2032_2033', **price('switch'), feeder=feeder), model.TieSwitch('st', 'tie', None, **price('tie'), feeder=feeder,
        buses=('bus2034', 'bus3001'), lengthFt=1000.0)], origin='default model upgrade')
    switchTie.upgrades.append(model.TieRemoteControl('st', 'automation', None, **price('switch_remote_control'), feeder=feeder, tieKey=switchTie.upgrades[1].tieKey(), buses=('bus2034', 'bus3001'), minutes=1.0))
    breakdown = model.upfrontBreakdown(threePhase + [single, generator, ownTie, switchTie])
    pie = {s['upgrade']: s['upfront_cost'] for s in breakdown}
    assert pie == {'Three-phase recloser': 80000, 'Single-phase recloser': 5000, 'Generator': generator.upfront(), 'Tie (Feeder 2 to 3 tie)': 125000,
        'Switch + Tie + Remote control at a switch': switchTie.upfront()}, pie
    assert all(list(s) == ['upgrade', 'upfront_cost', 'share'] for s in breakdown) and model.upfrontBreakdown([]) == []
    # The equipment map's colors. Every color of EQUIPMENT_COLORS is one of the twenty of tab20Colors in the shared map code,
    # and none is the restoration times map's red for a failed component, which the model's own map code holds.
    mapCode = Path(omf.omfDir, 'static', 'geoJsonMap', 'v3')
    tab20 = re.findall(r'#[0-9a-f]{6}', re.search(r'static tab20Colors = \[([^\]]*)\]', (mapCode / 'colorModal.js').read_text()).group(1))
    failedRed = re.search(r"static specialColors = \['(#[0-9a-f]{6})'\]", (mapCode / 'outageResilienceColorModal.js').read_text()).group(1)
    assert len(tab20) == 20 and failedRed == '#ff0000' and failedRed not in model.EQUIPMENT_COLORS.values() and all(color in tab20 for color in model.EQUIPMENT_COLORS.values())
    assert set(model.EQUIPMENT_KINDS) == set(model.EQUIPMENT_COLORS) | {'islanding_switch', 'generator_disconnect'} and model.rgbaCode('#fc68a2') == 'rgba(252, 104, 162, 1)'
    assert [model.partLine(feeder, generator, m) for m in generator.upgrades] == ['Generator at load_2029', 'Islanding switch', 'Generator disconnect'] and model.partLine(feeder, ownTie, ownTie.upgrades[0]) == 'Tie bus2034 to bus3001'
    _raises('has no row of the default model upgrade costs', model.partType, model.UpgradeSet('x', origin='default model upgrade'), model.ProtectiveDevice('f', 'fuse', 'line.l_3015_3018', 3000, 0, 20, 0, feeder))
    # The Upgraded circuit table under the equipment map on the same two. Each row lists its outages in order of ID, each with
    # its causes and components, and its parts by their types and places. The rows run by their lowest
    # outage and then in the order the upgrades went in.
    upgradedRows, creditedParts = model.equipmentUpgradedTable(feeder, list(history), options, saved, fuel, base, both)
    assert [r['option'] for r in upgradedRows] == list(dict.fromkeys(r['option'] for r in rows)) and all([l['outage_id'] for l in r['lines']] == sorted((l['outage_id'] for l in r['lines']), key=model._naturalKey) for r in upgradedRows)
    # The lines of the Upgrades cell under the restoration times map, for each outage a row lists, a line for each part of each
    # upgrade credited on it in the rows' order, its type and then its place.
    ugLine = f'Single-phase undergrounding at {upgradedRows[[r["option"] for r in upgradedRows].index(underground.name)]["parts"][0]["location"]}'
    expectedLines = {}
    for r in upgradedRows:
        for l in r['lines']:
            expectedLines.setdefault(l['outage_id'], []).append('Fuse at l_3015_3018' if r['option'] == fuse.name else ugLine)
    assert {outageId: [line for line, _ in parts] for outageId, parts in creditedParts.items()} == expectedLines, creditedParts
    # Each credited part's item is the one the equipment map draws for it, which says which failed components it sits on.
    assert all(item in model.equipmentItems(feeder, fuse.upgrades + underground.upgrades) for parts in creditedParts.values() for _, item in parts)
    byOption = {r['option']: r for r in upgradedRows}
    fuseLine = next(l for l in byOption[fuse.name]['lines'] if l['outage_id'] == '4')
    assert fuseLine['cause'] == model.causeWords(next(e.category for e in history if e.id == '4')) and set(fuseLine) == {'outage_id', 'cause', 'components', 'types'}
    assert fuseLine['types'] == ' + '.join(model.failedTypes(feeder, next(e for e in history if e.id == '4')))
    assert [(p['upgrade'], p['location'], p['spans']) for p in byOption[fuse.name]['parts']] == [('Fuse', 'l_3015_3018', [])] and byOption[fuse.name]['find'] == ['l_3015_3018', 'bus3015', 'bus3018']
    spans = feeder.topology().lateralSpans('line.l_3015_3018')
    ugPart = byOption[underground.name]['parts'][0]
    assert ugPart['upgrade'] == 'Single-phase undergrounding' and ugPart['spans'] == byOption[underground.name]['find'][:len(spans)] == [feeder.label(s) for s in spans] and ugPart['location'].startswith(f'{len(spans)} spans, ')
    # On the two, the Circuit upgrades NPV chart's customer NPV is the customers' avoided outage cost, with no new equipment
    # and labor cost, and the utility's NPV is its avoided outage cost less the new equipment and labor cost, each value a
    # yearly amount of the two over the 20 years at 7%. The pie's slices add up to the upfront costs, largest first.
    values = model.npvChart(both, 0.07, 20)
    customerNpv, utilityNpv, annuity = values['customer'], values['utility'], model._annuity(0.07, 20)
    assert customerNpv['npv'] == customerNpv['avoided'] and customerNpv['analysisPeriodCosts'] == 0 and abs(utilityNpv['avoided'] - utilityNpv['analysisPeriodCosts'] - utilityNpv['npv']) < 0.05
    assert abs(utilityNpv['analysisPeriodCosts'] - both.totals['annual_cost'] * annuity) < 0.01 and abs(customerNpv['avoided'] - both.totals['avoided_cost'] * annuity) < 0.01
    assert abs(utilityNpv['avoided'] - both.totals['avoided_utility_cost'] * annuity) < 0.01
    slices = model.upfrontBreakdown(options)
    assert [s['upgrade'] for s in slices] == ['Single-phase undergrounding', 'Fuse'] and abs(sum(s['upfront_cost'] for s in slices) - (fuse.upfront() + underground.upfront())) < 0.01 and abs(sum(s['share'] for s in slices) - 1) < 1e-3
    # A swap: a recloser picked in place of a switch at l_3030_3035 takes over the switch's credit, so its credits are its
    # whole change from the existing circuit, outage by outage.
    switch = model.UpgradeSet('switch', [model.ProtectiveDevice('s', 'switch', 'line.l_3030_3035', 8000, 0, 20, 0, feeder)], origin='default model upgrade')
    recloser = model.UpgradeSet('recloser', [model.ProtectiveDevice('r', 'recloser', 'line.l_3030_3035', 30000, 0, 20, 0, feeder)], origin='default model upgrade')
    withSwitch = evaluator.evaluate(model.UpgradeSet('Switch', switch.upgrades), details=True)
    withRecloser = evaluator.evaluate(model.UpgradeSet('Recloser', recloser.upgrades), details=True)
    swapped, _, swappedReasons = model.pickOrderShares(evaluator, [(switch, None, withSwitch), (recloser, switch, withRecloser)], [recloser])
    # Its reasons are the net effect of the switch's step and its own, from before the switch to after the recloser, so every
    # outage its credit changes has a reason, and on each one they are what a single step from the existing circuit to the
    # recloser gives.
    assert all(swappedReasons[0][o] for o in swapped.index if abs(swapped.at[o, 0]) > 1e-6), swappedReasons
    baseLoads, recloserLoads = model.loadInterruptions(evaluator.details(base), 5.0), model.loadInterruptions(withRecloser, 5.0)
    direct = model.reasonsBetween(baseLoads, recloserLoads, base.outageRows['weight'], withRecloser.outageRows['weight'], model.changedLoads(baseLoads, recloserLoads), set(base.outageRows.index))
    assert all(swappedReasons[0][o] == direct[o] for o in swapped.index if abs(swapped.at[o, 0]) > 1e-6), (swappedReasons, direct)
    assert (model.yearlyOutageCost(base) - model.yearlyOutageCost(withSwitch)).abs().max() > 1 and set(swapped.index) == set(base.outageRows.index)
    assert (swapped[0] - (model.yearlyOutageCost(base) - model.yearlyOutageCost(withRecloser))).abs().max() < 1e-6
    # The generator-supported loads table of the loads with a generator, the civic lateral's, which lose power in outage 4 on
    # the existing circuit, here with a generator option at each and a backup sweep of each generator as the run gives it. A
    # row has the load's own costs in input_customers.csv, None where it gives none, the cost of its generator with its islanding
    # switch and disconnect, the sweep's size, runtime and fuel, and its hours without power a year on the upgraded circuit,
    # which add up to the Total row's customer-hours, below the existing circuit's.
    civic = [model.UpgradeSet(f'g{load}', [model.BackupDER(f'g{load}', 'generator', load, **price('generator', 10), feeder=feeder, kw=10.0, fuelGal=19.0)] + [model.GeneratorEquipment(f'g{load}', kind, load,
        **price(kind, 10), feeder=feeder, kw=10.0) for kind in ('islanding_switch', 'generator_disconnect')], origin='default model upgrade') for load in TEST_CIVIC]
    sweeps = [{'option': option.name, 'load': load, 'loads': 1, 'generator_kw': 10.0, 'fuel_gal': 19.0, 'fuel_hours_at_average_load': 25.0} for option, load in zip(civic, TEST_CIVIC)]
    generatorRows, generatorTotal = model.generatorLoadsTable(feeder, customers, options + civic, sweeps, base, both)
    info = customers.table.loc[list(TEST_CIVIC)]
    assert [r['load'] for r in generatorRows] == list(TEST_CIVIC) and all(r['generator_cost'] == civic[0].upfront() > 0 and (r['generator_kw'], r['runtime_hours'], r['fuel_gal']) == (10.0, 25.0, 19.0)
        for r in generatorRows)
    assert [(r['cost_per_interruption'], r['value_of_lost_load']) for r in generatorRows] == [(None if pd.isna(c) else c, None if pd.isna(v) else v) for c, v in zip(info['cost_per_interruption'], info['value_of_lost_load'])]
    assert set(generatorTotal) == {'load', 'generator_cost', 'generator_kw', 'fuel_gal', 'hours_upgraded'} and generatorTotal['generator_cost'] == 4 * civic[0].upfront()
    assert (generatorTotal['generator_kw'], generatorTotal['fuel_gal']) == (40.0, 76.0) and all(r['hours_upgraded'] >= 0 for r in generatorRows)
    assert abs(generatorTotal['hours_upgraded'] - both.totals['customer_hours_of_loads_with_generators']) < 0.01 and abs(sum(r['hours_upgraded'] for r in generatorRows) - generatorTotal['hours_upgraded']) < 0.05
    assert generatorTotal['hours_upgraded'] < model.generatorLoadsTable(feeder, customers, civic, sweeps, base, None)[1]['hours_upgraded'] == round(base.totals['customer_hours_of_loads_with_generators'], 2)
    # A generator that serves more than its own load, two sweeps of one load, or a load without its generator's sweep, is an
    # error, and with no load with a generator the table has no rows.
    _raises('does not serve one load of its own', model.generatorLoadsTable, feeder, customers, civic, [{**sweeps[0], 'loads': 2}] + sweeps[1:], base, both)
    _raises('does not serve one load of its own', model.generatorLoadsTable, feeder, customers, civic, sweeps + sweeps[:1], base, both)
    _raises('are not the loads of the backup generators', model.generatorLoadsTable, feeder, customers, civic, sweeps[1:], base, both)
    alone = copy.copy(customers)
    alone.generatorLoads = set()
    assert model.generatorLoadsTable(feeder, alone, [], [], base, None) == ([], None)


def _runPlace(name=''):
    ''' The model directory of a test run, admin/Automated Testing of outageResilience and then name in the full runs' temporary
	folder (runsDir). '''
    return pJoin(runsDir(), 'admin', 'Automated Testing of ' + model.modelName + name)


def _runInputs(loc):
    ''' A test run's inputs, as omf keeps them in its allInputData.json. '''
    return json.loads(Path(loc, 'allInputData.json').read_text())


def _prepared(name, files=None, circuit=None):
    ''' A new model directory for a test run (_runPlace(name)), with files written into it ({file name: text}) and circuit (a
	public feeder's name) in place of the bundled one. '''
    loc = _runPlace(name)
    shutil.rmtree(loc, ignore_errors=True)
    model.new(loc)
    if circuit:
        os.remove(pJoin(loc, model.DEFAULT_FEEDER + '.omd'))
        shutil.copyfile(Path(omf.omfDir, 'static', 'publicFeeders', circuit + '.omd'), pJoin(loc, circuit + '.omd'))
    for file, text in (files or {}).items():
        Path(loc, file).write_text(text)
    return loc


# The restoration times map's note on its table's explanations, with a record of outages.
EXPLANATION_NOTE = 'Outage time explanation in the table under the map says why the outage went as it did on the tab\'s circuit, as in the Outage log.'


def _explanationsAgree(data):
    ''' The Outage time explanation of every outage of a run on each circuit against the numbers the run reports, read from the
	text alone. It names the device that clears the fault, its loads without power for longer than the Momentary Threshold are
	the customers out, the loads an island carries through the outage are the ones that loads_carried_by_island lists, an island
	that gives no cover carries none of its loads, and the outage happens less often exactly when the text says so. The counts of
	an outage that can go more than one way are weighed by the ways' shares. Returns how many explanations it checked. '''
    word = lambda text: 1 if text == 'its load' else int(re.search(r'[\d,]+', text).group().replace(',', ''))
    lasting = re.compile(r'([\d,]+) (?:other )?loads?(?: \([^)]*\))? (?:(?:is|are) out until the repair|(?:comes? back after|(?:is|are) out for) ([\d.,]+) (s|min|h))')
    # A load that switching brings back within the Momentary Threshold is no customer out.
    long = lambda time, unit: not unit or float(time.replace(',', '')) * {'s': 1 / 60, 'min': 1, 'h': 60}[unit] > data['settings']['momentaryMinutes']
    own = r'(its load|its [\d,]+ loads|[\d,]+ of its [\d,]+ loads)'
    islands = {row['island_name'] for row in data['islandLoads']}
    existing, checked = data['portfolioNames'][0], 0
    for outage in data['outages']:
        for name in data['portfolioNames']:
            row = outage['results'][name]
            text, before = row['outage_time_explanation'], outage['results'][existing]['weight']
            what = (outage['outage_id'], name, text)
            assert text and not re.search(r'OpenDSS|IEEE|ANSI|NFPA| = | x |None|nan\b|  ', text), what
            checked += 1
            lessOften = 'as often as before' in text or 'no longer happens' in text
            assert lessOften == (row['weight'] < before) or abs(row['weight'] - before) <= 1e-4, what
            if 'no longer happens' in text or 'so the outage does not happen.' in text:
                assert row['weight'] == 0, what
                continue
            assert all('he source ' in text if device == 'source' else device in text for device in row['device'].split(', ') if device), what
            ways = [(float(share) / 100, way) for share, way in re.findall(r'In ([\d.e-]+)% of the cases: (.*?)(?= In [\d.e-]+% of the cases:|$)', text)] or [(1.0, text)]
            # A generator or an island whose hours depend on when an outage without a date starts has no one count.
            if 'the outage can start in' in text or 'by the hour the outage starts in' in text or 'ways make up' in text or re.search(r'generators at [^.]* more ', text):
                continue
            out = 0.0
            for share, way in ways:
                out += share * sum(int(n.replace(',', '')) for n, time, unit in lasting.findall(way) if long(time, unit))
                failed = re.search(r'(Load .*?) failed and (?:is|are) out until', way)
                out += share * (len(re.findall(r'load ', failed.group(1), re.I)) if failed else 0)
                for sentence in re.findall(r'(?:[^.]|\.(?=\d))+\.', way):
                    ranOut = re.search(rf'(?:carries|gives) {own} .*runs out', sentence)
                    many = re.search(r'Each of the generators at (.*?) (?:carries|gives)', sentence)
                    out += share * (word(ranOut.group(1)) * (len(re.split(', | and ', many.group(1))) if many else 1) if ranOut else 0)
            assert abs(out - row['customers']) <= 5e-3 * max(1, out if len(ways) > 1 else 0), (out, row['customers'], what)
            if islands and len(ways) == 1:
                carried = [load for load in row['loads_carried_by_island'].split(', ') if load]
                said = re.findall(rf'([\w-]+) carries {own} (?:for the whole outage|until switching|after a 10-second takeover, but not)', text)
                assert sum(word(count) for island, count in said if island in islands) == len(carried), what
                for island in re.findall(r'([\w-]+) gives no cover, because', text):
                    assert not {r['load_name'] for r in data['islandLoads'] if r['island_name'] == island} & set(carried), what
    return checked


def _run(loc, inputs=None, keep=False, cleared=('customers',)):
    ''' Run the model in loc through the framework, with inputs ({key: value}) set first, and return its allOutputData. The
	Budget is blank unless inputs give one, since the tests run with no limit unless they test the Budget. The file inputs
	in cleared are cleared first as the page's Clear and omf's runModel leave them, the file their stored name names out of
	the model's directory and their name box empty. cleared is the Customer File alone unless a test names others or none,
	since the tests price every load by the class its phases give unless they test a customers file, as the default run
	tests the bundled one. With keep the run keeps its runtime directory (RUNTIME_DIR) for the tests that read the files in
	it, KEEP_RUNTIME_FILE_DIRECTORY being True for that run alone in the model's module, which the framework runs. '''
    inputs = {**_runInputs(loc), 'budget': '', **{key + 'FileName': '' for key in cleared}, **(inputs or {})}
    for key in cleared:
        Path(loc, inputs[key + 'DataFileName']).unlink(missing_ok=True)
    Path(loc, 'allInputData.json').write_text(json.dumps(inputs, indent=4))
    framework = getattr(omf.models, model.modelName)
    saved = framework.KEEP_RUNTIME_FILE_DIRECTORY
    framework.KEEP_RUNTIME_FILE_DIRECTORY = keep
    try:
        __neoMetaModel__.runForeground(loc)
    finally:
        framework.KEEP_RUNTIME_FILE_DIRECTORY = saved
    assert not os.path.isfile(pJoin(loc, 'stderr.txt')), open(pJoin(loc, 'stderr.txt')).read()
    data = json.loads(Path(loc, 'allOutputData.json').read_text())
    # Every full run's explanations agree with its numbers, on both circuits, and its file by month with its outage timeline.
    assert _explanationsAgree(data) == len(data['outages']) * len(data['portfolioNames'])
    _monthsAgree(data, loc)
    return data


def _timelineTotals(statistics, circuit):
    ''' The months of a circuit's bars in the Outage timeline chart with each bar's minutes, {month: minutes}, as the page adds them
	up. A month with no outage has no bar, and one whose outages leave no sustained interruption has a bar of 0. '''
    bars = {month: [values[k] for values in statistics[circuit]['timeline'].values() if values[k] is not None] for k, month in enumerate(statistics['months'])}
    return {month: sum(values) for month, values in bars.items() if values}


def _monthsAgree(data, loc):
    ''' The file by month of a full run with a record (RECORD_MONTHS_FILE) has the months and the totals of the Outage timeline
	chart, for each circuit the chart shows. The chart has a cause's minutes to a tenth. '''
    if data['recordResults'] is None:
        assert not Path(loc, model.RECORD_MONTHS_FILE).exists() and data['statistics']['months'] == []
        return
    file = pd.read_csv(Path(loc, model.RECORD_MONTHS_FILE))
    assert list(file['circuit'].unique()) == data['portfolioNames']
    for circuit, name in zip(('existing', 'upgraded'), data['portfolioNames']):
        rows, bars = file[file['circuit'] == name], _timelineTotals(data['statistics'], circuit)
        assert rows['month'].tolist() == list(bars), (name, rows['month'].tolist(), list(bars))
        assert all(abs(seconds / 60 - minutes) <= 0.05 * len(data['statistics']['causes']) + 1e-6 for seconds, minutes in zip(rows['customer_outage_seconds'], bars.values())), (name, rows, bars)
        assert rows['customer_outage_seconds'].tolist() == [round(row[circuit] * 60, 3) for row in data['recordResults']['months']]


def _record(name):
    ''' Return the bundled record of this name as a run's input_outages.csv, as omf saves an upload of one. '''
    return {model.DEFAULT_OUTAGES: bundledFile(name).read_text()}


def _logged(loc):
    ''' The warnings log a run wrote in loc (WARNINGS_LOG_FILE), a DataFrame of its one column warning, a row per warning in
	the order the run made them, which is as many as the run counts. It is an error when the file has any other column. '''
    log = pd.read_csv(Path(loc, model.WARNINGS_LOG_FILE), dtype=str, keep_default_na=False)
    assert list(log.columns) == ['warning'] and len(log) == json.loads(Path(loc, 'allOutputData.json').read_text())['loggedWarnings'], list(log.columns)
    return log


def _methods(loc):
    ''' Read the methods log a run wrote in loc (METHODS_LOG_FILE) and return its one column's lines as a list, in the
	order the run made them. It is an error when the file has any other column. '''
    log = pd.read_csv(Path(loc, model.METHODS_LOG_FILE), dtype=str, keep_default_na=False)
    assert list(log.columns) == [model.METHODS_LOG_COLUMN], list(log.columns)
    return log[model.METHODS_LOG_COLUMN].tolist()


def _notes(loc):
    ''' Read the notes on the page's charts and tables from the methods log a run wrote in loc and return them as {key of
	NOTE_NAMES: [note, ...]}, each without the name its line opens with. The note lines are the log's last lines, every line
	from the first of them on is one, and they run in the order of NOTE_NAMES, so it is an error when they do not. '''
    lines, names = _methods(loc), list(model.NOTE_NAMES.items())
    def keyOf(line):
        # The index in names of the chart or table a line names, or None for a line of the run's methods.
        return next((k for k, (_, name) in enumerate(names) if line.startswith(name + '. ')), None)
    first = next(n for n, line in enumerate(lines) if keyOf(line) is not None)
    notes, keys = {key: [] for key in model.NOTE_NAMES}, [keyOf(line) for line in lines[first:]]
    assert None not in keys and keys == sorted(keys), lines[first:]
    for line, k in zip(lines[first:], keys):
        notes[names[k][0]].append(line[len(names[k][1]) + 2:])
    return notes


def _testDefaultModelUpgradeRuns():
    ''' The first set of full model runs, the default model upgrades, alone or on top of the three rows of the bundled custom user
	upgrades file, the defaults with the 13-outage test record and the Custom User Upgrades file cleared (the bundled iowa240
	circuit as it is, with no protective devices of its own, so every line fault clears at the breaker the model assumes at
	its feeder's head), the defaults themselves on the four-outage default input_outages.csv with the bundled customers file and
	the bundled custom user upgrades, with no Budget and with the form's $250,000 Budget, a bus without coordinates, failure
	rates, a GridLAB-D circuit, a floor nothing reaches, the Budget's run with a relay of the circuit's own whose pickup
	refuses the ties the search tries, the errors that stop a run, and the page. Every other run has no customer file. '''
    modelLoc, inputsOf, prepared, run = _runPlace(), _runInputs, _prepared, _run
    record13 = _record(model.TEST_OUTAGES)
    # The run proposes default model upgrades alone, so it has the Custom User Upgrades file cleared, as the form's Clear
    # leaves it. It keeps its runtime directory, since the tests below read two of its files, the map page's coloring copy of
    # the circuit and the circuit as the model reads it.
    outData = run(prepared('', record13), keep=True, cleared=('customers', 'customUserUpgrades'))
    outMethods = _methods(modelLoc)
    # The run-time estimate omf stored when the run started and shows while it runs, from the circuit's 194 loads and the
    # record's 13 outages, about 18 seconds.
    assert inputsOf(modelLoc)['runtimeEst_min'] == model.runtimeEstimate(modelLoc) == 0.3
    summary = outData['summary']
    # Only the existing circuit and the upgraded circuit, with the search's picks, are reported. The generated options are in the
    # greedy log only.
    assert [row['circuit'] for row in summary] == ['Existing circuit', 'Upgraded circuit'] == outData['portfolioNames'] and outData['upgradedName'] == 'Upgraded circuit'
    assert outData['upgrades'][0]['option'].startswith('Default model upgrade: ')
    assert outData['settings']['fuseCoordination'] == 'saving' and outData['settings']['defaultModelUpgrades'] == 'on'
    existingResult = summary[0]
    # The two buckets on every row: the customers' cost and the utility's with its parts (credits inside), restoration crews
    # among them.
    assert all(abs(row['utility_cost'] - row['utility_margin'] - row['utility_crews'] - row['utility_restoration'] - row['utility_materials'] - row['credit_cost']) < 0.05 for row in summary)
    assert existingResult['customer_cost'] > existingResult['utility_cost'] > 0 and existingResult['utility_restoration'] > 0
    assert existingResult['annual_cost'] == 0 and existingResult['avoided_cost'] == 0 and existingResult['avoided_utility_cost'] == 0 and existingResult['fuel_cost'] == 0
    assert len(outData['outages']) == 13 and all(set(e['results']) == set(outData['portfolioNames']) for e in outData['outages'])
    # iowa240 has no protective devices of its own, so the model assumes a breaker where each of its three feeders leaves the
    # substation. Every line outage clears at its feeder's breaker and interrupts that feeder, and the fused service
    # transformers' outages clear at their fuses. Nothing but transformers lies above the breakers, so no outage clears at
    # the source. The run warns about the assumed breakers, then that it has no custom user upgrades file, about the
    # circuit's map, drawn smaller than its lines, which the generated ties' lengths rest on, about its two loads with no kW,
    # about the fuse at l_3015_3018, on an overhead lateral, which fuse saving cannot save at the 3,311 A of its faults, so it
    # works under fuse blowing, each fuse being checked at its own fault currents, and about the second fault study's finding
    # with the picked tie closed, and those are its only warnings, every one in the warnings log, whose one column holds them.
    # The page shows none of them, and its line at the top gives their count. The fuse is a 65T, the smallest link that
    # coordinates with the 6T transformer fuses below it up to their 3,311 A, and the breaker assumed at cb_301 above it picks
    # up at twice that, 130 A.
    logged = _logged(modelLoc)
    warnings = logged['warning'].tolist()
    assert list(logged.columns) == ['warning'] and outData['loggedWarnings'] == len(warnings) == 6 and 'warnings' not in outData and os.path.isfile(pJoin(modelLoc, model.WARNINGS_LOG_FILE))
    devices = [e['results']['Existing circuit']['device'] for e in outData['outages']]
    assert all(device in ('cb_101', 'cb_201', 'cb_301') for device, e in zip(devices, outData['outages']) if e['component_type'] != 'service_transformer') and 'source' not in devices
    assert {'cb_101', 'cb_201', 'cb_301', 't_3052', 't_3098', 't_3132'} == set(devices)
    assert len(warnings) == 6 and warnings[0] == ('Each feeder is assumed to have a circuit breaker where it leaves the substation. Feeders cb_101, cb_201 and '
        'cb_301 have none in the circuit, so the model adds one at the head of each and writes them into the upgraded circuit file.') and warnings[2] == model.checkTieMap(model.Feeder(
        model.readCircuit(pJoin(modelLoc, model.DEFAULT_FEEDER + '.omd'))[0], []))[0], warnings
    assert warnings[1] == ('The run has no custom user upgrades file, so no custom user upgrade is installed, and the circuit upgrades are the default model upgrades the search '
        'picks.') and not os.path.exists(pJoin(modelLoc, model.DEFAULT_CUSTOM_USER_UPGRADES))
    assert warnings[3].startswith('2 load(s) have an average kW of 0 and no cost_per_interruption, so') and warnings[3].endswith(': load_2028, load_3139.'), warnings
    assert warnings[4] == ('Fuse saving, the Fuse Coordination setting, cannot work at the fault currents of 1 fuse, so it works under fuse blowing instead, blowing on a temporary '
        'fault below it, its customers out until a crew replaces it, and blinking nobody above it. The fuse is l_3015_3018 (the breaker at cb_301 above it saves it only below 1,928 A, and its '
        'faults reach 3,311 A).'), warnings
    # The second fault study closes the picked tie from bus2035 to bus3001 with cb_202 open, as in its restoration that moves the
    # most load. The picked sectionalizer at l_2019_2021 then sees fault current from its load side, and the 50T at l_2021_2022
    # sees 3,223 A at the transformer fuses below it, past the 3,200 A it coordinates to, so the run suggests a sectionalizer
    # there. No breaker or recloser the model sets needs a second setting group.
    assert warnings[5] == ('With the tie from bus2035 to bus3001 closed and cb_202 open, as in the restoration that moves the most load through the tie from the bus3001 side, '
        'the sectionalizer at l_2019_2021 sees fault current from its load side. The fuse at l_2021_2022 '
        'fails on its coordination with the fuses below it, as it coordinates with a 6 A fuse below it only up to 3,200 A, and the largest fault at the fuses below it is 3,223 A. A fuse '
        'has one link for both states, so a sectionalizer in place of the fuse at l_2021_2022 would suit them both. The restorations through the tie keep their credit, since this study '
        'checks the protection and simulates no fault while the tie is closed.'), warnings[5]
    assert any(line.startswith('The second fault study solves the upgraded circuit') and 'the tie from bus2035 to bus3001 closed with cb_202 open.' in line for line in outMethods)
    notes = {row['option']: row['notes'] for row in outData['upgrades']}
    assert notes['Default model upgrade: fuse at l_3015_3018'] == 'A 65T fuse link (tlink curve) in a 100 A cutout.' and notes['Default model upgrade: fuse at l_2021_2022'] == 'A 50T fuse link (tlink curve) in a 100 A cutout.'
    assert any(line.startswith('Protective devices are sized and set by the protection rules') and 'The breaker the model assumes at cb_301 has phase pickup 130 A and ground pickup 130 A' in line
        and 'The breakers the model assumes are set for the upgraded circuit, since the devices below a breaker set it.' in line for line in outMethods)
    # The three maps, each with two tabs, Existing circuit and Upgraded circuit, drawn from one map page whose six coloring files
    # are the tabs', in the order of the maps, each colored on load. The equipment files color as multicolored shapes, the zone
    # files by nested zones, the Existing circuit tab's first so that the Upgraded circuit tab keeps its zone colors, and the
    # restoration files by their values (useRestorationColoring), from their SAIDI column. The equipment and zones files' label
    # is their legend's title, and the zones files' legends have a show/hide box on each row (useShowHide). The restoration
    # files' columnLabels title each outage column's legend on its tab with "Customer outage time: " and the outage's total there. The
    # equipment and restoration files' emptyLegends give the sentence a legend with no row shows, for an equipment file's
    # column color and for each all outages column of a restoration file, and the zones files have none. The Upgraded circuit
    # tab's restoration file has specialValues, the words of its failed components that credited upgrades sit on, each with
    # whether the map draws the failed component's red first and the upgrades' colors, in the order of the equipment map's
    # legend of their kinds.
    recordSpecials = {'Failed component with recloser and vegetation trimming': {'failed': True, 'colors': ['#ad922b', '#11da8d']},
        'Failed component with vegetation trimming': {'failed': True, 'colors': ['#11da8d']}, 'Failed component with animal guard': {'failed': True, 'colors': ['#3c9598']}}
    coloringFiles = json.loads(Path(modelLoc, model.RUNTIME_DIR, 'color.omd').read_text())['attachments']['coloringFiles']
    tabFiles = [model.EQUIPMENT_EXISTING_FILE, model.EQUIPMENT_NEW_FILE, model.ZONES_EXISTING_FILE, model.ZONES_UPGRADED_FILE, model.RESTORATION_EXISTING_FILE, model.RESTORATION_UPGRADED_FILE]
    assert list(coloringFiles) == tabFiles and [tab['file'] for key in ('equipment', 'zones', 'restoration') for tab in outData['maps'][key]['tabs']] == tabFiles
    columnLabels = [{o['column']: f'Customer outage time: {o["totals"][tab]}'.replace(' h', '\u00a0h') for o in outData['maps']['restoration']['outages']} for tab in (0, 1)]
    emptyRestoration = {'SAIDI (minutes out a year)': 'There were no sustained interruptions.', 'SAIFI (interruptions a year)': 'There were no sustained interruptions.',
        'CAIDI (minutes per interruption)': 'There were no sustained interruptions.', 'MAIFI_E (momentary events a year)': 'There were no momentary events.'}
    assert [{k: v for k, v in entry.items() if k != 'csv'} for entry in coloringFiles.values()] == [
        {'label': 'Existing equipment', 'useMulticoloredShapes': True, 'emptyLegends': {'color': 'There is no existing equipment.'}, 'colorOnLoadColumnIndex': '1'},
        {'label': 'New equipment', 'useMulticoloredShapes': True, 'emptyLegends': {'color': 'There is no new equipment.'}, 'colorOnLoadColumnIndex': '1'},
        {'label': 'Existing protection zones', 'useNestedColoring': True, 'useShowHide': True, 'colorOnLoadColumnIndex': '1'},
        {'label': 'Upgraded protection zones', 'useNestedColoring': True, 'useShowHide': True, 'colorOnLoadColumnIndex': '1'},
        {'useRestorationColoring': True, 'columnLabels': columnLabels[0], 'emptyLegends': emptyRestoration, 'colorOnLoadColumnIndex': '1'},
        {'useRestorationColoring': True, 'columnLabels': columnLabels[1], 'emptyLegends': emptyRestoration, 'specialValues': recordSpecials, 'colorOnLoadColumnIndex': '1'}]
    assert list(coloringFiles[model.RESTORATION_UPGRADED_FILE]['specialValues']) == list(recordSpecials)
    assert len(columnLabels[0]) == 13 and all(title.startswith('Customer outage time: ') and title.endswith(' (actual)') for title in columnLabels[0].values())
    assert [o['id'] for o in outData['maps']['restoration']['outages'] if columnLabels[1][o['column']].endswith(' (weighted)')] == ['1', '3', '10'] and all(
        title.startswith('Customer outage time: ') and title.endswith((' (actual)', ' (weighted)')) for title in columnLabels[1].values())
    # The maps are drawn from the upgraded circuit file. Every object of the upload keeps its place, and the upgraded
    # circuit adds the new tie and a dot for the generator, half the median map length of the circuit's spans from its
    # load's, in the compass direction clearest of the map's lines, which every Existing circuit tab hides.
    # The breakers, reclosers, fuses and switch controls the upgraded circuit file adds have no place on the map and are left out.
    upload = json.loads(Path(modelLoc, model.DEFAULT_FEEDER + '.omd').read_text())['tree']
    drawn = json.loads(Path(modelLoc, model.RUNTIME_DIR, 'color.omd').read_text())['tree']
    placed = {(ob.get('object'), ob.get('name')): (ob.get('latitude'), ob.get('longitude')) for ob in upload.values()}
    shown = {(ob.get('object'), ob.get('name')): (ob.get('latitude'), ob.get('longitude')) for ob in drawn.values()}
    added = sorted(name for (kind, name) in set(shown) - set(placed))
    generators = [ob for ob in drawn.values() if ob.get('object') == 'generator']
    assert set(placed) <= set(shown) and all(shown[key] == placed[key] for key in placed) and added == sorted([ob['name'] for ob in generators] + ['tie_bus2035_bus3001'])
    genLoad = next(ob for ob in drawn.values() if ob.get('object') == 'load' and ob.get('name') == 'load_2029')
    genFeet = model._mapFeet(float(genLoad['longitude']), float(genLoad['latitude']), float(generators[0]['longitude']), float(generators[0]['latitude']))
    assert len(generators) == 1 and abs(genFeet - model.Feeder(model.readCircuit(pJoin(modelLoc, model.DEFAULT_FEEDER + '.omd'))[0], []).mapSpans()['map_ft'].median() / 2) < 0.01, (generators, genFeet)
    # Its spot is the one of the eight compass directions farthest from the map's lines. A line runs east from load_2029's bus,
    # so the dot is not due east of the load. With one segment running east from a point, the spot goes north, the first
    # direction after east among the ones as far from it, and with no segment, or no distance, east or the point itself.
    assert abs(float(generators[0]['latitude']) - float(genLoad['latitude'])) > 1e-7, (generators[0], genLoad)
    north = model.clearestSpot(np.array([[0.0, 0.0, 100.0, 0.0]]), 10.0)
    assert abs(north[0]) < 1e-9 and abs(north[1] - 10.0) < 1e-9 and model.clearestSpot(np.zeros((0, 4)), 10.0) == (10.0, 0.0) and model.clearestSpot(np.array([[0.0, 0.0, 100.0, 0.0]]), 0.0) == (0.0, 0.0), north
    assert all(sorted(outData['maps'][key]['tabs'][0]['hide']) == added and outData['maps'][key]['tabs'][1]['hide'] == [] for key in outData['maps'])
    assert not {name for (kind, name) in shown if kind in ('relay', 'recloser', 'fuse', 'swtcontrol')}
    # The equipment map. The Existing circuit tab colors the existing equipment, the 3 breakers the model assumes on cb_101, cb_201
    # and cb_301 cyan (#46fef7) and the 9 switches yellow (#ffff00), each on its line and the dots at its ends, and the 143 cable
    # spans blue (#566eee) with the 157 dots at their ends once each. So bus1, where the three breakers' switches start, has three
    # cyan and three yellow parts. The Upgraded circuit tab colors the circuit upgrades, each kind in its color, the animal guard
    # in a color and a legend row of its own, the new tie's line with a magenta dash (#fe01f7) and a pink one (#fc68a2) for the
    # remote control of its switch, and the generator's own dot in three orange parts (#ee5605), its load's dot uncolored. Every
    # name is drawn on the map. Each color is its kind's in EQUIPMENT_COLORS, as an rgba code.
    rgba = {kind: model.rgbaCode(color) for kind, color in model.EQUIPMENT_COLORS.items()}
    assert rgba['breaker'] == 'rgba(70, 254, 247, 1)' and rgba['generator'] == 'rgba(238, 86, 5, 1)'
    names = {ob['name'] for ob in drawn.values() if 'name' in ob and ('from' in ob or 'latitude' in ob)}
    equipment = {name: pd.read_csv(pJoin(modelLoc, name), dtype=str, keep_default_na=False) for name in (model.EQUIPMENT_EXISTING_FILE, model.EQUIPMENT_NEW_FILE)}
    assert all(list(df.columns) == ['name', 'color', 'label'] and set(df['name']) <= names for df in equipment.values())
    existing, upgradedTableRows = equipment[model.EQUIPMENT_EXISTING_FILE], equipment[model.EQUIPMENT_NEW_FILE]
    assert existing.groupby(['color', 'label'], sort=False).size().to_dict() == {(rgba['breaker'], 'Breaker'): 9, (rgba['switch'], 'Switch'): 24, (rgba['cable'], 'Underground cable'): 300}
    assert (existing['name'] == 'bus1').sum() == 6 and existing[existing['label'] == 'Underground cable']['name'].str.startswith('l_').sum() == 143
    assert sorted(existing.loc[existing['name'] == 'bus1', 'color']) == sorted([rgba['breaker']] * 3 + [rgba['switch']] * 3)
    assert list(upgradedTableRows.groupby(['color', 'label'], sort=False).size().index) == [(rgba['recloser'], 'Recloser'), (rgba['sectionalizer'], 'Sectionalizer'), (rgba['fuse'], 'Fuse'),
        (rgba['switch'], 'Switch'), (rgba['automation'], 'Remote control'), (rgba['vegetation'], 'Vegetation trimming'), (rgba['animal_guard'], 'Animal guard'), (rgba['tie'], 'Tie'),
        (rgba['generator'], model.GENERATOR_LABEL)]
    tieColors = upgradedTableRows.loc[upgradedTableRows['name'] == 'tie_bus2035_bus3001', 'color'].tolist()
    assert len(tieColors) == 2 and set(tieColors) == {rgba['tie'], rgba['automation']} and (upgradedTableRows['name'] == generators[0]['name']).sum() == 3 and (upgradedTableRows['name'] == 'load_2029').sum() == 0
    # The protection zones map. The Existing circuit tab has the four zones of the circuit as uploaded, the source's and those of
    # the breakers the model assumes, and the Upgraded circuit tab the zones of the upgraded circuit, where
    # every load and bus has a row whose zones
    # run from the source's down to its own in that circuit (each load's innermost zone is its zoneRow() with the proposed
    # devices), and the zones used are exactly the zones table's, the new devices' among them. The circuit's other devices are
    # switches and the service transformers' fuses.
    assert outData['mapColumns'][model.ZONES_EXISTING_FILE] == [model.ZONE_COLORING_EXISTING_COLUMN] and outData['mapColumns'][model.ZONES_UPGRADED_FILE] == [model.ZONE_COLORING_UPGRADED_COLUMN]
    existingZones = pd.read_csv(pJoin(modelLoc, model.ZONES_EXISTING_FILE), keep_default_na=False, dtype=str)[model.ZONE_COLORING_EXISTING_COLUMN]
    zoneMap = pd.read_csv(pJoin(modelLoc, model.ZONES_UPGRADED_FILE), keep_default_na=False, dtype=str)
    mapFeeder = model.Feeder(model.readCircuit(pJoin(modelLoc, model.DEFAULT_FEEDER + '.omd'))[0], [])
    assert {zone for path in existingZones for zone in path.split(' ')} == {mapFeeder.source, 'cb_101', 'cb_201', 'cb_301'} and len(existingZones) == len(zoneMap)
    zonePaths = dict(zip(zoneMap['name'], zoneMap[model.ZONE_COLORING_UPGRADED_COLUMN].str.split(' ')))
    assert len(zonePaths) == len(zoneMap) == len(mapFeeder.loads) + len({v.split('#')[0] for v in mapFeeder.parent})
    assert {mapFeeder.label(l) for l in mapFeeder.loads} | {v.split('#')[0] for v in mapFeeder.parent} == set(zonePaths)
    newZones = {z['location'] for z in outData['zoneTable'] if z['status'] == 'new'}
    upgradedDevices = {**mapFeeder.devices, **{mapFeeder.element(z['location'], 'test'): z['device'] for z in outData['zoneTable'] if z['status'] == 'new'}}
    usedZones = {zone for path in zonePaths.values() for zone in path}
    assert usedZones == {z['location'] for z in outData['zoneTable']} == {mapFeeder.source, 'cb_101', 'cb_201', 'cb_301'} | newZones and not usedZones & {mapFeeder.label(f) for f in mapFeeder.devices if mapFeeder.isServiceTransformer(f)}
    assert all(zonePaths[mapFeeder.label(l)][-1] == (mapFeeder.source if mapFeeder.zoneRow(l, upgradedDevices) == 'source' else mapFeeder.zoneRow(l, upgradedDevices)) for l in mapFeeder.loads)
    assert zonePaths['bus3140'] == zonePaths['bus3040'] == [mapFeeder.source, 'cb_301'] and zonePaths['bus3018'] == [mapFeeder.source, 'cb_301', 'l_3015_3018'] and sum(path[-1] in newZones for path in zonePaths.values()) > 0
    # bus3039, at the end of feeder 3's branch, sits in the zones of breaker cb_301 and of the recloser at l_3030_3035.
    assert zonePaths['bus3039'] == [mapFeeder.source, 'cb_301', 'l_3030_3035']
    # The restoration times map has a column for each view of its dropdowns, in both files, the four all outages views and then
    # each of the record's 13 outages in the record's order. The map's tabs carry each view's column, and each outage its
    # table, a row per failed component as the record gives it with the cause in words, the names a click on the table finds,
    # its total on each tab and the lines of the upgrades credited on it. The map's notes are lines of the methods log, what it
    # colors and then a line for each outage the circuit upgrades' line work and guards leave happening less often, in the
    # record's order.
    restoration = {name: pd.read_csv(pJoin(modelLoc, name), index_col='name', dtype=str, keep_default_na=False) for name in (model.RESTORATION_EXISTING_FILE, model.RESTORATION_UPGRADED_FILE)}
    baseRows = {e['outage_id']: e['results']['Existing circuit'] for e in outData['outages']}
    upgradedRows = {e['outage_id']: e['results'][outData['upgradedName']] for e in outData['outages']}
    order = [e['outage_id'] for e in outData['outages']]
    indexColumns = [column for _, column, _ in model.RESTORATION_INDICES.values()]
    restorationViews = outData['maps']['restoration']
    assert len(order) == 13 and all(list(df.columns) == indexColumns + [f'Outage {e} (time out)' for e in order] for df in restoration.values())
    assert outData['mapColumns'][model.RESTORATION_EXISTING_FILE] == outData['mapColumns'][model.RESTORATION_UPGRADED_FILE] == list(restoration[model.RESTORATION_EXISTING_FILE].columns)
    assert [(v['index'], v['column']) for v in restorationViews['indices']] == list(zip(['SAIDI', 'SAIFI', 'CAIDI', 'MAIFI_E'], indexColumns)) and [o['id'] for o in restorationViews['outages']] == order
    assert set(restorationViews) == {'tabs', 'indices', 'outages'} and all(set(view) == {'index', 'column'} for view in restorationViews['indices'])
    assert all(set(view) == {'id', 'column', 'rows', 'find', 'totals', 'duration', 'existingCalculation', 'calculation', 'explanations', 'upgrades'} for view in restorationViews['outages'])
    record = pd.read_csv(bundledFile(model.TEST_OUTAGES), dtype=str)
    assert [row for o in restorationViews['outages'] for row in o['rows']] == [[model.causeWords(r.cause), str(pd.Timestamp(r.outage_start)), str(pd.Timestamp(r.outage_end)), r.component_name, r.component_type]
        for r in record.itertuples()]
    assert restorationViews['outages'][0]['find'] == ['l_3038_3039', 'bus3038', 'bus3039'] and all(len(set(o['find'])) == len(o['find']) >= 1 + len(o['rows']) for o in restorationViews['outages'])
    # Each outage's total on each tab is its customer-minutes on that tab's circuit, the Upgraded circuit tab's weighted by how
    # often the outage still happens, by the rule. The Existing circuit tab reads (actual). The Upgraded circuit tab reads
    # (weighted) for outages 1, 3 and 10, which the trim and the animal guard make happen less often, and (actual) for every
    # other, which happens as often as before and goes one way there. Outages 5 and 7, whose customers have momentary
    # interruptions alone, read 0.0 h. Outage 3, which the animal guard makes happen 20% as often with the same
    # customer-minutes when it happens, totals a fifth as much on the Upgraded circuit tab.
    weightedIds = [e for e in order if upgradedRows[e]['weight'] < baseRows[e]['weight'] - 1e-9]
    assert weightedIds == ['1', '3', '10'] and [o['totals'] for o in restorationViews['outages']] == [[f'{model.hoursWords(baseRows[e]["customer_minutes"])} (actual)',
        f'{model.hoursWords(upgradedRows[e]["customer_minutes"] * upgradedRows[e]["weight"] / baseRows[e]["weight"])} ({"weighted" if e in weightedIds else "actual"})'] for e in order]
    assert [restorationViews['outages'][order.index(e)]['totals'][1] for e in ('5', '7')] == ['0.0 h (actual)'] * 2
    assert baseRows['3']['customer_minutes'] == upgradedRows['3']['customer_minutes'] > 0 and abs(upgradedRows['3']['weight'] / baseRows['3']['weight'] - 0.2) < 1e-3
    assert restorationViews['outages'][2]['totals'] == ['1.8 h (actual)', '0.4 h (weighted)'] and restorationViews['outages'][0]['totals'] == ['665.4 h (actual)', '66.5 h (weighted)']
    # How each outage's total comes about ends with that total on each tab, in one line on the Existing circuit tab. Outage 3 has
    # one customer out and happens a fifth as often, and outage 5's customers have momentary interruptions alone.
    momentary = ['No customer has a sustained interruption.']
    assert all(o[key] == momentary and o['totals'][tab] == '0.0 h (actual)' or o[key][-1].endswith(' = ' + o['totals'][tab].rsplit(' (', 1)[0])
        for o in restorationViews['outages'] for tab, key in enumerate(('existingCalculation', 'calculation'))) and all(len(o['existingCalculation']) == 1 for o in restorationViews['outages'])
    assert restorationViews['outages'][2]['existingCalculation'] == ['1 customer x 1.80 h = 1.8 h']
    assert restorationViews['outages'][2]['calculation'] == ['1 customer x 1.80 h = 1.8 h', 'x 20% as often as on the existing circuit = 0.4 h']
    assert restorationViews['outages'][order.index('5')]['calculation'] == momentary
    # An outage's duration reads the same under the map and in the Outage log, by timeWords on its start and end.
    lengths = [model.timeWords((pd.Timestamp(rows[0][2]) - pd.Timestamp(rows[0][1])).total_seconds() / 60) for rows in (o['rows'] for o in restorationViews['outages'])]
    assert [o['duration'] for o in restorationViews['outages']] == [o['duration'] for o in outData['outages']] == lengths, lengths
    # The Upgrades lines of each outage are the parts of the upgrades whose rows of the equipment map's Upgraded circuit table list
    # it, in the rows' order, each its type and its place, the remote control of a new tie's own switch
    # "Remote control at the tie's switch", and "None" for an outage none is credited on.
    tableRows = outData['equipmentTables']['upgraded']
    assert not any(l['outage_id'].startswith('+') for r in tableRows for l in r['lines'])
    assert [o['upgrades'] for o in restorationViews['outages']] == [[f'{part["upgrade"]} at {part["location"]}'.replace(
        'Remote control at a switch at the tie\'s switch', 'Remote control at the tie\'s switch') for r in tableRows if e in [l['outage_id'] for l in r['lines']] for part in r['parts']] or ['None'] for e in order]
    eight = restorationViews['outages'][order.index('8')]['upgrades']
    assert eight[eight.index('Tie at bus2035 to bus3001') + 1] == 'Remote control at the tie\'s switch' and not any('at a switch at the tie' in line for o in restorationViews['outages'] for line in o['upgrades'])
    frequency = [f'On the upgraded circuit outage {e} ' + ('no longer happens.' if upgradedRows[e]['weight'] <= 1e-12 else f'happens {100 * upgradedRows[e]["weight"] / baseRows[e]["weight"]:.3g}% as '
        'often as before.') for e in order if upgradedRows[e]['weight'] < baseRows[e]['weight'] - 1e-9]
    notes = _notes(modelLoc)
    assert notes['restorationMap'] == ['The map colors each load by its time out in the outage chosen in its outage dropdown, its actual time on the Existing circuit tab and its weighted '
        'time on the Upgraded circuit tab, or by its reliability index a year over all outages on the circuit as uploaded and on the upgraded circuit.',
        'A load that is never out in the chosen view stays gray, and a bus takes the highest value of its loads.', EXPLANATION_NOTE] + frequency
    # The methods log's line on how the times are computed follows the line on line work, and names outage 1, the first the
    # upgrades make less frequent, with the longest time a load is out in it and that time weighted, both in whole minutes.
    lineWork = next(i for i, line in enumerate(outMethods) if line.startswith('Line work and animal guards address'))
    example = re.search(r' In this run outage 1 happens 75% as often, so a load out ([\d,]+) min when it happens reads ([\d,]+) min\.', outMethods[lineWork + 1])
    assert outMethods[lineWork + 1] == model.restorationMethod([], None, None).replace(' An outage\'s customer outage time', example.group(0) + ' An outage\'s customer outage time') and abs(0.75 * int(example.group(1)) - int(example.group(2))) <= 0.75
    assert sum(line.startswith('The restoration times map shows one outage at a time.') for line in outMethods) == 1
    assert frequency == ['On the upgraded circuit outage 1 happens 75% as often as before.', 'On the upgraded circuit outage 3 happens 20% as often as before.',
        'On the upgraded circuit outage 10 happens 75% as often as before.'], frequency
    # Each load's SAIDI, SAIFI and MAIFI_E average to the page's indices on each tab, a blank counted as 0 and one customer a
    # load, within the rounding of the cells, which hold Brown's decimals, SAIDI and CAIDI one and SAIFI and MAIFI_E two. The all
    # outages views mark no failed component, and every outage's column marks its own failed components on the Existing
    # circuit tab and holds each load's time out in words, a load a generator carries in a form of its own.
    loadNames = [mapFeeder.label(load) for load in mapFeeder.loads]
    assert outData['settings']['customers'] == len(loadNames)
    for name, which in ((model.RESTORATION_EXISTING_FILE, 'existing'), (model.RESTORATION_UPGRADED_FILE, 'upgraded')):
        for key, (_, column, decimals) in model.RESTORATION_INDICES.items():
            cells = restoration[name][column]
            assert all(cell == '' or len(cell.split('.')[1]) == decimals for cell in cells) and model.FAILED_COMPONENT not in set(cells), (name, column)
            average = pd.to_numeric(cells.reindex(loadNames).replace('', '0')).mean()
            assert key == 'caidi' or abs(average - outData['reliabilityMetrics'][which][key]) <= 0.5 * 10 ** -decimals, (name, key, average, outData['reliabilityMetrics'][which][key])
        words = {cell for column in restoration[name].columns[4:] for cell in restoration[name][column]} - {'', model.FAILED_COMPONENT} - set(coloringFiles[name].get('specialValues', {}))
        time = r'(\d+ s|\d+ min|\d{1,3}(,\d{3})*\.\d h)'
        assert all(re.fullmatch(rf'Out {time}, until (repair|switched on)|Fed {time} by generator(, then out {time})?, until (repair|switched on)|5 min or less', w) for w in words), words
    assert all((restoration[model.RESTORATION_EXISTING_FILE].loc[[r.component_name for r in record.itertuples() if r.outage_id == e], f'Outage {e} (time out)'] == model.FAILED_COMPONENT).all() for e in order)
    # On the Upgraded circuit tab a failed component that a credited upgrade sits on takes its words, outage 1's span under
    # the trim, outage 3's transformer under its animal guard and outage 10's span under the recloser at l_3030_3035 and the
    # trim, both credited on outage 10, so its words name both in the equipment map's order. Every other failed component
    # has no credited upgrade on it and stays red.
    changed = {('1', 'l_3038_3039'): 'Failed component with vegetation trimming', ('3', 't_3052'): 'Failed component with animal guard',
        ('10', 'l_3030_3035'): 'Failed component with recloser and vegetation trimming'}
    assert {(r.outage_id, r.component_name): restoration[model.RESTORATION_UPGRADED_FILE].at[r.component_name, f'Outage {r.outage_id} (time out)'] for r in record.itertuples()} == {
        (r.outage_id, r.component_name): changed.get((r.outage_id, r.component_name), model.FAILED_COMPONENT) for r in record.itertuples()}
    assert [line for line in restorationViews['outages'][order.index('10')]['upgrades'] if 'l_3030_3035' in line or 'Vegetation' in line] == ['Three-phase recloser at l_3030_3035', 'Vegetation trimming at 6 spans, 1,260 ft']
    # A zone name with a space in it stops the map: the space separates zones.
    mapFeeder.labels['line.l_3030_3035'] = 'l 3030 3035'
    _raises('has a space in it', model.zoneColoring, mapFeeder, {**mapFeeder.devices, 'line.l_3030_3035': 'recloser'})
    # One generator is proposed, at load_2029 on feeder 2, so the load with a generator is that load, with a row of the
    # generator-supported loads table, its generator's cost with its islanding switch and disconnect from the bill of materials
    # and its size, runtime and fuel from its backup sweep, and no own costs, since the run has no customer file (the tables'
    # details are checked on the run with other options in the third set).
    # The search buys a new switch at l_2033_2035 together with a tie from bus2035 below it to bus3001, with the remote
    # control of the tie switch and of the new switch, which brings the loads below the switch back within the Momentary
    # Threshold in the wind, ice and heat outages 8 and 9 on l_2026_2027 above it. load_2029's generator is a later pick.
    steps = outData['greedySteps']
    generatorLoads = sorted(m['elements'] for m in outData['upgrades'] if m['upgrade'] == 'generator')
    pairMix = 'Default model upgrade: switch at l_2033_2035 and tie bus2035 to bus3001 with remote control of the tie switch and the switch at l_2033_2035'
    assert generatorLoads == ['load_2029'] and pairMix in [s['added'] for s in steps]
    assert outData['settings']['loadsWithGenerators'] == generatorLoads and [r['load'] for r in outData['generatorLoads']['rows']] == generatorLoads
    generatorRow, generatorBom = outData['generatorLoads']['rows'][0], [m for m in outData['upgrades'] if m['elements'] == 'load_2029' and m['upgrade'] != 'fuel']
    assert generatorRow['generator_cost'] == sum(m['upfront_cost'] for m in generatorBom) > 0 and len(generatorBom) == 3 and (generatorRow['cost_per_interruption'], generatorRow['value_of_lost_load']) == (None, None)
    assert generatorRow['generator_kw'] == next(m['quantity'] for m in generatorBom if m['upgrade'] == 'generator') and generatorRow['runtime_hours'] > 0 and generatorRow['fuel_gal'] > 0
    assert 'backups' not in outData and 'generatorHours' not in outData
    assert any(line.endswith('; 1 load with a generator (the loads the proposed generators serve).') for line in outMethods)
    # The main tables' columns and values: the circuit upgrades' causes and net benefit, the critical loads' description,
    # class and interruptions, every zone's kind, feet and six indices on the existing circuit and on the upgraded circuit, the reliability metrics' ASAI, and
    # the notes under each table.
    upgradedRows, avoidedTotal = outData['avoidedCostTable']['rows'], outData['avoidedCostTable']['total']
    assert len({r['option'] for r in upgradedRows}) == outData['upgradedSet']['count'] > 0 and all(set(r['causes'].replace(model.CAUSE_WORDS['wind_ice_heat'], 'wind_ice_heat').replace(model.CAUSE_WORDS['unknown'], 'unknown').split(', ')) <= set(model.CATEGORIES)
        for r in upgradedRows if r['causes']), [r['causes'] for r in upgradedRows]
    # The Total row holds the existing circuit's customers' cost, the avoided cost, the upgraded circuit's customers' cost and
    # the count of the upgrades. The bill of materials' up-front costs add up to the summary's up-front cost, and its yearly
    # up-front costs, maintenance and fuel to the summary's annual cost. A row's yearly up-front cost is its up-front cost spread
    # over its life at the rate, and the fuel row's is 0.
    assert abs(avoidedTotal['outage_cost'] - outData['summary'][0]['customer_cost']) < 0.05 and abs(avoidedTotal['avoided'] - outData['summary'][1]['avoided_cost']) < 0.05
    assert abs(avoidedTotal['upgraded_cost'] - outData['summary'][1]['customer_cost']) < 0.05 and avoidedTotal['upgrades'] == outData['upgradedSet']['count'] and 'total' not in avoidedTotal
    bomRows = outData['upgrades']
    assert abs(sum(m['upfront_cost'] for m in bomRows) - outData['summary'][1]['upfront_cost']) < 0.05 and abs(sum(m['upfront_cost_per_year'] + m['maintenance_cost_per_year'] +
        (m['annual_cost'] if m['upgrade'] == 'fuel' else 0) for m in bomRows) - outData['summary'][1]['annual_cost']) < 0.05
    assert all(m['upfront_cost_per_year'] == (0.0 if m['upgrade'] == 'fuel' else round(m['upfront_cost'] * model._crf(outData['settings']['discountRate'], m['life_years']), 2)) for m in bomRows) and any(m['upgrade'] == 'fuel' for m in bomRows)
    indices = ('saifi', 'saidi', 'caidi', 'maifi', 'asai', 'ens_kwh')
    # (CAIDI is None where a zone has no sustained interruption, SAIFI 0.)
    def index(z, k, when):
        return isinstance(z[f'{k}_{when}'], (int, float)) or (k == 'caidi' and z[f'{k}_{when}'] is None and z[f'saifi_{when}'] == 0)
    # The source's zone holds no line and no load of its own, only the substation transformer and regulators above the
    # breakers, so it has no indices.
    sourceZone, feeder3Zone = outData['zoneTable'][0], next(z for z in outData['zoneTable'] if z['location'] == 'cb_301')
    assert (sourceZone['zone_type'], sourceZone['line_count'], sourceZone['loads_in_zone'], sourceZone['saifi_existing'], sourceZone['saidi_upgraded']) == ('backbone', 0, 0, None, None)
    assert all(z['zone_type'] in ('backbone', 'lateral', 'service') and z['line_feet'] > 0 and all(index(z, k, when) for k in indices for when in ('existing', 'upgraded')) for z in outData['zoneTable'][1:]), outData['zoneTable']
    assert feeder3Zone['saifi_existing'] > feeder3Zone['saifi_upgraded'] and feeder3Zone['saidi_existing'] > feeder3Zone['saidi_upgraded'] and 0.99 < feeder3Zone['asai_existing'] < feeder3Zone['asai_upgraded'] <= 1
    metrics = outData['reliabilityMetrics']
    assert abs(metrics['existing']['asai'] - (1 - existingResult['saidi'] / model.MINUTES_PER_YEAR)) < 1e-6 and 0.99 < metrics['existing']['asai'] < metrics['upgraded']['asai'] < 1
    assert 'notes' not in outData and set(outData['costTooltips']) == {key for key in outData['expectedCosts']['existing'] if key not in ('customer', 'utility')}
    assert {side: list(texts) for side, texts in outData['npvTooltips'].items()} == {side: list(values) for side, values in outData['upgradedNpv'].items()}
    assert any(n.startswith('IEEE 1366 indices a year under normal conditions') for n in notes['reliability']) and any(n.startswith('input_outages.csv records which interruptions were momentary') for n in notes['avoidedCosts'])
    assert any(n.startswith('The circuit upgrades are for outages that occur during normal conditions') for n in notes['avoidedCosts'])
    assert not any(n.startswith('The column "Up-front cost at') for n in notes['avoidedCosts']) and notes['billOfMaterials'][1] == ('The column "Up-front cost at 7% discount rate over lifespan / yr" '
        'spreads an upgrade\'s up-front cost over its lifespan like loan payments at the 7% discount rate. For example, a $40,000 recloser with a 30-year lifespan costs $3,223 a year. The '
        'Annual cost column is this cost plus the maintenance, and a generator\'s fuel is a row of its own.')
    assert notes['reliability'][0].endswith('An interruption longer than 5 minutes (the Momentary Threshold) is sustained and counts in SAIFI, SAIDI, CAIDI and ASAI. A shorter one is momentary and counts once '
        'in MAIFI_E, however many times a device recloses in it. SAIDI and CAIDI are in minutes, and SAIFI and MAIFI_E in interruptions per customer.') and notes['reliability'][1] == model.ONE_CUSTOMER_NOTE
    # The run's settings, the record's length from its dates (the calendar years 2023 to 2025, 3) and the default costs file.
    assert outData['settings']['budget'] is None and outData['settings']['candidates'] == 0
    assert outData['settings']['recordYears'] == 3 and any('13 outages over 3 years of record (the calendar years 2023 to 2025, January 1 to December 31; the outages themselves span 2.71 years' in line for line in outMethods)
    assert any('Temporary faults: recorded outages happen as recorded' in line and 'Fuse coordination: fuse saving' in line for line in outMethods) and any(model.GREEDY_LOG_FILE in line for line in outMethods)
    assert any(line.startswith('Line work and animal guards address some outage causes') and 'hardening 0.3 of equipment and 0.2 of wind, ice and heat' in line and 'animal guards do for 0.8' in line
        and 'A kind acts once per outage on every failed span it covers' in line for line in outMethods)
    assert any(line.startswith('Costs: two buckets') and 'restoration crews $200' in line and line.endswith('Annual costs spread each up-front cost over its life at 7%.') for line in outMethods)
    assert any('Priced by input_defaultCosts.csv.' in line for line in outMethods) and any(line.startswith('A tie restores in two steps') for line in outMethods)
    assert any(line.startswith('Backup power: a generator option carries all of its load') and '10 seconds' in line for line in outMethods)
    # The Outage timeline section, on each circuit. The record's 13 outages, its 7 causes in the order of CATEGORIES, and its 33
    # months from March 2023 to November 2025. The existing circuit's timeline holds each outage's customer-minutes as
    # recorded under its cause in its month, and the upgraded circuit's them when it happens there times how often it still
    # happens, March 2023 with outage 1 (vegetation) and outage 2 (vehicle) and April 2023 with outages 3, 4 and 5, each of a
    # cause of its own. A month without an outage of a cause has None for it. The tables by cause and by failed component type
    # count an outage on a circuit when it happens there.
    stats = outData['statistics']
    assert set(stats) == {'months', 'causes', 'existing', 'upgraded'} and len(stats['months']) == 33 and stats['months'][:2] == ['2023-03', '2023-04'] and stats['months'][-1] == '2025-11'
    assert stats['causes'] == ['vegetation', 'wildlife', 'wind_ice_heat', 'lightning', 'equipment', 'vehicle', 'unknown'] and outData['settings']['extentEngine'] == 'zones+powerflow'
    recorded = {r.outage_id: r for r in record.drop_duplicates('outage_id').itertuples()}
    onTab = {tab: {e['outage_id']: e['results'][name] for e in outData['outages']} for tab, name in (('existing', 'Existing circuit'), ('upgraded', outData['upgradedName']))}
    for tab, weighted in (('existing', lambda e: onTab['existing'][e]['customer_minutes']), ('upgraded', lambda e: onTab['upgraded'][e]['customer_minutes'] * onTab['upgraded'][e]['weight']
        / onTab['existing'][e]['weight'])):
        timeline = stats[tab]['timeline']
        assert list(timeline) == stats['causes'] and all(len(values) == 33 for values in timeline.values())
        for cause, values in timeline.items():
            for month, value in zip(stats['months'], values):
                mine = [e for e, r in recorded.items() if r.cause == cause and r.outage_start[:7] == month]
                # The outages' times a year in the output have four decimals, so the weighted minutes match to a few parts in ten thousand.
                assert (value is None) == (not mine) and (not mine or abs(value - sum(weighted(e) for e in mine)) < 0.06 + 2e-3 * value), (tab, cause, month, value, mine)
    assert [stats['existing']['timeline'][cause][0] is not None for cause in stats['causes']] == [True, False, False, False, False, True, False]
    assert [stats['existing']['timeline'][cause][1] is not None for cause in stats['causes']] == [False, True, False, True, False, False, True]
    for tab, rows in onTab.items():
        happening = [e for e in order if round(rows[e]['weight'], model.OUTAGE_ROW_DECIMALS) > 0]
        byCause = {row['category']: row for row in stats[tab]['byCause']}
        assert sum(row['outages'] for row in byCause.values()) == sum(row['outages'] for row in stats[tab]['byComponent']) == len(happening)
        whole = sum(rows[e]['customer_cost'] * rows[e]['weight'] for e in happening)
        assert abs(sum(row['outage_cost_per_year'] for row in byCause.values()) - whole) < 1e-3 * whole, (tab, whole)
        assert set(byCause) == {model.causeWords(recorded[e].cause) for e in happening} and {row['component_type'] for row in stats[tab]['byComponent']} == {recorded[e].component_type for e in happening}
    assert stats['existing']['byCause'] != stats['upgraded']['byCause'] and sum(row['outages'] for row in stats['existing']['byCause']) == 13
    # Each outage gives its end as its start is given, the Outage log's Outage start and Outage end.
    assert [(e['start'], e['end']) for e in outData['outages']] == [(str(pd.Timestamp(recorded[e].outage_start)), str(pd.Timestamp(recorded[e].outage_end))) for e in order]
    # The customer classes, every load's from its phases (the run has no customer file), are counted in the methods and
    # written to the class log, which is among the results files.
    assert any('Classes: 141 residential (141 from phases); 53 other_business (53 from phases)' in line and model.CUSTOMER_CLASS_LOG_FILE in line for line in outMethods)
    classLog = pd.read_csv(pJoin(modelLoc, model.CUSTOMER_CLASS_LOG_FILE), keep_default_na=False, dtype=str)
    assert list(classLog.columns) == list(model.CUSTOMER_COLUMNS + model.CUSTOMER_OPTIONAL) and len(classLog) == 194 and set(classLog['customer_class']) == {'residential', 'other_business'}
    assert classLog['description'].str.startswith('Class from phases: a ').all() and (classLog['cost_per_interruption'] == '').all()
    # The methods log has one column and a row for each method line of the run, 24 here, and then a row for each note on the
    # page's charts and tables, each a whole line of plain text.
    assert len(outMethods) == 24 + sum(len(lines) for lines in notes.values()) and all(line.strip() == line and line.endswith(('.', ')')) and '<' not in line for line in outMethods) and outMethods[0].startswith('Circuit: iowa240.clean.dss (OpenDSS), 194 loads')
    assert steps and all('marginal_avoided_utility_cost' in s and 'replaced_step' in s for s in steps)
    assert outMethods[1].startswith('The circuit as uploaded solves in OpenDSS in 2 iterations, its energized buses between 0.995 and 1.021 pu') and outMethods[2].startswith(
        'Protection comes from the circuit, its breakers, reclosers, fuses and sectionalizers and a fuse on every service transformer, and a circuit breaker the model assumes at cb_101, cb_201 and cb_301')
    # Then the fault study of the circuit as uploaded, the protection rules' settings of the assumed breakers and the sites the
    # checks skipped at the first step, none on iowa240.
    assert outMethods[3].startswith('The fault study of the circuit as uploaded (OpenDSS\'s, solve mode=faultstudy) gives bolted faults on its 244 buses of the backbone and the laterals '
        'from 1,691 A at bus3131 to 5,250 A at bus_xfmr, and line-to-ground faults through 40 ohms on overhead line and 15 on cable down to 194 A at bus3082.') and 'Load Growth of 2.5% a year' in outMethods[3]
    assert outMethods[4].startswith('Protective devices are sized and set by the protection rules') and outMethods[5] == 'At the first step the protection checks skipped no device site.'
    # The floor in the settings and the methods, a trial count per greedy step, and the zones of every option.
    assert outData['settings']['benefitCostFloor'] == 1 and any('Benefit/Cost Floor of 1' in line for line in outMethods) and all(s['options_tried'] > 0 for s in steps)
    assert summary[0]['zones'] == '' and all(row['zones'] for row in summary[1:]) and all('zones' in m for m in outData['upgrades'])
    # Zones are named in the upgraded circuit: the proposed fuse at l_3015_3018 is in its own new zone in
    # the bill of materials and in every log row, and nothing names a zone that circuit lacks. The picks the removal pass
    # dropped are out of the circuit upgrades, the bill of materials and the tables.
    assert [m['zones'] for m in outData['upgrades'] if m['option'] == 'Default model upgrade: fuse at l_3015_3018'] == ['l_3015_3018']
    assert all(set(m['zones'].split()) <= usedZones | {'source'} for m in outData['upgrades']) and all(set(row['zones'].split()) <= usedZones | {'source'} for row in summary)
    # The bill of materials holds the circuit upgrades' rows and nothing else. Each row's maintenance is its
    # input_defaultCosts.csv row's maintenance per unit times its quantity, $300 a year for a recloser, $100 for a switch, $800
    # for a remote control, $0.25 a foot for a tie and the switch row's $100 for its own switch, $20 a generator kW and none for
    # a fuse, an animal guard or line work. A three-phase recloser is $40,000 and remote control at a switch $37,000.
    bom = outData['upgrades']
    log = pd.read_csv(pJoin(modelLoc, model.GREEDY_LOG_FILE), keep_default_na=False)
    drops = log[log['verdict'] == 'dropped in the removal pass']
    assert drops['option'].tolist() == []
    assert list(bom[0])[0] == 'option' and list(dict.fromkeys(m['option'] for m in bom)) == [s['added'] for s in steps if s['added'] not in {x['replaced'] for x in steps} | set(drops['option'])]
    maintenance = {'recloser': 300, 'switch': 100, 'sectionalizer': 100, 'fuse': 0, 'automation': 800, 'animal_guard': 0, 'harden': 0, 'covered': 0, 'vegetation': 0, 'tie': 0.25, 'generator': 20, 'islanding_switch': 0,
        'generator_disconnect': 0, 'fuel': 0}
    assert all(abs(m['maintenance_cost_per_year'] - maintenance[m['upgrade']] * m['quantity'] - (100 if m['upgrade'] == 'tie' else 0)) < 0.01 for m in bom) and {m['upgrade'] for m in bom} <= set(maintenance)
    assert sum(1 for m in bom if m['upgrade'] == 'animal_guard') == 1 and all(m['upfront_cost'] == 300 and m['unit'] == 'device' for m in bom if m['upgrade'] == 'animal_guard')
    assert {m['upfront_cost'] for m in bom if m['upgrade'] == 'recloser'} == {40000} and {m['upfront_cost'] for m in bom if m['upgrade'] == 'automation'} == {37000}
    # The picked tie's line is $50 a foot plus $8,000 for its own switch, with its remote control and that of the new switch.
    tieRows = [m for m in bom if m['option'] == pairMix]
    assert [(m['upgrade'], m['elements']) for m in tieRows] == [('switch', 'l_2033_2035'), ('tie', 'bus2035 bus3001'), ('automation', 'bus2035 bus3001'), ('automation', 'l_2033_2035')]
    assert [m['upfront_cost'] for m in tieRows if m['upgrade'] == 'tie'] == [50 * tieRows[1]['quantity'] + 8000]
    # The greedy log: one row per option per round, with what each option is. Its first step is every generated option on
    # top of the custom user upgrade (the methods line's count), with its own numbers and indices, and the custom user upgrade has no
    # row. A generated option below the floor there leaves the search (and is skipped in every later round). Every
    # accepted row matches its step, the round that stopped the search holds the one 'best but below the floor' row, and
    # skipped rows carry their reasons and no numbers. The removal pass's round follows the search's, every pick tried in it,
    # and it drops none, since the line work prevents only a share of the outages the picks before it were picked for.
    first = log[log['step'] == 1]
    defaultModelUpgradeLine = [line for line in outMethods if line.startswith('Default model upgrade options: ')][0]
    generated, paying = int(re.search(r'^Default model upgrade options: (\d+) generated', defaultModelUpgradeLine).group(1)), int(re.search(r'At the first step (\d+) of them pay for themselves', defaultModelUpgradeLine).group(1))
    assert list(log.columns) == list(model.GreedySearch.LOG_COLUMNS) and len(first) == generated and set(log['origin']) == {'default model upgrade'}
    assert (first['fits_budget'] == 'yes').all() and (first['marginal_avoided_cost'] != '').all() and (first['saidi'] != '').all()
    assert 'each tried alone against the existing circuit (they reach the floor of 1).' in defaultModelUpgradeLine
    firstDefaultModelUpgrade = first[first['origin'] == 'default model upgrade']
    assert (pd.to_numeric(firstDefaultModelUpgrade['marginal_benefit_cost_ratio']) >= 1).sum() == paying and (firstDefaultModelUpgrade['verdict'] == 'tried, below the floor alone').sum() == generated - paying and 10 <= paying < generated
    assert set(first['option']) >= {f'Default model upgrade: vegetation on feeder {head}' for head in ('cb_101', 'cb_201', 'cb_301')} | {'Default model upgrade: fuse at l_3015_3018'} and 'Default model upgrade: vegetation on the whole circuit' not in set(first['option'])
    assert set(first['kind']) >= {'fuse', 'recloser', 'automation', 'vegetation', 'animal_guard', 'generator + islanding_switch + generator_disconnect'}
    assert {f'backbone of zone {head}' for head in ('cb_101', 'cb_201', 'cb_301')} <= set(first['where']) and set(first['zones']) >= {'cb_101', 'cb_201', 'cb_301'} and (pd.to_numeric(first['upfront_cost']) > 0).all()
    assert set(log.loc[log['option'] == 'Default model upgrade: fuse at l_3015_3018', 'zones']) == {'l_3015_3018'} and all(set(z.split()) <= usedZones | {'source'} for z in log['zones'])
    removal = log[log['verdict'].isin(model.GreedySearch.REMOVAL_VERDICTS)]
    searchRows = log[~log['verdict'].isin(model.GreedySearch.REMOVAL_VERDICTS)]
    # The removal pass's one round tries every pick and keeps them all, the sectionalizer at l_2019_2021 among them, since the
    # pair's mix leaves cb_202 and cb_203 by crew.
    picks = len(steps) - sum(1 for s in steps if s['replaced'])
    assert searchRows['step'].max() == len(steps) + 1 and searchRows['step'].min() == 1 and sorted(set(removal['step'])) == [len(steps) + 2]
    assert len(removal) == picks and (removal['verdict'] == 'dropped in the removal pass').sum() == 0 and (removal['fits_budget'] == '').all()
    assert any(f'It made {len(removal)} trials and dropped none.' in line for line in outMethods)
    for s in steps:
        accepted = log[(log['step'] == s['step']) & (log['verdict'] == 'accepted')]
        assert len(accepted) == 1 and accepted.iloc[0]['option'] == s['added'] and accepted.iloc[0]['replaced'] == s['replaced'], s
        assert abs(float(accepted.iloc[0]['marginal_avoided_cost']) - s['marginal_avoided_cost']) < 0.01 and abs(float(accepted.iloc[0]['marginal_benefit_cost_ratio']) - s['marginal_benefit_cost_ratio']) < 0.001
        assert abs(float(accepted.iloc[0]['marginal_avoided_utility_cost']) - s['marginal_avoided_utility_cost']) < 0.01 and len(log[(log['step'] == s['step']) & (log['fits_budget'] == 'yes')]) == s['options_tried']
    assert (log['verdict'] == 'best but below the floor').sum() == 1 and log.loc[log['verdict'] == 'best but below the floor', 'step'].iloc[0] == len(steps) + 1
    skipped = log[log['verdict'].str.startswith('skipped')]
    assert len(skipped) > 0 and {'skipped: already chosen', 'skipped: below floor alone'} <= set(skipped['verdict']) and (skipped['marginal_avoided_cost'] == '').all() and (skipped['fits_budget'] == '').all()
    assert set(skipped.loc[skipped['verdict'] == 'skipped: below floor alone', 'option']) <= set(firstDefaultModelUpgrade.loc[firstDefaultModelUpgrade['verdict'] == 'tried, below the floor alone', 'option'])
    assert (log.loc[log['fits_budget'] == 'yes', 'marginal_benefit_cost_ratio'] != '').all() and (log.loc[log['fits_budget'] == 'yes', 'verdict'].isin(['accepted', 'tried, not the best', 'tried, below the floor alone', 'best but below the floor'])).all()
    assert (removal['marginal_benefit_cost_ratio'] != '').all() and (removal['marginal_annual_cost'] != '').all()
    # Swaps are trials after the first step (nothing but the custom user upgrade is chosen before it, and it is never swapped out),
    # one of them accepted, the recloser at l_3030_3035 in place of the switch there. The other mixes of the bought pair and
    # a recloser in its switch's place are among the swaps tried.
    swapRows = log[log['replaced'] != '']
    assert len(swapRows) > 0 and (swapRows['step'] > 1).all() and set(swapRows['verdict']) <= {'tried, not the best', 'best but below the floor', 'accepted'}
    assert swapRows.loc[swapRows['verdict'] == 'accepted', ['option', 'replaced']].values.tolist() == [['Default model upgrade: recloser at l_3030_3035', 'Default model upgrade: switch at l_3030_3035']]
    assert {'Default model upgrade: switch at l_2033_2035 and tie bus2035 to bus3001', 'Default model upgrade: recloser at l_2033_2035 and tie bus2035 to bus3001 with remote control of the tie switch and the recloser '
        'at l_2033_2035'} <= set(swapRows.loc[swapRows['replaced'] == pairMix, 'option'])
    # The greedy search's picks in the order they entered are the fuse at l_2021_2022, on a lateral all cable, which always
    # blows and blinks nobody, so it pays for outage 12 below it, the fuse at l_3015_3018, a switch at l_3030_3035 and then a
    # recloser swapped in for it, the animal guard at t_3052, a sectionalizer at l_2019_2021, the switch at l_2033_2035 with a
    # tie and the remote control of the tie switch and the new switch, the trim of the backbone of zone l_3030_3035, the
    # generator at load_2029 and a switch at l_1002_1004 last. The animal guard goes on t_3052 and not on t_3132, whose outage
    # interrupts a load priced at a few dollars. No pick automates cb_201, cb_202 or cb_203. Every step's marginal gain adds up
    # to the portfolio's avoided cost, and its up-front cost is the last step's, since the removal pass drops nothing.
    assert [s['added'] for s in steps] == ['Default model upgrade: fuse at l_2021_2022', 'Default model upgrade: fuse at l_3015_3018', 'Default model upgrade: switch at l_3030_3035', 'Default model upgrade: animal guard at t_3052',
        'Default model upgrade: recloser at l_3030_3035', 'Default model upgrade: sectionalizer at l_2019_2021', pairMix, 'Default model upgrade: vegetation on backbone of zone l_3030_3035', 'Default model upgrade: generator at load_2029',
        'Default model upgrade: switch at l_1002_1004'], [s['added'] for s in steps]
    assert [(s['added'], s['replaced']) for s in steps if s['replaced']] == [('Default model upgrade: recloser at l_3030_3035', 'Default model upgrade: switch at l_3030_3035')]
    assert not {'Default model upgrade: automation at cb_201', 'Default model upgrade: automation at cb_202', 'Default model upgrade: automation at cb_203'} & {s['added'] for s in steps} and all(s['replaced_step'] is None for s in steps if not s['replaced'])
    greedyRow = summary[1]
    assert abs(greedyRow['customer_cost'] - steps[-1]['portfolio_cost'] - pd.to_numeric(drops['marginal_avoided_cost']).sum()) < 0.05 and greedyRow['customer_cost'] < existingResult['customer_cost'] / 4
    assert abs(greedyRow['upfront_cost'] - steps[-1]['portfolio_upfront_cost'] + pd.to_numeric(drops['upfront_cost']).sum()) < 0.01
    swapped = [s for s in steps if s['replaced']]
    # Every step's marginal gain, less what the dropped picks avoided at the end, adds up to the portfolio's avoided cost, and
    # the first step is built on the existing circuit, so the customers' cost after it is the existing circuit's less the step's gain.
    assert abs(sum(s['marginal_avoided_cost'] for s in steps) - pd.to_numeric(drops['marginal_avoided_cost']).sum() - greedyRow['avoided_cost']) < 0.05
    assert abs(existingResult['customer_cost'] - steps[0]['marginal_avoided_cost'] - steps[0]['portfolio_cost']) < 0.05
    # The page's main sections hold the annual outage costs and the reliability metrics of the existing circuit
    # and the upgraded circuit (the summary's first two rows), the circuit upgrades by upgrade, in the order of the picks, every
    # column adding up to the Total row, which matches the upgraded circuit's result, and the zones with their 194 loads. The
    # notes are in the methods log, and the files follow.
    upgradedSummary = summary[1]
    # The Annual outage costs section's chart holds each bucket's parts, which add up to it, and momentary interruptions
    # cost the customers something in both (the record's blinks, and the generators' takeovers).
    parts = {'customer': 'customer_cost', 'sustained': 'customer_sustained_cost', 'momentary': 'customer_momentary_cost', 'utility': 'utility_cost', 'lostRevenue': 'utility_margin',
        'repairCrews': 'utility_crews', 'restorationCrews': 'utility_restoration', 'materials': 'utility_materials', 'credits': 'credit_cost'}
    for which, row in (('existing', existingResult), ('upgraded', upgradedSummary)):
        costs = outData['expectedCosts'][which]
        assert costs == {key: row[total] for key, total in parts.items()}, (which, costs)
        assert abs(costs['sustained'] + costs['momentary'] - costs['customer']) < 0.02 and costs['momentary'] > 0 and costs['sustained'] > 0
        assert abs(costs['lostRevenue'] + costs['repairCrews'] + costs['restorationCrews'] + costs['materials'] + costs['credits'] - costs['utility']) < 0.05
    # (The summary rounds the indices to 4 decimals and the unserved energy to 1.)
    assert all(abs(outData['reliabilityMetrics'][which][key] - row[key]) < 0.06 for which, row in (('existing', existingResult), ('upgraded', upgradedSummary)) for key in ('saidi', 'saifi', 'caidi', 'maifi', 'unserved_kwh'))
    pageTable = outData['avoidedCostTable']
    pageRows = collections.defaultdict(list)
    for r in pageTable['rows']:
        pageRows[r['option']].append(r)
    picked = [s['added'] for s in steps if s['added'] not in {x['replaced'] for x in steps} | set(drops['option'])]
    # The Annual cost reduction by upgrade table has a row for each outage of each upgrade, by outage ID and on one outage in
    # the order the upgrades went in, the order of the picks, then the upgrades that change no outage.
    turnOf = {name: k for k, name in enumerate(picked)}
    withOutages = [r for r in pageTable['rows'] if r['outages']]
    assert set(pageRows) == set(picked) and [(model._naturalKey(r['outage_id']), turnOf[r['option']]) for r in withOutages] == sorted((model._naturalKey(r['outage_id']), turnOf[r['option']]) for r in withOutages)
    assert all(not r['outages'] for r in pageTable['rows'][len(withOutages):]) and {r['components'] for r in pageRows['Default model upgrade: recloser at l_3030_3035']} == {'l_3038_3039', 'l_3030_3035'}
    # On every outage the turns run 1, 2, 3, the first with no remaining cost and each later one's remaining cost the whole
    # less the credits before it, and an upgrade's parts are the same in each of its rows.
    for outageId in dict.fromkeys(r['outage_id'] for r in withOutages):
        on = [r for r in withOutages if r['outage_id'] == outageId]
        assert [r['turn'] for r in on] == list(range(1, len(on) + 1)) and on[0]['remaining'] is None and all(abs(r['remaining'] - (r['outage_cost'] - sum(x['avoided'] for x in on[:k]))) < 0.05 for k, r in enumerate(on) if k)
    assert all(len({json.dumps(r['parts']) for r in rows}) == 1 for rows in pageRows.values())
    slices = outData['upfrontBreakdown']
    assert {s['upgrade'] for s in slices} >= {'Fuse', 'Generator', 'Animal guard', 'Vegetation trimming'} and pageTable['total']['outage_id'] == '13 outages'
    assert pageTable['none']['avoided'] == 0 and outData['upgradedSet']['count'] == len(picked) == len(steps) - len(swapped) - len(drops)
    # Every upgrade of the Upgraded circuit table under the equipment map has its placement rule, and the fuses' and the
    # generators' are the approved sentences.
    mapRows = {r['option']: r for r in outData['equipmentTables']['upgraded']}
    assert all(r['placement_rule'] for r in mapRows.values()) and mapRows['Default model upgrade: fuse at l_3015_3018']['placement_rule'] == 'A fuse at the head of a lateral.'
    assert all(r['placement_rule'] == model.PLACEMENT_RULES['generator'] for name, r in mapRows.items() if name.startswith('Default model upgrade: generator at'))
    # The Upgrade description column follows the placement rule with a fuse's, recloser's or sectionalizer's size and settings,
    # the sentence of its bill of materials notes, and an upgrade with no settings has none.
    bomNotes = {row['option']: row['notes'] for row in outData['upgrades'] if row['upgrade'] in ('fuse', 'recloser', 'sectionalizer')}
    assert {name: r['device_settings'] for name, r in mapRows.items() if r['device_settings']} == bomNotes
    assert mapRows['Default model upgrade: fuse at l_3015_3018']['device_settings'] == 'A 65T fuse link (tlink curve) in a 100 A cutout.'
    assert all(r['device_settings'] == '' for r in mapRows.values() if r['parts'][0]['upgrade'] in ('Generator', 'Vegetation trimming', 'Animal guard'))
    # In pick order, each pick before the sectionalizer the removal pass dropped (step 6), but the recloser swapped in at
    # l_3030_3035, which takes over the switch's credit, avoids what the search picked it for, since the credits of the
    # steps that never held the dropped pick keep their Results. The trim of the backbone of zone l_3030_3035, picked after the
    # recloser at its head, is credited with a quarter of what each of the two tree outages on the branch still cost then, 5%
    # of each one's whole yearly cost, by making them happen less often, and an animal guard with 0.8 of its transformer's
    # wildlife outage, 80% of it.
    stepOf = {s['added']: s for s in steps}
    assert all(abs(sum(r['avoided'] or 0 for r in rows) - stepOf[name]['marginal_avoided_cost']) < 0.05 for name, rows in pageRows.items()
        if name in stepOf and not stepOf[name]['replaced'] and stepOf[name]['step'] < 6)
    trimRows = pageRows['Default model upgrade: vegetation on backbone of zone l_3030_3035']
    assert [(r['outage_id'], r['causes'], round(100 * r['avoided'] / r['outage_cost']), round(100 * r['avoided'] / r['remaining'])) for r in trimRows] == [('1', 'vegetation', 5, 25), ('10', 'vegetation', 5, 25)], trimRows
    assert all(r['description'].startswith(f'Second upgrade to reduce the cost of outage {r["outage_id"]} by making the outage happen less often.') for r in trimRows)
    guardRows = pageRows['Default model upgrade: animal guard at t_3052']
    assert [(r['outage_id'], r['causes'], round(100 * r['avoided'] / r['outage_cost'])) for r in guardRows] == [('3', 'wildlife', 80)] and guardRows[0]['parts'][0]['line'] == 'Animal guard at t_3052'
    guardBom = [m for m in bom if m['option'] == 'Default model upgrade: animal guard at t_3052']
    assert [(m['upfront_cost'], m['upfront_cost_per_year']) for m in guardBom] == [(300.0, round(300 * model._crf(0.07, 15), 2))] and 'by making the outage happen less often' in guardRows[0]['description']
    assert mapRows['Default model upgrade: animal guard at t_3052']['placement_rule'] == model.PLACEMENT_RULES['guardOutage']
    # The Total row has the outages' whole cost and avoided cost and the upgraded circuit's customers' cost, the circuit's, and
    # the count of the upgrades. The bill of materials counts each upgrade's costs once, its up-front costs the upgraded
    # circuit's and its yearly up-front costs, maintenance and fuel the upgraded circuit's annual cost.
    assert abs(pageTable['total']['outage_cost'] - existingResult['customer_cost']) < 0.05 and abs(pageTable['total']['avoided'] - (existingResult['customer_cost'] - upgradedSummary['customer_cost'])) < 0.05
    assert abs(pageTable['total']['upgraded_cost'] - upgradedSummary['customer_cost']) < 0.05 and pageTable['total']['upgrades'] == len(picked)
    bomUpfront = round(sum(m['upfront_cost'] for m in bom), 2)
    assert abs(sum(m['upfront_cost_per_year'] + m['maintenance_cost_per_year'] + (m['annual_cost'] if m['upgrade'] == 'fuel' else 0) for m in bom) - upgradedSummary['annual_cost']) < 0.05
    assert bomUpfront == upgradedSummary['upfront_cost'] == greedyRow['upfront_cost']
    # The page's table has no NPV column and no benefit/cost. Its rows carry neither, and the page's columns name neither.
    headers = re.search(r'var AVOIDED_HEADERS = \[(.*?)\];', Path(__neoMetaModel__._myDir, model.modelName + '.html').read_text(), re.S).group(1)
    assert not any('npv' in r or 'benefit_cost_ratio' in r for r in pageTable['rows'] + [pageTable['none'], pageTable['total']]) and "['NPV'" not in headers and "['Outage cost reduction / yr ($ and %)'" in headers
    assert "['Outage cost reduction / yr description'" in headers
    # Its eight columns, the failed components followed by their types, and no cost of the upgrades, which the bill of
    # materials holds. The page writes the Total row's description from the row's numbers (totalText) in fixed words, the
    # cost staying, the upgrades reducing it or raising it, and the last header's tooltip says so.
    pageSource = Path(__neoMetaModel__._myDir, model.modelName + '.html').read_text()
    assert re.findall(r"^\t+\['([^']+)', (?:true|false), ", headers, re.M) == ['Upgrade', 'Outage causes', 'Failed components', 'Component types', 'Outage cost / yr ($)',
        'Outage cost reduction / yr ($ and %)', 'Outage cost reduction / yr description'] and 'Lifespan (years)' not in headers and 'Maintenance cost / yr ($)' not in headers
    assert all(words in pageSource for words in ("'The annual outage cost stays at '", "'The upgrade reduces'", "'The upgrades reduce'", "'The upgrade raises'", "'The upgrades raise'",
        "' the annual outage cost from '", "', which saves '", "' per year.'", "', which costs '", "' more per year.'", 'The Total row says what the upgrades save together.'))
    # In the Circuit upgrades NPV section, the chart's customer NPV is the customers' avoided outage cost, with no new
    # equipment and labor cost, and the utility's NPV is its avoided outage cost less the new equipment and labor cost, each
    # value the circuit upgrades' yearly amount over the 20 years. The pie's slices, largest first, add up to the upfront costs.
    npvValues = outData['upgradedNpv']
    customerNpv, utilityNpv, annuity = npvValues['customer'], npvValues['utility'], model._annuity(0.07, 20)
    assert customerNpv['npv'] == customerNpv['avoided'] and customerNpv['analysisPeriodCosts'] == 0 and abs(utilityNpv['avoided'] - utilityNpv['analysisPeriodCosts'] - utilityNpv['npv']) < 0.05
    assert abs(utilityNpv['analysisPeriodCosts'] - upgradedSummary['annual_cost'] * annuity) < 1 and abs(customerNpv['avoided'] - upgradedSummary['avoided_cost'] * annuity) < 1
    assert abs(utilityNpv['avoided'] - upgradedSummary['avoided_utility_cost'] * annuity) < 1
    assert abs(sum(s['upfront_cost'] for s in slices) - bomUpfront) < 0.01 and [s['upfront_cost'] for s in slices] == sorted((s['upfront_cost'] for s in slices), reverse=True)
    # The zones table shows the upgraded circuit, the source's zone and the three assumed breakers', all
    # existing, and a new zone for each of the 4 new fuses, reclosers and sectionalizers, every load still counted once, each
    # index on the existing circuit and on the upgraded circuit.
    zoneTable = outData['zoneTable']
    assert len(zoneTable) == 8 and sum(z['loads_in_zone'] for z in zoneTable) == 194 and zoneTable[0]['device'] == 'source' and feeder3Zone['saidi_upgraded'] < feeder3Zone['saidi_existing']
    statuses = {z['location']: z['status'] for z in zoneTable}
    assert {name for name, status in statuses.items() if status == 'new'} == {'l_2019_2021', 'l_2021_2022', 'l_3015_3018', 'l_3030_3035'}
    assert [(z['device'], z['status']) for z in zoneTable[1:4]] == [('breaker', 'existing')] * 3
    assert {z['device'] for z in zoneTable if z['status'] == 'new'} == {'fuse', 'recloser', 'sectionalizer'} and statuses[zoneTable[0]['location']] == 'existing' and set(statuses.values()) == {'existing', 'new'}
    newRows = {z['location']: z for z in zoneTable if z['status'] == 'new'}
    assert all(z['loads_in_zone'] > 0 for z in newRows.values()) and newRows['l_3015_3018']['saidi_upgraded'] < newRows['l_3015_3018']['saidi_existing']
    assert all(z['saidi_upgraded'] <= z['saidi_existing'] + 1e-6 for z in zoneTable if z['saidi_existing'] is not None)
    # The zones' indices, weighted by their customers, add up to the circuit's, on the existing circuit and on the upgraded circuit.
    for when, system in (('existing', existingResult), ('upgraded', upgradedSummary)):
        weighted = sum(z[f'saidi_{when}'] * z['customers'] for z in zoneTable if z[f'saidi_{when}'] is not None) / sum(z['customers'] for z in zoneTable)
        assert abs(weighted - system['saidi']) < 0.05, (when, weighted, system['saidi'])
    avoidedNotes = notes['avoidedCosts']
    assert list(notes) == list(model.NOTE_NAMES) and len(avoidedNotes) in (7, 8)
    assert model.GENERATOR_NOTE in avoidedNotes and avoidedNotes[0].startswith('The default model upgrades are always selected on the basis of how much they reduce the customers\'')
    assert not any(note.startswith('The custom user upgrades are') for note in avoidedNotes)
    assert len(notes['customerCosts']) == 2 and notes['customerCosts'][0].startswith('This chart shows how much customers will save')
    assert len(notes['utilityCosts']) == 2 and notes['utilityCosts'][0].startswith('This chart shows how much the utility will save') and notes['utilityCosts'][1] == (
        'The costs of the new equipment and labor are not here, because they are not costs of outages. They are in the Bill of materials section.')
    # The notes on the Outage timeline and Outage log sections say what they show of each circuit, the outage timeline's with a record, the
    # tables by cause and by failed component type and the Outage log, its last notes its column of loads and the file's name. The note on the
    # underground failures of the Outage log is under failure rates alone.
    assert len(notes['timeline']) == 1 and notes['timeline'][0].startswith('Each month with a recorded outage has a bar for the existing circuit and, when circuit upgrades '
        'are proposed, one at its right for the upgraded circuit. A bar stacks the customer outage time of the month\'s outages of each cause')
    assert 'An outage\'s time on the upgraded circuit is its customer outage time when it happens there times how often it still happens' in notes['timeline'][0]
    assert notes['timeline'][0].endswith('A month\'s outages are the ones that start in it, and the times leave momentary interruptions out. existing_vs_upgraded_customer_outage_time_by_month.csv holds '
        'the chart\'s monthly totals, in seconds.')
    assert len(notes['statistics']) == 1 and notes['statistics'][0].startswith('The outages by cause and by failed component type (of each outage\'s first component)')
    assert notes['statistics'][0].endswith('on the existing circuit and, when circuit upgrades are proposed, beside it on the upgraded circuit. An outage is counted on a circuit when it happens there, and a '
        'cause or component type with no outage on a circuit reads 0 there.')
    assert len(notes['outages']) == 5 and notes['outages'][0].startswith('Each tab lists the outages that happen on its circuit, those whose times a year there are above 0')
    assert notes['outages'][1].startswith('Outage time explanation says why') and notes['outages'][2].startswith('In Outage time explanation an island or a generator')
    assert notes['outages'][3] == 'Loads out names the loads the outage interrupts on the tab\'s circuit, momentary interruptions included.'
    assert notes['outages'][4] == 'The numbers of every outage on the existing circuit and on the upgraded circuit are in existing_vs_upgraded_outages.csv.'
    assert len(notes['billOfMaterials']) == 2 and notes['billOfMaterials'][0].startswith('Every upgrade row of the circuit upgrades, the custom user upgrades\' first')
    npvNotes = notes['npvChart']
    # They name each column by its name in the legend, as "avoided outage cost", without the Analysis Period, which the
    # section's heading and the chart's y axis title give.
    assert len(npvNotes) == 6 and npvNotes[0].startswith('The customers\' avoided outage cost is composed of') and npvNotes[1].startswith('The utility\'s avoided outage cost is composed of')
    assert all(note.endswith('over the 20-year Analysis Period, discounted to today at 7%.') for note in npvNotes[:2])
    assert npvNotes[2].startswith('The new equipment and labor cost is composed of') and 'like loan payments at the 7% Discount Rate' in npvNotes[2] and npvNotes[2].endswith('It is subtracted because the utility pays it.')
    assert npvNotes[3] == 'NPV is net present value, the avoided outage cost minus the new equipment and labor cost.' and npvNotes[4].startswith('Customer NPV counts no new equipment and labor cost because')
    assert ('Annual costs spread each up-front cost evenly over its upgrade\'s lifespan, like loan payments at the 7% discount rate, and add the yearly maintenance and generator fuel. '
        'The new equipment and labor cost counts only the annual costs paid in the 20-year analysis period, in today\'s dollars.') in npvNotes[5]
    assert npvNotes[5].endswith('The Discount Rate is a real rate, which leaves inflation out, since every cost and benefit here is in today\'s dollars.') and 'so its cost over the 20 years is lower than its up-front cost' in npvNotes[5]
    # The last note says that the Total row counts an outage's cost once, and before it come how to read the None row and how the
    # outages are credited, with no custom user upgrade in the file's order. The removal pass dropped nothing, so no note names a drop.
    assert avoidedNotes[-1] == ('The same upgrade can appear in multiple rows because it avoids multiple outages. An outage\'s cost is counted once in the Total row, though the outage has '
        'a row for each upgrade that avoids part of it.')
    noneNote = next(k for k, note in enumerate(avoidedNotes) if note.startswith('The None row lists the outages that none of the circuit upgrades change.'))
    counted = [note for note in avoidedNotes if note.startswith('(x5), (x2) and so on')]
    assert avoidedNotes[noneNote - 1] == model.PICK_ORDER_NOTE.format(order=model.PICK_ORDER_USER[False]) and len(counted) == bool(re.search(r' \(x\d+\)', pageTable['none']['components']))
    assert not any(note.startswith('After the search, the removal pass dropped') for note in avoidedNotes)
    assert notes['generatorLoads'] == ['The generator-supported loads are the loads the proposed generators serve, a generator each, the same loads on the existing circuit and on the '
        'upgraded circuit. A load\'s cost per interruption and value of lost load are its own in input_customers.csv, blank where the file gives none. Generator cost is the up-front cost '
        'of the generator with its islanding switch and its disconnect, and Generator runtime the hours its full tank lasts at the load\'s average demand. Time without power '
        'is the time on the upgraded circuit, counts momentary interruptions too and is weighted by how often each outage happens, and the Total row\'s time is added up over the loads.']
    # The run's folder holds its twelve results files, the logs and the upgraded circuit file among them, and no file of the
    # loads with a generator's minutes, whose table the page does not have.
    resultsFiles = ['existing_vs_upgraded_summary.csv', model.AVOIDED_COST_FILE, 'table_bill_of_materials.csv', model.GREEDY_LOG_FILE, 'existing_vs_upgraded_outages.csv', model.PROTECTION_ZONES_FILE,
        model.GENERATOR_SURVIVAL_FILE, 'existing_interruptions.csv', model.CUSTOMER_CLASS_LOG_FILE, model.METHODS_LOG_FILE, model.WARNINGS_LOG_FILE, model.UPGRADED_CIRCUIT_FILE]
    assert all(os.path.isfile(pJoin(modelLoc, name)) for name in resultsFiles) and not os.path.exists(pJoin(modelLoc, 'table_loads_with_a_generator_minutes_without_power.csv'))
    # The Annual cost reduction by upgrade table's file takes the table's name.
    assert model.AVOIDED_COST_FILE == 'customer_outage_cost_reductions_by_upgrade.csv'
    # The upgraded circuit file holds every line of the circuit as uploaded, unchanged, and the run's changes, and solves in OpenDSS.
    upgradedCircuitLines = Path(modelLoc, model.UPGRADED_CIRCUIT_FILE).read_text().splitlines()
    assert set(Path(modelLoc, model.RUNTIME_DIR, 'circuit.dss').read_text().splitlines()) <= set(upgradedCircuitLines) and sum(line.startswith('new object=relay.or_cb_') for line in upgradedCircuitLines) == 3
    opendss.runDssCommand('clear')
    for command in (f'redirect "{pJoin(modelLoc, model.UPGRADED_CIRCUIT_FILE)}"', 'calcvoltagebases', 'solve'):
        opendss.runDssCommand(command, strict=True)
    assert opendss.dss.Solution.Converged()
    upgradeOutages = pd.read_csv(pJoin(modelLoc, model.AVOIDED_COST_FILE), dtype={'outage_id': str})
    assert len(upgradeOutages) == len(pageTable['rows']) and set(upgradeOutages['option']) == set(mapRows) and all(upgradeOutages['placement_rule'] == upgradeOutages['option'].map(lambda o: mapRows[o]['placement_rule']))
    assert list(upgradeOutages.columns) == list(model.AVOIDED_COST_COLUMNS) and all(upgradeOutages['device_settings'].fillna('') == upgradeOutages['option'].map(lambda o: mapRows[o]['device_settings']))
    assert upgradeOutages['description'].tolist() == [r['description'] for r in pageTable['rows']] and upgradeOutages['outage_id'].fillna('').tolist() == [r['outage_id'] for r in pageTable['rows']]
    zonesFile = pd.read_csv(pJoin(modelLoc, model.PROTECTION_ZONES_FILE), keep_default_na=False)
    assert zonesFile.columns.tolist() == list(model.ZONE_STATUS_COLUMNS) and zonesFile['status'].tolist() == [z['status'] for z in zoneTable]
    # The tables under the protection zones map, one per tab, each zone's own lines, loads and indices. The Existing circuit
    # table has the four zones of the circuit as uploaded, the source's and the assumed breakers', with the existing circuit's indices,
    # which add up to the circuit's, and the Upgraded circuit table the zones of the upgraded circuit with
    # their indices on it. Their notes in the methods log say how the zones count, with the 194 fuses the model assumes on
    # service transformers, and which circuit they are, the Upgraded circuit table's also what
    # the Status column means and why a new device's gain shows in the zone around it.
    zoneTabs = outData['zoneTables']
    assert [(z['device'], z['location']) for z in zoneTabs['existing']] == [('source', mapFeeder.source), ('breaker', 'cb_101'), ('breaker', 'cb_201'), ('breaker', 'cb_301')]
    # Every zone of the Existing circuit table is existing, a column the table shares with the Upgraded circuit table.
    assert [z['status'] for z in zoneTabs['existing']] == ['existing'] * 4 and list(zoneTabs['existing'][0])[:3] == ['device', 'status', 'location']
    assert sum(z['loads_in_zone'] for z in zoneTabs['existing']) == 194 and abs(sum(z['saidi'] * z['customers'] for z in zoneTabs['existing'] if z['saidi'] is not None) / 194 - existingResult['saidi']) < 0.05
    assert [(z['location'], z['status'], z['saidi'], z['line_count']) for z in zoneTabs['upgraded']] == [(z['location'], z['status'], z['saidi_upgraded'], z['line_count']) for z in zoneTable]
    assert notes['zonesExisting'][0] == notes['zonesUpgraded'][0] == model.ZONE_COUNT_NOTE.format(fuses='194') and len(notes['zonesExisting']) == 2 and len(notes['zonesUpgraded']) == 4
    assert notes['zonesUpgraded'][2].startswith('Status: existing') and notes['zonesUpgraded'][3].startswith('A new fuse or recloser cuts its own zone out of the zone around it.')
    # The tables under the equipment map. The Upgraded circuit table has a row per circuit upgrade in the order of the Annual cost
    # reduction by upgrade table, each at its lowest outage ID, a line per outage, and no None or Total row. The None row of
    # the other table holds the four outages nothing changes, 5, 6, 7 and 11. Every outage's rows there add up to its change, and
    # each shows its whole yearly cost. A generated tie is proposed, so the notes say how its length was found.
    upgradedTable = outData['equipmentTables']['upgraded']
    assert [r['option'] for r in upgradedTable] == list(dict.fromkeys(r['option'] for r in pageTable['rows'])) and not pageTable['byUpgrade']
    # The None row gives each of its outages a line in order of ID, with its cause, its component and its whole cost a year,
    # and no cell of it counts a component.
    noneRow = pageTable['none']
    assert [(l['outage_id'], l['cause'], l['components'], round(l['outage_cost'])) for l in noneRow['lines']] == [('5', 'lightning', 'l_3030_3040', 1732), ('6', 'equipment', 't_3098', 7),
        ('7', 'vegetation', 'l_3030_3040', 1732), ('11', 'wildlife', 't_3132', 4)], noneRow['lines']
    assert (noneRow['outage_id'], noneRow['causes'], noneRow['components']) == ('', '', '') and abs(sum(l['outage_cost'] for l in noneRow['lines']) - noneRow['outage_cost']) < 0.05
    # The methods log names the table by its title, and its line says that the table under the equipment map has the upgrade descriptions.
    assert any(line.startswith('Annual cost reduction by upgrade table: each outage\'s change') and 'In the table under the equipment map, each row\'s upgrade description is the rule '
        'that put the option where it is' in line for line in outMethods)
    assert [r['option'] for r in upgradedTable][:2] == ['Default model upgrade: recloser at l_3030_3035', 'Default model upgrade: vegetation on backbone of zone l_3030_3035']
    assert all(r['parts'][0]['location'] == name.split(' at ')[-1] for name, r in mapRows.items() if 'recloser at' in name or 'fuse at' in name)
    # Each outage's customers' cost a year on each circuit is its own result (customer_cost_per_year), its times a year before
    # they are rounded times its cost, so the table's costs match it to the cent. Outage 1 happens a third of a time a year,
    # its times a year rounded to 0.3333, and its yearly cost is a third of its cost. The outages file ends with the two
    # yearly costs.
    upgradedName = outData['upgradedName']
    wholeCosts = {e['outage_id']: e['results']['Existing circuit']['customer_cost_per_year'] for e in outData['outages']}
    changes = {e['outage_id']: wholeCosts[e['outage_id']] - e['results'][upgradedName]['customer_cost_per_year'] for e in outData['outages']}
    byOutage = collections.defaultdict(float)
    for r in withOutages:
        assert abs(r['outage_cost'] - wholeCosts[r['outage_id']]) < 0.01
        byOutage[r['outage_id']] += r['avoided']
    assert all(abs(byOutage[k] - changes[k]) < 0.05 for k in changes), (byOutage, changes)
    firstOutage = next(e for e in outData['outages'] if e['outage_id'] == '1')['results']['Existing circuit']
    assert firstOutage['weight'] == 0.3333 and abs(firstOutage['customer_cost_per_year'] - firstOutage['customer_cost'] / 3) < 0.01, firstOutage
    assert pd.read_csv(pJoin(modelLoc, 'existing_vs_upgraded_outages.csv'), nrows=0).columns.tolist()[-3:] == ['utility_cost_per_year', 'loads_out', 'outage_time_explanation']
    _timesInSeconds(modelLoc, outData)
    assert notes['equipmentUpgraded'] == ['A new tie\'s length is 1.3 times the straight map distance between its two buses, because new tie lines are constructed along roads.']
    assert notes['equipmentExisting'][0].startswith('The model assumes a fuse cutout on the primary of every service transformer') and 'There are 194 in this circuit.' in notes['equipmentExisting'][0]
    assert any(line.startswith('Protection zones: every table, the log and the Upgraded circuit tab of the protection zones map name the zones of the upgraded circuit') for line in outMethods)
    # The defaults themselves with no Budget, the bundled customers file and the bundled custom user upgrades file among them.
    # new() writes the default input_outages.csv, the four-outage example (5 rows, outage 3 failing two spans and outage 4 a
    # lightning outage) over the calendar years 2024 and 2025, so the run warns that the record is shorter than 3 years, the
    # custom user upgrades file's three rows, trimming on the backbone of feeder 3 from bus3030 to bus3053, a recloser on
    # l_3030_3035 and a generator at load_3056, which with no Budget go in first in the file's order, and the customers file's one
    # row, which gives load_2029, a water well pumping station, a value of lost load of $600 a kWh. Its run checks tie
    # restorations with power flow and proposes the 3 custom user upgrades and the search's 5 picks, with no swap, at these costs a year, indices,
    # up-front cost and B/C. Each outage clears at its feeder's assumed breaker. The fuse at l_2021_2022, on a lateral all
    # cable, always blows and blinks nobody, so it pays for outage 2 below it. A generator at load_2029 goes in second, since
    # the row prices load_2029's outages at about $60,800 a year, where its class's damage function priced them at about
    # $10,500. A new switch at l_2032_2033 with a tie from bus2034 below it to bus3001 goes in third with the remote control of
    # the tie switch and of the new switch, a mix of its own, which brings the loads below the switch back within the
    # Momentary Threshold, and a recloser at l_2003_2004 fourth. A generator at load_2030, a business on feeder 2 with no costs
    # of its own, goes in last at a marginal benefit/cost of 1.006, and a generator at load_2005 is then the best below the
    # floor. The removal pass drops nothing and never tries a custom user upgrade, so every switch the circuit upgrades hold is
    # priced.
    defaultLoc = prepared(' with the default outages')
    defaultOutages = pd.read_csv(pJoin(defaultLoc, model.DEFAULT_OUTAGES))
    assert Path(defaultLoc, model.DEFAULT_OUTAGES).read_bytes() == bundledFile(model.DEFAULT_OUTAGES).read_bytes() and len(defaultOutages) == 5 and defaultOutages['outage_id'].nunique() == 4
    assert defaultOutages['cause'].tolist() == ['vegetation', 'equipment', 'wind_ice_heat', 'wind_ice_heat', 'lightning']
    defaultData = run(defaultLoc, cleared=())
    defaultMethods, defaultLogNotes = _methods(defaultLoc), _notes(defaultLoc)
    # The power flow ran, the circuit's solve first, and the run, which finished without an error, deleted its runtime directory
    # (RUNTIME_DIR) with the tie checks' directory and every other file it needed only while it ran, so none of them is in its
    # directory or in omf's list of its files.
    assert defaultData['settings']['extentEngine'] == 'zones+powerflow' and any(line.startswith('The circuit as uploaded solves in OpenDSS in 2 iterations') for line in defaultMethods)
    working = lambda name: name in (model.RUNTIME_DIR, model.TIE_CHECK_DIR, 'circuit.dss', 'color.omd', 'geoJson_offline.html', 'protractor.png', 'protractor-colored.png', 'spinner.gif') or name.startswith(
        ('faultstudy_', 'second_study_', 'tiecheck_'))
    assert not Path(defaultLoc, model.RUNTIME_DIR).exists() and not any(working(name) for name in os.listdir(defaultLoc) + defaultData['fileNames'])
    assert defaultData['settings']['budget'] is None and defaultData['settings']['candidates'] == 3
    assert len(defaultData['outages']) == 4 and defaultData['settings']['recordYears'] == 2 and any(line.startswith('Outages: input_outages.csv, 4 outages over 2 years of record (the calendar years 2024 to 2025,') for line in defaultMethods)
    existing, upgraded = defaultData['summary'][0], defaultData['summary'][1]
    assert {key: (existing[key], upgraded[key]) for key in ('customer_cost', 'utility_cost', 'saifi', 'saidi')} == {'customer_cost': (298728.29, 31586.7), 'utility_cost': (3701.38, 3370.58), 'saifi': (0.6881, 0.136), 'saidi': (215.9195, 26.226)}
    assert (upgraded['upfront_cost'], upgraded['annual_cost'], upgraded['benefit_cost_ratio']) == (383600.0, 38280.2, 6.979) and defaultData['upgradedSet']['count'] == 8
    assert [(s['added'], s['replaced']) for s in defaultData['greedySteps'] if s['replaced']] == [] and len(defaultData['greedySteps']) == 5
    assert [s['added'] for s in defaultData['greedySteps']][1] == 'Default model upgrade: generator at load_2029'
    defaultMix = 'Default model upgrade: switch at l_2032_2033 and tie bus2034 to bus3001 with remote control of the tie switch and the switch at l_2032_2033'
    # The Annual cost reduction by upgrade table runs by outage and on one outage in the order the upgrades went in, the
    # three custom user upgrades in the file's order, the trim, the recloser at l_3030_3035 and the generator at load_3056, then the
    # fuse, the generator at load_2029, the pair, the recloser at l_2003_2004 and the generator at load_2030.
    defaultAvoided = defaultData['avoidedCostTable']['rows']
    assert list(dict.fromkeys(r['option'] for r in defaultAvoided)) == ['custom user upgrade 1', 'custom user upgrade 2', 'custom user upgrade 3', 'Default model upgrade: fuse at l_2021_2022', 'Default model upgrade: generator at load_2029', defaultMix, 'Default model upgrade: recloser at l_2003_2004', 'Default model upgrade: generator at load_2030']
    assert [(r['outage_id'], r['turn']) for r in defaultAvoided] == [('1', 1), ('1', 2), ('1', 3), ('2', 1), ('3', 1), ('3', 2), ('3', 3), ('3', 4), ('4', 1), ('4', 2), ('4', 3), ('4', 4)]
    assert defaultAvoided[6]['description'] == ('Third upgrade to reduce the cost of outage 3 by keeping more loads energized during the outage. It can only save on the cost that remains after '
        'applying the earlier upgrades.')
    # Every switch and remote control the circuit upgrades hold is priced, the new switch at l_2032_2033 and its remote
    # control in the pair's own rows (remoteControlCheck).
    assert [(m['option'], m['upgrade'], m['elements']) for m in defaultData['upgrades'] if m['upgrade'] in ('switch', 'automation', 'tie')] == [(defaultMix, 'switch', 'l_2032_2033'),
        (defaultMix, 'tie', 'bus2034 bus3001'), (defaultMix, 'automation', 'bus2034 bus3001'), (defaultMix, 'automation', 'l_2032_2033')]
    assert {e['results']['Existing circuit']['device'] for e in defaultData['outages']} == {'cb_201', 'cb_301'}
    assert defaultData['settings']['loadsWithGenerators'] == ['load_2029', 'load_2030', 'load_3056'] and defaultLogNotes['avoidedCosts'][0].startswith('The default model upgrades are always selected')
    # The New backup generators section's table of the generator-supported loads, load_2029 with its description, the class
    # its phases give, no cost per interruption and its value of lost load of $600 a kWh in input_customers.csv, its generator's
    # $40,000 with the islanding switch and the disconnect, 10 kW, 25 hours of fuel at its average load in 19 gal, and 0
    # hours without power a year on the upgraded circuit, then load_2030 with no description and no costs of its own, its
    # generator's $36,000, 6 kW and 25.3 hours of fuel in 11 gal, and 0 hours, then load_3056 with the custom user upgrade's
    # generator, $9,000, 4 kW and 26.2 hours of fuel in 8 gal, and 0 hours, and the Total row with the three generators' cost, size
    # and fuel and the three loads' hours together, which round to 0.01 where each load's round to 0.
    generatorLoad, generatorTotal = defaultData['generatorLoads']['rows'], defaultData['generatorLoads']['total']
    assert generatorLoad == [{'load': 'load_2029', 'description': 'water well pumping station serving about 900 people', 'customer_class': 'other_business', 'cost_per_interruption': None,
        'value_of_lost_load': 600.0, 'generator_cost': 40000.0, 'generator_kw': 10.0, 'runtime_hours': 25.0, 'fuel_gal': 19.0, 'hours_upgraded': 0.0}, {'load': 'load_2030', 'description': '',
        'customer_class': 'other_business', 'cost_per_interruption': None, 'value_of_lost_load': None, 'generator_cost': 36000.0, 'generator_kw': 6.0, 'runtime_hours': 25.3, 'fuel_gal': 11.0,
        'hours_upgraded': 0.0}, {'load': 'load_3056', 'description': '', 'customer_class': 'residential', 'cost_per_interruption': None, 'value_of_lost_load': None, 'generator_cost': 9000.0,
        'generator_kw': 4.0, 'runtime_hours': 26.2, 'fuel_gal': 8.0, 'hours_upgraded': 0.0}], generatorLoad
    assert generatorTotal == {'load': 'Total', 'generator_cost': 85000.0, 'generator_kw': 20.0, 'fuel_gal': 38.0, 'hours_upgraded': 0.01}, generatorTotal
    assert 'The custom user upgrades are always installed, whatever their benefit/cost.' in defaultLogNotes['avoidedCosts'] and model.PICK_ORDER_NOTE.format(order=model.PICK_ORDER_USER[False]) in defaultLogNotes['avoidedCosts']
    # The protection rules size and set the proposed devices in the upgraded circuit, the fuse at l_2021_2022 a 50T, the
    # recloser at l_2003_2004 above it at 100 A on ext_inv to wait for it and the custom user upgrade's at l_3030_3035, with
    # nothing below it, at twice its peak on d. Its only new fuse blows on its cable lateral, so no fuse falls back.
    defaultNotes = {row['option']: row['notes'] for row in defaultData['upgrades'] if row['upgrade'] in ('fuse', 'recloser')}
    assert defaultNotes == {'Default model upgrade: fuse at l_2021_2022': 'A 50T fuse link (tlink curve) in a 100 A cutout.',
        'custom user upgrade 2': 'Phase pickup 17.5 A and ground pickup 100 A, tripping 2 times fast on curve a at time dial 1 and 2 times delayed on curve d at time dial 1, reclosing after 2, 2 and 2 s.',
        'Default model upgrade: recloser at l_2003_2004': 'Phase pickup 100 A and ground pickup 100 A, tripping 2 times fast on curve a at time dial 1 and 2 times delayed on curve ext_inv at time dial 2.25, reclosing after 2, 2 and 2 s.'}
    # The Upgrade description of the table under the equipment map, the placement rule and then the device's settings, as "A
    # fuse at the head of a lateral. A 50T fuse link (tlink curve) in a 100 A cutout." for the fuse, as the results file holds them.
    defaultRows = {r['option']: r for r in defaultData['equipmentTables']['upgraded']}
    assert (defaultRows['Default model upgrade: fuse at l_2021_2022']['placement_rule'], defaultRows['Default model upgrade: fuse at l_2021_2022']['device_settings']) == ('A fuse at the head of a lateral.',
        'A 50T fuse link (tlink curve) in a 100 A cutout.') and {option: row['device_settings'] for option, row in defaultRows.items() if row['device_settings']} == defaultNotes
    defaultFile = pd.read_csv(pJoin(defaultLoc, model.AVOIDED_COST_FILE), dtype={'outage_id': str}, keep_default_na=False)
    assert all((row['placement_rule'], row['device_settings']) == (defaultRows[row['option']]['placement_rule'], defaultRows[row['option']]['device_settings']) for _, row in defaultFile.iterrows())
    assert not any(w.startswith('Fuse saving, the Fuse Coordination setting') for w in _logged(defaultLoc)['warning'])
    # Both reclosers are three-phase, the custom user upgrade's with its blank up_front_cost too, at the recloser_3_phase row's
    # $40,000, and the remote control of the pair's tie switch and of its isolating switch at the switch_remote_control row's
    # $37,000 each.
    defaultBom = {(m['option'], m['upgrade'], m['elements']): m for m in defaultData['upgrades']}
    assert defaultBom[('custom user upgrade 2', 'recloser', 'l_3030_3035')]['upfront_cost'] == defaultBom[('Default model upgrade: recloser at l_2003_2004', 'recloser', 'l_2003_2004')]['upfront_cost'] == 40000
    assert all(m['upfront_cost'] == 37000 and m['maintenance_cost_per_year'] == 800 for m in defaultData['upgrades'] if m['upgrade'] == 'automation')
    defaultLog = pd.read_csv(pJoin(defaultLoc, model.GREEDY_LOG_FILE), keep_default_na=False)
    assert defaultLog.loc[defaultLog['verdict'] == 'dropped in the removal pass', 'option'].tolist() == [] and not any(note.startswith('After the search, the removal pass dropped')
        for note in defaultLogNotes['avoidedCosts'])
    lastBest = defaultLog[defaultLog['verdict'] == 'best but below the floor'].iloc[0]
    assert (lastBest['option'], lastBest['replaced'], float(lastBest['marginal_benefit_cost_ratio'])) == ('Default model upgrade: generator at load_2005', '', 0.937)
    # Outage 1, a tree costing $59,660 a year, the 135 loads of feeder 3 out, is credited to the three custom user upgrades, first
    # to the trim, which saves a quarter of the whole outage, then to the recloser at l_3030_3035 and last to the generator at
    # load_3056 with $7.57.
    trimRows = [r for r in defaultAvoided if r['option'] == 'custom user upgrade 1']
    credits = defaultFile.query('outage_id == "1"').set_index('option')['outage_cost_reduction_per_year']
    assert [(r['outage_id'], round(100 * r['avoided'] / r['outage_cost'])) for r in trimRows] == [('1', 25)] and set(credits.index) == {'custom user upgrade 1', 'custom user upgrade 2', 'custom user upgrade 3'}
    assert abs(credits['custom user upgrade 1'] - 0.25 * 59660.32) < 0.05 and abs(credits['custom user upgrade 3'] - 7.57) < 0.05
    # With no tie in the circuit the first step scores a device or remote control only on the way from a failed component up
    # to the device that clears it, so it tries no recloser at cb_204 and none at the feeder heads, which hold the breakers the
    # model assumes, and remote control of cb_202 and cb_203 alone. It tries the trim of the backbone of the zone of cb_201
    # beside the trims of the two feeders that hold the failed spans, feeder cb_301's kept off the 1,260 ft the custom trim
    # holds, and no trim of a backbone of feeder 3, since the span of outage 1 lies in the zone of the custom recloser at
    # l_3030_3035, whose overhead backbone the custom trim holds whole. The default record has no wildlife outage, so no
    # animal guard. Its outages show their causes in words, wind, ice and heat for wind_ice_heat.
    firstDefault = set(defaultLog.loc[defaultLog['step'] == 1, 'option'])
    assert 'Default model upgrade: recloser at cb_204' not in firstDefault and not {f'Default model upgrade: {kind} at {head}' for kind in ('recloser', 'switch', 'automation') for head in ('cb_101', 'cb_201', 'cb_301')} & firstDefault
    assert {o for o in firstDefault if o.startswith('Default model upgrade: vegetation')} == {'Default model upgrade: vegetation on backbone of zone cb_201', 'Default model upgrade: vegetation on feeder cb_201',
        'Default model upgrade: vegetation on feeder cb_301'} and defaultLog.loc[(defaultLog['step'] == 1) & (defaultLog['option'] == 'Default model upgrade: vegetation on feeder cb_301'), 'quantity'].astype(float).tolist() == [14871.0]
    assert {o for o in firstDefault if o.startswith('Default model upgrade: automation at')} == {'Default model upgrade: automation at cb_202', 'Default model upgrade: automation at cb_203'} and not any(o.startswith('Default model upgrade: animal guard') for o in defaultLog['option'])
    assert {r['causes'] for r in defaultAvoided} == {'equipment', 'vegetation', 'lightning', 'wind, ice and heat'} and defaultData['causeWords'] == model.CAUSE_WORDS
    defaultWarnings = _logged(defaultLoc)['warning'].tolist()
    assert len(defaultWarnings) == 6 and defaultWarnings[3].startswith('The outage record covers the calendar years 2024 to 2025, fewer than 3 years. Brown calls 3 years')
    assert defaultWarnings[4] == ('Custom user upgrade 3 (Standby generator for the home at load 3056) saves $8 a year and costs $928 a year, under the Benefit/Cost Floor of 1. It is installed because it is '
        'in the Custom User Upgrades file.')
    assert defaultWarnings[5].startswith('With the tie from bus2034 to bus3001 closed and cb_202 open, as in the restoration that moves the most load through the tie from the bus3001 '
        'side, the breaker at cb_301 fails on its time margin over 1 device below it, as its phase element trips 115.16 s too soon after the fuse at l_2021_2022 at 100 A')
    assert not any('custom user upgrade' in w.lower() for w in defaultWarnings if w != defaultWarnings[4]) and defaultWarnings[1].startswith('The circuit\'s lines are a median 3.55 times as long as the straight map distance between their ends')
    assert defaultData['loggedWarnings'] == 6 and 'warnings' not in defaultData and defaultWarnings[2].startswith('2 load(s) have an average kW of 0'), defaultWarnings
    assert defaultData['avoidedCostTable']['none'] is None and not any(note.startswith('The None row lists') for note in defaultLogNotes['avoidedCosts'])
    # The tables under the equipment map. The Existing circuit table lists the 9 switches, the 3 breakers the model assumes and
    # the 143 cable spans in one row, and its note counts the 194 fuses the model assumes on service transformers. The Upgraded
    # circuit table runs by outage, outage 1's custom trim, recloser and generator, outage 2's fuse, then outage 3's generator, pair of a switch
    # and a tie, recloser and second generator, each part by its type. In the Annual cost reduction by upgrade table the generator's Upgrade cell lists
    # its three parts and its fuel, and the bill of materials gives each part's up-front cost, lifespan, yearly up-front cost
    # and maintenance, the yearly up-front costs $3,763.98 together, and the fuel's annual cost.
    defaultTables = defaultData['equipmentTables']
    assert [r['equipment'] for r in defaultTables['existing']] == ['Switch'] * 9 + ['Breaker (assumed)'] * 3 + ['Underground cable']
    assert (defaultTables['existing'][-1]['location'], len(defaultTables['existing'][-1]['spans'])) == ('143 spans, 8.66 miles', 143) and [r['location'] for r in defaultTables['existing'][9:12]] == ['cb_101', 'cb_201', 'cb_301']
    assert 'There are 194 in this circuit.' in defaultLogNotes['equipmentExisting'][0] and len(defaultLogNotes['equipmentUpgraded']) == 1
    defaultUpgraded = defaultTables['upgraded']
    assert [r['option'] for r in defaultUpgraded] == list(dict.fromkeys(r['option'] for r in defaultAvoided))
    generatorRow, pairRow = defaultUpgraded[4], defaultUpgraded[5]
    assert [(p['upgrade'], p['location']) for p in generatorRow['parts']] == [('Generator', 'load_2029'), ('Islanding switch', 'load_2029'), ('Generator disconnect', 'load_2029')]
    generatorAvoided = next(r for r in defaultAvoided if r['option'] == 'Default model upgrade: generator at load_2029')
    assert [p['line'] for p in generatorAvoided['parts']] == ['Generator at load_2029', 'Islanding switch', 'Generator disconnect'] and 'total' not in generatorAvoided
    generatorBom = [m for m in defaultData['upgrades'] if m['option'] == 'Default model upgrade: generator at load_2029']
    assert [(m['upgrade'], m['upfront_cost'], m['life_years'], m['upfront_cost_per_year'], m['maintenance_cost_per_year'], m['annual_cost']) for m in generatorBom] == [
        ('generator', 36600.0, 20.0, 3454.78, 200.0, 3654.78), ('islanding_switch', 2550.0, 20.0, 240.7, 0.0, 240.7), ('generator_disconnect', 850.0, 30.0, 68.5, 0.0, 68.5),
        ('fuel', 0.0, None, 0.0, 0.0, 10.26)], generatorBom
    assert round(sum(m['upfront_cost_per_year'] for m in generatorBom), 2) == 3763.98 and round(sum(m['upfront_cost'] for m in generatorBom), 2) == 40000.0
    assert [(p['upgrade'], p['location']) for p in pairRow['parts']] == [('Switch', 'l_2032_2033'), ('Tie', 'bus2034 to bus3001'), ('Remote control at a switch', 'the tie\'s switch'),
        ('Remote control at a switch', 'l_2032_2033')] and [l['outage_id'] for l in pairRow['lines']] == ['3', '4']
    pairAvoided = [r for r in defaultAvoided if r['option'] == defaultMix]
    assert [p['line'] for p in pairAvoided[0]['parts']] == ['Switch at l_2032_2033', 'Tie bus2034 to bus3001', 'Remote control at the tie\'s switch', 'Remote control at the switch at l_2032_2033']
    assert [(r['outage_id'], round(100 * r['avoided'] / r['outage_cost'])) for r in pairAvoided] == [('3', 54), ('4', 50)] and round(100 * defaultData['avoidedCostTable']['total']['avoided'] / defaultData['avoidedCostTable']['total']['outage_cost']) == 89
    # The failed components' types. Outage 3's rows give its two spans' types in their order, joined by " + ", as do its lines
    # in the table under the equipment map, and its rows of the results file its components and each type once, separated
    # by spaces. The Total row has none.
    assert {r['types'] for r in defaultAvoided if r['outage_id'] == '3'} == {'overhead_line + overhead_line'} and {r['types'] for r in defaultAvoided if r['outage_id'] == '2'} == {'underground_line'}
    assert [l['types'] for l in pairRow['lines']] == ['overhead_line + overhead_line', 'overhead_line'] and defaultData['avoidedCostTable']['total']['types'] == ''
    threeFile = defaultFile[defaultFile['outage_id'] == '3']
    assert set(threeFile['failed_components']) == {'l_2026_2027 l_2027_2032'} and set(threeFile['component_types']) == {'overhead_line'} and 'outage_components' not in defaultFile.columns
    # The pie's slice of the pair is its switch's $8,000, its tie's $127,300 and its two remote controls' $74,000 together, and
    # the Generator slice the two generators' $40,000 and $36,000, each with its islanding switch and disconnect. The custom user
    # upgrade's generator, whose $9,000 no row of the costs file gives, has a slice of its own.
    defaultPie = {s['upgrade']: s for s in defaultData['upfrontBreakdown']}
    assert defaultPie['Switch + Tie + Remote control at a switch']['upfront_cost'] == 8000.0 + 127300.0 + 74000.0 and defaultPie['Generator']['upfront_cost'] == 40000.0 + 36000.0
    assert defaultPie['Generator (custom user upgrade 3)']['upfront_cost'] == 9000.0 and [(p['upgrade'], p['location']) for p in defaultUpgraded[2]['parts']] == [('Generator (custom user upgrade 3)', 'load_3056'),
        ('Islanding switch', 'load_3056'), ('Generator disconnect', 'load_3056')]
    assert [(p['upgrade'], p['location']) for r in defaultUpgraded[:2] for p in r['parts']] == [('Vegetation trimming (custom user upgrade 1)', '6 spans, 1,260 ft'),
        ('Three-phase recloser (custom user upgrade 2)', 'l_3030_3035')] and [(z['location'], z['status']) for z in defaultData['zoneTables']['upgraded']][4:] == [('l_2003_2004', 'new'), ('l_2021_2022', 'new'), ('l_3030_3035', 'new')]
    assert [z['status'] for z in defaultData['zoneTables']['existing']] == ['existing'] * 4
    # The restoration times map holds each load's time out in each outage, blank for a load the outage leaves on. In the
    # existing circuit, outage 4 (258 minutes) keeps feeder 2's 44 loads out until the repair, its breaker cb_201 clearing it, and the
    # other 150 stay on. On the upgraded circuit the recloser at l_2003_2004 clears it, and 22 loads are back within the
    # Momentary Threshold, through the tie from bus2034, with the remote control of its switch and of the new switch at
    # l_2032_2033, 15 more once a crew has opened a switch, the generators at load_2029 and load_2030 carrying those two
    # loads until then, and 5 wait for the repair. The upgrades leave it as often as before, so the Upgraded circuit tab's
    # times are the times when it happens.
    column = 'Outage 4 (time out)'
    baseMap, upgradedMap = (pd.read_csv(Path(defaultLoc, name), index_col='name', dtype=str, keep_default_na=False)[column] for name in (model.RESTORATION_EXISTING_FILE, model.RESTORATION_UPGRADED_FILE))
    assert baseMap[baseMap.index.str.startswith('load_') & (baseMap != '')].value_counts().to_dict() == {'Out 4.3 h, until repair': 44} and baseMap['l_2003_2004'] == model.FAILED_COMPONENT
    assert upgradedMap[upgradedMap.index.str.startswith('load_') & (upgradedMap != '')].value_counts().to_dict() == {'5 min or less': 22, 'Out 62 min, until switched on': 13,
        'Out 4.3 h, until repair': 5, 'Fed 62 min by generator, until switched on': 2}, upgradedMap.value_counts().to_dict()
    assert (upgradedMap['load_2029'], upgradedMap['load_2030']) == ('Fed 62 min by generator, until switched on',) * 2
    # Item R38's run, the defaults with no Budget and outage 3 made 27 hours long. The search proposes generators at
    # load_2029 and load_2030 whose fuel runs out before the repair, and on the Upgraded circuit tab each of the two rows
    # says how long the generator carries its load and how long the load is then out until the repair.
    longLoc = prepared(' with outage 3 made 27 hours long', {model.DEFAULT_OUTAGES: Path(defaultLoc, model.DEFAULT_OUTAGES).read_text().replace('2025-03-27 08:55:44', '2025-03-28 01:24:00')})
    run(longLoc, cleared=())
    longMap = pd.read_csv(Path(longLoc, model.RESTORATION_UPGRADED_FILE), index_col='name', dtype=str, keep_default_na=False)['Outage 3 (time out)']
    assert (longMap['load_2029'], longMap['load_2030']) == ('Fed 25.0 h by generator, then out 120 min, until repair', 'Fed 25.2 h by generator, then out 105 min, until repair'), longMap
    shutil.rmtree(longLoc, ignore_errors=True)
    # The map opens on SAIDI over all outages, and its outage dropdown lists the record's four outages in its order. Outage 3's
    # table has its two lines, with the cause in words. With the custom trim outage 1 happens 75% as often, which the
    # methods log's last line on the map says.
    upgradedFileMap = pd.read_csv(Path(defaultLoc, model.RESTORATION_UPGRADED_FILE), index_col='name')
    defaultOutages = defaultData['maps']['restoration']['outages']
    assert list(upgradedFileMap.columns) == [column for _, column, _ in model.RESTORATION_INDICES.values()] + [f'Outage {e} (time out)' for e in '1234'] and [o['id'] for o in defaultOutages] == list('1234')
    assert defaultLogNotes['restorationMap'][3:] == ['On the upgraded circuit outage 1 happens 75% as often as before.']
    assert defaultOutages[2]['rows'] == [['wind, ice and heat', '2025-03-26 22:24:00', '2025-03-27 08:55:44', 'l_2026_2027', 'overhead_line'],
        ['wind, ice and heat', '2025-03-26 22:24:00', '2025-03-27 08:55:44', 'l_2027_2032', 'overhead_line']]
    # A click on outage 3's table finds both of its failed lines and the buses at their ends, each once.
    assert defaultOutages[2]['find'] == ['l_2026_2027', 'bus2026', 'bus2027', 'l_2027_2032', 'bus2032'], defaultOutages[2]['find']
    # The equipment map's Existing circuit tab hides the new tie and the three generators' dots.
    assert defaultData['maps']['equipment']['tabs'][0]['hide'] == ['tie_bus2034_bus3001', 'or_gen_load_3056', 'or_gen_load_2029', 'or_gen_load_2030']
    # The defaults as the form gives them, capped at the $250,000 Budget, the default run a user sees. The three custom user
    # upgrades go in first, the best benefit/cost first, the recloser at l_3030_3035 at 13.273, then the trim at 1.733 on top of
    # it and last the generator at load_3056 at 0.008, all fitting, so the methods log names their order and no warning names the Budget. The search then skips every
    # option that would take the up-front cost past the Budget and adds the fuse at l_2021_2022, the generator at load_2029, a
    # new switch at l_2032_2033 with a tie from bus2034 below it to bus3001, operated by a crew, and a sectionalizer at
    # l_2019_2021, 7 upgrades for $248,600 in all, and it stops when none fits the $1,400 left.
    cappedLoc = prepared(' with the Budget')
    cappedData = run(cappedLoc, {'budget': '250000'}, keep=True, cleared=())
    cappedMethods = _methods(cappedLoc)
    # The run keeps its runtime directory, as with KEEP_RUNTIME_FILE_DIRECTORY set, and the directory holds the fifteen files
    # the run needed only while it ran and the tie checks' directory, with the solve of the circuit as uploaded among the tie
    # checks. The fifteen are the circuit as the model reads it, the fault study's circuit and the second fault study's two,
    # its normal state and the picked tie closed with cb_202 open, each with OpenDSS's voltage and capacity exports, and the
    # map page with its coloring copy of the circuit and the three images the map writer copies beside it. None of them is in
    # the model's directory itself, and omf lists the runtime directory among the run's files.
    cappedRuntime = Path(cappedLoc, model.RUNTIME_DIR)
    studies = ['faultstudy_peak', 'second_study_normal', 'second_study_tie_bus2034_bus3001_cb_202']
    runtimeFiles = ['circuit.dss', 'color.omd', 'geoJson_offline.html', 'protractor.png', 'protractor-colored.png', 'spinner.gif'] + [study + end for study in studies
        for end in ('.dss', '_voltages.csv', '_capacity.csv')]
    assert len(runtimeFiles) == 15 and sorted(os.listdir(cappedRuntime)) == sorted(runtimeFiles + [model.TIE_CHECK_DIR]) and not set(runtimeFiles) & set(os.listdir(cappedLoc))
    assert {'tiecheck_base.dss', 'tiecheck_base_voltages.csv', 'tiecheck_base_capacity.csv', 'tiecheck_0.dss'} <= set(os.listdir(cappedRuntime / model.TIE_CHECK_DIR)) and model.RUNTIME_DIR in cappedData['fileNames']
    cappedExisting, cappedUpgraded = cappedData['summary']
    assert cappedData['settings']['budget'] == 250000 and (cappedExisting['customer_cost'], cappedUpgraded['customer_cost'], cappedUpgraded['upfront_cost'], cappedUpgraded['benefit_cost_ratio']) == (298728.29, 87941.29, 248600.0, 9.234)
    # Its Annual cost reduction by upgrade table, row by row, with each row's first part, turn, credit and remaining cost,
    # and the four reasons' words where the trim makes outage 1 happen less often and the pair restores loads sooner.
    cappedTable = cappedData['avoidedCostTable']
    assert [(r['outage_id'], r['parts'][0]['line'], r['turn'], round(r['avoided']), None if r['remaining'] is None else round(r['remaining'])) for r in cappedTable['rows']] == [
        ('1', 'Three-phase recloser at l_3030_3035 (custom user upgrade 2)', 1, 46767, None), ('1', 'Vegetation trimming on spans from bus3030 to bus3053 (custom user upgrade 1)', 2, 3223, 12893),
        ('1', 'Generator at load_3056 (custom user upgrade 3)', 3, 8, 9670), ('2', 'Fuse at l_2021_2022', 1, 67202, None),
        ('3', 'Generator at load_2029', 1, 29769, None), ('3', 'Switch at l_2032_2033', 2, 32814, 68405), ('3', 'Sectionalizer at l_2019_2021', 3, 5299, 35590),
        ('4', 'Generator at load_2029', 1, 12140, None), ('4', 'Switch at l_2032_2033', 2, 13564, 61504)], [(r['outage_id'], r['avoided'], r['remaining']) for r in cappedTable['rows']]
    # Its Total row counts the 7 upgrades and gives the upgraded circuit's customers' cost, and its bill of materials the
    # up-front costs, $248,600, their yearly up-front costs, $21,338.49 summed by row with the generators' $778.08 and $3,454.78,
    # and the maintenance and fuel, $1,488.69.
    cappedBom = cappedData['upgrades']
    assert (cappedTable['total']['upgrades'], cappedTable['total']['upgraded_cost'], cappedTable['total']['outage_id']) == (7, 87941.29, '4 outages')
    assert [round(sum(m[key] + (m['annual_cost'] if key == 'maintenance_cost_per_year' and m['upgrade'] == 'fuel' else 0) for m in cappedBom), 2) for key in ('upfront_cost',
        'upfront_cost_per_year', 'maintenance_cost_per_year')] == [248600.0, 21338.49, 1488.69] and [m['upfront_cost_per_year'] for m in cappedBom if m['upgrade'] == 'generator'] == [778.08, 3454.78]
    assert 'by making the outage happen less often.' in cappedTable['rows'][1]['description'] and cappedTable['rows'][5]['description'] == ('Second upgrade to reduce the cost of outage 3 by restoring '
        'loads sooner during the outage. It can only save on the cost that remains after applying the earlier upgrades.')
    # The custom recloser at l_3030_3035, the first upgrade on outage 1, keeps the 117 loads above it energized.
    assert cappedTable['rows'][0]['description'] == 'First upgrade to reduce the cost of outage 1 by keeping more loads energized during the outage.', cappedTable['rows'][0]['description']
    assert [s['upgrade'] for s in cappedData['upfrontBreakdown']] == ['Switch + Tie', 'Three-phase recloser', 'Generator', 'Sectionalizer', 'Generator (custom user upgrade 3)', 'Vegetation trimming', 'Fuse']
    # The pie's slice Switch + Tie is the switch's $8,000 and the tie's $127,300.
    assert cappedData['upfrontBreakdown'][0]['upfront_cost'] == 8000.0 + 127300.0
    # Each outage's two yearly costs on both circuits of the default run are its times a year times its customers' and its
    # utility's cost, within the rounding of the three to OUTAGE_ROW_DECIMALS.
    half = 0.5 * 10 ** -model.OUTAGE_ROW_DECIMALS
    assert all(abs(r[f'{key}_per_year'] - r['weight'] * r[key]) <= half * (2 + r['weight'] + r[key]) for e in cappedData['outages'] for r in e['results'].values()
        for key in ('customer_cost', 'utility_cost'))
    # The New backup generators section's table has the generator at load_2029 on the default run too, $40,000, 10 kW, 25
    # hours of fuel in 19 gal, and 0 hours without power a year on the upgraded circuit, and the custom user upgrade's.
    assert [(r['load'], r['generator_cost'], r['generator_kw'], r['runtime_hours'], r['fuel_gal'], r['hours_upgraded']) for r in cappedData['generatorLoads']['rows']] == [
        ('load_2029', 40000.0, 10.0, 25.0, 19.0, 0.0), ('load_3056', 9000.0, 4.0, 26.2, 8.0, 0.0)]
    # The Outage timeline section of the default run. Its timeline has four bars, March 2024 the vegetation outage 1,
    # November 2024 the equipment outage 2, March 2025 the wind, ice and heat outage 3 and November 2025 the lightning outage
    # 4, each one segment. On the upgraded circuit outage 1, which the trim makes happen 75% as often, has its 5,027.2
    # customer-minutes when it happens there times 0.75, 3,770.4, while the Outage log gives the 5,027.2 beside its 0.375
    # times a year.
    cappedStats = cappedData['statistics']
    bars = {tab: [(month, cause, value) for cause, values in cappedStats[tab]['timeline'].items() for month, value in zip(cappedStats['months'], values) if value is not None]
        for tab in ('existing', 'upgraded')}
    assert sorted((month, cause) for month, cause, _ in bars['existing']) == [('2024-03', 'vegetation'), ('2024-11', 'equipment'), ('2025-03', 'wind_ice_heat'), ('2025-11', 'lightning')]
    assert [(month, cause) for month, cause, _ in bars['existing']] == [(month, cause) for month, cause, _ in bars['upgraded']] and len(cappedStats['months']) == 21
    cappedOne = next(e for e in cappedData['outages'] if e['outage_id'] == '1')['results']
    assert next(value for month, cause, value in bars['existing'] if cause == 'vegetation') == round(cappedOne['Existing circuit']['customer_minutes'], 1) == 39921.8
    assert next(value for month, cause, value in bars['upgraded'] if cause == 'vegetation') == 3770.4 and (round(cappedOne['Upgraded circuit']['customer_minutes']), cappedOne['Upgraded circuit']['weight']) == (5027, 0.375)
    cappedLog = pd.read_csv(pJoin(cappedLoc, model.GREEDY_LOG_FILE), keep_default_na=False)
    over = cappedLog[cappedLog['verdict'] == 'skipped: over budget']
    assert len(over) > 0 and (over['fits_budget'] == 'no').all() and all('against a budget of $250,000' in d for d in over['detail']) and all(s['portfolio_upfront_cost'] <= 250000 for s in cappedData['greedySteps'])
    lastStep = cappedLog[cappedLog['step'] == len(cappedData['greedySteps']) + 1]
    assert set(lastStep['verdict']) <= {'skipped: over budget', 'skipped: already chosen', 'skipped: below floor alone', 'skipped: device conflict', 'skipped: unit rule', 'skipped: tie rule'}
    assert (lastStep['verdict'] == 'skipped: over budget').any() and not (cappedLog['verdict'] == 'best but below the floor').any() and any('stays within $250,000' in line for line in cappedMethods)
    assert not any(w.startswith('The Budget of') for w in _logged(cappedLoc)['warning']) and [line for line in cappedMethods if line.startswith('With the Budget of')] == ['With the Budget of $250,000 '
        'the custom user upgrades went in the best benefit/cost first, each tried on top of the ones already in, while one still fit, in the order custom user upgrade 2, custom user upgrade 1 and custom user upgrade 3. '
        'Their rounds are the rows of step 0 of log_greedy_upgrades_search.csv, each trial with its benefit/cost and whether it went in, and each one that did not fit.']
    # The default run's methods log ends in the 44 lines of the notes on the page's charts and tables, each opening with the
    # name of its chart or table, in the page's order, the Annual cost reduction by upgrade table's among them saying
    # that the custom user upgrades went in the best benefit/cost first, and the restoration times map's last one on outage 1,
    # which the trim makes happen less often. Its warnings log holds its 6 warnings in its one column, the count the page's
    # line at the top gives.
    cappedNotes = _notes(cappedLoc)
    assert [len(cappedNotes[key]) for key in model.NOTE_NAMES] == [6, 2, 2, 2, 7, 1, 1, 4, 3, 1, 1, 5, 1, 2, 4, 2] and cappedMethods[-44:] == model.noteLines(cappedNotes), cappedMethods[-44:]
    assert model.PICK_ORDER_NOTE.format(order=model.PICK_ORDER_USER[True]) in cappedNotes['avoidedCosts'] and any(note.startswith('The custom user upgrades are installed whatever their benefit/cost, the best '
        'benefit/cost first while one still fits the Budget.') for note in cappedNotes['avoidedCosts'])
    assert cappedMethods[-44].startswith('NPV chart. The customers\' avoided outage cost is composed of the customers\' sustained and momentary')
    # The Annual cost reduction by upgrade chart's lines come before its table's and say that the steps run by size and the credit by turn.
    assert cappedMethods[-34].startswith('Annual cost reduction by upgrade chart. The first bar is what outages cost customers a year on the existing circuit') and cappedMethods[-33].startswith(
        'Annual cost reduction by upgrade chart. The steps are sorted by size') and cappedMethods[-32].startswith('Annual cost reduction by upgrade table. ')
    assert cappedNotes['restorationMap'][-1] == 'On the upgraded circuit outage 1 happens 75% as often as before.' and cappedMethods[-2].startswith('Bill of materials table. Every upgrade row') and cappedMethods[-1].startswith('Bill of materials table. The column "Up-front cost at 7%')
    assert cappedData['loggedWarnings'] == len(_logged(cappedLoc)) == 6 and _underFloorNumbers(cappedLoc) == [('custom user upgrade 3', 'Standby generator for the home at load 3056', 'saves', 8, 928)] and 'warnings' not in cappedData and 'notes' not in cappedData
    # The restoration times map of the default run. Outage 1 keeps 135 loads out 296 min until the repair on the existing
    # circuit, and on the upgraded circuit the recloser at l_3030_3035 keeps all but 18 on, 17 of which wait for the repair
    # while the generator at load_3056 carries its load, and the trim makes the outage happen 75% as often, so the 17 read 222 min
    # (3.7 h). Its total customer outage time is its
    # 39,921.75 customer-minutes, 665.4 h, on the Existing circuit tab and 5,027.2 x 0.75 on the Upgraded circuit tab, 62.8 h,
    # each the legend's title after "Customer outage time: ", the second with (weighted). Outages 2 to 4 happen as often as before and
    # go one way on the upgraded circuit, so their totals there read (actual), outage 2's 25.3 h under the fuse at l_2021_2022
    # credited on it.
    cappedOutages = cappedData['maps']['restoration']['outages']
    cappedRows = {e['outage_id']: e['results'] for e in cappedData['outages']}
    column = 'Outage 1 (time out)'
    baseMap, upgradedMap = (pd.read_csv(Path(cappedLoc, name), index_col='name', dtype=str, keep_default_na=False)[column] for name in (model.RESTORATION_EXISTING_FILE, model.RESTORATION_UPGRADED_FILE))
    assert baseMap[baseMap.index.str.startswith('load_') & (baseMap != '')].value_counts().to_dict() == {'Out 4.9 h, until repair': 135}
    assert upgradedMap[upgradedMap.index.str.startswith('load_') & (upgradedMap != '')].value_counts().to_dict() == {'Out 3.7 h, until repair': 17, 'Fed 3.7 h by generator, until repair': 1}
    # The generator at load_2029 carries it through outage 3 until the repair and through outage 4 until a crew switches it
    # back on.
    cappedUpgraded = pd.read_csv(Path(cappedLoc, model.RESTORATION_UPGRADED_FILE), index_col='name', dtype=str, keep_default_na=False)
    assert (cappedUpgraded.at['load_2029', 'Outage 3 (time out)'], cappedUpgraded.at['load_2029', 'Outage 4 (time out)']) == ('Fed 10.5 h by generator, until repair',
        'Fed 120 min by generator, until switched on')
    assert cappedOutages[0]['totals'] == ['665.4 h (actual)', '62.8 h (weighted)'] and cappedRows['1']['Existing circuit']['customer_minutes'] == 39921.75
    assert all(o['totals'] == [f'{model.hoursWords(cappedRows[o["id"]]["Existing circuit"]["customer_minutes"])} (actual)', f'{model.hoursWords(cappedRows[o["id"]]["Upgraded circuit"]["customer_minutes"] * cappedRows[o["id"]]["Upgraded circuit"]["weight"] / cappedRows[o["id"]]["Existing circuit"]["weight"])} ({"weighted" if o["id"] == "1" else "actual"})']
        for o in cappedOutages)
    assert cappedOutages[1]['totals'] == ['240.6 h (actual)', '25.3 h (actual)'] and cappedOutages[1]['upgrades'] == ['Fuse at l_2021_2022'] and cappedRows['2']['Upgraded circuit']['weight'] == cappedRows['2']['Existing circuit']['weight']
    assert (cappedOutages[0]['existingCalculation'], cappedOutages[0]['calculation']) == (['135 customers x 4.93 h = 665.4 h'], ['17 customers x 4.93 h = 83.8 h', 'x 75% as often as on the existing circuit = 62.8 h'])
    cappedColoring = json.loads(Path(cappedRuntime, 'color.omd').read_text())['attachments']['coloringFiles']
    assert [cappedColoring[name]['columnLabels'][column] for name in (model.RESTORATION_EXISTING_FILE, model.RESTORATION_UPGRADED_FILE)] == ['Customer outage time: 665.4\u00a0h (actual)', 'Customer outage time: 62.8\u00a0h (weighted)']
    # The Upgrades lines. Outage 1's are the three custom user upgrades, the recloser, the trim, whose place is its 6 spans, and the
    # generator's three parts, each type with its custom user upgrade's name, and outage 3's the generator's three parts, the switch and tie and the
    # sectionalizer, each part's type and place as the equipment map's table has them.
    assert cappedOutages[0]['upgrades'] == ['Three-phase recloser (custom user upgrade 2) at l_3030_3035', 'Vegetation trimming (custom user upgrade 1) at 6 spans, 1,260 ft',
        'Generator (custom user upgrade 3) at load_3056', 'Islanding switch at load_3056', 'Generator disconnect at load_3056'], cappedOutages[0]['upgrades']
    assert cappedOutages[2]['upgrades'] == ['Generator at load_2029', 'Islanding switch at load_2029', 'Generator disconnect at load_2029', 'Switch at l_2032_2033', 'Tie at bus2034 to bus3001',
        'Sectionalizer at l_2019_2021'], cappedOutages[2]['upgrades']
    # The trim sits on outage 1's span and is credited on it, so on the Upgraded circuit tab the span is red and the trim's
    # green under "Failed component with vegetation trimming", which that tab's entry names with its colors. The recloser at
    # l_3030_3035, credited on outage 1 too, sits on none of its failed components. Every other failed component stays red,
    # and the Existing circuit tab, whose entry has no specialValues, has every failed component red.
    assert cappedUpgraded.at['l_3038_3039', 'Outage 1 (time out)'] == 'Failed component with vegetation trimming' and baseMap['l_3038_3039'] == model.FAILED_COMPONENT
    assert [cappedUpgraded.at[name, f'Outage {e} (time out)'] for e, name in (('2', 'l_2024_2025'), ('3', 'l_2026_2027'), ('3', 'l_2027_2032'), ('4', 'l_2003_2004'))] == [model.FAILED_COMPONENT] * 4
    assert cappedColoring[model.RESTORATION_UPGRADED_FILE]['specialValues'] == {'Failed component with vegetation trimming': {'failed': True, 'colors': ['#11da8d']}}
    assert 'specialValues' not in cappedColoring[model.RESTORATION_EXISTING_FILE]
    # The methods log's line on how the restoration times are computed comes right after the line on line work, with its
    # sentence on outage 1.
    lineWork = next(i for i, line in enumerate(cappedMethods) if line.startswith('Line work and animal guards address'))
    assert cappedMethods[lineWork + 1] == ('The restoration times map shows one outage at a time. On the Existing circuit tab each load has its actual time out in the outage. On the Upgraded '
        'circuit tab each load has a weighted time, its time out when the outage happens on the upgraded circuit, averaged over the ways the outage can go there, times how often the '
        'outage still happens compared with the record, so it is not a time a customer sees when an upgrade makes the outage less frequent. In this run outage 1 happens 75% as often, so a '
        'load out 296 min when it happens reads 222 min. An outage\'s customer outage time is the sum of the loads\' times, one customer a load, sustained interruptions alone. On the '
        'Upgraded circuit tab the customer outage time reads (weighted) when the upgrades make the outage less frequent or the outage can go more than one way there, and (actual) otherwise and whenever '
        'it is zero.'), cappedMethods[lineWork + 1]
    # A run that would generate ties stops before anything is simulated when a backbone bus of a feeder has no usable
    # coordinates, here bus2017 moved to 0, 0 in the circuit's .omd. With Default Model Upgrades Off and the tests' tie no tie is
    # generated, so the same circuit runs, with no warning about its map.
    unplacedLoc = prepared(' with a bus at 0, 0', {model.DEFAULT_CUSTOM_USER_UPGRADES: ','.join(model.CUSTOM_USER_UPGRADE_COLUMNS) + '\n' + TEST_USER_TIE})
    omd = json.loads(Path(unplacedLoc, model.DEFAULT_FEEDER + '.omd').read_text())
    for ob in omd['tree'].values():
        if isinstance(ob, dict) and ob.get('name') == 'bus2017':
            ob['latitude'], ob['longitude'] = 0, 0
    Path(unplacedLoc, model.DEFAULT_FEEDER + '.omd').write_text(json.dumps(omd))
    _raises('1 of those buses has no usable latitude and longitude (none, or 0, 0), among them bus2017.', model.work, unplacedLoc, model.defaultInputs())
    run(unplacedLoc, {'defaultModelUpgrades': 'off'})
    assert not any(w.startswith('The circuit\'s lines are a median') for w in _logged(unplacedLoc)['warning'])
    # Failure rates (transformers only, to keep the run short), through the framework, with no custom user upgrades. Every
    # failure is a fused service transformer's, which its own fuse clears, so no device, line work or generator option is
    # made, and the search tries only the generated ties and the new switches offered with a tie, every mix of remote control
    # of each of iowa240's five ties (2 each, its restorations using no switch) and of its 43 switch sites (4 each, the new
    # switch and the tie switch, l_2013_2019 among them, with no user tie to be parallel to), none of which changes a
    # transformer's failure. So it picks nothing, and the report is the existing circuit alone (the page says so).
    ratesLoc = prepared(' with failure rates', {'transformer_rates.csv': ','.join(model.RATE_COLUMNS) + '\nservice_transformer,all,equipment,0.003,unit,4,0,0\n', model.DEFAULT_CUSTOM_USER_UPGRADES: ','.join(model.CUSTOM_USER_UPGRADE_COLUMNS) + '\n'})
    ratesData = run(ratesLoc, {'outageSource': 'rates', 'failureRatesDataFileName': 'transformer_rates.csv'}, keep=True)
    ratesMethods = _methods(ratesLoc)
    assert ratesData['settings']['outageSource'] == 'rates' and ratesData['settings']['recordYears'] is None and len(ratesData['outages']) > 150 and ratesData['statistics']['months'] == []
    # With failure rates the timeline is empty, and with nothing proposed the upgraded circuit's statistics are the
    # existing circuit's, its by cause and by failed component type its outages that happen, every one of them a fused
    # service transformer's equipment failure, and each outage gives no end, as it gives no start.
    assert ratesData['statistics']['causes'] == [] and ratesData['statistics']['existing'] == ratesData['statistics']['upgraded'] and ratesData['statistics']['existing']['timeline'] == {}
    ratesHappening = [e for e in ratesData['outages'] if e['results']['Existing circuit']['weight'] > 0]
    assert [(r['category'], r['outages']) for r in ratesData['statistics']['existing']['byCause']] == [('equipment', len(ratesHappening))] and len(ratesHappening) > 150
    assert [r['component_type'] for r in ratesData['statistics']['existing']['byComponent']] == ['service_transformer'] and all((e['start'], e['end']) == ('', '') for e in ratesData['outages'])
    assert inputsOf(ratesLoc)['runtimeEst_min'] == model.runtimeEstimate(ratesLoc) == round(model.RUNTIME_SCALE * len(ratesData['outages']) ** model.RUNTIME_OUTAGE_POWER * 194 ** model.RUNTIME_LOAD_POWER / 60.0, 2) > 0
    assert all(e['source'] == 'rates' and e['component_type'] == 'service_transformer' for e in ratesData['outages']) and ratesData['summary'][0]['customer_cost'] > 0
    assert ratesData['upgradedName'] is None and [row['circuit'] for row in ratesData['summary']] == ['Existing circuit'] and ratesData['settings']['candidates'] == 0 and ratesData['avoidedCostTable']['rows'] == [] and ratesData['avoidedCostTable']['byUpgrade']
    assert ratesData['upgrades'] == [] and ratesData['generatorLoads'] == {'rows': [], 'total': None} and ratesData['upfrontBreakdown'] == [] and ratesData['portfolioNames'] == [ratesData['summary'][0]['circuit']] and ratesData['greedySteps'] == []
    ratesLog = pd.read_csv(pJoin(ratesLoc, model.GREEDY_LOG_FILE), keep_default_na=False)
    assert len(ratesLog) == 5 * 2 + 43 * 4 and set(ratesLog['kind']) == {'tie', 'tie + automation', 'switch + tie', 'switch + tie + automation'} and (ratesLog['verdict'] == 'tried, below the floor alone').sum() == 181
    assert (ratesLog['verdict'] == 'best but below the floor').sum() == 1 and (pd.to_numeric(ratesLog['marginal_avoided_cost']) == 0).all()
    assert ratesData['settings']['loadsWithGenerators'] == []
    # With failure rates the restoration times map has the all outages views alone, its coloring files the four index columns,
    # and its notes in the methods log say so, with no line on an outage made less frequent. Every load's own transformer fails
    # at the same rate, so every load and bus has a row in SAIDI, SAIFI and CAIDI, and none has a momentary interruption. Each
    # load's sustained interruptions a year round to 0.00 at SAIFI's two decimals, the values the map colors.
    ratesMap = pd.read_csv(pJoin(ratesLoc, model.RESTORATION_EXISTING_FILE), dtype=str, keep_default_na=False)
    assert list(ratesMap.columns) == ['name'] + [column for _, column, _ in model.RESTORATION_INDICES.values()] and ratesData['maps']['restoration']['outages'] == []
    ratesNotes = _notes(ratesLoc)
    assert ratesNotes['restorationMap'] == ['The map colors each load by its reliability index a year over all outages on the circuit as uploaded and on the upgraded circuit.',
        'A load that is never out in the chosen view stays gray, and a bus takes the highest value of its loads.']
    # A failure-rates run has no outage views, so its methods log has no line on how their times are computed, and the
    # restoration files' columnLabels name no column. The run keeps its runtime directory, where the map page's coloring copy
    # of the circuit is.
    ratesColoring = json.loads(Path(ratesLoc, model.RUNTIME_DIR, 'color.omd').read_text())['attachments']['coloringFiles']
    assert not any(line.startswith('The restoration times map shows one outage at a time.') for line in ratesMethods) and all(
        ratesColoring[name]['columnLabels'] == {} and 'specialValues' not in ratesColoring[name] for name in (model.RESTORATION_EXISTING_FILE, model.RESTORATION_UPGRADED_FILE))
    # Its methods log ends in the 36 lines of its notes in the page's order, the reclosing note of failure rates, the None
    # row's note and the Outage log's note on underground failures among them, and none on a tie the model generated, on the
    # Annual cost reduction by upgrade chart or generator-supported loads, since nothing is proposed, or on the outage timeline, which failure rates do not have.
    assert [len(ratesNotes[key]) for key in model.NOTE_NAMES] == [6, 2, 2, 0, 6, 1, 0, 2, 2, 0, 1, 6, 0, 2, 4, 2] and ratesMethods[-36:] == model.noteLines(ratesNotes), [len(ratesNotes[key]) for key in model.NOTE_NAMES]
    assert any(note.startswith('With failure rates, each input_failureRates.csv row\'s share_of_failures_cleared_by_reclosing') for note in ratesNotes['avoidedCosts'])
    assert any(note.startswith('The None row lists the outages') for note in ratesNotes['avoidedCosts'])
    assert (ratesMap.iloc[:, 1:4] != '').all().all() and (ratesMap['MAIFI_E (momentary events a year)'] == '').all() and set(ratesMap['SAIFI (interruptions a year)']) == {'0.00'}
    # With nothing proposed the upgraded circuit file is the circuit as uploaded with the breakers the model assumes, set for it.
    assert os.path.isfile(pJoin(ratesLoc, model.UPGRADED_CIRCUIT_FILE)) and any('The breakers the model assumes are set for the circuit as uploaded, since no upgrade is proposed.' in line
        for line in ratesMethods)
    # A GridLAB-D circuit: the co-op feeder with fuses, a record of three outages on two laterals, no candidate rows (the trim
    # and recloser stories of this run are generated options), and no customer file, since the bundled one names a load of
    # iowa240, so every load takes the class its phases give, all residential.
    gldLoc = prepared(' on a GridLAB-D circuit', {model.DEFAULT_OUTAGES: ','.join(model.OUTAGE_COLUMNS) + '\ntree1,vegetation,2024-05-01 10:00,2024-05-01 13:00,17106,overhead_line\n'
        'tree2,vegetation,2024-08-01 10:00,2024-08-01 13:00,19501,overhead_line\ngust,wind_ice_heat,2024-09-01 10:00,2024-09-01 10:02,17106,overhead_line\n',
        model.DEFAULT_CUSTOM_USER_UPGRADES: ','.join(model.CUSTOM_USER_UPGRADE_COLUMNS) + '\n'}, 'Olin Barre Fault')
    gldData = run(gldLoc, {'feederName1': 'Olin Barre Fault'})
    gldMethods = _methods(gldLoc)
    assert gldData['settings']['circuit'] == 'gridlabd' and gldData['settings']['extentEngine'] == 'zones' and gldData['settings']['loads'] == 333 and gldData['settings']['recordYears'] == 1
    gldWarnings = _logged(gldLoc)['warning'].tolist()
    assert ('This circuit is GridLAB-D, and the power flow check of the circuit and of its tie restorations, the fault studies, the protective devices\' sizes and the upgraded '
        'circuit file need an OpenDSS circuit, so the model skips them and checks tie restorations by topology alone.') in gldWarnings and gldData['summary'][0]['saifi'] > 0
    assert any('Classes: 333 residential (333 from phases)' in line for line in gldMethods) and gldWarnings[0].startswith('The circuit is one feeder, assumed to have a circuit breaker')
    # A GridLAB-D circuit has no upgraded circuit file, so the breaker is not written anywhere.
    assert gldWarnings[0].endswith('so the model adds one at 21003, the element that leaves the source.') and not os.path.exists(pJoin(gldLoc, model.UPGRADED_CIRCUIT_FILE))
    # A GridLAB-D circuit has no fault study, so no device is sized, set or checked and no fuse's scheme falls back.
    assert not any('fault study' in line or 'protection checks' in line for line in gldMethods) and not any(w.startswith('Fuse saving, the Fuse Coordination') for w in _logged(gldLoc)['warning'])
    # Fuses clear the permanent faults, and the breaker the model assumes on the line leaving the source, 21003, recloses for
    # the blink.
    assert [e['results']['Existing circuit']['device'] for e in gldData['outages']] == ['R1203', 'R1182', '21003'] and gldData['outages'][0]['element'] == '17106'
    # The search picks one switch, at 19589 in zone R1182, and nothing else, so the report is the existing circuit and that result
    # (recorded outages happen as recorded, so no recloser is credited with turning the fuse-cleared tree outage into a
    # blink). Opening the new switch by hand is a restoration crew trip the circuit did not take before.
    assert [row['circuit'] for row in gldData['summary']] == ['Existing circuit', 'Upgraded circuit'] and [s['added'] for s in gldData['greedySteps']] == ['Default model upgrade: switch at 19589']
    gldMap = gldData['equipmentTables']['upgraded']
    assert gldData['upgradedName'] == gldData['summary'][1]['circuit'] and gldMap[0]['parts'][0]['location'] == '19589' and gldData['settings']['candidates'] == 0
    assert gldMap[0]['placement_rule'].startswith('A switch ')
    assert gldData['summary'][1]['utility_restoration'] > gldData['summary'][0]['utility_restoration'] == 0
    # The same run with a floor no option reaches: the first step tries every option alone and adds nothing, so the report is
    # the existing circuit alone and there is no portfolio (the page says the search added nothing).
    noneData = run(gldLoc, {'benefitCostFloor': '1000'})
    noneMethods = _methods(gldLoc)
    assert [row['circuit'] for row in noneData['summary']] == ['Existing circuit'] and noneData['upgradedName'] is None and noneData['greedySteps'] == [] and noneData['avoidedCostTable']['rows'] == []
    noneLog = pd.read_csv(pJoin(gldLoc, model.GREEDY_LOG_FILE), keep_default_na=False)
    assert noneData['settings']['benefitCostFloor'] == 1000 and noneData['upgrades'] == [] and len(noneLog) > 0 and set(noneLog['step']) == {1}
    assert noneData['mapColumns'][model.ZONES_UPGRADED_FILE] == [model.ZONE_COLORING_EXISTING_COLUMN] and noneData['expectedCosts']['upgraded'] is None
    # With nothing proposed the Upgraded circuit tabs show the circuit as uploaded, the equipment map's with nothing to color and
    # the restoration times map's the same as its Existing circuit tab.
    assert len(pd.read_csv(pJoin(gldLoc, model.EQUIPMENT_NEW_FILE))) == 0 and Path(gldLoc, model.RESTORATION_UPGRADED_FILE).read_text() == Path(gldLoc, model.RESTORATION_EXISTING_FILE).read_text()
    assert all(tab['hide'] == [] for key in noneData['maps'] for tab in noneData['maps'][key]['tabs'])
    # Its outage table under the map holds each outage's total on both tabs, the same total with (actual) on both, and "None"
    # under Upgrades, and the methods log's line on the restoration times has no sentence on an outage of the run.
    noneOutages = noneData['maps']['restoration']['outages']
    assert len(noneOutages) == 3 and all(o['upgrades'] == ['None'] and o['totals'][1] == o['totals'][0] and o['totals'][0].endswith(' (actual)') for o in noneOutages)
    assert [line for line in noneMethods if line.startswith('The restoration times map shows one outage at a time.')] == [model.restorationMethod([], None, None)] and 'In this run' not in model.restorationMethod([], None, None)
    # Every output of the NPV section and the New equipment and labor costs section is there at $0, with no pie slice (the page
    # draws one grey circle instead), and the Annual cost reduction by upgrade table's Total row avoids $0, with no upgrade and no
    # upgraded circuit's cost.
    assert all(value == 0 for part in noneData['upgradedNpv'].values() for value in part.values()) and noneData['upfrontBreakdown'] == [] and noneData['equipmentTables']['upgraded'] == []
    noneTotal = noneData['avoidedCostTable']['total']
    assert (noneTotal['avoided'], noneTotal['upgrades'], noneTotal['upgraded_cost']) == (0, 0, None) and 'total' not in noneTotal
    assert len(_notes(gldLoc)['utilityCosts']) == 2
    assert any(f'{len(noneLog)} trials in 1 rounds, 0 picks' in line for line in noneMethods)
    # The run with the Budget, the bundled customers file and the bundled custom user upgrades, with a Relay of the circuit's
    # own at cb_301 whose phase pickup,
    # 75 A, is 1.8 times the 41.6 A feeder 3 carries at the peak 5 years out. A cold restoration through a tie from feeder 2
    # to bus3001 or bus3076 would put up to 65.7 A on the relay, the section below cb_203 counted twice, more than the 60 A
    # that are 80% of its pickup, so the relay refuses each one the search tries. The pair of the switch at l_2032_2033 and
    # the tie from bus2034 to bus3001 then scores 0 at the first step, the search buys no tie and the run proposes the three
    # custom user upgrades and five picks of its own, the fuse at l_2021_2022, a recloser at l_2003_2004 and generators at
    # load_2029, load_2052 and load_2043, for $246,300, and one warning names the relay, the 10 ties whose restorations it
    # refused, the tie from bus2034 to bus3001 among them, and its worst refusal, so the user learns that a setting of the file
    # cost the ties. The pairs whose
    # switch is pad-mounted gear on cable, at l_2053_2057, l_2057_2058 and l_2057_2059, are over the Budget at the switch's
    # $60,000, so their ties are never tried.
    relayLoc = prepared(' with a relay of the circuit\'s own at 75 A')
    relayOmd = json.loads(Path(relayLoc, model.DEFAULT_FEEDER + '.omd').read_text())
    items = [ob for _, ob in sorted(relayOmd['tree'].items(), key=lambda item: int(item[0]))]
    at = next(n for n, ob in enumerate(items) if ob.get('object') == '!CMD' and ob.get('name') == 'makebuslist')
    items[at:at] = [{'object': 'relay', 'name': 'r_cb_301', 'monitoredobj': 'line.cb_301', 'monitoredterm': '1', 'switchedobj': 'line.cb_301', 'switchedterm': '1', 'type': 'current',
        'phasecurve': 'ext_inv', 'phasetrip': '75', 'tdphase': '2.31', 'phaseinst': '0', 'groundcurve': 'ext_inv', 'groundtrip': '100', 'tdground': '2.34', 'groundinst': '0', 'shots': '4',
        'recloseintervals': '(0.4,15,30)'}]
    relayOmd['tree'] = {str(n + 1): ob for n, ob in enumerate(items)}
    Path(relayLoc, model.DEFAULT_FEEDER + '.omd').write_text(json.dumps(relayOmd))
    relayData = run(relayLoc, {'budget': '250000'}, cleared=())
    relayLog = pd.read_csv(pJoin(relayLoc, model.GREEDY_LOG_FILE), dtype=str, keep_default_na=False)
    relayPair = relayLog[(relayLog['step'] == '1') & (relayLog['option'] == 'Default model upgrade: switch at l_2032_2033 and tie bus2034 to bus3001')]
    assert (relayData['summary'][1]['upfront_cost'], relayData['summary'][1]['customer_cost'], len({row['option'] for row in relayData['upgrades']})) == (246300.0, 101811.08, 8)
    assert relayPair[['marginal_benefit_cost_ratio', 'detail']].values.tolist() == [['0.0', '']] and not any('tie' in row['option'] for row in relayData['upgrades'])
    refusing = [w for w in _logged(relayLoc)['warning'] if 'refused restorations' in w]
    assert refusing == ['The breaker at cb_301, one of the circuit\'s own, refused restorations through 10 ties the run tried (tie_bus2017_bus3001, tie_bus2019_bus3001, '
        'tie_bus2021_bus3001, tie_bus2026_bus3001, tie_bus2028_bus3001, tie_bus2032_bus3001, tie_bus2034_bus3001, tie_bus2035_bus3001, tie_bus2040_bus3001 and tie_bus2042_bus3001), '
        'since at worst it would then carry 65.7 A at the peak 5 years out, the section counted 2 times for cold-load pickup since the restoration comes more than 30 minutes after '
        'the outage starts, more than 80% of its 75 A phase pickup. The model never changes the settings its circuit file gives it, so the run left those restorations out, and settings '
        'that carry the load would let them pass it.'], refusing
    # What stops a run (run directly, so that the framework does not log an error): a GridLAB-D circuit without a SWING node,
    # and a record with no outages.
    badLoc = prepared(' on a broken circuit', circuit='greensboro_NC_rural')
    _raises('The GridLAB-D circuit has no SWING node', model.work, badLoc, model.defaultInputs())
    emptyLoc = prepared(' on a broken circuit', {model.DEFAULT_OUTAGES: ','.join(model.OUTAGE_COLUMNS) + '\n'})
    _raises('No outages: input_outages.csv gives none for this circuit', model.work, emptyLoc, model.defaultInputs())
    # A run that stops with an error keeps its runtime directory, here with what comes before the outages are read, the circuit
    # as the model reads it, the fault study's circuit with its exports and the tie checks' directory with the solve of the
    # circuit as uploaded. A run in the same directory starts with a new runtime directory, so a file an earlier run left there
    # is gone.
    emptyRuntime = Path(emptyLoc, model.RUNTIME_DIR)
    keptFiles = ['circuit.dss', 'faultstudy_peak.dss', 'faultstudy_peak_capacity.csv', 'faultstudy_peak_voltages.csv', model.TIE_CHECK_DIR]
    baseFiles = ['tiecheck_base.dss', 'tiecheck_base_capacity.csv', 'tiecheck_base_voltages.csv']
    assert sorted(os.listdir(emptyRuntime)) == keptFiles and sorted(os.listdir(emptyRuntime / model.TIE_CHECK_DIR)) == baseFiles
    (emptyRuntime / model.TIE_CHECK_DIR / 'tiecheck_7.dss').write_text('')
    (emptyRuntime / 'color.omd').write_text('')
    _raises('No outages: input_outages.csv gives none for this circuit', model.work, emptyLoc, model.defaultInputs())
    assert sorted(os.listdir(emptyRuntime)) == keptFiles and sorted(os.listdir(emptyRuntime / model.TIE_CHECK_DIR)) == baseFiles
    for loc in (defaultLoc, cappedLoc, unplacedLoc, ratesLoc, gldLoc, relayLoc, badLoc):
        shutil.rmtree(loc, ignore_errors=True)
    __neoMetaModel__.renderAndShow(modelLoc)


def _testUserRuns():
    ''' The second set of full model runs, the custom user upgrades alone with Default Model Upgrades Off, the tests' user tie
	with the remote control of its switch and of cb_202 and cb_203 (TEST_REMOTE_TIE) on the default input_outages.csv, a custom
	undergrounding of outage 4's span, and the Budget picking among custom user upgrades. '''
    modelLoc, inputsOf, prepared, run = _runPlace(), _runInputs, _prepared, _run
    # The defaults with Default Model Upgrades Off and the tests' tie with the remote control of its switch and of cb_202 and
    # cb_203 (TEST_REMOTE_TIE) have no options and no search, so the circuit upgrades are the tie alone, exactly as its
    # rows ask, at its real benefit/cost, and outage 1 on feeder 3, which the tie does not change, is the None row. The tie
    # costs $111,750 at the default prices and $37,000 for each of its three remote controls.
    header = ','.join(model.CUSTOM_USER_UPGRADE_COLUMNS) + '\n'
    offLoc = prepared(' with default model upgrades off', {model.DEFAULT_CUSTOM_USER_UPGRADES: header + TEST_REMOTE_TIE})
    offData = run(offLoc, {'defaultModelUpgrades': 'off'})
    offMethods = _methods(offLoc)
    offExisting, offUpgraded = offData['summary'][0], offData['summary'][1]
    assert [row['circuit'] for row in offData['summary']] == ['Existing circuit', 'Upgraded circuit'] and offData['greedySteps'] == [] and len(pd.read_csv(pJoin(offLoc, model.GREEDY_LOG_FILE))) == 0
    assert (offExisting['customer_cost'], offUpgraded['customer_cost'], offUpgraded['upfront_cost'], offUpgraded['benefit_cost_ratio']) == (248513.78, 154948.52, 222750.0, 3.967) and offData['settings']['defaultModelUpgrades'] == 'off'
    offAvoided = offData['avoidedCostTable']
    assert {r['option'] for r in offAvoided['rows']} == {'custom user upgrade 1'} and [l['outage_id'] for l in offAvoided['none']['lines']] == ['1'] and offAvoided['none']['description'] == 'No upgrade changes this outage.'
    assert offUpgraded['description'] == 'The custom user upgrades' and [s['upgrade'] for s in offData['upfrontBreakdown']] == ['Tie + Remote control at a switch']
    offRow = offData['equipmentTables']['upgraded'][0]
    assert offRow['placement_rule'] == model.PLACEMENT_RULES['candidateTie'] + ' ' + model.PLACEMENT_RULES['candidateRemote'] and offAvoided['rows'][0]['parts'][0]['line'] == 'Tie bus2026 to bus3001 (custom user upgrade 1)'
    assert [(r['outage_id'], round(100 * r['avoided'] / r['outage_cost'])) for r in offAvoided['rows']] == [('2', 91), ('3', 7), ('4', 64)] and offData['settings']['candidates'] == 1
    offBom = [(m['upgrade'], m['elements'], m['upfront_cost']) for m in offData['upgrades']]
    assert offBom == [('tie', 'bus2026 bus3001', 111750.0), ('automation', 'bus2026 bus3001', 37000.0), ('automation', 'cb_202', 37000.0), ('automation', 'cb_203', 37000.0)]
    # Its Upgraded circuit table under the equipment map has the tie's row alone, and the note on a new tie's length, which the
    # user's tie takes from the map as a generated one does.
    offTable = offData['equipmentTables']['upgraded']
    offNotes = _notes(offLoc)
    assert [r['option'] for r in offTable] == ['custom user upgrade 1'] and [l['outage_id'] for l in offTable[0]['lines']] == ['2', '3', '4'] and offNotes['equipmentUpgraded'] == [
        'A new tie\'s length is 1.3 times the straight map distance between its two buses, because new tie lines are constructed along roads.']
    # Its Upgrade cell names each part by its kind's words and gives the custom user upgrade's name once, after its first line.
    assert [p['upgrade'] for p in offRow['parts']] == ['Tie (custom user upgrade 1)'] + ['Remote control at a switch'] * 3, offRow['parts']
    assert 'No default model upgrade options are generated, since Default Model Upgrades is Off.' in offMethods and offNotes['avoidedCosts'][0] == 'The custom user upgrades are always installed, whatever their benefit/cost.'
    assert not any(w.startswith('The custom user upgrades file') for w in _logged(offLoc)['warning'])
    # A custom underground row of l_2003_2004, outage 4's span, with Default Model Upgrades Off. The undergrounding takes every
    # failure of the span away, so outage 4 no longer happens, and it is credited on it. On the restoration times map's
    # Upgraded circuit tab the span, which can no longer fail, is undergrounding's blue alone under "Undergrounding, failure
    # prevented" and every load stays gray in that outage, while the Existing circuit tab keeps the span red. The other
    # outages' failed components stay red on both tabs. Outage 4's total there reads 0 s with (actual), since it no longer
    # happens.
    buryLoc = prepared(' with a custom undergrounding', {model.DEFAULT_CUSTOM_USER_UPGRADES: header + '1,the span the lightning struck,underground,bus2003,bus2004,\n'})
    buryOutages = run(buryLoc, {'defaultModelUpgrades': 'off'}, keep=True)['maps']['restoration']['outages']
    buryMaps = {name: pd.read_csv(Path(buryLoc, name), index_col='name', dtype=str, keep_default_na=False) for name in (model.RESTORATION_EXISTING_FILE, model.RESTORATION_UPGRADED_FILE)}
    buryColoring = json.loads(Path(buryLoc, model.RUNTIME_DIR, 'color.omd').read_text())['attachments']['coloringFiles']
    assert buryMaps[model.RESTORATION_UPGRADED_FILE]['Outage 4 (time out)'].to_dict() == {name: model.FAILURE_PREVENTED if name == 'l_2003_2004' else '' for name in buryMaps[model.RESTORATION_UPGRADED_FILE].index}
    assert buryMaps[model.RESTORATION_EXISTING_FILE].at['l_2003_2004', 'Outage 4 (time out)'] == model.FAILED_COMPONENT
    assert [buryMaps[name].at[component, f'Outage {e} (time out)'] for name in buryMaps for e, component in (('1', 'l_3038_3039'), ('2', 'l_2024_2025'), ('3', 'l_2026_2027'),
        ('3', 'l_2027_2032'))] == [model.FAILED_COMPONENT] * 8
    assert buryColoring[model.RESTORATION_UPGRADED_FILE]['specialValues'] == {model.FAILURE_PREVENTED: {'failed': False, 'colors': ['#566eee']}} and 'specialValues' not in buryColoring[model.RESTORATION_EXISTING_FILE]
    assert buryOutages[3]['upgrades'] == ['Three-phase undergrounding (custom user upgrade 1) at l_2003_2004'] and buryOutages[3]['totals'][1] == '0.0 h (actual)', buryOutages[3]
    shutil.rmtree(buryLoc, ignore_errors=True)
    # With a Budget the custom user upgrades go in the best benefit/cost first while one still fits, with no floor. With a
    # $200,000 Budget the tests' tie ($222,750) never fits and is left out, a recloser at l_3030_3035 at the default price
    # ($40,000) pays best and goes in first, and a manual tie from bus1001 to bus3076 at the default prices ($129,950), which
    # changes no outage, still fits and goes in after it. The run names the one left out, and the methods say the order.
    budgetLoc = prepared(' with a budget among the custom user upgrades', {model.DEFAULT_CUSTOM_USER_UPGRADES: header + TEST_REMOTE_TIE + '2,a recloser on feeder 3,recloser,bus3030,bus3035,\n'
        '3,a tie a crew closes at the default prices,tie,bus1001,bus3076,\n'})
    budgetData = run(budgetLoc, {'defaultModelUpgrades': 'off', 'budget': '200000'})
    budgetMethods = _methods(budgetLoc)
    assert list(dict.fromkeys(r['option'] for r in budgetData['avoidedCostTable']['rows'])) == ['custom user upgrade 2', 'custom user upgrade 3'] and budgetData['summary'][1]['upfront_cost'] == 169950
    # The two take the default prices, so their parts are typed by the costs rows, and the map's table gives each one's name
    # after its first line as the other table does.
    assert {r['option']: [p['upgrade'] for p in r['parts']] for r in budgetData['equipmentTables']['upgraded']} == {'custom user upgrade 2': ['Three-phase recloser (custom user upgrade 2)'],
        'custom user upgrade 3': ['Tie (custom user upgrade 3)']}, budgetData['equipmentTables']['upgraded']
    assert {r['option']: r['parts'][0]['line'] for r in budgetData['avoidedCostTable']['rows']} == {'custom user upgrade 2': 'Three-phase recloser at l_3030_3035 (custom user upgrade 2)',
        'custom user upgrade 3': 'Tie bus1001 to bus3076 (custom user upgrade 3)'}
    assert 'warnings' not in budgetData and [w for w in _logged(budgetLoc)['warning'] if w.startswith('The Budget of')] == ['The Budget of $200,000 leaves out 1 of the 3 custom user upgrades, custom user upgrade 1 ($222,750). The custom user '
        'upgrades go in the best benefit/cost first while one still fits, and after the 2 that went in ($169,950) this one does not fit in what is left, $30,050. Raise the Budget, or leave it '
        'blank to install every custom user upgrade.']
    assert ('With the Budget of $200,000 the custom user upgrades went in the best benefit/cost first, each tried on top of the ones already in, while one still fit, in the order custom user upgrade 2 '
        'and custom user upgrade 3, and 1 was left out. Their rounds are the rows of step 0 of log_greedy_upgrades_search.csv, each trial with its benefit/cost and whether it went in, and '
        'each one that did not fit.') in budgetMethods
    # The search log holds their two rounds alone, at step 0, the tie that never fits in round 1, the round it does not fit in.
    budgetLog = pd.read_csv(pJoin(budgetLoc, model.GREEDY_LOG_FILE), dtype=str, keep_default_na=False)
    assert budgetLog[['step', 'option', 'fits_budget', 'verdict', 'detail']].values.tolist() == [
        ['0', 'custom user upgrade 1', 'no', 'skipped: over budget', 'round 1 of the custom user upgrades, $222,750 of up-front cost with it, against a budget of $200,000'],
        ['0', 'custom user upgrade 2', 'yes', 'accepted', 'round 1 of the custom user upgrades'], ['0', 'custom user upgrade 3', 'yes', 'tried, not the best', 'round 1 of the custom user upgrades'],
        ['0', 'custom user upgrade 3', 'yes', 'accepted', 'round 2 of the custom user upgrades']], budgetLog
    # The tie that changes no outage has a row of its own at the end, with no outage, its whole cost in the bill of materials,
    # and each custom user upgrade's name follows its first line.
    tieRow = budgetData['avoidedCostTable']['rows'][-1]
    assert (tieRow['outage_id'], tieRow['avoided'], tieRow['description'], tieRow['parts'][0]['line']) == ('', None, 'Changes no outage.', 'Tie bus1001 to bus3076 (custom user upgrade 3)')
    assert round(sum(m['upfront_cost'] for m in budgetData['upgrades'] if m['option'] == 'custom user upgrade 3'), 2) == 129950.0
    assert all(r['avoided'] > 0 and r['parts'][0]['line'] == 'Three-phase recloser at l_3030_3035 (custom user upgrade 2)' for r in budgetData['avoidedCostTable']['rows'][:-1])
    budgetNotes = _notes(budgetLoc)
    assert budgetNotes['avoidedCosts'][0] == 'The custom user upgrades are installed whatever their benefit/cost, the best benefit/cost first while one still fits the Budget.'
    assert model.PICK_ORDER_NOTE.format(order=model.PICK_ORDER_USER[True]) in budgetNotes['avoidedCosts']
    # Single-phase feeders. iowa240 with two single-phase lines leaving bus1 beside cb_101, cb_201 and cb_301, l_1_9001 with a
    # load two spans out and l_1_9101 with a load through a Fuse of the circuit's own, has five feeders. l_1_9001 gets an
    # assumed breaker, written into the upgraded circuit file as a Relay like the others, which clears the tree outage on its
    # second span, and the fuse at l_1_9101 heads its feeder, so the blink at its head blows it and its load waits the
    # Manual Switching Time for a crew. The upgraded circuit file solves in OpenDSS.
    singleLoc = prepared(' with single-phase feeders', {model.DEFAULT_CUSTOM_USER_UPGRADES: header + TEST_USER_TIE, model.DEFAULT_OUTAGES: bundledFile(model.DEFAULT_OUTAGES).read_text() + '5,vegetation,2025-06-01 10:00:00,2025-06-01 13:00:00,l_9001_9002,overhead_line\n6,wind_ice_heat,2025-07-01 10:00:00,2025-07-01 10:02:00,l_1_9101,overhead_line\n'})
    omdPath = Path(singleLoc, model.DEFAULT_FEEDER + '.omd')
    omd = json.loads(omdPath.read_text())
    bus1 = next(ob for ob in omd['tree'].values() if ob.get('object') == 'bus' and ob.get('name') == 'bus1')
    added = [{'object': 'line', 'name': 'l_1_9001', 'from': 'bus1', 'to': 'bus9001', '!FROCODE': '.1', '!TOCODE': '.1', 'phases': '1', 'length': '800', 'units': 'ft', 'linecode': 'oh_1p_type5'},
        {'object': 'line', 'name': 'l_9001_9002', 'from': 'bus9001', 'to': 'bus9002', '!FROCODE': '.1', '!TOCODE': '.1', 'phases': '1', 'length': '600', 'units': 'ft', 'linecode': 'oh_1p_type5'},
        {'object': 'line', 'name': 'l_1_9101', 'from': 'bus1', 'to': 'bus9101', '!FROCODE': '.2', '!TOCODE': '.2', 'phases': '1', 'length': '500', 'units': 'ft', 'linecode': 'oh_1p_type5'},
        {'object': 'load', 'name': 'load_9002', 'parent': 'bus9002', '!CONNCODE': '.1', 'phases': '1', 'kv': '7.9677', 'kw': '10', 'kvar': '2'},
        {'object': 'load', 'name': 'load_9101', 'parent': 'bus9101', '!CONNCODE': '.2', 'phases': '1', 'kv': '7.9677', 'kw': '8', 'kvar': '2'},
        {'object': 'fuse', 'name': 'f_9101', 'monitoredobj': 'line.l_1_9101', 'monitoredterm': '1', 'fusecurve': 'tlink', 'ratedcurrent': '15'}]
    # The new objects go in before the circuit's makebuslist, and their buses' coordinates after it, with the others.
    items = [ob for _, ob in sorted(omd['tree'].items(), key=lambda item: int(item[0]))]
    at = next(n for n, ob in enumerate(items) if ob.get('object') == '!CMD' and ob.get('name') == 'makebuslist')
    items = items[:at] + added + items[at:] + [{'object': 'bus', 'name': name, 'latitude': bus1['latitude'] + north, 'longitude': bus1['longitude']} for name, north in (('bus9001', 0.0006),
        ('bus9002', 0.0011), ('bus9101', -0.0005))]
    omd['tree'] = {str(n + 1): ob for n, ob in enumerate(items)}
    omdPath.write_text(json.dumps(omd))
    singleData = run(singleLoc, {'defaultModelUpgrades': 'off'})
    assert ('Each feeder is assumed to have a circuit breaker where it leaves the substation. Feeders cb_101, cb_201, cb_301 and l_1_9001 have none in the circuit, so the model adds one '
        'at the head of each and writes them into the upgraded circuit file.') in list(_logged(singleLoc)['warning'])
    assert ('The fuse at l_1_9101, the head of feeder l_1_9101, is that feeder\'s head device, so the model assumes no circuit breaker there. Nothing above the fuse recloses, so every '
        'fault it clears blows it, a temporary one too, and its customers wait for a crew to replace it.') in list(_logged(singleLoc)['warning'])
    singleOutages = {e['outage_id']: e['results']['Existing circuit'] for e in singleData['outages']}
    assert (singleOutages['5']['device'], singleOutages['6']['device'], singleData['settings']['loads']) == ('l_1_9001', 'l_1_9101', 196)
    singleOut = pd.read_csv(pJoin(singleLoc, 'existing_interruptions.csv'), dtype={'outage_id': str}).set_index(['outage_id', 'load'])['duration_seconds']
    assert (singleOut[('5', 'load_9002')], singleOut[('6', 'load_9101')]) == (10800.0, 3600.0) and len(singleOut.loc['5']) == len(singleOut.loc['6']) == 1
    upgradedCircuitLines = Path(singleLoc, model.UPGRADED_CIRCUIT_FILE).read_text().splitlines()
    assert any(line.startswith('new object=relay.or_l_1_9001 ') and 'monitoredobj=line.l_1_9001' in line for line in upgradedCircuitLines) and any(line.startswith('new object=fuse.f_9101 ') for line in upgradedCircuitLines)
    runner = model.PowerFlowExtent(model.Feeder(dssConvert.omdToTree(str(omdPath))), singleLoc)
    runner.run(dssConvert.dssToTree(pJoin(singleLoc, model.UPGRADED_CIRCUIT_FILE)), 'upgraded_circuit_check')
    assert runner.converged
    shutil.rmtree(singleLoc, ignore_errors=True)


def _testCombinedRuns():
    ''' The third set of full model runs, custom user upgrades with the default model upgrades, on rows the tests write themselves until
	Austin's input_customUserUpgrades.csv: the tests' user tie with its remote controls (TEST_REMOTE_TIE) on the default
	input_outages.csv, and the other options on the 13-outage test record with that tie and a second custom user upgrade that changes
	no outage, and two ties with a Budget that fits one, whose trials stand first in the search log. '''
    modelLoc, inputsOf, prepared, run = _runPlace(), _runInputs, _prepared, _run
    record13 = _record(model.TEST_OUTAGES)
    # The defaults with the tests' tie with the remote control of its switch and of cb_202 and cb_203 (TEST_REMOTE_TIE) as the
    # custom user upgrade, and the default model upgrades, with no Budget. The default input_outages.csv, the four-outage example (5 rows, outage 3
    # failing two spans) over the calendar years 2024 and 2025, gets the warning that the record is shorter than 3 years. The
    # run checks tie restorations with power flow and proposes 7 upgrades, the tie as its rows ask and 6 of the search's
    # 8 picks in 8 steps (a recloser swapped in for a switch, and a pair's mix with remote control for its mix by crew), at
    # these costs a year, indices, up-front cost and B/C. Each
    # outage clears at its feeder's assumed breaker. The fuse at l_2021_2022, on a lateral all cable, always blows and blinks
    # nobody, so it pays for outage 2 below it. The recloser picked at l_3030_3035 for outage 1, a tree, stays, since the trim
    # of the backbone of zone l_3030_3035 picked after it prevents only a quarter of the outage. The search buys a new switch
    # at l_2032_2033, a split point of cb_201's zone, together with a tie from bus2034 below it to bus3001, first operated by
    # a crew and then swapped for its mix with the remote control of the tie switch and of the new switch, the user's tie
    # holding cb_202's and cb_203's,
    # which brings the 22 loads below the switch back in the wind, ice and heat outage 3 above it, where the user tie's end at
    # bus2026 is in the faulted section, and then the recloser just downstream of load_2002's tap at l_2002_2003. One
    # generator, at load_2029, is left beside them. The best option left at the end, covered conductor on the backbone of zone
    # l_3030_3035, pays 0.63 of its yearly cost, and the removal pass drops nothing.
    header = ','.join(model.CUSTOM_USER_UPGRADE_COLUMNS) + '\n'
    # The second fault study's warning on the user tie's closed state, with the tie closed and cb_202 open. The 50T at
    # l_2021_2022 sees 3,735 A at the transformer fuses below it, and the breaker at cb_301, set for feeder 3, would trip
    # before the 50T melts at 100 A, twice its link, so it gets a second setting group that waits for it.
    tieStateWarning = ('With the tie from bus2026 to bus3001 closed and cb_202 open, as in the restoration that moves the most load through the tie from the bus3001 side, the breaker '
        'at cb_301 fails on its time margin over 1 device below it, as its phase element trips 115.16 s too soon after the fuse at l_2021_2022 at 100 A, where it should wait 0.35 s. A '
        'second setting group for that state is written below it in upgraded_circuit.dss, disabled, to use while the tie is closed. The fuse at l_2021_2022 fails on its '
        'coordination with the fuses below it, as it coordinates with a 6 A fuse below it only up to 3,200 A, and the largest fault at the fuses below it is 3,735 A. A fuse has one '
        'link for both states, so a sectionalizer in place of the fuse at l_2021_2022 would suit them both. The restorations through the tie keep their credit, since this study checks '
        'the protection and simulates no fault while the tie is closed.')
    defaultLoc = prepared(' with the tests\' tie', {model.DEFAULT_CUSTOM_USER_UPGRADES: header + TEST_REMOTE_TIE})
    defaultOutages = pd.read_csv(pJoin(defaultLoc, model.DEFAULT_OUTAGES))
    assert Path(defaultLoc, model.DEFAULT_OUTAGES).read_bytes() == bundledFile(model.DEFAULT_OUTAGES).read_bytes() and len(defaultOutages) == 5 and defaultOutages['outage_id'].nunique() == 4
    defaultData = run(defaultLoc)
    defaultMethods, defaultLogNotes = _methods(defaultLoc), _notes(defaultLoc)
    assert defaultData['settings']['extentEngine'] == 'zones+powerflow' and any(line.startswith('The circuit as uploaded solves in OpenDSS in 2 iterations') for line in defaultMethods)
    assert not Path(defaultLoc, model.RUNTIME_DIR).exists() and not any(name == model.RUNTIME_DIR or name.startswith('tiecheck') for name in defaultData['fileNames'])
    assert len(defaultData['outages']) == 4 and defaultData['settings']['recordYears'] == 2 and any(line.startswith('Outages: input_outages.csv, 4 outages over 2 years of record (the calendar years 2024 to 2025,') for line in defaultMethods)
    existing, upgraded = defaultData['summary'][0], defaultData['summary'][1]
    assert {key: (existing[key], upgraded[key]) for key in ('customer_cost', 'utility_cost', 'saifi', 'saidi')} == {'customer_cost': (248513.78, 36320.31), 'utility_cost': (3701.38, 3171.75), 'saifi': (0.6881, 0.0709), 'saidi': (215.9195, 24.6931)}
    assert (upgraded['upfront_cost'], upgraded['annual_cost'], upgraded['benefit_cost_ratio']) == (561350.0, 57424.66, 3.695) and defaultData['upgradedSet']['count'] == 7
    assert [(s['added'], s['replaced']) for s in defaultData['greedySteps'] if s['replaced']] == [('Default model upgrade: recloser at l_3030_3035', 'Default model upgrade: switch at l_3030_3035'),
        ('Default model upgrade: switch at l_2032_2033 and tie bus2034 to bus3001 with remote control of the tie switch and the switch at l_2032_2033', 'Default model upgrade: switch at l_2032_2033 and tie bus2034 to bus3001')] and len(defaultData['greedySteps']) == 8
    # The custom user tie went in first, so it is the first upgrade on every outage it changes, and the pie types it by the
    # costs rows that price it, as a generated tie.
    tiedRows = defaultData['avoidedCostTable']['rows']
    assert {r['option'] for r in tiedRows} == {'custom user upgrade 1', 'Default model upgrade: fuse at l_2021_2022', 'Default model upgrade: recloser at l_3030_3035',
        'Default model upgrade: switch at l_2032_2033 and tie bus2034 to bus3001 with remote control of the tie switch and the switch at l_2032_2033', 'Default model upgrade: recloser at l_2002_2003', 'Default model upgrade: vegetation on backbone of zone l_3030_3035', 'Default model upgrade: generator at load_2029'}
    assert all(r['turn'] == 1 for r in tiedRows if r['option'] == 'custom user upgrade 1') and 'Tie + Remote control at a switch' in {s['upgrade'] for s in defaultData['upfrontBreakdown']}
    assert {e['results']['Existing circuit']['device'] for e in defaultData['outages']} == {'cb_201', 'cb_301'}
    assert defaultData['settings']['loadsWithGenerators'] == ['load_2029'] and len(defaultData['generatorLoads']['rows']) == 1
    # The custom user tie's slice is its tie and the remote control of its switch and of cb_202 and cb_203, the up-front costs of
    # its rows of the bill of materials.
    tiedSlice = next(s for s in defaultData['upfrontBreakdown'] if s['upgrade'] == 'Tie + Remote control at a switch')
    assert abs(sum(m['upfront_cost'] for m in defaultData['upgrades'] if m['option'] == 'custom user upgrade 1') - tiedSlice['upfront_cost']) < 0.01
    # The protection rules size and set the proposed devices in the upgraded circuit, the fuse at
    # l_2021_2022 a 50T, the recloser at l_2002_2003 above it at 100 A on ext_inv to wait for it and the one at l_3030_3035,
    # with nothing below it, at twice its peak on d. The recloser at l_2002_2003 leaves the own zone of cb_201 all cable, so
    # that breaker trips once. Its only new fuse blows on its cable lateral, so no fuse falls back.
    defaultNotes = {row['option']: row['notes'] for row in defaultData['upgrades'] if row['upgrade'] in ('fuse', 'recloser')}
    assert defaultNotes == {'Default model upgrade: fuse at l_2021_2022': 'A 50T fuse link (tlink curve) in a 100 A cutout.',
        'Default model upgrade: recloser at l_3030_3035': 'Phase pickup 17.5 A and ground pickup 100 A, tripping 2 times fast on curve a at time dial 1 and 2 times delayed on curve d at time dial 1, reclosing after 2, 2 and 2 s.',
        'Default model upgrade: recloser at l_2002_2003': 'Phase pickup 100 A and ground pickup 100 A, tripping 2 times fast on curve a at time dial 1 and 2 times delayed on curve ext_inv at time dial 2.25, reclosing after 2, 2 and 2 s.'}
    assert any('The breaker the model assumes at cb_201 has phase pickup 105.3 A and ground pickup 100 A, tripping 1 time delayed' in line and 'with no reclose' in line for line in defaultMethods)
    assert not any(w.startswith('Fuse saving, the Fuse Coordination setting') for w in _logged(defaultLoc)['warning'])
    defaultLog = pd.read_csv(pJoin(defaultLoc, model.GREEDY_LOG_FILE), keep_default_na=False)
    assert (defaultLog['verdict'] != 'dropped in the removal pass').all() and not any(note.startswith('After the search, the removal pass dropped') for note in defaultLogNotes['avoidedCosts'])
    lastBest = defaultLog[defaultLog['verdict'] == 'best but below the floor'].iloc[0]
    assert (lastBest['option'], lastBest['replaced'], float(lastBest['marginal_benefit_cost_ratio'])) == ('Default model upgrade: covered on backbone of zone l_3030_3035', '', 0.632)
    # Outage 1, a tree costing $59,660 a year, the 135 loads of feeder 3 out, is credited to the recloser at l_3030_3035 and to
    # the trim, which saves a quarter of what the outage still costs once the recloser is in.
    trimRows = [r for r in tiedRows if r['option'] == 'Default model upgrade: vegetation on backbone of zone l_3030_3035']
    credits = pd.read_csv(pJoin(defaultLoc, model.AVOIDED_COST_FILE), dtype={'outage_id': str}).query('outage_id == "1"').set_index('option')['outage_cost_reduction_per_year']
    assert [(r['outage_id'], round(100 * r['avoided'] / r['outage_cost'])) for r in trimRows] == [('1', 5)] and set(credits.index) == {'Default model upgrade: recloser at l_3030_3035', 'Default model upgrade: vegetation on backbone of zone l_3030_3035'}
    assert abs(credits['Default model upgrade: vegetation on backbone of zone l_3030_3035'] - 0.25 * (59660.32 - credits['Default model upgrade: recloser at l_3030_3035'])) < 0.05
    # The first step tries a recloser at cb_204, the circuit's one switch at a three-phase branch head that holds no breaker,
    # and none at cb_101, cb_201 and cb_301, which hold the breakers the model assumes. It tries the trims of the backbones of
    # the zones of cb_201 and cb_301 beside the trims of those two feeders, which hold the failed spans, and new remote-
    # controlled switches at the split points of the breakers' zones while their feeders have room, l_1006_1008, l_1009_1011
    # and l_1012_1013 on feeder 1, l_2032_2033 on feeder 2, under its cb_202 and cb_203, and l_3080_3082 and l_3082_3107 on
    # feeder 3, under its cb_302. The default record has no wildlife outage, so no animal guard.
    firstDefault = set(defaultLog.loc[defaultLog['step'] == 1, 'option'])
    assert 'Default model upgrade: recloser at cb_204' in firstDefault and not {f'Default model upgrade: {kind} at {head}' for kind in ('recloser', 'switch', 'automation') for head in ('cb_101', 'cb_201', 'cb_301')} & firstDefault
    assert {'Default model upgrade: vegetation on backbone of zone cb_201', 'Default model upgrade: vegetation on backbone of zone cb_301', 'Default model upgrade: vegetation on feeder cb_201', 'Default model upgrade: vegetation on feeder cb_301'} <= firstDefault
    assert {f'Default model upgrade: automation at {s}' for s in ('l_1006_1008', 'l_1009_1011', 'l_1012_1013', 'l_2032_2033', 'l_3080_3082', 'l_3082_3107')} <= firstDefault
    assert not any(o.startswith('Default model upgrade: vegetation on feeder cb_101') or o == 'Default model upgrade: vegetation on the whole circuit' for o in firstDefault)
    assert not any(o.startswith('Default model upgrade: animal guard') for o in defaultLog['option'])
    # The two stages of a restoration where remote-controlled and manual switches mix. On top of the automated tie, a manual
    # switch at l_2013_2019, between the remote-controlled cb_202 and outage 2, would keep the loads above cb_202 out for the
    # crew's 60 minutes in a plan of one stage. In two stages the first still opens cb_202 for them in 2 minutes and the
    # crew's opening of the switch brings back the stretch between the two, so the switch adds a little to the tie.
    switchRow = defaultLog[(defaultLog['step'] == 1) & (defaultLog['option'] == 'Default model upgrade: switch at l_2013_2019')].iloc[0]
    assert 0 < float(switchRow['marginal_avoided_cost']) < 100, switchRow['marginal_avoided_cost']
    defaultWarnings = _logged(defaultLoc)['warning'].tolist()
    assert len(defaultWarnings) == 5 and defaultWarnings[3].startswith('The outage record covers the calendar years 2024 to 2025, fewer than 3 years. Brown calls 3 years')
    assert defaultWarnings[4] == tieStateWarning and defaultData['loggedWarnings'] == 5, defaultWarnings
    assert defaultWarnings[1].startswith('The circuit\'s lines are a median 3.55 times as long as the straight map distance between their ends') and defaultWarnings[0].startswith('Each feeder is assumed to have a circuit breaker where it leaves the substation.')
    assert not {'Default model upgrade: automation at cb_201', 'Default model upgrade: automation at cb_203'} & {s['added'] for s in defaultData['greedySteps']}
    # Every default outage is changed by a circuit upgrade, so the table has no None row and the notes no None note.
    assert defaultData['avoidedCostTable']['none'] is None and not any(note.startswith('The None row lists') for note in defaultLogNotes['avoidedCosts'])
    # The tables under the equipment map. The Existing circuit table lists the 9 switches, the 3 breakers the model assumes and
    # the 143 cable spans in one row, and its note counts the 194 fuses the model assumes on service transformers. The Upgraded
    # circuit table runs by outage, outage 1's recloser and trim, outage 2's tie and fuse, then outage 3's pair of a switch and a
    # tie, generator and recloser, in the order they went in on each. The generator's row lists its three parts by type, and the
    # tests' tie its line and three remote controls. In the Annual cost reduction by upgrade table the generator's Upgrade cell
    # ends with its disconnect, and in the bill of materials its fuel is the gallons it burns a year at the Backup Fuel Price.
    defaultTables = defaultData['equipmentTables']
    assert [r['equipment'] for r in defaultTables['existing']] == ['Switch'] * 9 + ['Breaker (assumed)'] * 3 + ['Underground cable']
    assert (defaultTables['existing'][-1]['location'], len(defaultTables['existing'][-1]['spans'])) == ('143 spans, 8.66 miles', 143) and [r['location'] for r in defaultTables['existing'][9:12]] == ['cb_101', 'cb_201', 'cb_301']
    assert 'There are 194 in this circuit.' in defaultLogNotes['equipmentExisting'][0] and len(defaultLogNotes['equipmentUpgraded']) == 1
    defaultUpgraded = defaultTables['upgraded']
    assert [r['option'] for r in defaultUpgraded] == list(dict.fromkeys(r['option'] for r in tiedRows)) and [r['option'] for r in defaultUpgraded][:4] == ['Default model upgrade: recloser at l_3030_3035',
        'Default model upgrade: vegetation on backbone of zone l_3030_3035', 'custom user upgrade 1', 'Default model upgrade: fuse at l_2021_2022']
    generatorRow = next(r for r in defaultUpgraded if r['option'] == 'Default model upgrade: generator at load_2029')
    tieRow = defaultUpgraded[2]
    assert [(p['upgrade'], p['location']) for p in generatorRow['parts']] == [('Generator', 'load_2029'), ('Islanding switch', 'load_2029'), ('Generator disconnect', 'load_2029')]
    generatorAvoided = next(r for r in tiedRows if r['option'] == 'Default model upgrade: generator at load_2029')
    generatorBom = [m for m in defaultData['upgrades'] if m['option'] == 'Default model upgrade: generator at load_2029']
    assert [p['line'] for p in generatorAvoided['parts']][-1] == 'Generator disconnect' and [(m['upgrade'], m['maintenance_cost_per_year'] + (m['annual_cost'] if m['upgrade'] == 'fuel' else 0)) for m in generatorBom] == [
        ('generator', 200.0), ('islanding_switch', 0.0), ('generator_disconnect', 0.0), ('fuel', 9.19)] and round(sum(m['upfront_cost_per_year'] for m in generatorBom), 2) == 3763.98
    assert [(p['upgrade'], p['location']) for p in tieRow['parts']][:3] == [('Tie (custom user upgrade 1)', 'bus2026 to bus3001'), ('Remote control at a switch', 'the tie\'s switch'),
        ('Remote control at a switch', 'cb_202')] and tieRow['parts'][3]['location'] == 'cb_203'
    assert [l['outage_id'] for l in tieRow['lines']] == ['2', '3', '4'] and tieRow['find'][:5] == ['tie_bus2026_bus3001', 'cb_202', 'cb_203', 'bus2026', 'bus3001']
    assert [(r['outage_id'], round(100 * r['avoided'] / r['outage_cost'])) for r in tiedRows if r['option'] == 'custom user upgrade 1'] == [('2', 91), ('3', 7), ('4', 64)]
    assert defaultUpgraded[1]['parts'][0]['location'] == '6 spans, 1,260 ft' and round(100 * defaultData['avoidedCostTable']['total']['avoided'] / defaultData['avoidedCostTable']['total']['outage_cost']) == 85
    assert [(z['location'], z['status']) for z in defaultData['zoneTables']['upgraded']][4:] == [('l_2002_2003', 'new'), ('l_2021_2022', 'new'), ('l_3030_3035', 'new')] and len(defaultData['zoneTables']['existing']) == 4
    # The restoration times map holds each load's time out in each outage, blank for a load the outage leaves on. In the
    # existing circuit, outage 4 (258 minutes) keeps feeder 2's 44 loads out until the repair, its breaker cb_201 clearing it, and the
    # other 150 stay on. On the upgraded circuit the recloser at l_2002_2003 clears it, the automated tie brings the 37
    # loads below cb_202 back within the Momentary Threshold, and 6 loads wait for the repair. Another outage's failed line has
    # no cell in outage 4's column, and a bus takes the highest of its loads' values.
    column = 'Outage 4 (time out)'
    baseMap, upgradedMap = (pd.read_csv(Path(defaultLoc, name), index_col='name', dtype=str, keep_default_na=False)[column] for name in (model.RESTORATION_EXISTING_FILE, model.RESTORATION_UPGRADED_FILE))
    assert baseMap[baseMap.index.str.startswith('load_') & (baseMap != '')].value_counts().to_dict() == {'Out 4.3 h, until repair': 44} and baseMap['l_2003_2004'] == model.FAILED_COMPONENT
    assert upgradedMap[upgradedMap.index.str.startswith('load_') & (upgradedMap != '')].value_counts().to_dict() == {'5 min or less': 37, 'Out 4.3 h, until repair': 6}
    assert baseMap.reindex(['l_3038_3039', 'l_2024_2025', 'l_2026_2027', 'l_2027_2032'], fill_value='').tolist() == [''] * 4
    # The outage dropdown lists the record's four outages in its order. With the proposed trim outage 1 happens 75% as often, and
    # the methods log's last line on the map says so. The Upgrades lines of outage 2 hold the tests' tie, its name after its
    # type, and the remote control of each switch it has, each at its place.
    upgradedFileMap = pd.read_csv(Path(defaultLoc, model.RESTORATION_UPGRADED_FILE), index_col='name')
    assert list(upgradedFileMap.columns[4:]) == [f'Outage {e} (time out)' for e in '1234'] and defaultLogNotes['restorationMap'][3:] == [
        'On the upgraded circuit outage 1 happens 75% as often as before.']
    tieLines = [line for line in defaultData['maps']['restoration']['outages'][1]['upgrades'] if 'custom user upgrade 1' in line or line.startswith('Remote control')]
    assert tieLines[0] == 'Tie (custom user upgrade 1) at bus2026 to bus3001' and 'Remote control at a switch at cb_202' in tieLines, tieLines
    # The equipment map's Upgraded circuit tab colors the tests' tie and the generated one with their remote control, the new
    # devices, the trim and the generator, and the Existing circuit tabs hide the two new ties and the generator's dot. Each
    # kind has its own row of the legend, and the new switch at l_2032_2033 with its remote control is half yellow and half
    # pink, cb_202 and cb_203, given remote control, all pink.
    equipmentUpgraded = pd.read_csv(Path(defaultLoc, model.EQUIPMENT_NEW_FILE), dtype=str, keep_default_na=False)
    assert list(dict.fromkeys(equipmentUpgraded['label'])) == ['Recloser', 'Fuse', 'Switch', 'Remote control', 'Vegetation trimming', 'Tie', model.GENERATOR_LABEL]
    assert list(dict.fromkeys(equipmentUpgraded['color'])) == [model.rgbaCode(model.EQUIPMENT_COLORS[kind]) for kind in ('recloser', 'fuse', 'switch', 'automation', 'vegetation', 'tie', 'generator')]
    assert (equipmentUpgraded['name'] == 'bus3001').sum() == 4 and sorted(equipmentUpgraded.loc[equipmentUpgraded['name'] == 'l_2032_2033', 'color']) == sorted([model.rgbaCode('#ffff00'), model.rgbaCode('#fc68a2')])
    assert all(equipmentUpgraded.loc[equipmentUpgraded['name'] == name, 'color'].tolist() == [model.rgbaCode('#fc68a2')] for name in ('cb_202', 'cb_203'))
    assert defaultData['maps']['equipment']['tabs'][0]['hide'] == ['tie_bus2026_bus3001', 'tie_bus2034_bus3001', 'or_gen_load_2029']
    # The other options, on the 13-outage test record, are downstream extent, a customer file with classes and costs of its own (a
    # class with both costs on one load, which the run warns about), every cost input, and a second custom user upgrade that
    # changes no outage, a manual tie between the heads of feeders 1 and 3 at a typed $2,000, which is installed anyway and
    # shown at its whole cost with a ratio of 0. Downstream only, the search adds animal guards, generators and the switch at l_2032_2033 with a tie a crew
    # operates and then its mix with the remote control of the tie switch and of the new switch on top of the custom user upgrades,
    # the guard at t_3132 first, since it feeds
    # the clinic at load_3132 with its $25,000 an interruption.
    spareTie = '2,a tie between the heads of feeders 1 and 3,tie,bus1001,bus3001,2000\n'
    altLoc = prepared(' with alternative options', {**record13, 'customers_alt.csv': 'load_name,customer_class,cost_per_interruption,value_of_lost_load,description\nload_3132,health_care,25000,,clinic\n'
        'load_3134,education,,50,school\nload_3135,retail,5000,40,store\nload_1003,,,,\n', model.DEFAULT_CUSTOM_USER_UPGRADES: header + TEST_REMOTE_TIE + spareTie})
    altData = run(altLoc, {'extentMethod': 'downstream', 'customersDataFileName': 'customers_alt.csv', 'momentaryMinutes': '1',
        'materialsOverheadLine': '500', 'outageCreditPerCustomer': '10', 'outageCreditHours': '4'}, cleared=())
    altMethods, altNotes = _methods(altLoc), _notes(altLoc)
    altSteps = [s['added'] for s in altData['greedySteps']]
    pair = ('Default model upgrade: switch at l_2032_2033 and tie bus2034 to bus3001', 'Default model upgrade: switch at l_2032_2033 and tie bus2034 to bus3001 with remote control of the tie switch and the switch at l_2032_2033')
    assert altData['settings']['extentEngine'] == 'downstream+powerflow' and pair[1] in altSteps and altSteps.index(pair[0]) < altSteps.index(pair[1]), altSteps
    assert all(s.startswith(('Default model upgrade: generator at ', 'Default model upgrade: animal guard at ')) for s in altSteps if s not in pair), altSteps
    assert altData['settings']['loadsWithGenerators'] == sorted(s[len('Default model upgrade: generator at '):] for s in altSteps if s.startswith('Default model upgrade: generator at ')), altSteps
    assert altSteps[:2] == [f'Default model upgrade: animal guard at {t}' for t in ('t_3132', 't_3052')], altSteps
    assert altData['settings']['customers'] == 194
    assert any('Classes: 138 residential (138 from phases); 1 health_care (1 from customers_alt.csv); 1 education (1 from customers_alt.csv); 1 retail (1 from customers_alt.csv); '
        '53 other_business (53 from phases)' in line for line in altMethods), altMethods
    assert any('Own costs from customers_alt.csv: 1 loads with both (no damage function), 1 with cost_per_interruption alone and 1 with value_of_lost_load alone' in line for line in altMethods)
    assert any('gives 1 load(s) a customer_class together with both cost_per_interruption and value_of_lost_load' in w and 'load_3135' in w for w in _logged(altLoc)['warning'])
    altClasses = pd.read_csv(pJoin(altLoc, model.CUSTOMER_CLASS_LOG_FILE), keep_default_na=False, dtype=str).set_index('load_name')
    assert tuple(altClasses.loc['load_3132']) == ('health_care', '25000', '', 'Class from input_customers.csv. clinic')
    assert tuple(altClasses.loc['load_3135']) == ('', '5000', '40', 'Class left blank: both costs are given, so no damage function is used. store')
    assert altClasses.loc['load_1003', 'description'].startswith('Class from phases') and len(altClasses) == 194
    assert [row['circuit'] for row in altData['summary']] == ['Existing circuit', 'Upgraded circuit'] and altData['settings']['candidates'] == 2
    # The spare tie changes no outage, so its row comes after every outage's rows, with its whole cost and no outage.
    altTable = altData['avoidedCostTable']
    spareRow = next(r for r in altTable['rows'] if r['option'] == 'custom user upgrade 2')
    assert (spareRow['outage_id'], spareRow['outages'], spareRow['avoided'], spareRow['description']) == ('', 0, None, 'Changes no outage.') and all(not r['outages'] for r in altTable['rows'][altTable['rows'].index(spareRow):])
    assert [m['upfront_cost'] for m in altData['upgrades'] if m['option'] == 'custom user upgrade 2'] == [2000.0] and spareRow['parts'][0]['line'] == 'Tie bus1001 to bus3001 (custom user upgrade 2)'
    assert next(r for r in altData['equipmentTables']['upgraded'] if r['option'] == 'custom user upgrade 2')['placement_rule'] == model.PLACEMENT_RULES['candidateTie']
    assert 'Tie (custom user upgrade 2)' in {s['upgrade'] for s in altData['upfrontBreakdown']}
    assert abs(sum(r['avoided'] or 0 for r in altTable['rows']) + (altTable['none']['avoided'] if altTable['none'] else 0) - (altData['summary'][0]['customer_cost'] - altData['summary'][1]['customer_cost'])) < 0.05
    assert abs(sum(m['upfront_cost_per_year'] + m['maintenance_cost_per_year'] + (m['annual_cost'] if m['upgrade'] == 'fuel' else 0) for m in altData['upgrades']) - altData['summary'][1]['annual_cost']) < 0.05
    assert len(altData['generatorLoads']['rows']) == len(altData['settings']['loadsWithGenerators']) and abs(altTable['total']['upgraded_cost'] - altData['summary'][1]['customer_cost']) < 0.05
    assert altData['summary'][0]['utility_materials'] > 0 and altData['summary'][0]['credit_cost'] > 0 and all(len(altData['mapColumns'][name]) == 4 + len(altData['outages']) for name in (model.RESTORATION_EXISTING_FILE, model.RESTORATION_UPGRADED_FILE))
    # With an Outage Credit the notes on the utility side of the Annual outage costs section's chart have the credits
    # note too, last.
    assert len(altNotes['utilityCosts']) == 3 and altNotes['utilityCosts'][2].startswith('Outage credits: ') and '(this run: $10.00 per customer)' in altNotes['utilityCosts'][2]
    altBase = altData['summary'][0]
    assert abs(altBase['utility_cost'] - altBase['utility_margin'] - altBase['utility_crews'] - altBase['utility_restoration'] - altBase['utility_materials'] - altBase['credit_cost']) < 0.05
    altLog = pd.read_csv(pJoin(altLoc, model.GREEDY_LOG_FILE), keep_default_na=False)
    assert len(altLog) > 0 and list(altLog.columns) == list(model.GreedySearch.LOG_COLUMNS) and set(altLog['origin']) == {'default model upgrade'}
    # The generator-supported loads are the loads the proposed generators serve, each a row with its own costs in the
    # customers file, None where the file gives none, its generator's cost with its islanding switch and disconnect, its size,
    # runtime and fuel from its backup sweep of its one load, and its hours on the upgraded circuit, which together fall below
    # the existing circuit's.
    altGenerators = sorted(m['elements'] for m in altData['upgrades'] if m['upgrade'] == 'generator')
    altLoadRows, altOwn = altData['generatorLoads']['rows'], pd.read_csv(pJoin(altLoc, 'customers_alt.csv')).set_index('load_name')
    assert altGenerators and sorted(r['load'] for r in altLoadRows) == altGenerators and all(r['customer_class'] in model.CUSTOMER_CLASSES + ('',)
        and r['generator_kw'] > 0 and r['runtime_hours'] > 0 and r['fuel_gal'] > 0 for r in altLoadRows), altLoadRows
    assert all((r['cost_per_interruption'], r['value_of_lost_load']) == tuple(None if r['load'] not in altOwn.index or pd.isna(altOwn.at[r['load'], key]) else float(altOwn.at[r['load'], key])
        for key in ('cost_per_interruption', 'value_of_lost_load')) for r in altLoadRows)
    assert all(r['generator_cost'] == round(sum(m['upfront_cost'] for m in altData['upgrades'] if m['elements'] == r['load'] and m['upgrade'] != 'fuel'), 2) for r in altLoadRows)
    altCritical = altData['generatorLoads']['total']
    assert altCritical['generator_cost'] == round(sum(r['generator_cost'] for r in altLoadRows), 2) and altCritical['generator_kw'] == round(sum(r['generator_kw'] for r in altLoadRows), 2)
    assert altData['summary'][0]['customer_hours_of_loads_with_generators'] > altCritical['hours_upgraded'] == altData['summary'][1]['customer_hours_of_loads_with_generators']
    assert any(line.endswith(f'; {len(altGenerators)} load{"" if len(altGenerators) == 1 else "s"} with a generator (the loads the proposed generators serve).') for line in altMethods)
    # A generator option has four rows in the bill of materials, the generator, its islanding switch and disconnect, and its
    # fuel a year (no upfront cost), whose cost adds up to the set's fuel. The generator carries $20 a kW of maintenance a year.
    for name in {m['option'] for m in altData['upgrades'] if m['upgrade'] == 'generator'}:
        parts = [m for m in altData['upgrades'] if m['option'] == name]
        assert [m['upgrade'] for m in parts] == ['generator', 'islanding_switch', 'generator_disconnect', 'fuel'] and all(m['unit'] == 'kW' and m['quantity'] == parts[0]['quantity'] for m in parts[:3]), name
        assert parts[3]['upfront_cost'] == 0 and parts[3]['unit'] == 'gal/yr' and parts[3]['quantity'] > 0 and abs(parts[3]['annual_cost'] - parts[3]['quantity'] * 2.25) < 0.05, parts[3]
        assert parts[0]['maintenance_cost_per_year'] == 20 * parts[0]['quantity'] and parts[1]['maintenance_cost_per_year'] == parts[2]['maintenance_cost_per_year'] == 0, parts
    assert abs(sum(m['annual_cost'] for m in altData['upgrades'] if m['upgrade'] == 'fuel') - altData['summary'][1]['fuel_cost']) < 0.5
    altGeneratorRows = [r for r in altTable['rows'] if r['option'].startswith('Default model upgrade: generator at')]
    assert model.GENERATOR_NOTE in altNotes['avoidedCosts'] and altGeneratorRows and all(r['parts'][-1] == {'line': 'Generator disconnect'} for r in altGeneratorRows)
    survival = pd.read_csv(pJoin(altLoc, model.GENERATOR_SURVIVAL_FILE))
    assert len(survival) == len(altGenerators) * model.SURVIVAL_HORIZON_HOURS and set(survival['load']) == set(altGenerators)
    # Its times are in seconds, each generator's outage lengths by the hour, and its runtime is the one the page shows in hours.
    runtimes = {r['load']: r['runtime_hours'] for r in altData['generatorLoads']['rows']}
    assert not any('hours' in column or 'minutes' in column for column in survival) and all(rows['duration_seconds'].tolist() == [3600 * h for h in range(1, model.SURVIVAL_HORIZON_HOURS + 1)]
        and abs(rows['fuel_seconds_at_average_load'].iloc[0] / 3600 - runtimes[load]) < 0.051 for load, rows in survival.groupby('load'))
    # With a Budget the trials of the custom user upgrades are the search log's first rows, at step 0, and the search's steps
    # keep their numbers (item 195b). The defaults with Tie A, custom user upgrade 1, at $111,750 and Tie B, custom user
    # upgrade 2, at $105,850, each a tie at the default prices, and a Budget of $150,000, which fits either and not both. Tie A
    # pays best in round 1 and goes in, Tie B is tried there and is not the best, and in round 2 Tie B does not fit. The search's rows follow, its accepted rows the picks of
    # greedySteps, and its trials and rounds in the methods leave the rows of step 0 out.
    pickLoc = prepared(' with two ties and a budget', {model.DEFAULT_CUSTOM_USER_UPGRADES: header + '1,Tie A,tie,bus2026,bus3001,\n2,Tie B,tie,bus2017,bus3001,\n'})
    pickData = run(pickLoc, {'budget': '150000'}, cleared=())
    pickLog, pickMethods = pd.read_csv(pJoin(pickLoc, model.GREEDY_LOG_FILE), dtype=str, keep_default_na=False), _methods(pickLoc)
    assert pickLog.iloc[:3][['step', 'option', 'origin', 'upfront_cost', 'marginal_benefit_cost_ratio', 'fits_budget', 'verdict', 'detail']].values.tolist() == [
        ['0', 'custom user upgrade 1', 'custom user upgrade', '111750.0', '5.854', 'yes', 'accepted', 'round 1 of the custom user upgrades'],
        ['0', 'custom user upgrade 2', 'custom user upgrade', '105850.0', '2.351', 'yes', 'tried, not the best', 'round 1 of the custom user upgrades'],
        ['0', 'custom user upgrade 2', 'custom user upgrade', '105850.0', '', 'no', 'skipped: over budget', 'round 2 of the custom user upgrades, $217,600 of up-front cost with it, against a budget of $150,000']]
    searchRows = pickLog.iloc[3:]
    assert '0' not in set(searchRows['step']) and searchRows[searchRows['verdict'] == 'accepted'][['step', 'option']].values.tolist() == [[str(s['step']), s['added']] for s in pickData['greedySteps']]
    assert [s['added'] for s in pickData['greedySteps']] == ['Default model upgrade: fuse at l_2021_2022', 'Default model upgrade: switch at l_3030_3035', 'Default model upgrade: sectionalizer at l_2019_2021']
    assert model.GREEDY_LOG_FILE == 'log_greedy_upgrades_search.csv' and model.GREEDY_LOG_FILE in pickData['fileNames'] and any(' 89 trials in 4 rounds, 3 picks. ' in line for line in pickMethods)
    assert ('With the Budget of $150,000 the custom user upgrades went in the best benefit/cost first, each tried on top of the ones already in, while one still fit, in the order custom user upgrade 1, '
        'and 1 was left out. Their rounds are the rows of step 0 of log_greedy_upgrades_search.csv, each trial with its benefit/cost and whether it went in, and each one that did not '
        'fit.') in pickMethods
    for loc in (defaultLoc, altLoc, pickLoc):
        shutil.rmtree(loc, ignore_errors=True)


def _testWorkingDirectory():
    ''' A run leaves the process in the directory it was in and OpenDSS's data path at the one it had, though OpenDSS moves both
	into the runtime directory, which the run deletes. A data path that is gone before the run is the process's directory
	after it. '''
    loc = _prepared(' for the working directory')
    before = os.getcwd()
    kept, gone = Path(tempfile.mkdtemp(dir=runsDir())), Path(tempfile.mkdtemp(dir=runsDir()))
    try:
        for path, after in ((kept, kept), (gone, runsDir())):
            opendss.dss.Basic.DataPath(str(path))
            os.chdir(runsDir())
            if path == gone:
                gone.rmdir()
            _run(loc, {'defaultModelUpgrades': 'off'}, cleared=())
            assert os.getcwd() == os.path.realpath(runsDir()), os.getcwd()
            assert os.path.realpath(opendss.dss.Basic.DataPath()) == os.path.realpath(after), opendss.dss.Basic.DataPath()
    finally:
        os.chdir(before)
    shutil.rmtree(loc, ignore_errors=True)


def _underFloorNumbers(loc):
    ''' The warnings on custom user upgrades that do not pay in a run's warnings log, in its order, as [(the custom user upgrade's
	name, its description, what it does, the dollars it saves or adds, the dollars it costs)], every one in the form of
	underFloorWarnings with the floor 1. '''
    form = re.compile(r'Custom user upgrade (\d+) \((.*)\) (saves|raises the customers\' cost of outages by) \$([\d,]+) a year and costs \$([\d,]+) a year, under the Benefit/Cost Floor of 1\. '
        r'It is installed because it is in the Custom User Upgrades file\.')
    found = [form.fullmatch(w) for w in _logged(loc)['warning'] if 'It is installed because it is in' in w]
    assert all(found), _logged(loc)['warning'].tolist()
    return [(f'custom user upgrade {m[1]}', m[2], m[3], int(m[4].replace(',', '')), int(m[5].replace(',', ''))) for m in found]


def _testUnderFloorRuns():
    ''' The warning on a custom user upgrade that is installed though it does not pay (underFloorWarnings), in full runs with Default
	Model Upgrades Off, on the 13-outage record without a Budget and with one, and on failure rates. '''
    header = ','.join(model.CUSTOM_USER_UPGRADE_COLUMNS) + '\n'
    # The sectionalizer of 1 opens where the breaker above it would have reclosed, so it raises the cost of outages. The generator of
    # 2 saves little. 3, the trim of the bundled file, pays. 4 and 5 are free, and 4, a fuse above no outage, saves nothing, while
    # 5, trimming where a tree fell, saves something at no cost.
    rows = ('1,,sectionalizer,bus3005,bus3008,1000\n2,"Generator for the home, load 3056",generator,t_bus3056_l,,9000\n3,Trimming on the backbone of feeder 3,vegetation,bus3030,bus3053,\n'
        '4,A fuse from the stock,fuse,bus3076,bus3077,0\n5,Trimming by the line crew,vegetation,bus3030,bus3040,0\n')
    loc = _prepared(' with upgrades that do not pay', {**_record(model.TEST_OUTAGES), model.DEFAULT_CUSTOM_USER_UPGRADES: header + rows})
    settings = {'defaultModelUpgrades': 'off'}
    data = _run(loc, settings)
    under = _underFloorNumbers(loc)
    assert [(name, does) for name, _, does, _, _ in under] == [('custom user upgrade 1', 'raises the customers\' cost of outages by'), ('custom user upgrade 2', 'saves'), ('custom user upgrade 4', 'saves')], under
    # The file's own description stands in the brackets, and the model's for a row without one.
    assert [description for _, description, *_ in under] == ['new sectionalizer at l_3005_3008', 'Generator for the home, load 3056', 'A fuse from the stock'] and under[0][3] > 0 and under[1][4] > 900 and under[2][3:] == (0, 0)
    assert data['upgradedSet']['count'] == 5 and data['loggedWarnings'] == len(_logged(loc))
    # With a Budget the warning's numbers are those of the log's row at which the upgrade went in, in the order they went in, and the
    # one the Budget leaves out has its own warning alone.
    capped = _run(loc, {**settings, 'budget': '20000'}, cleared=('customers',))
    log = pd.read_csv(Path(loc, model.GREEDY_LOG_FILE), dtype=str, keep_default_na=False)
    accepted = log[(log['step'] == '0') & (log['verdict'] == 'accepted')]
    poor = [(row['option'], round(float(row['marginal_avoided_cost'])), round(float(row['marginal_annual_cost']))) for _, row in accepted.iterrows() if row['marginal_benefit_cost_ratio'] != '' and
        float(row['marginal_benefit_cost_ratio']) < 1]
    under = [(name, saved if does == 'saves' else -saved, cost) for name, _, does, saved, cost in _underFloorNumbers(loc)]
    assert under == poor and {name for name, *_ in under} == {f'custom user upgrade {n}' for n in (1, 2, 4)} and capped['upgradedSet']['count'] == 5, (under, poor)
    tight = _run(loc, {**settings, 'budget': '8000'}, cleared=('customers',))
    left = [w for w in _logged(loc)['warning'] if w.startswith('The Budget of $8,000 leaves out')]
    assert len(left) == 1 and 'custom user upgrade 2 ($9,000)' in left[0] and 'custom user upgrade 2' not in {name for name, *_ in _underFloorNumbers(loc)} and tight['upgradedSet']['count'] < 5
    # The warning names the run's own Benefit/Cost Floor, which the generator reaches here.
    low = _run(loc, {**settings, 'benefitCostFloor': '0.001'}, cleared=('customers',))
    said = [w for w in _logged(loc)['warning'] if 'It is installed because it is in' in w]
    assert low['settings']['benefitCostFloor'] == 0.001
    assert [w.split(' (')[0] for w in said] == ['Custom user upgrade 1', 'Custom user upgrade 4'] and all('under the Benefit/Cost Floor of 0.001. It is' in w for w in said), said
    # On failure rates the rule is the same. The trim saves too little there, and the free fuse saves something.
    ratesLoc = _prepared(' with upgrades that do not pay on failure rates', {model.DEFAULT_CUSTOM_USER_UPGRADES: header + rows})
    rates = _run(ratesLoc, {**settings, 'outageSource': 'rates'}, cleared=('customers',))
    assert [(name, does) for name, _, does, _, _ in _underFloorNumbers(ratesLoc)] == [('custom user upgrade 1', 'raises the customers\' cost of outages by'), ('custom user upgrade 2', 'saves'),
        ('custom user upgrade 3', 'saves')] and rates['settings']['outageSource'] == 'rates', _underFloorNumbers(ratesLoc)
    for name in (loc, ratesLoc):
        shutil.rmtree(name, ignore_errors=True)


def _testNoUpgradesError():
    ''' The fourth set, a run with no custom user upgrade and Default Model Upgrades Off stops with an error before anything is
	simulated, since there is nothing to evaluate. '''
    modelLoc, inputsOf, prepared, run = _runPlace(), _runInputs, _prepared, _run
    # With Default Model Upgrades Off and no custom user upgrade there is nothing to evaluate, so the run stops before it starts.
    emptyLoc = prepared(' with nothing to evaluate', {model.DEFAULT_CUSTOM_USER_UPGRADES: ','.join(model.CUSTOM_USER_UPGRADE_COLUMNS) + '\n'})
    _raises('Default Model Upgrades is Off and the custom user upgrades file lists no upgrade, so there is nothing to evaluate.', model.work, emptyLoc, {**model.defaultInputs(), 'defaultModelUpgrades': 'off'})
    shutil.rmtree(emptyLoc, ignore_errors=True)


def _testRemovedFiles():
    ''' The fifth set of full model runs, the files a user clears in the form (the file chooser's Clear, after which omf's
	runModel takes the file out of the model's directory before the run starts). A run with the Customer File cleared
	equals one with a customers file of its header row alone to the cent, and a run with the Custom User Upgrades file
	cleared equals one with that file's header row alone, their texts saying the run has no such file. A cleared file is no
	file to the model and a file not cleared stays, the model deleting no file and the bundled files untouched, and a
	cleared required file stops the run with an error that names it. '''
    prepared, run = _prepared, _run
    upgradesHeader, customersHeader = ','.join(model.CUSTOM_USER_UPGRADE_COLUMNS) + '\n', ','.join(model.CUSTOMER_COLUMNS + model.CUSTOMER_OPTIONAL) + '\n'
    bundled = bundledFile(model.DEFAULT_CUSTOMERS).read_bytes()
    resultFiles = lambda loc: sorted(name for name in os.listdir(loc) if name.endswith('.csv') or name == model.UPGRADED_CIRCUIT_FILE)
    def same(first, second, firstLoc, secondLoc, texts):
        ''' Two runs' outputs are equal but for omf's list of the folder, and their results files are equal byte for byte
		but for the input files and the two logs that hold texts (texts). '''
        drop = lambda data: {k: v for k, v in data.items() if k != 'fileNames'}
        assert drop(first) == drop(second), [k for k in drop(first) if first[k] != second.get(k)]
        inputs = {model.DEFAULT_OUTAGES, model.DEFAULT_RATES, model.DEFAULT_CUSTOMERS, model.DEFAULT_CUSTOM_USER_UPGRADES, model.DEFAULT_COSTS}
        names = [name for name in resultFiles(firstLoc) if name not in inputs | set(texts)]
        assert [name for name in resultFiles(secondLoc) if name not in inputs | set(texts)] == names and len(names) >= 10, names
        assert all(Path(firstLoc, name).read_bytes() == Path(secondLoc, name).read_bytes() for name in names), [name for name in names if Path(firstLoc, name).read_bytes() != Path(secondLoc, name).read_bytes()]
    # The tests' tie with Default Model Upgrades Off, once with a customers file of its header row alone and once with the
    # Customer File cleared. Every number and every results file is the same, the class log included. The methods log's
    # customers line and the warning on the loads with no kW say that the run has no customer file, and nothing else differs.
    headerLoc = prepared(' with a customers file of its header row', {model.DEFAULT_CUSTOMERS: customersHeader, model.DEFAULT_CUSTOM_USER_UPGRADES: upgradesHeader + TEST_REMOTE_TIE})
    headerData = run(headerLoc, {'defaultModelUpgrades': 'off'}, cleared=())
    removedLoc = prepared(' with the Customer File cleared', {model.DEFAULT_CUSTOM_USER_UPGRADES: upgradesHeader + TEST_REMOTE_TIE})
    assert Path(removedLoc, model.DEFAULT_CUSTOMERS).read_bytes() == bundled
    removedData = run(removedLoc, {'defaultModelUpgrades': 'off'})
    same(headerData, removedData, headerLoc, removedLoc, (model.METHODS_LOG_FILE, model.WARNINGS_LOG_FILE))
    headerMethods, removedMethods = _methods(headerLoc), _methods(removedLoc)
    changedLines = [(a, b) for a, b in zip(headerMethods, removedMethods) if a != b]
    assert len(headerMethods) == len(removedMethods) and len(changedLines) == 1 and changedLines[0][0].startswith('Customers: one customer per load (194)'), changedLines
    assert ('a one- or two-phase load residential unless input_customers.csv gives a class; written to log_customer_classes_assigned_by_model.csv. Own costs from input_customers.csv: 0 loads with both '
        '(no damage function), 0 with cost_per_interruption alone and 0 with value_of_lost_load alone (the damage function prices the other part); 0 loads with a generator') in changedLines[0][0]
    assert ('a one- or two-phase load residential, since the run has no customer file, which also leaves every load without costs of its own. The classes are written to '
        'log_customer_classes_assigned_by_model.csv; 0 loads with a generator (the loads the proposed generators serve).') in changedLines[0][1], changedLines[0][1]
    zeroKw = '2 load(s) have an average kW of 0 and no cost_per_interruption in input_customers.csv, so their interruptions are priced at $0 and no generator option is made for them: load_2028, load_3139.'
    assert _logged(headerLoc)['warning'].tolist() == [zeroKw if w == zeroKw.replace(' in input_customers.csv', '') else w for w in _logged(removedLoc)['warning']]
    assert zeroKw in _logged(headerLoc)['warning'].tolist() and zeroKw.replace(' in input_customers.csv', '') in _logged(removedLoc)['warning'].tolist()
    # The cleared file was out of the model's directory when the run started, and out of omf's list of the run's files,
    # while the files not cleared stay and the bundled one keeps its row. The stored name stays and the name box is empty,
    # as the page posts a cleared file.
    assert not Path(removedLoc, model.DEFAULT_CUSTOMERS).exists() and model.DEFAULT_CUSTOMERS not in removedData['fileNames'] and model.DEFAULT_CUSTOMERS in headerData['fileNames']
    assert all(Path(removedLoc, name).is_file() for name in (model.DEFAULT_OUTAGES, model.DEFAULT_RATES, model.DEFAULT_CUSTOM_USER_UPGRADES, model.DEFAULT_COSTS)) and bundledFile(model.DEFAULT_CUSTOMERS).read_bytes() == bundled
    assert _runInputs(removedLoc)['customersDataFileName'] == model.DEFAULT_CUSTOMERS and _runInputs(removedLoc)['customersFileName'] == ''
    # The model deletes no file. A blank stored name is no file whatever the directory holds, and a stored name the dict
    # leaves out takes the bundled default's.
    Path(removedLoc, model.DEFAULT_CUSTOMERS).write_bytes(bundled)
    assert model.readInputs({**_runInputs(removedLoc), 'customersDataFileName': ''}, removedLoc)['customersDataFileName'] is None and model.readInputs({}, removedLoc)['customersDataFileName'] == model.DEFAULT_CUSTOMERS
    assert Path(removedLoc, model.DEFAULT_OUTAGES).is_file() and Path(removedLoc, model.DEFAULT_CUSTOMERS).is_file() and Path(removedLoc, model.DEFAULT_COSTS).is_file()
    # A required file cleared stops the run with an error that names it, the Outages File here, its file out of the directory
    # as omf's runModel leaves it, its stored name kept and its name box empty. The run stops right after it makes its
    # runtime directory, which it keeps with nothing in it, and it deletes no file. A cleared Failure Rates File is no error
    # while the outage record is selected.
    Path(removedLoc, model.DEFAULT_OUTAGES).unlink()
    _raises('"Outages File" needs a file. Choose a file for it.', model.work, removedLoc, {**_runInputs(removedLoc), 'outagesFileName': ''})
    assert not Path(removedLoc, model.DEFAULT_OUTAGES).exists() and os.listdir(Path(removedLoc, model.RUNTIME_DIR)) == [] and Path(removedLoc, model.DEFAULT_CUSTOMERS).is_file()
    # A GridLAB-D circuit's run with the Custom User Upgrades file cleared equals the run with its header row alone, its warning
    # saying that the run has no such file. With Default Model Upgrades Off the run stops with the error of a file that lists
    # no upgrade.
    gldOutages = {model.DEFAULT_OUTAGES: ','.join(model.OUTAGE_COLUMNS) + '\ntree1,vegetation,2024-05-01 10:00,2024-05-01 13:00,17106,overhead_line\n'}
    gldHeaderLoc = prepared(' on a GridLAB-D circuit with the header row', {**gldOutages, model.DEFAULT_CUSTOM_USER_UPGRADES: upgradesHeader}, 'Olin Barre Fault')
    gldHeader = run(gldHeaderLoc, {'feederName1': 'Olin Barre Fault'})
    gldRemovedLoc = prepared(' on a GridLAB-D circuit with the upgrades cleared', gldOutages, 'Olin Barre Fault')
    gldRemoved = run(gldRemovedLoc, {'feederName1': 'Olin Barre Fault'}, cleared=('customers', 'customUserUpgrades'))
    same(gldHeader, gldRemoved, gldHeaderLoc, gldRemovedLoc, (model.WARNINGS_LOG_FILE,))
    assert _methods(gldHeaderLoc) == _methods(gldRemovedLoc) and not Path(gldRemovedLoc, model.DEFAULT_CUSTOM_USER_UPGRADES).exists()
    upgradesWarning = ', so no custom user upgrade is installed, and the circuit upgrades are the default model upgrades the search picks.'
    assert _logged(gldHeaderLoc)['warning'].tolist() == [('The custom user upgrades file input_customUserUpgrades.csv has its columns and no rows' + upgradesWarning) if w == 'The run has no custom user upgrades file'
        + upgradesWarning else w for w in _logged(gldRemovedLoc)['warning']] and ('The run has no custom user upgrades file' + upgradesWarning) in _logged(gldRemovedLoc)['warning'].tolist()
    _raises('Default Model Upgrades is Off and the custom user upgrades file lists no upgrade, so there is nothing to evaluate. Turn Default Model Upgrades On or add a custom user upgrade '
        'to the file.', model.work, gldRemovedLoc, {**_runInputs(gldRemovedLoc), 'defaultModelUpgrades': 'off'})
    for loc in (headerLoc, removedLoc, gldHeaderLoc, gldRemovedLoc):
        shutil.rmtree(loc, ignore_errors=True)


ISLANDS_HEADER = 'island_name,boundary_component_name,load_name\n'
SMALL_ISLANDS = ISLANDS_HEADER + 'MG,sw_mg,load_crit\nmg,sw_mg,load_soft\nDeep,sw_deep,load_deep\n'


def _islandHours(names, default=2.0, changes=None):
    ''' The text of an island hours file for islands of these names, every hour default but for changes ({(island, a time as
	"2023-03-05 10:00" on a year of 365 days): hours}). '''
    rows = [[default] * len(names) for _ in range(8760)]
    for (name, time), hours in (changes or {}).items():
        when = pd.Timestamp(time)
        rows[(when.dayofyear - 1) * 24 + when.hour][names.index(name)] = hours
    return ','.join(names) + '\n' + ''.join(','.join(f'{h:g}' for h in row) + '\n' for row in rows)


def _islands(feeder, workDir, text=SMALL_ISLANDS, hours=None, critical='', shedding=False, warnings=None):
    ''' The islands of these texts of the islands file, the hours file and the critical loads (names separated by spaces). '''
    loads = model.readCriticalLoads(_written(workDir / 'criticalLoads.csv', 'load_name\n' + ''.join(name + '\n' for name in critical.split())), feeder)
    return model.readIslands(_written(workDir / 'islands.csv', text), _written(workDir / 'islandHours.csv', hours or _islandHours(['MG', 'Deep'])), feeder, loads, shedding, warnings)


def _testIslandFiles(workDir):
    ''' The islands, island hours and critical loads files, what each gives and every error and warning. '''
    feeder = model.Feeder(copy.deepcopy(SMALL_TREE), [])
    read = lambda text=SMALL_ISLANDS, **kwargs: _islands(feeder, workDir, text, **kwargs)
    # Names in any letter case are one island, a load may carry its class, and an island inside another is cut out of it, so
    # the outer one holds neither the inner boundary nor what lies behind it. No boundary is inside an island.
    outer, inner = read()
    assert [o.name for o in (outer, inner)] == ['island MG', 'island Deep'] and outer.origin == 'island' and outer.upfront() == 0 and outer.annualCost(0.07) == 0
    mg, deep = outer.upgrades[0], inner.upgrades[0]
    assert (mg.component, mg.loads, mg.served) == ('line.sw_mg', ['load_crit', 'load_soft'], ['load_crit', 'load_soft']) and mg.system.inside == {'line.l_in'} and deep.system.inside == set()
    assert mg.row(0.07)['upfront_cost'] == mg.row(0.07)['annual_cost'] == 0 and mg.row(0.07)['life_years'] is None
    alone = read(ISLANDS_HEADER + 'MG,line.SW_MG,load.load_crit\nMG,sw_mg,load_soft\nMG,sw_mg,load_deep\n', hours=_islandHours(['MG']))[0].upgrades[0]
    assert alone.system.inside == {'line.l_in', 'line.sw_deep'}
    # With shedding an island carries its critical loads alone, and one without any carries nothing, with a warning. A load
    # behind a boundary that the file leaves out gets a warning.
    warnings = []
    shed = read(critical='load_crit load_out', shedding=True, warnings=warnings)
    assert [o.upgrades[0].served for o in shed] == [['load_crit'], []] and [o.upgrades[0].loads for o in shed] == [['load_crit', 'load_soft'], ['load_deep']]
    assert warnings == ['Island Load Shedding is On and island Deep has no critical load, so it carries nothing.'], warnings
    warnings = []
    read(ISLANDS_HEADER + 'MG,sw_mg,load_crit\n', hours=_islandHours(['MG']), warnings=warnings)
    assert warnings == ['2 load(s) on the load side of sw_mg, the boundary of island MG, are not in islands.csv (load_deep, load_soft), so the island does not carry them.'], warnings
    # Every error of the islands file names its line.
    for text, words in (
            ('MG,sw_none,load_crit', 'line 2: the circuit has no element named "sw_none".'),
            ('MG,sw_mg,load_none', 'line 2: the circuit has no load named "load_none".'),
            ('MG,sw_mg,', 'line 2: load_name is required.'),
            (',sw_mg,load_crit', 'line 2: island_name is required.'),
            ('MG,sw_mg,load_out', 'line 2: load load_out is not on the load side of sw_mg, the boundary of island MG.'),
            ('MG,sw_mg,load_crit\nMG,l_in,load_soft', 'line 3: island MG has the boundary l_in here and sw_mg on line 2; the rows of one island share its boundary.'),
            ('MG,sw_mg,load_crit\nB,sw_mg,load_soft', 'line 3: sw_mg is already the boundary of island MG (line 2).'),
            ('MG,sw_mg,load_crit\nDeep,sw_deep,load_crit', 'line 3: load load_crit is already in island MG (line 2).'),
            ('MG,sw_mg,load_deep\nDeep,sw_deep,load_soft', 'line 2: load load_deep is behind sw_deep, the boundary of island Deep inside island MG, so it can only be in island Deep.'),
            ('', 'Islands file islands.csv lists no island. Add a row for each load of an island or clear the file.')):
        _raises(words, read, ISLANDS_HEADER + text + '\n')
    _raises('must have exactly the columns island_name, boundary_component_name, load_name.', read, 'island_name,load_name\nMG,load_crit\n')
    # A second line beside the boundary keeps the island connected, and an open one carries no power.
    beside = model.Feeder(copy.deepcopy(SMALL_TREE) + [{**SMALL_TREE[3], 'object': 'line.sw_beside'}], [])
    _raises('sw_beside joins the same buses as sw_mg, so opening sw_mg does not cut the island off.', _islands, beside, workDir)
    openTree = copy.deepcopy(SMALL_TREE) + [{**SMALL_TREE[3], 'object': 'line.sw_open', 'bus1': 'src', 'bus2': 'b4', 'enabled': 'false'}]
    _raises('sw_open carries no power in the circuit as uploaded, so it cannot be the boundary of an island.', _islands, model.Feeder(openTree, []), workDir, ISLANDS_HEADER + 'MG,sw_open,load_deep\n')
    # The hours file has a column per island, 8,760 rows and hours from 0 to 8,760, and neither file stands without the other.
    _raises('Island hours file islandHours.csv must have exactly the columns mg, deep. Missing: deep.', read, hours=_islandHours(['MG']))
    _raises('Not read by the model: other.', read, hours=_islandHours(['MG', 'Deep', 'Other']))
    _raises('must have 8,760 rows after its header, one for each hour of a 365-day year; it has 8,759.', read, hours=_islandHours(['MG', 'Deep']).rsplit('\n', 2)[0] + '\n')
    _raises('line 2, Deep must be a number from 0 to 8760; got "8761".', read, hours=_islandHours(['MG', 'Deep'], changes={('Deep', '2023-01-01 00:00'): 8761}))
    _raises('line 2, MG must be a number from 0 to 8760; got "-1".', read, hours=_islandHours(['MG', 'Deep'], changes={('MG', '2023-01-01 00:00'): -1}))
    _raises('and no island hours file, so the model cannot tell how long an island carries its loads.', model.readIslands, workDir / 'islands.csv', None, feeder)
    _raises('and no islands file, so its hours belong to no island.', model.readIslands, None, workDir / 'islandHours.csv', feeder)
    assert model.readIslands(None, None, feeder) == [] and model.readCriticalLoads(None, feeder) == set()
    _raises('line 3: load LOAD_CRIT is listed again (first on line 2).', read, critical='load_crit LOAD_CRIT')
    _raises('the circuit has no load named "load_none".', read, critical='load_none')
    # The hours of a start go by month, day and hour on a 365-day year, February 29 taking February 28's.
    hourOf = model.IslandSystem.hourOf
    assert [hourOf(pd.Timestamp(t)) for t in ('2023-01-01 00:59', '2024-02-28 08:15', '2024-02-29 08:15', '2024-03-01 08:15', '2023-03-01 08:15', '2024-12-31 23:00')] == [0, 1400, 1400, 1424, 1424, 8759]


def _islandEvaluator(outages, workDir, touching=True, **kwargs):
    ''' An evaluator of the small circuit whose outages put out the loads below the failed element until the repair, with the
	Momentary Threshold of 200 seconds, and its Result with the islands of _islands(kwargs). outages are [(id, element,
	start or None, minutes)]. '''
    feeder = model.Feeder(copy.deepcopy(SMALL_TREE), [])
    customers = model.Customers(feeder, None)
    p = model.readInputs({**model.defaultInputs(), 'momentaryMinutes': str(200 / 60)})
    made = [model.Outage(i, element, minutes, 'equipment', 0.5, 'history' if start else 'rates', start=pd.Timestamp(start) if start else None) for i, element, start, minutes in outages]
    evaluator = model.Evaluator(feeder, customers, model.OutageSet(made, touching=touching), DownstreamExtent(feeder, momentaryMinutes=p['momentaryMinutes']), model.buildCosts(p, customers, feeder),
        settings={'momentaryMinutes': p['momentaryMinutes']})
    islands = _islands(feeder, workDir, **kwargs)
    return evaluator, evaluator.evaluate(model.UpgradeSet('Upgraded circuit', [m for option in islands for m in option.upgrades]), details=True), islands


def _stretchesOf(result, load):
    ''' A load's stretches in a Result, [(outage id, minutes from the first outage's start, minutes, kind)] rounded to a hundredth. '''
    rows = [(t0 + pd.Timedelta(minutes=start), i, end - start, kind) for outcome in result.groups for i, name, t0, start, end, kind, _ in outcome.stretches if name == load]
    first = min(e[2] for outcome in result.groups for e in outcome.stretches)
    return [(i, round((start - first).total_seconds() / 60, 2), round(minutes, 2), kind) for start, i, minutes, kind in sorted(rows)]


def _testIslands(workDir):
    ''' What an island does in an outage, against stretches worked out by hand on the small circuit. '''
    run = lambda outages, **kwargs: _islandEvaluator(outages, workDir, **kwargs)[1]
    main, mid = 'line.l_main', 'line.l_in'
    # A five-hour outage above the island, two hours of cover. The carried loads are out for the 10-second takeover, carried
    # until two hours after the start and then out until the repair, and the load outside is out whole.
    day = '2023-03-05 10:30'
    result = run([('1', main, day, 300)])
    ridden = [('1', 0.0, 0.17, 'takeover'), ('1', 0.17, 119.83, 'fed'), ('1', 120.0, 180.0, 'ranOut')]
    assert _stretchesOf(result, 'load_crit') == _stretchesOf(result, 'load_soft') == _stretchesOf(result, 'load_deep') == ridden, _stretchesOf(result, 'load_crit')
    assert _stretchesOf(result, 'load_out') == [('1', 0.0, 300.0, 'out')]
    assert result.totals['upfront_cost'] == result.totals['annual_cost'] == result.totals['fuel_cost'] == 0
    # Four sustained and three momentary interruptions half a time a year over four customers.
    assert abs(result.totals['saifi'] - 0.5) < 1e-12 and abs(result.totals['maifi'] - 0.5 * 3 / 4) < 1e-12 and abs(result.totals['saidi'] - 0.5 * (300 + 3 * 180) / 4) < 1e-9
    # With shedding the critical load alone is carried, and the shed one is out exactly as without the island.
    shed = run([('1', main, day, 300)], critical='load_crit', shedding=True)
    assert _stretchesOf(shed, 'load_crit') == ridden and _stretchesOf(shed, 'load_soft') == _stretchesOf(shed, 'load_deep') == [('1', 0.0, 300.0, 'out')]
    # The hours are those of the hour the outage starts in, February 29 as February 28 and March 1 of a leap year as its own.
    hours = _islandHours(['MG', 'Deep'], changes={('MG', '2023-02-28 08:00'): 3, ('MG', '2023-03-01 08:00'): 1})
    fed = lambda start: [m for _, _, m, kind in _stretchesOf(run([('1', main, start, 600)], hours=hours), 'load_crit') if kind == 'fed']
    assert (fed('2024-02-29 08:15'), fed('2024-02-28 08:59'), fed('2024-03-01 08:00'), fed('2024-03-01 09:00')) == ([179.83], [179.83], [59.83], [119.83])
    # Hours that reach the end leave the takeover alone, and no hours leave the load out whole.
    assert _stretchesOf(run([('1', main, day, 120)]), 'load_crit') == [('1', 0.0, 0.17, 'takeover'), ('1', 0.17, 119.83, 'fed')]
    assert _stretchesOf(run([('1', main, day, 120)], hours=_islandHours(['MG', 'Deep'], 0)), 'load_crit') == [('1', 0.0, 120.0, 'ranOut')]
    # An interruption of the Momentary Threshold's 200 seconds is momentary, and the island does not act.
    assert _stretchesOf(run([('1', main, day, 200 / 60)]), 'load_crit') == [('1', 0.0, 3.33, 'out')] and len(_stretchesOf(run([('1', main, day, 201 / 60)]), 'load_crit')) == 2
    # A fault inside the island gets no cover, though the island inside it still covers its own load, and a fault of the
    # boundary itself gets cover.
    inside = run([('1', mid, day, 60)])
    assert _stretchesOf(inside, 'load_soft') == [('1', 0.0, 60.0, 'out')] and _stretchesOf(inside, 'load_crit') == [] and [k for *_, k in _stretchesOf(inside, 'load_deep')] == ['takeover', 'fed']
    assert [k for *_, k in _stretchesOf(run([('1', 'line.sw_mg', day, 60)]), 'load_soft')] == ['takeover', 'fed']
    # A load that fails itself gets none, and the island still carries the others.
    both = run([('1', ['load_soft', main], day, 60)])
    assert _stretchesOf(both, 'load_soft') == [('1', 0.0, 60.0, 'out')] and [k for *_, k in _stretchesOf(both, 'load_crit')] == ['takeover', 'fed']
    # Outages that overlap share the first one's hours. The second starts 200 minutes in, when the two hours are over, though
    # its own hour has nine.
    nine = _islandHours(['MG', 'Deep'], changes={('MG', '2023-03-05 12:00'): 9, ('MG', '2023-03-05 13:00'): 9})
    overlap = run([('1', main, day, 300), ('2', 'line.sw_mg', '2023-03-05 13:50', 300)], hours=nine)
    assert _stretchesOf(overlap, 'load_crit') == ridden[:2] + [('1', 120.0, 380.0, 'ranOut')], _stretchesOf(overlap, 'load_crit')
    # Outages that touch share them too, 20 minutes left for the second, and their interruptions count apart. A minute between
    # them starts the second one's own nine hours.
    touch = run([('1', main, day, 100), ('2', main, '2023-03-05 12:10', 150)], hours=nine)
    assert _stretchesOf(touch, 'load_crit') == [('1', 0.0, 0.17, 'takeover'), ('1', 0.17, 99.83, 'fed'), ('2', 100.0, 0.17, 'takeover'), ('2', 100.17, 19.83, 'fed'), ('2', 120.0, 130.0, 'ranOut')]
    assert _stretchesOf(touch, 'load_out') == [('1', 0.0, 100.0, 'out'), ('2', 100.0, 150.0, 'out')]
    gap = run([('1', main, day, 100), ('2', main, '2023-03-05 12:11', 150)], hours=nine)
    assert _stretchesOf(gap, 'load_crit')[2:] == [('2', 101.0, 0.17, 'takeover'), ('2', 101.17, 149.83, 'fed')]
    # An outage inside the island neither starts nor joins a backup window, so the two outside it that it bridges have a window
    # each. The load is out while it lasts, credited to it, and comes back a takeover after it.
    bridged = run([('1', main, day, 100), ('2', mid, '2023-03-05 12:00', 60), ('3', main, '2023-03-05 12:20', 200)], hours=nine)
    assert _stretchesOf(bridged, 'load_soft') == [('1', 0.0, 0.17, 'takeover'), ('1', 0.17, 89.83, 'fed'), ('2', 90.0, 60.17, 'out'), ('2', 150.17, 159.83, 'fed')], _stretchesOf(bridged, 'load_soft')
    # The hours run on through an outage inside the island. One that ends within the two hours leaves the rest of them, and one that
    # ends just as they do leaves none, so the interruption goes on as one.
    during = run([('1', main, day, 300), ('2', mid, '2023-03-05 11:00', 30)])
    assert _stretchesOf(during, 'load_soft') == [('1', 0.0, 0.17, 'takeover'), ('1', 0.17, 29.83, 'fed'), ('2', 30.0, 30.17, 'out'), ('2', 60.17, 59.83, 'fed'), ('1', 120.0, 180.0, 'ranOut')], _stretchesOf(during, 'load_soft')
    until = run([('1', main, day, 300), ('2', mid, '2023-03-05 11:30', 60)])
    assert _stretchesOf(until, 'load_soft') == [('1', 0.0, 0.17, 'takeover'), ('1', 0.17, 59.83, 'fed'), ('2', 60.0, 240.0, 'out')], _stretchesOf(until, 'load_soft')
    # A load that two overlapping outages put out has one interruption, in the first of them, and one for each of two that touch.
    def existing(outages):
        evaluator = _islandEvaluator(outages, workDir)[0]
        return _stretchesOf(evaluator.details(evaluator.existingResult()), 'load_soft')
    assert existing([('1', main, day, 60), ('2', main, '2023-03-05 11:00', 60)]) == [('1', 0.0, 90.0, 'out')] and existing([('1', main, day, 60), ('2', main, '2023-03-05 11:30', 60)]) == [('1', 0.0, 60.0, 'out'), ('2', 60.0, 60.0, 'out')]
    # A load with a generator of its own too is carried by either, here by the generator once the island's hours are over, and
    # through a fault inside the island.
    evaluator, _, islands = _islandEvaluator([('1', main, day, 300), ('2', mid, '2023-04-05 10:30', 60)], workDir)
    generator = model.BackupDER('gen', 'generator', 'load_soft', 100.0, 0.0, 20.0, 0.0, evaluator.feeder, kw=20, fuelGal=500)
    paired = evaluator.evaluate(model.UpgradeSet('Upgraded circuit', [m for option in islands for m in option.upgrades] + [generator]), details=True)
    assert [(i, m, k) for i, _, m, k in _stretchesOf(paired, 'load_soft')] == [('1', 0.17, 'takeover'), ('1', 299.83, 'fed'), ('2', 0.17, 'takeover'), ('2', 59.83, 'fed')]
    assert _stretchesOf(paired, 'load_crit') == ridden and paired.totals['fuel_gallons'] > 0
    # The existing circuit is the same with outages that touch in one group and apart.
    outages = [('1', main, day, 100), ('2', main, '2023-03-05 12:10', 150), ('3', mid, '2023-03-05 13:00', 500)]
    grouped, apart = (_islandEvaluator(outages, workDir, touching=touching)[0] for touching in (True, False))
    assert [len(e.groups) for e in (grouped, apart)] == [1, 2] and grouped.outages.overlaps == apart.groups
    assert all(abs(grouped.existingResult().totals[key] - value) < 1e-9 for key, value in apart.existingResult().totals.items() if value is not None)
    assert grouped.groupNotes == apart.groupNotes and len(grouped.groupNotes) == 1
    # An outage without a start tries 24 start hours over the year, half of them one hour of cover and half ten here, so a
    # two-hour outage leaves an hour of it half the time.
    rows = [[1 if k // 365 % 2 else 10] * 2 for k in range(8760)]
    rates = run([('1', main, None, 120)], hours='MG,Deep\n' + ''.join(f'{a},{b}\n' for a, b in rows))
    crit = rates.interruptions[rates.interruptions['load'] == 'load_crit']
    alone = _islandEvaluator([('1', main, None, 120)], workDir)[0]
    outside = [result.interruptions[result.interruptions['load'] == 'load_out'].reset_index(drop=True) for result in (rates, alone.details(alone.existingResult()))]
    assert outside[0].groupby('minutes')['outages_per_year'].sum().to_dict() == outside[1].groupby('minutes')['outages_per_year'].sum().to_dict() == {120.0: 0.5}
    assert abs(crit.loc[crit['minutes'] > 1, 'outages_per_year'].sum() - 0.25) < 1e-12 and set(crit['minutes'].round(2)) == {0.17, 60.0} and not any(o.stretches for o in rates.groups)


def _testMomentaryIslands(workDir):
    ''' An interruption of exactly the Momentary Threshold is momentary in the results of a record with an island too, year by year,
	and the island does not act for it, however its times on the timeline of overlapping outages are rounded
	(Evaluator._endOf). One a microsecond longer is sustained. '''
    threshold, takeover, day = 200 / 60, model.GENERATOR_TAKEOVER_MINUTES, pd.Timestamp('2023-03-05 00:00')
    def results(outages):
        # The stretches of load_crit with its island and each circuit's (sustained, momentary) interruptions of all customers in 2023.
        evaluator, result, islands = _islandEvaluator(outages, workDir, hours=_islandHours(['MG', 'Deep']))
        source = model.HistoryRecord('')
        # The evaluator's outages happen half a time a year, once in a record of two years.
        source.years, source.firstYear, source.lastYear = 2, 2023, 2024
        years = model.recordResults(evaluator.feeder, evaluator.customers, evaluator.outages, source, evaluator.details(evaluator.existingResult()), result, threshold, (), islands)[0]['years']
        return _stretchesOf(result, 'load_crit'), [tuple(round(years[0][circuit][key] * evaluator.customers.total, 6) for key in ('saifi', 'maifi')) for circuit in ('existing', 'upgraded')]
    # A day without load_deep, whose island lasts two hours, and 60 short outages of the other island's boundary within it, which
    # put out load_crit and load_soft.
    starts = [day + pd.Timedelta(seconds=401 * k + 1) for k in range(60)]
    assert any((offset + threshold) - offset > threshold for offset in ((start - day).total_seconds() / 60 for start in starts))
    record = lambda minutes: [('long', 'line.sw_deep', str(day), 1440)] + [(str(k), 'line.sw_mg', str(start), minutes) for k, start in enumerate(starts)]
    stretches, counts = results(record(threshold))
    assert {kind for *_, kind in stretches} == {'out'} and len(stretches) == 60 and counts == [(1, 120), (1, 121)], (stretches[:3], counts)
    stretches, counts = results(record(threshold + 1 / 6e7))
    assert {kind for *_, kind in stretches} == {'takeover', 'fed'} and counts == [(121, 0), (1, 121)], (stretches[:3], counts)
    # What is left once the two hours end, and a time out that is a fault inside the island and the takeover after it.
    for extra, crit in ((0, (0, 2)), (1 / 6e7, (1, 1))):
        stretches, counts = results([('1', 'line.l_main', str(day), 120 + threshold + extra)])
        assert [kind for *_, kind in stretches] == ['takeover', 'fed', 'ranOut'] and counts == [(4, 0), (1 + 3 * crit[0], 3 * crit[1])], counts
    for extra, soft in ((0, (0, 2)), (1 / 6e7, (1, 1))):
        _, counts = results([('1', 'line.sw_mg', str(day), 100), ('2', 'line.l_in', str(day + pd.Timedelta(seconds=1987)), threshold - takeover + extra)])
        assert counts[1] == (soft[0], soft[1] + 2), counts


def _testRecordResults(workDir):
    ''' A record's results by year, month, outage and category of load, against numbers worked out by hand on the small circuit. '''
    # Outage 1 lasts 180 minutes over New Year, an hour of it in 2023. The island carries load_crit for two hours, so it is out
    # for the takeover in December and for the last hour in January. Outage 2 is momentary, 200 seconds, and alone in its month,
    # and outage 3 fails the span inside the island for 60 minutes.
    evaluator, result, islands = _islandEvaluator([('1', 'line.l_main', '2023-12-31 23:00', 180), ('2', 'line.l_main', '2024-03-01 00:00', 200 / 60), ('3', 'line.l_in', '2024-05-02 00:00', 60)], workDir,
        text=ISLANDS_HEADER + 'MG,sw_mg,load_crit\nMG,sw_mg,load_soft\nMG,sw_mg,load_deep\n', hours=_islandHours(['MG']), critical='load_crit load_out', shedding=True)
    feeder, source = evaluator.feeder, model.HistoryRecord('')
    source.years, source.firstYear, source.lastYear = 2, 2023, 2024
    tables, files = model.recordResults(feeder, evaluator.customers, evaluator.outages, source, evaluator.existingResult(), result, 200 / 60, {'load_crit', 'load_out'}, islands)
    near = lambda row, **values: all(abs(row[key] - value) < 1e-6 for key, value in values.items())
    first, second = tables['years']
    assert [(r['year'], r['outages']) for r in tables['years']] == [(2023, 1), (2024, 2)]
    # 2023: four loads out 180 minutes, all counted in the start year, and an hour of each before midnight.
    assert near(first['existing'], saidi=180, saifi=1, caidi=180, maifi=0, asai=1 - 240 / (4 * 365 * 1440))
    # 2024: two loads out 60 minutes and four momentary interruptions, and the two hours of outage 1 after midnight.
    assert near(second['existing'], saidi=30, saifi=0.5, caidi=60, maifi=1, asai=1 - (4 * 120 + 120) / (4 * 366 * 1440))
    # With the island load_crit has a takeover in 2023 and an hour out from 1:00 of January 1, 2024.
    assert near(first['upgraded'], saidi=135, saifi=0.75, caidi=180, maifi=0.25, asai=1 - 180 / (4 * 365 * 1440))
    assert near(second['upgraded'], saidi=45, saifi=0.75, caidi=60, maifi=1, asai=1 - (3 * 120 + 60 + 120) / (4 * 366 * 1440))
    # The months are the ones an outage starts in, and each has the outage timeline's total. The hour the island leaves load_crit out
    # in January counts in December with its outage, so January has no row, and the momentary interruptions, the takeover and all of
    # March, count nothing.
    assert [r['month'] for r in tables['months']] == ['2023-12', '2024-03', '2024-05']
    assert [round(r['existing'], 4) for r in tables['months']] == [720, 0, 120] and [round(r['upgraded'], 4) for r in tables['months']] == [600, 0, 120]
    # The outage timeline has an outage's time in the month the outage starts, the last hour of outage 1 with the rest in December,
    # and leaves momentary interruptions out, the takeover and all of outage 2.
    timeline = model.statistics(evaluator.outages, evaluator.existingResult(), result)
    assert all({r['month']: r[circuit] for r in tables['months']} == _timelineTotals(timeline, circuit) for circuit in ('existing', 'upgraded'))
    assert timeline['months'][0] == '2023-12' and timeline['months'][-1] == '2024-05' and [timeline[circuit]['timeline']['equipment'][k] for circuit in ('existing', 'upgraded') for k in (0, 1, -1)] == [720, None, 120, 600, None, 120]
    # Each outage's loads, their count, their minutes and the ones the island carries.
    one, two, three = tables['outages']
    assert one['components'] == ['l_main'] and (one['start'], one['end']) == ('2023-12-31 23:00:00', '2024-01-01 02:00:00')
    assert one['existing'] == {'loads': ['load_crit', 'load_deep', 'load_out', 'load_soft'], 'load_count': 4, 'customer_minutes': 720, 'average_minutes': 180, 'carried_loads': []}
    assert near(one['upgraded'], load_count=4, customer_minutes=600 + 1 / 6, average_minutes=(600 + 1 / 6) / 4) and one['upgraded']['carried_loads'] == ['load_crit']
    assert two['existing'] == two['upgraded'] and three['existing'] == three['upgraded'] and three['existing']['loads'] == ['load_deep', 'load_soft']
    # The four categories, the critical load in the island alone changed by it.
    caidi = {r['category']: (r['loads'], r['existing']['caidi'], r['upgraded']['caidi'], r['upgraded']['sustained_interruptions']) for r in tables['categories']}
    assert caidi == {'critical_in_island': (1, 180, 60, 1), 'critical_outside_islands': (1, 180, 180, 1), 'noncritical_in_island': (2, 120, 120, 4), 'noncritical_outside_islands': (0, 0, 0, 0)}, caidi
    # The file of every stretch, and the other files' columns.
    table = files[model.RECORD_INTERRUPTIONS_FILE]
    crit = table[(table['circuit'] == 'Upgraded circuit') & (table['load_name'] == 'load_crit') & (table['outage_id'] == '1')]
    assert [(str(r.start), str(r.end), r.kind, r.times_in_record) for r in crit.itertuples()] == [('2023-12-31 23:00:00', '2023-12-31 23:00:10', 'takeover', 1), ('2023-12-31 23:00:10', '2024-01-01 01:00:00', 'fed', 1),
        ('2024-01-01 01:00:00', '2024-01-01 02:00:00', 'ran_out', 1)]
    assert {name: list(frame.columns) for name, frame in files.items()} == {
        model.RECORD_INTERRUPTIONS_FILE: ['outage_id', 'start', 'end', 'duration_seconds', 'circuit', 'load_name', 'kind', 'times_in_record'],
        model.RECORD_YEARS_FILE: ['circuit', 'year', 'outages', 'saidi', 'saifi', 'caidi', 'asai', 'maifi', 'unserved_kwh'], model.RECORD_MONTHS_FILE: ['circuit', 'month', 'customer_outage_seconds'],
        model.RECORD_LOADS_FILE: ['outage_id', 'start', 'end', 'circuit', 'loads', 'load_count', 'customer_outage_seconds', 'average_seconds', 'carried_loads'],
        model.RECORD_CATEGORIES_FILE: ['circuit', 'category', 'loads', 'caidi', 'sustained_interruptions']}
    # The files' times are in seconds, the takeover's 10 exactly, and the page's in minutes. CAIDI stays in minutes.
    assert crit['duration_seconds'].tolist() == [10, 7190, 3600]
    assert files[model.RECORD_MONTHS_FILE]['customer_outage_seconds'].tolist() == [round(r[circuit] * 60, 3) for circuit in ('existing', 'upgraded') for r in tables['months']]
    byOutage = files[model.RECORD_LOADS_FILE].set_index(['circuit', 'outage_id'])
    assert tuple(byOutage.loc[('Existing circuit', '1'), ['customer_outage_seconds', 'average_seconds']]) == (43200, 10800) and byOutage.at[('Upgraded circuit', '1'), 'customer_outage_seconds'] == 36010
    assert files[model.RECORD_CATEGORIES_FILE]['caidi'].tolist()[:2] == [180, 180]
    # The energy not served of a year is each load's average kW times its hours out, momentary interruptions included.
    kw = {load: feeder.loads[load]['avg_kw'] for load in feeder.loads}
    assert near(first['existing'], unserved_kwh=3 * sum(kw.values())) and near(first['upgraded'], unserved_kwh=3 * (sum(kw.values()) - kw['load_crit']) + kw['load_crit'] / 360)
    # The six metrics by group of loads. In 2023 load_crit has its takeover alone, and its two groups' neighbors are out 180 minutes.
    arguments = (feeder, evaluator.customers, evaluator.outages, source, evaluator.existingResult(), result, 200 / 60, {'load_crit', 'load_out'}, islands)
    groups = {row['group']: row for row in model.reliabilityGroups(*arguments, tables)}
    assert {name: row['loads'] for name, row in groups.items()} == {'all': 4, 'critical_in_island': 1, 'critical_outside_islands': 1, 'noncritical_in_island': 2, 'noncritical_outside_islands': 0}
    crit = groups['critical_in_island']
    assert near(crit['years'][0]['upgraded'], saidi=0, saifi=0, caidi=0, maifi=1, asai=1, unserved_kwh=kw['load_crit'] / 360) and near(crit['years'][1]['upgraded'], saidi=60, saifi=1, caidi=60, maifi=1)
    assert near(groups['noncritical_in_island']['average']['existing'], saidi=(180 + 60) / 2, saifi=1, caidi=120, maifi=0.5) and groups['noncritical_outside_islands']['average'] == {'existing': None, 'upgraded': None}
    assert groups['all']['years'] == tables['years'] and all(groups['all']['average'][circuit] == {key: r.totals[key] for key in model.RELIABILITY_KEYS} for circuit, r in (('existing', evaluator.existingResult()), ('upgraded', result)))
    _groupsAddUp(list(groups.values()), tables['categories'], 2)
    # The file has a row for each circuit, group and year, the average year first, and the group without a load is blank.
    rows = pd.DataFrame(model.loadGroupRows(list(groups.values()), {'existing': 'Existing circuit', 'upgraded': 'Upgraded circuit'}))
    assert list(rows.columns) == ['circuit', 'load_group', 'loads', 'year', *model.RELIABILITY_KEYS] and len(rows) == 2 * 5 * 3 and rows['year'].tolist()[:3] == ['all', 2023, 2024]
    assert rows.loc[rows['loads'] == 0, list(model.RELIABILITY_KEYS)].isna().all(axis=None) and rows.loc[rows['loads'] > 0].notna().all(axis=None)
    # The Outage log's names. The island runs out in outage 1, so load_crit is out in it, and with four hours of cover it is carried.
    assert model.outageLoads(feeder, result, '1') == (['load_crit', 'load_deep', 'load_out', 'load_soft'], []) and model.outageLoads(feeder, result, '3') == (['load_deep', 'load_soft'], [])
    longer = _islandEvaluator([('1', 'line.l_main', '2023-12-31 23:00', 180)], workDir, text=ISLANDS_HEADER + 'MG,sw_mg,load_crit\nMG,sw_mg,load_soft\nMG,sw_mg,load_deep\n',
        hours=_islandHours(['MG'], 4), critical='load_crit load_out', shedding=True)
    assert model.outageLoads(longer[0].feeder, longer[1], '1') == (['load_deep', 'load_out', 'load_soft'], ['load_crit']) and model.outageLoads(longer[0].feeder, longer[0].existingResult(), '1')[1] == []
    # The islands' loads, a year of the two.
    rows = {r['load_name']: r for r in model.islandLoadRows(feeder, islands, {'load_crit', 'load_out'}, evaluator.existingResult(), result)}
    assert list(rows) == ['load_crit', 'load_soft', 'load_deep'] and (rows['load_crit']['critical'], rows['load_crit']['carried'], rows['load_soft']['carried']) == ('yes', 'yes', 'no')
    assert abs(rows['load_crit']['hours_carried_per_year'] - 0.5 * (2 - 1 / 360)) < 1e-4 and abs(rows['load_crit']['hours_without_power_per_year_upgraded'] - 0.5 * (1 + 1 / 360 + 1 / 18)) < 1e-4
    # Their file has the same rows in seconds.
    inSeconds = model.islandLoadRows(feeder, islands, {'load_crit', 'load_out'}, evaluator.existingResult(), result, inSeconds=True)
    assert [tuple(r) for r in inSeconds] == [model.ISLAND_LOADS_COLUMNS] * 3 and (inSeconds[0]['seconds_carried_per_year'], inSeconds[0]['seconds_without_power_per_year_upgraded']) == (3595, 1905)
    # With nothing proposed the upgraded circuit has no numbers, and without critical loads and islands there are no categories.
    tables, files = model.recordResults(feeder, evaluator.customers, evaluator.outages, source, evaluator.existingResult(), None, 200 / 60)
    assert all(r['upgraded'] is None for key in ('years', 'months', 'outages') for r in tables[key]) and tables['categories'] is None and model.RECORD_CATEGORIES_FILE not in files
    assert set(files[model.RECORD_LOADS_FILE]['circuit']) == {'Existing circuit'}


def _testExplanations(feeder, tied, customers, costs, workDir):
    ''' The outage time explanations (Explainer), every sentence of each on small cases, each reason of the closed list for an
	island, a generator and a tie that does nothing among them. '''
    def explained(evaluator, portfolio, options, reasons=None):
        ''' {outage id: its explanation} on the existing circuit and with the portfolio. '''
        existing, result = evaluator.existingResult(), evaluator.evaluate(portfolio, details=True)
        before = {key: value for key, value in result.totals.items()}
        saved = pd.DataFrame(0.0, index=[e.id for e in evaluator.outages], columns=range(len(options)))
        texts = [model.Explainer(evaluator, existing, existing).texts(), model.Explainer(evaluator, result, existing, options, reasons or [{} for _ in options], saved).texts()]
        # The explanations record why, and change no number, on a simulation of their own whose ways are the Result's.
        assert result.totals == before and all(group.ways is None for r in (existing, result) for group in r.groups or ())
        for r in (existing, result):
            for group, ways in evaluator.explained(r):
                for outageId in group:
                    assert abs(sum(way['probability'] for way in ways if any(e.id == outageId for e in way['outages'])) - r.outageRows.at[outageId, 'weight']) < 1e-9
                assert all(set(way['statuses'][e.id].story['back']) == set(way['statuses'][e.id].minutes) for way in ways for e in way['outages'])
        return texts
    # The islands of the small circuit, whose engine reaches the loads below the failed component alone.
    def islands(outages, **kwargs):
        evaluator, result, sets = _islandEvaluator(outages, workDir, **kwargs)
        return explained(evaluator, model.UpgradeSet('Upgraded circuit', [m for option in sets for m in option.upgrades]), sets)
    main, day = 'line.l_main', '2023-03-05 10:30'
    below = 'Only the loads below l_main lose power, since Outage Extent is on downstream only. '
    lose, outside = 'All 4 loads lose power. ', '1 load (load_out) is out until the repair. '
    alone, carried = islands([('1', main, day, 120)])
    assert alone == {'1': below + 'All 4 loads are out until the repair.'}, alone
    whole = 'Island MG carries its 2 loads for the whole outage after a 10-second takeover. Island Deep carries its load for the whole outage after a 10-second takeover.'
    assert carried == {'1': below + lose + outside + whole}, carried
    # The failed component is inside the island, whose inner island still carries its own load.
    assert islands([('1', 'line.l_in', day, 60)])[1]['1'].endswith('2 loads lose power. 1 load (load_soft) is out until the repair. Island MG gives no cover, because l_in is inside it. '
        'Island Deep carries its load for the whole outage after a 10-second takeover.')
    assert 'Island MG carries 1 of its 2 loads for the whole outage after a 10-second takeover. Island MG gives load load_soft no cover, because the load itself failed.' in islands(
        [('1', ['load_soft', main], day, 60)])[1]['1']
    # The outage is not longer than the Momentary Threshold.
    assert islands([('1', main, day, 200 / 60)])[1]['1'] == below + ('All 4 loads lose power for 3 min. Island MG does not act, because the outage is not longer than the Momentary Threshold of 200 s. '
        'Island Deep does not act, because the outage is not longer than the Momentary Threshold of 200 s.')
    # Its hours run out, after two hours or at once.
    assert 'Island MG carries its 2 loads for 120 min after a 10-second takeover and then runs out, so they are out until the repair.' in islands([('1', main, day, 300)])[1]['1']
    assert 'Island Deep gives its load no cover, because it runs out within its 10-second takeover, so it is out until the repair.' in islands([('1', main, day, 120)], hours=_islandHours(['MG', 'Deep'], 0))[1]['1']
    # The load is shed.
    shed = islands([('1', main, day, 120)], critical='load_crit', shedding=True)[1]['1']
    assert shed == below + lose + ('3 loads are out until the repair. Island MG carries its load for the whole outage after a 10-second takeover. Island MG sheds 1 load (load_soft), which is not '
        'critical, so it stays out. Island Deep sheds 1 load (load_deep), which is not critical, so it stays out.'), shed
    # Its hours are shared with an outage that touches this one, and a load two overlapping outages put out counts once.
    nine = _islandHours(['MG', 'Deep'], changes={('MG', '2023-03-05 12:00'): 9, ('MG', '2023-03-05 13:00'): 9})
    shared = islands([('1', main, day, 100), ('2', main, '2023-03-05 12:10', 150)], hours=nine)[1]
    assert whole in shared['1'] and ('Island MG carries its 2 loads for 20 min after a 10-second takeover and then runs out, so they are out until the repair. Island MG shares its hours with outage 1, '
        'which started first, so this outage has only what was left of them.') in shared['2'], shared
    overlap = islands([('1', main, day, 300), ('2', 'line.sw_mg', '2023-03-05 13:50', 300)], hours=nine)[0]
    assert overlap['1'].endswith('All 4 loads are out until the repair. 3 loads stay out longer because of outage 2, which overlaps this one.')
    assert overlap['2'].endswith('Outage 1, which overlaps this one, put all 3 loads out first, so their time without power counts there.'), overlap
    bridged = islands([('1', main, day, 100), ('2', 'line.l_in', '2023-03-05 12:00', 60), ('3', main, '2023-03-05 12:20', 200)], hours=nine)[1]
    assert 'Island MG carries 1 of its 2 loads after a 10-second takeover, but not during outage 2, because l_in, which fails in it, is inside it.' in bridged['1'], bridged['1']
    # An outage without a date tries the hours it can start in.
    hours = 'MG,Deep\n' + ''.join('1,1\n' if k // 365 % 2 else '10,1\n' for k in range(8760))
    undated = islands([('1', main, None, 120)], hours=hours)[1]['1']
    assert 'Island MG carries its 2 loads after a 10-second takeover, for the whole outage in 50% of the hours the outage can start in and for 60 min in the others. Once it runs out, they are out until the repair.' in undated
    # iowa240 with the tests' protection.
    def told(engine, outages, *upgrades, reasons=None):
        portfolio = _portfolio('Upgraded circuit', *upgrades)
        texts = explained(model.Evaluator(feeder, customers, model.OutageSet(outages), engine, costs, settings={'momentaryMinutes': 5.0}), portfolio, [portfolio] if upgrades else [], reasons)
        return texts[1] if upgrades else texts[0]
    outage = lambda i, failed, minutes, source='test', cause='wind_ice_heat', **kwargs: model.Outage(i, failed, minutes, cause, 1.0, source, **kwargs)
    zones, first = model.ZoneExtent(feeder, 60.0), outage('2', 'line.l_2003_2004', 300)
    clears = 'The breaker at cb_201 clears the fault, since it is the nearest protective device above l_2003_2004. '
    assert told(zones, [first, outage('s', 'transformer.sub_xfmr', 300), outage('m', 'transformer.sub_xfmr', 1), outage('l', 'load_1003', 90), outage('w', 'transformer.t_3052', 300)]) == {
        '2': clears + '44 loads are out until the repair.',
        's': 'The source clears the fault, since no protective device lies between sub_xfmr and the source. All 194 loads are out until the repair.',
        'm': 'The source clears the temporary fault, since no breaker or recloser lies between sub_xfmr and the source. All 194 loads lose power for 60 s.',
        'l': 'Load load_1003 failed and is out until the repair.', 'w': 'The fuse of service transformer t_3052 clears the fault, since it protects the failed component itself. 1 load (load_3052) is out until the repair.'}
    # A tie restores a section, by crew and by remote control.
    tie = model.TieSwitch('t', 'tie', None, 1, 0, 30, 0, feeder, 'a tie', buses=('bus2026', 'bus3001'), lengthFt=1000)
    remote = (model.TieRemoteControl('t', 'automation', None, 1, 0, 15, 0, feeder, 'remote control', tieKey=tie.key(), buses=tie.vertices, minutes=2.0),
        model.Automation('t', 'automation', 'line.cb_202', 1, 0, 15, 0, feeder, 'remote control', minutes=2.0))
    seven = '44 loads lose power. 7 loads are out until the repair. '
    assert told(zones, [first], tie) == {'2': clears + seven + '37 loads come back after 120 min through the tie bus2026 to bus3001, once a crew opens the switch at cb_202 and closes the tie.'}
    assert told(zones, [first], tie, *remote) == {'2': clears + seven + '37 loads come back after 4 min through the tie bus2026 to bus3001, once the switch at cb_202 opens and the tie closes, both by remote control.'}
    # The section draws more than the tie's spare capacity, the power flow passes a limit, and no switch isolates the tie's end.
    refused = clears + '44 loads are out until the repair. The tie bus2026 to bus3001 cannot pick up the 37 loads below cb_202, because '
    assert told(model.ZoneExtent(feeder, 60.0, tieSpareKw=10), [first], tie)['2'] == refused + 'they draw 279 kW at peak, and 2 times that when they come back after a long outage, more than its 10 kW of spare capacity.'
    check = refused + 'the power-flow check fails. With the loads drawing 2 times their usual power after a long outage, '
    assert told(model.PowerFlowExtent(feeder, workDir, 60.0, maxLoadingPct=1.0), [first], tie)['2'] == check + 'transformer t_2040 would carry 38% of its emergency rating, over the Maximum Loading of 1%.'
    longTie = model.TieSwitch('t', 'tie', None, 1, 0, 30, 0, feeder, 'a tie 100 miles long', buses=('bus2026', 'bus3001'), lengthFt=528000)
    low = told(model.PowerFlowExtent(feeder, workDir, 60.0, minRestoredPu=0.99), [first], longTie)['2']
    assert low.startswith(check + 'bus ') and low.endswith(' pu, under the Minimum Restored Voltage of 0.99 pu.'), low
    limits = model.Explainer(model.Evaluator(feeder, customers, model.OutageSet([first]), zones, costs), model.Result(_portfolio('none')), None)
    assert (limits.limitWords('settle'), limits.limitWords('dead', 'bus1')) == ('the voltages do not settle', 'bus bus1 would get no power')
    assert told(zones, [outage('3', 'line.cb_203', 300)], tie)['3'].endswith('17 loads come back after 60 min, once a crew opens the switch at cb_203. The tie bus2026 to bus3001 restores nothing, because no '
        'switch isolates bus2026 from the fault.')
    # The switching takes as long as the repair or longer, on the new tie and on one of the circuit's own, whose existing circuit says so too.
    late = '{} cannot bring the 37 loads below cb_202 back sooner, because switching to it would take 120 min and the repair is done by then.'
    assert all(told(zones, [outage('3', 'line.l_2003_2004', minutes)], tie)['3'] == clears + '44 loads are out until the repair. ' + late.format('The tie bus2026 to bus3001') for minutes in (90, 120))
    ownTie = model.Evaluator(tied, model.Customers(tied, None), model.OutageSet([outage('3', 'line.l_2003_2004', 90)]), model.ZoneExtent(tied, 60.0), costs, settings={'momentaryMinutes': 5.0})
    assert model.Explainer(ownTie, ownTie.existingResult(), ownTie.existingResult()).texts()['3'].endswith('. ' + late.format('The tie tie_2026_3001'))
    # The outage takes out the tie's other end too, which its end beside the other fault does not repeat.
    both = told(zones, [outage('4', ['line.l_2003_2004', 'line.l_3030_3035'], 300)], tie)['4']
    assert both.endswith('until the repair. The tie bus2026 to bus3001 cannot pick up the 37 loads below cb_202, because the outage takes out its other end, bus3001, too.') and both.count('The tie') == 1, both
    # The section would trip a recloser of the circuit's own beyond the tie, by its phase pickup when it comes back cold and by its
    # ground pickup when it comes back in 4 minutes.
    own = model.Feeder(feeder.tree + [{'!CMD': 'new', 'object': 'recloser.r101', 'monitoredobj': 'line.cb_101', 'monitoredterm': '1', 'phasetrip': '40', 'groundtrip': '5', 'groundfast': 'a', 'grounddelayed': 'd'}])
    engine = model.PowerFlowExtent(own, workDir, 60.0)
    engine.checkCircuit()
    own.protection = model.ProtectionRules(own, engine.faultStudy(0.025))
    toFeeder1 = model.TieSwitch('t', 'tie', None, 1, 0, 30, 0, own, 'a tie', buses=('bus2026', 'bus1001'), lengthFt=1596.0)
    quick = [model.TieRemoteControl('t', 'automation', None, 1, 0, 15, 0, own, 'remote control', tieKey=toFeeder1.key(), buses=toFeeder1.vertices, minutes=2.0),
        model.Automation('t', 'automation', 'line.cb_202', 1, 0, 15, 0, own, 'remote control', minutes=2.0)]
    evaluator = model.Evaluator(own, model.Customers(own, None), model.OutageSet([outage('5', 'line.l_2011_2012', 240)]), engine, costs, settings={'momentaryMinutes': 5.0})
    manual, fast = (explained(evaluator, _portfolio('Upgraded circuit', toFeeder1, *parts), [])[1]['5'] for parts in ([], quick))
    trips = 'The tie bus2026 to bus1001 cannot pick up the 37 loads below cb_202, because they would trip the recloser at cb_101. '
    assert manual.endswith(trips + 'With the loads drawing 2 times their usual power after a long outage, it would carry 34.2 A at the peak 5 years out, over the limit of 80% of its 40 A phase pickup.'), manual
    assert fast.endswith(trips + 'It would see 3.2 A of leftover current at the peak 5 years out, over the limit of 50% of its 5 A ground pickup.'), fast
    assert set(model.TIE_REFUSALS) == {'spare', 'powerFlow', 'noSwitch', 'farOut', 'trips', 'slow'}
    # Temporary faults and the devices that trip before the one that clears the fault.
    recloser = model.ProtectiveDevice('r', 'recloser', 'line.l_3053_3055', 1, 0, 30, 0, feeder, 'a recloser on cable')
    sectionalizer = lambda element: model.ProtectiveDevice('s', 'sectionalizer', element, 1, 0, 30, 0, feeder, 'a sectionalizer')
    assert told(zones, [outage('a', 'line.l_3056_3057', 2)])['a'] == ('The breaker at cb_301 clears the temporary fault by opening and closing again, since it is the nearest breaker or recloser above '
        'l_3056_3057. 135 loads lose power for 2 min.')
    assert told(zones, [outage('a', 'line.l_3056_3057', 2)], recloser)['a'] == ('The new recloser at l_3053_3055 clears the temporary fault and stays open, since it is the nearest breaker or recloser above '
        'l_3056_3057 and does not reclose with at least 80% of its zone on cable. 12 loads are out for 60 min, until a crew closes the recloser again.')
    assert told(zones, [outage('q', 'line.l_3082_3107', 240)], sectionalizer('line.l_3080_3082'))['q'].endswith('71 loads are out until the repair. Before the sectionalizer opens, the breaker at cb_301 opens '
        'and closes again, so 64 other loads lose power for 2 s.')
    assert told(zones, [outage('u', 'line.l_3063_3064', 240)], recloser, sectionalizer('line.l_3055_3062'))['u'].endswith('6 loads are out until the repair. Before the sectionalizer opens, the new recloser at '
        'l_3053_3055 opens and stays open, since it does not reclose with at least 80% of its zone on cable, so 6 other loads are out for 60 min, until a crew closes it again.')
    fuse = model.ProtectiveDevice('f', 'fuse', 'line.l_3015_3018', 1, 0, 30, 0, feeder, 'a fuse', costRow='fuse')
    assert told(model.ZoneExtent(feeder, 60.0, fuseBlowing=True), [outage('b', 'line.l_3019_3020', 1, model.RateModel.name)], fuse)['b'] == ('The new fuse at l_3015_3018 blows on the temporary fault, since it is '
        'the nearest protective device above l_3019_3020. 4 loads are out for 60 min, until a crew replaces the fuse.')
    # What the other upgrades do, in the words of the Annual cost reduction by upgrade table, and an outage that can go two ways.
    harden = model.LineWork('h', 'harden', ['line.l_3030_3035'], 1, 0, 30, 0, feeder, 'hardening', costRow='harden')
    ways = told(zones, [outage('m', ['line.l_2003_2004', 'line.l_3030_3035'], 300), outage('n', 'line.l_3030_3035', 300)], harden, reasons=[{'m': {'lessOften'}, 'n': {'lessOften'}}])
    feeder3 = 'The breaker at cb_301 clears the fault, since it is the nearest protective device above l_3030_3035. '
    assert ways['m'] == ('This outage can go 2 ways. In 80% of the cases: ' + clears + feeder3 + '179 loads are out until the repair. In 20% of the cases: The upgrades keep l_3030_3035 from failing. ' + clears
        + '44 loads are out until the repair. Hardening on l_3030_3035 helps by interrupting some loads less often.'), ways['m']
    assert ways['n'] == feeder3 + '135 loads are out until the repair. Hardening on l_3030_3035 helps by making the outage happen less often. On the upgraded circuit outage n happens 80% as often as before.'
    buried = model.LineWork('u', 'underground', ['line.l_3030_3035'], 1, 0, 30, 0, feeder, 'undergrounding', costRow='underground_3_phase')
    cable = outage('c', 'line.l_3030_3035', 300, model.RateModel.name, requires='underground')
    assert told(zones, [cable])['c'] == 'This failure needs cable at l_3030_3035, which is overhead on the existing circuit, so the outage does not happen.'
    under = told(zones, [outage('o', 'line.l_3030_3035', 300), cable], buried, reasons=[{'o': {'prevent'}}])
    assert under['o'] == 'Three-phase undergrounding on l_3030_3035 helps by preventing the outage. On the upgraded circuit outage o no longer happens.'
    assert under['c'].startswith('This is a failure of the new cable at l_3030_3035, so it does not happen on the existing circuit. ' + feeder3), under
    # Generators, whose like sentences are one.
    generators = [model.BackupDER(f'g{load}', 'generator', load, 1, 0, 20, 0, feeder, kw=500, fuelGal=fuel) for load, fuel in (('load_2005', 500), ('load_2008', 500), ('load_2009', 1))]
    backed = told(zones, [outage('2', 'line.l_2003_2004', 900, start=pd.Timestamp(day)), outage('4', 'line.l_2003_2004', 1, start=pd.Timestamp('2023-05-05'))], *generators)
    assert backed['2'].endswith('41 loads are out until the repair. Each of the generators at load_2005 and load_2008 carries its load for the whole outage after a 10-second takeover. The generator at load_2009 '
        'carries its load for 15 min after a 10-second takeover and then runs out, so it is out until the repair.'), backed['2']
    assert backed['4'].endswith('Each of the generators at load_2005, load_2008 and load_2009 does not act, because the outage is not longer than the Momentary Threshold of 5 min.'), backed['4']


def _timesInSeconds(loc, data):
    ''' The times of a run's results files against its page's data, seconds in the files and minutes or hours in the data, and
	the order of the files' outage columns. '''
    def near(seconds, value, scale, decimals):
        return abs(seconds - value * scale) <= scale * 0.5 * 10 ** -decimals + 1e-3
    table = pd.read_csv(Path(loc, 'existing_vs_upgraded_outages.csv'), dtype={'outage_id': str, 'start': str, 'end': str}, keep_default_na=False)
    assert tuple(table.columns[:7]) == model.OUTAGE_FILE_COLUMNS and list(table.columns[7:12]) == ['source', 'category', 'outages_per_year', 'condition', 'circuit']
    rows = [(outage, name, results) for outage in data['outages'] for name, results in outage['results'].items()]
    assert len(rows) == len(table)
    for row, (outage, name, results) in zip(table.to_dict('records'), rows):
        assert [row[key] for key in ('outage_id', 'cause', 'start', 'end', 'element', 'component_type', 'circuit')] == [*(outage[key] for key in ('outage_id', 'cause', 'start', 'end', 'element', 'component_type')), name]
        assert near(row['duration_seconds'], outage['minutes'], 60, 2) and near(row['customer_outage_seconds'], results['customer_minutes'], 60, 4)
        assert near(row['customer_seconds_of_loads_with_generators'], results['customer_hours_of_loads_with_generators'], 3600, 4)
        ofLoads = json.loads(row['seconds_of_loads_with_generators'])
        assert list(ofLoads) == list(results['minutes_of_loads_with_generators']) and all(near(ofLoads[load], minutes, 60, 2) for load, minutes in results['minutes_of_loads_with_generators'].items())
        if outage['start']:
            assert row['duration_seconds'] == round((pd.Timestamp(row['end']) - pd.Timestamp(row['start'])).total_seconds(), 3)
    summary = pd.read_csv(Path(loc, 'existing_vs_upgraded_summary.csv')).to_dict('records')
    for row, results in zip(summary, data['summary']):
        assert near(row['customer_outage_seconds'], results['customer_minutes'], 60, 1) and row['saidi'] == results['saidi'] and row['caidi'] == results['caidi']
        assert all(near(row[f'customer_seconds_{name}'], results[f'customer_hours_{name}'], 3600, 2) for name in ('of_loads_with_generators', 'of_loads_with_generators_avoided'))
    interruptions = pd.read_csv(Path(loc, 'existing_interruptions.csv'))
    assert list(interruptions.columns) == ['outage_id', 'duration_seconds', 'load', 'customers', 'outages_per_year']
    assert abs((interruptions['duration_seconds'] * interruptions['customers'] * interruptions['outages_per_year']).sum() - (summary[0]['customer_outage_seconds'] + 60 * sum(
        r['duration_seconds'] / 60 * r['customers'] * r['outages_per_year'] for r in interruptions.to_dict('records') if r['duration_seconds'] <= 60 * data['settings']['momentaryMinutes'] + 1e-3))) < 1
    # No results file but the maps' names a column by minutes or hours.
    for path in Path(loc).glob('*.csv'):
        if not path.name.startswith(('input_', 'map_')) and path.stat().st_size > 1:
            assert not [column for column in pd.read_csv(path, nrows=0).columns if 'minutes' in column or 'hours' in column], path.name


def _groupsAddUp(groups, categories, years):
    ''' The groups of reliabilityGroups add up to all customers, their first row, in the average year and in each year, the
	average year is the mean of the calendar years, and each group's CAIDI is its category's in recordResults. '''
    close = lambda a, b: math.isclose(a, b, rel_tol=1e-8, abs_tol=1e-6)
    every, parts = groups[0], [g for g in groups[1:] if g['loads']]
    for circuit in ('existing', 'upgraded'):
        for pick in [lambda g: g['average'][circuit]] + [lambda g, k=k: g['years'][k][circuit] for k in range(len(every['years']))]:
            for key in ('saidi', 'saifi', 'maifi'):
                assert close(sum(g['loads'] * pick(g)[key] for g in parts), every['loads'] * pick(every)[key]), (circuit, key)
            assert close(sum(pick(g)['unserved_kwh'] for g in parts), pick(every)['unserved_kwh'])
        for key in ('saidi', 'saifi', 'maifi', 'unserved_kwh') if every['years'] else ():
            assert all(close(sum(y[circuit][key] for y in g['years']) / years, g['average'][circuit][key]) for g in [every] + parts), (circuit, key)
        for g in parts if categories else ():
            assert close(g['average'][circuit]['caidi'], next(c for c in categories if c['category'] == g['group'])[circuit]['caidi'])


def _exampleIslands(feeder):
    ''' Two islands of iowa240 as the texts of their three files, behind the switches cb_203 (27 loads) and cb_302 (74 loads),
	every third load critical, 6 hours of cover at cb_203 and 3 at cb_302. '''
    behind = {name: feeder.loadsBelowElement(f'line.{switch}') for name, switch in (('south', 'cb_203'), ('north', 'cb_302'))}
    rows = ''.join(f'{name},{switch},{load}\n' for name, switch in (('south', 'cb_203'), ('north', 'cb_302')) for load in behind[name])
    hours = 'south,north\n' + '6,3\n' * 8760
    critical = [load for loads in behind.values() for load in sorted(loads)[::3]]
    return {model.DEFAULT_ISLANDS: ISLANDS_HEADER + rows, model.DEFAULT_ISLAND_HOURS: hours, model.DEFAULT_CRITICAL_LOADS: 'load_name\n' + ''.join(load + '\n' for load in critical)}, critical


def _testIslandRuns():
    ''' The sixth set of full model runs, iowa240 with two islands and the 13-outage record. With Default Model Upgrades Off, no
	custom user upgrade and a blank Budget the islands alone are scored, and with a Budget and the search On they stay in below
	the search's picks at no cost. '''
    files, critical = _exampleIslands(feeder())
    loc = _prepared(' with islands', {**_record(model.TEST_OUTAGES), **files})
    settings = {'defaultModelUpgrades': 'off', 'islandLoadShedding': 'on', 'momentaryMinutes': str(200 / 60)}
    data = _run(loc, settings, cleared=('customers', 'customUserUpgrades'))
    assert data['upgradedName'] == 'Upgraded circuit' and data['upgradedSet']['count'] == 2 and data['greedySteps'] == [] and data['settings']['islands'] == 2 and data['settings']['criticalLoads'] == len(critical)
    assert [(u['option'], u['upgrade'], u['elements'], u['upfront_cost'], u['annual_cost'], u['life_years']) for u in data['upgrades']] == [('island south', 'island', 'cb_203', 0, 0, None), ('island north', 'island', 'cb_302', 0, 0, None)]
    assert data['summary'][1]['upfront_cost'] == data['summary'][1]['annual_cost'] == 0 and data['upfrontBreakdown'] == [] and data['generatorLoads']['rows'] == []
    assert sorted(p['parts'][0]['upgrade'] for p in data['equipmentTables']['upgraded']) == ['Island (island north)', 'Island (island south)'] and set(pd.read_csv(Path(loc, model.EQUIPMENT_NEW_FILE))['label']) == {'Island'}
    # Outages 8 and 9 fail spans inside the south island, so no load of it is carried in them, and outage 13 above it is.
    carried = {o['outage_id']: o['upgraded']['carried_loads'] for o in data['recordResults']['outages']}
    south = {load for load in feeder().loadsBelowElement('line.cb_203') if load in critical}
    assert carried['8'] == carried['9'] == [] and set(carried['13']) == south and all(set(loads) <= set(critical) for loads in carried.values())
    # The average year of reliabilityMetrics is the mean of the record's calendar years on both circuits.
    for circuit in ('existing', 'upgraded'):
        for key in ('saidi', 'saifi', 'maifi'):
            assert abs(sum(year[circuit][key] for year in data['recordResults']['years']) / 3 - data['reliabilityMetrics'][circuit][key]) < 1e-6
    assert data['reliabilityMetrics']['upgraded']['saidi'] < data['reliabilityMetrics']['existing']['saidi'] and data['reliabilityMetrics']['upgraded']['maifi'] > data['reliabilityMetrics']['existing']['maifi']
    # The islands' loads, the run's logs and the map's words.
    assert len(data['islandLoads']) == 101 and {r['load_name'] for r in data['islandLoads'] if r['carried'] == 'yes'} == set(critical) and len(pd.read_csv(Path(loc, model.ISLAND_LOADS_FILE))) == 101
    methods, restoration = _methods(loc), Path(loc, model.RESTORATION_UPGRADED_FILE).read_text()
    assert 'the circuit upgrades are the islands alone.' in ' '.join(methods)
    # The workflow log's lines on the islands stand together, the list of them first and then one for each rule.
    abouts = ['Islands', *('Islands, ' + about for about in ('load shedding', 'loads outside them', 'when they act', 'takeover and hours', 'no failures of their own', 'failures inside them',
        'outages that share hours', 'a failure inside during cover', 'protection and switching'))]
    lines = [k for k, line in enumerate(methods) if line.startswith('Islands')]
    assert [methods[k].split(': ')[0] for k in lines] == abouts and lines == list(range(lines[0], lines[0] + 10)), [methods[k] for k in lines]
    assert methods[lines[0]].startswith('Islands: 2 from input_islands.csv, installed before every other upgrade at no cost, since this model neither designs nor prices them. Island south behind cb_203, which carries ')
    # No line on a rule is long, so that a reader finds it.
    assert all(len(methods[k]) < 360 for k in lines[1:]) and 'Islands, loads outside them: a load outside every island gets nothing from one, so it is out exactly as on the circuit without the islands.' in methods
    # With the islands alone every load they do not carry, outside them or shed, has the same interruptions on both circuits.
    stretches = pd.read_csv(Path(loc, model.RECORD_INTERRUPTIONS_FILE), dtype={'outage_id': str})
    kept = stretches[~stretches['load_name'].isin(critical)]
    before, after = (kept[kept['circuit'] == name].drop(columns='circuit').reset_index(drop=True) for name in data['portfolioNames'])
    inside = {row['load_name'] for row in data['islandLoads']}
    assert before.equals(after) and len(set(before['load_name']) - inside) == 194 - 101 and set(before['load_name']) & inside
    assert 'by island, until repair' in restoration and 'by generator' not in restoration and not any('custom user upgrade' in w for w in _logged(loc)['warning'])
    page = __neoMetaModel__.renderTemplate(loc)
    assert 'Island Survival Hours File' in page and 'No up-front costs' in page
    # Without shedding every load of an island is carried in an outage above it.
    every = _run(loc, {**settings, 'islandLoadShedding': 'off'}, cleared=('customUserUpgrades',))
    assert set({o['outage_id']: o['upgraded']['carried_loads'] for o in every['recordResults']['outages']}['13']) == set(feeder().loadsBelowElement('line.cb_203'))
    # The existing circuit's results are those of a run without islands.
    plainLoc = _prepared(' without islands', _record(model.TEST_OUTAGES))
    plain = _run(plainLoc, {**settings, 'islandLoadShedding': 'off'})
    assert plain['reliabilityMetrics']['existing'] == data['reliabilityMetrics']['existing'] and plain['expectedCosts']['existing'] == data['expectedCosts']['existing'] and plain['islandLoads'] == []
    # With the search On and a Budget the islands go in first and stay, and no trial changes one.
    searchLoc = _prepared(' with islands and the search', {**_record(model.TEST_OUTAGES), **files})
    searched = _run(searchLoc, {'islandLoadShedding': 'on', 'budget': '100000'})
    order = [row['option'] for row in searched['upgrades']]
    assert order[:2] == ['island south', 'island north'] and 'custom user upgrade 1' in order and searched['summary'][1]['upfront_cost'] <= 100000
    log = pd.read_csv(Path(searchLoc, model.GREEDY_LOG_FILE), dtype=str, keep_default_na=False)
    assert not log['option'].str.startswith('island').any() and 'island' not in set(log['kind']) and searched['reliabilityMetrics']['upgraded']['saidi'] < data['reliabilityMetrics']['upgraded']['saidi']
    # With failure rates, whose outages have no start, the islands run too, with no results by date.
    ratesLoc = _prepared(' with islands and failure rates', files)
    rates = _run(ratesLoc, {**settings, 'outageSource': 'rates'}, cleared=('customers', 'customUserUpgrades'))
    assert rates['recordResults'] is None and rates['reliabilityMetrics']['upgraded']['saidi'] < rates['reliabilityMetrics']['existing']['saidi'] and len(rates['islandLoads']) == 101
    assert not Path(ratesLoc, model.RECORD_YEARS_FILE).exists() and Path(ratesLoc, model.ISLAND_LOADS_FILE).exists()
    # Failure rates give no times, so nothing overlaps or touches, and the workflow says so and no more.
    assert 'Overlapping outages: none.' in _methods(ratesLoc) and [line.split(': ')[0] for line in _methods(ratesLoc) if line.startswith('Islands')] == [about for about in abouts if 'during cover' not in about]
    assert any('or over 24 start hours spread over the year since these outages have no start time, or until power returns.' in line for line in _methods(ratesLoc))
    # They have the metrics by load group in an average year.
    assert len(rates['reliabilityGroups']) == 5 and all(g['years'] == [] for g in rates['reliabilityGroups']) and set(pd.read_csv(Path(ratesLoc, model.LOAD_GROUPS_FILE))['year']) == {'all'}
    _groupsAddUp(rates['reliabilityGroups'], None, 1)
    # Without islands and critical loads there are all customers alone, no file of groups and no column of loads carried.
    assert [g['group'] for g in plain['reliabilityGroups']] == ['all'] and not Path(plainLoc, model.LOAD_GROUPS_FILE).exists() and all('loads_carried_by_island' not in r and 'loads_out' in r for o in plain['outages'] for r in o['results'].values())
    for name in (loc, plainLoc, searchLoc, ratesLoc):
        shutil.rmtree(name, ignore_errors=True)


# The inputs a program such as MicrogridUP gives to show the page as its own.
CALLER = {'existingCircuitName': 'Without microgrid', 'upgradedCircuitName': 'Microgrid', 'existingCircuitPhrase': 'the circuit without the microgrids',
    'upgradedCircuitPhrase': 'the circuit with the microgrids', 'islandName': 'microgrid', 'shownSections': 'logs restoration reliability timeline outageLog', 'showDollars': 'off', 'timelineColors': 'circuit'}


def _testCallerRun():
    ''' The seventh set of full model runs, a run as a calling program makes it, iowa240 with two islands and the 13-outage
	record, against the same run with the model's own names. Its names, sections, dollar switch and timeline colors show in the
	page and the logs alone, and the results stay as they are but for the texts. '''
    files, critical = _exampleIslands(feeder())
    settings = {'defaultModelUpgrades': 'off', 'islandLoadShedding': 'on', 'momentaryMinutes': str(200 / 60)}
    ownLoc = _prepared(' with its own names', {**_record(model.TEST_OUTAGES), **files})
    own = _run(ownLoc, settings, cleared=('customers', 'customUserUpgrades'))
    # A study from before the caller had logs of its own still names itself and its file of log entries, which the run leaves alone.
    loc = _prepared(' for a caller', {**_record(model.TEST_OUTAGES), **files, 'input_callerLog.csv': 'log,text\nwarning,Line 9 is left out.\nnote,The hours are REopt\'s.\n'})
    data = _run(loc, {**settings, **CALLER, 'callerName': 'MicrogridUP', 'callerLogDataFileName': 'input_callerLog.csv'}, cleared=('customers', 'customUserUpgrades'))
    # The two logs hold the model's own entries alone, as many as with the model's own names.
    warnings, methods = _logged(loc)['warning'].tolist(), _methods(loc)
    assert len(warnings) == data['loggedWarnings'] == own['loggedWarnings'] and len(methods) == len(_methods(ownLoc)) and not any('MicrogridUP' in line or 'Line 9' in line or 'REopt' in line for line in methods + warnings)
    # Neither log has a name of the model's own but in the names of the inputs and of the upgraded circuit file.
    ownNames = re.compile(r'(?i)(existing|upgraded) circuit(?! file)|\bislands?\b(?! (load shedding|survival|file))')
    left = [(line, found.group()) for line in methods + warnings for found in [ownNames.search(line)] if found]
    assert not left, left
    assert any(line.startswith('Microgrids: 2 from input_islands.csv') for line in methods) and any(line.startswith('Microgrids, load shedding: Island Load Shedding is On, so a microgrid carries') for line in methods)
    assert ('Microgrids, loads outside them: a load outside every microgrid gets nothing from one, so it is out exactly as on the circuit without the microgrids.') in methods
    assert any('On the Microgrid tab each load has a weighted time, its time out when the outage happens on the circuit with the microgrids' in line for line in methods)
    # The numbers and the files are those of the run with the model's own names, but for the names of the options and the map's words.
    drop = ('fileNames', 'mapHtml')
    texts = lambda ob: re.sub(r'\ba microgrid', 'an island', json.dumps(ob).lower()).replace('microgrid', 'island')
    assert {k: texts(v) for k, v in data.items() if k not in drop} == {k: texts(v) for k, v in own.items() if k not in drop}, [k for k in own if k not in drop and texts(data[k]) != texts(own[k])]
    # The outages' file has the run's words in its explanations alone.
    told, ownTold = (pd.read_csv(Path(place, 'existing_vs_upgraded_outages.csv'), dtype=str, keep_default_na=False) for place in (loc, ownLoc))
    assert told.drop(columns='outage_time_explanation').equals(ownTold.drop(columns='outage_time_explanation')) and texts(told['outage_time_explanation'].tolist()) == texts(ownTold['outage_time_explanation'].tolist())
    assert any('Microgrid ' in text for text in told['outage_time_explanation'])
    for name in (model.RECORD_YEARS_FILE, model.LOAD_GROUPS_FILE, model.RECORD_LOADS_FILE, model.ISLAND_LOADS_FILE):
        assert Path(loc, name).read_bytes() == Path(ownLoc, name).read_bytes(), name
    # A cause reads in words on the page, and the data and the files keep its code.
    assert 'unknown' in data['statistics']['causes'] and any(o['cause'] == 'unknown' for o in data['outages']) and data['causeWords']['unknown'] == 'unknown outage cause'
    assert 'unknown outage cause' in {row['category'] for row in data['statistics']['existing']['byCause']} and 'unknown' in set(pd.read_csv(Path(loc, 'existing_vs_upgraded_outages.csv'))['cause'])
    assert not any('unknown outage cause' in Path(loc, name).read_text() for name in os.listdir(loc) if name.endswith('.csv'))
    # The metrics by group and by year agree with the run's other numbers.
    groups = data['reliabilityGroups']
    assert groups[0]['average'] == data['reliabilityMetrics'] and groups[0]['years'] == data['recordResults']['years'] and [g['loads'] for g in groups] == [r['loads'] for r in [{'loads': data['settings']['loads']}] + data['recordResults']['categories']]
    _groupsAddUp(groups, data['recordResults']['categories'], 3)
    # Loads out has every load with a sustained interruption, as many as the row's Customers out, and with the loads carried every load
    # the outage interrupts, each in one of the two columns.
    stretches = pd.read_csv(Path(loc, model.RECORD_INTERRUPTIONS_FILE), dtype={'outage_id': str})
    sustained = stretches[(stretches['kind'] != 'fed') & (stretches['duration_seconds'] > 200 + 1e-3)].groupby(['circuit', 'outage_id'])['load_name'].agg(set)
    carriedSome = 0
    for outage, record in zip(data['outages'], data['recordResults']['outages']):
        for circuit, name in (('existing', 'Existing circuit'), ('upgraded', 'Upgraded circuit')):
            row, longer = outage['results'][name], sustained.get((name, outage['outage_id']), set())
            out, carried = (row[key].split(', ') if row[key] else [] for key in ('loads_out', 'loads_carried_by_island'))
            assert longer <= set(out) and len(longer) == row['customers'], (outage['outage_id'], name)
            assert sorted(out + carried) == record[circuit]['loads'] and set(carried) <= set(record[circuit]['carried_loads'])
            carriedSome += len(carried)
    assert carriedSome > 0 and set(pd.read_csv(Path(loc, 'existing_vs_upgraded_outages.csv')).columns[-3:]) == {'loads_out', 'loads_carried_by_island', 'outage_time_explanation'}
    _timesInSeconds(loc, data)
    # The map's legend words name the caller's island, which the map's code reads whatever the word is.
    restoration = Path(loc, model.RESTORATION_UPGRADED_FILE).read_text()
    assert 'by microgrid, until repair' in restoration and 'by island' not in restoration and set(pd.read_csv(Path(loc, model.EQUIPMENT_NEW_FILE))['label']) == {'Microgrid'}
    assert 'by .+?(?:, then out' in Path(omf.omfDir, 'static', 'geoJsonMap', 'v3', 'outageResilienceColorModal.js').read_text()
    # The page shows the caller's sections alone, in the page's order, with the caller's names as their one source.
    titles = lambda text: [title for title in re.findall(r'<p class="reportTitle[^>]*>([^<]*)</p>', text)]
    page, ownPage = __neoMetaModel__.renderTemplate(loc), __neoMetaModel__.renderTemplate(ownLoc)
    assert titles(page) == ['Restoration times', 'Reliability metrics', 'Outage timeline', 'Outage log'] and 'id="logsLine"' in page and 'name="inputForm"' not in page and 'id="npvChart"' not in page
    # The Annual cost reduction by upgrade section has its chart above its table, and neither is on the caller's page.
    assert 0 < ownPage.index('id="costReductionChart"') < ownPage.index('id="avoidedCostTable"') and 'id="costReductionChart"' not in page
    assert titles(ownPage) == ['Model Input', '', 'Annual outage costs', 'Annual cost reduction by upgrade', 'Equipment and upgrade locations', 'Restoration times', 'Reliability metrics', 'Outage timeline', 'Outage log',
        'New backup generators', 'Protection zones', 'Bill of materials', 'Raw Input and Output Files']
    assert '"theUpgraded": "the circuit with the microgrids"' in page and 'SHOW_DOLLARS = false, TIMELINE_COLORS = "circuit";' in page and '"theUpgraded": "the upgraded circuit"' in ownPage and 'SHOW_DOLLARS = true, TIMELINE_COLORS = "cause";' in ownPage
    template = Path(omf.omfDir, 'models', model.modelName + '.html').read_text()
    code = re.sub(r'(?s)<!--.*?-->|/\*.*?\*/|{#.*?#}', '', re.sub(r'(?m)^\s*//.*$', '', template))
    assert not re.findall(r'(?i)(?:existing|upgraded) circuit', code), re.findall(r'(?i).{40}(?:existing|upgraded) circuit', code)
    # The page's own tooltips, the third entry of a column's header, the metrics' texts and OUTAGE_TIPS, name no source and hold no
    # formula, and the units are in the cells, not in the headings.
    script = code[code.index('var OUTAGE_TIPS'):]
    tips = re.findall(r"\['[^']+', (?:true|false), '((?:[^'\\\\]|\\\\.)*)'", script) + re.findall(r"\w+: '((?:[^'\\\\]|\\\\.)*)'", script[:script.index('};')]) + re.findall(r"\d, '((?:[^'\\\\]|\\\\.)*)'\]", script)
    assert len(tips) > 50 and all(_plainTip(tip) for tip in tips), (len(tips), [tip for tip in tips if not _plainTip(tip)])
    # MAIFI_E's text has the caller's word for an island in it, so its parts are read one by one.
    maifi = re.search(r"\['maifi', .*?, \d, '(.*)'\]", script).group(1).split("' + NAMES.anIsland + '")
    assert len(maifi) == 2 and maifi[1].startswith(' or a backup generator carries the customer and runs out. ') and all(_plainTip(tip) for tip in maifi), maifi
    assert not re.findall(r'(?i)customer-minutes|outage minutes|click to sort', code) and not re.findall(r"\['[^']*\((?:hours|min|minutes)\)'", script)
    # Until a run has finished the form shows, so that the model can be run.
    assert titles(model.template.render(allInputDataDict={**model.defaultInputs(), **CALLER}, allOutputDataDict=None, modelStatus='stopped', modelName=model.modelName)) == ['Model Input']
    # The page as one file, with the same sections, without omf's header, form, scripts and buttons, and with links to the logs beside it.
    path = model.writeStandalonePage(loc)
    text = path.read_text()
    assert path == Path(loc, 'standalone_page.html') and titles(text) == titles(page) and 'var FILES_BASE = "";' in text and 'plotly.js v2.35.3' in text
    for part in ('id="header"', 'Open Modeling Framework', '/static/', 'jquery-1.9.1', 'name="inputForm"', 'id="runButton"', 'id="deleteButton"', 'currentUser', 'rawOutput"'):
        assert part not in text.replace(json.dumps(data['mapHtml'])[1:-1], '') or part == '/static/' and '="/static/' not in text, part
    # In another folder the links follow the way to the model's folder, or the address given, and plotly comes from its own address.
    elsewhere = Path(runsDir(), 'pages', 'tab.html')
    elsewhere.parent.mkdir(exist_ok=True)
    text = model.writeStandalonePage(loc, elsewhere, plotlySource='../plotly.js').read_text()
    assert f'var FILES_BASE = "../admin/{Path(loc).name.replace(" ", "%20")}/";' in text and '<script type="text/javascript" src="../plotly.js"></script>' in text and 'plotly.js v2.35.3' not in text
    assert 'var FILES_BASE = "/data/run/";' in model.writeStandalonePage(loc, elsewhere, linkBase='/data/run').read_text()
    # The line at the top names the model's two logs, and a page given the caller's own logs has them for its second line, escaped. The
    # model's own page and a page without them have the model's line alone. A wrong callerLogs leaves the page as it is.
    logs = {'name': '</script><b>MGU', 'warningCount': 2, 'warnings': 'pages/warnings.csv', 'workflow': 'pages/workflow.csv'}
    callerData = lambda text: [json.loads(found) for found in re.findall(r'var callerLogs = (.*);', text)]
    assert callerData(ownPage) == callerData(page) == callerData(text) == [] and all("logsText('outageResilience', out['loggedWarnings'], fileLink('outageResilience_log_warnings.csv'), fileLink('outageResilience_log_workflow.csv'))" in t
        for t in (ownPage, page, text)) and (model.WARNINGS_LOG_FILE, model.METHODS_LOG_FILE) == ('outageResilience_log_warnings.csv', 'outageResilience_log_workflow.csv')
    text = model.writeStandalonePage(loc, elsewhere, callerLogs=logs).read_text()
    assert callerData(text) == [{'name': '</script><b>MGU', 'warningCount': 2, 'warnings': {'address': 'pages/warnings.csv', 'file': 'warnings.csv'}, 'workflow': {'address': 'pages/workflow.csv', 'file': 'workflow.csv'}}]
    assert '</script><b>MGU' not in text
    _raises('callerLogs has the address of a warnings file', model.writeStandalonePage, loc, elsewhere, callerLogs={**logs, 'warningCount': 0})
    assert elsewhere.read_text() == text
    # A page without a map leaves the map page out, and input and files never show in a page of its own.
    inputs = _runInputs(loc)
    Path(loc, 'allInputData.json').write_text(json.dumps({**inputs, 'shownSections': 'input files npv'}))
    text = model.writeStandalonePage(loc, elsewhere).read_text()
    assert titles(text) == [''] and '"mapHtml"' not in text
    Path(loc, 'allOutputData.json').unlink()
    _raises('has no results to write a page of. Run the model first.', model.writeStandalonePage, loc)
    for name in (loc, ownLoc):
        shutil.rmtree(name, ignore_errors=True)


def _testLogFiles(workDir):
    ''' The two logs of a run, on the small circuit with a recloser of its own at its head and no generation. A run with a warning
	writes the warnings log, the next one in the same folder without any takes it away, and the workflow log is always there. '''
    recloser = {'!CMD': 'new', 'object': 'recloser.r_main', 'monitoredobj': 'line.l_main', 'monitoredterm': '1', 'phasetrip': '100', 'groundtrip': '100', 'phasefast': 'a', 'phasedelayed': 'd', 'groundfast': 'a',
        'grounddelayed': 'd'}
    tree = [ob for ob in copy.deepcopy(SMALL_TREE) if not ob['object'].startswith('generator.')] + [recloser]
    header, first = ','.join(model.OUTAGE_COLUMNS) + '\n', '1,equipment,2021-03-05 10:30,2021-03-05 15:30,l_main,overhead_line\n2,equipment,2023-03-05 10:30,2023-03-05 15:30,l_in,overhead_line\n'
    loc = _prepared(' with and without warnings', {model.DEFAULT_OUTAGES: header + first + '3,equipment,2023-03-05 12:30,2023-03-05 16:30,sw_deep,switch\n', model.DEFAULT_ISLANDS: SMALL_ISLANDS,
        model.DEFAULT_ISLAND_HOURS: _islandHours(['MG', 'Deep'])})
    os.remove(pJoin(loc, model.DEFAULT_FEEDER + '.omd'))
    dss = workDir / 'logs.dss'
    dssConvert.treeToDss([{'!CMD': 'clear'}] + tree + [{'!CMD': 'set', 'voltagebases': '[12.47]'}, {'!CMD': 'calcvoltagebases'}, {'!CMD': 'solve'}]
        + [{'!CMD': 'setbusxy', 'bus': bus, 'x': str(-93.6 + i / 1000), 'y': '42.0'} for i, bus in enumerate(('src', 'b1', 'b2', 'b3', 'b4'))], str(dss))
    dssConvert.dssToOmd(str(dss), pJoin(loc, 'small.omd'), RADIUS=0.0004)
    run = lambda: _run(loc, {'feederName1': 'small', 'defaultModelUpgrades': 'off'}, cleared=('customers', 'customUserUpgrades'))
    overlapLine = lambda: next(line for line in _methods(loc) if line.startswith('Overlapping outages: '))
    data = run()
    # The two outages at one time are one group, on both circuits a warning each.
    assert data['loggedWarnings'] == 2 and all('Outages 2 and 3 overlap in time' in w for w in _logged(loc)['warning']) and model.WARNINGS_LOG_FILE in data['fileNames']
    assert overlapLine() == ('Overlapping outages: 1 group, each evaluated as one outage. Where the outages of a group put a load out at overlapping times, that is one interruption, which counts once, in the outage that cut the load off first. '
        'Outages that are not in one group count apart, even when one starts just as another ends, so a load that both put out has two interruptions.')
    assert any(line.startswith('Islands, a failure inside during cover: while an overlapping outage inside the island keeps its loads out, the hours run on.') for line in _methods(loc))
    assert any(line.startswith('Islands, takeover and hours: the loads an island acts for are out for 10 seconds, a momentary interruption, as with a generator') for line in _methods(loc))
    Path(loc, model.DEFAULT_OUTAGES).write_text(header + first)
    data = run()
    assert data['loggedWarnings'] == 0 and not Path(loc, model.WARNINGS_LOG_FILE).exists() and model.WARNINGS_LOG_FILE not in data['fileNames'] and model.METHODS_LOG_FILE in data['fileNames']
    assert overlapLine() == 'Overlapping outages: none. Outages count apart, even when one starts just as another ends, so a load that both put out has two interruptions.'
    assert 'logsText(' in __neoMetaModel__.renderTemplate(loc) and model.writeStandalonePage(loc).is_file()
    shutil.rmtree(loc, ignore_errors=True)


def _testIslandGeneration(workDir):
    ''' The warning on generation already in the circuit leaves out what lies inside an island, on the small circuit. '''
    loc = _prepared(' with generation in an island', {
        model.DEFAULT_OUTAGES: ','.join(model.OUTAGE_COLUMNS) + '\n1,equipment,2023-03-05 10:30,2023-03-05 15:30,l_main,overhead_line\n',
        model.DEFAULT_ISLANDS: SMALL_ISLANDS, model.DEFAULT_ISLAND_HOURS: _islandHours(['MG', 'Deep'])})
    os.remove(pJoin(loc, model.DEFAULT_FEEDER + '.omd'))
    dss = _written(workDir / 'small.dss', '')
    dssConvert.treeToDss([{'!CMD': 'clear'}] + copy.deepcopy(SMALL_TREE) + [{'!CMD': 'set', 'voltagebases': '[12.47]'}, {'!CMD': 'calcvoltagebases'}, {'!CMD': 'solve'}], str(dss))
    dssConvert.dssToOmd(str(dss), pJoin(loc, 'small.omd'), RADIUS=0.0004)
    data = _run(loc, {'feederName1': 'small', 'defaultModelUpgrades': 'off'}, cleared=('customers', 'customUserUpgrades'))
    der = [w for w in _logged(loc)['warning'] if 'already in the circuit' in w]
    assert len(der) == 1 and der[0].startswith('1 generation or storage object(s) already in the circuit (gen_out) are not counted as backup power'), der
    assert data['reliabilityMetrics']['upgraded']['saidi'] < data['reliabilityMetrics']['existing']['saidi']
    shutil.rmtree(loc, ignore_errors=True)


def _testIslandGridlabd():
    ''' An island works on a GridLAB-D circuit, here Olin Barre Fault with the 51 loads behind the fuse R1203 as an island of
	2 hours. A 3-hour outage of a line above the fuse is carried for its first 2 hours, and one of a line behind the
	fuse, inside the island, is not. '''
    tree, _ = model.readCircuit(Path(omf.omfDir, 'static', 'publicFeeders', 'Olin Barre Fault.omd'))
    feeder = model.Feeder(tree, [])
    above = next(e for e in feeder.pathUp('line.r1203')[1:] if feeder.componentType(e) == 'overhead_line')
    behind = feeder.loadsBelowElement('line.r1203')
    loc = _prepared(' with an island on a GridLAB-D circuit', {
        model.DEFAULT_OUTAGES: ','.join(model.OUTAGE_COLUMNS) + f'\nabove,vegetation,2024-05-01 10:00,2024-05-01 13:00,{above},overhead_line\ninside,vegetation,2024-06-01 10:00,2024-06-01 13:00,17106,overhead_line\n',
        model.DEFAULT_ISLANDS: ISLANDS_HEADER + ''.join(f'mg,R1203,{feeder.label(load)}\n' for load in behind), model.DEFAULT_ISLAND_HOURS: _islandHours(['mg'])}, 'Olin Barre Fault')
    data = _run(loc, {'feederName1': 'Olin Barre Fault', 'defaultModelUpgrades': 'off'}, cleared=('customers', 'customUserUpgrades'))
    outages = {o['outage_id']: o for o in data['recordResults']['outages']}
    assert outages['above']['upgraded']['carried_loads'] == sorted(feeder.label(load) for load in behind) and outages['inside']['upgraded']['carried_loads'] == []
    # Each carried load is out for the takeover and the third hour in place of three hours.
    saved = outages['above']['existing']['customer_minutes'] - outages['above']['upgraded']['customer_minutes']
    assert abs(saved - len(behind) * (120 - 1 / 6)) < 1e-6 and outages['inside']['existing'] == outages['inside']['upgraded']
    assert 'by island' in Path(loc, model.RESTORATION_UPGRADED_FILE).read_text() and not Path(loc, model.UPGRADED_CIRCUIT_FILE).exists()
    shutil.rmtree(loc, ignore_errors=True)


# A small OpenDSS circuit whose results can be worked out by hand. The source bus feeds load_out through l_main, the switch
# sw_mg the loads load_crit and, past l_in, load_soft, and the switch sw_deep behind them load_deep and generation.
SMALL_TREE = [
    {'!CMD': 'new', 'object': 'circuit.small', 'bus1': 'src', 'basekv': '12.47', 'phases': '3'},
    {'!CMD': 'new', 'object': 'linecode.oh_3p', 'nphases': '3', 'r1': '0.3', 'x1': '0.4', 'units': 'mi'},
    *({'!CMD': 'new', 'object': f'line.{name}', 'bus1': a, 'bus2': b, 'phases': '3', 'linecode': 'oh_3p', 'length': '1000', 'units': 'ft', **({'switch': 'y'} if name.startswith('sw') else {})}
        for name, a, b in (('l_main', 'src', 'b1'), ('sw_mg', 'b1', 'b2'), ('l_in', 'b2', 'b3'), ('sw_deep', 'b3', 'b4'))),
    *({'!CMD': 'new', 'object': f'load.{name}', 'bus1': bus, 'phases': '3', 'kv': '12.47', 'kw': '10'} for name, bus in (('load_out', 'b1'), ('load_crit', 'b2'), ('load_soft', 'b3'), ('load_deep', 'b4'))),
    {'!CMD': 'new', 'object': 'generator.gen_deep', 'bus1': 'b4', 'phases': '3', 'kv': '12.47', 'kw': '10'},
    {'!CMD': 'new', 'object': 'generator.gen_out', 'bus1': 'b1', 'phases': '3', 'kv': '12.47', 'kw': '10'}]

# What the storage test runs in a process of its own, the model in the directory its argument names.
STORAGE_RUN = 'import sys; from omf.models import __neoMetaModel__; __neoMetaModel__.runForeground(sys.argv[1])'


def _testStorage(workDir):
    ''' A circuit with storage runs. OpenDSS's fault study crashes the process with an enabled Storage object, so the fault
	studies leave the circuit's storage out and the power flows keep it. The run is in a process of its own, so that a crash
	fails this test alone. The small circuit has one enabled storage object, one disabled, which is no concern, and a tie of
	its own, whose restoration makes the tie check and the second fault study solve it with the tie closed. '''
    tree = copy.deepcopy(SMALL_TREE) + [{**SMALL_TREE[3], 'object': 'line.tie_own', 'bus1': 'src', 'bus2': 'b4', 'enabled': 'false'}]
    pack = {'!CMD': 'new', 'object': 'storage.pack', 'bus1': 'b3', 'phases': '3', 'kv': '12.47', 'kwrated': '5', 'kwhrated': '20'}
    outcomes = {}
    for name, extra in (('without storage', []), ('with storage', [pack, {**pack, 'object': 'storage.spare', 'enabled': 'false'}])):
        loc = _prepared(' ' + name, {model.DEFAULT_OUTAGES: ','.join(model.OUTAGE_COLUMNS) + '\n1,equipment,2023-03-05 10:30,2023-03-05 15:30,sw_mg,switch\n',
            model.DEFAULT_CUSTOM_USER_UPGRADES: ','.join(model.CUSTOM_USER_UPGRADE_COLUMNS) + '\n1,,harden,b2,b3,\n'})
        for file in (model.DEFAULT_FEEDER + '.omd', model.DEFAULT_CUSTOMERS):
            os.remove(pJoin(loc, file))
        dss = workDir / 'storage.dss'
        dssConvert.treeToDss([{'!CMD': 'clear'}] + tree + extra + [{'!CMD': 'set', 'voltagebases': '[12.47]'}, {'!CMD': 'calcvoltagebases'}, {'!CMD': 'solve'}], str(dss))
        dssConvert.dssToOmd(str(dss), pJoin(loc, 'small.omd'), RADIUS=0.0004)
        Path(loc, 'allInputData.json').write_text(json.dumps({**_runInputs(loc), 'feederName1': 'small', 'defaultModelUpgrades': 'off', 'budget': ''}))
        # OpenDSS crashes when it is loaded in a folder that is gone, so the run starts in one that is there whatever ran before.
        ran = subprocess.run([sys.executable, '-c', STORAGE_RUN, loc], capture_output=True, text=True, cwd=runsDir())
        assert ran.returncode == 0 and not Path(loc, 'stderr.txt').exists(), (name, ran.returncode, ran.stdout[-2000:], ran.stderr[-2000:])
        outcomes[name] = (json.loads(Path(loc, 'allOutputData.json').read_text()), _methods(loc), _logged(loc)['warning'].tolist(), Path(loc, model.UPGRADED_CIRCUIT_FILE).read_text().lower())
        shutil.rmtree(loc, ignore_errors=True)
    (plain, plainMethods, plainWarnings, _), (stored, methods, warnings, written) = outcomes['without storage'], outcomes['with storage']
    # Both fault studies solved, the second with the tie closed too, and the results are the circuit's without storage.
    assert stored['reliabilityMetrics'] == plain['reliabilityMetrics'] and stored['expectedCosts'] == plain['expectedCosts']
    assert any(line.startswith('The second fault study solves') and 'tie_own from src to b4 closed with sw_deep open' in line for line in methods), [line for line in methods if 'second fault study' in line]
    study = lambda lines: next(line for line in lines if line.startswith('The fault study of the circuit as uploaded'))
    said = ' The circuit\'s 1 storage object is left out of this fault study and of the second one, and stays in every power flow.'
    assert study(methods).endswith(said) and study(methods).split(' The current each')[0] == study(plainMethods).split(' The current each')[0] and 'storage' not in study(plainMethods), study(methods)
    about = [w for w in warnings if 'left out of the fault studies' in w]
    assert len(about) == 1 and about[0].startswith('1 storage object of the circuit (pack) is left out of the fault studies, since OpenDSS\'s fault study cannot run with storage.'), about
    assert not any('storage object of' in w for w in plainWarnings) and 'storage.pack' in written and 'edit object=storage' not in written



# The objects that one test hands to the ones after it, each made once, by the test that checks it when there is one, and kept for every
# test that needs it, so that each test passes alone and in any order.
@functools.cache
def workDir():
    ''' The folder of the files the unit tests write, made on first use and removed after the last test (tearDownModule). '''
    return Path(tempfile.mkdtemp(prefix='outageResilience_test_'))


@functools.cache
def runsDir():
    ''' The folder of the full runs' model folders (_runPlace), made on first use and removed after the last test (tearDownModule). '''
    return Path(tempfile.mkdtemp(prefix='outageResilience_runs_'))


def tearDownModule():
    ''' Remove the folders the tests made. '''
    for made in (workDir, runsDir):
        if made.cache_info().currsize:
            shutil.rmtree(made(), ignore_errors=True)


@functools.cache
def circuits():
    ''' The bundled iowa240 circuit as an OpenDSS tree, and three Feeders of it with the tests' protection (_protected), the circuit as
    it is, with a normally open tie of its own (TEST_TIE) and with five times the load on lateral l_3107_3108, made together. '''
    tree = dssConvert.omdToTree(str(Path(omf.omfDir, 'static', 'publicFeeders', model.DEFAULT_FEEDER + '.omd')))
    feeder = _protected(tree)
    tied = _protected(tree + [{**TEST_TIE, 'enabled': 'false'}])
    heavy = _protected(_edited(tree, {f'load.{l}': {'kw': str(5 * float(feeder.loads[l]['ob']['kw']))} for l in feeder.loadsBelowElement('line.l_3107_3108')}))
    return tree, feeder, tied, heavy


def tree():
    ''' The bundled iowa240 circuit as an OpenDSS tree (circuits). '''
    return circuits()[0]


def feeder():
    ''' The tests' Feeder of iowa240 with the tests' protection (circuits). '''
    return circuits()[1]


def tied():
    ''' The tests' Feeder with a normally open tie of its own (circuits). '''
    return circuits()[2]


def heavy():
    ''' The tests' Feeder with five times the load on lateral l_3107_3108 (circuits). '''
    return circuits()[3]


@functools.cache
def withDer():
    ''' The Feeder with generation already in the circuit, which the circuit's test returns (_testCircuit). '''
    return _testCircuit(tree(), feeder())


@functools.cache
def customers():
    ''' The tests' customers, which the customers' test returns (_testCustomers). '''
    return _testCustomers(feeder(), workDir())


@functools.cache
def history():
    ''' The 13-outage test record's outages, which the outages' test returns (_testOutages). '''
    return _testOutages(feeder(), workDir())


@functools.cache
def costs():
    ''' The cost models of the form's defaults for the tests' customers (buildCosts). '''
    return model.buildCosts(model.readInputs(model.defaultInputs()), customers(), feeder())


@functools.cache
def candidates():
    ''' The tests' candidate upgrades by name, which the candidates' test returns (_testCandidates). '''
    return _testCandidates(feeder(), tied(), heavy(), customers(), history(), workDir())


@functools.cache
def remoteTie():
    ''' The tests' tie with the remote control of its switch and of cb_202 and cb_203 (TEST_REMOTE_TIE), for the tests of a tie
    installed as a custom user upgrade. '''
    return _candidates(feeder(), workDir(), TEST_REMOTE_TIE)['custom user upgrade 1']


@functools.cache
def zonesAndBeyond():
    ''' The protection zones' extent engine and the loads beyond cb_202, which the extent's test returns (_testExtent). '''
    return _testExtent(feeder(), tied(), candidates(), workDir())


def zones():
    ''' The protection zones' extent engine (zonesAndBeyond). '''
    return zonesAndBeyond()[0]


def beyond():
    ''' The loads beyond cb_202 (zonesAndBeyond). '''
    return zonesAndBeyond()[1]


class PartTests(unittest.TestCase):
    ''' The tests of each part of the model, most of them on iowa240 with the tests' protection. '''

    def test_inputs(self):
        _testInputs()

    def test_caller_inputs(self):
        _testCallerInputs(workDir())

    def test_helpers(self):
        _testHelpers()

    def test_circuit(self):
        withDer()

    def test_commands(self):
        _testCommands(workDir())

    def test_switch_controls(self):
        _testSwitchControls(workDir())

    def test_like(self):
        _testLike(workDir())

    def test_sources(self):
        _testSources()

    def test_gridlabd(self):
        _testGridlabd()

    def test_protected_dss(self):
        _testProtectedDss()

    def test_protection(self):
        _testProtection(workDir())

    def test_second_study(self):
        _testSecondStudy(workDir())

    def test_written_circuits(self):
        _testWrittenCircuits(workDir())

    def test_customers(self):
        customers()

    def test_outages(self):
        history()

    def test_topology(self):
        _testTopology(feeder(), heavy())

    def test_candidates(self):
        candidates()

    def test_custom_kinds(self):
        _testCustomKinds(feeder(), history(), workDir())

    def test_ties(self):
        _testTies(feeder(), tied(), customers(), history(), candidates(), remoteTie())

    def test_extent(self):
        zonesAndBeyond()

    def test_costs(self):
        _testCosts(feeder(), customers(), history(), costs(), workDir())

    def test_backup(self):
        _testBackup(feeder(), withDer(), customers(), candidates(), zones(), costs())

    def test_evaluator(self):
        _testEvaluator(feeder(), customers(), history(), candidates(), zones(), costs(), beyond(), remoteTie())

    def test_rounded_times(self):
        _testRoundedTimes(feeder(), customers())

    def test_effects(self):
        _testEffects(feeder(), tied(), customers(), history(), candidates(), zones(), costs(), beyond(), workDir())

    def test_shortcut(self):
        _testShortcut(feeder(), tied(), customers(), candidates(), costs(), workDir())

    def test_search_rules(self):
        _testSearchRules(feeder(), customers(), history(), candidates(), zones(), costs(), remoteTie(), workDir())

    def test_page_tables(self):
        _testPageTables(feeder(), customers(), history(), zones(), costs())

    def test_island_files(self):
        _testIslandFiles(workDir())

    def test_islands(self):
        _testIslands(workDir())

    def test_momentary_islands(self):
        _testMomentaryIslands(workDir())

    def test_record_results(self):
        _testRecordResults(workDir())

    def test_explanations(self):
        _testExplanations(feeder(), tied(), customers(), costs(), workDir())


class ModelRunTests(unittest.TestCase):
    ''' Full model runs through omf's framework, each in a model folder of its own under a temporary folder (runsDir). '''

    def test_default_model_upgrade_runs(self):
        _testDefaultModelUpgradeRuns()

    def test_user_runs(self):
        _testUserRuns()

    def test_combined_runs(self):
        _testCombinedRuns()

    def test_working_directory(self):
        _testWorkingDirectory()

    def test_under_floor_runs(self):
        _testUnderFloorRuns()

    def test_no_upgrades_error(self):
        _testNoUpgradesError()

    def test_removed_files(self):
        _testRemovedFiles()

    def test_command_run(self):
        _testCommandRun(workDir())

    def test_source_voltage(self):
        _testSourceVoltage()

    def test_source_run(self):
        _testSourceRun(workDir())

    def test_storage(self):
        _testStorage(workDir())

    def test_island_runs(self):
        _testIslandRuns()

    def test_caller_run(self):
        _testCallerRun()

    def test_log_files(self):
        _testLogFiles(workDir())

    def test_island_generation(self):
        _testIslandGeneration(workDir())

    def test_island_gridlabd(self):
        _testIslandGridlabd()


if __name__ == '__main__':
    unittest.main()
