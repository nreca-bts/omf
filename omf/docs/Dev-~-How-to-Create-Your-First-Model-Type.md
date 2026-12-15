This document explains how to create a new kind of model in the OMF.

In this guide, we'll create a model named integerSum that adds two numbers and displays the result. Specifically, we will show how to start with the model skeleton files, make the new model appear in the OMF, add new inputs and model logic, and finally set the default inputs that its test case uses.

It assumes that the developer has successfully installed and setup the OMF per the wiki instructions [here](./Dev-~-Installation-Instructions.md). Also please read the OMF [code style guide here](./Dev-~-Architecture-Notes.md).

### Start With the modelSkeleton

Every OMF model is described in a pair of files: a .py file that does the calculation, and an .html file that defines the user interface.

0. Make a copy of the model skeleton python and template files, modelSkeleton.py and modelSkeleton.html, naming the copies integerSum.py and integerSum.html. These are available under /omf/omf/models/.

1. (The skeleton model has the minimum code required for a new OMF model: the metadata line, work(), new() and _tests(). Don't delete any of them.)

2. Open the python file (integerSum.py). The skeleton is hidden from the New Model menu, so change

```
hidden = True
```

To:

```
hidden = False
```

The line above it, `modelName, template = __neoMetaModel__.metadata(__file__)`, takes the model's name from the python file's name and loads the template file with the same name, integerSum.html, so nothing else in the file needs renaming. The renderTemplate function renders that template with the model's inputs, outputs and the other variables the user interface needs.

3. Add the model to `/omf/omf/models/__init__.py`, which imports every model the OMF offers, next to the other model imports:

```
from omf.models import integerSum
```

The template integerSum.html needs no change yet: its page title and Model Type box show the model's name. Its Help? link opens this guide; when you write a page for your model, omf/docs/Models-~-integerSum.md, point the link at /docs/Models-~-integerSum as the other models do.

4. Now test the changes so far before proceeding. Restart the web server, which loads the models only when it starts. Pick integerSum from the New Model menu, name the new model, and click Run Model. For the Integer Sum Model we have been working with so far, the screen will look as follows:

![1](./images/createFirstModel_newMod1.png)
![2](./images/createFirstModel_newMod2.png)
![3](./images/createFirstModel_newMod3.png)

### Add Inputs and Functionality

You may have noticed the output does not mathematically add the sum of the two inputs as numbers. This is because the default inputs are text, which the skeleton joins as strings. The model has a work function where the logic for such operations should reside. We will modify the section in the skeleton's work function after "Model operations goes here".

5. Go to the section "Model operations goes here" in work(). For the integer sum model, the prior code from the skeleton will only have to be slightly modified to achieve the functionality desired.

```
# Model operations goes here.
inputOne = inputDict.get("input1", 123)
inputTwo = inputDict.get("input2", 867)
output = str(castAddInputs(inputOne,inputTwo))
outData["output"] = output
# Model operations typically ends here.
```

Becomes:

```
# Model operations goes here.
Num1 = inputDict.get("integer1", 123)
Num2 = inputDict.get("integer2", 867)
output = int(Num1) + int(Num2)
outData["output"] = output
# Model operations typically ends here.
```

The skeleton's castAddInputs function is no longer used, so you can delete it.

6. For function changes such as input name changes or additional inputs we'll have to add the inputs to the html template. For the integer model, we'll only have to change the previous inputs input1 and input2 under System Parameters to integer1 and integer2:

```
<label class="tooltip">Integer 1<span class="classic">Enter a whole number.</span></label>
<input type="text" id="integer1" name="integer1" value="{{allInputDataDict.integer1}}" required="required"/>
<label class="tooltip">Integer 2<span class="classic">Enter another whole number.</span></label>
<input type="text" id="integer2" name="integer2" value="{{allInputDataDict.integer2}}" required="required"/>
```

The output table at the end of the template shows the inputs too, so change `{{allInputDataDict.input1}}` and `{{allInputDataDict.input2}}` there to `{{allInputDataDict.integer1}}` and `{{allInputDataDict.integer2}}`.

We'll also add input validation so that only whole numbers can be submitted, via the pattern attribute:

```
<input type="text" id="integer1" name="integer1" value="{{allInputDataDict.integer1}}" pattern="^\d+$" required="required"/>
<input type="text" id="integer2" name="integer2" value="{{allInputDataDict.integer2}}" pattern="^\d+$" required="required"/>
```

The page HTML-escapes every value it inserts, so inputs and outputs show exactly as typed. To insert HTML that work() builds, such as a table, add `| safe`, as in `{{ allOutputDataDict['tableHtml'] | safe }}`, and have work() escape any user text in that HTML, such as feeder object names, with `html.escape`. In a script, write a value with `| tojson`, as in `var size = {{ allInputDataDict.systemSize | tojson }};`, or read it from the page's `allInputData` and `allOutputData` objects.

7. Restart the web server again and open the model. Test the model functionality by entering 123 and 456, re-running the integerSum model and confirming the result is now their sum, 579. We have now successfully created our first model to add up two numbers!

![4](./images/createFirstModel_newMod4.png)

### Add a Test Case

The test case runs the model from the command line with pre-set values, without needing to run the entire OMF web application and manually enter the inputs. The skeleton's _tests() creates a model with the default inputs in new(), runs it, and shows the result; a model created in the web application starts with the same defaults. The skeleton's defaults are for its two inputs, input1 and input2, but these input names are outdated for our new model. These must be modified to work with the integerSum model by changing their names and default values.

8. In new()'s defaultInputs, change the names input1 and input2 to integer1 and integer2, updating their default values as well.

```
"input1": "abc1 Easy as...",
"input2": "123 Or Simple as...",
```

Becomes:

```
"integer1": "123",
"integer2": "456",
```

9. You can run the test by executing `python -m omf.runAllTests omf.models.integerSum` at the command line, from the folder that holds your copy of the OMF code (the one with pyproject.toml). It should display output similar to when running the model from the web interface by opening two new browser tabs, one with the inputs before the run and one with the output derived from the test inputs.

### Add a File Input

A model that reads a data file, such as a load shape, takes it through the shared file chooser. The browser uploads the file when the user clicks Run Model, the OMF saves it in the model's folder, and work() reads it there. Each file input needs three pieces; this example adds an hourly load shape.

1. In the template, import the chooser once, then place it where the input goes. The third argument names the hidden input that holds the stored file's name, and must end in `DataFileName`.

```
{% from 'fileChooser.html' import file_chooser with context %}

<label class="tooltip">Load Shape (.csv file)<span class="classic">8760 hourly loads in kW, one per line.</span></label>
{{ file_chooser('loadShapeFile', 'loadShapeFileName', data_file_name_id='loadShapeDataFileName', accept='.csv') }}
```

2. In new(), store the file as `input_` plus the key's stem and extension, keep the original name for display, and pass the path relative to `omf/static/examples/`. This example uses the Texas hourly demand curve.

```
defaultInputs = {
	"loadShapeFileName": "texas-hourly-demand.csv",
	"loadShapeDataFileName": "input_loadShape.csv",
}
return __neoMetaModel__.new(modelDir, defaultInputs, files={"loadShapeDataFileName": "loads/texas-hourly-demand.csv"})
```

3. In work(), read the file's text with `inputText`, which gives '' when there is no file, or get its path with `inputPath`, which gives None:

```
loadShape = [float(x) for x in inputText(modelDir, inputDict, "loadShapeDataFileName").splitlines()]
path = inputPath(modelDir, inputDict, "loadShapeDataFileName")
```

Never write a file under a name the form posted: the chooser and runModel already store each upload under its checked `DataFileName`. [File Inputs](./Other-~-File-Inputs.md) describes the **File** menu.
