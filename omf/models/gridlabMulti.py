"""Legacy imports and the original two-feeder example. All analysis lives in solarEngineering."""
from omf.models.solarEngineering import *
from omf.models.solarEngineering import _newComparisonInputs as preNew, newComparison as new

hidden = True


def _tests():
	"""Check the original comparison example against each feeder's raw GridLAB-D collector."""
	from tempfile import TemporaryDirectory
	with TemporaryDirectory() as tmp:
		study = Path(tmp, 'comparison')
		assert new(study)
		runForeground(study, test_mode=True)
		out = json.loads((study / 'allOutputData.json').read_text())
		assert not out['failures'], out['failures']
		assert out['numOfFeeders'] == 2
		for i in (1, 2):
			name = out['feederName' + str(i)]
			case = out['feeder_' + name]
			raw = gridlabd.anaDataTree(str(study / name), lambda key: key.startswith('SwingKids_'))
			stamps = next(iter(raw.values()))['# property.. timestamp']
			assert case['billing']['stamps'] == stamps
			assert case['chartStart'] == stamps[0]
			assert case['billing']['watts'] == vecSum(*(gridlabd.swingPower(series) for series in raw.values()))
		assert 'Cost Benefit Analysis' in renderTemplate(str(study))
