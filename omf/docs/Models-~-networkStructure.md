## Introduction

This model is experimental and is hidden from the OMF's New Model menu.

The networkStructure model asks whether a feeder's recorded connectivity is consistent with where its nodes are and with a snapshot of node voltages. It builds a minimum spanning tree that connects the nodes by shortest map distance, and another that connects them by smallest voltage difference, and compares each with the feeder's actual topology. It can also train a support vector machine (SVM) to predict which node pairs are connected. It is a research prototype for GIS and connectivity data checks on small feeders.

The model reads the feeder file directly and does not run a power flow. It uses pandas and a hand-written implementation of Prim's minimum spanning tree algorithm, scikit-learn for the SVM, and networkx with matplotlib for the graphs.

## Walkthrough

### Running the example

1. Create the model. Because it is hidden, it is not offered in the New Model menu; a logged-in user can create it directly with a POST request to `/newModel/networkStructure/<name>`. The server rejects POST requests without the session's CSRF token; the simplest way to send one is to run `post_to_url('/newModel/networkStructure/<name>')` in the browser console on the OMF home page, which adds the token.
2. The new model is filled with an example:
   - Feeder: the IEEE 37-node test feeder, copied from `omf/static/publicFeeders/ieee37nodeFaultTester.omd`.
   - Voltage Data: `omf/static/examples/network-structure/ieee-37-node-voltages.csv`, one voltage snapshot for the feeder's nodes, stored in the model as `input_voltage.csv`.
   - Training Data: `omf/static/examples/network-structure/ieee-37-training-pairs.csv`, stored as `input_training.csv`. Its single training case is the same feeder and voltage file.
   - Use Distance?, Use Voltage? and Use Support Vector Machine? all set to Yes.
3. Click **Run Model**. The distance tree matches 30 of 36 connections (83.33%) and the voltage tree matches 23 (63.89%). Both pass the random tree test. The SVM scores 0.982 accuracy, 0.833 precision and 0.833 recall on 666 distinct pairs. This is an in-sample example because the training and test data are identical.

### Inputs

All inputs are under **Model Specifications**.

| Input | Default | Units | Description |
|---|---|---|---|
| Feeder (`feederName1`, Open Editor button) | ieee37nodeFaultTester | - | Check the endpoints of underground, overhead and triplex lines, switches, reclosers, sectionalizers, transformers, series reactors, regulators and fuses. |
| Voltage Data (.csv file) (stored as `input_voltage.csv`, named in `voltageDataFileName`; name shown in `voltageFileName`) | ieee-37-node-voltages.csv | volts | One complex voltage per phase for each node of the feeder. Format below. |
| Training Data (.csv file) (stored as `input_training.csv`, named in `trainingDataFileName`; name shown in `trainingFileName`) | ieee-37-training-pairs.csv | - | List of feeder and voltage files on the server to train the SVM. Format below. Read only when Use Support Vector Machine? is Yes. |
| Use Distance? (`useDist`) | Yes (`True`) | - | Build a spanning tree from the longitude and latitude of each endpoint. |
| Use Voltage? (`useVolt`) | Yes (`True`) | - | Build a spanning tree from a voltage snapshot. At least one of Use Distance? and Use Voltage? must be Yes. |
| Use Support Vector Machine? (`useSVM`) | Yes (`True`) | - | Train an SVM on the training cases and test it on this feeder. |

### Input file formats

**Voltage Data (.csv).** Provide one row per endpoint. The model reads seven columns by name.

- `node_name`: the node's name exactly as in the feeder.
- `voltA_real`, `voltA_imag`, `voltB_real`, `voltB_imag`, `voltC_real`, `voltC_imag`: real and imaginary parts of each phase voltage, in volts. Use 0.0 for phases a node does not have.

The leading index column in the example is optional. Raw GridLAB-D `voltdump` files can include leading `#` metadata lines. For numbered objects, the model resolves `class:id` references to the object's explicit name. Use named nodes when running GridLAB-D because its internal numbering for unnamed nodes can differ from the input file. The model ignores extra rows for nodes outside the network. Missing or duplicate endpoint readings and nonfinite phase values stop the run. Voltage data is only required for voltage analysis.

```
,node_name,voltA_real,voltA_imag,voltB_real,voltB_imag,voltC_real,voltC_imag
0,SwingNode781,2504.88,-1446.193142,-2504.88,-1446.193142,-44.88,2814.651844
11,load701,2465.365229,-1430.4221949999999,-2486.407123,-1423.875845,-23.289765,2776.341739
12,load712,2441.1926359999998,-1419.616675,-2473.368726,-1409.830228,-11.592338999999999,2751.5078120000003
```

**Training Data (.csv).** Columns `omd_path` and `csv_path`, one row per training case. Each value is a path that starts with `/` and is relative to the OMF package folder (`omf/`) on the server. The files must already be on the server; they cannot be uploaded through this form. The voltage file must use the Voltage Data format above. The example file `omf/static/examples/network-structure/ieee-37-training-pairs.csv`:

```
omd_path,csv_path
/static/publicFeeders/ieee37nodeFaultTester.omd,/static/examples/network-structure/ieee-37-node-voltages.csv
```

### Outputs

The **Actual Connectivity Graph** shows every recorded connection between distinct endpoints. Each enabled method adds a graph in the same schematic layout. Dark lines mark matches, dashed orange lines mark feeder connections missing from the estimate and teal lines mark connections found only in the estimate.

**Connectivity Tests and Accuracy** reports the number and percentage of recorded connections recovered by each tree. The probability column gives the chance that a uniformly random labeled spanning tree would match at least this many connections. A probability below 3 × 10⁻⁷ passes the test. Passing establishes agreement beyond this random baseline. Individual connections can still be wrong.

**Support Vector Machine Results** reports accuracy, precision and recall when enabled. Most node pairs on radial feeders are unconnected, so accuracy alone can overstate predictive performance. **Raw Input and Output Files** contains the input files, aligned measurements, connections, graphs and reports.

## Methodology

1. Read each supported object's `from` and `to` fields. Match exact names and count each unordered pair once. Retain cycles and disconnected components in the reference topology.
2. For distance analysis, use Euclidean distance in the feeder's coordinate units. Geographic coordinates yield distances in degrees. Every endpoint needs finite coordinates. For voltage analysis, sum the magnitudes of the three complex phase differences for each pair.
3. Calculate a minimum spanning tree for each selected method with Prim's algorithm. Include zero-weight edges. Start from the first node in lexical order and break ties in that order.
4. Count edges in common with the reference topology. To calculate the random overlap distribution, let n be the node count and λ the eigenvalues of the reference graph Laplacian excluding one zero. By the matrix-tree theorem the probability of exactly k matches is the coefficient of zᵏ in the product of `1 + (z − 1)λ/n` over those eigenvalues. Sum the probabilities for the observed count and above.
5. For the optional SVM, form one example per unordered pair of distinct nodes. Each feature indicates membership in one enabled tree. The label indicates whether the feeder connects those nodes. Fit scikit-learn's sigmoid-kernel SVC on the supplied training cases, which must include examples of both classes.

## Assumptions and Limitations

- The reference topology represents installed connections regardless of switch state. It excludes parent references and collapses parallel connections into one pair.
- Each inferred tree connects all n endpoints with n − 1 edges. It cannot exactly recover a disconnected or meshed reference graph.
- The example uses simulated phase voltages. A meaningful out-of-sample SVM evaluation requires independent training cases.
- Pairwise distances use quadratic memory. Computing the eigenvalues takes roughly cubic time. Use small feeders.

## Related Models

- [transformerPairing](Models-~-transformerPairing.md): checks meter-to-transformer connectivity using correlations in AMI voltage and power data.
- [phaseId](Models-~-phaseId.md): infers each meter's phase from AMI voltage data.
- [smartSwitching](Models-~-smartSwitching.md) (deprecated) uses the same IEEE 37-node example feeder and similar graph drawing code.
