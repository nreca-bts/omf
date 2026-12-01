## Introduction

The circuitRealTime model is an interactive circuit simulator inside an OMF model page. It lets you build small electrical and electronic circuits (resistors, capacitors, inductors, sources, switches, transformers, diodes, transistors, logic gates and more) and watch voltages and currents change in real time. It is an educational tool for explaining basic circuit behavior; it does not use OMF feeders and does not perform utility-scale analysis.

The simulator is the [JavaScript version](https://github.com/pfalstad/circuitjs1) of Paul Falstad's [Circuit Simulator](http://www.falstad.com/circuit/) (CircuitJS1). It runs entirely in your web browser. The OMF bundles a 2016 build of it in `omf/static/circuitjs1/`. The OMF's role is to store the circuit with the model so that you can save, reopen, duplicate and share it.

## Walkthrough

### Running the example

1. On the OMF home page, choose **New Model** and then **circuitRealTime**, and give the model a name.
2. The page opens with the simulator filling the window and a small panel in the bottom right corner with the Model Type, Model Name, User and Created fields and the **Delete**, **Share**, **Duplicate** and **Save** buttons.
3. The default circuit is the simulator's "LRC Circuit" example: a 5 V DC voltage source, a switch, a 10 ohm resistor, a 100 ohm resistor, a 1 H inductor and a 15 uF capacitor, with one oscilloscope trace on the inductor. The simulation starts as soon as the page loads; click the switch to open or close it and watch the response on the scope.

There is no Run Model step. The simulation runs continuously in the browser.

### Building and editing circuits

All editing is done in the simulator's own menus:

- **Draw** (or right-click on the canvas) adds components; drag to place them and connect their ends.
- Double-click a component (or right-click it and choose Edit) to change its values, for example resistance, capacitance or source voltage and frequency.
- **Scopes** and the right-click menu add oscilloscope views of a component's voltage, current or power.
- **Circuits** loads one of about 280 bundled example circuits, grouped by topic (Basics, A/C Circuits, Passive Filters, Transformers, Diodes, Op-Amps, Transistors, MOSFETs, Logic Families, Transmission Lines and others). Loading an example replaces the current circuit.
- **File** offers Import From Text, Import From Local File, Export as Text, Export as Link, Export as URL and Export as Local File, so circuits can be moved between this model and other copies of the simulator.
- **Edit** has Undo, Redo, Cut, Copy, Paste, Delete, Select All and Centre Circuit.
- **Options** controls display settings such as showing current flow and voltage colors, a small grid, a white background and conventional current direction.
- The panel at the right of the simulator has a **Reset** button and sliders for simulation speed and current-animation speed.

For full instructions on the simulator's controls, see the official [Falstad documentation](http://www.falstad.com/circuit/directions.html). The OMF copy is an older build, so some features and menu items described there may be missing or different.

### Saving

Click **Save** to store the current circuit in the model. The circuit is exported from the simulator as text and saved in the model's input data in the field `circString`. When the model is reopened, or opened by someone it has been shared with, the saved circuit is loaded into the simulator.

### Inputs

| Input | Field | Default | Description |
| --- | --- | --- | --- |
| Model Name | `modelName` | name given at creation | Name of the model. |
| Circuit (hidden) | `circString` | the LRC circuit described above | The circuit in the simulator's text format (one line per component, plus a header line with simulation settings and lines for scopes). It is set by the Save button, not typed directly. |

Model Type, User and Created are read-only fields filled in by the OMF.

### Outputs

The outputs are the live simulation itself: animated current flow, voltage colors on wires, component values shown on the canvas, and the oscilloscope traces at the bottom of the simulator. Nothing is calculated on the OMF server and no output file or report is stored.

## Methodology

The simulator performs a time-domain circuit simulation in the browser. It builds a matrix of the circuit's node equations (modified nodal analysis), replaces capacitors and inductors with companion models at each time step, and re-solves the matrix every time step, iterating for nonlinear parts such as diodes and transistors. The time step is part of the circuit's settings; the default LRC circuit uses 5 microseconds.

The OMF loads the saved circuit text into the simulator by passing it in the page address (`circuitjs.html?cct=...`), and reads it back with the simulator's `EXPORT_AS_TEXT` function when you click Save.

## Assumptions and Limitations

- This is a teaching tool for small circuits. It is not connected to OMF feeders, does not model distribution or transmission systems, and its results are not stored on the server.
- Save works by submitting the form as a model run. The circuit is saved, but the run itself produces no output: `work()` returns nothing, the run stops with an error that appears only in the server log, and no output file is written, so the model never shows a "finished" status. This does not affect the saved circuit.
- Click Save only after the simulator has finished loading. If it is clicked earlier, the previously saved circuit is kept.
- Because the circuit is passed to the simulator in the page address, very large circuits, or circuits whose text contains characters such as `#` or `&` (for example in text labels), may not reload correctly. Keep a copy with File > Export as Text if a circuit is important.
- The Delete, Share, Duplicate and Save buttons are shown to every viewer of the model, including viewers of a shared model; the server still checks the viewer's permissions before carrying out these actions.
- The bundled simulator is a 2016 build and is older than the current version at falstad.com.
- Runs in the browser only; no internet access is needed once the OMF page has loaded.

## Related Models

There is no other OMF model that simulates individual circuits. For feeder-level power flow, see:

- [voltageDrop](Models-~-voltageDrop.md): power flow and voltage map for a distribution feeder.
- [transmission](Models-~-transmission.md): AC power flow on a small transmission network.
