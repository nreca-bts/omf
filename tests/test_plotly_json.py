import json
import unittest

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.utils import PlotlyJSONEncoder

from omf.models.__neoMetaModel__ import plotlyJson


class PlotlyJsonTests(unittest.TestCase):
    '''Saved figures keep plain lists, which Python code can read back. plotly.js 2.35.3 on the model pages reads lists and
    base64 typed arrays alike.'''

    def test_a_figure_keeps_its_numbers_as_lists(self):
        fig = px.bar(pd.DataFrame({'bus': ['a', 'b', 'c'], 'kW': [10.5, 2.25, 7.0]}), x='bus', y='kW')
        fig.add_trace(go.Scatter(x=pd.date_range('2024-01-01', periods=3, freq='h'), y=np.array([1, 0, -1], dtype='int8')))
        written = plotlyJson(fig)
        self.assertNotIn('bdata', written)
        data = json.loads(written)['data']
        self.assertEqual(data[0]['y'], [10.5, 2.25, 7.0])
        self.assertTrue(data[1]['x'][1].startswith('2024-01-01T01:00:00'))
        self.assertEqual(data[1]['y'], [1, 0, -1])
        self.assertEqual(json.loads(written)['layout'], json.loads(json.dumps(fig.layout, cls=PlotlyJSONEncoder)))

    def test_anything_else_is_written_as_before(self):
        for ob in ({}, None, [go.Scatter(x=np.arange(3))], go.Layout(title='t')):
            self.assertEqual(plotlyJson(ob), json.dumps(ob, cls=PlotlyJSONEncoder))


if __name__ == '__main__':
    unittest.main()
