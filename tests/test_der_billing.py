import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from omf.models import derUtilityCost as der, wteFeasibility as wte


class BillingTests(unittest.TestCase):
    def bill(self, model, load, generation, tariff, *, charge=None, **options):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder)
            model.new(path)
            inputs = json.loads((path / 'allInputData.json').read_text())
            inputs.update(useWholesaleJSONBool=bool(tariff), enableBESS='Yes' if charge is not None else 'No',
                          fossilGenerator='Yes', load_type_ac='0', load_type_hp='0', load_type_wh='0')
            inputs.update(options)
            np.savetxt(path / inputs['demandCurveDataFileName'], load)
            (path / inputs['wholesaleRateStructureDataFileName']).write_text(json.dumps(tariff))
            result = {'Messages': {'errors': []},
                      'Generator': {'electric_to_load_series_kw': generation.tolist()},
                      'ElectricUtility': {'electric_to_load_series_kw': (load - generation).tolist()}}
            if charge is not None:
                result['ElectricStorage'] = {'storage_to_load_series_kw': [0] * 8760, 'soc_series_fraction': [0] * 8760}
                result['ElectricUtility']['electric_to_storage_series_kw'] = charge.tolist()

            def solve(*args, **kwargs):
                (path / 'results.json').write_text(json.dumps(result))

            with patch.object(model.reopt_jl, 'run_reopt_jl', side_effect=solve), \
                    patch.object(model.go.Figure, 'write_html'):
                return model.work(path, inputs)

    def test_hour_crossing_a_tier_boundary_is_split_and_february_resets(self):
        load = np.zeros(8760)
        load[[0, 1, 744]] = [9, 6, 9]
        schedule = [[0] * 24] * 12
        tariff = dict(energyweekdayschedule=schedule, energyweekendschedule=schedule,
                      energyratestructure=[[{'max': 10, 'rate': .10}, {'rate': .30}]])
        for model in (der, wte):
            with self.subTest(model=model.modelName):
                bill = self.bill(model, load, np.zeros(8760), tariff)
                self.assertAlmostEqual(bill['monthlyEnergyConsumptionCost'][0], 10 * .10 + 5 * .30)
                self.assertAlmostEqual(bill['monthlyEnergyConsumptionCost'][1], 9 * .10)
