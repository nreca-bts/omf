"""The scratch Pirate Weather helper takes its key from the environment, like omf.solvers.weather."""
import ast
import os
import re
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

# omf/scratch is not part of the installed package, so read the script from the repository these tests belong to.
SCRIPT = Path(__file__).resolve().parents[1] / 'omf' / 'scratch' / 'weatherTesting' / 'forecastFuncs.py'


def load_forecast():
    '''Define pirateWeatherForecast without running the script's live National Weather Service request.'''
    tree = ast.parse(SCRIPT.read_text())
    keep = [node for node in tree.body if isinstance(node, (ast.Import, ast.ImportFrom))
            or (isinstance(node, ast.Assign) and getattr(node.targets[0], 'id', None) == '_key_pirateweather')
            or (isinstance(node, ast.FunctionDef) and node.name == 'pirateWeatherForecast')]
    namespace = {}
    exec(compile(ast.Module(keep, type_ignores=[]), str(SCRIPT), 'exec'), namespace)
    return namespace


class ScratchWeatherKeyTests(unittest.TestCase):
    def test_script_holds_no_key(self):
        self.assertIsNone(re.search(r'''['"][A-Za-z0-9]{24,}['"]''', SCRIPT.read_text()))

    def test_key_comes_from_the_environment_or_the_caller(self):
        response = Mock(status_code=200)
        response.json.return_value = {}
        with patch.dict(os.environ, PIRATE_WEATHER_API_KEY='from-env'):
            script = load_forecast()
        with patch.object(script['requests'], 'get', return_value=response) as get:
            script['pirateWeatherForecast'](0, 42, -71)
            self.assertIn('/forecast/from-env/', get.call_args.args[0])
            script['pirateWeatherForecast'](0, 42, -71, api_key='from-caller')
            self.assertIn('/forecast/from-caller/', get.call_args.args[0])
        with patch.dict(os.environ, PIRATE_WEATHER_API_KEY=''):
            script = load_forecast()
        with patch.object(script['requests'], 'get') as get:
            with self.assertRaisesRegex(Exception, 'PIRATE_WEATHER_API_KEY'):
                script['pirateWeatherForecast'](0, 42, -71)
            get.assert_not_called()


if __name__ == '__main__':
    unittest.main()
