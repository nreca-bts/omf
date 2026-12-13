"""Run a single-bus hosting capacity check on the bundled secondary feeder."""
from pathlib import Path
from tempfile import TemporaryDirectory

import omf
from omf.solvers import opendss
from omf.solvers.opendss import dssConvert


def secondary_capacity():
    feeder = Path(omf.omfDir, 'static', 'examples', 'hosting-capacity', 'nreca-secondary-feeder.omd')
    with TemporaryDirectory() as directory:
        circuit = Path(directory) / 'secondary.dss'
        dssConvert.treeToDss(dssConvert.omdToTree(feeder), circuit)
        return opendss.hosting_capacity_all(FNAME=circuit, BUS_LIST=['bussec7_01'])


if __name__ == '__main__':
    bridgewater = Path(__file__).with_name('bridgewater_latestandgreatest.dss')
    if bridgewater.exists():
        print(opendss.hosting_capacity_all(FNAME=bridgewater, BUS_LIST=['20001525']))
    else:
        print(secondary_capacity())
