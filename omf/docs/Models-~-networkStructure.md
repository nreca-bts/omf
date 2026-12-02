## Introduction

This model is experimental and is hidden from the OMF's New Model menu.

The networkStructure model asks whether a feeder's recorded connectivity is consistent with where its nodes are and with a snapshot of node voltages. It builds a minimum spanning tree that connects the nodes by shortest map distance, and another that connects them by smallest voltage difference, and compares each with the feeder's actual topology. It can also train a support vector machine (SVM) to predict which node pairs are connected. It is a research prototype for GIS and connectivity data checks on small feeders.

The model reads the feeder file directly and does not run a power flow. It uses pandas and a hand-written implementation of Prim's minimum spanning tree algorithm, scikit-learn for the SVM, and networkx with matplotlib for the graphs.

## Walkthrough

### Running the example

1. Create the model. Because it is hidden, it is not offered in the New Model menu; a logged-in user can create it directly with a POST request to `/newModel/networkStructure/<name>`. The server rejects POST requests without the session's CSRF token; the simplest way to send one is to run `post_to_url('/newModel/networkStructure/<name>')` in the browser console on the OMF home page, which adds the token.
2. The new model is filled with an example:
   - Feeder: the IEEE 37-node test feeder, copied from `omf/static/publicFeeders/ieee37nodeFaultTester.omd`.
   - Voltage Data: `omf/static/testFiles/smartswitch_volt1.csv`, one voltage snapshot for the feeder's nodes, stored in the model as `input_voltage.csv`.
   - Training Data: `omf/static/testFiles/smartswitch_training.csv`, stored as `input_training.csv`. Its single training case is the same feeder and voltage file.
   - Use Distance?, Use Voltage? and Use Support Vector Machine? all set to Yes.
3. Click **Run Model**. The stored automated-test run of this example (in `omf/data/Model/admin/Automated Testing of networkStructure/`) reports Distance Test Passed, Voltage Test Passed, Distance Percent Similar 83 and Voltage Percent Similar 63, and SVM accuracy 0.971, precision 0.441 and recall 0.417.

### Inputs

All inputs are under **Model Specifications**.

| Input | Default | Units | Description |
|---|---|---|---|
| Feeder (`feederName1`, Open Editor button) | ieee37nodeFaultTester | - | The feeder to check. Nodes are objects of type node, load, capacitor, meter, triplex_node and triplex_meter. Connections are underground, overhead and triplex lines, switches, reclosers, transformers and fuses. |
| Voltage Data (.csv file) (stored as `input_voltage.csv`, named in `voltageDataFileName`; name shown in `voltageFileName`) | smartswitch_volt1.csv | volts | One complex voltage per phase for each node of the feeder. Format below. |
| Training Data (.csv file) (stored as `input_training.csv`, named in `trainingDataFileName`; name shown in `trainingFileName`) | smartswitch_training.csv | - | List of feeder and voltage files on the server to train the SVM. Format below. Read only when Use Support Vector Machine? is Yes. |
| Use Distance? (`useDist`) | Yes (`True`) | - | Build the distance spanning tree. If No, the Distance Test shows Failed and Distance Percent Similar shows 0. |
| Use Voltage? (`useVolt`) | Yes (`True`) | - | Build the voltage spanning tree. If No, the Voltage Test shows Failed and Voltage Percent Similar shows 0. At least one of Use Distance? and Use Voltage? must be Yes. |
| Use Support Vector Machine? (`useSVM`) | Yes (`True`) | - | Train an SVM on the training cases and test it on this feeder. See Limitations: No does not currently work. |

### Input file formats

**Voltage Data (.csv).** One row per node, with a leading unnamed index column (as written by pandas `to_csv`) followed by these columns:

- `node_name`: the node's name exactly as in the feeder.
- `voltA_real`, `voltA_imag`, `voltB_real`, `voltB_imag`, `voltC_real`, `voltC_imag`: real and imaginary parts of each phase voltage, in volts. Use 0.0 for phases a node does not have.

The file must have exactly these eight columns. Nodes that are not connected to anything in the feeder are dropped; feeder nodes missing from the file are added with zero voltages when Use Distance? is Yes. The start of the example file `omf/static/testFiles/smartswitch_volt1.csv`:

```
,node_name,voltA_real,voltA_imag,voltB_real,voltB_imag,voltC_real,voltC_imag
0,SwingNode781,2504.88,-1446.193142,-2504.88,-1446.193142,-44.88,2814.651844
11,load701,2465.365229,-1430.4221949999999,-2486.407123,-1423.875845,-23.289765,2776.341739
12,load712,2441.1926359999998,-1419.616675,-2473.368726,-1409.830228,-11.592338999999999,2751.5078120000003
```

**Training Data (.csv).** Columns `omd_path` and `csv_path`, one row per training case. Each value is a path that starts with `/` and is relative to the OMF package folder (`omf/`) on the server. The files must already be on the server; they cannot be uploaded through this form. The voltage file must use the Voltage Data format above. The example file `omf/static/testFiles/smartswitch_training.csv`:

```
omd_path,csv_path
/static/publicFeeders/ieee37nodeFaultTester.omd,/static/testFiles/smartswitch_volt1.csv
```

### Outputs

1. **Actual Connectivity Graph.** Image of the spanning tree of the feeder's actual connections.
2. **Distance Connectivity Graph (generated solely with distance data).** Image of the actual tree with the distance spanning tree's edges added. Where the two trees differ, the extra edges form loops.
3. **Voltage Connectivity Graph.** The same, for the voltage spanning tree.

   All three images also include any parent-child links and recloser connections found in the feeder. The three graphs use an automatic (Kamada-Kawai) layout, not map coordinates. All edges are drawn in the same dashed style, so actual and inferred edges cannot be told apart by color or style; look for loops instead. Node name labels are drawn at a 0.25-point font size, so names are not readable in the images.
4. **Connectivity Tests and Accuracy.**
   - Distance Test and Voltage Test: Passed or Failed, from the randomness check described under Methodology.
   - Distance Percent Similar and Voltage Percent Similar: the percentage of the actual tree's edges that also appear in the inferred tree, truncated to a whole number.
5. **Support Vector Machine Results.** Accuracy, Precision and Recall of the SVM's predictions over all node pairs of this feeder. Because almost all node pairs are unconnected, accuracy is high even for weak predictions; precision and recall are more informative.
6. **Raw Input and Output Files.** Download links for the model's files, including `nodes.csv`, `nodes1.csv`, `connectivity.csv`, `volt2.csv`, `statsCalc.html`, `svmCalc.html` and the three graph images.

## Methodology

1. **Collect data.**
   - Node coordinates come from the OMF's GeoJSON conversion of the feeder.
   - The actual connections come from the `from` and `to` fields of the connection objects listed under Inputs.
   - Nodes with no connection are dropped. The remaining nodes are sorted by name and numbered.
2. **Build three complete weighted graphs** over the nodes:
   - Distance: straight-line distance between node coordinates, in the feeder's coordinate units (degrees for a feeder with geographic coordinates; plain map units for `ieee37nodeFaultTester`).
   - Voltage: for each pair of nodes, the sum over phases A, B and C of the magnitude of the complex voltage difference.
   - Actual: weight 1 for pairs that are connected in the feeder, 100 otherwise.

   Pairs with zero distance or zero voltage difference are treated as having no edge.
3. **Find a minimum spanning tree** of each graph with Prim's algorithm, starting from the first node in name order.
4. **Percent Similar** = 1 - (number of actual-tree edges not found in the inferred tree) / (number of actual-tree edges). Edges are compared as ordered pairs, so an edge found in the opposite direction counts as a miss.
5. **Test.** With n nodes and k = floor(n x Percent Similar) edges matched, the test passes when the sum over i = 0 to n - k - 1 of (n - i)^i / n^(n-2) is below 3 x 10^-7. The code describes this as a 5-sigma check that the match is not random.
6. **SVM.**
   - Each ordered node pair is one sample. Its two features are whether the pair is in the distance tree and whether it is in the voltage tree; its label is whether the pair is in the actual tree.
   - The model trains scikit-learn's `SVC` with a sigmoid kernel on every case in the training CSV, then predicts the pairs of the current feeder.

## Assumptions and Limitations

- Needs a complex voltage for every phase of every node at one moment in time. Such data usually comes from a simulation, not from field meters.
- Assumes the feeder is radial. Regulators and object types not listed under Inputs are not treated as connections; a line whose end node is of another type can make the run fail.
- Runtime and memory grow quickly with the number of nodes (the spanning-tree code is roughly cubic in the node count), so only feeders with tens to low hundreds of nodes are practical.
- **Use Support Vector Machine? = No does not work.** The model always reads the SVM results file (`svmCalc.html`) at the end of a run, so the run fails on a model that has never run the SVM, and shows the results of an earlier run otherwise.
- With the defaults, the SVM is trained and tested on the same feeder and voltage file, so its scores do not measure performance on a new feeder.
- Node names are matched by substring when looking up coordinates and connections, so names that are part of other names (for example `node1` and `node12`) can be confused.
- The graphs cannot distinguish edge types (see Outputs).
- No internet connection is needed.

## Related Models

- [transformerPairing](Models-~-transformerPairing.md): checks meter-to-transformer connectivity using correlations in AMI voltage and power data.
- [phaseId](Models-~-phaseId.md): infers each meter's phase from AMI voltage data.
- [smartSwitching](Models-~-smartSwitching.md): uses the same IEEE 37-node example feeder and similar graph drawing code.
